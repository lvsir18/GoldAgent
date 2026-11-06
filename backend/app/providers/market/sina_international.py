"""Independent overseas gold futures history; never reconstruct USD gold from AU0."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import httpx
import numpy as np
import pandas as pd

from src.errors import GoldAgentError, MarketDataUnavailableError
from ...schemas.common import SourceMetadata
from .base import ProviderFrame

URL = "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_GoldAgent=/GlobalFuturesService.getGlobalFuturesDailyKLine"


def parse_history(raw: str) -> pd.DataFrame:
    try:
        rows = json.loads(raw[raw.index("["):raw.rindex("]") + 1])
        frame = pd.DataFrame(rows).rename(columns={"day": "date"})
        frame.index = pd.DatetimeIndex(pd.to_datetime(frame.pop("date")), name="trading_date")
        required = ["open", "high", "low", "close", "volume"]
        frame = frame[required].apply(pd.to_numeric, errors="raise").sort_index()
        values = frame.to_numpy(dtype=float)
        if frame.empty or frame.index.has_duplicates or frame.index.hasnans or not np.isfinite(values).all():
            raise ValueError("Invalid history")
        invalid = ((frame[["open", "high", "low", "close"]] <= 0).any(axis=1) | (frame.volume < 0) |
                   (frame.high < frame[["open", "close", "low"]].max(axis=1)) |
                   (frame.low > frame[["open", "close", "high"]].min(axis=1)))
        if invalid.mean() > .05:
            raise ValueError("Too many invalid vendor observations")
        raw_rows, dropped = len(frame), int(invalid.sum())
        frame = frame.loc[~invalid].copy()
        frame.attrs.update(raw_rows=raw_rows, dropped_rows=dropped)
        if frame.empty:
            raise ValueError("No valid OHLC")
        return frame
    except (ValueError, KeyError, TypeError, IndexError):
        raise MarketDataUnavailableError("Independent international gold history is invalid") from None


class SinaInternationalProvider:
    async def get_history(self, symbol: str, market: str, period: str) -> ProviderFrame:
        if market != "INTL" or symbol.upper() != "GC":
            raise GoldAgentError("INVALID_IDENTIFIER", "Use symbol GC for independent international gold futures; XAUUSD spot is not supplied.", 422)
        try:
            async with httpx.AsyncClient(timeout=12, follow_redirects=False) as client:
                response = await client.get(URL, params={"symbol": "GC"})
                response.raise_for_status()
            frame = parse_history(response.text)
        except httpx.HTTPError:
            raise MarketDataUnavailableError("Independent international gold history is unavailable") from None
        retrieved = datetime.now(timezone.utc)
        return ProviderFrame(frame, SourceMetadata(
            source="Sina overseas gold futures (GC)", source_type="direct", currency="USD/oz", market="INTL", symbol="GC",
            retrieved_at=retrieved, data_start=frame.index[0].to_pydatetime(), data_end=frame.index[-1].to_pydatetime(),
            reference="https://finance.sina.com.cn/futures/quotes/GC.shtml", instrument_type="futures_continuous",
            data_sha256=hashlib.sha256(response.content).hexdigest(), timezone="America/Chicago",
            raw_rows=frame.attrs["raw_rows"], dropped_rows=frame.attrs["dropped_rows"],
            is_stale=(retrieved.date() - frame.index[-1].date()).days > 7,
            limitations=["VENDOR_CONTINUOUS_ROLL_UNKNOWN", "TRADING_DATE_LABEL_NOT_QUOTE_TIME", "NOT_XAUUSD_SPOT"]
                + (["EXCLUDED_INVALID_VENDOR_BARS"] if frame.attrs["dropped_rows"] else []),
        ))
