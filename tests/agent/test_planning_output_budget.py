"""Bounded planning recovery with synthetic model responses and tool evidence."""
from pathlib import Path

import httpx
import pytest
import yaml
from langchain_core.tools import StructuredTool

from backend.app.agent.graph import GoldAgentRuntime
from backend.app.llm.gateway import OpenAICompatibleGateway
from backend.app.tools.registry import ToolRegistry
from evals.budget import Budget, BudgetExceeded, MeteredGateway
from src.settings import AgentSettings, AppSettings


def gateway(max_tokens=4096):
    return OpenAICompatibleGateway(provider="mimo", model="fixture", api_key="synthetic",
        base_url="https://fixture.invalid", max_tokens=max_tokens)


def test_planning_defaults_match_repository_config():
    config = yaml.safe_load((Path(__file__).resolve().parents[2] / "config.yaml").read_text(encoding="utf-8"))
    assert AgentSettings().planning_max_tokens == config["agent"]["planning_max_tokens"] == 2048


@pytest.mark.parametrize("max_tokens", [1600, 4096, 8192])
def test_repair_budget_is_capped_and_does_not_enable_thinking(max_tokens):
    repair = gateway(max_tokens).for_phase("plan_repair")
    payload = repair._payload([], [])
    assert payload["max_completion_tokens"] == min(max_tokens, 4096)
    assert payload["thinking"] == {"type": "disabled"}


@pytest.mark.parametrize("max_tokens", [1600, 4096, 8192])
def test_control_repair_has_bounded_reasoning_and_visible_output(max_tokens):
    repair = gateway(max_tokens).for_phase("plan_control_repair")
    payload = repair._payload([], [])
    assert payload["max_completion_tokens"] == min(max_tokens, 4096)
    assert payload["thinking"] == {"type": "enabled"}
    assert "temperature" not in payload


@pytest.mark.parametrize("issue", ["length", "invalid_arguments_length", "protocol", "repeated_length"])
async def test_planning_repair_expands_only_after_length_and_never_executes_truncated_calls(monkeypatch, issue):
    requests, executions = [], []

    async def fixture_price():
        """Return a synthetic price, never a live quote."""
        executions.append(True)
        return {"price": 500, "metadata": {"source": "fixture", "source_type": "simulation"}}

    async def post(self, *args, **kwargs):
        payload = kwargs["json"]
        requests.append(payload)
        call = {"id": "price", "function": {"name": "fixture_price", "arguments": "{}"}}
        finish = "stop"
        if len(requests) == 1:
            finish = "stop" if issue == "protocol" else "length"
            if issue == "invalid_arguments_length":
                call["function"]["arguments"] = '{"incomplete":'
            message = {"content": "<tool_call>unexecuted</tool_call>"} if issue == "protocol" else {"tool_calls": [call]}
        elif len(requests) == 2 and issue == "repeated_length":
            message, finish = {"tool_calls": [call]}, "length"
        elif len(requests) == 2:
            message, finish = {"tool_calls": [call, {"id": "done", "function": {"name": "complete_research", "arguments": "{}"}}]}, "tool_calls"
        else:
            message = {"content": "离线合成资料分析，参考价格为500。"}
        return httpx.Response(200, json={"choices": [{"message": message, "finish_reason": finish}]},
            request=httpx.Request("POST", "https://fixture.invalid"))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    runtime = GoldAgentRuntime(AppSettings(agent={"research_mode": "deep"}), gateway(),
        ToolRegistry([StructuredTool.from_function(coroutine=fixture_price)]))
    state = await runtime.invoke(user_message="分析离线资料", user_id="fixture", session_id="fixture")
    expected_repair = 2048 if issue == "protocol" else 4096
    assert [r["max_completion_tokens"] for r in requests[:2]] == [2048, expected_repair]
    assert [p["max_tokens"] for p in state["performance"][:2]] == [2048, expected_repair]
    assert all(r["thinking"] == {"type": "disabled"} for r in requests[:2])
    assert state["current_step"] == len(requests)
    if issue == "repeated_length":
        assert len(requests) == 2 and executions == []
        assert state["status"] == "incomplete"
    else:
        assert len(requests) == 3 and executions == [True]
        assert state["status"] == "completed"


async def test_length_repair_does_not_spend_the_reserved_final_call(monkeypatch):
    sent = []

    async def post(self, *args, **kwargs):
        sent.append(kwargs["json"]["max_completion_tokens"])
        return httpx.Response(200, json={"choices": [{"message": {"content": "unfinished"}, "finish_reason": "length"}]},
            request=httpx.Request("POST", "https://fixture.invalid"))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    runtime = GoldAgentRuntime(AppSettings(agent={"research_mode": "deep", "max_steps": 2}), gateway(), ToolRegistry([]))
    state = await runtime.invoke(user_message="离线分析", user_id="fixture", session_id="fixture")
    assert sent == [2048]
    assert state["status"] == "incomplete"
    assert state["current_step"] == 1
    assert state["tool_results"] == []


@pytest.mark.parametrize("phase", ["plan_repair", "plan_control_repair"])
async def test_metered_repair_reserves_the_larger_output_cap_before_sending(monkeypatch, phase):
    sent = []

    async def post(self, *args, **kwargs):
        sent.append(kwargs["json"]["max_completion_tokens"])
        return httpx.Response(200, json={"choices": [{"message": {"content": "offline"}}]},
            request=httpx.Request("POST", "https://fixture.invalid"))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    metered = MeteredGateway(gateway(), Budget(max_output_tokens=6000))
    await metered.for_phase("plan").chat([])
    with pytest.raises(BudgetExceeded):
        await metered.for_phase(phase).chat([])
    assert sent == [2048]
    assert metered.budget.calls == 1
