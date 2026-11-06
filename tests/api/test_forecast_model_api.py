from fastapi.testclient import TestClient

from backend.app.api.app import create_app
from backend.app.services.market import MarketService
from src.settings import AppSettings
from tests.conftest import FakeMarketProvider


def test_catalog_compare_persistence_and_failure_contract(tmp_path, market_frame, source_metadata):
    settings = AppSettings(database={"url": f"sqlite:///{tmp_path / 'forecast.db'}"})
    with TestClient(create_app(settings)) as client:
        client.app.state.services.market = MarketService(FakeMarketProvider(market_frame, source_metadata))
        catalog = client.get("/api/v1/forecasts/models").json()["data"]
        assert len(catalog) == 6
        assert catalog[-1]["status"] == "disabled"
        response = client.post("/api/v1/forecasts", json={"compare": True, "lookback": 40, "horizon": 5})
        assert response.status_code == 200
        result = response.json()["data"]
        assert len(result["comparison"]["rows"]) == 6
        assert result["metrics"]["sample_count"] == 4
        assert client.get(f"/api/v1/forecasts/{result['id']}").json()["data"] == result
        failed = client.post("/api/v1/forecasts", json={"model": "kronos-mini"})
        assert failed.status_code == 503
        assert failed.json()["error"]["code"] == "FORECAST_MODEL_UNAVAILABLE"
        assert "Traceback" not in failed.text
        assert len(client.get("/api/v1/forecasts").json()["data"]) == 1
