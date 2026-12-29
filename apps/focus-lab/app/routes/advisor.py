from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.db import new_id
from app.prompts import StreamingProposalSanitizer, build_advisor_prompt, extract_proposals_from_response
from app.proposals import FocusProposalContext
from app.routes.deps import (
    AppRuntime,
    check_usage_limits,
    export_user_workspace,
    get_current_user,
    get_runtime,
    user_tz,
    validate_date,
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


class AdvisorThreadCreateRequest(BaseModel):
    title: str = "Advisor"


class AdvisorChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=3000)
    today: str = ""
    model: str = "auto"
    active_tab: str = ""


class ApplyProposalPayload(BaseModel):
    proposal_id: str = ""
    id: str = ""
    action: str = ""
    action_type: str = ""
    title: str = ""
    summary: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class BatchApplyProposalsPayload(BaseModel):
    proposal_ids: list[str] = Field(default_factory=list)
    proposals: list[dict[str, Any]] = Field(default_factory=list)


class DismissProposalsPayload(BaseModel):
    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = ""


def _proposal_ctx(
    rt: AppRuntime,
    request: Request,
    uid: str,
    *,
    fallback_title: str = "",
    fallback_summary: str = "",
) -> FocusProposalContext:
    tz = user_tz(rt, request, uid)
    return FocusProposalContext(
        user_id=uid,
        db=rt.db,
        today_str=today_iso_in_tz(tz),
        fallback_title=fallback_title,
        fallback_summary=fallback_summary,
    )


def _apply_envelope_for_user(
    rt: AppRuntime,
    request: Request,
    uid: str,
    envelope: dict[str, Any],
    *,
    persisted_id: str | None = None,
) -> dict[str, Any]:
    if envelope.get("status") == "applied":
        existing_data = dict(envelope.get("applied_result") or {})
        return {
            "ok": True,
            "action": str(envelope.get("action") or envelope.get("action_type") or ""),
            "proposal": envelope,
            "result": existing_data,
            "summary": str(envelope.get("summary") or ""),
            "undoable": bool(envelope.get("undo_payload") is not None),
            "undo_window_seconds": float(rt.proposal_registry.undo_window_seconds),
            "refresh_hints": ["dashboard"],
            **existing_data,
        }

    ctx = _proposal_ctx(
        rt,
        request,
        uid,
        fallback_title=str(envelope.get("title") or ""),
        fallback_summary=str(envelope.get("summary") or ""),
    )
    try:
        res = rt.proposal_registry.apply_one(envelope, context=ctx, raise_on_error=True)
    except ProposalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    applied_prop = dict(res["proposal"])
    applied_prop.setdefault("action_type", applied_prop["action"])
    extra_data = dict(res.get("data") or {})
    if persisted_id:
        stored = rt.db.update_proposal_envelope(
            uid,
            persisted_id,
            applied_prop,
            applied_result=extra_data,
        )
        if stored is not None:
            applied_prop = stored
    return {
        "ok": True,
        "action": applied_prop["action"],
        "proposal": applied_prop,
        "result": extra_data,
        "summary": res.get("summary", ""),
        "undoable": bool(res.get("undoable")),
        "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
        "refresh_hints": list(res.get("refresh_hints") or []),
        **extra_data,
    }


