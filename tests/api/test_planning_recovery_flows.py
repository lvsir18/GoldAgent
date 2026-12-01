"""Synthetic provider that ignores planning in non-thinking mode; no live API."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.agent.graph import GoldAgentRuntime
from backend.app.api.app import create_app
from backend.app.api.routes import agent as routes
from backend.app.llm.gateway import OpenAICompatibleGateway
from backend.app.tools.registry import ToolRegistry
from src.settings import AppSettings


@pytest.mark.parametrize("persistent_fault", [False, True])
def test_consecutive_old_session_questions_recover_or_stay_honestly_incomplete(tmp_path, monkeypatch, persistent_fault):
    requests = []

    async def post(self, *args, **kwargs):
        payload = kwargs["json"]
        requests.append(payload)
        if payload.get("tools"):
            if persistent_fault or payload["thinking"]["type"] == "disabled":
                message = {"content": "REJECTED_SYNTHETIC_PLAN: I can explain the term directly."}
            else:
                message = {"tool_calls": [{"id": "done", "function": {
                    "name": "complete_research", "arguments": "{}"}}]}
        else:
            message = {"content": "Unrealized profit is the change in value of an open position."}
        return httpx.Response(200, json={"choices": [{"message": message,
            "finish_reason": "tool_calls" if "tool_calls" in message else "stop"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10}},
            request=httpx.Request("POST", "https://fixture.invalid"))

    def build(settings, **kwargs):
        gateway = OpenAICompatibleGateway(provider="mimo", model="fixture", api_key="synthetic",
            base_url="https://fixture.invalid")
        return GoldAgentRuntime(settings, gateway, ToolRegistry([]), kwargs.get("checkpointer"))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr(routes, "build_agent_runtime", build)
    settings = AppSettings(database={"url": f"sqlite:///{tmp_path / 'planning.db'}"},
        security={"demo_mode": True, "jwt_secret_key": "isolated-offline-test-secret"})
    expected_status = "incomplete" if persistent_fault else "completed"
    expected_calls = 2 if persistent_fault else 3
    with TestClient(create_app(settings)) as client:
        first = client.post("/api/v1/chat", json={"message": "Explain unrealized profit.", "mode": "deep"}).json()["data"]
        assert first["status"] == expected_status
        session_id = first["session_id"]
        response = client.post("/api/v1/chat/stream", json={"message": "Explain this term again.",
            "mode": "deep", "session_id": session_id})
        assert response.status_code == 200
        events = [json.loads(block.split("\ndata: ", 1)[1]) for block in response.text.split("\n\n")
            if block.startswith("event: run_finished\n")]
        assert len(events) == 1 and events[0]["status"] == expected_status
        latest = client.get("/api/v1/agent/runs").json()["data"][0]
        saved = client.get(f"/api/v1/agent/runs/{latest['id']}").json()["data"]["state"]
        for result in (first, saved):
            assert result["status"] == expected_status
            assert result["metrics"]["llm_calls"] == expected_calls
            assert result["metrics"]["tool_calls"] == 0
            assert result["metrics"]["phases"][1]["recovery_mode"] == "native_planning"
            assert result["metrics"]["usage"]["completion_tokens"] == 10 * expected_calls
            assert result["metrics"]["termination_reason"] == (
                "invalid_planning_control" if persistent_fault else "answer_completed")
        messages = client.get(f"/api/v1/sessions/{session_id}/messages").json()["data"]
        assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant"]
        assert "REJECTED_SYNTHETIC_PLAN" not in response.text + json.dumps(messages)
        assert len(requests) == 2 * expected_calls
        assert any(m["content"] == "Explain unrealized profit." for m in requests[-1]["messages"])
