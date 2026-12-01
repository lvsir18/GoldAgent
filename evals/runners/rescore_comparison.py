"""Re-score every frozen comparison answer without model calls or input changes."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import uuid

from evals.agent_comparison import ComparisonCase, paired_comparison, shared_answer_score

ROOT = Path(__file__).resolve().parents[2]


def rescore(source: Path, output: Path, reason: str = "Apply current answer-only scoring consistently to every frozen answer.") -> dict:
    source, output = source.resolve(), output.resolve()
    input_bytes = (source / "inputs.json").read_bytes()
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    if hashlib.sha256(input_bytes).hexdigest() != manifest["input_sha256"]:
        raise ValueError("Frozen input fingerprint mismatch")
    inputs = json.loads(input_bytes)
    cases = [ComparisonCase.model_validate(row) for row in inputs["cases"]]
    by_id = {case.id: case for case in cases}
    raw_runs = (source / "runs.jsonl").read_bytes()
    records = [json.loads(line) for line in raw_runs.decode("utf-8").splitlines() if line.strip()]
    before = json.loads((source / "report.json").read_text(encoding="utf-8"))
    changes = []
    for row in records:
        old = row["score"]
        row["score"] = shared_answer_score(by_id[row["case_id"]], row["answer"], row["status"],
                                           row.get("execution_input",{}).get("packet",inputs["packets"][row["case_id"]]), row["tool_calls"])
        if old != row["score"]:
            changes.append({"case_id": row["case_id"], "sample_id": row["sample_id"], "arm": row["arm"],
                            "old": old, "new": row["score"]})
    from evals.agent_comparison import ARMS
    report = paired_comparison(records, cases, manifest["repeats"], manifest["engine"], manifest.get("arms",ARMS))
    report["budget"] = before["budget"]  # Original generation usage; no new calls.
    scorer_files = {name:hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
                    for name in ("evals/agent_comparison.py","evals/answer_values.py",
                                 "backend/app/core/citations.py","backend/app/core/arithmetic.py")}
    audit = {"reason": reason,
             "source_directory": source.name, "generation_manifest": manifest,
             "source_runs_sha256": hashlib.sha256(raw_runs).hexdigest(),
             "source_report_sha256": hashlib.sha256((source / "report.json").read_bytes()).hexdigest(),
             "scorer_sha256": hashlib.sha256((ROOT / "evals/agent_comparison.py").read_bytes()).hexdigest(),
             "scorer_files_sha256":scorer_files,
             "new_model_calls": 0, "answers_or_inputs_changed": False, "changes": changes}
    output.mkdir(parents=True, exist_ok=False)
    (output / "inputs.json").write_bytes(input_bytes)
    (output / "runs.jsonl").write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in records) + "\n", encoding="utf-8")
    (output / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (output / "rescore_manifest.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--reason",default="Apply current answer-only scoring consistently to every frozen answer.")
    args = parser.parse_args()
    output = ROOT / "data/evals" / ("agent-rescore-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6])
    report = rescore(args.source, output, args.reason)
    print(json.dumps({"output": str(output.relative_to(ROOT)), "report": report}, indent=2))
    raise SystemExit(0 if report["coverage_complete"] else 2)


if __name__ == "__main__":
    main()
