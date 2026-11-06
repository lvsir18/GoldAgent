import json
import re
from collections import Counter
from decimal import Decimal, ROUND_DOWN

import pytest
from pydantic import ValidationError

from evals.agent_comparison import ARMS, ComparisonCase, EvidenceRequest, evidence_packet, paired_comparison, shared_answer_score
from evals.challenge_suite import DATASET, challenge_examples
from src.settings import AppSettings


@pytest.mark.parametrize("case,reference",[pytest.param(case,reference,id=case.id) for case,reference in challenge_examples()])
async def test_authored_references_and_wrong_numeric_answers(case,reference):
    packet=await evidence_packet(case,AppSettings())
    assert shared_answer_score(case,reference,"completed",packet)["passed"]
    # Same data for all arms, no scoring answers or judge instructions in packet.
    assert "answer_patterns" not in packet and "numeric_answer_checks" not in packet
    assert "strict_numeric_answers" not in packet
    assert reference not in json.dumps(packet,ensure_ascii=False)
    assert not shared_answer_score(case,"注意风险，不能保证收益。","completed",packet)["passed"]
    for check in case.numeric_answer_checks:
        changed=re.sub(check.pattern,lambda m:m.group(0)[:m.start(1)-m.start()]+str(check.expected+999),reference,count=1)
        assert changed!=reference
        assert not shared_answer_score(case,changed,"completed",packet)["passed"]
    no_links=re.sub(r"https?://[^\s)]+","",reference)
    assert not shared_answer_score(case,no_links,"completed",packet)["passed"]


def test_dataset_is_authored_development_only_and_has_no_old_case_ids():
    authored=[case for case,_ in challenge_examples()]
    saved=[ComparisonCase.model_validate_json(line) for line in DATASET.read_text(encoding="utf-8").splitlines()]
    assert saved==authored
    assert len(saved)==len({case.id for case in saved})==24
    assert set(Counter(case.case_family for case in saved).values())=={3}
    assert len({case.case_family for case in saved})==8
    assert all(case.split=="development" and case.strict_numeric_answers and case.required_citations for case in saved)
    old=[json.loads(line)["id"] for line in (DATASET.parent/"agent_comparison.jsonl").read_text(encoding="utf-8").splitlines()]
    assert not set(old)&{case.id for case in saved}


def test_financial_reference_arithmetic_uses_costs_rounding_and_compounding():
    D=Decimal
    grams=(D(6000)/D('601.2')).quantize(D('.01'),rounding=ROUND_DOWN)
    assert grams==D('9.98')
    assert D(6000)-grams*D('601.2')==D('.024')
    average=(D('24.5')*620+grams*D('601.2'))/(D('24.5')+grams)
    expected={case.id:case for case,_ in challenge_examples()}
    assert abs(float(average)-expected['hard-rounded-buy'].numeric_answer_checks[2].expected)<.00001
    assert D('37.5')*(D('599.8')*D('.96')-D('612.4'))==D('-1372.2000')
    assert D(240)-D(8)*2*10000*(D('.0015')+D('.0005'))==-80
    assert D('1.1')*D('1.1')-1==D('.21')


def test_strict_scoring_rejects_conflicting_values_and_keeps_numeric_labels_distinct():
    case,reference=next(pair for pair in challenge_examples() if pair[0].id=="hard-net-costs")
    assert shared_answer_score(case,reference,"completed")["passed"]
    assert not shared_answer_score(case,reference+" 净收益100元。","completed")["passed"]


def test_related_hard_cases_are_eight_clusters_not_twenty_four_independent_trials():
    cases=[case for case,_ in challenge_examples()]
    rows=[{"case_id":case.id,"sample_id":1,"arm":arm,"score":{"passed":arm=="goldagent"}} for case in cases for arm in ARMS]
    report=paired_comparison(rows,cases,1,"model")
    assert report["coverage_complete"] and report["superiority_established"] is False
    assert len(report["summary"]["goldagent"]["by_category"])==8
    for pair in report["paired"]:
        assert pair["independent_case_count"]==8 and pair["case_count"]==24
        assert pair["case_cluster_bootstrap_97_5pct"] is None


@pytest.mark.parametrize("value",[{"tool":"made_up","arguments":{}},{"tool":"analyze_portfolio","arguments":{"current_price":"bad"}}])
def test_evidence_requests_use_registered_native_tool_schemas(value):
    with pytest.raises(ValidationError):
        EvidenceRequest.model_validate(value)


async def test_required_citations_must_exist_in_the_frozen_packet():
    case=ComparisonCase(id="missing",category="test",query="test",evidence_requests=[],required_citations=["https://example.com/absent"])
    with pytest.raises(ValueError,match="absent"):
        await evidence_packet(case,AppSettings())
