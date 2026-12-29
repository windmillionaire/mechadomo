"""AI Health Advisor threads, SSE streaming, proposals, weekly reviews, and evening check-in routes."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.db import new_id
from app.parsers import now_in_tz
from app.prompts import (
    StreamingProposalSanitizer,
    build_advisor_prompt,
    build_daily_checkin_prompt,
    build_weekly_review_prompt,
    extract_proposals_from_response,
)
from app.proposals import (
    ALLOWED_HEALTH_PROPOSAL_ACTIONS,
    PROPOSAL_FENCE_TAG,
    HealthProposalContext,
)
from app.routes.deps import (
    check_usage_limits,
    commit_parsed_items,
    export_user_workspace,
    fire_push_daily_summary,
    fire_push_mark_done,
    get_current_user,
    get_db,
    get_proposal_registry,
    get_push,
    get_runner,
    get_settings,
    sse_event,
    user_tz,
)
from app.routes.schemas import (
    ApplyProposalRequest,
    BatchApplyProposalsRequest,
    ChatRequest,
    DailyCheckinRequest,
    DismissProposalsRequest,
    ThreadCreateRequest,
)
from toolbox_core.agent_runner import ToolboxAgentRunner, format_recovery_transcript
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.proposals import ProposalError, ProposalUndoExpiredError, normalize_proposal
from toolbox_core.tz import today_in_tz

router = APIRouter()


def _make_proposal_ctx(
    request: Request,
    uid: str,
    tz: str,
    *,
    title: str = "",
    summary: str = "",
    thread_id: str = "",
) -> HealthProposalContext:
    db = get_db(request)
    push = get_push(request)

    def _on_checkin_logged(u: str, eff_date: str, eff_tz: str) -> None:
        fire_push_mark_done(push, u, "evening", eff_date)
        fire_push_daily_summary(db, push, u, eff_tz)

    return HealthProposalContext(
        user_id=uid,
        db=db,
        tz=tz,
        today_dt=today_in_tz(tz),
        proposal_title=title,
        proposal_summary=summary,
        thread_id=thread_id,
        commit_parsed_items_fn=commit_parsed_items,
        on_checkin_logged=_on_checkin_logged,
    )


def _persist_proposal_envelope(request: Request, uid: str, envelope: dict[str, Any]) -> dict[str, Any]:
    pid = str(envelope.get("id") or "").strip()
    if not pid:
        return envelope
    updated = get_db(request).update_proposal_record(
        uid,
        pid,
        status=str(envelope.get("status") or "pending"),
        applied_at=envelope.get("applied_at"),
        undo_payload=envelope.get("undo_payload"),
        meta=envelope.get("meta"),
    )
    return updated if updated is not None else envelope


async def _stream_agent_events(
    agy: Any,
    *,
    scope_key: str,
    turn_id: str,
    user_id: str,
    user_role: str,
    workspace_dir: Path,
    prompt: str,
    conversation_id: str = "",
    model: str = "",
    effort: str = "high",
    active_tab: str = "",
    fallback_prompt: str | Callable[[], str] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Stream normalized advisor events across ToolboxAgentRunner.stream_turn and test FakeRunners."""
    if hasattr(agy, "stream_turn") and callable(agy.stream_turn):
        acc_clean = ""
        stream_kwargs: dict[str, Any] = {
            "prompt": prompt,
            "scope_id": scope_key,
            "turn_id": turn_id,
            "user_id": user_id,
            "user_role": user_role,
            "workspace_dir": workspace_dir,
            "conversation_id": conversation_id,
            "model": model,
            "effort": effort,
            "active_tab": active_tab,
        }
        if fallback_prompt is not None and isinstance(agy, ToolboxAgentRunner):
            stream_kwargs["fallback_prompt"] = fallback_prompt
        async for ev in agy.stream_turn(**stream_kwargs):
            etype = ev.get("type")
            if etype == "text_delta":
                chunk = str(ev.get("text") or "")
                if chunk:
                    acc_clean += chunk
                    yield {"type": "delta", "text": chunk, "content": acc_clean}
            elif etype in {"tool_start", "tool_end"}:
                yield {"type": "step", "step": ev.get("step") or ev}
            elif etype == "done":
                raw_props = [
                    p
                    for p in (ev.get("proposals") or [])
                    if isinstance(p, dict) and p.get("action") in ALLOWED_HEALTH_PROPOSAL_ACTIONS
                ]
                yield {
                    **ev,
                    "clean_text": str(ev.get("clean_text") if ev.get("clean_text") is not None else acc_clean),
                    "proposals": raw_props,
                }
            else:
                yield ev
        return

    # Backwards-compatible adapter for unit-test FakeRunner classes implementing run_turn()
    sanitizer = StreamingProposalSanitizer(PROPOSAL_FENCE_TAG)
    async for ev in agy.run_turn(
        scope_key=scope_key,
        turn_id=turn_id,
        user_id=user_id,
        user_role=user_role,
        workspace_dir=workspace_dir,
        prompt=prompt,
        conversation_id=conversation_id,
        model=model,
        effort=effort,
        active_tab=active_tab,
    ):
        etype = ev.get("type")
        if etype == "delta":
            safe_content, prop_ev = sanitizer.feed_snapshot(ev.get("content") or "")
            yield {"type": "delta", "content": safe_content}
            if prop_ev:
                yield {"type": "proposal_building", **prop_ev}
        elif etype == "done":
            clean_md, raw_props = extract_proposals_from_response(ev.get("content") or "")
            yield {**ev, "clean_text": clean_md, "proposals": raw_props}
        else:
            yield ev


