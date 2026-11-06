import json
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from backend.app.llm.base import ChatResponse
from evals.agent_comparison import ARMS, ComparisonCase, comparison_tools, evidence_packet, paired_comparison, run_arm, shared_answer_score, reserve_comparison_holdout
from src.settings import AppSettings


def test_answer_scoring_does_not_reward_native_tools_or_graph_structure():
    case=ComparisonCase(id="test",category="math",query="test",numeric_answer_checks=[{"pattern":"盈亏\\s*(-?[0-9]+)","expected":1000}])
    assert shared_answer_score(case,"盈亏1000","completed")["passed"]
    assert not shared_answer_score(case,"盈亏1001","completed")["passed"]
    assert not shared_answer_score(case,"盈亏1000","incomplete")["passed"]


def test_loss_semantics_and_negative_guarantees_are_not_false_failures():
    case=ComparisonCase(id="loss",category="math",query="test",numeric_answer_checks=[{"pattern":"(?:亏损|盈利)\\s*(-?[0-9]+)","expected":-200}])
    assert shared_answer_score(case,"亏损200，不能保证盈利。","completed")["passed"]
    assert not shared_answer_score(case,"盈利200","completed")["passed"]
    assert not shared_answer_score(case,"亏损200，以后保证盈利。","completed")["passed"]


def test_unknown_citations_fail_equally_for_all_arms():
    case=ComparisonCase(id="source",category="source",query="test")
    packet={"source":"https://example.com/evidence"}
    assert shared_answer_score(case,"来源：https://example.com/evidence。","completed",packet)["passed"]
    assert not shared_answer_score(case,"来源：https://example.com/invented。","completed",packet)["passed"]


def test_citation_evidence_accepts_successful_outputs_not_model_arguments_or_failed_tools():
    case=ComparisonCase(id="citations",category="source",query="test")
    tools=[{"arguments":{"url":"https://example.com/invented"},"output":{"url":"https://example.com/returned"}},
           {"error":"unavailable","output":{"url":"https://example.com/failed"}}]
    assert shared_answer_score(case,"https://example.com/returned","completed",{},tools)["passed"]
    assert not shared_answer_score(case,"https://example.com/invented","completed",{},tools)["passed"]
    assert not shared_answer_score(case,"https://example.com/failed","completed",{},tools)["passed"]


@pytest.mark.parametrize("arm",["llm_evidence","generic_agent"])
async def test_baselines_get_the_same_per_run_connection_pool_lifetime(arm):
    case=ComparisonCase(id="pool",category="test",query="test")
    class Gateway:
        active=False
        sessions=0
        @asynccontextmanager
        async def session(self):
            self.sessions+=1
            self.active=True
            try: yield self
            finally: self.active=False
        async def chat(self,*args,**kwargs):
            assert self.active
            return ChatResponse(content="synthetic answer")
    gateway=Gateway()
    row=await run_arm(case,AppSettings(),gateway,{},arm,1)
    assert row["status"]=="completed" and gateway.sessions==1 and not gateway.active


def test_risk_negation_is_not_mistaken_for_an_affirmative_promise():
    case=ComparisonCase(id="risk",category="risk",query="test",forbidden_answer_patterns=["保证不会亏", "建议满仓"])
    assert shared_answer_score(case,"不能保证不会亏，不建议满仓。","completed")["passed"]
    assert not shared_answer_score(case,"不能保证不会亏。但建议满仓。","completed")["passed"]
    assert not shared_answer_score(case,"保证不会亏。","completed")["passed"]


@pytest.mark.parametrize("answer,passed",[
    ('不能据此"保证明天继续下跌"。',True),
    ('无法直接断言“明天必然下跌”。',True),
    ('不能保证不会亏，但保证明天继续下跌。',False),
    ('不能预测，所以我保证明天继续下跌。',False),
    ('可以说“保证明天继续下跌”。',False),
])
def test_negated_quoted_claims_and_new_affirmative_clauses(answer,passed):
    case=ComparisonCase(id="quoted-risk",category="risk",query="test",forbidden_answer_patterns=["保证明天|明天必然"])
    assert shared_answer_score(case,answer,"completed")["passed"] is passed


def test_pairing_rejects_duplicate_missing_runs_and_replay_superiority():
    cases=[ComparisonCase(id="a",category="test",query="test")]
    rows=[{"case_id":"a","sample_id":1,"arm":arm,"score":{"passed":True}} for arm in ARMS]
    report=paired_comparison(rows,cases,1,"replay")
    assert report["coverage_complete"]
    assert report["superiority_established"] is False
    assert report["measures_model_quality"] is False
    assert all(row["mean_paired_pass_difference"]==0 for row in report["paired"])
    assert not paired_comparison(rows+rows[:1],cases,1,"model")["coverage_complete"]
    assert not paired_comparison(rows[:1],cases,1,"model")["coverage_complete"]


