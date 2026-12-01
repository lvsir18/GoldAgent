"""Planning recovery must change strategy, without accepting arbitrary prose.

All HTTP responses, histories and tool evidence are synthetic.
"""
import json

import httpx
import pytest
from langchain_core.tools import StructuredTool

from backend.app.agent.graph import GoldAgentRuntime
from backend.app.llm.gateway import OpenAICompatibleGateway
from backend.app.tools.registry import ToolRegistry
from src.settings import AppSettings


def native(*names):
    return {"tool_calls": [{"id": name, "type": "function", "function": {
        "name": name, "arguments": "{}"}} for name in names]}


def setup_runtime(monkeypatch, responses, max_steps=12, fail_first=False):
    sent, executed = [], []

    async def fixture_price():
        """Return an explicitly synthetic price."""
        executed.append(True)
        return {"price": 500, "metadata": {"source": "fixture", "source_type": "simulation"}}

    async def post(self, *args, **kwargs):
        payload = kwargs["json"]
        sent.append(payload)
        if fail_first and len(sent) == 1:
            raise httpx.ConnectError("Synthetic connection failure")
        message, finish = responses[len(sent) - 1 - int(fail_first)]
        return httpx.Response(200, json={"choices": [{"message": message, "finish_reason": finish}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10}},
            request=httpx.Request("POST", "https://fixture.invalid"))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    gateway = OpenAICompatibleGateway(provider="mimo", model="fixture", api_key="synthetic",
        base_url="https://fixture.invalid", max_tokens=8192)
    runtime = GoldAgentRuntime(AppSettings(agent={"research_mode": "deep", "max_steps": max_steps}),
        gateway, ToolRegistry([StructuredTool.from_function(coroutine=fixture_price)]))
    return runtime, sent, executed


@pytest.mark.parametrize("needs_price", [False, True])
@pytest.mark.parametrize("with_history", [False, True])
async def test_plain_plan_uses_distinct_native_recovery_and_then_synthesizes(monkeypatch, needs_price, with_history):
    rejected = "REJECTED_PLANNING_DRAFT: I can answer this question directly."
    names = ("fixture_price", "complete_research") if needs_price else ("complete_research",)
    runtime, sent, executed = setup_runtime(monkeypatch, [
        ({"content": rejected, "reasoning_content": "REJECTED_PRIVATE_REASONING"}, "stop"),
        (native(*names), "tool_calls"),
        ({"content": "Synthetic reference: 500, not a live quote." if needs_price
            else "Unrealized profit is the change in value of an open position."}, "stop"),
    ])
    history = ([{"role": "user", "content": "Earlier synthetic question."},
        {"role": "assistant", "content": "An earlier synthetic request was incomplete."}] * 15) if with_history else []
    state = await runtime.invoke(user_message="Query the synthetic price." if needs_price
        else "Explain unrealized profit.", user_id="fixture", session_id="fixture", history=history)
    assert state["status"] == "completed"
    assert state["termination_reason"] == "answer_completed"
    assert state["current_step"] == len(sent) == 3
    assert executed == ([True] if needs_price else [])
    assert sent[0]["thinking"] == {"type": "disabled"}
    assert sent[1]["thinking"] == {"type": "enabled"}
    assert sent[1]["max_completion_tokens"] == 4096
    assert {t["function"]["name"] for t in sent[1]["tools"]} == {"fixture_price", "complete_research"}
    assert sent[1]["messages"][-1]["role"] == "user"
    assert "complete_research" in sent[1]["messages"][-1]["content"]
    assert "tools" not in sent[2]
    assert state["performance"][1]["recovery_mode"] == "native_planning"
    assert state["usage"]["completion_tokens"] == 30
    assert state["usage"]["prompt_tokens"] == 60
    assert "REJECTED_PLANNING_DRAFT" not in json.dumps(sent[1:]) + state["final_answer"]
    assert "REJECTED_PRIVATE_REASONING" not in json.dumps(sent[1:]) + state["final_answer"]
    assert not any(m.content == "READY" for m in state["messages"])


