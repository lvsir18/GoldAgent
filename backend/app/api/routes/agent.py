from __future__ import annotations

import asyncio
import json
import uuid
import time
from contextlib import suppress
from typing import Any, Awaitable, Callable, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from src.errors import ConfigurationError, ExternalProviderError

from ..dependencies import get_current_user_id, get_database
from ...agent.graph import build_agent_runtime
from ...db.models import AgentRun, PortfolioRecord, RiskProfile, ToolCallRecord, UserProfile
from ...services.research import research_evidence
from ...db.repositories import AgentRunRepository, SessionRepository
from ...db.session import Database
from ...tools.registry import build_tool_registry

router = APIRouter(tags=["agent"])


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=10000)
    session_id: str | None = None
    mode: Literal["quick", "deep"] = "quick"


def session_title_from_message(message: str, limit: int = 36) -> str:
    """Create a compact, deterministic title from the first user question."""
    normalized = " ".join(message.split()).strip()
    if not normalized:
        return "新会话"
    return normalized if len(normalized) <= limit else f"{normalized[:limit].rstrip()}…"


async def _ensure_session(database: Database, user_id: str, session_id: str | None):
    async with database.session() as session:
        repository = SessionRepository(session, user_id)
        item = await repository.get(session_id) if session_id else None
        if session_id and not item:
            raise HTTPException(404, "Session not found")
        return item or await repository.create()


ProgressCallback = Callable[[str, dict[str, Any]], Awaitable[None]]


def public_run_failure(exc: BaseException) -> tuple[str, str]:
    if isinstance(exc, TimeoutError):
        return "AGENT_RUN_TIMEOUT", "本次研究超过时间限制，尚未完成。会话记录已保留，请缩小问题范围后重试。"
    if isinstance(exc, ExternalProviderError):
        if (exc.details or {}).get("http_status") in {401, 403}:
            return "CONFIGURATION_ERROR", "此功能暂未配置完成，请联系网站维护者。"
        if (exc.details or {}).get("kind") == "timeout":
            return "MODEL_TIMEOUT", "模型响应超时，本次研究未完成。会话记录已保留，可以稍后重试。"
        return "MODEL_UNAVAILABLE", "模型服务暂时不可用，本次研究未完成。会话记录已保留，请稍后重试。"
    if isinstance(exc, ConfigurationError):
        return "CONFIGURATION_ERROR", "此功能暂未配置完成，请联系网站维护者。"
    return "AGENT_RUN_FAILED", "研究暂未完成，请稍后重试；若持续出现，请联系网站维护者。"


async def _load_user_context(database: Database, user_id: str) -> tuple[dict[str, Any] | None, dict[str, Any], dict[str, Any] | None]:
    async with database.session() as session:
        portfolio = await session.scalar(select(PortfolioRecord).where(PortfolioRecord.user_id == user_id))
        profile = await session.scalar(select(UserProfile).where(UserProfile.user_id == user_id))
        risk = await session.scalar(select(RiskProfile).where(RiskProfile.user_id == user_id))
    portfolio_context = None if portfolio is None else {
        "grams": portfolio.grams,
        "average_cost": portfolio.average_cost,
        "planned_investment": portfolio.planned_investment,
        "currency": portfolio.currency,
    }
    risk_context = None if risk is None else {
        "risk_level": risk.risk_level,
        "max_drawdown_pct": risk.max_drawdown_pct,
        "horizon": risk.horizon,
        "notes": risk.notes,
    }
    preferences = dict(profile.preferences or {}) if profile else {}
    if profile and profile.display_name:
        preferences["display_name"] = profile.display_name
    return portfolio_context, preferences, risk_context


async def _save_run_failure(
    database: Database, user_id: str, run_id: str, exc: BaseException, status: str,
    *, diagnostics: dict[str, Any] | None = None, duration_ms: int = 0,
) -> None:
    detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
    async with database.session() as session:
        repository = AgentRunRepository(session, user_id)
        run = await repository.get(run_id)
        if run:
            diagnostics = diagnostics or {}
            if diagnostics.get("stage")=="save_result":
                diagnostics={**diagnostics,"termination_reason":"cancelled" if status=="cancelled" else "request_or_runtime_error"}
            attempts = diagnostics.get("model_attempts", [])
            run.state = {**(run.state or {}),
                "error_code": "AGENT_RUN_CANCELLED" if status == "cancelled" else public_run_failure(exc)[0],
                "metrics": {
                    "duration_ms": duration_ms, "stage": diagnostics.get("stage"),
                    "phases": diagnostics.get("phases", []), "model_attempts": attempts,
                    "llm_calls": len(attempts) or sum(p.get("attempts", 1) for p in diagnostics.get("phases", [])),
                    "tool_calls": len(diagnostics.get("tools", [])), "tools": diagnostics.get("tools", []),
                    "usage_complete": False,
                    "termination_reason": diagnostics.get("termination_reason"),
                    "synthesis_reason": diagnostics.get("synthesis_reason"),
                    "answer_consistency": diagnostics.get("answer_consistency"),
                },
            }
        await repository.save_failure(run_id, detail, status)


