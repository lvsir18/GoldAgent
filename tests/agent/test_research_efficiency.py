import json

import pytest
from langchain_core.messages import ToolMessage
from langchain_core.tools import StructuredTool
from pydantic import BaseModel

from backend.app.agent.graph import GoldAgentRuntime
from backend.app.llm.base import ChatResponse, ToolCall
from backend.app.tools.registry import ToolRegistry
from src.settings import AppSettings


class Query(BaseModel):
    query: str


@pytest.mark.parametrize("empty",[False,True])
@pytest.mark.parametrize("mode",["quick","deep"])
@pytest.mark.parametrize("repair",[False,True])
async def test_rephrased_search_without_new_evidence_leaves_a_synthesis_and_repair_slot(empty,mode,repair):
    phases=[]
    planning="quick" if mode=="quick" else "plan"
    synthesis="quick_synthesize" if mode=="quick" else "synthesize"
    synthesis_repair="synthesize_repair" if mode=="deep" else synthesis
    async def search(query):
        return {"query":query,"results":[] if empty else [{"document_id":"d","chunk_id":"c","content":"Only this evidence.","metadata":{"filename":"rules.md","page":1}}]}
    class Gateway:
        def for_phase(self,phase):
            class Phase:
                async def chat(self,messages,tools=None):
                    phases.append(phase)
                    if len(phases)<=2:
                        return ChatResponse(tool_calls=[ToolCall(str(len(phases)),"retrieve_financial_knowledge",{"query":f"rephrased {len(phases)}"})])
                    assert phase==(synthesis_repair if repair and len(phases)==4 else synthesis) and tools==[]
                    if repair and len(phases)==3:
                        return ChatResponse(content="<tool_call>invalid</tool_call>")
                    return ChatResponse(content="现有资料不足，不能补造缺失信息。" if empty else "根据现有资料完成分析。")
            return Phase()
    tool=StructuredTool.from_function(coroutine=search,name="retrieve_financial_knowledge",description="synthetic",args_schema=Query)
    state=await GoldAgentRuntime(AppSettings(agent={"research_mode":mode,"max_steps":4}),Gateway(),ToolRegistry([tool])).invoke(user_message="Review provided report",user_id="u",session_id="s")
    assert phases==[planning,planning,synthesis]+([synthesis_repair] if repair else [])
    assert state["status"]=="completed" and state["current_step"]==3+int(repair)
    assert state["synthesis_reason"]=="knowledge_no_new_evidence"
    assert state["termination_reason"]=="answer_completed"


async def test_changed_evidence_is_not_misclassified_as_a_rephrased_loop():
    calls=[]
    async def search(query):
        return {"results":[{"document_id":"d","chunk_id":"c","content":query,"metadata":{"filename":"rules.md","page":1}}]}
    class Gateway:
        def for_phase(self,phase):
            class Phase:
                async def chat(self,messages,tools=None):
                    calls.append(phase)
                    if len(calls)<3:
                        return ChatResponse(tool_calls=[ToolCall(str(len(calls)),"retrieve_financial_knowledge",{"query":f"new evidence {len(calls)}"})])
                    assert phase=="quick" and tools
                    return ChatResponse(content="两份不同版本已取得。")
            return Phase()
    tool=StructuredTool.from_function(coroutine=search,name="retrieve_financial_knowledge",description="synthetic",args_schema=Query)
    state=await GoldAgentRuntime(AppSettings(agent={"research_mode":"quick","max_steps":4}),Gateway(),ToolRegistry([tool])).invoke(user_message="Compare two versions",user_id="u",session_id="s")
    assert state["status"]=="completed" and calls==["quick"]*3


async def test_invalid_response_retains_a_safe_terminal_reason_without_hidden_text():
    class Gateway:
        async def chat(self,*args):
            return ChatResponse(content="<tool_call>invalid</tool_call>",reasoning_content="PRIVATE_DIAGNOSTIC_CANARY")
    runtime=GoldAgentRuntime(AppSettings(agent={"max_steps":2}),Gateway(),ToolRegistry([]))
    state=await runtime.invoke(user_message="synthetic",user_id="u",session_id="s")
    assert state["status"]=="incomplete"
    assert state["termination_reason"]=="textual_tool_protocol"
    assert runtime.diagnostics["termination_reason"]=="textual_tool_protocol"
    assert "PRIVATE_DIAGNOSTIC_CANARY" not in str(runtime.diagnostics)


