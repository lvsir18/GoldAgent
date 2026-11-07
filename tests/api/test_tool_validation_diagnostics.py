import json

import pytest
from fastapi.testclient import TestClient
from langchain_core.tools import StructuredTool
from pydantic import BaseModel,ConfigDict

from backend.app.agent.graph import GoldAgentRuntime
from backend.app.api.app import create_app
from backend.app.api.routes import agent as routes
from backend.app.llm.base import ChatResponse,ToolCall
from backend.app.tools.registry import ToolRegistry
from src.settings import AppSettings


@pytest.mark.parametrize("mode",["quick","deep"])
def test_field_diagnostics_are_persisted_without_echoing_rejected_arguments_or_sse_internals(tmp_path,monkeypatch,mode):
    class Inputs(BaseModel):
        model_config=ConfigDict(extra="forbid")
        current_price:float
    async def price(current_price):
        return {"price":current_price,"identity":"synthetic"}
    class Gateway:
        calls=0
        async def chat(self,messages,tools=None):
            self.calls+=1
            if self.calls==1:
                return ChatResponse(tool_calls=[ToolCall("bad","fixture_price",{"PRIVATE_FIELD_CANARY":"PRIVATE_VALUE_CANARY"})])
            if self.calls==2:
                calls=[ToolCall("good","fixture_price",{"current_price":610})]
                if mode=="deep":
                    calls.append(ToolCall("done","complete_research",{}))
                return ChatResponse(tool_calls=calls)
            return ChatResponse(content="This is a synthetic research answer.")
    def build(settings,**kwargs):
        registry=ToolRegistry([StructuredTool.from_function(coroutine=price,name="fixture_price",description="synthetic",args_schema=Inputs)])
        return GoldAgentRuntime(settings,Gateway(),registry,kwargs.get("checkpointer"))
    monkeypatch.setattr(routes,"build_agent_runtime",build)
    settings=AppSettings(database={"url":f"sqlite:///{tmp_path/'validation.db'}"},security={"demo_mode":True,"jwt_secret_key":"synthetic-offline-secret"})
    with TestClient(create_app(settings)) as client:
        response=client.post("/api/v1/chat/stream",json={"message":"synthetic","mode":mode})
        assert '"status": "completed"' in response.text
        assert "tool_validation" not in response.text and "CANARY" not in response.text
        run=client.get("/api/v1/agent/runs").json()["data"][0]
        state=client.get(f"/api/v1/agent/runs/{run['id']}").json()["data"]["state"]
        metrics=state["metrics"]
        assert metrics["llm_calls"]==3 and metrics["tool_calls"]==1
        assert metrics["phases"][0]["tool_validation"][0]["stage"]=="schema"
        assert {"field":"current_price","code":"missing"} in metrics["phases"][0]["tool_validation"][0]["issues"]
        assert "CANARY" not in json.dumps(state)