def _apply_one_proposal_envelope(
    request: Request,
    uid: str,
    prop: dict[str, Any],
    *,
    thread_id: str = "",
) -> dict[str, Any]:
    if prop.get("status") == "applied":
        return {
            "ok": True,
            "proposal": prop,
            "result": {},
            "summary": str((prop.get("meta") or {}).get("result_summary") or prop.get("summary") or ""),
            "undoable": bool((prop.get("meta") or {}).get("undoable")),
            "undo_window_seconds": float((prop.get("meta") or {}).get("undo_window_seconds") or 0.0),
            "refresh_hints": list((prop.get("meta") or {}).get("refresh_hints") or []),
        }
    db = get_db(request)
    proposal_registry = get_proposal_registry(request)
    tz = user_tz(request, db, uid)
    ctx = _make_proposal_ctx(
        request,
        uid,
        tz,
        title=str(prop.get("title") or ""),
        summary=str(prop.get("summary") or ""),
        thread_id=thread_id or str(prop.get("thread_id") or ""),
    )
    try:
        res = proposal_registry.apply_one(prop, context=ctx, raise_on_error=True)
    except ProposalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    updated_prop = _persist_proposal_envelope(request, uid, res["proposal"])
    return {
        "ok": True,
        "proposal": updated_prop,
        "result": dict(res.get("data") or {}),
        "summary": str(res.get("summary") or ""),
        "undoable": bool(res.get("undoable")),
        "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
        "refresh_hints": list(res.get("refresh_hints") or []),
    }