async def test_native_research_calculation_schema_service_and_tool_context_work_together():
    from evals.agent_comparison import ComparisonCase, comparison_tools
    settings=AppSettings(agent={"max_steps":4})
    tools=comparison_tools(ComparisonCase(id="calculation",category="test",query="synthetic"),settings)
    class Gateway:
        async def chat(self,messages,tools=None):
            results=[m for m in messages if isinstance(m,ToolMessage)]
            if not results:
                return ChatResponse(tool_calls=[ToolCall("math","calculate_return_path",{
                    "close_prices":[100,110,99,108.9],"signals_after_close":[0,1,0,1]})])
            result=json.loads(results[-1].content)["results"]
            assert result["same_day_biased_return"]==.21
            assert result["lagged_reference_return"]==-.1
            return ChatResponse(content="合成路径：有偏复利21%，滞后收盘参考-10%，不是可成交回测。")
    state=await GoldAgentRuntime(settings,Gateway(),tools).invoke(user_message="审计所给路径",user_id="u",session_id="s")
    assert state["status"]=="completed" and state["current_step"]==2
    assert [row["tool"] for row in state["tool_results"]]==["calculate_return_path"]
    assert state["tool_results"][0]["error"] is None


def test_knowledge_fingerprints_ignore_order_but_preserve_content_and_version_changes():
    from backend.app.agent.graph import _knowledge_evidence_keys
    def observation(chunks,error=None):
        return [{"tool":"retrieve_financial_knowledge","output":{"results":chunks},"error":error}]
    original=[{"chunk_id":"a","content":"rules","metadata":{"version":"1"}},{"chunk_id":"b","content":"report","metadata":None}]
    keys=_knowledge_evidence_keys(observation(original))
    assert keys==_knowledge_evidence_keys(observation(original[::-1]))
    assert keys!=_knowledge_evidence_keys(observation([{**original[0],"metadata":{"version":"2"}},original[1]]))
    assert keys!=_knowledge_evidence_keys(observation([{**original[0],"content":"updated rules"},original[1]]))
    assert not _knowledge_evidence_keys(observation(original,error="unavailable"))


async def test_forced_synthesis_does_not_leak_into_the_next_turn_on_the_same_runtime():
    turn=0
    phases=[]
    async def search(query):
        return {"results":[]}
    class Gateway:
        def for_phase(self,phase):
            class Phase:
                async def chat(self,messages,tools=None):
                    phases.append(phase)
                    if turn==0 and len(phases)<=2:
                        return ChatResponse(tool_calls=[ToolCall(str(len(phases)),"retrieve_financial_knowledge",{"query":str(len(phases))})])
                    return ChatResponse(content="资料不足。" if turn==0 else "黄金是一种贵金属。")
            return Phase()
    tool=StructuredTool.from_function(coroutine=search,name="retrieve_financial_knowledge",description="synthetic",args_schema=Query)
    runtime=GoldAgentRuntime(AppSettings(agent={"max_steps":4}),Gateway(),ToolRegistry([tool]))
    first=await runtime.invoke(user_message="search",user_id="u",session_id="s")
    assert first["synthesis_reason"]=="knowledge_no_new_evidence"
    turn=1
    second=await runtime.invoke(user_message="What is gold?",user_id="u",session_id="s")
    assert phases[-1]=="quick" and second["synthesis_reason"] is None
    assert second["tool_results"]==[] and second["current_step"]==1
    assert "synthesis_reason" not in runtime.diagnostics


@pytest.mark.parametrize("prior_failed",[False,True])
async def test_failed_knowledge_requests_are_not_counted_as_successfully_empty_evidence(prior_failed):
    from langchain_core.messages import AIMessage
    async def search(query):
        if not prior_failed:
            raise RuntimeError("synthetic unavailable")
        return {"results":[]}
    tool=StructuredTool.from_function(coroutine=search,name="retrieve_financial_knowledge",description="synthetic",args_schema=Query)
    runtime=GoldAgentRuntime(AppSettings(agent={"max_tool_retries":0}),object(),ToolRegistry([tool]))
    result=await runtime._execute_tools({"messages":[AIMessage(content="",tool_calls=[{
        "id":"new","name":"retrieve_financial_knowledge","args":{"query":"rephrased"},"type":"tool_call"}])],
        "tool_results":[{"tool":"retrieve_financial_knowledge","arguments":{"query":"original"},
                         "output":None if prior_failed else {"results":[]},"error":"failed" if prior_failed else None}]})
    assert result["force_synthesis"] is False and result["synthesis_reason"] is None
