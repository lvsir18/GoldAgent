"""Synthetic HTTP failures only; no external requests or production records."""
import asyncio
import time

import httpx
import pytest
from langchain_core.messages import HumanMessage

from backend.app.llm import gateway as adapter
from backend.app.llm.gateway import OpenAICompatibleGateway
from backend.app.llm.execution import ModelExecution, model_execution
from src.errors import ExternalProviderError


def make_gateway():
    return OpenAICompatibleGateway(
        provider="fixture", model="fixture", api_key="synthetic",
        base_url="https://fixture.invalid", timeout_seconds=0.02,
    )


@pytest.mark.parametrize("failure", ["deadline", "read_timeout", "network", 408, 429, 500, 502, 503, 504])
async def test_transient_failure_retries_once_and_recovers(monkeypatch, failure):
    monkeypatch.setattr(adapter, "RETRY_DELAY_SECONDS", 0.001, raising=False)
    calls = []

    async def post(self, *args, **kwargs):
        calls.append(kwargs["json"])
        request = httpx.Request("POST", "https://fixture.invalid")
        if len(calls) == 1:
            if failure == "deadline":
                await asyncio.sleep(0.1)
            elif failure == "read_timeout":
                raise httpx.ReadTimeout("synthetic", request=request)
            elif failure == "network":
                raise httpx.ConnectError("synthetic", request=request)
            else:
                return httpx.Response(failure, request=request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "recovered"}}]}, request=request)

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    result = await make_gateway().chat([HumanMessage(content="synthetic")])
    assert result.content == "recovered"
    assert len(calls) == 2
    assert calls[0] == calls[1]


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
async def test_permanent_http_errors_are_not_retried(monkeypatch, status):
    calls = 0

    async def post(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        return httpx.Response(status, request=httpx.Request("POST", "https://fixture.invalid"))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    with pytest.raises(ExternalProviderError):
        await make_gateway().chat([HumanMessage(content="synthetic")])
    assert calls == 1


async def test_repeated_failure_stops_after_two_attempts(monkeypatch):
    monkeypatch.setattr(adapter, "RETRY_DELAY_SECONDS", 0.001, raising=False)
    calls = 0

    async def post(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("synthetic")

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    with pytest.raises(ExternalProviderError):
        await make_gateway().chat([HumanMessage(content="synthetic")])
    assert calls == 2


async def test_cancellation_never_starts_another_attempt(monkeypatch):
    calls = 0

    async def post(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        raise asyncio.CancelledError

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    with pytest.raises(asyncio.CancelledError):
        await make_gateway().chat([HumanMessage(content="synthetic")])
    assert calls == 1


@pytest.mark.parametrize("remaining, max_attempts", [(0.01, 2), (10, 1)])
async def test_run_deadline_and_call_budget_prevent_retry(monkeypatch, remaining, max_attempts):
    calls = 0
    records, retries = [], []

    async def post(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("synthetic")

    async def retrying():
        retries.append(True)

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    gateway = make_gateway()
    async with gateway.session():
        with model_execution(ModelExecution(time.monotonic() + remaining, max_attempts, records.append, retrying)):
            with pytest.raises(ExternalProviderError):
                await gateway.chat([HumanMessage(content="synthetic")])
    assert calls == len(records) == 1
    assert records[0]["error_code"] == "timeout"
    assert retries == []


async def test_cancellation_during_backoff_is_immediate(monkeypatch):
    calls = 0
    retry_started = asyncio.Event()

    async def post(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("synthetic")

    async def retrying():
        retry_started.set()

    async def run():
        with model_execution(ModelExecution(time.monotonic() + 10, 2, lambda _: None, retrying)):
            await make_gateway().chat([HumanMessage(content="synthetic")])

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    task = asyncio.create_task(run())
    await asyncio.wait_for(retry_started.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert calls == 1


async def test_request_is_capped_by_remaining_run_time(monkeypatch):
    calls = 0
    records = []

    async def post(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        await asyncio.sleep(1)

    async def retrying():
        pytest.fail("No time remains for retry")

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    gateway = make_gateway()
    gateway.timeout_seconds = 1
    async with gateway.session():
        with model_execution(ModelExecution(time.monotonic() + 0.02, 2, records.append, retrying)):
            with pytest.raises(TimeoutError, match="run deadline"):
                await gateway.chat([HumanMessage(content="synthetic")])
    assert calls == len(records) == 1
    assert records[0]["error_code"] == "timeout"
    assert records[0]["duration_ms"] < 500


@pytest.mark.parametrize("run_remaining, request_timeout, budget_expired, expected", [
    (5, 10, True, TimeoutError),
    (5, 1, True, ExternalProviderError),
    (5, 10, False, ExternalProviderError),
])
async def test_timeout_classification_uses_the_expired_budget_not_a_second_clock_read(
    monkeypatch, run_remaining, request_timeout, budget_expired, expected,
):
    """A timer may expire before a subsequent monotonic reading reaches its cap."""
    calls, records = [], []
    gateway = make_gateway()
    gateway.timeout_seconds = request_timeout

    async def failed(*args):
        calls.append(1)
        error = ExternalProviderError("fixture", "synthetic timeout")
        error.details.update(kind="timeout", retryable=True, request_budget_exhausted=budget_expired)
        raise error

    async def retrying():
        pytest.fail("A single-attempt budget must not retry")

    monkeypatch.setattr(gateway, "_chat_once", failed)
    with model_execution(ModelExecution(time.monotonic() + run_remaining, 1, records.append, retrying)):
        with pytest.raises(expected):
            await gateway.chat([HumanMessage(content="synthetic")])
    assert len(calls) == len(records) == 1
    assert records[0]["error_code"] == "timeout"


async def test_long_retry_after_does_not_create_an_unbounded_wait(monkeypatch):
    calls = 0

    async def post(self, *args, **kwargs):
        nonlocal calls
        calls += 1
        return httpx.Response(429, headers={"Retry-After": "3600"}, request=httpx.Request("POST", "https://fixture.invalid"))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    with pytest.raises(ExternalProviderError):
        await asyncio.wait_for(make_gateway().chat([HumanMessage(content="synthetic")]), 2)
    assert calls == 1
