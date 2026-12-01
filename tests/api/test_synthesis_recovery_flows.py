"""Isolated API/SSE final-answer recovery, never using production Chat."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from langchain_core.tools import StructuredTool

from backend.app.agent.graph import GoldAgentRuntime
from backend.app.api.app import create_app
from backend.app.api.routes import agent as routes
from backend.app.llm.gateway import OpenAICompatibleGateway
from backend.app.tools.registry import ToolRegistry
from src.settings import AppSettings


@pytest.mark.parametrize("persistent", [False, True])
def test_final_recovery_is_persisted_streamed_and_reset_between_questions(tmp_path, monkeypatch, persistent):
    requests, tools_executed = [], []
    final_calls = 0

    async def price():
        """Return an explicitly synthetic quote."""
        tools_executed.append(True)
        return {"price": 500, "metadata": {"source": "fixture", "source_type": "simulation", "currency": "CNY/g"}}

    def build(settings, **kwargs):
        gateway = OpenAICompatibleGateway(provider="mimo", model="fixture", api_key="synthetic", base_url="https://fixture.invalid")
        return GoldAgentRuntime(settings, gateway, ToolRegistry([StructuredTool.from_function(coroutine=price, name="fixture_price")]), kwargs.get("checkpointer"))

    async def post(self, *args, **kwargs):
        nonlocal final_calls
        payload = kwargs["json"]
        requests.append(payload)
        if payload.get("tools"):
            message = {"reasoning_content": "PRIVATE_PLANNING_CANARY", "tool_calls": [
                {"id": name, "function": {"name": name, "arguments": "{}"}} for name in ("fixture_price", "complete_research")]}
        else:
            final_calls += 1
            assert all(m["role"] != "tool" and not m.get("tool_calls") and not m.get("reasoning_content") for m in payload["messages"])
            assert "PRIVATE_PLANNING_CANARY" not in json.dumps(payload)
            packets = [json.loads(m["content"]) for m in payload["messages"] if m["role"] == "user" and m["content"].startswith('{"type":"goldagent_evidence_v1"')]
            assert len(packets) == 1 and packets[0]["observations"][0]["output"]["price"] == 500
            message = {"content": "<tool_call>REJECTED_FINAL_CANARY</tool_call>" if persistent or final_calls % 2 else "Synthetic reference: 500 CNY/g, not a live quote."}
        return httpx.Response(200, json={"choices": [{"message": message,
            "finish_reason": "tool_calls" if "tool_calls" in message else "stop"}],
            "usage": {"prompt_tokens": 20, "completion_tokens": 10}},
            request=httpx.Request("POST", "https://fixture.invalid"))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    monkeypatch.setattr(routes, "build_agent_runtime", build)
    settings = AppSettings(database={"url": f"sqlite:///{tmp_path / 'synthesis.db'}"},
        security={"demo_mode": True, "jwt_secret_key": "isolated-offline-test-secret"})
    expected = "incomplete" if persistent else "completed"
    with TestClient(create_app(settings)) as client:
        first = client.post("/api/v1/chat", json={"message": "Analyze the synthetic quote.", "mode": "deep"}).json()["data"]
        assert first["status"] == expected
        response = client.post("/api/v1/chat/stream", json={"message": "Explain the synthetic quote again.",
            "mode": "deep", "session_id": first["session_id"]})
        finished = [json.loads(block.split("\ndata: ", 1)[1]) for block in response.text.split("\n\n") if block.startswith("event: run_finished\n")]
        assert len(finished) == 1 and finished[0]["status"] == expected
        latest = client.get("/api/v1/agent/runs").json()["data"][0]
        saved = client.get(f"/api/v1/agent/runs/{latest['id']}").json()["data"]["state"]
        for result in (first, saved):
            assert result["status"] == expected
            assert result["metrics"]["llm_calls"] == 3 and result["metrics"]["tool_calls"] == 1
            assert result["metrics"]["phases"][-1]["context_mode"] == "evidence_repair"
            assert result["metrics"]["usage"]["completion_tokens"] == 30
            assert len(result["tool_results"]) == 1
            if persistent:
                assert result["metrics"]["termination_reason"] == "textual_tool_protocol"
                assert "format" in result["final_answer"]
        assert len(requests) == 6 and len(tools_executed) == 2
        assert "REJECTED_FINAL_CANARY" not in response.text + json.dumps(saved)
