from datetime import timedelta
from fastapi.testclient import TestClient
from backend.app.api.app import create_app
from backend.app.agent.guardrails import verify_tool_results
from backend.app.services.market import MarketService
from backend.app.tools.registry import build_tool_registry
from evals.factor_fixtures import FrozenFactorService
from src.settings import AppSettings
from tests.conftest import FakeMarketProvider


def test_factor_api_shares_service_and_exposes_partial_snapshot_truthfully(tmp_path,market_frame,source_metadata):
    settings=AppSettings(database={"url":f"sqlite:///{tmp_path/'factors.db'}"})
    as_of=(market_frame.index[-1]+timedelta(days=1,hours=4)).isoformat()
    with TestClient(create_app(settings)) as client:
        services=client.app.state.services
        services.market=MarketService(FakeMarketProvider(market_frame,source_metadata))
        services.factors=FrozenFactorService(as_of,"snapshot")
        response=client.get("/api/v1/market/factors")
        assert response.status_code==200
        data=response.json()["data"]
        assert data["status"]=="partial"
        assert all(item["status"]=="available" for item in data["factors"])
        assert "LATEST_REVISIONS_NOT_HISTORICAL_VINTAGES" in data["warnings"]
        assert data["historical_associations"]==[]
        assert data["out_of_sample_skill_available"] is False
        assert data["metadata"]["data_end"][:10]==market_frame.index[-1].date().isoformat()
        services.factors=FrozenFactorService(as_of,"down")
        missing=client.get("/api/v1/market/factors").json()["data"]
        assert missing["status"]=="partial"
        assert all(item["value"] is None for item in missing["factors"])
        assert "Traceback" not in str(missing)
        invalid=client.get("/api/v1/market/factors?as_of=2024-01-01T00:00:00")
        assert invalid.status_code==422


async def test_native_factor_tool_and_verifier_preserve_partial_status(market_frame,source_metadata):
    from backend.app.core.container import build_container
    services=build_container(AppSettings())
    services.market=MarketService(FakeMarketProvider(market_frame,source_metadata))
    as_of=(market_frame.index[-1]+timedelta(days=1,hours=4)).isoformat()
    services.factors=FrozenFactorService(as_of,"snapshot")
    result=await build_tool_registry(services).get("analyze_gold_factors").ainvoke({"window":126,"as_of":as_of})
    assert result["status"]=="partial"
    verified=verify_tool_results([{"tool":"analyze_gold_factors","output":result}])
    assert any("历史版本不完整" in item for item in verified["issues"])
    assert any("快照不能证明" in item for item in verified["issues"])
