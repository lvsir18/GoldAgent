import copy
import json

import pytest
from pydantic import ValidationError

from backend.app.services.research_math import ResearchMathService
from backend.app.schemas.research_math import ResearchCalculationQuery


def test_signal_alignment_and_compounding_reproduce_the_failed_research_example():
    request={"operation":"return_path","close_prices":[100,110,99,108.9],"signals_after_close":[0,1,0,1]}
    original=copy.deepcopy(request)
    output=ResearchMathService().calculate(request)
    assert request==original
    result=output["results"]
    assert result["period_returns"]==[0,.1,-.1,.1]
    assert result["lagged_positions"]==[0,0,1,0]
    assert result["same_day_biased_return"]==.21 and result["lagged_reference_return"]==-.1
    assert output["trade_executed"] is False
    assert "zero costs" in result["assumptions"] and "neither path is a tradable execution backtest" in result["assumptions"]
    json.dumps(output,allow_nan=False)


def test_scenarios_and_sell_fees_do_not_turn_hypothetical_values_into_executed_profit():
    service=ResearchMathService()
    result=service.calculate({"operation":"holding_scenarios","grams":30,"average_cost":600,"current_price":610,"sell_fee_rate":.002})
    current=result["results"]["current"]
    assert current["unrealized_pnl"]==300
    assert current["hypothetical_sell_fee"]==36.6
    assert current["hypothetical_net_proceeds"]==18263.4 and current["hypothetical_net_pnl"]==263.4
    assert result["live_quote_available"] is False and result["trade_executed"] is False
    result=service.calculate({"operation":"holding_scenarios","grams":37.5,"average_cost":612.4,"current_price":599.8,"scenario_prices":[575.808]})["results"]
    assert result["current"]["unrealized_pnl"]==pytest.approx(-472.5)
    assert result["scenarios"][0]["unrealized_pnl"]==pytest.approx(-1372.2)


def model_report(**changes):
    return {"operation":"reported_model_errors","requested_origins":25,"common_origins":20,
            "completed_origins":{"naive":25,"price":25,"candidate":20},
            "naive_mae":.025,"price_mae":.029,"candidate_mae":.027,"common_cohort_declared":True,**changes}


def test_model_error_ratios_preserve_failed_origins_and_do_not_claim_verified_alignment():
    result=ResearchMathService().calculate(model_report())["results"]
    assert result["candidate_improvement_over_price_pct"]==pytest.approx(6.8965517241)
    assert result["candidate_mae_change_vs_naive_pct"]==8
    assert result["failed_origins"]=={"naive":0,"price":0,"candidate":5}
    assert result["common_cohort_verified"] is False
    zero=ResearchMathService().calculate(model_report(naive_mae=0,price_mae=0))["results"]
    assert zero["candidate_improvement_over_price_pct"] is None and zero["candidate_mae_change_vs_naive_pct"] is None


@pytest.mark.parametrize("calculation_input",[
    {"operation":"return_path","close_prices":[100,110],"signals_after_close":[1,2]},
    {"operation":"return_path","close_prices":[100,110],"signals_after_close":[1,0,1]},
    {"operation":"return_path","close_prices":[100,float("inf")],"signals_after_close":[1,0]},
    {"operation":"holding_scenarios","grams":1,"average_cost":600,"current_price":float("nan")},
    {"operation":"holding_scenarios","grams":1,"average_cost":600,"current_price":600,"sell_fee_rate":-.001},
    {"operation":"holding_scenarios","grams":1,"average_cost":600,"current_price":600,"price_unit":"USD/oz"},
    model_report(common_origins=21),model_report(common_cohort_declared=False),
    {"operation":"execute_trade","grams":1},
])
def test_invalid_nonfinite_unaligned_or_executable_inputs_are_rejected(calculation_input):
    with pytest.raises(ValidationError):
        ResearchMathService().calculate(calculation_input)


def test_output_overflow_is_an_explicit_failure_not_infinite_metrics():
    with pytest.raises(ValueError,match="finite output"):
        ResearchMathService().calculate({"operation":"return_path","close_prices":[.000001,10000000]*128,"signals_after_close":[0,1]*128})


def test_schema_is_discriminated_and_bounds_the_raw_series():
    schema=ResearchCalculationQuery.model_json_schema()
    assert schema["properties"]["calculation"]["discriminator"]["propertyName"]=="operation"
    assert schema["$defs"]["ReturnPath"]["properties"]["close_prices"]["maxItems"]==256


def test_legacy_wrapping_is_not_required_or_silently_accepted_by_new_native_tool_contract():
    from backend.app.tools.schemas import ReturnPathQuery
    supplied={"close_prices":[100,110],"signals_after_close":[0,1]}
    with pytest.raises(ValidationError) as old:
        ResearchCalculationQuery.model_validate(supplied)
    assert any(row["loc"]==("calculation",) and row["type"]=="missing" for row in old.value.errors())
    assert ReturnPathQuery.model_validate(supplied).model_dump()==supplied
    with pytest.raises(ValidationError):
        ReturnPathQuery.model_validate({"calculation":{"operation":"return_path",**supplied}})
