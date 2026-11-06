"""Gold factors shared by the API, Agent and chronological evaluation."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

import numpy as np
import pandas as pd

from src.errors import GoldAgentError
from ..providers.macro.fred import SERIES, FredProvider, MacroSeries
from ..providers.market.base import ProviderFrame

FACTOR_COLUMNS = ("gold_return_1d", "gold_momentum_5d", "gold_momentum_20d", "gold_volatility_20d",
                  "real_yield", "real_yield_change_5d", "broad_dollar_change_5d", "usd_cny_change_5d")
PRICE_COLUMNS = FACTOR_COLUMNS[:4]


def decision_times(index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """Date labels become decisions at 00:00 UTC the next calendar day.

    CN close is known and its next session has not opened. GC is a vendor date
    reference; this convention does not establish an actual execution timestamp.
    """
    return pd.DatetimeIndex([pd.Timestamp(item.date(), tz="UTC") for item in index]) + pd.Timedelta(days=1)


def align_vintages(times: pd.DatetimeIndex, series: MacroSeries, max_age_days: int = 14) -> pd.DataFrame:
    """Only versions available by each decision; later revisions never rewrite past inputs."""
    if times.tz is None or not times.is_monotonic_increasing:
        raise ValueError("Ordered timezone-aware decisions required")
    source = series.frame.sort_values(["available_at", "observation_date"])
    if source.duplicated(["observation_date", "available_at"]).any():
        raise ValueError("Ambiguous macro vintage")
    records = list(source.itertuples(index=False))
    cursor, known, latest = 0, {}, None
    result = []
    for decision in times:
        while cursor < len(records) and records[cursor].available_at <= decision:
            row = records[cursor]
            if row.observation_date > row.available_at:
                raise ValueError("Observation precedes its alleged availability")
            known[row.observation_date] = row
            if latest is None or row.observation_date > latest:
                latest = row.observation_date
            cursor += 1
        row = known.get(latest)
        age = (decision - latest).total_seconds() / 86400 if latest is not None else None
        value = row.value if row is not None and age <= max_age_days else np.nan
        result.append({"value": value, "observation_date": latest,
                       "available_at": row.available_at if row is not None else None, "age_days": age})
    return pd.DataFrame(result, index=times)


def build_features(frame: pd.DataFrame, macro: dict[str, MacroSeries]) -> tuple[pd.DataFrame, dict]:
    if not isinstance(frame.index, pd.DatetimeIndex) or frame.index.has_duplicates or not frame.index.is_monotonic_increasing:
        raise ValueError("Ordered unique daily index required")
    close = frame.close.astype(float)
    if len(close) < 30 or not np.isfinite(close).all() or (close <= 0).any():
        raise ValueError("Invalid gold history")
    times = decision_times(frame.index)
    features = pd.DataFrame(index=frame.index)
    features["gold_return_1d"] = close.pct_change()
    features["gold_momentum_5d"] = close.pct_change(5)
    features["gold_momentum_20d"] = close.pct_change(20)
    features["gold_volatility_20d"] = close.pct_change().rolling(20).std() * np.sqrt(252)
    audit = {}
    for name in SERIES:
        aligned = align_vintages(times, macro[name]) if name in macro else pd.DataFrame({"value": np.nan}, index=times)
        levels = pd.Series(aligned.value.to_numpy(dtype=float), index=frame.index)
        if name == "real_yield":
            features[name] = levels
            features["real_yield_change_5d"] = levels.diff(5)
        else:
            features[name + "_change_5d"] = levels.pct_change(5, fill_method=None)
        if name in macro:
            audit[name] = {**macro[name].metadata(), "usable_decisions": int(levels.notna().sum())}
    return features[list(FACTOR_COLUMNS)], audit


class GoldFactorService:
    def __init__(self, provider: FredProvider | None = None):
        self.provider = provider or FredProvider()

    async def load(self, frame: pd.DataFrame, strict: bool = False) -> tuple[dict[str, MacroSeries], dict[str, str]]:
        start = (frame.index[0] - pd.Timedelta(days=30)).date().isoformat()
        end = datetime.now(timezone.utc).date().isoformat()
        fetched = await asyncio.gather(*(self.provider.series(name, start, end, strict) for name in SERIES), return_exceptions=True)
        data, failures = {}, {}
        for name, result in zip(SERIES, fetched, strict=True):
            if isinstance(result, BaseException):
                if isinstance(result, asyncio.CancelledError):
                    raise result
                failures[name] = result.code if isinstance(result, GoldAgentError) else "MACRO_DATA_UNAVAILABLE"
            else:
                data[name] = result
        return data, failures

    async def analyze(self, source: ProviderFrame, window: int = 126, as_of: datetime | None = None) -> dict:
        now = datetime.now(timezone.utc)
        if as_of is not None and (as_of.tzinfo is None or as_of > now):
            raise GoldAgentError("FACTOR_INVALID_AS_OF", "Use a timezone-aware past or current as-of timestamp.", 422)
        data = source.frame.sort_index().copy()
        cutoff = pd.Timestamp(as_of or now)
        data = data.loc[decision_times(data.index) <= cutoff]
        if len(data) < 30:
            raise GoldAgentError("FACTOR_INSUFFICIENT_DATA", "At least 30 completed daily observations are required.", 422)
        macro, failures = await self.load(data)
        cutoff = pd.Timestamp(as_of or datetime.now(timezone.utc))
        features, audit = build_features(data, macro)
        cards = []
        for name in SERIES:
            row = {"name": name, "status": "unavailable", "value": None, "metadata": None}
            if name in macro:
                aligned = align_vintages(pd.DatetimeIndex([cutoff]), macro[name]).iloc[0]
                value = aligned["value"]
                row.update(status="available" if pd.notna(value) else "unavailable",
                           value=float(value) if pd.notna(value) else None,
                           observation_date=aligned.observation_date.isoformat() if pd.notna(aligned.observation_date) else None,
                           available_at=aligned.available_at.isoformat() if pd.notna(aligned.available_at) else None,
                           age_days=float(aligned.age_days) if pd.notna(aligned.age_days) else None,
                           metadata=macro[name].metadata())
            if name in failures:
                row["error_code"] = failures[name]
            cards.append(row)
        target = data.close.shift(-5) / data.close - 1
        paired = features.assign(target_return_5d=target).iloc[-window:].iloc[::5].dropna()
        associations = []
        if len(paired) >= 20:
            for name in ("real_yield_change_5d", "broad_dollar_change_5d", "usd_cny_change_5d"):
                correlation = paired[name].corr(paired.target_return_5d)
                associations.append({"factor": name, "correlation": float(correlation) if pd.notna(correlation) else None,
                                     "sample_count": len(paired)})
        last = {name: float(value) if pd.notna(value) else None for name, value in features.iloc[-1].items()}
        warnings = ["STATISTICAL_ASSOCIATION_NOT_CAUSATION", "NOT_A_TRADING_SIGNAL", "DAILY_REFERENCE_NOT_EXECUTION_QUOTE"]
        if any(item.mode == "snapshot_only" for item in macro.values()):
            warnings.append("LATEST_REVISIONS_NOT_HISTORICAL_VINTAGES")
        if not associations:
            warnings.append("INSUFFICIENT_PIT_HISTORY_FOR_ASSOCIATION")
        if source.metadata.source_type == "simulation" or any(item.mode == "simulation" for item in macro.values()):
            warnings.append("SYNTHETIC_EVALUATION_ONLY")
        return {"status": "completed" if all(row["status"] == "available" for row in cards) and associations else "partial",
                "as_of": cutoff.isoformat(), "reference_price": float(data.close.iloc[-1]),
                "price_date": data.index[-1].date().isoformat(), "metadata": source.metadata.model_copy(update={
                    "data_start":data.index[0].to_pydatetime(),"data_end":data.index[-1].to_pydatetime()}).model_dump(mode="json"),
                "factors": cards, "price_features": last, "historical_associations": associations,
                "association_scope": "descriptive_nonoverlapping_5day_targets", "source_audit": audit,
                "warnings": warnings, "confidence_interval_available": False, "out_of_sample_skill_available": False}
