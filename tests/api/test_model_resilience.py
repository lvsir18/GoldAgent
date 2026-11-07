"""Isolated old-session, failure and cancellation regressions."""
import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.tools import StructuredTool
from sqlalchemy import select

from backend.app.agent.graph import GoldAgentRuntime
from backend.app.api.app import create_app
from backend.app.api.routes import agent as routes
from backend.app.db.models import AgentRun
from backend.app.db.repositories import DEMO_USER_ID
from backend.app.llm import gateway as adapter
from backend.app.llm.gateway import OpenAICompatibleGateway
from backend.app.tools.registry import ToolRegistry
from src.settings import AppSettings
from src.errors import ExternalProviderError


def settings_for(tmp_path):
    return AppSettings(database={"url": f"sqlite:///{tmp_path / 'resilience.db'}"},
        security={"demo_mode": True, "jwt_secret_key": "isolated-offline-test-secret"})


def install_runtime(monkeypatch):
    async def fixture_price():
        """Return explicitly synthetic evidence."""
        return {"price": 500, "metadata": {"source_type": "simulation", "source": "fixture"}}

    def build(settings, **kwargs):
        gateway = OpenAICompatibleGateway(provider="fixture", model="fixture", api_key="synthetic",
            base_url="https://fixture.invalid", timeout_seconds=0.02)
        registry = ToolRegistry([StructuredTool.from_function(coroutine=fixture_price)])
        return GoldAgentRuntime(settings, gateway, registry, kwargs.get("checkpointer"))

    monkeypatch.setattr(routes, "build_agent_runtime", build)
    monkeypatch.setattr(adapter, "RETRY_DELAY_SECONDS", 0.001)


def test_old_session_preserves_history_and_recovers_after_model_timeout(tmp_path, monkeypatch):
    install_runtime(monkeypatch)
    failing = False
    requests = []

    async def post(self, *args, **kwargs):
        payload = kwargs["json"]
        requests.append(payload)
        request = httpx.Request("POST", "https://fixture.invalid")
        if any(t["function"]["name"] == "complete_research" for t in payload.get("tools", [])):
            message = {"tool_calls": [
                {"id": "price", "function": {"name": "fixture_price", "arguments": "{}"}},
                {"id": "done", "function": {"name": "complete_research", "arguments": "{}"}},
            ]}
        elif failing:
            raise httpx.ReadTimeout("PRIVATE_SYNTHETIC_DIAGNOSTIC", request=request)
        else:
            message = {"content": "这是合成资料的离线回答。"}
        return httpx.Response(200, json={"choices": [{"message": message, "finish_reason": "tool_calls" if "tool_calls" in message else "stop"}]}, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    with TestClient(create_app(settings_for(tmp_path))) as client:
        initial = client.post("/api/v1/chat", json={"message": "旧问题"}).json()["data"]
        session_id = initial["session_id"]
        failing = True
        response = client.post("/api/v1/chat/stream", json={"message": "模拟超时问题", "mode": "deep", "session_id": session_id})
        assert "MODEL_TIMEOUT" in response.text
        assert "event: run_finished" not in response.text
        assert "PRIVATE_SYNTHETIC_DIAGNOSTIC" not in response.text
        assert "model_retry" in response.text
        latest = client.get("/api/v1/agent/runs").json()["data"][0]
        assert latest["status"] == "failed"
        state = client.get(f"/api/v1/agent/runs/{latest['id']}").json()["data"]["state"]
        assert state["error_code"] == "MODEL_TIMEOUT"
        metrics = state["metrics"]
        assert metrics["llm_calls"] == 3
        assert metrics["tool_calls"] == 1
        assert metrics["tools"][0]["success"] is True
        assert metrics["phases"][-1]["phase"] == "synthesize"
        assert metrics["phases"][-1]["status"] == "failed"
        assert metrics["phases"][-1]["attempts"] == 2
        assert metrics["duration_ms"] > 0
        assert metrics["usage_complete"] is False
        assert metrics["termination_reason"] == "request_or_runtime_error"
        assert metrics["synthesis_reason"] == "explicit_completion"
        messages = client.get(f"/api/v1/sessions/{session_id}/messages").json()["data"]
        assert [m["role"] for m in messages] == ["user", "assistant", "user"]
        assert messages[0]["content"] == "旧问题"
        assert messages[-1]["content"] == "模拟超时问题"
        assert requests[-1] == requests[-2]
        failing = False
        result = client.post("/api/v1/chat", json={"message": "继续离线研究", "mode": "deep", "session_id": session_id}).json()["data"]
        assert result["status"] == "completed"
        assert result["metrics"]["llm_calls"] == 2
        assert result["metrics"]["termination_reason"] == "answer_completed"
        assert result["metrics"]["synthesis_reason"] == "explicit_completion"
        assert all(a["status"] == "completed" for a in result["metrics"]["model_attempts"])
        assert any(m["content"] == "旧问题" for m in requests[-1]["messages"])
        assert sum(m["content"] == "模拟超时问题" for m in requests[-1]["messages"]) == 1


async def test_cancelled_run_is_saved_without_retry_or_assistant_answer(tmp_path, monkeypatch):
    install_runtime(monkeypatch)
    entered = asyncio.Event()
    calls = 0

    async def post(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        entered.set()
        await asyncio.sleep(10)

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    app = create_app(settings_for(tmp_path))
    async with app.router.lifespan_context(app):
        task = asyncio.create_task(routes._run(SimpleNamespace(app=app), routes.ChatRequest(message="取消合成任务"), app.state.database, DEMO_USER_ID))
        await asyncio.wait_for(entered.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        async with app.state.database.session() as session:
            run = await session.scalar(select(AgentRun))
            assert run.status == "cancelled"
            assert run.state["error_code"] == "AGENT_RUN_CANCELLED"
            assert run.state["metrics"]["model_attempts"][0]["status"] == "cancelled"
            assert run.state["metrics"]["llm_calls"] == calls == 1
            assert run.state["metrics"]["termination_reason"] == "cancelled"


@pytest.mark.parametrize("error, code", [(TimeoutError("synthetic run deadline"), "AGENT_RUN_TIMEOUT"), (RuntimeError("PRIVATE_DIAGNOSTIC"), "AGENT_RUN_FAILED")])
def test_sse_error_codes_are_safe_and_never_signal_completion(tmp_path, monkeypatch, error, code):
    async def failed(*args, **kwargs):
        raise error

    monkeypatch.setattr(routes, "_run", failed)
    with TestClient(create_app(settings_for(tmp_path))) as client:
        response = client.post("/api/v1/chat/stream", json={"message": "合成故障"})
        assert code in response.text
        assert "PRIVATE_DIAGNOSTIC" not in response.text
        assert "event: run_finished" not in response.text


@pytest.mark.parametrize("status", [401, 403, 429, 503])
def test_provider_authentication_errors_are_distinguished_from_outages(status):
    error = ExternalProviderError("fixture", "PRIVATE_SYNTHETIC_DIAGNOSTIC")
    error.details.update(kind="unavailable", http_status=status)
    code, message = routes.public_run_failure(error)
    assert code == ("CONFIGURATION_ERROR" if status in {401, 403} else "MODEL_UNAVAILABLE")
    assert "PRIVATE_SYNTHETIC_DIAGNOSTIC" not in message