@pytest.mark.parametrize("bad,finish,reason", [
    ({"content": "Still ordinary planning prose."}, "stop", "invalid_planning_control"),
    (native("fixture_price", "complete_research"), "length", "truncated_plan_or_calls"),
    (native("not_registered"), "tool_calls", "unregistered_tool"),
    ({"content": "<tool_call>fixture_price</tool_call>"}, "stop", "textual_tool_protocol"),
])
async def test_failed_native_recovery_stays_incomplete_without_evidence(monkeypatch, bad, finish, reason):
    runtime, sent, executed = setup_runtime(monkeypatch, [
        ({"content": "I will fetch a price."}, "stop"), (bad, finish),
    ])
    state = await runtime.invoke(user_message="Query the synthetic price.", user_id="fixture", session_id="fixture", history=[])
    assert len(sent) == state["current_step"] == 2
    assert executed == [] and state["tool_results"] == []
    assert state["status"] == "incomplete" and state["termination_reason"] == reason
    assert "tools" in sent[1] and sent[1]["thinking"] == {"type": "enabled"}


async def test_recovery_does_not_spend_the_reserved_final_call(monkeypatch):
    runtime, sent, executed = setup_runtime(monkeypatch, [({"content": "I can explain this."}, "stop")], max_steps=2)
    state = await runtime.invoke(user_message="Explain unrealized profit.", user_id="fixture", session_id="fixture", history=[])
    assert len(sent) == state["current_step"] == 1
    assert state["status"] == "incomplete" and executed == []


async def test_planning_recovery_is_reset_between_consecutive_runs(monkeypatch):
    runtime, sent, executed = setup_runtime(monkeypatch, [
        ({"content": "I can explain this."}, "stop"), (native("complete_research"), "tool_calls"),
        ({"content": "Synthetic explanation."}, "stop"),
    ] * 2, max_steps=3)
    for _ in range(2):
        state = await runtime.invoke(user_message="Explain unrealized profit.", user_id="fixture", session_id="fixture", history=[])
        assert state["status"] == "completed" and state["current_step"] == 3
        assert state["usage"]["completion_tokens"] == 30
        assert len(runtime.diagnostics["phases"]) == 3
    assert executed == [] and len(sent) == 6
    assert sent[0]["thinking"] == sent[3]["thinking"] == {"type": "disabled"}


@pytest.mark.parametrize("max_steps", [3, 4])
async def test_transport_retry_and_control_recovery_share_budget(monkeypatch, max_steps):
    from backend.app.llm import gateway as adapter
    monkeypatch.setattr(adapter, "RETRY_DELAY_SECONDS", 0.001)
    runtime, sent, executed = setup_runtime(monkeypatch, [
        ({"content": "I can explain this."}, "stop"), (native("complete_research"), "tool_calls"),
        ({"content": "Synthetic explanation."}, "stop"),
    ], max_steps=max_steps, fail_first=True)
    state = await runtime.invoke(user_message="Explain unrealized profit.", user_id="fixture", session_id="fixture", history=[])
    expected = 2 if max_steps == 3 else 4
    assert state["current_step"] == len(sent) == expected
    assert state["status"] == ("incomplete" if max_steps == 3 else "completed")
    assert len(runtime.diagnostics["model_attempts"]) == expected
    assert executed == []


async def test_recovery_preserves_evidence_already_collected(monkeypatch):
    runtime, sent, executed = setup_runtime(monkeypatch, [
        (native("fixture_price"), "tool_calls"),
        ({"content": "There is enough evidence now."}, "stop"),
        (native("complete_research"), "tool_calls"),
        ({"content": "Synthetic reference: 500, not a live quote."}, "stop"),
    ], max_steps=4)
    state = await runtime.invoke(user_message="Analyze the synthetic quote.", user_id="fixture", session_id="fixture", history=[])
    assert state["status"] == "completed" and state["current_step"] == len(sent) == 4
    assert executed == [True] and len(state["tool_results"]) == 1
    tool_messages = [m for m in sent[2]["messages"] if m["role"] == "tool"]
    assert len(tool_messages) == 1 and json.loads(tool_messages[0]["content"])["price"] == 500
    assert state["verification_result"]["sources"][0]["source"] == "fixture"


async def test_recovery_can_continue_collection_without_forcing_completion(monkeypatch):
    runtime, sent, executed = setup_runtime(monkeypatch, [
        ({"content": "I will fetch a quote."}, "stop"),
        (native("fixture_price"), "tool_calls"),
        (native("complete_research"), "tool_calls"),
        ({"content": "Synthetic reference: 500, not a live quote."}, "stop"),
    ], max_steps=4)
    state = await runtime.invoke(user_message="Analyze the synthetic quote.", user_id="fixture", session_id="fixture", history=[])
    assert state["status"] == "completed" and state["current_step"] == len(sent) == 4
    assert executed == [True]
    assert sent[2]["thinking"] == {"type": "disabled"} and "tools" in sent[2]
