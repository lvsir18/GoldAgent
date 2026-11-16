import json
from argparse import Namespace
from pathlib import Path

import pytest

from evals.agent_comparison import (ComparisonCase, comparison_arms, evidence_packet,
    paired_comparison, shared_answer_score, validate_comparison_cases, visible_packet)
from evals.research_cases import build_cases
from evals.runners import agent_comparison as runner
from src.settings import AppSettings


async def test_original_research_cases_have_valid_fixtures_and_strict_oracle_contracts():
    cases=build_cases()
    committed=Path(__file__).resolve().parents[2]/"evals/datasets/gold_research_v2.jsonl"
    assert committed.read_text(encoding="utf-8")=="\n".join(c.model_dump_json() for c in cases)+"\n"
    assert len(cases)==50 and len({c.case_family for c in cases})==12
    assert sum(c.split=="development" for c in cases)==34
    assert sum(c.split=="holdout" for c in cases)==16
    validate_comparison_cases(cases)
    for case in cases:
        packet=await evidence_packet(case,AppSettings())
        score=shared_answer_score(case,case.oracle_answer,"completed",packet)
        assert score["passed"], (case.id,[k for k,v in score["checks"].items() if not v])
        assert "oracle_answer" not in json.dumps(packet)
        for check in case.numeric_answer_checks:
            assert not shared_answer_score(case,"无数值回答。","completed",packet)["passed"]


def test_acquisition_inputs_do_not_include_tool_outputs_but_keep_user_documents():
    packet={"observations":[{"secret_to_acquire":525}],"research_materials":[{"price":600}],"history":[]}
    result=visible_packet(packet,"tools")
    assert "observations" not in result and result["research_materials"]==packet["research_materials"]
    assert "observations" in packet
    assert comparison_arms("tools")[0]=="llm_user_only"
    assert visible_packet(packet,"packet")==packet


def test_family_split_and_episode_order_reject_leakage_or_missing_turns():
    first=ComparisonCase(id="a",category="x",query="q",case_family="f",episode_id="e")
    second=first.model_copy(update={"id":"b","turn_index":2})
    validate_comparison_cases([first,second])
    for cases in ([first], [second,first], [first,second.model_copy(update={"split":"holdout"})]):
        with pytest.raises(ValueError): validate_comparison_cases(cases)


@pytest.mark.parametrize("evidence_mode",["packet","tools"])
@pytest.mark.parametrize("research_mode",["quick","deep"])
async def test_runner_keeps_own_generated_history_and_selected_policy(tmp_path,monkeypatch,evidence_mode,research_mode):
    dataset=tmp_path/"tasks.jsonl"
    cases=[ComparisonCase(id=f"t{i}",category="x",query=f"user turn {i}",case_family="f",episode_id="e",turn_index=i) for i in (1,2)]
    dataset.write_text("\n".join(c.model_dump_json() for c in cases),encoding="utf-8")
    monkeypatch.setattr(runner,"ROOT",tmp_path)
    monkeypatch.setattr(runner,"source_fingerprint",lambda _:"synthetic-code")
    async def evidence(case,settings):
        return {"observations":[{"price":525}],"research_materials":[{"user_fact":600}],"history":[]}
    monkeypatch.setattr(runner,"evidence_packet",evidence)
    captured=[]
    async def run_arm(case,settings,gateway,packet,arm,sample):
        captured.append((case,packet,arm,settings.agent.research_mode))
        return {"case_id":case.id,"sample_id":sample,"arm":arm,"answer":f"own answer {arm} {case.id}","status":"completed","tool_calls":[],"score":{"passed":True,"checks":{}}}
    monkeypatch.setattr(runner,"run_arm",run_arm)
    args=Namespace(dataset=dataset,split="development",case_ids=None,engine="replay",evidence_mode=evidence_mode,research_mode=research_mode,
        provider_host="api.xiaomimimo.com",prepare_only=False,repeats=1,allow_holdout_reuse=False,
        max_model_calls=96,max_output_tokens=153600,max_input_chars=1500000,wall_seconds=900)
    assert await runner.run(args)==0
    assert len(captured)==6
    for case,packet,arm,mode in captured:
        assert mode==research_mode
        assert ("observations" in packet)==(evidence_mode=="packet")
        if case.turn_index==2:
            assert case.history==[{"role":"user","content":"user turn 1"},{"role":"assistant","content":f"own answer {arm} t1"}]
    output=next((tmp_path/"data/evals").iterdir())
    report=json.loads((output/"report.json").read_text())
    assert report["coverage_complete"] and report["superiority_established"] is False
    assert all(v["passed"]==1 for v in report["episodes"].values())
    assert set(report["summary"])==set(comparison_arms(evidence_mode))
    args.case_ids="t1"
    with pytest.raises(ValueError,match="complete episodes"):
        await runner.run(args)
    args.case_ids=None
    args.engine="model"
    args.max_model_calls=5
    with pytest.raises(ValueError,match="At least 6 model calls"):
        await runner.run(args)


def test_episode_requires_every_turn_success_and_complete_coverage():
    cases=[ComparisonCase(id=f"t{i}",category="x",query="q",case_family="f",episode_id="e",turn_index=i) for i in (1,2)]
    rows=[{"case_id":c.id,"sample_id":1,"arm":arm,"score":{"passed":c.id=="t1","checks":{}}}
        for c in cases for arm in comparison_arms("tools")]
    report=paired_comparison(rows,cases,1,"model",comparison_arms("tools"))
    assert report["coverage_complete"] and all(v["passed"]==0 for v in report["episodes"].values())
    assert not paired_comparison(rows[:-1],cases,1,"model",comparison_arms("tools"))["coverage_complete"]
