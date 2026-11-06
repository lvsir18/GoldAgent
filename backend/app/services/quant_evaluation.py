"""Chronological return forecasting with a protected final holdout and explicit costs."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .gold_factors import FACTOR_COLUMNS, PRICE_COLUMNS, build_features, decision_times


@dataclass(frozen=True)
class QuantProtocol:
    horizon: int = 5
    train_size: int = 252
    validation_size: int = 63
    test_size: int = 63
    holdout_size: int = 126
    alphas: tuple[float, ...] = (0.1, 1.0, 10.0)
    fee_bps_per_side: float = 15.0
    slippage_bps_per_side: float = 5.0
    exposure: float = 0.5
    seed: int = 42

    def __post_init__(self):
        if not 1 <= self.horizon <= 30 or min(self.train_size, self.validation_size, self.test_size, self.holdout_size) < 20:
            raise ValueError("Invalid chronological protocol")
        if (not 0 < self.exposure <= 0.5 or not np.isfinite([self.fee_bps_per_side, self.slippage_bps_per_side]).all()
                or min(self.fee_bps_per_side, self.slippage_bps_per_side) < 0
                or self.fee_bps_per_side + self.slippage_bps_per_side >= 10000):
            raise ValueError("Invalid reference simulation assumptions")
        if not self.alphas or any(value <= 0 or not np.isfinite(value) for value in self.alphas):
            raise ValueError("Positive finite Ridge candidates required")


def reserve_holdout(directory: Path, identity: str, fingerprint: str, allow_reuse: bool = False) -> dict:
    """Identical reproduction is allowed; altered experiments must disclose prior exposure."""
    directory.mkdir(parents=True, exist_ok=True)
    file = directory / (hashlib.sha256(identity.encode()).hexdigest() + ".json")
    payload = {"identity": identity, "fingerprint": fingerprint}
    asset, start, end = identity.rsplit(":", 2)
    for previous_file in directory.glob("*.json"):
        previous = json.loads(previous_file.read_text(encoding="utf-8"))
        other_asset, other_start, other_end = previous["identity"].rsplit(":", 2)
        if other_asset == asset and max(start, other_start) <= min(end, other_end) and previous != payload:
            if not allow_reuse:
                raise ValueError("Final holdout overlaps previously exposed dates; use an untouched future period or disclose reuse")
            return {"status": "previously_exposed", "eligible_for_confirmatory_claim": False}
    try:
        with file.open("x", encoding="utf-8") as handle:
            json.dump(payload, handle)
        return {"status": "first_use", "eligible_for_confirmatory_claim": True}
    except FileExistsError:
        previous = json.loads(file.read_text(encoding="utf-8"))
        if previous == payload:
            return {"status": "identical_reproduction", "eligible_for_confirmatory_claim": True}
        if not allow_reuse:
            raise ValueError("Final holdout was already exposed under another fingerprint; use a new future holdout or explicitly disclose reuse")
        return {"status": "previously_exposed", "eligible_for_confirmatory_claim": False}


class QuantEvaluationService:
    def __init__(self, protocol: QuantProtocol | None = None):
        self.protocol = protocol or QuantProtocol()

    def _fit(self, x, y, train_indices, validation_indices):
        valid_train = train_indices[np.isfinite(x[train_indices]).all(axis=1) & np.isfinite(y[train_indices])]
        valid_validation = validation_indices[np.isfinite(x[validation_indices]).all(axis=1) & np.isfinite(y[validation_indices])]
        if len(valid_train) < 60 or len(valid_validation) < 8:
            return None, None, "INSUFFICIENT_PIT_TRAINING_HISTORY"
        best = None
        for alpha in self.protocol.alphas:
            model = make_pipeline(StandardScaler(), Ridge(alpha=alpha))
            model.fit(x[valid_train], y[valid_train])
            loss = float(np.abs(model.predict(x[valid_validation]) - y[valid_validation]).mean())
            if best is None or loss < best[0]:
                best = (loss, alpha)
        refit = np.concatenate([valid_train, valid_validation])
        model = make_pipeline(StandardScaler(), Ridge(alpha=best[1]))
        model.fit(x[refit], y[refit])
        return model, best[1], None

    def _metrics(self, records: list[dict], model_name: str, split: str) -> dict:
        selected = [row for row in records if row["model"] == model_name and row["split"] == split]
        valid = [row for row in selected if row["status"] == "completed"]
        result = {"requested": len(selected), "completed": len(valid), "failed": len(selected) - len(valid)}
        if len(valid) != len(selected) or not valid:
            return {**result, "status": "incomplete", "return_mae": None, "reference_simulation": None}
        actual = np.asarray([row["actual_return"] for row in valid])
        predicted = np.asarray([row["predicted_return"] for row in valid])
        errors = predicted - actual
        # Paired block bootstrap of absolute loss difference against zero-return naive.
        difference = np.abs(errors) - np.abs(actual)
        interval = None
        if len(valid) >= 20:
            rng = np.random.default_rng(self.protocol.seed)
            block = min(5, len(valid))
            samples = []
            for _ in range(400):
                positions = np.concatenate([(np.arange(block) + start) % len(valid)
                    for start in rng.integers(0, len(valid), size=int(np.ceil(len(valid) / block)))])[:len(valid)]
                samples.append(float(difference[positions].mean()))
            interval = np.quantile(samples, [.025, .975]).tolist()
        cost = (self.protocol.fee_bps_per_side + self.protocol.slippage_bps_per_side) / 10000
        paths = {"model": [], "long_reference": [], "cash": []}
        for row in valid:
            realized = row["exit_close"] * (1 - cost) / (row["entry_open"] * (1 + cost)) - 1
            held = self.protocol.exposure if row["predicted_return"] > 2 * cost else 0.0
            paths["model"].append(held * realized)
            paths["long_reference"].append(self.protocol.exposure * realized)
            paths["cash"].append(0.0)
        simulation = {}
        for name, returns in paths.items():
            equity = np.cumprod(1 + np.asarray(returns))
            peaks = np.maximum.accumulate(np.r_[1., equity])[1:]
            simulation[name] = {"cumulative_return": float(equity[-1] - 1),
                                "maximum_drawdown": float((equity / peaks - 1).min())}
        return {**result, "status": "completed", "return_mae": float(np.abs(errors).mean()),
                "return_rmse": float(np.sqrt(np.square(errors).mean())),
                "direction_accuracy": float((np.sign(actual) == np.sign(predicted)).mean()),
                "naive_return_mae": float(np.abs(actual).mean()),
                "paired_mae_difference": float(difference.mean()), "paired_block_bootstrap_95pct": interval,
                "reference_simulation": {"status": "reference_only", "paths": simulation,
                    "execution": "Decision after labelled daily close; entry at next open; predetermined exit at horizon close; round-trip costs.",
                    "warning": "Not a tradable futures/CFD/bank-product backtest: no contract rolls, margin, spread quotes or financing."}}

    def evaluate(self, frame: pd.DataFrame, macro: dict) -> dict:
        data = frame.sort_index().copy()
        if data.index.has_duplicates or not isinstance(data.index, pd.DatetimeIndex):
            raise ValueError("Ordered unique daily observations required")
        if "open" not in data or not np.isfinite(data[["open", "close"]].to_numpy()).all() or (data[["open", "close"]] <= 0).any().any():
            raise ValueError("Valid observed opens and closes required")
        p = self.protocol
        holdout_start = len(data) - p.holdout_size
        first_test = p.train_size + p.validation_size + 2 * p.horizon + 20
        if holdout_start <= first_test + p.test_size:
            raise ValueError("Insufficient history for development folds and protected final holdout")
        features, audit = build_features(data, macro)
        target = (data.close.shift(-p.horizon) / data.close - 1).to_numpy()
        dates = decision_times(data.index)
        folds = [(start, min(start + p.test_size, holdout_start), "development")
                 for start in range(first_test, holdout_start, p.test_size)]
        folds.append((holdout_start, len(data), "final_holdout"))
        records, boundaries = [], []
        for fold, (start, end, split) in enumerate(folds):
            # No training label may reach the first validation/test decision.
            validation_end = start - p.horizon
            validation_start = validation_end - p.validation_size
            train_end = validation_start - p.horizon
            train_start = max(20, train_end - p.train_size)
            train = np.arange(train_start, train_end)
            validation = np.arange(validation_start, validation_end - p.horizon, p.horizon)
            origins = np.arange(start, end - p.horizon, p.horizon)
            if not len(origins):
                continue
            boundaries.append({"fold": fold, "split": split, "train_start": train_start, "train_end_exclusive": train_end,
                               "validation_start": validation_start, "validation_end_exclusive": validation_end,
                               "test_start": start, "test_end_exclusive": end,
                               "latest_fit_label_index": int(validation[-1] + p.horizon)})
            for name, columns in (("naive", ()), ("price_ridge", PRICE_COLUMNS), ("factor_ridge", FACTOR_COLUMNS)):
                model, alpha, failure = None, None, None
                x = features[list(columns)].to_numpy() if columns else None
                if columns:
                    model, alpha, failure = self._fit(x, target, train, validation)
                for origin in origins:
                    error = failure
                    if columns and not np.isfinite(x[origin]).all():
                        error = "MISSING_FACTOR_AT_DECISION"
                    predicted = None if error else 0.0 if not columns else float(model.predict(x[origin:origin + 1])[0])
                    records.append({"model": name, "fold": fold, "split": split, "origin_index": int(origin),
                        "decision_at": dates[origin].isoformat(), "target_date": data.index[origin + p.horizon].date().isoformat(),
                        "status": "failed" if error else "completed", "error_code": error,
                        "predicted_return": predicted, "actual_return": float(target[origin]), "alpha": alpha,
                        "entry_open": float(data.open.iloc[origin + 1]), "exit_close": float(data.close.iloc[origin + p.horizon])})
        summaries = {split: {name: self._metrics(records, name, split) for name in ("naive", "price_ridge", "factor_ridge")}
                     for split in ("development", "final_holdout")}
        return {"protocol": {"version": "gold-pit-return-v1", **asdict(p)}, "source_audit": audit,
                "folds": boundaries, "records": records, "summary": summaries,
                "status": "completed" if all(row["status"] == "completed" for row in records) else "partial",
                "warnings": ["REFERENCE_COSTS_ARE_ASSUMPTIONS", "NO_PROFIT_GUARANTEE", "SMALL_HOLDOUT",
                             "PRETRAINED_MODELS_REQUIRE_SEPARATE_OVERLAP_DISCLOSURE"]}
