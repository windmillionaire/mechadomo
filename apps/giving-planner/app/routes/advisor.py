"""AI Giving Advisor threads, zero-leak SSE streaming, and canonical proposal routes."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.prompts import build_advisor_prompt, export_advisor_workspace
from app.proposals import GivingProposalContext
from app.routes.deps import (
    build_user_overview,
    check_usage_limits,
    estimate_cost_usd,
    get_applied_proposals_cache,
    get_bridge_hub,
    get_current_user,
    get_db,
    get_proposal_registry,
    get_runner,
    get_settings,
)
from app.routes.schemas import (
    AdvisorMessageRequest,
    AdvisorThreadCreateRequest,
    ApplyProposalPayload,
    BatchApplyProposalsPayload,
    DismissProposalsPayload,
)
from toolbox_core.agent_runner import (
    ToolboxAgentRunner,
    format_recovery_transcript,
    format_sse_event,
)
from toolbox_core.proposals import ProposalError, ProposalUndoExpiredError, normalize_proposal

router = APIRouter()


def _remember_proposal(request: Request, user_id: str, proposal: dict[str, Any]) -> None:
    pid = str(proposal.get("id") or "")
    if not pid:
        return
    stored = dict(proposal)
    stored.setdefault("proposal_type", stored.get("action", ""))
    get_db(request).replace_proposal(user_id, pid, stored)
    cache = get_applied_proposals_cache(request)
    cache[(user_id, pid)] = stored
    if len(cache) > 400:
        oldest_key = next(iter(cache))
        cache.pop(oldest_key, None)


def _load_proposal_for_user(request: Request, user_id: str, proposal_id: str) -> dict[str, Any] | None:
    pid = (proposal_id or "").strip()
    if not pid:
        return None
    found = get_db(request).find_proposal(user_id, pid)
    if found is not None:
        return dict(found[1])
    cached = get_applied_proposals_cache(request).get((user_id, pid))
    return dict(cached) if cached is not None else None


@router.get("/api/advisor/threads")
def api_list_threads(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    return get_db(request).list_advisor_threads(user["id"])


@router.post("/api/advisor/threads", status_code=201)
def api_create_thread(
    request: Request,
    body: AdvisorThreadCreateRequest | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    req = body or AdvisorThreadCreateRequest()
    return get_db(request).create_advisor_thread(user["id"], title=req.title)


@router.get("/api/advisor/threads/{thread_id}")
def api_get_thread(
    request: Request, thread_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    thread = get_db(request).get_advisor_thread(user["id"], thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Advisor thread not found.")
    return thread


@router.delete("/api/advisor/threads/{thread_id}")
def api_delete_thread(
    request: Request, thread_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, bool]:
    if not get_db(request).delete_advisor_thread(user["id"], thread_id):
        raise HTTPException(status_code=404, detail="Advisor thread not found.")
    return {"deleted": True}


@router.post("/api/advisor/cancel")
async def api_advisor_cancel(
    request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, bool]:
    cancelled = await get_runner(request).cancel(user["id"])
    return {"cancelled": cancelled}


@router.post("/api/advisor/proposals/{proposal_id}/apply")
def api_apply_proposal(
    request: Request, proposal_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    db = get_db(request)
    proposal_registry = get_proposal_registry(request)
    stored = _load_proposal_for_user(request, user["id"], proposal_id)
    if stored is None:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    if stored.get("status") == "applied":
        note = str((stored.get("meta") or {}).get("result_summary") or stored.get("result_note") or "Already applied.")
        return {"ok": True, "already_applied": True, "note": note, "summary": note, "proposal": stored}
    ctx = GivingProposalContext(user_id=user["id"], db=db)
    try:
        res = proposal_registry.apply_one(stored, context=ctx, raise_on_error=True)
    except ProposalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    applied_prop = res["proposal"]
    note = str(res.get("summary") or "")
    applied_prop["result_note"] = note
    _remember_proposal(request, user["id"], applied_prop)
    return {
        "ok": True,
        "note": note,
        "summary": note,
        "proposal": applied_prop,
        "undoable": bool(res.get("undoable")),
        "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
        "refresh_hints": list(res.get("refresh_hints") or []),
        "data": dict(res.get("data") or {}),
    }


@router.post("/api/advisor/apply-proposal")
def api_apply_proposal_envelope(
    request: Request,
    body: ApplyProposalPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    proposal_registry = get_proposal_registry(request)
    lookup_id = (body.proposal_id or body.id or "").strip()
    stored = _load_proposal_for_user(request, user["id"], lookup_id) if lookup_id else None
    if stored is not None:
        envelope = stored
    else:
        raw: dict[str, Any] = {
            "action": (body.action or body.proposal_type).strip(),
            "payload": body.payload or {},
        }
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

    ctx = GivingProposalContext(user_id=user["id"], db=db)
    try:
        res = proposal_registry.apply_one(envelope, context=ctx, raise_on_error=True)
    except ProposalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    applied_prop = res["proposal"]
    note = str(res.get("summary") or "")
    applied_prop["result_note"] = note
    _remember_proposal(request, user["id"], applied_prop)
    return {
        "ok": True,
        "note": note,
        "summary": note,
        "proposal": applied_prop,
        "undoable": bool(res.get("undoable")),
        "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
        "refresh_hints": list(res.get("refresh_hints") or []),
        "data": dict(res.get("data") or {}),
    }


@router.post("/api/advisor/proposals/batch-apply")
def api_batch_apply_proposals(
    request: Request,
    body: BatchApplyProposalsPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    proposal_registry = get_proposal_registry(request)
    targets: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for pid in body.proposal_ids:
        clean_pid = str(pid or "").strip()
        if not clean_pid or clean_pid in seen_ids:
            continue
        found = _load_proposal_for_user(request, user["id"], clean_pid)
        if found is not None:
            targets.append(found)
            seen_ids.add(clean_pid)
    for raw_prop in body.proposals:
        if not isinstance(raw_prop, dict):
            continue
        pid = str(raw_prop.get("id") or "").strip()
        if pid and pid in seen_ids:
            continue
        stored = _load_proposal_for_user(request, user["id"], pid) if pid else None
        targets.append(stored if stored is not None else raw_prop)
        if pid:
            seen_ids.add(pid)
    if not targets:
        raise HTTPException(status_code=400, detail="No proposals provided to apply.")

    ctx = GivingProposalContext(user_id=user["id"], db=db)
    batch_res = proposal_registry.apply_batch(targets, context=ctx)
    for prop in batch_res.get("applied") or []:
        _remember_proposal(request, user["id"], prop)
    for prop in batch_res.get("failed") or []:
        if isinstance(prop, dict) and prop.get("id"):
            _remember_proposal(request, user["id"], prop)
    return batch_res


@router.post("/api/advisor/proposals/dismiss")
def api_dismiss_proposals_batch(
    request: Request,
    body: DismissProposalsPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    proposal_registry = get_proposal_registry(request)
    ids = [str(pid).strip() for pid in body.proposal_ids if str(pid).strip()]
    if body.proposal_id.strip():
        ids.insert(0, body.proposal_id.strip())
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise HTTPException(status_code=400, detail="No proposal_id provided to dismiss.")
    dismissed: list[dict[str, Any]] = []
    for pid in ids:
        stored = _load_proposal_for_user(request, user["id"], pid)
        if stored is None or stored.get("status") != "pending":
            continue
        res = proposal_registry.dismiss_one(stored, reason=body.reason)
        updated = res["proposal"]
        _remember_proposal(request, user["id"], updated)
        dismissed.append(updated)
    return {"ok": True, "dismissed": dismissed, "count": len(dismissed)}


@router.post("/api/advisor/proposals/{proposal_id}/dismiss")
def api_dismiss_proposal(
    request: Request, proposal_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    proposal_registry = get_proposal_registry(request)
    stored = _load_proposal_for_user(request, user["id"], proposal_id)
    if stored is None:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    if stored.get("status") == "dismissed":
        return {"ok": True, "proposal": stored}
    try:
        res = proposal_registry.dismiss_one(stored)
    except ProposalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    updated = res["proposal"]
    _remember_proposal(request, user["id"], updated)
    return {"ok": True, "proposal": updated}


@router.post("/api/advisor/proposals/{proposal_id}/undo")
def api_undo_proposal(
    request: Request, proposal_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    db = get_db(request)
    proposal_registry = get_proposal_registry(request)
    stored = _load_proposal_for_user(request, user["id"], proposal_id)
    if stored is None:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    ctx = GivingProposalContext(user_id=user["id"], db=db)
    try:
        res = proposal_registry.undo_applied(stored, context=ctx)
    except ProposalUndoExpiredError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ProposalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    updated = res["proposal"]
    _remember_proposal(request, user["id"], updated)
    return {
        "ok": True,
        "proposal": updated,
        "summary": res.get("summary", ""),
        "refresh_hints": list(res.get("refresh_hints") or []),
        "data": dict(res.get("data") or {}),
    }


@router.post("/api/advisor/threads/{thread_id}/messages")
async def api_send_advisor_message(
    request: Request,
    thread_id: str,
    body: AdvisorMessageRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    cfg = get_settings(request)
    db = get_db(request)
    runner = get_runner(request)
    proposal_registry = get_proposal_registry(request)
    bridge_hub = get_bridge_hub(request)

    uid = user["id"]
    thread = db.get_advisor_thread(uid, thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Advisor thread not found.")
    user_msg = body.message.strip()
    if not user_msg:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    auth_mode = runner.auth_mode_for_role(user["role"])
    check_usage_limits(cfg, db, user, auth_mode=auth_mode)

    if not thread.get("messages"):
        auto_title = " ".join(user_msg.split())[:68]
        db.update_advisor_thread(uid, thread_id, title=auto_title)
    db.add_advisor_message(thread_id, role="user", content=user_msg)

    ov, p_ctx = build_user_overview(
        cfg,
        db,
        user,
        timeframe=body.timeframe,
        year=body.year,
        channel=body.channel,
        custom_from=body.custom_from,
        custom_to=body.custom_to,
    )
    causes = db.list_causes(uid)
    user_settings = db.get_user_settings(uid)
    ws_dir = cfg.user_workspace_dir(uid)
    export_advisor_workspace(
        workspace_dir=ws_dir,
        overview=ov,
        grants=db.list_grants(uid),
        contributions=db.list_contributions(uid),
        orgs=ov["organizations"],
        causes=causes,
        slates=db.list_slates(uid),
        settings=user_settings,
        org_docs=db.list_org_documents_for_user(uid),
        portfolio_context=p_ctx,
    )

    prompt = build_advisor_prompt(
        user_message=user_msg,
        overview=ov,
        causes=causes,
        settings=user_settings,
        portfolio_context=p_ctx,
        client_context=body.client_context,
    )
    model, effort = cfg.effective_models_for_role(user["role"])
    turn_id = uuid.uuid4().hex[:10]
    active_tab = str((body.client_context or {}).get("active_tab") or "")
    bridges_manifest = bridge_hub.manifest_summary({"portfolio": p_ctx} if p_ctx else None)

    prior_msgs = list(thread.get("messages") or [])

    def _build_recovery_prompt() -> str:
        transcript = format_recovery_transcript(prior_msgs)
        return f"{transcript}\n\n{prompt}" if transcript else prompt

    async def _stream() -> AsyncIterator[str]:
        try:
            stream_kwargs: dict[str, Any] = {
                "prompt": prompt,
                "scope_id": uid,
                "turn_id": turn_id,
                "user_id": uid,
                "user_role": user["role"],
                "workspace_dir": ws_dir,
                "conversation_id": thread.get("conversation_id") or "",
                "model": model,
                "effort": effort,
                "active_tab": active_tab,
                "bridges_status": bridges_manifest,
            }
            if isinstance(runner, ToolboxAgentRunner):
                stream_kwargs["fallback_prompt"] = _build_recovery_prompt
            async for ev in runner.stream_turn(**stream_kwargs):
                if ev.get("type") == "done":
                    raw_props = list(ev.get("proposals") or [])
                    valid_props: list[dict[str, Any]] = []
                    for p in raw_props:
                        action = str(p.get("action") or "").strip()
                        if proposal_registry.has(action):
                            item = dict(p)
                            item["proposal_type"] = action
                            valid_props.append(item)
                    cleaned_md = str(ev.get("clean_text") or "")
                    usage = ev.get("usage") or {}
                    resolved_m = str(ev.get("model") or model)
                    cost = estimate_cost_usd(usage, resolved_m)
                    if ev.get("conversation_id"):
                        db.update_advisor_thread(uid, thread_id, conversation_id=str(ev["conversation_id"]))
                    saved_msg = db.add_advisor_message(
                        thread_id,
                        role="assistant",
                        content=cleaned_md,
                        model=resolved_m,
                        effort=effort,
                        tool_steps=list(ev.get("steps") or []),
                        proposals=valid_props,
                        input_tokens=int(usage.get("input_tokens") or 0),
                        output_tokens=int(usage.get("output_tokens") or 0),
                        cached_tokens=int(usage.get("cached_tokens") or 0),
                        cost_usd=cost,
                    )
                    db.record_usage(
                        uid,
                        model=resolved_m,
                        auth_mode=str(ev.get("auth_mode") or auth_mode),
                        input_tokens=int(usage.get("input_tokens") or 0),
                        output_tokens=int(usage.get("output_tokens") or 0),
                        cached_tokens=int(usage.get("cached_tokens") or 0),
                        cost_usd=cost,
                    )
                    yield format_sse_event({**ev, "proposals": saved_msg["proposals"], "message": saved_msg})
                else:
                    yield format_sse_event(ev)
        except asyncio.CancelledError:
            await runner.cancel(uid)
            raise
        except Exception as exc:
            yield format_sse_event({"type": "error", "error": str(exc), "message": str(exc)})

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