async def _run(
    request: Request, body: ChatRequest, database: Database, user_id: str,
    *, run_id: str | None = None, on_event: ProgressCallback | None = None,
):
    session_item = await _ensure_session(database, user_id, body.session_id)
    run_id = run_id or str(uuid.uuid4())
    async with database.session() as session:
        sessions = SessionRepository(session, user_id)
        previous = await sessions.messages(session_item.id)
        history = [{"role": m.role, "content": m.content} for m in previous]
        if not previous:
            await sessions.rename(session_item.id, session_title_from_message(body.message))
        await sessions.add_message(session_item.id, "user", body.message)
        run = await AgentRunRepository(session, user_id).create(session_item.id, run_id)
        run.state = {"question": body.message, "mode": body.mode}
    started = time.perf_counter()
    runtime = None
    try:
        portfolio_context, user_preferences, risk_profile = await _load_user_context(database, user_id)
        settings = request.app.state.settings.model_copy(update={"agent": request.app.state.settings.agent.model_copy(update={"research_mode": body.mode})})
        if body.mode == "quick":
            settings = settings.model_copy(update={"agent": settings.agent.model_copy(update={"max_steps": min(settings.agent.max_steps, 4), "max_tokens": min(settings.agent.max_tokens, 1600), "run_timeout_seconds": min(settings.agent.run_timeout_seconds, 90)})})
        runtime = build_agent_runtime(
            settings,
            tools=build_tool_registry(
                request.app.state.services, request.app.state.knowledge, user_id,
                portfolio_context=portfolio_context, risk_profile=risk_profile,
            ),
            checkpointer=request.app.state.checkpointer,
        )
        state = await runtime.invoke(
            user_message=body.message,
            user_id=user_id,
            session_id=session_item.id,
            run_id=run_id,
            on_event=on_event,
            portfolio_context=portfolio_context,
            user_preferences=user_preferences,
            risk_profile=risk_profile,
            history=history,
            max_steps=settings.agent.max_steps,
        )
        if hasattr(runtime,"diagnostics"):
            runtime.diagnostics["stage"]="save_result"
        model_attempts = getattr(runtime, "diagnostics", {}).get("model_attempts", [])
        serializable = {
            "run_id": run_id, "session_id": session_item.id, "status": state.get("status"),
            "final_answer": state.get("final_answer"), "verification": state.get("verification_result"),
            "tool_results": state.get("tool_results", []),
            "mode": body.mode,
            "question": body.message,
            "evidence": research_evidence(state.get("tool_results", [])),
            "metrics": {
                "model": settings.agent.model, "provider": settings.agent.provider,
                "llm_calls": state.get("current_step", 0), "tool_calls": len(state.get("tool_results", [])),
                "usage": state.get("usage", {}), "duration_ms": round((time.perf_counter() - started) * 1000),
                "phases": state.get("performance", []),
                "termination_reason": state.get("termination_reason"), "synthesis_reason": state.get("synthesis_reason"),
                "answer_consistency": getattr(runtime,"diagnostics",{}).get("answer_consistency"),
                "model_attempts": model_attempts,
                "usage_complete": bool(model_attempts) and all(a.get("usage_complete", False) for a in model_attempts),
                "reasoning_strategy": settings.agent.deep_reasoning_strategy if body.mode == "deep" else "default",
                "tool_context": {"raw_chars": sum(t.get("raw_chars", 0) for t in state.get("tool_results", [])),
                    "model_chars": sum(t.get("context_chars", 0) for t in state.get("tool_results", []))},
                "budget": {"max_steps": settings.agent.max_steps, "max_tokens_per_response": settings.agent.max_tokens,
                    "planning_max_tokens": settings.agent.planning_max_tokens, "timeout_seconds": settings.agent.run_timeout_seconds},
            },
        }
        async with database.session() as session:
            sessions = SessionRepository(session, user_id)
            await sessions.add_message(session_item.id, "assistant", state.get("final_answer", ""))
            runs = AgentRunRepository(session, user_id)
            await runs.save_state(run_id, serializable, state.get("status", "completed"))
            for item in state.get("tool_results", []):
                await runs.add_tool_call(run_id, item)
        return serializable
    except asyncio.CancelledError as exc:
        await asyncio.shield(_save_run_failure(
            database, user_id, run_id, exc, "cancelled",
            diagnostics=getattr(runtime, "diagnostics", None), duration_ms=round((time.perf_counter() - started) * 1000),
        ))
        raise
    except Exception as exc:
        await _save_run_failure(
            database, user_id, run_id, exc, "failed",
            diagnostics=getattr(runtime, "diagnostics", None), duration_ms=round((time.perf_counter() - started) * 1000),
        )
        raise


