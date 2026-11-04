"""Model retries and protocol repairs consume one shared call budget."""
import httpx
import pytest

from backend.app.agent.graph import GoldAgentRuntime
from backend.app.llm import gateway as adapter
from backend.app.llm.gateway import OpenAICompatibleGateway
from backend.app.tools.registry import ToolRegistry
from src.errors import ExternalProviderError
from src.settings import AppSettings


@pytest.mark.parametrize("max_steps", [2, 3])
async def test_deep_retry_counts_calls_and_reserves_synthesis(monkeypatch, max_steps):
    calls = []

    async def post(self, *args, **kwargs):
        payload = kwargs["json"]
        calls.append(payload)
        if len(calls) == 1:
            raise httpx.ReadTimeout("synthetic")
        return httpx.Response(200, json={"choices": [{"message": {"content": "READY" if payload.get("tools") else "离线合成分析。"}, "finish_reason": "stop"}]}, request=httpx.Request("POST", "https://fixture.invalid"))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr(adapter, "RETRY_DELAY_SECONDS", 0.001)
    settings = AppSettings(agent={"research_mode": "deep", "max_steps": max_steps})
    gateway = OpenAICompatibleGateway(provider="fixture", model="fixture", api_key="synthetic", base_url="https://fixture.invalid")
    runtime = GoldAgentRuntime(settings, gateway, ToolRegistry([]))
    if max_steps == 2:
        with pytest.raises(ExternalProviderError):
            await runtime.invoke(user_message="离线分析", user_id="synthetic", session_id="synthetic")
        assert len(calls) == 1
    else:
        state = await runtime.invoke(user_message="离线分析", user_id="synthetic", session_id="synthetic")
        assert state["status"] == "completed"
        assert state["current_step"] == len(calls) == 3
        assert [p["attempts"] for p in state["performance"]] == [2, 1]
        assert len(runtime.diagnostics["model_attempts"]) == 3


@pytest.mark.parametrize("max_steps", [2, 3])
async def test_network_retry_and_protocol_repair_share_call_budget(monkeypatch, max_steps):
    calls = 0

    async def post(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("synthetic")
        content = "<tool_call><function=unregistered></function></tool_call>" if calls == 2 else "离线回答。"
        return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}, request=httpx.Request("POST", "https://fixture.invalid"))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr(adapter, "RETRY_DELAY_SECONDS", 0.001)
    runtime = GoldAgentRuntime(AppSettings(agent={"max_steps": max_steps}),
        OpenAICompatibleGateway(provider="fixture", model="fixture", api_key="synthetic", base_url="https://fixture.invalid"), ToolRegistry([]))
    state = await runtime.invoke(user_message="离线分析", user_id="synthetic", session_id="synthetic")
    assert state["current_step"] == calls == max_steps
    assert state["status"] == ("incomplete" if max_steps == 2 else "completed")
