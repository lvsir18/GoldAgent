"""Structured Tool registry backed by domain services."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Awaitable, Callable

from langchain_core.tools import BaseTool, StructuredTool

from ..core.container import ServiceContainer, build_container
from ..schemas.forecast import ForecastRequest
from ..schemas.portfolio import Portfolio
from .schemas import (
    ForecastToolQuery,
    MarketHistoryQuery,
    MarketQuery,
    NewsQuery,
    PortfolioToolQuery,
    TechnicalQuery,
    BacktestToolQuery,
    KnowledgeQuery,
    GoldFactorsQuery,
    HoldingScenariosQuery, ReturnPathQuery, ModelErrorComparisonQuery, FinancialArithmeticQuery,
)
from ..rag.service import KnowledgeService
from ..schemas.backtest import BacktestRequest
from ..services.financial_arithmetic import FinancialArithmeticService


class ToolRegistry:
    def __init__(self, tools: list[BaseTool]):
        self._tools = {tool.name: tool for tool in tools}

    @property
    def tools(self) -> list[BaseTool]:
        return list(self._tools.values())

    def get(self, name: str) -> BaseTool:
        if name not in self._tools:
            raise KeyError(f"Unknown tool: {name}")
        return self._tools[name]

    def names(self) -> list[str]:
        return sorted(self._tools)


def _bounded(fn: Callable[..., Awaitable[Any]], timeout_seconds: int):
    # Registry lifetime is one run and one tenant, not a global/private-data cache.
    pending: dict[str, asyncio.Task] = {}
    async def invoke(**kwargs):
        key = json.dumps(kwargs, sort_keys=True, ensure_ascii=False, default=str)
        if key not in pending:
            pending[key] = asyncio.create_task(asyncio.wait_for(fn(**kwargs), timeout=timeout_seconds))
        try:
            return await pending[key]
        except BaseException:
            pending.pop(key, None)
            raise

    return invoke


def build_tool_registry(
    container: ServiceContainer | None = None,
    knowledge: KnowledgeService | None = None,
    user_id: str | None = None,
    portfolio_context: dict[str, Any] | None = None,
    risk_profile: dict[str, Any] | None = None,
) -> ToolRegistry:
    services = container or build_container()
    timeout = services.settings.agent.tool_timeout_seconds

    async def calculate_financial_expression(expression: str, unit: str) -> dict:
        """Calculate bounded numeric + - * / expressions, parentheses and percent literals from user/evidence values. For table growth rates, weighted costs and explicit unit conversions outside dedicated holding/return/model tools. No code, variables, functions or powers. Percent output requires explicit *100. Units are caller-declared, not dimensionally verified. No live quotes, forecasts, probabilities or trades."""
        return FinancialArithmeticService().calculate(expression, unit)

    async def get_gold_spot_price(symbol: str = "AU0", market: str = "CN", period: str = "3y") -> dict:
        """Get the latest gold price and truthful source/freshness metadata. Not needed when the user supplies the calculation price or another requested tool already provides it."""
        result = await services.market.summary(symbol, market, period)
        return result.model_dump(mode="json")

    async def get_market_history(symbol: str = "AU0", market: str = "CN", period: str = "3y", limit: int = 120) -> dict:
        """Get bounded OHLCV gold history for charts or calculations."""
        result = await services.market.history(symbol, market, period, limit)
        return result.model_dump(mode="json")

    async def calculate_technical_indicators(symbol: str = "AU0", market: str = "CN", period: str = "3y") -> dict:
        """Calculate MA, RSI, MACD, ATR, volatility, trend, support and resistance."""
        provider_frame = await services.market.history_frame(symbol, market, period)
        _, snapshot = services.technical.calculate(provider_frame.frame, provider_frame.metadata)
        return snapshot.model_dump(mode="json")

    async def search_financial_news(query: str, max_results: int = 10) -> dict:
        """Search current financial news. Failure is explicit; no synthetic articles are returned."""
        result = await services.news.search(query, max_results)
        return result.model_dump(mode="json")

    async def forecast_gold_price(
        symbol: str = "AU0", market: str = "CN", period: str = "3y",
        horizon: int = 5, model: str = "exponential", lookback: int | None = None, compare: bool = False,
    ) -> dict:
        """Forecast gold with baselines or optional local kronos-mini / chronos-bolt-tiny. Set compare=true for the same-window model comparison including last-price naive. Includes current reference price; historical MAE/RMSE are NOT future bounds or confidence intervals. Missing models fail explicitly; small-sample accuracy is not a profit guarantee."""
        provider_frame = await services.market.history_frame(symbol, market, period)
        request = ForecastRequest(symbol=symbol, horizon=horizon, model=model, lookback=lookback, compare=compare)
        result = await asyncio.to_thread(services.forecast.evaluated_forecast, provider_frame.frame, provider_frame.metadata, request)
        return {**result.model_dump(mode="json"), "interpretation": {
            "confidence_interval_available": False,
            "error_metrics": "MAE/RMSE describe historical forecast errors, not a future +/- price range or confidence interval.",
        }}

    async def analyze_portfolio(
        current_price: float, grams: float | None = None, average_cost: float | None = None,
        planned_investment: float | None = None, horizon: str | None = None,
        risk_level: str | None = None,
    ) -> dict:
        """Calculate unrealized holding PnL, not realized profit. Explicit current-turn price/grams/cost override saved defaults; do not substitute another quote for a user-specified scenario. If holdings are missing, ask for them first. Never place trades."""
        saved = portfolio_context or {}
        resolved_grams = saved.get("grams") if grams is None else grams
        resolved_cost = saved.get("average_cost") if average_cost is None else average_cost
        if resolved_grams is None or resolved_cost is None or (grams is None and float(resolved_grams) <= 0):
            raise ValueError("No saved portfolio is available; grams and average_cost are required")
        portfolio = Portfolio(
            grams=resolved_grams,
            average_cost=resolved_cost,
            planned_investment=saved.get("planned_investment", 0) if planned_investment is None else planned_investment,
            horizon=horizon or (risk_profile or {}).get("horizon", "medium"),
            risk_level=risk_level or (risk_profile or {}).get("risk_level", "balanced"),
        )
        return {**services.portfolio.analyze(portfolio, current_price).model_dump(mode="json"),
            "pnl_type": "unrealized", "realized_pnl_available": False}

    async def run_backtest(
        symbol: str = "AU0", market: str = "CN", period: str = "3y", strategy: str = "ma_cross",
        initial_capital: float = 100000, transaction_cost_rate: float = 0.0015,
        short_window: int = 5, long_window: int = 20,
    ) -> dict:
        """Run a no-look-ahead MA backtest with transaction costs and benchmark metrics."""
        source = await services.market.history_frame(symbol, market, period)
        request = BacktestRequest(
            strategy=strategy, initial_capital=initial_capital,
            transaction_cost_rate=transaction_cost_rate,
            parameters={"short_window": short_window, "long_window": long_window},
        )
        result = await asyncio.to_thread(services.backtest.run, source.frame, request)
        return result.model_dump(mode="json")

    async def calculate_holding_scenarios(**inputs):
        """Calculate unrealized holding PnL and hypothetical sale proceeds/fees at explicitly supplied CNY/g prices. Required: grams, average_cost, current_price. Optional: scenario_prices, sell_fee_rate as a decimal (0.002 means 0.2%). Pass these named fields directly; no calculation or operation wrapper. No quotes, trades, purchase fees or automatic budget sizing. Missing necessary holdings must be clarified first."""
        return services.research_math.calculate({"operation":"holding_scenarios",**inputs})

    async def calculate_return_path(**inputs):
        """Audit compounded returns on 2-256 supplied continuous closes and equally long 0/1 signals_after_close. Pass close_prices and signals_after_close directly. Reports intentionally biased same-day returns and one-day-lagged close-to-close reference returns, starting flat with zero costs. No next-open quotes, execution simulation or live data; not a tradable backtest. Do not pass sampled history as a continuous series."""
        return services.research_math.calculate({"operation":"return_path",**inputs})

    async def compare_reported_model_errors(**inputs):
        """Compare caller-reported MAEs for naive, price and candidate on a declared common cohort. Pass flat named fields: requested_origins, common_origins, naive_completed_origins, price_completed_origins, candidate_completed_origins, naive_mae, price_mae, candidate_mae, common_cohort_declared=true. Reports ratios and failed origins, not verified alignment, significance, future bounds or a model winner. If the report lacks a common cohort, disclose that rather than declaring one."""
        return services.research_math.calculate(ModelErrorComparisonQuery.model_validate(inputs).as_calculation())

    specs = [
        ("get_gold_spot_price", get_gold_spot_price, MarketQuery),
        ("get_market_history", get_market_history, MarketHistoryQuery),
        ("calculate_technical_indicators", calculate_technical_indicators, TechnicalQuery),
        ("search_financial_news", search_financial_news, NewsQuery),
        ("forecast_gold_price", forecast_gold_price, ForecastToolQuery),
        ("analyze_portfolio", analyze_portfolio, PortfolioToolQuery),
        ("run_backtest", run_backtest, BacktestToolQuery),
        ("calculate_holding_scenarios", calculate_holding_scenarios, HoldingScenariosQuery),
        ("calculate_return_path", calculate_return_path, ReturnPathQuery),
        ("compare_reported_model_errors", compare_reported_model_errors, ModelErrorComparisonQuery),
        ("calculate_financial_expression", calculate_financial_expression, FinancialArithmeticQuery),
    ]
    if services.factors is not None:
        async def analyze_gold_factors(symbol="AU0", market="CN", period="3y", window=126, as_of=None):
            """Analyze gold's real-yield, broad-dollar (not ICE DXY), USD/CNY and price factors. CN uses AU0; INTL requires GC futures (not XAUUSD spot). Returns observation/availability dates, partial failures and descriptive historical associations, NOT causal attribution, calibrated probabilities or proven trading skill. Latest snapshots cannot stand in for historical vintages. Use for explicit gold-driver or macro-factor analysis; ordinary definitions need no tools."""
            source = await services.market.history_frame(symbol, market, period)
            return await services.factors.analyze(source, window, as_of)
        specs.append(("analyze_gold_factors", analyze_gold_factors, GoldFactorsQuery))
    if knowledge is not None and user_id is not None:
        async def retrieve_financial_knowledge(query: str, top_k: int = 5, document_id: str | None = None) -> dict:
            """Retrieve tenant-scoped document evidence with chunk-level sources. Use for questions about saved/uploaded documents or research notes, not for basic terminology that needs no retrieval."""
            items = await knowledge.search(user_id, query, top_k, document_id)
            return {"query": query, "results": items, "source": "Knowledge Base"}
        specs.append(("retrieve_financial_knowledge", retrieve_financial_knowledge, KnowledgeQuery))
    tools = [
        StructuredTool.from_function(
            coroutine=_bounded(function, timeout),
            name=name,
            description=(function.__doc__ or name).strip(),
            args_schema=schema,
        )
        for name, function, schema in specs
    ]
    return ToolRegistry(tools)