@router.post("/chat")
async def chat(request: Request, body: ChatRequest, database: Database = Depends(get_database), user_id: str = Depends(get_current_user_id)):
    result = await _run(request, body, database, user_id)
    return {"success": True, "data": result, "meta": {}}


@router.post("/chat/stream")
async def chat_stream(request: Request, body: ChatRequest, database: Database = Depends(get_database), user_id: str = Depends(get_current_user_id)):
    def encode(event: str, payload: dict[str, Any]) -> str:
        return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

    async def events():
        run_id = str(uuid.uuid4())
        queue: asyncio.Queue[tuple[str, dict[str, Any]]] = asyncio.Queue()

        async def on_event(event: str, payload: dict[str, Any]) -> None:
            await queue.put((event, {"run_id": run_id, **payload}))

        task = asyncio.create_task(
            _run(request, body, database, user_id, run_id=run_id, on_event=on_event)
        )
        yield encode("run_started", {"run_id": run_id, "message": "Agent 已开始执行"})
        try:
            while not task.done() or not queue.empty():
                try:
                    pending = asyncio.create_task(queue.get())
                    try:
                        done, _ = await asyncio.wait({task, pending}, timeout=10, return_when=asyncio.FIRST_COMPLETED)
                        if pending in done:
                            event, payload = pending.result()
                            yield encode(event, payload)
                        elif not done:
                            raise TimeoutError
                    finally:
                        if not pending.done():
                            pending.cancel()
                            with suppress(asyncio.CancelledError):
                                await pending
                except TimeoutError:
                    if await request.is_disconnected():
                        task.cancel()
                        with suppress(asyncio.CancelledError):
                            await task
                        return
                    yield encode(
                        "run_progress",
                        {"run_id": run_id, "stage": "waiting", "message": "仍在执行，请稍候…"},
                    )

            result = await task
            answer = result.get("final_answer") or ""
            for start in range(0, len(answer), 120):
                yield encode("answer_delta", {"run_id": run_id, "delta": answer[start:start + 120]})
            yield encode(
                "run_finished",
                {"run_id": run_id, "session_id": result["session_id"], "status": result["status"], "evidence": result.get("evidence", {})},
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            code, message = public_run_failure(exc)
            yield encode(
                "error",
                {"run_id": run_id, "code": code, "message": message},
            )
        finally:
            if not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/agent/runs")
async def list_runs(database: Database = Depends(get_database), user_id: str = Depends(get_current_user_id)):
    async with database.session() as session:
        items = list((await session.scalars(select(AgentRun).where(AgentRun.user_id == user_id).order_by(AgentRun.created_at.desc()).limit(100))).all())
    return {"success": True, "data": [{"id": i.id, "session_id": i.session_id, "status": i.status, "question": (i.state or {}).get("question", ""), "error": i.error, "created_at": i.created_at.isoformat()} for i in items], "meta": {}}


class FeedbackRequest(BaseModel):
    value: Literal["helpful", "unhelpful"]


@router.post("/agent/runs/{run_id}/feedback")
async def run_feedback(run_id: str, body: FeedbackRequest, database: Database = Depends(get_database), user_id: str = Depends(get_current_user_id)):
    async with database.session() as session:
        run = await AgentRunRepository(session, user_id).get(run_id)
        if not run:
            raise HTTPException(404, "Agent run not found")
        run.state = {**(run.state or {}), "feedback": body.value}
    return {"success": True, "data": {"saved": True}, "meta": {}}


@router.get("/agent/runs/{run_id}")
async def get_run(run_id: str, database: Database = Depends(get_database), user_id: str = Depends(get_current_user_id)):
    async with database.session() as session:
        item = await AgentRunRepository(session, user_id).get(run_id)
        if not item:
            raise HTTPException(404, "Agent run not found")
        return {"success": True, "data": {"id": item.id, "status": item.status, "state": item.state, "error": item.error}, "meta": {}}


@router.get("/agent/runs/{run_id}/tools")
async def get_run_tools(run_id: str, database: Database = Depends(get_database), user_id: str = Depends(get_current_user_id)):
    async with database.session() as session:
        if not await AgentRunRepository(session, user_id).get(run_id):
            raise HTTPException(404, "Agent run not found")
        items = list((await session.scalars(select(ToolCallRecord).where(ToolCallRecord.run_id == run_id).order_by(ToolCallRecord.created_at))).all())
    data = [{"id": i.id, "tool": i.tool_name, "arguments": i.arguments, "result": i.result, "status": i.status, "duration_ms": i.duration_ms, "source": i.source, "error": i.error} for i in items]
    return {"success": True, "data": data, "meta": {"count": len(data)}}
