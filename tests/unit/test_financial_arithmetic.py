from decimal import Decimal

import pytest
from pydantic import ValidationError

from backend.app.services.financial_arithmetic import FinancialArithmeticService
from backend.app.tools.schemas import FinancialArithmeticQuery
from evals.fixtures import fixture_tools
from evals.models import EvaluationCase
from src.settings import AppSettings


@pytest.mark.parametrize("expression,expected", [
    ("(150-120)/120*100", "25"), ("(10*600+5*630)/15", "610"),
    ("0.1+0.2", "0.3"), ("100*(1-2%)", "98"), ("（8−3）×2", "10"),
])
def test_decimal_financial_calculations_preserve_exact_values(expression, expected):
    result=FinancialArithmeticService().calculate(expression,"number")
    assert Decimal(result["decimal_value"])==Decimal(expected)
    assert result["scope"]=="arithmetic_only" and result["limitations"]


@pytest.mark.parametrize("expression", ["__import__('os')", "2**100", "1/0", "[1,2]", "price*2", "1e101", "(1+"*15+"1"+")"*15, "1+"*130+"1"])
def test_undefined_code_and_excessive_expressions_are_rejected(expression):
    with pytest.raises(ValueError):
        FinancialArithmeticService().calculate(expression,"CNY")


def test_tool_schema_rejects_unregistered_fields_and_units():
    for args in ({"expression":"1+2","unit":"trade"}, {"expression":"1+2","unit":"CNY","execute":True}):
        with pytest.raises(ValidationError): FinancialArithmeticQuery.model_validate(args)


async def test_registered_arithmetic_is_identical_for_offline_agents_and_uses_no_provider():
    tool=fixture_tools(EvaluationCase(id="math",category="test",query="synthetic"),AppSettings()).get("calculate_financial_expression")
    result=await tool.ainvoke({"expression":"(21*600+9*650)/30","unit":"CNY/g"})
    assert result["value"]==615 and result["unit"]=="CNY/g"


def test_weighted_cost_explanation_steps_are_computed_and_bounded():
    service=FinancialArithmeticService()
    result=service.calculate('(10*593+5*644)/(10+5)','CNY/g')
    assert {s['decimal_value'] for s in result['verified_steps']} >= {'5930','3220','9150','15','610'}
    for step in result['verified_steps']:
        assert service.calculate(step['expression'],'number')['decimal_value']==step['decimal_value']
    assert len(service.calculate('(1+2+3+4)*(5+6+7+8)*(9+10+11+12)','number')['verified_steps'])<=8
    assert result['verified_steps'][-1]['decimal_value']==result['decimal_value']
