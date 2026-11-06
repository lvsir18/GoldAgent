"""Fetch public gold/macro snapshots and run a frozen chronological return experiment."""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import uuid

from src.settings import AppSettings
from backend.app.core.container import build_container
from backend.app.providers.forecast.local import ROOT
from backend.app.services.quant_evaluation import QuantEvaluationService, QuantProtocol, reserve_holdout


async def run(args):
    services = build_container(AppSettings.load(ROOT / "config.yaml"))
    output = ROOT / "data/evals" / ("gold-quant-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6])
    output.mkdir(parents=True, exist_ok=False)
    protocol = QuantProtocol(horizon=args.horizon)
    manifest = {"protocol": asdict(protocol), "symbol": args.symbol, "market": args.market,
                "data_policy": "public market only; no holdings or chats; no LLM requests"}
    try:
        source = await services.market.history_frame(args.symbol, args.market, "all")
        source.frame = source.frame.loc[source.frame.index.date < datetime.now(timezone.utc).date()]
        source.metadata = source.metadata.model_copy(update={"data_start":source.frame.index[0].to_pydatetime(),"data_end":source.frame.index[-1].to_pydatetime()})
        market_bytes = source.frame.to_csv(index_label="trading_date").encode()
        (output / "market.csv").write_bytes(market_bytes)
        manifest.update(metadata=source.metadata.model_dump(mode="json"), market_sha256=hashlib.sha256(market_bytes).hexdigest())
        macro, failures = await services.factors.load(source.frame, strict=True)
        manifest["macro_failures"] = failures
        for name, item in macro.items():
            item.frame.to_csv(output / (name + ".csv"), index=False)
        manifest["macro_sources"] = {name: item.metadata() for name, item in macro.items()}
        if failures:
            manifest["status"] = "data_incomplete"
            (output / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            print(json.dumps({"status": "data_incomplete", "macro_failures": failures,
                              "evaluation_not_started": True, "holdout_not_exposed": True,
                              "output": str(output.relative_to(ROOT))}), flush=True)
            return 2
        paths = [ROOT / name for name in ("backend/app/services/quant_evaluation.py", "backend/app/services/gold_factors.py",
                                         "backend/app/providers/macro/fred.py", "evals/runners/gold_quant.py")]
        manifest["code_sha256"] = hashlib.sha256(b"".join(path.read_bytes() for path in paths)).hexdigest()
        stable = {key: manifest[key] for key in ("protocol", "symbol", "market", "market_sha256", "code_sha256")}
        stable["macro_hashes"] = {name: hashlib.sha256(item.frame.to_csv(index=False).encode()).hexdigest() for name, item in macro.items()}
        fingerprint = hashlib.sha256(json.dumps(stable, sort_keys=True).encode()).hexdigest()
        # Reserve before evaluating, even if a candidate subsequently fails.
        identity = f"{args.market}:{args.symbol}:{source.frame.index[-protocol.holdout_size].date()}:{source.frame.index[-1].date()}"
        manifest["holdout"] = reserve_holdout(ROOT / "data/evals/holdout-ledger", identity, fingerprint, args.allow_holdout_reuse)
        (output / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        result = await asyncio.to_thread(QuantEvaluationService(protocol).evaluate, source.frame, macro)
        (output / "results.json").write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf-8")
        print(json.dumps({"status": result["status"], "macro_failures": failures,
                          "summary": result["summary"], "output": str(output.relative_to(ROOT))}, indent=2), flush=True)
        return 0 if result["status"] == "completed" else 2
    finally:
        if not (output / "manifest.json").exists():
            (output / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        services.forecast.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--symbol", default="AU0")
    parser.add_argument("--market", choices=["CN", "INTL"], default="CN")
    parser.add_argument("--horizon", type=int, choices=range(1, 31), default=5)
    parser.add_argument("--allow-holdout-reuse", action="store_true", help="Disclose exploratory reuse; never claim an untouched holdout")
    raise SystemExit(asyncio.run(run(parser.parse_args())))


if __name__ == "__main__":
    main()