@router.get("/api/advisor/threads")
def list_advisor_threads(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    rt = get_runtime(request)
    return {"threads": rt.db.list_threads(user["id"])}


@router.post("/api/advisor/threads")
def create_advisor_thread(
    request: Request,
    req: AdvisorThreadCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    return {"thread": rt.db.create_thread(user["id"], req.title)}


@router.get("/api/advisor/threads/{thread_id}")
def get_advisor_thread(
    request: Request,
    thread_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    th = rt.db.get_thread(uid, thread_id)
    if not th:
        raise HTTPException(status_code=404, detail="Thread not found.")
    return {
        "thread": th,
        "messages": rt.db.list_messages(uid, thread_id),
        "proposals": rt.db.list_proposals(uid, thread_id),
    }


@router.delete("/api/advisor/threads/{thread_id}")
def delete_advisor_thread(
    request: Request,
    thread_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    rt = get_runtime(request)
    if not rt.db.delete_thread(user["id"], thread_id):
        raise HTTPException(status_code=404, detail="Thread not found.")
    return {"ok": True}


@router.post("/api/advisor/cancel")
async def cancel_advisor(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
    rt = get_runtime(request)
    cancelled = await rt.coach.cancel(user["id"])
    return {"ok": True, "cancelled": cancelled}


@router.post("/api/advisor/threads/{thread_id}/chat")
async def chat_advisor(
    request: Request,
    thread_id: str,
    req: AdvisorChatRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    rt = get_runtime(request)
    uid = user["id"]
    th = rt.db.get_thread(uid, thread_id)
    if not th:
        raise HTTPException(status_code=404, detail="Thread not found.")
    auth_mode = rt.coach.auth_mode_for_role(user["role"])
    check_usage_limits(rt, user, auth_mode)

    profile = rt.db.get_profile(uid)
    tz = user_tz(rt, request, uid, profile)
    today_str = validate_date(req.today, fallback=today_iso_in_tz(tz))
    prior_msgs = rt.db.list_messages(uid, thread_id)
    is_followup = bool(th.get("conversation_id") and prior_msgs)
    if not prior_msgs:
        short_title = req.message.strip().splitlines()[0][:64]
        rt.db.update_thread(uid, thread_id, title=short_title or "Advisor")

    rt.db.add_message(uid, thread_id, role="user", content=req.message.strip())
    ws, analytics = export_user_workspace(rt, uid, today_str, tz_name=tz)
    facet_config = rt.db.get_facet_config(uid)
    user_tags = rt.db.list_user_tags(uid)
    medications = rt.db.list_medications(uid)
    use_shared_runner = isinstance(rt.coach, ToolboxAgentRunner)
    custom_prompt = "" if use_shared_runner else load_custom_prompt(rt.cfg.data_dir)
    prompt = build_advisor_prompt(
        user_message=req.message.strip(),
        profile=profile,
        analytics=analytics,
        user_tags=user_tags,
        medications=medications,
        facet_config=facet_config,
        is_followup=is_followup,
        custom_prompt=custom_prompt,
    )
    model = rt.cfg.resolve_auto_model(user["role"], "chat") if req.model in {"", "auto"} else req.model
    effort = rt.cfg.admin_default_effort if user["role"] == "admin" else rt.cfg.member_default_effort
    turn_id = new_id("trn")

    def _build_recovery_prompt() -> str:
        full_prompt = build_advisor_prompt(
            user_message=req.message.strip(),
            profile=profile,
            analytics=analytics,
            user_tags=user_tags,
            medications=medications,
            facet_config=facet_config,
            is_followup=False,
            custom_prompt=custom_prompt,
        )
        transcript = format_recovery_transcript(prior_msgs)
        return f"{transcript}\n\n{full_prompt}" if transcript else full_prompt

    async def _stream() -> AsyncIterator[str]:
        if use_shared_runner:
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
                    "active_tab": req.active_tab,
                    "fallback_prompt": _build_recovery_prompt,
                }
                async for ev in rt.coach.stream_turn(**stream_kwargs):
                    if ev.get("type") == "done":
                        clean_md = str(ev.get("clean_text") or ev.get("content") or "")
                        raw_props = list(ev.get("proposals") or [])
                        msg = rt.db.add_message(
                            uid,
                            thread_id,
                            role="assistant",
                            content=clean_md,
                            steps=list(ev.get("steps") or []),
                            model=str(ev.get("model") or model),
                        )
                        rt.db.update_thread(
                            uid,
                            thread_id,
                            conversation_id=str(ev.get("conversation_id") or ""),
                        )
                        saved_props = (
                            rt.db.create_proposals(uid, thread_id, msg["id"], raw_props)
                            if raw_props
                            else []
                        )
                        rt.db.record_usage(
                            uid,
                            workflow="advisor_chat",
                            model=str(ev.get("model") or model),
                            auth_mode=str(ev.get("auth_mode") or auth_mode),
                            usage=ev.get("usage"),
                        )
                        yield format_sse_event(
                            {
                                **ev,
                                "type": "done",
                                "message": msg,
                                "proposals": saved_props,
                                "duration_seconds": ev.get("elapsed_s", ev.get("duration_seconds", 0)),
                            }
                        )
                    else:
                        yield format_sse_event(ev)
            except Exception as exc:
                yield format_sse_event({"type": "error", "error": str(exc), "message": str(exc)})
            return

        sanitizer = StreamingProposalSanitizer("focus-proposal")
        async for ev in rt.coach.run_turn(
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
                yield format_sse_event({"type": "delta", "content": safe_content})
                if prop_ev:
                    yield format_sse_event({"type": "proposal_building", **prop_ev})
            elif ev["type"] == "cancelled":
                safe_partial, _ = sanitizer.feed_snapshot(ev.get("content") or "")
                yield format_sse_event(
                    {
                        "type": "cancelled",
                        "content": safe_partial.strip(),
                        "duration_seconds": ev.get("duration_seconds", 0),
                    }
                )
            elif ev["type"] == "done":
                clean_md, raw_proposals = extract_proposals_from_response(ev.get("content") or "")
                msg = rt.db.add_message(
                    uid,
                    thread_id,
                    role="assistant",
                    content=clean_md,
                    steps=ev.get("steps") or [],
                    model=str(ev.get("model") or model),
                )
                rt.db.update_thread(uid, thread_id, conversation_id=str(ev.get("conversation_id") or ""))
                saved_props = (
                    rt.db.create_proposals(uid, thread_id, msg["id"], raw_proposals) if raw_proposals else []
                )
                rt.db.record_usage(
                    uid,
                    workflow="advisor_chat",
                    model=str(ev.get("model") or model),
                    auth_mode=str(ev.get("auth_mode") or auth_mode),
                    usage=ev.get("usage"),
                )
                yield format_sse_event(
                    {
                        "type": "done",
                        "message": msg,
                        "proposals": saved_props,
                        "duration_seconds": ev.get("duration_seconds", 0),
                    }
                )
            else:
                yield format_sse_event(ev)

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/advisor/apply-proposal")
def apply_proposal_canonical(
    request: Request,
    body: ApplyProposalPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    lookup_id = (body.proposal_id or body.id or "").strip()
    stored = rt.db.get_proposal(uid, lookup_id) if lookup_id else None
    if stored is not None:
        return _apply_envelope_for_user(rt, request, uid, stored, persisted_id=stored["id"])

    raw_action = (body.action or body.action_type or "").strip()
    raw: dict[str, Any] = {"action": raw_action, "payload": body.payload or {}}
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
    return _apply_envelope_for_user(rt, request, uid, envelope, persisted_id=None)


@router.post("/api/advisor/proposals/batch-apply")
def batch_apply_proposals(
    request: Request,
    body: BatchApplyProposalsPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    targets: list[tuple[dict[str, Any], str | None]] = []
    seen_ids: set[str] = set()
    for pid in body.proposal_ids:
        clean_pid = str(pid or "").strip()
        if not clean_pid or clean_pid in seen_ids:
            continue
        found = rt.db.get_proposal(uid, clean_pid)
        if found is not None:
            targets.append((found, found["id"]))
            seen_ids.add(clean_pid)
    for raw_prop in body.proposals:
        if not isinstance(raw_prop, dict):
            continue
        pid = str(raw_prop.get("id") or "").strip()
        if pid and pid in seen_ids:
            continue
        found = rt.db.get_proposal(uid, pid) if pid else None
        targets.append((found if found is not None else raw_prop, found["id"] if found else None))
        if pid:
            seen_ids.add(pid)

    if not targets:
        raise HTTPException(status_code=400, detail="No proposals provided to apply.")

    applied: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    refresh_hints: list[str] = []
    for env, persisted_id in targets:
        ctx = _proposal_ctx(
            rt,
            request,
            uid,
            fallback_title=str(env.get("title") or ""),
            fallback_summary=str(env.get("summary") or ""),
        )
        res = rt.proposal_registry.apply_one(env, context=ctx, raise_on_error=False)
        prop_out = dict(res["proposal"])
        prop_out.setdefault("action_type", prop_out.get("action", ""))
        extra_data = dict(res.get("data") or {})
        if persisted_id:
            stored = rt.db.update_proposal_envelope(
                uid,
                persisted_id,
                prop_out,
                applied_result=extra_data if res.get("ok") else None,
            )
            if stored is not None:
                prop_out = stored
        if res.get("ok"):
            applied.append(prop_out)
            for hint in res.get("refresh_hints") or []:
                if hint not in refresh_hints:
                    refresh_hints.append(hint)
        else:
            failed.append(prop_out)

    return {
        "ok": len(failed) == 0,
        "applied": applied,
        "failed": failed,
        "applied_count": len(applied),
        "failed_count": len(failed),
        "refresh_hints": refresh_hints,
    }


@router.post("/api/advisor/proposals/dismiss")
def dismiss_proposals_batch(
    request: Request,
    body: DismissProposalsPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    ids = [str(pid).strip() for pid in body.proposal_ids if str(pid).strip()]
    if body.proposal_id.strip():
        ids.insert(0, body.proposal_id.strip())
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise HTTPException(status_code=400, detail="No proposal_id provided to dismiss.")

    dismissed: list[dict[str, Any]] = []
    for pid in ids:
        stored = rt.db.get_proposal(uid, pid)
        if stored is None or stored.get("status") != "pending":
            continue
        res = rt.proposal_registry.dismiss_one(stored, reason=body.reason)
        updated = rt.db.update_proposal_envelope(uid, pid, res["proposal"], applied_result={})
        dismissed.append(updated or res["proposal"])
    return {"ok": True, "dismissed": dismissed, "count": len(dismissed)}


@router.post("/api/advisor/proposals/{proposal_id}/undo")
def undo_proposal(
    request: Request,
    proposal_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    stored = rt.db.get_proposal(uid, proposal_id)
    if not stored:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    ctx = _proposal_ctx(
        rt,
        request,
        uid,
        fallback_title=str(stored.get("title") or ""),
        fallback_summary=str(stored.get("summary") or ""),
    )
    try:
        res = rt.proposal_registry.undo_applied(stored, context=ctx)
    except ProposalUndoExpiredError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ProposalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    updated = rt.db.update_proposal_envelope(uid, proposal_id, res["proposal"]) or res["proposal"]
    return {
        "ok": True,
        "proposal": updated,
        "summary": res.get("summary", ""),
        "refresh_hints": list(res.get("refresh_hints") or []),
        "data": dict(res.get("data") or {}),
    }


@router.post("/api/advisor/proposals/{proposal_id}/apply")
def apply_proposal(
    request: Request,
    proposal_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    prop = rt.db.get_proposal(uid, proposal_id)
    if not prop:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    return _apply_envelope_for_user(rt, request, uid, prop, persisted_id=prop["id"])


@router.post("/api/advisor/proposals/{proposal_id}/dismiss")
def dismiss_proposal(
    request: Request,
    proposal_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    stored = rt.db.get_proposal(uid, proposal_id)
    if not stored:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    res = rt.proposal_registry.dismiss_one(stored)
    marked = rt.db.update_proposal_envelope(uid, proposal_id, res["proposal"], applied_result={})
    return {"ok": True, "proposal": marked or res["proposal"]}
