from __future__ import annotations

import time
import hashlib
import json
import numpy as np
import pandas as pd
import pytest

from src.errors import GoldAgentError
from backend.app.providers.forecast import local
from backend.app.schemas.forecast import ForecastRequest
from backend.app.services.forecast import ForecastService


def test_comparison_uses_identical_contexts_and_never_target_prices(market_frame, monkeypatch):
    service = ForecastService()
    captured = []
    original = service.predict_contexts

    def capture(name, contexts, futures, timeout=None):
        captured.append((name, [(context.copy(), future.copy()) for context, future in zip(contexts, futures)]))
        return original("naive", contexts, futures)

    monkeypatch.setattr(service, "predict_contexts", capture)
    result = service.compare_models(market_frame, horizon=5, lookback=40, windows=8, include_future=False)
    assert len(captured) == 6
    assert result["sample_count"] == 8
    for _, windows in captured:
        for context, future in windows:
            assert len(context) == 40
            assert context.index[-1] < future[0]
            pd.testing.assert_frame_equal(context, market_frame.loc[context.index])
    for a, b in zip(captured[0][1], captured[-1][1]):
        pd.testing.assert_frame_equal(a[0], b[0])
        assert a[1].equals(b[1])
    assert all(row["metrics"]["mae"] == row["metrics"]["baseline_mae"] for row in result["rows"])
    targets = [future for _, future in captured[0][1]]
    assert all(a[-1] < b[0] for a, b in zip(targets, targets[1:]))


def test_missing_models_are_failed_rows_not_baseline_substitutes(market_frame, source_metadata):
    service = ForecastService()
    result = service.evaluated_forecast(market_frame, source_metadata,
        ForecastRequest(compare=True, lookback=40, horizon=3))
    rows = result.comparison["rows"]
    assert all(row["status"] == "completed" for row in rows[:4])
    for row in rows[4:]:
        assert row["status"] == "failed"
        assert row["metrics"] is None and row["predicted_prices"] == []
        assert row["error_code"] == "FORECAST_MODEL_UNAVAILABLE"
    assert "actual" not in result.comparison
    assert "historical_predictions" not in rows[0]
    with pytest.raises(GoldAgentError, match="not installed"):
        service.forecast(market_frame, source_metadata, ForecastRequest(model="kronos-mini"))


def test_neural_prediction_has_no_invented_error_metrics(market_frame, source_metadata, monkeypatch):
    service = ForecastService()
    monkeypatch.setattr(service.local, "predict_many", lambda name, contexts, futures, timeout: [np.repeat(500., len(f)) for f in futures])
    result = service.evaluated_forecast(market_frame, source_metadata, ForecastRequest(model="kronos-mini"))
    assert result.metrics.sample_count == 0 and result.metrics.mae is None
    assert "NO_HISTORICAL_EVALUATION" in result.warnings
    assert len(result.predicted_prices) == 5
    assert result.model_info["revision"] == local.ARTIFACTS["kronos-mini"][1]


@pytest.mark.parametrize("values", [[float("nan")], [float("inf")], [-2.], [0.], [1., 2.]])
def test_rejects_malformed_model_output(values):
    with pytest.raises(GoldAgentError):
        ForecastService.validate_prediction(values, 1)


def test_invalid_data_and_insufficient_common_history_fail(market_frame):
    service = ForecastService()
    with pytest.raises(GoldAgentError):
        service.compare_models(market_frame, 5, 256)
    duplicate = pd.concat([market_frame, market_frame.iloc[-1:]])
    with pytest.raises(GoldAgentError):
        service.clean_frame(duplicate)
    corrupt = market_frame.copy()
    corrupt.iloc[-1, corrupt.columns.get_loc("close")] = float("inf")
    with pytest.raises(GoldAgentError):
        service.clean_frame(corrupt)


def test_comparison_model_schema_is_shared_with_agent_tool():
    from backend.app.tools.schemas import ForecastToolQuery
    query = ForecastToolQuery(model="chronos-bolt-tiny", compare=True)
    assert query.compare and ForecastRequest(**query.model_dump()).model == "chronos-bolt-tiny"
    with pytest.raises(ValueError):
        ForecastToolQuery(model="unknown-pretrained")


def _slow_worker(connection, *args):
    time.sleep(10)


def test_timeout_terminates_process_and_releases_slot(monkeypatch):
    provider = local.LocalForecastProvider({"pretrained_enabled": True, "inference_timeout_seconds": .05})
    monkeypatch.setattr(provider, "status", lambda name: "installed")
    monkeypatch.setattr(local, "_worker", _slow_worker)
    started = time.monotonic()
    with pytest.raises(GoldAgentError) as error:
        provider.predict_many("kronos-mini", [], [])
    assert error.value.code == "FORECAST_TIMEOUT"
    assert time.monotonic() - started < 4
    assert not provider._workers
    assert provider._lock.acquire(blocking=False)
    provider._lock.release()
    provider.close()


def test_artifact_manifest_rejects_wrong_revision_and_corruption(tmp_path):
    name = "chronos-bolt-tiny"
    directory = tmp_path / name
    directory.mkdir()
    checksums = {}
    for file in ("config.json", "model.safetensors"):
        (directory / file).write_bytes(b"test-only-artifact")
        checksums[file] = hashlib.sha256(b"test-only-artifact").hexdigest()
    manifest = {"repository": local.ARTIFACTS[name][0], "revision": local.ARTIFACTS[name][1], "sha256": checksums}
    (directory / "manifest.json").write_text(json.dumps(manifest))
    assert local.artifact_path(tmp_path, name, verify=True) == directory
    (directory / "model.safetensors").write_bytes(b"changed")
    with pytest.raises(ValueError, match="Corrupt"):
        local.artifact_path(tmp_path, name, verify=True)
    manifest["revision"] = "unapproved-revision"
    (directory / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="revision"):
        local.artifact_path(tmp_path, name)


def test_inference_queue_wait_is_bounded_and_keeps_owner_lock(monkeypatch):
    provider = local.LocalForecastProvider({"inference_timeout_seconds": .01})
    monkeypatch.setattr(provider, "status", lambda name: "installed")
    provider._lock.acquire()
    try:
        with pytest.raises(GoldAgentError) as error:
            provider.predict_many("kronos-mini", [], [])
        assert error.value.code == "FORECAST_BUSY"
        assert provider._lock.locked()
    finally:
        provider._lock.release()
        provider.close()


def test_comparison_math_and_ternary_direction():
    result = ForecastService.comparison_metrics(np.array([12., 8., 10.]), np.array([11., 9., 10.]),
        np.array([10., 10., 10.]), 3, 40, ["a", "b", "c"])
    assert result.mae == pytest.approx(2/3)
    assert result.rmse == pytest.approx(np.sqrt(2/3))
    assert result.baseline_mae == pytest.approx(4/3)
    assert result.direction_accuracy == 1


def test_current_and_future_daily_rows_are_excluded(market_frame):
    extra = market_frame.iloc[-2:].copy()
    # Daily series use date-only labels; this fixture attaches UTC for compatibility.
    today = pd.Timestamp(pd.Timestamp.now(tz="Asia/Shanghai").date(), tz="UTC")
    extra.index = pd.DatetimeIndex([today, today + pd.Timedelta(days=1)])
    clean = ForecastService.clean_frame(pd.concat([market_frame, extra]))
    assert len(clean) == len(market_frame)
