"""Local, public-market forecasting benchmark. No LLM calls or trading execution."""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import platform
import subprocess
import uuid

import pandas as pd

from backend.app.providers.forecast.local import ROOT, ARTIFACTS
from backend.app.providers.market.legacy_akshare import LegacyAkShareProvider
from backend.app.services.market import MarketService
from backend.app.services.forecast import ForecastService


async def run(args):
    output = ROOT / "data/evals" / ("forecast-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6])
    output.mkdir(parents=True, exist_ok=False)
    if args.csv:
        frame = pd.read_csv(args.csv, index_col=0, parse_dates=True)
        source = {"source": args.source, "symbol": "AU0", "currency": "CNY/g", "reused_snapshot": True}
    else:
        provider = await MarketService(LegacyAkShareProvider()).history_frame("AU0", "CN", "all")
        frame, source = provider.frame, provider.metadata.model_dump(mode="json")
    # Exclude the current local trading date even after close: a conservative
    # completed-day boundary, independent of provisional provider updates.
    today = pd.Timestamp.now(tz="Asia/Shanghai").date()
    frame = frame.loc[frame.index.date < today].sort_index()
    if args.end:
        frame = frame.loc[frame.index.date <= pd.Timestamp(args.end).date()]
    snapshot = frame.to_csv(index_label="timestamp", float_format="%.10g").encode()
    (output / "market.csv").write_bytes(snapshot)
    # Evaluate exactly the persisted representation, not pre-rounding values.
    frame = pd.read_csv(output / "market.csv", index_col=0, parse_dates=True)
    service = ForecastService({"pretrained_enabled": True, "inference_timeout_seconds": args.timeout,
                               "kronos_samples": 3, "cpu_threads": 2, "seed": 42})
    manifest = {"created_at": datetime.now(timezone.utc).isoformat(), "source": source,
        "dataset_sha256": hashlib.sha256(snapshot).hexdigest(), "observations": len(frame),
        "data_start": str(frame.index[0]), "data_end": str(frame.index[-1]),
        "protocol": "fixed-context-disjoint-targets-v1", "lookback": args.lookback,
        "windows": args.windows, "horizons": args.horizons, "seed": 42,
        "kronos_samples": 3, "cpu_threads": 2, "device": "cpu", "python": platform.python_version(),
        "hardware": platform.processor(), "packages": {}, "artifacts": {},
        "git_head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()}
    code_paths = [ROOT / "backend/app/services/forecast.py", ROOT / "evals/runners/forecast_models.py",
                  *sorted((ROOT / "backend/app/providers/forecast").rglob("*.py"))]
    manifest["code_sha256"] = hashlib.sha256(b"".join(p.relative_to(ROOT).as_posix().encode() + p.read_bytes() for p in code_paths)).hexdigest()
    for package in ("numpy", "pandas", "torch", "chronos-forecasting", "transformers", "safetensors"):
        try:
            manifest["packages"][package] = version(package)
        except Exception:
            manifest["packages"][package] = "not installed"
    for name in ARTIFACTS:
        file = service.local.root / name / "manifest.json"
        if file.exists():
            manifest["artifacts"][name] = json.loads(file.read_text())
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    results = []
    try:
        for horizon in args.horizons:
            result = service.compare_models(frame, horizon, args.lookback, args.windows,
                                            include_future=False, timeout=args.timeout)
            results.append(result)
            (output / "results.json").write_text(json.dumps(results, indent=2), encoding="utf-8")
            for row in result["rows"]:
                print(json.dumps({"horizon": horizon, "model": row["model"], "status": row["status"],
                                  "metrics": row["metrics"], "elapsed_ms": row["elapsed_ms"],
                                  "error_code": row.get("error_code")}), flush=True)
    finally:
        service.close()
    print(f"Report: {output.relative_to(ROOT)}", flush=True)
    return 1 if any(row["status"] != "completed" for result in results for row in result["rows"]) else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, help="Reuse a local market snapshot; no upload occurs")
    parser.add_argument("--source", default="user-supplied public AU0 daily snapshot")
    parser.add_argument("--end", help="Inclusive last observation date")
    parser.add_argument("--lookback", type=int, default=256, choices=range(30, 513), metavar="30..512")
    parser.add_argument("--windows", type=int, default=30, choices=range(1, 101), metavar="1..100")
    parser.add_argument("--horizons", type=int, nargs="+", default=[1, 3, 5], choices=range(1, 31), metavar="1..30")
    parser.add_argument("--timeout", type=int, default=120, choices=range(1, 121), metavar="1..120")
    raise SystemExit(asyncio.run(run(parser.parse_args())))


if __name__ == "__main__":
    main()
