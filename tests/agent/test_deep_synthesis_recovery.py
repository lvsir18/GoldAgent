"""Synthetic HTTP regressions for deep-mode truncation and planning controls."""
import json

import httpx
import pytest
from langchain_core.tools import StructuredTool

from backend.app.agent.graph import GoldAgentRuntime
from backend.app.llm.gateway import OpenAICompatibleGateway
from backend.app.tools.registry import ToolRegistry
from src.settings import AppSettings


def setup_runtime(monkeypatch, responses, max_steps=12):
    sent, executed = [], []

    async def price():
        """Return a synthetic reference price."""
        executed.append(True)
        return {"price": 500, "metadata": {"source": "fixture", "source_type": "simulation"}}

    async def post(self, *args, **kwargs):
        sent.append(kwargs["json"])
        message, finish = responses[len(sent) - 1]
        return httpx.Response(200, json={"choices": [{"message": message, "finish_reason": finish}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10}},
            request=httpx.Request("POST", "https://fixture.invalid"))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    gateway = OpenAICompatibleGateway(provider="mimo", model="fixture", api_key="synthetic",
        base_url="https://fixture.invalid", max_tokens=4096)
    tools = ToolRegistry([StructuredTool.from_function(coroutine=price, name="fixture_price")])
    runtime = GoldAgentRuntime(AppSettings(agent={"research_mode": "deep", "max_steps": max_steps}), gateway, tools)
    return runtime, sent, executed


def native_batch():
    return {"tool_calls": [{"id": name, "type": "function", "function": {
        "name": name, "arguments": "{}"}} for name in ("fixture_price", "complete_research")]}


@pytest.mark.parametrize("bad,finish", [
    ({"content": "", "reasoning_content": "PRIVATE_SYNTHETIC_REASONING"}, "length"),
    ({"content": "UNFINISHED_SYNTHETIC_DRAFT", "reasoning_content": "PRIVATE_SYNTHETIC_REASONING"}, "length"),
    ({"content": "<tool_call>unexecuted</tool_call>"}, "stop"),
])
async def test_bad_synthesis_recovers_without_thinking_or_extra_tools(monkeypatch, bad, finish):
    runtime, sent, executed = setup_runtime(monkeypatch, [
        (native_batch(), "tool_calls"), (bad, finish),
        ({"content": "Synthetic reference: 500; not a live quote."}, "stop"),
    ])
    history = [{"role": "user", "content": "Old synthetic question."},
        {"role": "assistant", "content": "Earlier synthetic research was incomplete."}] * 15
    state = await runtime.invoke(user_message="Analyze the synthetic evidence.", user_id="u", session_id="s", history=history)
    assert state["status"] == "completed"
    assert state["current_step"] == len(sent) == 3
    assert executed == [True]
    assert sent[1]["thinking"] == {"type": "enabled"}
    assert sent[2]["thinking"] == {"type": "disabled"}
    assert sent[1]["max_completion_tokens"] == sent[2]["max_completion_tokens"] == 4096
    assert "tools" not in sent[1] and "tools" not in sent[2]
    assert state["usage"]["completion_tokens"] == 30
    assert state["performance"][-1]["recovery_mode"] == "direct_answer"
    serialized = json.dumps(sent[2], ensure_ascii=False) + state["final_answer"]
    assert "UNFINISHED_SYNTHETIC_DRAFT" not in serialized
    assert "PRIVATE_SYNTHETIC_REASONING" not in serialized
    assert "<tool_call>" not in state["final_answer"]


@pytest.mark.parametrize("max_steps", [2, 3])
async def test_synthesis_recovery_cannot_loop_or_exceed_model_budget(monkeypatch, max_steps):
    bad = ({"content": "UNFINISHED_SYNTHETIC_DRAFT"}, "length")
    runtime, sent, executed = setup_runtime(monkeypatch, [(native_batch(), "tool_calls"), bad, bad], max_steps)
    state = await runtime.invoke(user_message="Synthetic evidence only.", user_id="u", session_id="s")
    assert len(sent) == state["current_step"] == max_steps
    assert executed == [True]
    assert state["status"] == "incomplete"
    assert state["termination_reason"] == "truncated_synthesis"
    assert "UNFINISHED_SYNTHETIC_DRAFT" not in state["final_answer"]


@pytest.mark.parametrize("plan", ["I will search for a quote.", "READY then invoke a tool", ""])
async def test_arbitrary_planning_prose_is_repaired_before_synthesis(monkeypatch, plan):
    runtime, sent, executed = setup_runtime(monkeypatch, [
        ({"content": plan}, "stop"), (native_batch(), "tool_calls"),
        ({"content": "Synthetic reference: 500."}, "stop"),
    ])
    state = await runtime.invoke(user_message="Analyze synthetic evidence.", user_id="u", session_id="s")
    assert state["status"] == "completed" and executed == [True]
    assert [p["phase"] for p in state["performance"]] == ["plan", "plan", "synthesize"]
    assert "tools" in sent[1]


async def test_invalid_planning_control_never_falls_through_to_synthesis(monkeypatch):
    runtime, sent, executed = setup_runtime(monkeypatch, [({"content": "Not a control signal."}, "stop")] * 2)
    state = await runtime.invoke(user_message="Synthetic question.", user_id="u", session_id="s")
    assert state["status"] == "incomplete" and executed == []
    assert state["termination_reason"] == "invalid_planning_control"
    assert len(sent) == 2 and all("tools" in r for r in sent)
