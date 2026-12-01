import pytest
from langchain_core.messages import ToolMessage
from langchain_core.tools import StructuredTool

from backend.app.agent.graph import GoldAgentRuntime
from backend.app.llm.base import ChatResponse, ToolCall
from backend.app.tools.registry import ToolRegistry
from src.settings import AppSettings


QUESTION = "根据已保存的持仓和当前参考价计算盈亏；历史对话中的旧持仓不再有效。"
HOLDINGS = {"grams": 20, "average_cost": 500}
QUOTE = ToolCall("price", "get_gold_spot_price", {})
PNL = ToolCall("pnl", "analyze_portfolio", {"current_price": 525})
DONE = ToolCall("done", "complete_research", {})


def plan(*calls):
    return ChatResponse(tool_calls=list(calls), finish_reason="tool_calls")


class ScriptedGateway:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.requests = []

    async def chat(self, messages, tools):
        self.requests.append((messages, tools))
        return next(self.responses)


def build_runtime(responses, *, price_available=True, max_steps=8):
    gateway = ScriptedGateway(responses)

    async def quote():
        if not price_available:
            raise ValueError("fixture quote unavailable")
        return {"price": 525, "metadata": {"currency": "CNY/g"}}

    async def portfolio(current_price: float):
        return {"current_price": current_price, "pnl": (current_price - 500) * 20, "pnl_type": "unrealized"}

    tools = ToolRegistry([
        StructuredTool.from_function(coroutine=quote, name=QUOTE.name, description="fixture quote"),
        StructuredTool.from_function(coroutine=portfolio, name=PNL.name, description="fixture PnL"),
    ])
    settings = AppSettings(agent={"research_mode": "deep", "max_steps": max_steps, "max_tool_retries": 0})
    return GoldAgentRuntime(settings, gateway, tools), gateway


@pytest.mark.parametrize("ending", ["batched", "ready", "standalone", "parallel"])
async def test_saved_holding_completion_waits_for_price_then_calculation(ending):
    first = {
        "batched": [plan(QUOTE, DONE)],
        "ready": [plan(QUOTE), ChatResponse(content="READY")],
        "standalone": [plan(DONE), plan(QUOTE)],
        "parallel": [plan(QUOTE, PNL, DONE)],
    }[ending]
    runtime, gateway = build_runtime([*first, plan(PNL, DONE), ChatResponse(content="未实现盈亏：500 元。")])
    answers = await runtime.invoke(user_message=QUESTION, user_id="fixture", session_id="s", portfolio_context=HOLDINGS)
    assert answers["status"] == "completed"
    assert answers["current_step"] == len(first) + 2
    assert answers["tool_results"][-1]["tool"] == "analyze_portfolio"
    assert answers["tool_results"][-1]["output"]["pnl"] == 500
    assert answers["performance"][len(first)]["portfolio_followup"] == "calculation"
    messages, tools = gateway.requests[len(first)]
    assert {tool.name for tool in tools} >= {PNL.name}
    assert "current_price" in messages[0].content
    assert any(isinstance(message, ToolMessage) and '"price":525' in message.content for message in messages)
    assert not gateway.requests[-1][1]


@pytest.mark.parametrize("failure", ["ignores_followup", "wrong_price", "quote_unavailable", "budget"])
async def test_saved_holding_missing_evidence_stays_incomplete(failure):
    response = {
        "ignores_followup": ChatResponse(content="READY"),
        "wrong_price": plan(ToolCall("wrong", PNL.name, {"current_price": 600}), DONE),
        "quote_unavailable": plan(DONE),
        "budget": None,
    }[failure]
    runtime, gateway = build_runtime([plan(QUOTE, DONE), *([response] if response else [])],
        price_available=failure != "quote_unavailable", max_steps=2 if failure == "budget" else 8)
    state = await runtime.invoke(user_message=QUESTION, user_id="fixture", session_id="s", portfolio_context=HOLDINGS)
    assert state["status"] == "incomplete"
    assert state["termination_reason"] == "portfolio_evidence_missing"
    assert "无法完成" in state["final_answer"]
    assert all(tools for _, tools in gateway.requests)


@pytest.mark.parametrize("question,holdings", [
    ("什么是浮动盈亏？", HOLDINGS),
    ("按我已保存的持仓，以 600 元/克这个假设价格计算盈亏。", HOLDINGS),
    (QUESTION, None),
])
async def test_unrelated_or_missing_holdings_can_finish_without_a_quote(question, holdings):
    runtime, gateway = build_runtime([plan(DONE), ChatResponse(content="请确认计算需要的资料。")])
    state = await runtime.invoke(user_message=question, user_id="fixture", session_id="s", portfolio_context=holdings)
    assert state["status"] == "completed"
    assert len(gateway.requests) == 2 and not gateway.requests[-1][1]


async def test_already_ordered_calculation_needs_no_extra_planning_call():
    runtime, gateway = build_runtime([plan(QUOTE), plan(PNL, DONE), ChatResponse(content="未实现盈亏：500 元。")])
    state = await runtime.invoke(user_message=QUESTION, user_id="fixture", session_id="s", portfolio_context=HOLDINGS)
    assert state["status"] == "completed" and len(gateway.requests) == 3
