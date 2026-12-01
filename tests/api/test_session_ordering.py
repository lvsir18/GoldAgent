import pytest
from fastapi.testclient import TestClient

from backend.app.agent.graph import GoldAgentRuntime
from backend.app.api.app import create_app
from backend.app.api.routes import agent as routes
from backend.app.llm.base import ChatResponse
from backend.app.tools.registry import ToolRegistry
from src.settings import AppSettings


@pytest.mark.parametrize("failed", [False, True])
def test_continuing_an_old_session_moves_it_first_even_when_model_fails(tmp_path, monkeypatch, failed):
    should_fail = False

    class OfflineGateway:
        async def chat(self, messages, tools=None):
            if should_fail:
                raise RuntimeError("synthetic model failure")
            return ChatResponse(content="离线测试回答。")

    monkeypatch.setattr(routes, "build_agent_runtime", lambda settings, **kwargs:
        GoldAgentRuntime(settings, OfflineGateway(), ToolRegistry([]), kwargs.get("checkpointer")))
    settings = AppSettings(database={"url": f"sqlite:///{tmp_path / 'ordering.db'}"}, security={"demo_mode": True})
    with TestClient(create_app(settings)) as client:
        old = client.post("/api/v1/sessions", json={"title": "旧会话"}).json()["data"]["id"]
        client.post("/api/v1/chat", json={"message": "首次离线问题", "session_id": old})
        newer = client.post("/api/v1/sessions", json={"title": "新会话"}).json()["data"]["id"]
        assert [item["id"] for item in client.get("/api/v1/sessions").json()["data"]] == [newer, old]
        client.get(f"/api/v1/sessions/{old}/messages")
        assert [item["id"] for item in client.get("/api/v1/sessions").json()["data"]] == [newer, old]
        should_fail = failed
        response = client.post("/api/v1/chat/stream", json={"message": "继续离线对话", "session_id": old})
        assert ("event: error" if failed else "event: run_finished") in response.text
        ordered = client.get("/api/v1/sessions").json()["data"]
        assert [item["id"] for item in ordered] == [old, newer]
        assert ordered[0]["updated_at"] > ordered[1]["updated_at"]
