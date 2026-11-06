"""Forecast model registry and evaluation service."""

from __future__ import annotations

import math
import time
import uuid
from typing import Protocol

import numpy as np
import pandas as pd

from src.indicator_engine import IndicatorEngine
from src.errors import GoldAgentError

from ..schemas.common import SourceMetadata
from ..schemas.forecast import ForecastMetrics, ForecastRequest, ForecastResult
from ..providers.forecast.local import ARTIFACTS, NEURAL_MODELS, LocalForecastProvider, forecast_error


class ForecastModel(Protocol):
    name: str

    def predict(self, values: np.ndarray, horizon: int) -> np.ndarray: ...


class BaselineForecastModel:
    def __init__(self, name: str, config: dict | None = None):
        self.name = name
        self.engine = IndicatorEngine(config=config or {})

    def predict(self, values: np.ndarray, horizon: int) -> np.ndarray:
        if self.name == "naive":
            return np.repeat(values[-1], horizon)
        frame = pd.DataFrame({"close": values})
        result = self.engine.forecast_trend(frame, periods=horizon, column="close", method=self.name)
        if not result:
            raise ValueError("Forecast model failed")
        return np.asarray(result["forecast_prices"], dtype=float)


class ForecastService:
    def __init__(self, config: dict | None = None):
        self.config = config or {}
        self.models = {name: BaselineForecastModel(name, self.config) for name in ("linear", "ma", "exponential")}
        self.models["naive"] = BaselineForecastModel("naive")
        self.local = LocalForecastProvider(self.config)

    def close(self):
        self.local.close()

    def model_catalog(self) -> list[dict]:
        return [{"name": name, "kind": "pretrained" if name in NEURAL_MODELS else "baseline",
                 "status": self.local.status(name) if name in NEURAL_MODELS else "available",
                 "revision": ARTIFACTS[name][1] if name in NEURAL_MODELS else None}
                for name in (*self.models, *NEURAL_MODELS)]

    @staticmethod
    def clean_frame(frame: pd.DataFrame) -> pd.DataFrame:
        if not isinstance(frame.index, pd.DatetimeIndex) or frame.index.has_duplicates or frame.index.hasnans:
            raise forecast_error("FORECAST_INVALID_DATA")
        data = frame.sort_index().copy()
        # Daily snapshots may contain an updating current/session-ahead candle.
        # Conservatively use prior local dates; never infer completion from retrieval time.
        data = data.loc[data.index.date < pd.Timestamp.now(tz="Asia/Shanghai").date()]
        if "close" not in data or len(data) < 20:
            raise forecast_error("FORECAST_INVALID_DATA")
        prices = data[[col for col in ("open", "high", "low", "close") if col in data]].to_numpy(dtype=float)
        if not np.isfinite(prices).all() or (prices <= 0).any():
            raise forecast_error("FORECAST_INVALID_DATA")
        if {"open", "high", "low", "close"}.issubset(data.columns):
            if ((data["high"] < data[["open", "close", "low"]].max(axis=1)) |
                    (data["low"] > data[["open", "close", "high"]].min(axis=1))).any():
                raise forecast_error("FORECAST_INVALID_DATA")
        return data

    @staticmethod
    def validate_prediction(predicted, horizon: int) -> np.ndarray:
        values = np.asarray(predicted, dtype=float)
        if values.shape != (horizon,) or not np.isfinite(values).all() or (values <= 0).any():
            raise forecast_error("FORECAST_INFERENCE_FAILED")
        return values

    def predict_contexts(self, model: str, contexts: list[pd.DataFrame], futures: list[pd.DatetimeIndex],
                         timeout: float | None = None) -> list[np.ndarray]:
        if model in NEURAL_MODELS:
            for frame in contexts:
                required = ["open", "high", "low", "close", "volume"]
                if any(col not in frame for col in required):
                    raise forecast_error("FORECAST_INVALID_DATA")
                if not np.isfinite(frame[required].to_numpy(dtype=float)).all() or (frame["volume"] < 0).any():
                    raise forecast_error("FORECAST_INVALID_DATA")
            predictions = self.local.predict_many(model, contexts, futures, timeout)
        else:
            predictions = [self.models[model].predict(frame["close"].to_numpy(dtype=float), len(future))
                           for frame, future in zip(contexts, futures, strict=True)]
        if len(predictions) != len(contexts):
            raise forecast_error("FORECAST_INFERENCE_FAILED")
        return [self.validate_prediction(pred, len(future))
                for pred, future in zip(predictions, futures, strict=True)]

    def forecast(self, frame: pd.DataFrame, metadata: SourceMetadata, request: ForecastRequest) -> ForecastResult:
        frame = self.clean_frame(frame)
        if request.model in NEURAL_MODELS:
            lookback = request.lookback or int(self.config.get("neural_lookback", 256))
            if lookback > 512:
                raise forecast_error("FORECAST_INVALID_DATA")
            frame = frame.iloc[-lookback:]
        values = frame["close"].astype(float).to_numpy()
        if request.lookback:
            values = values[-request.lookback :]
        if len(values) < 20:
            raise ValueError("At least 20 observations are required")
        context = frame.iloc[-len(values):]
        future = pd.bdate_range(frame.index[-1] + pd.offsets.BDay(), periods=request.horizon)
        predicted = self.predict_contexts(request.model, [context], [future])[0]
        current = float(values[-1])
        changes = ((predicted / current) - 1) * 100
        return ForecastResult(
            id=str(uuid.uuid4()), request=request, current_price=current,
            predicted_prices=predicted.tolist(), predicted_change_pct=changes.tolist(), metadata=metadata,
            model_info={"name": request.model, "kind": "pretrained" if request.model in NEURAL_MODELS else "baseline",
                        "revision": ARTIFACTS[request.model][1] if request.model in NEURAL_MODELS else None,
                        "context_observations": len(values), "seed": self.local.seed if request.model in NEURAL_MODELS else None,
                        "kronos_samples": self.local.samples if request.model == "kronos-mini" else None},
            warnings=(["NO_HISTORICAL_EVALUATION", "WEEKDAY_CALENDAR_ESTIMATE", "MISSING_TURNOVER_ZERO"]
                      if request.model == "kronos-mini" else ["NO_HISTORICAL_EVALUATION"] if request.model in NEURAL_MODELS else []),
        )

    def evaluate(self, values: np.ndarray, model: str, horizon: int = 1, min_train: int = 30) -> ForecastMetrics:
        actual, predicted = [], []
        for endpoint in range(min_train, len(values) - horizon + 1):
            train = values[:endpoint]
            pred = self.models[model].predict(train, horizon)[-1]
            predicted.append(float(pred))
            actual.append(float(values[endpoint + horizon - 1]))
        if not actual:
            return ForecastMetrics(horizon=horizon, min_train=min_train)
        a, p = np.asarray(actual), np.asarray(predicted)
        errors = p - a
        mae = float(np.mean(np.abs(errors)))
        rmse = float(math.sqrt(np.mean(errors**2)))
        nonzero = a != 0
        mape = float(np.mean(np.abs(errors[nonzero] / a[nonzero])) * 100) if nonzero.any() else None
        previous = values[min_train - 1 : len(values) - horizon]
        direction_accuracy = float(np.mean(np.sign(p - previous) == np.sign(a - previous)))
        baseline_errors = previous - a
        return ForecastMetrics(mae=mae, rmse=rmse, mape=mape, direction_accuracy=direction_accuracy,
            horizon=horizon, min_train=min_train, sample_count=len(actual),
            baseline_mae=float(np.mean(np.abs(baseline_errors))),
            baseline_rmse=float(np.sqrt(np.mean(baseline_errors ** 2))))

    def evaluated_forecast(self, frame: pd.DataFrame, metadata: SourceMetadata, request: ForecastRequest) -> ForecastResult:
        if request.compare:
            return self.compared_forecast(frame, metadata, request)
        data = self.clean_frame(frame)
        metadata = metadata.model_copy(update={"data_start": data.index[0].to_pydatetime(),
                                              "data_end": data.index[-1].to_pydatetime()})
        if request.lookback:
            data = data.iloc[-request.lookback:]
        result = self.forecast(data, metadata, request)
        if request.model in NEURAL_MODELS:
            result.metrics = ForecastMetrics(horizon=request.horizon)
            return result
        result.metrics = self.evaluate(data["close"].astype(float).to_numpy(), request.model, request.horizon)
        if result.metrics.sample_count:
            result.metrics.evaluation_start = str(data.index[result.metrics.min_train + request.horizon - 1])
            result.metrics.evaluation_end = str(data.index[-1])
        return result

    @staticmethod
    def comparison_metrics(actual: np.ndarray, predicted: np.ndarray, previous: np.ndarray, horizon: int,
                           context: int, target_dates: list[str]) -> ForecastMetrics:
        errors, baseline = predicted - actual, previous - actual
        return ForecastMetrics(horizon=horizon, sample_count=len(actual), min_train=context,
            mae=float(np.abs(errors).mean()), rmse=float(np.sqrt(np.square(errors).mean())),
            mape=float((np.abs(errors / actual)).mean() * 100),
            direction_accuracy=float((np.sign(predicted - previous) == np.sign(actual - previous)).mean()),
            baseline_mae=float(np.abs(baseline).mean()), baseline_rmse=float(np.sqrt(np.square(baseline).mean())),
            evaluation_start=target_dates[0], evaluation_end=target_dates[-1])

    def compare_models(self, frame: pd.DataFrame, horizon: int, lookback: int = 256, windows: int = 8,
                       model_names: tuple[str, ...] | None = None, include_future: bool = True,
                       timeout: float | None = None) -> dict:
        """Fixed context, disjoint target windows, final-step loss. No model sees target OHLCV."""
        data = self.clean_frame(frame)
        if not 30 <= lookback <= 512 or not 1 <= horizon <= 30 or windows < 1:
            raise forecast_error("FORECAST_INVALID_DATA")
        # Most recent non-overlapping horizon blocks, picked before any model is run.
        endpoints = list(range(len(data) - horizon, lookback - 1, -horizon))[:windows][::-1]
        if not endpoints:
            raise forecast_error("FORECAST_INVALID_DATA")
        contexts = [data.iloc[end - lookback:end].copy() for end in endpoints]
        futures = [data.index[end:end + horizon] for end in endpoints]
        target_dates = [str(index[-1]) for index in futures]
        actual = np.asarray([data["close"].iloc[end + horizon - 1] for end in endpoints], dtype=float)
        previous = np.asarray([data["close"].iloc[end - 1] for end in endpoints], dtype=float)
        if include_future:
            contexts.append(data.iloc[-lookback:].copy())
            futures.append(pd.bdate_range(data.index[-1] + pd.offsets.BDay(), periods=horizon))
        deadline = time.monotonic() + (timeout or self.local.timeout)
        rows = []
        for name in model_names or (*self.models, *NEURAL_MODELS):
            start = time.monotonic()
            row = {"model": name, "status": "failed", "metrics": None, "predicted_prices": [],
                   "revision": ARTIFACTS[name][1] if name in NEURAL_MODELS else None}
            try:
                remaining = deadline - time.monotonic()
                if remaining <= 0 and name in NEURAL_MODELS:
                    raise forecast_error("FORECAST_TIMEOUT")
                predictions = self.predict_contexts(name, contexts, futures, timeout=max(0.01, remaining))
                targets = np.asarray([pred[-1] for pred in predictions[:len(endpoints)]])
                metrics = self.comparison_metrics(actual, targets, previous, horizon, lookback, target_dates)
                row.update(status="completed", metrics=metrics.model_dump(),
                           predicted_prices=predictions[-1].tolist() if include_future else [],
                           historical_predictions=targets.tolist())
            except GoldAgentError as error:
                row["error_code"] = error.code
            row["elapsed_ms"] = round((time.monotonic() - start) * 1000, 2)
            rows.append(row)
        return {"status": "completed" if all(row["status"] == "completed" for row in rows) else "partial",
                "protocol": "fixed-context-disjoint-targets-v1", "horizon": horizon, "lookback": lookback,
                "requested_windows": windows, "sample_count": len(endpoints), "target_dates": target_dates,
                "inference_settings": {"seed": self.local.seed, "kronos_samples": self.local.samples,
                                       "cpu_threads": self.local.threads, "device": "cpu"},
                "actual": actual.tolist(), "previous": previous.tolist(), "rows": rows,
                "warnings": ["SMALL_SAMPLE", "HISTORICAL_ERRORS_NOT_CONFIDENCE", "NO_RETURN_BACKTEST",
                             "PRETRAINING_OVERLAP_UNKNOWN", "WEEKDAY_CALENDAR_ESTIMATE", "MISSING_TURNOVER_ZERO"]}

    def compared_forecast(self, frame: pd.DataFrame, metadata: SourceMetadata, request: ForecastRequest) -> ForecastResult:
        lookback = request.lookback or int(self.config.get("neural_lookback", 256))
        comparison = self.compare_models(frame, request.horizon, lookback,
                                         int(self.config.get("comparison_windows", 4)),
                                         model_names=tuple(dict.fromkeys((request.model, *self.models, *NEURAL_MODELS))))
        row = next(row for row in comparison["rows"] if row["model"] == request.model)
        if row["status"] != "completed":
            raise forecast_error(row["error_code"])
        clean = self.clean_frame(frame)
        current = float(clean["close"].iloc[-1])
        metadata = metadata.model_copy(update={"data_start": clean.index[0].to_pydatetime(),
                                              "data_end": clean.index[-1].to_pydatetime()})
        predicted = np.asarray(row["predicted_prices"])
        # Keep raw paired observations in offline reports, not the Agent's context.
        public = {key: value for key, value in comparison.items() if key not in ("actual", "previous")}
        public["rows"] = [{k: v for k, v in item.items() if k != "historical_predictions"} for item in comparison["rows"]]
        return ForecastResult(id=str(uuid.uuid4()), request=request, current_price=current,
            predicted_prices=predicted.tolist(), predicted_change_pct=((predicted / current - 1) * 100).tolist(),
            metadata=metadata, metrics=ForecastMetrics(**row["metrics"]), comparison=public,
            model_info={"name": request.model, "revision": row["revision"], "context_observations": lookback},
            warnings=comparison["warnings"])

