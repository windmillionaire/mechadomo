"""AI Adviser thread, SSE streaming, cancel, and canonical proposal apply/undo/dismiss routes."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.db import new_id
from app.prompts import StreamingProposalSanitizer, build_advisor_prompt, extract_proposals_from_response
from app.proposals import DecisionsProposalContext
from app.routes.deps import (
    check_usage_limits,
    export_user_workspace,
    get_coach,
    get_current_user,
    get_db,
    get_proposal_registry,
    get_settings,
    sse_event,
    user_tz,
    validate_date,
)
from app.routes.schemas import (
    AdvisorChatRequest,
    AdvisorThreadCreateRequest,
    BatchApplyProposalsRequest,
    DismissProposalsRequest,
)
from toolbox_core.agent_runner import (
    ToolboxAgentRunner,
    format_recovery_transcript,
    format_sse_event,
)
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.proposals import ProposalError, ProposalUndoExpiredError, normalize_proposal
from toolbox_core.tz import today_iso_in_tz

router = APIRouter()


def _proposal_to_envelope(prop: dict[str, Any]) -> dict[str, Any]:
    return normalize_proposal(
        {
            "id": prop["id"],
            "title": prop.get("title") or prop.get("action") or prop.get("action_type") or "Proposal",
            "action": prop.get("action") or prop.get("action_type") or "",
            "summary": prop.get("summary") or "",
            "payload": prop.get("payload") or {},
            "undo_payload": prop.get("undo_payload"),
            "status": prop.get("status") or "pending",
            "applied_at": prop.get("applied_at"),
            "meta": prop.get("meta") or {},
        }
    )


def _raise_proposal_http_error(exc: ProposalError) -> NoReturn:
    cause = exc.__cause__
    if isinstance(cause, HTTPException):
        raise cause from exc
    if isinstance(cause, ProposalError):
        raise HTTPException(status_code=cause.status_code, detail=str(cause)) from exc
    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@router.get("/api/advisor/threads")
def list_advisor_threads(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    return {"threads": db.list_threads(user["id"])}


@router.post("/api/advisor/threads")
def create_advisor_thread(
    request: Request,
    req: AdvisorThreadCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    return {"thread": db.create_thread(user["id"], req.title, decision_id=req.decision_id)}


@router.get("/api/advisor/threads/{thread_id}")
def get_advisor_thread(
    request: Request,
    thread_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    th = db.get_thread(uid, thread_id)
    if not th:
        raise HTTPException(status_code=404, detail="Thread not found.")
    return {
        "thread": th,
        "messages": db.list_messages(uid, thread_id),
        "proposals": db.list_proposals(uid, thread_id),
    }


@router.delete("/api/advisor/threads/{thread_id}")
def delete_advisor_thread(
    request: Request,
    thread_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    db = get_db(request)
    if not db.delete_thread(user["id"], thread_id):
        raise HTTPException(status_code=404, detail="Thread not found.")
    return {"ok": True}


@router.post("/api/advisor/cancel")
async def cancel_advisor(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    coach = get_coach(request)
    cancelled = await coach.cancel(user["id"])
    return {"ok": True, "cancelled": cancelled}


@router.post("/api/advisor/threads/{thread_id}/cancel")
async def cancel_advisor_thread(
    request: Request,
    thread_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    db = get_db(request)
    coach = get_coach(request)
    th = db.get_thread(user["id"], thread_id)
    if not th:
        raise HTTPException(status_code=404, detail="Thread not found.")
    cancelled = await coach.cancel(thread_id)
    if not cancelled:
        cancelled = await coach.cancel(user["id"])
    return {"ok": True, "cancelled": cancelled}


@router.post("/api/advisor/threads/{thread_id}/chat")
async def chat_advisor(
    request: Request,
    thread_id: str,
    req: AdvisorChatRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    db = get_db(request)
    cfg = get_settings(request)
    coach = get_coach(request)
    uid = user["id"]
    th = db.get_thread(uid, thread_id)
    if not th:
        raise HTTPException(status_code=404, detail="Thread not found.")
    auth_mode = coach.auth_mode_for_role(user["role"])
    check_usage_limits(db, cfg, user, auth_mode)

    profile = db.get_profile(uid)
    tz = user_tz(request, db, uid, profile)
    today_str = validate_date(req.today, fallback=today_iso_in_tz(tz))
    target_dec_id = (req.decision_id or th.get("decision_id") or "").strip()

    prior_msgs = db.list_messages(uid, thread_id)
    is_followup = bool(th.get("conversation_id") and prior_msgs)
    if not prior_msgs:
        short_title = req.message.strip().splitlines()[0][:64]
        db.update_thread(uid, thread_id, title=short_title or "AI Adviser", decision_id=target_dec_id)
    elif target_dec_id and target_dec_id != th.get("decision_id"):
        db.update_thread(uid, thread_id, decision_id=target_dec_id)

    db.add_message(uid, thread_id, role="user", content=req.message.strip())
    ws, active_bundle, active_analysis, calibration, all_decisions = export_user_workspace(
        db, cfg, uid, today_str, active_decision_id=target_dec_id
    )
    uses_shared_runner = hasattr(coach, "stream_turn")
    custom_prompt = "" if uses_shared_runner else load_custom_prompt(cfg.data_dir)
    prompt = build_advisor_prompt(
        user_message=req.message.strip(),
        active_decision=active_bundle,
        active_analysis=active_analysis,
        calibration=calibration,
        all_decisions=all_decisions,
        is_followup=is_followup,
        custom_prompt=custom_prompt,
    )
    model = cfg.resolve_auto_model(user["role"], "chat") if req.model in {"", "auto"} else req.model
    effort = cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort
    turn_id = new_id("trn")

    def _build_recovery_prompt() -> str:
        full_prompt = build_advisor_prompt(
            user_message=req.message.strip(),
            active_decision=active_bundle,
            active_analysis=active_analysis,
            calibration=calibration,
            all_decisions=all_decisions,
            is_followup=False,
            custom_prompt=custom_prompt,
        )
        transcript = format_recovery_transcript(prior_msgs)
        return f"{transcript}\n\n{full_prompt}" if transcript else full_prompt

    async def _stream() -> AsyncIterator[str]:
        if uses_shared_runner:
            try:
                stream_kwargs: dict[str, Any] = {
                    "user_id": uid,
                    "user_role": user["role"],
                    "scope_id": uid,
                    "workspace_dir": ws,
                    "prompt": prompt,
                    "conversation_id": str(th.get("conversation_id") or ""),
                    "model": model,
                    "effort": effort,
                    "active_tab": req.active_tab or "work",
                }
                if isinstance(coach, ToolboxAgentRunner):
                    stream_kwargs["fallback_prompt"] = _build_recovery_prompt
                async for ev in coach.stream_turn(**stream_kwargs):
                    if ev.get("type") == "done":
                        clean_md = str(ev.get("clean_text") or "")
                        raw_proposals = list(ev.get("proposals") or [])
                        msg = db.add_message(
                            uid,
                            thread_id,
                            role="assistant",
                            content=clean_md,
                            steps=list(ev.get("steps") or []),
                            model=str(ev.get("model") or model),
                        )
                        db.update_thread(
                            uid,
                            thread_id,
                            conversation_id=str(ev.get("conversation_id") or ""),
                        )
                        saved_props = (
                            db.create_proposals(
                                uid, thread_id, msg["id"], raw_proposals, decision_id=target_dec_id
                            )
                            if raw_proposals
                            else []
                        )
                        db.record_usage(
                            uid,
                            workflow="advisor_chat",
                            model=str(ev.get("model") or model),
                            auth_mode=str(ev.get("auth_mode") or auth_mode),
                            usage=ev.get("usage"),
                        )
                        yield format_sse_event(
                            {
                                **ev,
                                "message": msg,
                                "proposals": saved_props,
                            }
                        )
                    else:
                        yield format_sse_event(ev)
            except Exception as exc:
                yield format_sse_event({"type": "error", "error": str(exc), "message": str(exc)})
            return

        sanitizer = StreamingProposalSanitizer("decisions-proposal")
        async for ev in coach.run_turn(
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
        ):
            if ev["type"] == "delta":
                safe_content, prop_ev = sanitizer.feed_snapshot(ev.get("content") or "")
                yield sse_event({"type": "delta", "content": safe_content})
                if prop_ev:
                    yield sse_event({"type": "proposal_building", **prop_ev})
            elif ev["type"] == "cancelled":
                safe_partial, _ = sanitizer.feed_snapshot(ev.get("content") or "")
                yield sse_event(
                    {
                        "type": "cancelled",
                        "content": safe_partial.strip(),
                        "duration_seconds": ev.get("duration_seconds", 0),
                    }
                )
            elif ev["type"] == "done":
                clean_md, raw_proposals = extract_proposals_from_response(ev.get("content") or "")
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
                    db.create_proposals(uid, thread_id, msg["id"], raw_proposals, decision_id=target_dec_id)
                    if raw_proposals
                    else []
                )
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
    db = get_db(request)
    proposal_registry = get_proposal_registry(request)
    uid = user["id"]
    with db.transaction():
        prop = db.get_proposal(uid, proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        if prop["status"] == "applied":
            return {
                "ok": True,
                "proposal": prop,
                "result": prop.get("applied_result", {}),
                "summary": str((prop.get("meta") or {}).get("result_summary") or prop.get("summary") or ""),
                "undoable": bool((prop.get("meta") or {}).get("undoable")),
                "undo_window_seconds": float((prop.get("meta") or {}).get("undo_window_seconds") or 0.0),
                "refresh_hints": list((prop.get("meta") or {}).get("refresh_hints") or []),
            }

        ctx = DecisionsProposalContext(
            user_id=uid,
            db=db,
            default_decision_id=str(prop.get("decision_id") or ""),
        )
        try:
            res = proposal_registry.apply_one(_proposal_to_envelope(prop), context=ctx, raise_on_error=True)
        except ProposalError as exc:
            _raise_proposal_http_error(exc)

        applied_env = res["proposal"]
        result = dict(res.get("data") or {})
        marked = db.mark_proposal(
            uid,
            proposal_id,
            "applied",
            result,
            undo_payload=applied_env.get("undo_payload"),
            meta=applied_env.get("meta"),
            applied_at=str(applied_env.get("applied_at") or ""),
        )
        return {
            "ok": True,
            "proposal": marked,
            "result": result,
            "summary": res.get("summary", ""),
            "undoable": bool(res.get("undoable")),
            "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
            "refresh_hints": list(res.get("refresh_hints") or []),
        }


@router.post("/api/advisor/proposals/batch-apply")
def batch_apply_proposals(
    request: Request,
    req: BatchApplyProposalsRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    proposal_registry = get_proposal_registry(request)
    uid = user["id"]
    with db.transaction():
        ids = list(dict.fromkeys(str(pid).strip() for pid in req.proposal_ids if str(pid).strip()))
        if not ids:
            raise HTTPException(status_code=400, detail="No proposal_ids provided to apply.")

        applied_out: list[dict[str, Any]] = []
        failed_out: list[dict[str, Any]] = []
        skipped_out: list[dict[str, Any]] = []
        latest_result: dict[str, Any] = {}
        refresh_hints: list[str] = []

        for pid in ids:
            prop = db.get_proposal(uid, pid)
            if not prop:
                failed_out.append({"id": pid, "error": "Proposal not found."})
                continue
            if prop["status"] != "pending":
                skipped_out.append(prop)
                continue
            ctx = DecisionsProposalContext(
                user_id=uid,
                db=db,
                default_decision_id=str(prop.get("decision_id") or ""),
            )
            res = proposal_registry.apply_one(_proposal_to_envelope(prop), context=ctx, raise_on_error=False)
            if res.get("ok"):
                env = res["proposal"]
                data = dict(res.get("data") or {})
                marked = db.mark_proposal(
                    uid,
                    pid,
                    "applied",
                    data,
                    undo_payload=env.get("undo_payload"),
                    meta=env.get("meta"),
                    applied_at=str(env.get("applied_at") or ""),
                )
                if marked:
                    applied_out.append(marked)
                if data.get("decision"):
                    latest_result = data
                for h in res.get("refresh_hints") or []:
                    if h not in refresh_hints:
                        refresh_hints.append(h)
            else:
                env = res["proposal"]
                marked = db.mark_proposal(uid, pid, "failed", {}, meta=env.get("meta"))
                failed_out.append(marked or env)

        return {
            "ok": len(failed_out) == 0,
            "applied": applied_out,
            "failed": failed_out,
            "skipped": skipped_out,
            "count": len(applied_out),
            "result": latest_result,
            "refresh_hints": refresh_hints,
        }


@router.post("/api/advisor/proposals/{proposal_id}/undo")
def undo_proposal(
    request: Request,
    proposal_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    proposal_registry = get_proposal_registry(request)
    uid = user["id"]
    with db.transaction():
        prop = db.get_proposal(uid, proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        ctx = DecisionsProposalContext(
            user_id=uid,
            db=db,
            default_decision_id=str(prop.get("decision_id") or ""),
        )
        try:
            res = proposal_registry.undo_applied(_proposal_to_envelope(prop), context=ctx)
        except ProposalUndoExpiredError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ProposalError as exc:
            _raise_proposal_http_error(exc)

        updated_env = res["proposal"]
        data = dict(res.get("data") or {})
        marked = db.mark_proposal(
            uid,
            proposal_id,
            "undone",
            data,
            undo_payload=None,
            meta=updated_env.get("meta"),
            applied_at=str(updated_env.get("applied_at") or ""),
        )
        return {
            "ok": True,
            "proposal": marked,
            "summary": res.get("summary", ""),
            "result": data,
            "refresh_hints": list(res.get("refresh_hints") or []),
        }


@router.post("/api/advisor/proposals/dismiss")
def dismiss_proposals_batch(
    request: Request,
    req: DismissProposalsRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    proposal_registry = get_proposal_registry(request)
    uid = user["id"]
    ids = [str(pid).strip() for pid in req.proposal_ids if str(pid).strip()]
    if req.proposal_id.strip():
        ids.insert(0, req.proposal_id.strip())
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise HTTPException(status_code=400, detail="No proposal_id provided to dismiss.")
    dismissed: list[dict[str, Any]] = []
    for pid in ids:
        prop = db.get_proposal(uid, pid)
        if not prop or prop["status"] != "pending":
            continue
        res = proposal_registry.dismiss_one(_proposal_to_envelope(prop), reason=req.reason)
        env = res["proposal"]
        marked = db.mark_proposal(uid, pid, "dismissed", {}, meta=env.get("meta"))
        if marked:
            dismissed.append(marked)
    return {"ok": True, "dismissed": dismissed, "count": len(dismissed)}


@router.post("/api/advisor/proposals/{proposal_id}/dismiss")
def dismiss_proposal(
    request: Request,
    proposal_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    proposal_registry = get_proposal_registry(request)
    uid = user["id"]
    prop = db.get_proposal(uid, proposal_id)
    if not prop:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    if prop["status"] == "pending":
        res = proposal_registry.dismiss_one(_proposal_to_envelope(prop))
        env = res["proposal"]
        marked = db.mark_proposal(uid, proposal_id, "dismissed", {}, meta=env.get("meta"))
    else:
        marked = db.mark_proposal(uid, proposal_id, "dismissed", {})
    if not marked:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    return {"ok": True, "proposal": marked}
