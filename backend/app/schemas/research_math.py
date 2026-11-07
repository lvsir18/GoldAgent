"""Bounded inputs for deterministic calculations on explicitly supplied facts."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

Price = Annotated[FiniteFloat, Field(ge=.000001, le=10_000_000)]
Count = Annotated[int, Field(ge=0, le=1_000_000)]


class CalculationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HoldingScenarioInputs(CalculationInput):
    price_unit: Literal["CNY/g"] = "CNY/g"
    grams: Annotated[FiniteFloat, Field(ge=0, le=10_000_000)]
    average_cost: Price
    current_price: Price
    scenario_prices: list[Price] = Field(default_factory=list, max_length=10)
    sell_fee_rate: Annotated[FiniteFloat, Field(ge=0, le=.1)] = 0


class ReturnPathInputs(CalculationInput):
    close_prices: list[Price] = Field(min_length=2, max_length=256)
    signals_after_close: list[Literal[0, 1]] = Field(min_length=2, max_length=256)

    @model_validator(mode="after")
    def equal_lengths(self):
        if len(self.close_prices) != len(self.signals_after_close):
            raise ValueError("One end-of-day signal per supplied close is required")
        return self


class HoldingScenarios(HoldingScenarioInputs):
    operation: Literal["holding_scenarios"]


class ReturnPath(ReturnPathInputs):
    operation: Literal["return_path"]


class ReportedModelErrors(CalculationInput):
    operation: Literal["reported_model_errors"]
    requested_origins: Annotated[int, Field(ge=1, le=1_000_000)]
    common_origins: Annotated[int, Field(ge=1, le=1_000_000)]
    completed_origins: dict[Literal["naive", "price", "candidate"], Count]
    naive_mae: Annotated[FiniteFloat, Field(ge=0, le=10_000_000)]
    price_mae: Annotated[FiniteFloat, Field(ge=0, le=10_000_000)]
    candidate_mae: Annotated[FiniteFloat, Field(ge=0, le=10_000_000)]
    common_cohort_declared: Literal[True] = Field(description="Only true if these MAEs use the same origins, horizon, instrument and units. No automatic alignment is performed.")

    @model_validator(mode="after")
    def valid_coverage(self):
        if set(self.completed_origins) != {"naive", "price", "candidate"}:
            raise ValueError("Coverage for all three models is required")
        if any(not self.common_origins <= count <= self.requested_origins for count in self.completed_origins.values()):
            raise ValueError("Common origins cannot exceed any model's completed coverage")
        return self


ResearchCalculation = Annotated[HoldingScenarios | ReturnPath | ReportedModelErrors, Field(discriminator="operation")]


class ResearchCalculationQuery(CalculationInput):
    calculation: ResearchCalculation
