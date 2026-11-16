from backend.app.core.container import ServiceContainer
from backend.app.services.backtest import BacktestService
from backend.app.services.forecast import ForecastService
from backend.app.services.market import MarketService
from backend.app.services.portfolio import PortfolioService
from backend.app.services.reports import ReportService
from backend.app.services.technical import TechnicalAnalysisService
from backend.app.services.news import NewsService
from backend.app.tools.registry import build_tool_registry
from src.settings import AppSettings
from tests.conftest import FakeMarketProvider


class NoNews:
    async def search(self, query: str, max_results: int):
        raise RuntimeError("offline")


def test_registry_exposes_bounded_typed_tools(market_frame, source_metadata):
    container = ServiceContainer(
        settings=AppSettings(), market=MarketService(FakeMarketProvider(market_frame, source_metadata)),
        technical=TechnicalAnalysisService(), forecast=ForecastService(), news=NewsService(NoNews()),
        portfolio=PortfolioService(), backtest=BacktestService(), reports=ReportService(),
    )
    registry = build_tool_registry(container)
    assert set(registry.names()) == {
        "analyze_portfolio", "calculate_technical_indicators", "forecast_gold_price",
        "get_gold_spot_price", "get_market_history", "run_backtest", "search_financial_news",
        "calculate_holding_scenarios", "calculate_return_path", "compare_reported_model_errors",
        "calculate_financial_expression",
    }
    assert registry.get("get_market_history").args_schema.model_json_schema()["properties"]["limit"]["maximum"] == 500


async def test_portfolio_tool_uses_saved_holding_by_default(market_frame, source_metadata):
    container = ServiceContainer(
        settings=AppSettings(), market=MarketService(FakeMarketProvider(market_frame, source_metadata)),
        technical=TechnicalAnalysisService(), forecast=ForecastService(), news=NewsService(NoNews()),
        portfolio=PortfolioService(), backtest=BacktestService(), reports=ReportService(),
    )
    registry = build_tool_registry(
        container,
        portfolio_context={"grams": 20, "average_cost": 500, "planned_investment": 1000},
        risk_profile={"risk_level": "conservative", "horizon": "long"},
    )
    result = await registry.get("analyze_portfolio").ainvoke({"current_price": 525})
    assert result["market_value"] == 10500
    assert result["pnl"] == 500
    assert result["risk_level"] == "conservative"


async def test_morning_brief_history_tool_accepts_model_month_format(market_frame, source_metadata):
    container = ServiceContainer(
        settings=AppSettings(), market=MarketService(FakeMarketProvider(market_frame, source_metadata)),
        technical=TechnicalAnalysisService(), forecast=ForecastService(), news=NewsService(NoNews()),
        portfolio=PortfolioService(), backtest=BacktestService(), reports=ReportService(),
    )
    result = await build_tool_registry(container).get("get_market_history").ainvoke({"market":"CN","period":"1mo","limit":30})
    assert result["points"]
    assert len(result["points"]) <= 30
