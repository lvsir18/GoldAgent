"""Synthetic provider regressions for evidence-only final-answer requests."""
import json

import pytest
from langchain_core.messages import ToolMessage
from langchain_core.tools import StructuredTool

from backend.app.agent.graph import GoldAgentRuntime
from backend.app.llm.base import ChatResponse, ToolCall
from backend.app.tools.registry import ToolRegistry
from src.settings import AppSettings


@pytest.mark.parametrize("first_failure", [None, "protocol", "length"])
@pytest.mark.parametrize("persistent", [False, True])
async def test_synthesis_removes_execution_envelopes_but_keeps_citable_evidence(first_failure, persistent):
    requests, executions = [], []
    article = {"title": "Synthetic news", "summary": "Synthetic monetary policy evidence.",
        "url": "https://example.com/synthetic-news", "published_at": "2026-11-18T00:00:00Z", "source": "fixture"}

    async def news():
        """Return synthetic news, never access an external provider."""
        executions.append(True)
        return {"articles": [article]}

    class Gateway:
        def for_phase(self, phase):
            class Phase:
                async def chat(self, messages, tools=None):
                    requests.append((phase, messages, tools))
                    if phase == "plan":
                        return ChatResponse(content="PLANNING_CANARY", reasoning_content="PRIVATE_REASONING_CANARY",
                            tool_calls=[ToolCall("news", "search_financial_news", {}), ToolCall("done", "complete_research", {})],
                            completion_tokens=5)
                    # Model-shaped failure: execution envelopes induce a textual
                    # tool attempt even though this phase has no available tools.
                    contaminated = any(isinstance(m, ToolMessage) or getattr(m, "tool_calls", []) for m in messages)
                    if contaminated or persistent or (len(requests) == 2 and first_failure == "protocol"):
                        return ChatResponse(content="<tool_call>REJECTED_CANARY</tool_call>", finish_reason="stop", completion_tokens=7)
                    if len(requests) == 2 and first_failure == "length":
                        return ChatResponse(content="REJECTED_CANARY", finish_reason="length", completion_tokens=7)
                    assert tools == []
                    combined = "\n".join(str(m.content) for m in messages)
                    assert article["url"] in combined and article["published_at"] in combined
                    assert "CURRENT_QUESTION" in combined and "SAVED_USER_CONTEXT" in combined
                    assert "PLANNING_CANARY" not in combined and "PRIVATE_REASONING_CANARY" not in combined
                    assert "REJECTED_CANARY" not in combined
                    return ChatResponse(content="Synthetic evidence supports monitoring uncertainty. https://example.com/synthetic-news", completion_tokens=11)
            return Phase()

    tools = ToolRegistry([StructuredTool.from_function(coroutine=news, name="search_financial_news")])
    runtime = GoldAgentRuntime(AppSettings(agent={"research_mode": "deep", "max_steps": 3}), Gateway(), tools)
    state = await runtime.invoke(user_message="CURRENT_QUESTION: explain the synthetic evidence.",
        user_id="synthetic", session_id="synthetic", history=[
            {"role": "user", "content": "OLDER_CANARY" + "x" * 15000},
            {"role": "assistant", "content": "Previous synthetic explanation."}],
        user_preferences={"response_language": "en", "custom_instructions": "SAVED_USER_CONTEXT"})
    assert state["status"] == ("incomplete" if persistent else "completed")
    expected_calls = 3 if persistent or first_failure else 2
    assert state["current_step"] == len(requests) == expected_calls
    assert executions == [True] and len(state["tool_results"]) == 1
    assert state["tool_results"][0]["output"]["articles"][0] == article
    assert all(not isinstance(m, ToolMessage) and not getattr(m, "tool_calls", []) and not m.additional_kwargs.get("reasoning_content")
        for _, messages, _ in requests[1:] for m in messages)
    assert "REJECTED_CANARY" not in state["final_answer"]
    if persistent:
        assert state["termination_reason"] == "textual_tool_protocol"
        assert "format" in state["final_answer"].lower()
        assert article["url"] in state["final_answer"]
    if expected_calls == 3:
        assert state["performance"][-1]["context_mode"] == "evidence_repair"
        assert requests[-1][0] == "synthesize_repair"
    assert "PLANNING_CANARY" in json.dumps([str(m.content) for m in state["messages"]])
