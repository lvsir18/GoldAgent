"""The workflow oracle follows the same phase protocol as a live provider."""
from pathlib import Path

import pytest

from backend.app.agent.graph import GoldAgentRuntime
from evals.fixtures import fixture_tools
from evals.replay import ReplayGateway
from evals.reporting import load_cases
from src.settings import AppSettings


CASES = {case.id: case for case in load_cases(
    Path(__file__).resolve().parents[2] / "evals/datasets/goldagent_cases.jsonl", "full")}


@pytest.mark.parametrize("mode", ["quick", "deep"])
@pytest.mark.parametrize("case_id", ["market-01", "general-01", "no-portfolio-clarify"])
async def test_replay_preserves_domain_calls_and_answers_across_phase_protocols(mode, case_id):
    case = CASES[case_id]
    settings = AppSettings(agent={"research_mode": mode})
    runtime = GoldAgentRuntime(settings, ReplayGateway(case), fixture_tools(case, settings))
    state = await runtime.invoke(user_message=case.query, user_id="synthetic", session_id=case_id,
        portfolio_context=case.portfolio, risk_profile=case.risk_profile, history=case.history)
    assert state["status"] == "completed"
    assert state["termination_reason"] == "answer_completed"
    assert {result["tool"] for result in state["tool_results"]} == set(case.expected_tools)
    assert all(not phase["response_issue"] for phase in state["performance"])
    assert "READY" not in state["final_answer"]
    if mode == "deep":
        assert [phase["phase"] for phase in state["performance"]] == ["plan", "synthesize"]
