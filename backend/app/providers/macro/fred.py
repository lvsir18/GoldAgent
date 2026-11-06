"""FRED snapshots and ALFRED vintages. Secrets never enter loggable HTTP URLs."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
from io import StringIO
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

import numpy as np
import pandas as pd

from src.errors import GoldAgentError

SERIES = {
    "real_yield": ("DFII10", "percent", "https://fred.stlouisfed.org/series/DFII10"),
    "broad_dollar": ("DTWEXBGS", "index", "https://fred.stlouisfed.org/series/DTWEXBGS"),
    "usd_cny": ("DEXCHUS", "CNY/USD", "https://fred.stlouisfed.org/series/DEXCHUS"),
}


@dataclass
class MacroSeries:
    name: str
    frame: pd.DataFrame
    mode: str  # alfred_conservative_date / snapshot_only / simulation
    retrieved_at: datetime
    sha256: str
    request_count: int = 1
    unavailable_windows: tuple[tuple[str, str, str], ...] = ()
    first_archived_vintage: str | None = None

    def metadata(self) -> dict:
        series, unit, reference = SERIES[self.name]
        return {"name": self.name, "series": series, "unit": unit, "reference": reference,
                "availability_mode": self.mode, "retrieved_at": self.retrieved_at.isoformat(), "sha256": self.sha256,
                "source_type": "simulation" if self.mode == "simulation" else "direct", "request_count": self.request_count,
                "unavailable_windows": [{"start":start,"end":end,"reason":reason} for start,end,reason in self.unavailable_windows],
                "first_archived_vintage": self.first_archived_vintage}


def parse_vintages(name: str, payload: dict, retrieved_at: datetime, sha256: str) -> MacroSeries:
    rows = []
    observations = payload.get("observations", [])
    if int(payload.get("count", len(observations))) > len(observations):
        raise ValueError("Truncated vintage response")
    # Type 3 JSON is sparse/wide: {date, DFII10_YYYYMMDD: value, ...}.
    # Normalize every version, rather than mistaking the row's date for release.
    normalized = []
    for item in observations:
        if "value" in item and "realtime_start" in item:
            normalized.append((item["date"], item["realtime_start"], item["value"]))
            continue
        columns = [column for column in item if column != "date"]
        if not columns:
            raise ValueError("No vintage columns")
        for column in columns:
            match = re.fullmatch(re.escape(SERIES[name][0]) + r"_(\d{8})", column)
            if not match:
                raise ValueError("Invalid macro vintage column")
            vintage = datetime.strptime(match.group(1), "%Y%m%d").date().isoformat()
            normalized.append((item["date"], vintage, item[column]))
    for date, vintage_date, raw_value in normalized:
        observed, vintage = pd.Timestamp(date), pd.Timestamp(vintage_date)
        if observed > vintage or vintage.year < 1900 or vintage.year > retrieved_at.year + 1:
            raise ValueError("Invalid vintage date")
        value = None if raw_value == "." else float(raw_value)
        if value is not None and not np.isfinite(value):
            raise ValueError("Invalid macro value")
        # ALFRED supplies dates, not intraday release instants. Wait until noon
        # UTC on the next calendar day, after the entire US release date has ended.
        available = vintage.tz_localize("UTC") + pd.Timedelta(days=1, hours=12)
        rows.append({"observation_date": observed.tz_localize("UTC"), "available_at": available,
                     "vintage_date": vintage.date().isoformat(), "value": value})
    if not rows:
        raise ValueError("No vintage records")
    frame = pd.DataFrame(rows).sort_values(["available_at", "observation_date"])
    if frame.duplicated(["observation_date", "available_at"]).any():
        raise ValueError("Duplicate vintage")
    return MacroSeries(name, frame, "alfred_conservative_date", retrieved_at, sha256)


def parse_snapshot(name: str, raw: str, retrieved_at: datetime, sha256: str) -> MacroSeries:
    frame = pd.read_csv(StringIO(raw), na_values=["."])
    series = SERIES[name][0]
    if series not in frame or len(frame.columns) != 2 or frame.empty:
        raise ValueError("Invalid macro snapshot")
    observed = pd.to_datetime(frame.iloc[:, 0], utc=True, errors="raise")
    frame = pd.DataFrame({"observation_date": observed, "value": pd.to_numeric(frame[series], errors="raise")})
    if frame.observation_date.duplicated().any() or np.isinf(frame.value).any():
        raise ValueError("Invalid macro snapshot")
    # Latest revisions have unknown historical publication times. Never backdate them.
    frame["available_at"] = pd.Timestamp(retrieved_at)
    frame["vintage_date"] = None
    return MacroSeries(name, frame, "snapshot_only", retrieved_at, sha256)


class FredProvider:
    def __init__(self, timeout: int = 10):
        self.timeout = timeout
        self._snapshots = {}

    def _read(self, url: str, timeout: float) -> bytes:
        # urllib does not emit httpx's INFO request logs containing api_key.
        with urllib.request.urlopen(url, timeout=timeout) as response:
            raw = response.read(12_000_001)
        if len(raw) > 12_000_000:
            raise ValueError("Macro response exceeds budget")
        return raw

    def _first_vintage(self, name: str, end: str, key: str, read) -> tuple[pd.Timestamp, bytes]:
        params = {"series_id":SERIES[name][0], "api_key":key, "file_type":"json",
                  "realtime_start":"1776-07-04", "realtime_end":end, "sort_order":"asc", "limit":1}
        raw = read("https://api.stlouisfed.org/fred/series/vintagedates?" + urllib.parse.urlencode(params))
        payload = json.loads(raw)
        dates = payload.get("vintage_dates", [])
        if (len(dates) != 1 or int(payload.get("count", 0)) < 1 or payload.get("offset", 0) != 0
                or payload.get("sort_order", "asc") != "asc" or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", dates[0])):
            raise ValueError("Unknown archive coverage boundary")
        first = pd.Timestamp(dates[0])
        if first > pd.Timestamp(end):
            raise ValueError("Future archive boundary")
        return first, raw

    def _fetch_vintages(self, name: str, start: str, end: str, key: str) -> MacroSeries:
        cursor, last = pd.Timestamp(start), pd.Timestamp(end)
        if cursor > last or cursor.tzinfo is not None or last.tzinfo is not None:
            raise ValueError("Invalid macro date range")
        frames, digest, requests, unavailable = [], hashlib.sha256(), 0, []
        deadline = time.monotonic() + max(30, self.timeout)

        def read_history(url: str) -> bytes:
            nonlocal requests
            for attempt in range(2):
                remaining = deadline - time.monotonic()
                if requests >= 16 or remaining <= 0:
                    raise ValueError("Macro history request budget exhausted")
                requests += 1
                try:
                    return self._read(url, min(self.timeout, remaining))
                except urllib.error.HTTPError:
                    raise  # Includes authentication, bad arguments and rate limits.
                except (TimeoutError, ConnectionError, urllib.error.URLError) as exc:
                    reason = getattr(exc, "reason", exc)
                    if attempt or isinstance(reason, ssl.SSLCertVerificationError):
                        raise
            raise ValueError("Macro read did not complete")

        first, discovery = self._first_vintage(name, end, key, read_history)
        digest.update(discovery)
        if cursor < first:
            unavailable.append((cursor.date().isoformat(), (first - pd.Timedelta(days=1)).date().isoformat(), "BEFORE_FIRST_ARCHIVED_VINTAGE"))
            cursor = first
        while cursor <= last:
            # Bound real-time windows and use the long real-time-period output.
            # It preserves revisions without the wide vintage matrix's date cap.
            stop = min(cursor + pd.Timedelta(days=1459), last)
            remaining = deadline - time.monotonic()
            if requests >= 16 or remaining <= 0:
                raise ValueError("Macro history request budget exhausted")
            params = {"series_id": SERIES[name][0], "api_key": key, "file_type": "json", "output_type": 1,
                      "observation_start": start, "observation_end": stop.date().isoformat(), "realtime_start": cursor.date().isoformat(),
                      "realtime_end": stop.date().isoformat(), "limit": 100000}
            try:
                raw = read_history("https://api.stlouisfed.org/fred/series/observations?" + urllib.parse.urlencode(params))
            except urllib.error.HTTPError as exc:
                if exc.code != 400:
                    raise
                error = json.loads(exc.read(4096))
                archive_message = "Bad Request. The series does not exist in ALFRED but may exist in FRED. Try setting realtime_start and realtime_end to today's date or removing the realtime_start and realtime_end variables."
                if error.get("error_code") != 400 or " ".join(str(error.get("error_message", "")).split()) != archive_message:
                    raise
                # This exact response denotes no archive in the requested real-
                # time period. Never treat auth/rate-limit/other 400s as gaps.
                gap = (cursor.date().isoformat(), stop.date().isoformat(), "NO_ARCHIVED_SERIES_IN_PERIOD")
                unavailable.append(gap)
                digest.update(json.dumps(gap).encode())
                cursor = stop + pd.Timedelta(days=1)
                continue
            digest.update(raw)
            payload = json.loads(raw)
            if not (payload.get("count") == 0 and payload.get("observations") == []):
                item = parse_vintages(name, payload, datetime.now(timezone.utc), hashlib.sha256(raw).hexdigest())
                frames.append(item.frame)
            else:
                unavailable.append((cursor.date().isoformat(), stop.date().isoformat(), "NO_OBSERVATIONS_IN_PERIOD"))
            cursor = stop + pd.Timedelta(days=1)
        if not frames:
            raise ValueError("No vintage history in requested period")
        frame = pd.concat(frames, ignore_index=True).sort_values(["available_at", "observation_date"])
        identity = ["observation_date", "available_at"]
        duplicates = frame.loc[frame.duplicated(identity, keep=False)]
        if not duplicates.empty and (duplicates.groupby(identity).value.nunique(dropna=False) > 1).any():
            raise ValueError("Conflicting macro vintage values")
        frame = frame.drop_duplicates(identity).reset_index(drop=True)
        return MacroSeries(name, frame, "alfred_conservative_date", datetime.now(timezone.utc), digest.hexdigest(), requests, tuple(unavailable), first.date().isoformat())

    def _fetch(self, name: str, start: str, end: str, strict: bool) -> MacroSeries:
        key = os.getenv("FRED_API_KEY")
        if strict and not key:
            raise GoldAgentError("MACRO_VINTAGES_UNAVAILABLE", "Historical vintages require configured FRED access.", 503)
        try:
            if key:
                return self._fetch_vintages(name, start, end, key)
            url = "https://fred.stlouisfed.org/graph/fredgraph.csv?" + urllib.parse.urlencode({"id": SERIES[name][0], "cosd": start, "coed": end})
            raw = self._read(url, self.timeout)
            retrieved = datetime.now(timezone.utc)
            digest = hashlib.sha256(raw).hexdigest()
            return parse_snapshot(name, raw.decode("utf-8-sig"), retrieved, digest)
        except (OSError, ValueError, KeyError, TypeError):
            # No raw URL, key, response or exception message crosses this boundary.
            raise GoldAgentError("MACRO_DATA_UNAVAILABLE", "Public macro data is unavailable; no estimates were substituted.", 503) from None

    async def series(self, name: str, start: str, end: str, strict: bool = False) -> MacroSeries:
        if name not in SERIES:
            raise ValueError("Unsupported macro series")
        key = (name, start, end, strict, bool(os.getenv("FRED_API_KEY")))
        cached = self._snapshots.get(key)
        if cached and (datetime.now(timezone.utc) - cached.retrieved_at).total_seconds() < 3600:
            return cached
        result = await asyncio.to_thread(self._fetch, name, start, end, strict)
        if len(self._snapshots) >= 12:
            self._snapshots.clear()  # Public-only bounded cache; never contains holdings/chat.
        self._snapshots[key] = result
        return result
