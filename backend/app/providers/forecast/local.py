"""Bounded local inference. Importing this module never imports torch or downloads weights."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import multiprocessing as mp
import os
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd

from src.errors import GoldAgentError


ARTIFACTS = {
    "kronos-mini": ("NeoQuasar/Kronos-mini", "f4e68697d9d5aed55cef5c96aabc3376bcad9f81"),
    "kronos-tokenizer": ("NeoQuasar/Kronos-Tokenizer-2k", "26966d0035065a0cae0ebad7af8ece35bc1fb51c"),
    "chronos-bolt-tiny": ("amazon/chronos-bolt-tiny", "a0e552de83495b5c28c14c71c374f3e33280b340"),
}
NEURAL_MODELS = ("kronos-mini", "chronos-bolt-tiny")
ROOT = Path(__file__).resolve().parents[4]


def forecast_error(code: str) -> GoldAgentError:
    messages = {
        "FORECAST_MODEL_UNAVAILABLE": "The local forecast model is not installed or enabled.",
        "FORECAST_TIMEOUT": "Local forecast inference exceeded its time budget.",
        "FORECAST_BUSY": "Local forecast inference is busy. Retry later.",
        "FORECAST_INFERENCE_FAILED": "Local forecast inference failed; no substitute prediction was generated.",
        "FORECAST_INVALID_DATA": "Forecast requires valid, ordered daily market observations.",
    }
    return GoldAgentError(code, messages[code], 422 if code == "FORECAST_INVALID_DATA" else 503)


def artifact_path(root: Path, name: str, verify: bool = False) -> Path:
    path = root / name
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    if manifest["repository"] != ARTIFACTS[name][0] or manifest["revision"] != ARTIFACTS[name][1]:
        raise ValueError("Unexpected model revision")
    for file in ("config.json", "model.safetensors"):
        expected = manifest["sha256"][file]
        if len(expected) != 64 or not (path / file).is_file():
            raise ValueError("Incomplete model artifact")
        if verify and hashlib.sha256((path / file).read_bytes()).hexdigest() != expected:
            raise ValueError("Corrupt model artifact")
    return path


def _load_model(name: str, root: Path):
    # Called only in the child process. All loads use verified local safetensors.
    import torch
    if name == "chronos-bolt-tiny":
        from chronos import BaseChronosPipeline
        path = artifact_path(root, name, verify=True)
        return BaseChronosPipeline.from_pretrained(str(path), device_map="cpu", local_files_only=True)
    from safetensors.torch import load_model
    from .kronos_vendor.kronos import Kronos, KronosPredictor, KronosTokenizer
    model_path = artifact_path(root, name, verify=True)
    token_path = artifact_path(root, "kronos-tokenizer", verify=True)
    model = Kronos(**json.loads((model_path / "config.json").read_text()))
    tokenizer = KronosTokenizer(**json.loads((token_path / "config.json").read_text()))
    load_model(model, str(model_path / "model.safetensors"))
    load_model(tokenizer, str(token_path / "model.safetensors"))
    model.eval()
    tokenizer.eval()
    return KronosPredictor(model, tokenizer, device="cpu", max_context=512)


def _worker(connection, root: str, threads: int, samples: int, seed: int):
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    try:
        import torch
        torch.set_num_threads(threads)
        cache = {}
        while True:
            job = connection.recv()
            if job is None:
                break
            name, contexts, futures = job
            try:
                if name not in cache:
                    cache[name] = _load_model(name, Path(root))
                model = cache[name]
                predictions = []
                for frame, future in zip(contexts, futures, strict=True):
                    torch.manual_seed(seed)
                    np.random.seed(seed)
                    with torch.inference_mode():
                        if name == "kronos-mini":
                            # Missing turnover is explicitly zero, never fabricated as real amount.
                            frame = frame.copy()
                            if "amount" not in frame:
                                frame["amount"] = 0.0
                            output = model.predict(frame, pd.Series(frame.index), pd.Series(future),
                                                   len(future), sample_count=samples, verbose=False)
                            prediction = output["close"].to_numpy(dtype=float)
                        else:
                            quantiles, _ = model.predict_quantiles(
                                torch.tensor(frame["close"].to_numpy(), dtype=torch.float32),
                                prediction_length=len(future), quantile_levels=[0.5])
                            prediction = quantiles[0, :, 0].cpu().numpy().astype(float)
                    predictions.append(prediction.tolist())
                connection.send({"predictions": predictions})
            except Exception as error:
                # Never expose dependency internals, paths or raw exceptions to Chat/UI.
                logging.getLogger(__name__).warning("Local forecast failed (%s, %s)", name, type(error).__name__)
                connection.send({"error": "FORECAST_INFERENCE_FAILED"})
    except (EOFError, OSError):
        pass
    finally:
        connection.close()


class LocalForecastProvider:
    def __init__(self, config: dict):
        self.enabled = config.get("pretrained_enabled", False)
        self.root = Path(config.get("model_dir", "data/models"))
        if not self.root.is_absolute():
            self.root = ROOT / self.root
        self.timeout = float(config.get("inference_timeout_seconds", 20))
        self.threads = int(config.get("cpu_threads", 2))
        self.samples = int(config.get("kronos_samples", 3))
        self.seed = int(config.get("seed", 42))
        self._lock = threading.Lock()
        self._workers = {}

    def status(self, name: str) -> str:
        if not self.enabled:
            return "disabled"
        packages = ("torch", "safetensors", "einops", "huggingface_hub")
        if name == "chronos-bolt-tiny":
            packages += ("chronos",)
        if any(importlib.util.find_spec(package) is None for package in packages):
            return "dependencies_missing"
        try:
            artifact_path(self.root, name)
            if name == "kronos-mini":
                artifact_path(self.root, "kronos-tokenizer")
        except (OSError, ValueError, KeyError, TypeError):
            return "weights_missing"
        return "installed"  # Availability of files is not a successful inference health check.

    def _stop(self, name: str | None = None):
        for key in [name] if name is not None else list(self._workers):
            pair = self._workers.pop(key, None)
            if pair is None:
                continue
            process, connection = pair
            if process.is_alive():
                process.terminate()
            process.join(timeout=2)
            process.close()
            connection.close()

    def predict_many(self, name: str, contexts: list[pd.DataFrame], futures: list[pd.DatetimeIndex],
                     timeout: float | None = None) -> list[np.ndarray]:
        if self.status(name) != "installed":
            raise forecast_error("FORECAST_MODEL_UNAVAILABLE")
        deadline = time.monotonic() + min(self.timeout, timeout or self.timeout)
        if not self._lock.acquire(timeout=max(0, deadline - time.monotonic())):
            raise forecast_error("FORECAST_BUSY")
        try:
            if name not in self._workers or not self._workers[name][0].is_alive():
                self._stop(name)
                parent, child = mp.get_context("spawn").Pipe()
                process = mp.get_context("spawn").Process(target=_worker, args=(
                    child, str(self.root), self.threads, self.samples, self.seed), daemon=True)
                process.start()
                child.close()
                self._workers[name] = process, parent
            _, connection = self._workers[name]
            connection.send((name, contexts, futures))
            if not connection.poll(max(0, deadline - time.monotonic())):
                self._stop(name)  # Isolate cancellation: preserve other models' warm weights.
                raise forecast_error("FORECAST_TIMEOUT")
            response = connection.recv()
            if response.get("error"):
                raise forecast_error(response["error"])
            return [np.asarray(values, dtype=float) for values in response["predictions"]]
        except (EOFError, OSError):
            self._stop(name)
            raise forecast_error("FORECAST_INFERENCE_FAILED") from None
        finally:
            self._lock.release()

    def close(self):
        with self._lock:
            self._stop()
