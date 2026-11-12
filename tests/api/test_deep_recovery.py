"""Deep recovery through SSE and persisted history, with synthetic HTTP only."""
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


@pytest.mark.parametrize("fixed", [True, False])
def test_three_deep_turns_keep_terminal_states_and_hide_failed_drafts(tmp_path, monkeypatch, fixed):
    sent = []

    async def post(self, *args, **kwargs):
        payload = kwargs["json"]
        sent.append(payload)
        index = (len(sent) - 1) % 3
        if index == 0:
            message, finish = {"content": "READY"}, "stop"
        elif index == 2 and fixed:
            assert payload["thinking"] == {"type": "disabled"}
            message, finish = {"content": "No live evidence was queried; a current market conclusion is unavailable."}, "stop"
        else:
            message, finish = {"content": "PRIVATE_UNFINISHED_DRAFT", "reasoning_content": "PRIVATE_REASONING"}, "length"
        return httpx.Response(200, json={"choices": [{"message": message, "finish_reason": finish}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10}},
            request=httpx.Request("POST", "https://fixture.invalid"))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)

    def build(settings, **kwargs):
        gateway = OpenAICompatibleGateway(provider="mimo", model="fixture", api_key="synthetic",
            base_url="https://fixture.invalid", max_tokens=4096)
        return GoldAgentRuntime(settings, gateway, ToolRegistry([]), kwargs.get("checkpointer"))

    monkeypatch.setattr(routes, "build_agent_runtime", build)
    settings = AppSettings(database={"url": f"sqlite:///{tmp_path/'deep.db'}"},
        security={"demo_mode": True, "jwt_secret_key": "synthetic-offline-secret"})
    with TestClient(create_app(settings)) as client:
        session_id = None
        for turn in range(3):
            response = client.post("/api/v1/chat/stream", json={
                "message": "Explain the available synthetic research evidence.", "mode": "deep", "session_id": session_id})
            assert response.status_code == 200 and "event: run_finished" in response.text
            assert "PRIVATE_" not in response.text and "recovery_mode" not in response.text
            run = client.get("/api/v1/agent/runs").json()["data"][0]
            assert run["status"] == ("completed" if fixed else "incomplete")
            session_id = run["session_id"]
            state = client.get(f"/api/v1/agent/runs/{run['id']}").json()["data"]["state"]
            assert state["metrics"]["llm_calls"] == 3
            assert state["metrics"]["phases"][-1]["recovery_mode"] == "direct_answer"
            assert state["metrics"]["usage"]["completion_tokens"] == 30
            if not fixed:
                assert state["metrics"]["termination_reason"] == "truncated_synthesis"
            messages = client.get(f"/api/v1/sessions/{session_id}/messages").json()["data"]
            assert len(messages) == 2 * (turn + 1)
            assert all("PRIVATE_" not in m["content"] for m in messages)
        assert len(sent) == 9
        assert all("PRIVATE_" not in json.dumps(request) for request in sent)
