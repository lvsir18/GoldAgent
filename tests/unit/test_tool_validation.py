import json

import pytest
from langchain_core.tools import StructuredTool

from backend.app.tools.schemas import HoldingScenariosQuery
from backend.app.tools.validation import argument_diagnostic,safe_diagnostics


def tool():
    async def calculation(**inputs):
        return inputs
    return StructuredTool.from_function(coroutine=calculation,name="calculate_holding_scenarios",description="synthetic",args_schema=HoldingScenariosQuery)


@pytest.mark.parametrize("changes,field,code",[
    ({"current_price":"PRIVATE_VALUE_CANARY"},"current_price","float_parsing"),
    ({"sell_fee_rate":-.2},"sell_fee_rate","greater_than_equal"),
    ({"PRIVATE_FIELD_CANARY":"PRIVATE_VALUE_CANARY"},"[field]","extra_forbidden"),
    ({"scenario_prices":[float('inf')]},"scenario_prices.[item]","finite_number"),
])
def test_schema_errors_expose_only_known_paths_and_error_categories(changes,field,code):
    result=argument_diagnostic(tool(),{"grams":1,"average_cost":600,"current_price":610,**changes})
    assert {"field":field,"code":code} in result["issues"]
    assert "CANARY" not in json.dumps(result)
    assert safe_diagnostics([result],[tool()])==[result]


def test_unknown_fields_values_exception_messages_and_forged_diagnostics_are_removed():
    result=safe_diagnostics([{"tool":"calculate_holding_scenarios","stage":"schema","issues":[
        {"field":"PRIVATE_FIELD_CANARY","code":"missing"},
        {"field":"current_price","code":"PRIVATE_CODE_CANARY"},
        {"field":"current_price","code":"missing","input":"PRIVATE_VALUE_CANARY","msg":"PRIVATE_EXCEPTION_CANARY"}]}],[tool()])
    assert result==[{"tool":"calculate_holding_scenarios","stage":"schema","issues":[{"field":"current_price","code":"missing"}]}]
    assert safe_diagnostics([{"tool":"PRIVATE_TOOL_CANARY","stage":"schema","issues":[]}],[tool()])==[]
