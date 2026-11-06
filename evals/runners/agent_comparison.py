"""Prepare or execute evidence-matched comparisons. Paid model calls require explicit opt-in."""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import random
from urllib.parse import urlsplit
import uuid

from backend.app.llm.gateway import build_llm_gateway
from evals.agent_comparison import ARMS, BASE_PROMPT, ComparisonCase, ComparisonReplay, evidence_packet, paired_comparison, run_arm, reserve_comparison_holdout
from evals.budget import Budget, MeteredGateway
from evals.reporting import source_fingerprint
from evals.runners.benchmark import configured_settings

ROOT=Path(__file__).resolve().parents[2]


async def run(args):
    cases=[ComparisonCase.model_validate_json(line) for line in args.dataset.read_text(encoding="utf-8").splitlines() if line.strip()]
    cases=[case for case in cases if case.split==args.split]
    if args.case_ids:
        selected=set(args.case_ids.split(","))
        if selected-{case.id for case in cases}:
            raise ValueError("Unknown case selection")
        cases=[case for case in cases if case.id in selected]
    if not cases or len({case.id for case in cases})!=len(cases):
        raise ValueError("Unique nonempty comparison cases required")
    settings=configured_settings("model" if args.engine=="model" else "replay","quick")
    if args.engine=="model":
        url=urlsplit(str(settings.agent.api_url))
        if url.scheme!="https" or url.hostname!=args.provider_host or url.username or url.password or url.query:
            raise ValueError("Model endpoint does not match explicitly approved HTTPS host")
    output=ROOT/"data/evals"/("agent-comparison-"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")+"-"+uuid.uuid4().hex[:6])
    output.mkdir(parents=True,exist_ok=False)
    packets={case.id:await evidence_packet(case,settings) for case in cases}
    frozen={"cases":[case.model_dump(mode="json") for case in cases],"packets":packets}
    input_bytes=json.dumps(frozen,sort_keys=True,ensure_ascii=False).encode()
    (output/"inputs.json").write_bytes(input_bytes)
    sources=sorted(path.relative_to(ROOT).as_posix() for folder in
        ("backend/app/agent", "backend/app/tools", "backend/app/services", "backend/app/providers", "backend/app/llm", "backend/app/core", "backend/app/schemas", "evals")
        for path in (ROOT/folder).rglob("*.py")) + ["src/settings.py", "config.yaml"]
    manifest={"engine":args.engine,"arms":ARMS,"split":args.split,"repeats":args.repeats,"evidence_policy":"identical frozen evidence packet for every arm; identical tools for both agents",
              "primary_scoring":"answer-only contracts, no reward for tool calls or graph structure", "model":settings.agent.model if args.engine=="model" else "oracle-script",
              "input_sha256":hashlib.sha256(input_bytes).hexdigest(),"code_sha256":source_fingerprint(sources),
              "base_prompt":BASE_PROMPT,"max_calls_per_agent":settings.agent.max_steps,"max_tokens_per_request":settings.agent.max_tokens,
              "temperature":settings.agent.temperature,"thinking":"disabled","research_mode":"quick",
              "budget_limits":{"calls":args.max_model_calls,"reserved_output_tokens":args.max_output_tokens,"input_chars":args.max_input_chars,"wall_seconds":args.wall_seconds},
              "data_policy":"synthetic only; no production Chat, private holdings, news or data APIs", "manual_review":"pending","measures_model_quality":args.engine=="model"}
    (output/"manifest.json").write_text(json.dumps(manifest,indent=2,ensure_ascii=False),encoding="utf-8")
    if args.prepare_only:
        print(json.dumps({"prepared":len(cases),"output":str(output.relative_to(ROOT)),"paid_calls":0}),flush=True)
        return 0
    if args.engine=="model" and args.split=="holdout":
        fingerprint=hashlib.sha256(json.dumps(manifest,sort_keys=True).encode()).hexdigest()
        manifest["holdout"]=reserve_comparison_holdout(ROOT/"data/evals/agent-holdout-ledger",cases,fingerprint,args.allow_holdout_reuse)
        (output/"manifest.json").write_text(json.dumps(manifest,indent=2,ensure_ascii=False),encoding="utf-8")
    budget=Budget(args.max_model_calls,args.max_output_tokens,args.max_input_chars,args.wall_seconds)
    records=[]
    def save():
        (output/"runs.jsonl").write_text("\n".join(json.dumps(row,ensure_ascii=False,default=str) for row in records)+"\n",encoding="utf-8")
        report=paired_comparison(records,cases,args.repeats,args.engine)
        report["budget"]=budget.snapshot()
        (output/"report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
        # Blind review mapping is separate; do not expose arm labels to reviewers.
        blinded=[{"review_id":hashlib.sha256(f'{row["case_id"]}:{row["sample_id"]}:{row["arm"]}'.encode()).hexdigest()[:16],
                  "question":next(case.query for case in cases if case.id==row["case_id"]),"answer":row["answer"],
                  "review":{"usefulness":None,"factual_support":None,"risk_communication":None}}
                 for row in records]
        random.Random(42).shuffle(blinded)
        (output/"blind_review.json").write_text(json.dumps(blinded,ensure_ascii=False,indent=2),encoding="utf-8")
        mapping={hashlib.sha256(f'{row["case_id"]}:{row["sample_id"]}:{row["arm"]}'.encode()).hexdigest()[:16]:
                 {"case_id":row["case_id"],"sample_id":row["sample_id"],"arm":row["arm"]} for row in records}
        (output/"review_mapping.json").write_text(json.dumps(mapping,indent=2),encoding="utf-8")
        return report
    try:
        async with asyncio.timeout(args.wall_seconds):
            for sample in range(1,args.repeats+1):
                for position,case in enumerate(cases):
                    arms=list(ARMS)
                    random.Random(42+sample+position).shuffle(arms)
                    for arm in arms:
                        ledger={"calls":0,"prompt_tokens":0,"completion_tokens":0,"usage_complete":True}
                        gateway=(MeteredGateway(build_llm_gateway(settings).for_phase("quick"),budget,ledger)
                                 if args.engine=="model" else ComparisonReplay(case))
                        row=await run_arm(case,settings,gateway,packets[case.id],arm,sample)
                        row["usage"]=ledger if args.engine=="model" else None
                        row["cost"]=None if args.engine=="model" else 0
                        records.append(row)
                        save()
                        print(json.dumps({"case":case.id,"arm":arm,"status":row["status"],"passed":row["score"]["passed"]}),flush=True)
    except TimeoutError:
        pass
    finally:
        report=save()
    print(json.dumps({"output":str(output.relative_to(ROOT)),"report":report},indent=2),flush=True)
    return 0 if report["coverage_complete"] else 2


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset",type=Path,default=ROOT/"evals/datasets/agent_comparison.jsonl")
    parser.add_argument("--engine",choices=["replay","model"],default="replay")
    parser.add_argument("--split",choices=["development","holdout"],default="development")
    parser.add_argument("--prepare-only",action="store_true")
    parser.add_argument("--allow-paid",action="store_true")
    parser.add_argument("--allow-holdout-reuse",action="store_true",help="Record exploratory reuse; not confirmatory evidence")
    parser.add_argument("--provider-host",default="api.xiaomimimo.com")
    parser.add_argument("--case-ids")
    parser.add_argument("--repeats",type=int,choices=range(1,11),default=1)
    parser.add_argument("--max-model-calls",type=int,default=96)
    parser.add_argument("--max-output-tokens",type=int,default=153600)
    parser.add_argument("--max-input-chars",type=int,default=1500000)
    parser.add_argument("--wall-seconds",type=int,default=900)
    args=parser.parse_args()
    if args.engine=="model" and not args.prepare_only and not args.allow_paid:
        parser.error("Real model comparison requires explicit --allow-paid authorization")
    if min(args.max_model_calls,args.max_output_tokens,args.max_input_chars,args.wall_seconds)<1:
        parser.error("Budgets must be positive")
    raise SystemExit(asyncio.run(run(args)))


if __name__=="__main__":
    main()
