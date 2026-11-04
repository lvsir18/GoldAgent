"""Task-local model request limits and content-free attempt diagnostics."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Awaitable, Callable


@dataclass
class ModelExecution:
    deadline: float
    max_attempts: int
    on_attempt: Callable[[dict[str, Any]], None]
    on_retry: Callable[[], Awaitable[None]]


current_execution: ContextVar[ModelExecution | None] = ContextVar("model_execution", default=None)


@contextmanager
def model_execution(execution: ModelExecution):
    token = current_execution.set(execution)
    try:
        yield
    finally:
        current_execution.reset(token)