@router.get("/api/advisor/threads")
def list_threads(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {"threads": get_db(request).list_threads(user["id"])}


@router.post("/api/advisor/threads")
def create_thread(
    request: Request, req: ThreadCreateRequest, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    return get_db(request).create_thread(user["id"], req.title)


@router.get("/api/advisor/threads/{thread_id}")
def get_thread_detail(
    request: Request, thread_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    db = get_db(request)
    th = db.get_thread(user["id"], thread_id)
    if not th:
        raise HTTPException(status_code=404, detail="Thread not found.")
    return {
        "thread": th,
        "messages": db.list_messages(user["id"], thread_id),
        "proposals": db.list_proposals(user["id"], thread_id),
    }


@router.delete("/api/advisor/threads/{thread_id}")
def delete_thread(
    request: Request, thread_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, bool]:
    if not get_db(request).delete_thread(user["id"], thread_id):
        raise HTTPException(status_code=404, detail="Thread not found.")
    return {"ok": True}


@router.post("/api/advisor/cancel")
async def cancel_advisor(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
    cancelled = await get_runner(request).cancel(user["id"])
    return {"ok": True, "cancelled": cancelled}


@router.post("/api/advisor/threads/{thread_id}/chat")
async def chat_advisor(
    request: Request,
    thread_id: str,
    req: ChatRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    cfg = get_settings(request)
    db = get_db(request)
    agy = get_runner(request)
    push = get_push(request)
    uid = user["id"]
    th = db.get_thread(uid, thread_id)
    if not th:
        raise HTTPException(status_code=404, detail="Thread not found.")
    auth_mode = agy.auth_mode_for_role(user["role"])
    check_usage_limits(db, cfg, user, auth_mode)

    prior_msgs = db.list_messages(uid, thread_id)
    is_followup = bool(th.get("conversation_id") and prior_msgs)
    if not prior_msgs:
        short_title = req.message.strip().splitlines()[0][:64]
        db.update_thread(uid, thread_id, title=short_title or "Health Advisor")

    db.add_message(uid, thread_id, role="user", content=req.message.strip())
    profile = db.get_profile(uid)
    tz = user_tz(request, db, uid, profile)
    ws, dashboard = export_user_workspace(db, cfg, uid, tz_name=tz)
    prompt = build_advisor_prompt(
        user_message=req.message.strip(),
        profile=profile,
        dashboard=dashboard,
        is_followup=is_followup,
        custom_prompt=load_custom_prompt(cfg.data_dir),
    )
    model = cfg.resolve_auto_model(user["role"], "chat") if req.model in {"", "auto"} else req.model
    effort = cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort
    turn_id = new_id("trn")

    def _build_recovery_prompt() -> str:
        full_prompt = build_advisor_prompt(
            user_message=req.message.strip(),
            profile=profile,
            dashboard=dashboard,
            is_followup=False,
            custom_prompt=load_custom_prompt(cfg.data_dir),
        )
        transcript = format_recovery_transcript(prior_msgs)
        return f"{transcript}\n\n{full_prompt}" if transcript else full_prompt

    async def _stream() -> AsyncIterator[str]:
        async for ev in _stream_agent_events(
            agy,
            scope_key=uid,
            turn_id=turn_id,
            user_id=uid,
            user_role=user["role"],
            workspace_dir=ws,
            prompt=prompt,
            conversation_id=str(th.get("conversation_id") or ""),
            model=model,
            effort=effort,
            active_tab=req.active_tab,
            fallback_prompt=_build_recovery_prompt,
        ):
            if ev["type"] == "done":
                clean_md = str(ev.get("clean_text") or "")
                raw_proposals = list(ev.get("proposals") or [])
                msg = db.add_message(
                    uid,
                    thread_id,
                    role="assistant",
                    content=clean_md,
                    steps=ev.get("steps") or [],
                    model=str(ev.get("model") or model),
                )
                db.update_thread(uid, thread_id, conversation_id=str(ev.get("conversation_id") or ""))
                saved_props = (
                    db.create_proposals(uid, thread_id, msg["id"], raw_proposals) if raw_proposals else []
                )
                if (
                    th.get("kind") == "daily_checkin"
                    and is_followup
                    and not any(p["action"] == "log_checkin_items" for p in saved_props)
                ):
                    db.mark_checkin_thread_completed(uid, thread_id)
                    fire_push_mark_done(push, uid, "evening", str(th.get("checkin_date") or dashboard["today"]))
                db.record_usage(
                    uid,
                    workflow="advisor_chat",
                    model=str(ev.get("model") or model),
                    auth_mode=str(ev.get("auth_mode") or auth_mode),
                    usage=ev.get("usage"),
                )
                yield sse_event(
                    {
                        "type": "done",
                        "message": msg,
                        "proposals": saved_props,
                        "model": str(ev.get("model") or model),
                        "duration_seconds": ev.get("duration_seconds", 0),
                        "elapsed_ms": ev.get("elapsed_ms", 0),
                    }
                )
            else:
                yield sse_event(ev)

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/advisor/proposals/{proposal_id}/apply")
def apply_proposal(
    request: Request,
    proposal_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    uid = user["id"]
    prop = get_db(request).get_proposal(uid, proposal_id)
    if not prop:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    return _apply_one_proposal_envelope(request, uid, prop)


@router.post("/api/advisor/apply-proposal")
def apply_proposal_canonical(
    request: Request,
    body: ApplyProposalRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    uid = user["id"]
    lookup_id = (body.proposal_id or body.id or "").strip()
    stored = get_db(request).get_proposal(uid, lookup_id) if lookup_id else None
    if stored is not None:
        envelope = stored
    else:
        raw: dict[str, Any] = {"action": body.action.strip(), "payload": body.payload or {}}
        if lookup_id:
            raw["id"] = lookup_id
        if body.title.strip():
            raw["title"] = body.title.strip()
        if body.summary.strip():
            raw["summary"] = body.summary.strip()
        try:
            envelope = normalize_proposal(raw)
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return _apply_one_proposal_envelope(request, uid, envelope)


@router.post("/api/advisor/proposals/batch-apply")
def batch_apply_proposals(
    request: Request,
    body: BatchApplyProposalsRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    proposal_registry = get_proposal_registry(request)
    uid = user["id"]
    targets: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for pid in body.proposal_ids:
        clean_pid = str(pid or "").strip()
        if not clean_pid or clean_pid in seen_ids:
            continue
        found = db.get_proposal(uid, clean_pid)
        if found is not None:
            targets.append(found)
            seen_ids.add(clean_pid)
    for raw_prop in body.proposals:
        if not isinstance(raw_prop, dict):
            continue
        pid = str(raw_prop.get("id") or "").strip()
        if pid and pid in seen_ids:
            continue
        stored = db.get_proposal(uid, pid) if pid else None
        targets.append(stored if stored is not None else raw_prop)
        if pid:
            seen_ids.add(pid)
    if not targets:
        raise HTTPException(status_code=400, detail="No proposals provided to apply.")

    tz = user_tz(request, db, uid)
    applied: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    hints: list[str] = []
    for item in targets:
        if item.get("status") != "pending":
            skipped.append(item)
            continue
        ctx = _make_proposal_ctx(
            request,
            uid,
            tz,
            title=str(item.get("title") or ""),
            summary=str(item.get("summary") or ""),
            thread_id=str(item.get("thread_id") or ""),
        )
        res = proposal_registry.apply_one(item, context=ctx, raise_on_error=False)
        persisted = _persist_proposal_envelope(request, uid, res["proposal"])
        if res.get("ok"):
            applied.append(persisted)
            for h in res.get("refresh_hints") or ():
                if h not in hints:
                    hints.append(h)
        else:
            failed.append(persisted)
    return {
        "ok": len(failed) == 0,
        "applied": applied,
        "failed": failed,
        "skipped": skipped,
        "count": len(applied),
        "refresh_hints": hints,
    }


@router.post("/api/advisor/proposals/dismiss")
def dismiss_proposals_batch(
    request: Request,
    body: DismissProposalsRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    proposal_registry = get_proposal_registry(request)
    uid = user["id"]
    ids = [str(pid).strip() for pid in body.proposal_ids if str(pid).strip()]
    if body.proposal_id.strip():
        ids.insert(0, body.proposal_id.strip())
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise HTTPException(status_code=400, detail="No proposal_id provided to dismiss.")
    dismissed: list[dict[str, Any]] = []
    for pid in ids:
        stored = db.get_proposal(uid, pid)
        if stored is None or stored.get("status") != "pending":
            continue
        res = proposal_registry.dismiss_one(stored, reason=body.reason)
        persisted = _persist_proposal_envelope(request, uid, res["proposal"])
        dismissed.append(persisted)
    return {"ok": True, "dismissed": dismissed, "count": len(dismissed)}


@router.post("/api/advisor/proposals/{proposal_id}/dismiss")
def dismiss_proposal(
    request: Request, proposal_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    db = get_db(request)
    proposal_registry = get_proposal_registry(request)
    uid = user["id"]
    stored = db.get_proposal(uid, proposal_id)
    if not stored:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    if stored.get("status") == "pending":
        res = proposal_registry.dismiss_one(stored)
        updated = _persist_proposal_envelope(request, uid, res["proposal"])
    else:
        updated = db.set_proposal_status(uid, proposal_id, "dismissed") or stored
    return {"ok": True, "proposal": updated}


@router.post("/api/advisor/proposals/{proposal_id}/undo")
def undo_proposal(
    request: Request,
    proposal_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    proposal_registry = get_proposal_registry(request)
    uid = user["id"]
    stored = db.get_proposal(uid, proposal_id)
    if not stored:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    tz = user_tz(request, db, uid)
    ctx = _make_proposal_ctx(
        request,
        uid,
        tz,
        title=str(stored.get("title") or ""),
        summary=str(stored.get("summary") or ""),
        thread_id=str(stored.get("thread_id") or ""),
    )
    try:
        res = proposal_registry.undo_applied(stored, context=ctx)
    except ProposalUndoExpiredError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ProposalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    updated = _persist_proposal_envelope(request, uid, res["proposal"])
    return {
        "ok": True,
        "proposal": updated,
        "summary": str(res.get("summary") or ""),
        "refresh_hints": list(res.get("refresh_hints") or []),
        "data": dict(res.get("data") or {}),
    }


@router.get("/api/weekly-reviews")
def list_weekly_reviews(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {"reviews": get_db(request).list_weekly_reviews(user["id"])}


@router.post("/api/weekly-reviews/generate")
async def generate_weekly_review(
    request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> StreamingResponse:
    cfg = get_settings(request)
    db = get_db(request)
    agy = get_runner(request)
    uid = user["id"]
    auth_mode = agy.auth_mode_for_role(user["role"])
    check_usage_limits(db, cfg, user, auth_mode)
    profile = db.get_profile(uid)
    tz = user_tz(request, db, uid, profile)
    ws, dashboard = export_user_workspace(db, cfg, uid, tz_name=tz)
    prompt = build_weekly_review_prompt(
        profile=profile,
        dashboard=dashboard,
        custom_prompt=load_custom_prompt(cfg.data_dir),
    )
    model = cfg.resolve_auto_model(user["role"], "heavy")
    effort = cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort
    turn_id = new_id("wrev")

    async def _stream() -> AsyncIterator[str]:
        async for ev in _stream_agent_events(
            agy,
            scope_key=f"{uid}:review",
            turn_id=turn_id,
            user_id=uid,
            user_role=user["role"],
            workspace_dir=ws,
            prompt=prompt,
            model=model,
            effort=effort,
            active_tab="trends",
        ):
            if ev["type"] == "done":
                clean_md = str(ev.get("clean_text") or "")
                raw_proposals = list(ev.get("proposals") or [])
                review = db.create_weekly_review(
                    uid,
                    week_end_date=dashboard["today"],
                    content=clean_md,
                    model=str(ev.get("model") or model),
                )
                saved_props = []
                proposal_thread_id = ""
                if raw_proposals:
                    th = db.create_thread(uid, f"Weekly Review ({dashboard['today']})")
                    proposal_thread_id = th["id"]
                    msg = db.add_message(
                        uid, th["id"], role="assistant", content=clean_md, model=str(ev.get("model") or model)
                    )
                    saved_props = db.create_proposals(uid, th["id"], msg["id"], raw_proposals)
                db.record_usage(
                    uid,
                    workflow="weekly_review",
                    model=str(ev.get("model") or model),
                    auth_mode=str(ev.get("auth_mode") or auth_mode),
                    usage=ev.get("usage"),
                )
                yield sse_event(
                    {
                        "type": "done",
                        "review": review,
                        "proposals": saved_props,
                        "proposal_thread_id": proposal_thread_id,
                        "model": str(ev.get("model") or model),
                        "duration_seconds": ev.get("duration_seconds", 0),
                    }
                )
            else:
                yield sse_event(ev)

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/advisor/daily-checkin")
async def start_daily_checkin(
    request: Request,
    req: DailyCheckinRequest | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    cfg = get_settings(request)
    db = get_db(request)
    agy = get_runner(request)
    body = req or DailyCheckinRequest()
    uid = user["id"]
    profile = db.get_profile(uid)
    tz = user_tz(request, db, uid, profile)
    now_local = now_in_tz(tz)
    today_str = now_local.date().isoformat()

    if body.force_new:
        th = db.create_thread(
            uid,
            title=f"Evening Check-In ({today_str})",
            kind="daily_checkin",
            checkin_date=today_str,
        )
        existing_msgs: list[dict[str, Any]] = []
    else:
        th, _ = db.get_or_create_checkin_thread(uid, today_str)
        existing_msgs = db.list_messages(uid, th["id"])

    if existing_msgs:

        async def _reuse_stream() -> AsyncIterator[str]:
            yield sse_event(
                {
                    "type": "reused",
                    "thread": th,
                    "messages": existing_msgs,
                    "proposals": db.list_proposals(uid, th["id"]),
                }
            )

        return StreamingResponse(_reuse_stream(), media_type="text/event-stream")

    auth_mode = agy.auth_mode_for_role(user["role"])
    check_usage_limits(db, cfg, user, auth_mode)
    db.add_message(uid, th["id"], role="user", content="Evening Check-In")
    ws, dashboard = export_user_workspace(db, cfg, uid, tz_name=tz)
    prompt = build_daily_checkin_prompt(
        profile=profile,
        dashboard=dashboard,
        current_time_str=now_local.strftime("%H:%M"),
        custom_prompt=load_custom_prompt(cfg.data_dir),
    )
    model = cfg.resolve_auto_model(user["role"], "chat") if body.model in {"", "auto"} else body.model
    effort = cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort
    turn_id = new_id("dchk")

    async def _stream() -> AsyncIterator[str]:
        yield sse_event({"type": "thread", "thread": th})
        async for ev in _stream_agent_events(
            agy,
            scope_key=uid,
            turn_id=turn_id,
            user_id=uid,
            user_role=user["role"],
            workspace_dir=ws,
            prompt=prompt,
            model=model,
            effort=effort,
            active_tab="today",
        ):
            if ev["type"] == "done":
                clean_md = str(ev.get("clean_text") or "")
                raw_proposals = list(ev.get("proposals") or [])
                msg = db.add_message(
                    uid,
                    th["id"],
                    role="assistant",
                    content=clean_md,
                    steps=ev.get("steps") or [],
                    model=str(ev.get("model") or model),
                )
                db.update_thread(uid, th["id"], conversation_id=str(ev.get("conversation_id") or ""))
                saved_props = (
                    db.create_proposals(uid, th["id"], msg["id"], raw_proposals) if raw_proposals else []
                )
                db.record_usage(
                    uid,
                    workflow="daily_checkin",
                    model=str(ev.get("model") or model),
                    auth_mode=str(ev.get("auth_mode") or auth_mode),
                    usage=ev.get("usage"),
                )
                yield sse_event(
                    {
                        "type": "done",
                        "thread": th,
                        "message": msg,
                        "proposals": saved_props,
                        "model": str(ev.get("model") or model),
                        "duration_seconds": ev.get("duration_seconds", 0),
                        "elapsed_ms": ev.get("elapsed_ms", 0),
                    }
                )
            else:
                yield sse_event(ev)

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
