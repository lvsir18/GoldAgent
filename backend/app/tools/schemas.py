"""Pydantic input schemas for Agent-visible tools."""

from typing import Literal
from datetime import datetime

from pydantic import BaseModel, Field, FiniteFloat, model_validator
from ..core.market_period import MarketPeriod
from ..schemas.forecast import ForecastModelName
from ..schemas.research_math import (
    CalculationInput, Count, ReportedModelErrors,
    HoldingScenarioInputs as HoldingScenariosQuery,
    ReturnPathInputs as ReturnPathQuery,
)


class ModelErrorComparisonQuery(CalculationInput):
    requested_origins: int = Field(ge=1, le=1_000_000)
    common_origins: int = Field(ge=1, le=1_000_000, description="Number of identical evaluation origins shared by all three reported MAEs.")
    naive_completed_origins: Count
    price_completed_origins: Count
    candidate_completed_origins: Count
    naive_mae: FiniteFloat = Field(ge=0, le=10_000_000)
    price_mae: FiniteFloat = Field(ge=0, le=10_000_000)
    candidate_mae: FiniteFloat = Field(ge=0, le=10_000_000)
    common_cohort_declared: Literal[True] = Field(description="Caller declares the same origins, horizon, instrument and units. Does not verify raw predictions.")

    def as_calculation(self):
        data=self.model_dump()
        data["completed_origins"]={name:data.pop(f"{name}_completed_origins") for name in ("naive","price","candidate")}
        return {"operation":"reported_model_errors",**data}

    @model_validator(mode="after")
    def validate_coverage(self):
        ReportedModelErrors.model_validate(self.as_calculation())
        return self


class MarketQuery(BaseModel):
    symbol: str = Field(default="AU0", min_length=1, max_length=20, description="CN: AU0 gold futures reference. INTL: GC independent overseas gold futures; not AU0 or XAUUSD spot.")
    market: Literal["CN", "INTL"] = "CN"
    period: MarketPeriod = Field(default="3y", pattern=r"^([1-9]\d*(y|mo|w|d)|all)$", description="Daily-history lookback: 30d=30 calendar days, 2w=2 weeks, 1mo=1 month, 3y=3 years, all=all available history. Legacy 1m is accepted as one month, not one minute.")


class FinancialArithmeticQuery(CalculationInput):
    expression: str = Field(min_length=1, max_length=240, description="Numeric literals, parentheses, + - * / and percentage literals only. No names, code, functions or powers. Use sourced inputs; a percent output needs explicit multiplication by 100.")
    unit: Literal["number", "CNY", "CNY/g", "USD/oz", "g", "percent", "ratio", "count"] = Field(description="Declared output unit, not inferred or dimensionally verified.")


class MarketHistoryQuery(MarketQuery):
    limit: int = Field(default=120, ge=5, le=500)


class TechnicalQuery(MarketQuery):
    pass


class GoldFactorsQuery(MarketQuery):
    window: int = Field(default=126, ge=60, le=756)
    as_of: datetime | None = Field(default=None, description="Timezone-aware decision timestamp. Historical analysis may only use macro versions available by this time.")


class NewsQuery(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    max_results: int = Field(default=10, ge=1, le=20)


class ForecastToolQuery(MarketQuery):
    horizon: int = Field(default=5, ge=1, le=30)
    model: ForecastModelName = "exponential"
    lookback: int | None = Field(default=None, ge=20, le=5000)
    compare: bool = Field(default=False, description="Compare all installed candidates on identical bounded historical windows. Missing models are reported explicitly; no automatic winner or trading signal.")


class PortfolioToolQuery(BaseModel):
    current_price: float = Field(gt=0)
    grams: float | None = Field(default=None, ge=0, description="Defaults to the user's saved holding")
    average_cost: float | None = Field(default=None, ge=0, description="Defaults to the user's saved average cost")
    planned_investment: float | None = Field(default=None, ge=0, description="Defaults to the user's saved plan")
    horizon: str | None = Field(default=None, description="Defaults to the user's saved horizon")
    risk_level: str | None = Field(default=None, description="Defaults to the user's saved risk level")


class BacktestToolQuery(MarketQuery):
    strategy: str = "ma_cross"
    initial_capital: float = Field(default=100000, gt=0)
    transaction_cost_rate: float = Field(default=0.0015, ge=0, le=0.1)
    short_window: int = Field(default=5, ge=2, le=250)
    long_window: int = Field(default=20, ge=3, le=500)


class KnowledgeQuery(BaseModel):
    query: str = Field(min_length=2, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)
    document_id: str | None = None