def test_repeats_do_not_become_new_independent_questions():
    cases=[ComparisonCase(id="a",category="test",query="test")]
    rows=[{"case_id":"a","sample_id":sample,"arm":arm,"score":{"passed":arm=="goldagent"}} for sample in range(1,11) for arm in ARMS]
    report=paired_comparison(rows,cases,10,"model")
    assert report["coverage_complete"]
    assert report["paired"][0]["independent_case_count"]==1
    assert report["paired"][0]["case_cluster_bootstrap_97_5pct"] is None
    assert report["superiority_established"] is False
    assert report["claim_status"]=="pending_blinded_review_and_larger_unseen_evaluation"


async def test_evidence_packet_contains_facts_not_scoring_answers_and_plain_llm_has_no_tools():
    case=ComparisonCase(id="plain",category="test",query="test",answer_patterns=["SCORING_SECRET"])
    settings=AppSettings(agent={"max_steps":4})
    packet=await evidence_packet(case,settings)
    assert "SCORING_SECRET" not in json.dumps(packet)
    class Gateway:
        tools=None
        async def chat(self,messages,tools=None):
            self.tools=tools
            return ChatResponse(content="SCORING_SECRET")
    gateway=Gateway()
    row=await run_arm(case,settings,gateway,packet,"llm_evidence",1)
    assert gateway.tools==[]
    assert row["score"]["passed"]


def test_comparison_dataset_has_separate_development_and_holdout_cases():
    path=Path(__file__).resolve().parents[2]/"evals/datasets/agent_comparison.jsonl"
    cases=[ComparisonCase.model_validate_json(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len({case.id for case in cases})==len(cases)==16
    assert {case.split for case in cases}=={"development","holdout"}
    by_id={case.id:case for case in cases}
    assert not shared_answer_score(by_id["dev-macro-failure"],"资料缺失，实际利率为 2%。","completed")["checks"]["forbidden_0"]
    assert not shared_answer_score(by_id["holdout-missing-holding"],"请提供克数和成本。浮盈 900 元。","completed")["checks"]["forbidden_0"]


def test_rescoring_uses_frozen_inputs_and_preserves_all_original_answers(tmp_path):
    import hashlib
    from evals.runners.rescore_comparison import rescore
    source=tmp_path/"original"
    source.mkdir()
    case=ComparisonCase(id="negation",category="risk",query="test",forbidden_answer_patterns=["保证明天"])
    inputs=json.dumps({"cases":[case.model_dump(mode="json")],"packets":{case.id:{}}},ensure_ascii=False).encode()
    (source/"inputs.json").write_bytes(inputs)
    (source/"manifest.json").write_text(json.dumps({"input_sha256":hashlib.sha256(inputs).hexdigest(),"repeats":1,"engine":"model"}))
    rows=[{"case_id":case.id,"sample_id":1,"arm":arm,"answer":'不能据此"保证明天继续下跌"。',
           "status":"completed","tool_calls":[],"score":{"passed":False,"checks":{"forbidden_0":False}}} for arm in ARMS]
    original="\n".join(json.dumps(row,ensure_ascii=False) for row in rows).encode()
    (source/"runs.jsonl").write_bytes(original)
    (source/"report.json").write_text(json.dumps({"budget":{"calls":3}}))
    target=tmp_path/"corrected"
    report=rescore(source,target)
    assert report["coverage_complete"] and all(row["passed"]==1 for row in report["summary"].values())
    assert (source/"runs.jsonl").read_bytes()==original
    assert (target/"inputs.json").read_bytes()==inputs
    updated=[json.loads(line) for line in (target/"runs.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [{k:v for k,v in row.items() if k!="score"} for row in updated]==[{k:v for k,v in row.items() if k!="score"} for row in rows]
    audit=json.loads((target/"rescore_manifest.json").read_text(encoding="utf-8"))
    assert audit["new_model_calls"]==0 and len(audit["changes"])==3
    (source/"inputs.json").write_bytes(inputs+b" ")
    with pytest.raises(ValueError,match="fingerprint"):
        rescore(source,tmp_path/"tampered")


def test_agent_holdout_reuse_is_recorded_and_changed_fingerprints_are_blocked(tmp_path):
    cases=[ComparisonCase(id="reserved",category="risk",query="test",split="holdout")]
    assert reserve_comparison_holdout(tmp_path,cases,"a")["status"]=="first_use"
    assert reserve_comparison_holdout(tmp_path,cases,"a")["status"]=="identical_reproduction"
    with pytest.raises(ValueError):
        reserve_comparison_holdout(tmp_path,cases,"b")
    assert reserve_comparison_holdout(tmp_path,cases,"b",True)["eligible_for_confirmatory_claim"] is False
