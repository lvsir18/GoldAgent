"""Evidence provenance, history limits and terminal notices, without a model."""
from copy import deepcopy
import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from backend.app.agent.context import bounded_history
from backend.app.agent.failure_notice import research_failure_notice
from backend.app.agent.synthesis import synthesis_messages, synthesis_observations


@pytest.mark.parametrize("repair", [False, True])
def test_evidence_views_keep_sources_and_sampling_limits_without_mutating_originals(repair):
    points = [{"timestamp": str(i), "close": i + 500} for i in range(200)]
    results = [
        {"tool": "get_market_history", "arguments": {"symbol": "AU0"}, "output": {"points": points,
            "metadata": {"source": "fixture", "currency": "CNY/g", "data_end": "2026-11-17"}}},
        {"tool": "retrieve_financial_knowledge", "arguments": {"query": "synthetic"}, "output": {
            "results": [{"content": "Synthetic document evidence.", "metadata": {"filename": "gold-rules.pdf", "page": 3}}]}},
        {"tool": "search_financial_news", "arguments": {"query": "synthetic"}, "output": None,
            "error": "PRIVATE_DIAGNOSTIC_CANARY"},
    ]
    messages = [SystemMessage(content="SAVED_CONTEXT: current holdings take priority over history."),
        HumanMessage(content="older holdings 100g"), AIMessage(content="old answer", additional_kwargs={"reasoning_content": "PRIVATE_REASONING"}),
        HumanMessage(content="CURRENT_INPUT: 20g; explain with the available evidence."),
        AIMessage(content="PLANNING_DRAFT", tool_calls=[{"id": "private-id", "name": "get_market_history", "args": {}}]),
        ToolMessage(content="EXECUTION_CANARY", tool_call_id="private-id"), AIMessage(content="REJECTED_DRAFT")]
    original_results, original_messages = deepcopy(results), deepcopy(messages)
    prepared, stats = synthesis_messages(messages, results, repair=repair)
    serialized = json.dumps([m.model_dump(mode="json") for m in prepared])
    assert prepared[-1].content == messages[3].content
    assert "SAVED_CONTEXT" in prepared[0].content
    assert all(s not in serialized for s in ["PRIVATE_DIAGNOSTIC", "PRIVATE_REASONING", "PLANNING_DRAFT", "EXECUTION_CANARY", "REJECTED_DRAFT", "private-id"])
    assert not any(isinstance(m, ToolMessage) or getattr(m, "tool_calls", []) for m in prepared)
    observations = synthesis_observations(prepared)
    history = observations[0]["output"]
    assert history["points"][0] == points[0] and history["points"][-1] == points[-1]
    assert len(history["points"]) == 96
    assert history["context_limits"]["points"]["original_count"] == 200
    assert history["metadata"] == results[0]["output"]["metadata"]
    assert observations[1]["output"] == results[1]["output"]
    assert observations[2]["status"] == "failed" and observations[2]["output"] is None
    assert stats["context_mode"] == ("evidence_repair" if repair else "evidence")
    assert results == original_results and messages == original_messages


@pytest.mark.parametrize("repair,limit", [(False, 10000), (True, 6000)])
def test_synthesis_history_is_bounded_and_loss_is_explicit(repair, limit):
    messages = [SystemMessage(content="policy"), HumanMessage(content="OLD_CANARY" + "x" * 16000),
        AIMessage(content="RECENT_HISTORY"), HumanMessage(content="CURRENT_QUESTION" * 2000)]
    prepared, stats = synthesis_messages(messages, [], repair=repair)
    assert stats["context_history_chars"] <= limit
    assert stats["history_omitted_messages"] == 1 and stats["history_truncated"]
    assert prepared[-1].content == messages[-1].content
    assert any(m.content == "RECENT_HISTORY" for m in prepared)
    assert "OLD_CANARY" not in str([m.content for m in prepared])
    packet = next(json.loads(m.content) for m in prepared if m.additional_kwargs.get("goldagent_evidence"))
    assert packet["context_limits"]["history_truncated"] is True


@pytest.mark.parametrize("limit", [6000, 10000, 24000])
def test_a_single_long_history_message_includes_omission_notice_within_budget(limit):
    original = [{"role": "user", "content": "x" * 30000 + "IMPORTANT_TAIL"}]
    selected = bounded_history(original, max_chars=limit)
    assert sum(len(item["content"]) for item in selected) <= limit
    assert "IMPORTANT_TAIL" in selected[0]["content"] and "omitted" in selected[0]["content"]
    assert len(original[0]["content"]) > 30000


@pytest.mark.parametrize("language", ["zh", "en"])
@pytest.mark.parametrize("issue", ["textual_tool_protocol", "truncated_synthesis", "invalid_planning_control", "invalid_tool_arguments", "empty_response", "PRIVATE_ERROR_CANARY"])
def test_failure_notice_is_specific_bilingual_and_never_echoes_internal_content(language, issue):
    notice = research_failure_notice(issue, "synthesize", language, "synthetic", [
        {"tool": "fixture", "output": {"value": 1}}, {"tool": "fixture", "error": "PRIVATE_ERROR_CANARY"}])
    assert "1" in notice and "PRIVATE_ERROR_CANARY" not in notice and "textual_tool_protocol" not in notice
    assert ("Research incomplete" if language == "en" else "本次研究未能正确完成") in notice
    if issue == "textual_tool_protocol":
        assert ("format" if language == "en" else "格式") in notice
    if issue == "truncated_synthesis":
        assert ("budget" if language == "en" else "预算") in notice
