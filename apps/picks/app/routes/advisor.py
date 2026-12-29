"""AI Curator advisor routes: shared toolbox_core proposal/stream lifecycle + Picks thread chat."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from toolbox_core.agent_runner import (
    ToolboxAgentRunner,
    format_recovery_transcript,
    format_sse_event,
)
from toolbox_core.app_routes import register_advisor_routes
from toolbox_core.proposals import ProposalRegistry

from app.config import Settings
from app.db import VALID_MEDIA, PicksDB
from app.prompts import write_workspace_context
from app.proposals import PicksProposalContext
from app.routes.deps import (
    check_picks_usage_budget,
    get_current_user,
    get_db,
    get_monthly_usage_for_budget,
    get_runner,
    get_settings,
    record_ai_usage,
)
from app.routes.schemas import AdvisorChatPayload, CreateThreadPayload
from app.sync_hooks import ExternalSyncManager

threads_router = APIRouter()


@threads_router.get("/api/advisor/threads")
def list_threads(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    return {"threads": db.list_advisor_threads(user["email"])}


@threads_router.post("/api/advisor/threads")
def create_thread(
    request: Request,
    body: CreateThreadPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    thread = db.create_advisor_thread(user["email"], medium=body.medium, title=body.title)
    return {"thread": thread}


@threads_router.get("/api/advisor/threads/{thread_id}")
def get_thread(
    request: Request,
    thread_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    thread = db.get_advisor_thread(user["email"], thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")
    return {"thread": thread}


@threads_router.delete("/api/advisor/threads/{thread_id}")
def delete_thread(
    request: Request,
    thread_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    db = get_db(request)
    if not db.delete_advisor_thread(user["email"], thread_id):
        raise HTTPException(status_code=404, detail="Thread not found.")
    return {"ok": True}


@threads_router.post("/api/advisor/threads/{thread_id}/cancel")
async def cancel_thread(
    request: Request,
    thread_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    db = get_db(request)
    runner = get_runner(request)
    thread = db.get_advisor_thread(user["email"], thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")
    cancelled = await runner.cancel(thread_id)
    return {"ok": True, "cancelled": cancelled}


@threads_router.post("/api/advisor/threads/{thread_id}/chat")
async def advisor_chat(
    request: Request,
    thread_id: str,
    body: AdvisorChatPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    cfg = get_settings(request)
    db = get_db(request)
    runner = get_runner(request)
    check_picks_usage_budget(cfg, db, user)
    thread = db.get_advisor_thread(user["email"], thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")
    msg_text = body.message.strip()
    if not msg_text:
        raise HTTPException(status_code=400, detail="Message is required.")

    medium = body.medium if body.medium in VALID_MEDIA else thread.get("medium", "book")
    if thread["title"] == "Curator Chat":
        db.update_advisor_thread(user["email"], thread_id, title=msg_text[:60])
    db.append_advisor_message(thread_id, role="user", content=msg_text)

    workspace_dir = cfg.user_workspace_dir(user["email"])
    taste_summary = db.compute_taste_summary(user["email"], medium)
    active_trail = db.get_trail(user["email"], body.trail_id) if body.trail_id else None
    write_workspace_context(
        workspace_dir,
        data_dir=cfg.data_dir,
        medium=medium,
        taste_summary=taste_summary,
        active_trail=active_trail,
    )

    role = str(user["role"])
    model = cfg.resolve_auto_model(role, "chat")
    effort = cfg.admin_default_effort if role == "admin" else cfg.member_default_effort

    prior_msgs = list(thread.get("messages") or [])

    def _build_recovery_prompt() -> str:
        transcript = format_recovery_transcript(prior_msgs)
        return f"{transcript}\n\n{msg_text}" if transcript else msg_text

    async def event_stream() -> AsyncIterator[str]:
        try:
            stream_kwargs: dict[str, Any] = {
                "user_id": user["email"],
                "user_role": role,
                "scope_id": thread_id,
                "workspace_dir": workspace_dir,
                "prompt": msg_text,
                "conversation_id": str(thread.get("conversation_id") or ""),
                "model": model,
                "effort": effort,
                "active_tab": body.active_tab or "explore",
            }
            if isinstance(runner, ToolboxAgentRunner):
                stream_kwargs["fallback_prompt"] = _build_recovery_prompt
            async for ev in runner.stream_turn(**stream_kwargs):
                if ev.get("type") == "done":
                    if ev.get("conversation_id"):
                        db.update_advisor_thread(
                            user["email"],
                            thread_id,
                            conversation_id=str(ev["conversation_id"]),
                        )
                    saved_msg = db.append_advisor_message(
                        thread_id,
                        role="assistant",
                        content=str(ev.get("clean_text") or ""),
                        proposals=list(ev.get("proposals") or []),
                        steps=list(ev.get("steps") or []),
                        model_used=str(ev.get("model") or model),
                    )
                    record_ai_usage(
                        db,
                        user["email"],
                        workflow="advisor_chat",
                        model=str(ev.get("model") or model),
                        usage=ev.get("usage") if isinstance(ev.get("usage"), dict) else {},
                        auth_mode=str(
                            ev.get("auth_mode")
                            or (
                                "subscription"
                                if (role == "admin" and cfg.admin_auth_mode != "api_key")
                                else "api_key"
                            )
                        ),
                    )
                    yield format_sse_event({**ev, "message": saved_msg})
                else:
                    yield format_sse_event(ev)
        except Exception as exc:
            yield format_sse_event({"type": "error", "error": str(exc), "message": str(exc)})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def register_picks_advisor_routes(
    app: FastAPI,
    *,
    cfg: Settings,
    db: PicksDB,
    sync_mgr: ExternalSyncManager,
    runner: ToolboxAgentRunner,
    proposal_registry: ProposalRegistry,
    get_current_user_dep: Callable[..., Any],
) -> APIRouter:
    """Register Picks' proposal/stream routes via ``toolbox_core.app_routes.register_advisor_routes``."""

    def _prepare_stream_turn(
        user: dict[str, Any],
        _body: Any,
        workspace_dir: Path,
        _thread: dict[str, Any] | None,
    ) -> None:
        taste_summary = db.compute_taste_summary(user["email"], "book")
        write_workspace_context(
            workspace_dir,
            data_dir=cfg.data_dir,
            medium="book",
            taste_summary=taste_summary,
            active_trail=None,
        )

    def _record_advisor_usage(
        user: dict[str, Any],
        used_model: str,
        usage: dict[str, Any],
    ) -> None:
        role = str(user.get("role") or "member")
        auth_mode = "subscription" if (role == "admin" and cfg.admin_auth_mode != "api_key") else "api_key"
        record_ai_usage(
            db,
            user["email"],
            workflow="advisor_chat",
            model=used_model,
            usage=usage,
            auth_mode=auth_mode,
        )

    core_router = register_advisor_routes(
        app,
        settings=cfg,
        get_current_user=get_current_user_dep,
        runner=runner,
        proposal_registry=proposal_registry,
        store=db,
        proposal_context_builder=lambda user: PicksProposalContext(
            user_email=user["email"],
            db=db,
            sync_mgr=sync_mgr,
        ),
        prepare_turn=_prepare_stream_turn,
        default_thread_title="Curator Chat",
        get_monthly_usage=lambda email: get_monthly_usage_for_budget(db, email),
        record_usage=_record_advisor_usage,
    )
    app.include_router(threads_router)
    return core_router
