"""Synthetic HTTP responses exercise the wire schema, validation and actual service."""
import json

import httpx
import pytest
from langchain_core.tools import StructuredTool
from pydantic import BaseModel

from backend.app.agent.graph import GoldAgentRuntime
from backend.app.llm.gateway import OpenAICompatibleGateway, _tool_payload
from backend.app.tools.registry import ToolRegistry
from evals.agent_comparison import ComparisonCase, comparison_tools
from src.settings import AppSettings


@pytest.mark.parametrize("name,args,result_key,expected",[
    ("calculate_holding_scenarios",{"grams":30,"average_cost":600,"current_price":610,"sell_fee_rate":.002},"current",263.4),
    ("calculate_return_path",{"close_prices":[100,110,99,108.9],"signals_after_close":[0,1,0,1]},"lagged_reference_return",-.1),
    ("compare_reported_model_errors",{"requested_origins":25,"common_origins":20,"naive_completed_origins":25,
        "price_completed_origins":25,"candidate_completed_origins":20,"naive_mae":.025,"price_mae":.029,
        "candidate_mae":.027,"common_cohort_declared":True},"candidate_mae_change_vs_naive_pct",8),
])
async def test_each_calculation_has_a_direct_wire_contract_and_executes(name,args,result_key,expected,monkeypatch):
    settings=AppSettings(agent={"max_steps":4})
    registry=comparison_tools(ComparisonCase(id="wire",category="test",query="synthetic"),settings)
    parameters=_tool_payload(registry.get(name))["function"]["parameters"]
    wire=json.dumps(parameters)
    assert all(key in parameters["properties"] for key in args)
    assert not any(key in wire for key in ('"$ref"','"oneOf"','"discriminator"','"calculation"'))
    calls=0
    async def post(self,url,**kwargs):
        nonlocal calls
        calls+=1
        if calls==1:
            selected=next(t for t in kwargs["json"]["tools"] if t["function"]["name"]==name)
            assert selected["function"]["parameters"]==parameters
            message={"tool_calls":[{"id":"calc","function":{"name":name,"arguments":json.dumps(args)}}]}
        else:
            observations=[m for m in kwargs["json"]["messages"] if m["role"]=="tool"]
            result=json.loads(observations[-1]["content"])["results"][result_key]
            actual=result["hypothetical_net_pnl"] if result_key=="current" else result
            assert actual==pytest.approx(expected)
            message={"content":"Synthetic calculation completed with explicit limitations."}
        return httpx.Response(200,json={"choices":[{"message":message,"finish_reason":"tool_calls" if calls==1 else "stop"}]},request=httpx.Request("POST",url))
    monkeypatch.setattr(httpx.AsyncClient,"post",post)
    gateway=OpenAICompatibleGateway(provider="fixture",model="fixture",api_key="synthetic",base_url="https://fixture.invalid")
    state=await GoldAgentRuntime(settings,gateway,registry).invoke(user_message="synthetic",user_id="u",session_id="s")
    assert state["status"]=="completed" and state["current_step"]==calls==2
    assert state["tool_results"][0]["error"] is None


@pytest.mark.parametrize("mode",["quick","deep"])
async def test_schema_repair_names_the_missing_field_without_echoing_input_values(mode,monkeypatch):
    class Inputs(BaseModel):
        current_price: float
    executed=[]
    async def calculate(current_price):
        executed.append(current_price)
        return {"synthetic":True}
    tool=StructuredTool.from_function(coroutine=calculate,name="fixture_price",description="synthetic",args_schema=Inputs)
    calls=0
    async def post(self,url,**kwargs):
        nonlocal calls
        calls+=1
        if calls==1:
            message={"tool_calls":[{"id":"bad","function":{"name":"fixture_price","arguments":json.dumps({"private_note":"PRIVATE_VALUE_CANARY"})}}]}
        elif calls==2:
            system=kwargs["json"]["messages"][0]["content"]
            assert "current_price" in system and "missing" in system
            assert "PRIVATE_VALUE_CANARY" not in system and "private_note" not in system
            message={"tool_calls":[{"id":"good","function":{"name":"fixture_price","arguments":'{"current_price":610}'}}]}
            if mode=="deep":
                message["tool_calls"].append({"id":"done","function":{"name":"complete_research","arguments":"{}"}})
        else:
            message={"content":"Synthetic answer."}
        return httpx.Response(200,json={"choices":[{"message":message,"finish_reason":"tool_calls" if calls<3 else "stop"}]},request=httpx.Request("POST",url))
    monkeypatch.setattr(httpx.AsyncClient,"post",post)
    runtime=GoldAgentRuntime(AppSettings(agent={"research_mode":mode,"max_steps":4}),
        OpenAICompatibleGateway(provider="fixture",model="fixture",api_key="synthetic",base_url="https://fixture.invalid"),ToolRegistry([tool]))
    state=await runtime.invoke(user_message="synthetic",user_id="u",session_id="s")
    assert state["status"]=="completed" and state["current_step"]==calls==3
    assert executed==[610]
    error=runtime.diagnostics["phases"][0]["tool_validation"][0]
    assert error["stage"]=="schema" and {"field":"current_price","code":"missing"} in error["issues"]
    assert "PRIVATE_VALUE_CANARY" not in json.dumps(runtime.diagnostics)


@pytest.mark.parametrize("arguments,code",[('{"private":"PRIVATE_JSON_CANARY"',"invalid_json"),('[]',"dict_type")])
async def test_json_argument_failure_is_distinct_from_schema_failure_and_stays_bounded(arguments,code,monkeypatch):
    settings=AppSettings(agent={"max_steps":2})
    registry=comparison_tools(ComparisonCase(id="json",category="test",query="synthetic"),settings)
    async def post(self,url,**kwargs):
        message={"tool_calls":[{"id":"bad","function":{"name":"calculate_return_path","arguments":arguments}}]}
        return httpx.Response(200,json={"choices":[{"message":message,"finish_reason":"tool_calls"}]},request=httpx.Request("POST",url))
    monkeypatch.setattr(httpx.AsyncClient,"post",post)
    runtime=GoldAgentRuntime(settings,OpenAICompatibleGateway(provider="fixture",model="fixture",api_key="synthetic",base_url="https://fixture.invalid"),registry)
    state=await runtime.invoke(user_message="synthetic",user_id="u",session_id="s")
    assert state["status"]=="incomplete" and state["current_step"]==2
    assert not state["tool_results"]
    issue=runtime.diagnostics["phases"][0]["tool_validation"][0]
    assert issue["stage"]=="json_arguments" and issue["issues"]==[{"field":"$","code":code}]
    assert "PRIVATE_JSON_CANARY" not in json.dumps(runtime.diagnostics)
