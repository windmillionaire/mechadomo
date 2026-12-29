"""AI Advisor threads, streaming, usage, and canonical proposal lifecycle routes."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.agent_runner import ScheduleAgentRunner
from app.prompts import build_advisor_prompt
from app.proposals import ScheduleProposalContext
from app.routes.deps import (
    AppRuntime,
    build_board_payload,
    check_usage_limits,
    get_current_user,
    get_runtime,
    user_today,
)
from app.routes.schemas import (
    AdvisorMessageRequest,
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
from toolbox_core.proposals import ProposalError, ProposalUndoExpiredError

router = APIRouter()


def _load_proposal(rt: AppRuntime, uid: str, proposal_id: str) -> dict[str, Any] | None:
    pid = (proposal_id or "").strip()
    if not pid:
        return None
    found = rt.db.get_proposal(uid, pid)
    if found is not None:
        return found
    cached = rt.applied_proposals_cache.get((uid, pid))
    return dict(cached) if cached is not None else None


def _persist_proposal(
    rt: AppRuntime,
    uid: str,
    envelope: dict[str, Any],
    applied_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    pid = str(envelope.get("id") or "").strip()
    saved = rt.db.save_proposal_envelope(uid, pid, envelope, applied_result=applied_result) if pid else None
    out = saved if saved is not None else dict(envelope)
    if pid:
        rt.applied_proposals_cache[(uid, pid)] = dict(out)
        if len(rt.applied_proposals_cache) > 400:
            rt.applied_proposals_cache.pop(next(iter(rt.applied_proposals_cache)), None)
    return out


@router.get("/api/usage")
def get_usage(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access required.")
    rt = get_runtime(request)
    return {
        "app": rt.db.monthly_usage(None),
        "me": rt.db.monthly_usage(user["id"]),
        "limits": rt.cfg.effective_limits(),
    }


@router.get("/api/advisor/threads")
def list_advisor_threads(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    return {"threads": db.list_threads(user["id"])}


@router.post("/api/advisor/threads")
def create_advisor_thread(
    req: AdvisorThreadCreateRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    thread = db.create_thread(user["id"], title=req.title)
    return {"thread": db.get_thread(user["id"], thread["id"])}


@router.get("/api/advisor/threads/{thread_id}")
def get_advisor_thread(
    thread_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    thread = db.get_thread(user["id"], thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Advisor thread not found.")
    return {"thread": thread}


@router.delete("/api/advisor/threads/{thread_id}")
def delete_advisor_thread(
    thread_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    if not db.delete_thread(user["id"], thread_id):
        raise HTTPException(status_code=404, detail="Advisor thread not found.")
    return {"ok": True}


@router.post("/api/advisor/threads/{thread_id}/cancel")
async def cancel_advisor_turn(
    thread_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    runner = get_runtime(request).runner
    scope_key = f"{user['id']}:{thread_id}"
    cancelled = await runner.cancel(scope_key)
    return {"ok": True, "cancelled": cancelled}


@router.post("/api/advisor/threads/{thread_id}/messages")
async def send_advisor_message(
    thread_id: str,
    req: AdvisorMessageRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    rt = get_runtime(request)
    db = rt.db
    cfg = rt.cfg
    runner = rt.runner
    uid = user["id"]
    check_usage_limits(db, cfg, user)
    th = db.get_thread(uid, thread_id)
    if not th:
        raise HTTPException(status_code=404, detail="Advisor thread not found.")

    scope_key = f"{uid}:{thread_id}"
    if runner.is_running(scope_key):
        raise HTTPException(status_code=409, detail="An advisor turn is already running in this thread.")

    today_iso = user_today(request, db, uid)
    board = build_board_payload(db, uid, today_iso=today_iso, start_iso=today_iso, days=7)

    user_msg = db.add_message(uid, thread_id, role="user", content=req.message.strip())
    if len(th.get("messages") or []) == 0:
        short_title = req.message.strip().splitlines()[0][:64]
        db.update_thread(uid, thread_id, title=short_title)

    workspace_dir = cfg.user_workspace_dir(uid)
    snapshot_path = workspace_dir / "schedule_snapshot.json"
    snapshot_path.write_text(json.dumps(board, ensure_ascii=False, indent=2), encoding="utf-8")

    custom_prompt = "" if isinstance(runner, ScheduleAgentRunner) else load_custom_prompt(cfg.data_dir)
    is_followup = bool(th.get("conversation_id"))
    prompt = build_advisor_prompt(
        user_message=req.message,
        today_iso=today_iso,
        profile=board["profile"],
        active_preset=board["active_preset"],
        days_board=board["days"],
        carryover=board["carryover"],
        backlog=board["backlog"],
        is_followup=is_followup,
        custom_prompt=custom_prompt,
    )

    role = user["role"]
    default_model = cfg.admin_default_model if role == "admin" else cfg.member_default_model
    effort = cfg.admin_default_effort if role == "admin" else cfg.member_default_effort
    model = cfg.resolve_auto_model(role, "chat") if default_model == "auto" else default_model
    auth_mode = runner.auth_mode_for_role(role)

    prior_msgs = list(th.get("messages") or [])

    def _build_recovery_prompt() -> str:
        full_prompt = build_advisor_prompt(
            user_message=req.message,
            today_iso=today_iso,
            profile=board["profile"],
            active_preset=board["active_preset"],
            days_board=board["days"],
            carryover=board["carryover"],
            backlog=board["backlog"],
            is_followup=False,
            custom_prompt=custom_prompt,
        )
        transcript = format_recovery_transcript(prior_msgs)
        return f"{transcript}\n\n{full_prompt}" if transcript else full_prompt

    async def _stream() -> AsyncIterator[str]:
        yield format_sse_event({"type": "user_message", "message": user_msg})
        try:
            stream_kwargs: dict[str, Any] = {
                "user_id": uid,
                "user_role": role,
                "scope_id": scope_key,
                "workspace_dir": workspace_dir,
                "prompt": prompt,
                "conversation_id": str(th.get("conversation_id") or ""),
                "model": model,
                "effort": effort,
                "active_tab": req.active_tab or "today",
            }
            if isinstance(runner, ToolboxAgentRunner):
                stream_kwargs["fallback_prompt"] = _build_recovery_prompt
            async for ev in runner.stream_turn(**stream_kwargs):
                ev_type = ev.get("type")
                if ev_type == "proposals":
                    continue
                if ev_type == "done":
                    if ev.get("cancelled"):
                        yield format_sse_event(
                            {
                                "type": "cancelled",
                                "content": str(ev.get("clean_text") or "").strip(),
                                "duration_seconds": ev.get("duration_seconds", 0),
                            }
                        )
                        continue
                    clean_md = str(ev.get("clean_text") or ev.get("content") or "")
                    raw_proposals = list(ev.get("proposals") or [])
                    malformed = list(ev.get("malformed") or [])
                    steps = list(ev.get("steps") or [])
                    final_model = str(ev.get("model") or model)
                    msg = db.add_message(
                        uid,
                        thread_id,
                        role="assistant",
                        content=clean_md,
                        steps=steps,
                        model=final_model,
                    )
                    if ev.get("conversation_id"):
                        db.update_thread(uid, thread_id, conversation_id=str(ev["conversation_id"]))
                    saved_props = (
                        db.create_proposals(uid, thread_id, msg["id"], raw_proposals) if raw_proposals else []
                    )
                    db.record_usage(
                        uid,
                        workflow="advisor_chat",
                        model=final_model,
                        auth_mode=str(ev.get("auth_mode") or auth_mode),
                        usage=ev.get("usage"),
                    )
                    yield format_sse_event(
                        {
                            **ev,
                            "type": "done",
                            "message": msg,
                            "proposals": saved_props,
                            "malformed": malformed,
                            "model": final_model,
                            "steps": steps,
                            "duration_seconds": ev.get("duration_seconds", 0),
                        }
                    )
                else:
                    yield format_sse_event(ev)
        except Exception as exc:
            yield format_sse_event({"type": "error", "error": str(exc), "message": str(exc)})

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/advisor/proposals/batch-apply")
def batch_apply_proposals(
    req: BatchApplyProposalsRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    with rt.db.transaction():
        targets: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for pid in req.proposal_ids:
            clean_pid = str(pid or "").strip()
            if not clean_pid or clean_pid in seen_ids:
                continue
            stored = _load_proposal(rt, uid, clean_pid)
            if stored is not None:
                targets.append(stored)
                seen_ids.add(clean_pid)
        for raw_prop in req.proposals:
            if not isinstance(raw_prop, dict):
                continue
            pid = str(raw_prop.get("id") or "").strip()
            if pid and pid in seen_ids:
                continue
            stored = _load_proposal(rt, uid, pid) if pid else None
            targets.append(stored if stored is not None else raw_prop)
            if pid:
                seen_ids.add(pid)

        if not targets:
            raise HTTPException(status_code=400, detail="No proposals provided to apply.")

        today_iso = user_today(request, rt.db, uid)
        ctx = ScheduleProposalContext(user_id=uid, db=rt.db, today_iso=today_iso)
        batch_res = rt.proposal_registry.apply_batch(targets, context=ctx)
        persisted_applied: list[dict[str, Any]] = []
        for prop in batch_res.get("applied") or []:
            if isinstance(prop, dict):
                persisted_applied.append(_persist_proposal(rt, uid, prop))
        batch_res["applied"] = persisted_applied
        for prop in batch_res.get("failed") or []:
            if isinstance(prop, dict) and prop.get("id"):
                _persist_proposal(rt, uid, prop)
        return batch_res


@router.post("/api/advisor/proposals/dismiss")
def dismiss_proposals(
    req: DismissProposalsRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    ids = [str(pid).strip() for pid in req.proposal_ids if str(pid).strip()]
    if req.proposal_id.strip():
        ids.insert(0, req.proposal_id.strip())
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise HTTPException(status_code=400, detail="No proposal_id provided to dismiss.")

    dismissed: list[dict[str, Any]] = []
    for pid in ids:
        stored = _load_proposal(rt, uid, pid)
        if stored is None or stored.get("status") != "pending":
            continue
        res = rt.proposal_registry.dismiss_one(stored, reason=req.reason)
        updated = _persist_proposal(rt, uid, res["proposal"])
        dismissed.append(updated)
    return {"ok": True, "dismissed": dismissed, "count": len(dismissed)}


@router.post("/api/advisor/proposals/{proposal_id}/apply")
def apply_proposal(
    proposal_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    with rt.db.transaction():
        prop = _load_proposal(rt, uid, proposal_id)
        if not prop:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        if prop["status"] == "applied":
            return {
                "ok": True,
                "proposal": prop,
                "result": prop.get("applied_result", {}),
                "summary": prop.get("summary", ""),
                "undoable": bool((prop.get("meta") or {}).get("undoable")),
                "refresh_hints": ["board"],
            }

        today_iso = user_today(request, rt.db, uid)
        ctx = ScheduleProposalContext(user_id=uid, db=rt.db, today_iso=today_iso)
        try:
            res = rt.proposal_registry.apply_one(prop, context=ctx, raise_on_error=True)
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        result_data = dict(res.get("data") or {})
        saved = _persist_proposal(rt, uid, res["proposal"], applied_result=result_data)
        return {
            "ok": True,
            "proposal": saved,
            "result": result_data,
            "summary": res.get("summary", ""),
            "undoable": bool(res.get("undoable")),
            "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
            "refresh_hints": list(res.get("refresh_hints") or ["board"]),
        }


@router.post("/api/advisor/proposals/{proposal_id}/dismiss")
def dismiss_proposal(
    proposal_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    stored = _load_proposal(rt, uid, proposal_id)
    if not stored:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    res = rt.proposal_registry.dismiss_one(stored)
    saved = _persist_proposal(rt, uid, res["proposal"])
    return {"ok": True, "proposal": saved}


@router.post("/api/advisor/proposals/{proposal_id}/undo")
def undo_proposal(
    proposal_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    with rt.db.transaction():
        stored = _load_proposal(rt, uid, proposal_id)
        if not stored:
            raise HTTPException(status_code=404, detail="Proposal not found.")
        today_iso = user_today(request, rt.db, uid)
        ctx = ScheduleProposalContext(user_id=uid, db=rt.db, today_iso=today_iso)
        try:
            res = rt.proposal_registry.undo_applied(stored, context=ctx)
        except ProposalUndoExpiredError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        saved = _persist_proposal(rt, uid, res["proposal"])
        return {
            "ok": True,
            "proposal": saved,
            "summary": res.get("summary", ""),
            "refresh_hints": list(res.get("refresh_hints") or ["board"]),
            "data": dict(res.get("data") or {}),
        }
