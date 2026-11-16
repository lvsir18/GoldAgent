"""Use the production input schemas instead of accepting any argument dict."""
from backend.app.tools.schemas import (
    MarketQuery, MarketHistoryQuery, TechnicalQuery, NewsQuery,
    ForecastToolQuery, PortfolioToolQuery, BacktestToolQuery, KnowledgeQuery, GoldFactorsQuery,
    HoldingScenariosQuery, ReturnPathQuery, ModelErrorComparisonQuery, FinancialArithmeticQuery,
)

SCHEMAS = dict(zip([
    "get_gold_spot_price", "get_market_history", "calculate_technical_indicators",
    "search_financial_news", "forecast_gold_price", "analyze_portfolio",
    "run_backtest", "retrieve_financial_knowledge", "analyze_gold_factors",
    "calculate_holding_scenarios", "calculate_return_path", "compare_reported_model_errors",
    "calculate_financial_expression",
], [MarketQuery, MarketHistoryQuery, TechnicalQuery, NewsQuery,
    ForecastToolQuery, PortfolioToolQuery, BacktestToolQuery, KnowledgeQuery, GoldFactorsQuery,
    HoldingScenariosQuery, ReturnPathQuery, ModelErrorComparisonQuery, FinancialArithmeticQuery], strict=True))
