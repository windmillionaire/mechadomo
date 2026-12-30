"""AI Portfolio Advisor threads, attachments, zero-leak SSE streaming, and 1-click proposal routes."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.db import new_id
from app.prompts import (
    StreamingProposalSanitizer,
    build_advisor_prompt,
    extract_proposals_from_response,
)
from app.proposals import PortfolioProposalContext, ensure_canonical_envelope
from app.routes.deps import (
    MAX_UPLOAD_BYTES,
    build_full_overview,
    check_usage_limits,
    get_current_user,
    parse_upload_request,
    safe_filename,
    sse,
)
from toolbox_core.agent_runner import ToolboxAgentRunner, format_recovery_transcript
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.proposals import ProposalError, ProposalUndoExpiredError
from toolbox_core.tz import resolve_request_tz, today_iso_in_tz
from toolbox_core.uploads import UploadError, process_image_bytes

router = APIRouter()


class ChatStreamRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=40000)
    thread_id: str = ""
    pricing_mode: str = "statement"
    context: dict[str, Any] = Field(default_factory=dict)
    attachments: list[dict[str, str]] = Field(default_factory=list)


class BatchApplyProposalsRequest(BaseModel):
    proposal_ids: list[str] = Field(default_factory=list)


class DismissProposalsRequest(BaseModel):
    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = ""


def _proposal_ctx(request: Request, user_id: str, summary: str = "") -> PortfolioProposalContext:
    return PortfolioProposalContext(
        user_id=user_id,
        db=request.app.state.db,
        today_iso=today_iso_in_tz(resolve_request_tz(request)),
        proposal_summary=summary,
    )


@router.get("/api/chat/threads")
def list_chat_threads(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {"threads": request.app.state.db.list_chat_threads(user["id"])}


@router.get("/api/chat/thread")
def get_chat_thread(
    request: Request,
    thread_id: str = Query(default=""),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = request.app.state.settings
    db = request.app.state.db
    runner = request.app.state.runner
    thread = db.get_chat_thread(user["id"], thread_id) if thread_id else None
    if not thread:
        thread = db.get_or_create_default_thread(user["id"])
    messages = db.list_chat_messages(user["id"], thread["id"])
    threads = db.list_chat_threads(user["id"])
    return {
        "thread": thread,
        "threads": threads,
        "messages": messages,
        "is_running": runner.is_running(f"chat:{user['id']}"),
        "default_model": cfg.resolve_auto_model(user["role"], workflow="chat"),
    }


@router.post("/api/chat/reset")
def reset_chat(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    db = request.app.state.db
    thread = db.reset_chat_thread(user["id"])
    return {"thread": thread, "threads": db.list_chat_threads(user["id"]), "messages": []}


@router.delete("/api/chat/threads/{thread_id}")
def delete_chat_thread(
    request: Request,
    thread_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = request.app.state.db
    if not db.delete_chat_thread(user["id"], thread_id):
        raise HTTPException(status_code=404, detail="Thread not found.")
    next_thread = db.get_or_create_default_thread(user["id"])
    return {
        "ok": True,
        "thread": next_thread,
        "threads": db.list_chat_threads(user["id"]),
        "messages": db.list_chat_messages(user["id"], next_thread["id"]),
    }


@router.post("/api/chat/cancel")
async def cancel_chat(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, bool]:
    cancelled = await request.app.state.runner.cancel(f"chat:{user['id']}")
    return {"cancelled": cancelled}


@router.post("/api/chat/attachments")
async def upload_chat_attachment(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = request.app.state.settings
    _fields, uploaded_file = await parse_upload_request(request, allow_json=False)
    if uploaded_file is None:
        raise HTTPException(status_code=400, detail="Attachment file is required.")
    raw_bytes, raw_filename, _raw_mime = uploaded_file
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Attachment is empty.")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Attachment exceeds 25 MB limit.")

    orig_name = safe_filename(raw_filename or "attachment.png")
    ext = Path(orig_name).suffix.lower()
    allowed_exts = {".png", ".jpg", ".jpeg", ".webp", ".heic", ".heif", ".txt", ".md", ".pdf", ".csv"}
    if ext not in allowed_exts:
        raise HTTPException(status_code=400, detail=f"Unsupported attachment type: {ext}")

    ws_dir = cfg.user_workspace_dir(user["id"]) / "advisor"
    att_dir = ws_dir / "attachments"
    att_dir.mkdir(parents=True, exist_ok=True)
    att_id = new_id("att")
    out_name = f"{att_id}_{orig_name}"
    out_path = att_dir / out_name

    # Convert HEIC/HEIF images off the event loop via shared capped image processor
    if ext in {".heic", ".heif"}:
        try:
            payload, out_ext, _mime = await asyncio.to_thread(process_image_bytes, raw_bytes, ext)
        except UploadError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        out_name = f"{att_id}_{Path(orig_name).stem}{out_ext}"
        out_path = att_dir / out_name
        out_path.write_bytes(payload)
    else:
        out_path.write_bytes(raw_bytes)
    os.chmod(out_path, 0o600)
    return {
        "attachment": {
            "id": att_id,
            "filename": orig_name,
            "relpath": f"attachments/{out_name}",
        }
    }


@router.post("/api/chat/stream")
async def stream_chat(
    request: Request,
    body: ChatStreamRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    cfg = request.app.state.settings
    db = request.app.state.db
    market = request.app.state.market
    runner = request.app.state.runner

    check_usage_limits(cfg, db, user, auth_mode=runner.auth_mode_for_role(user["role"]))

    ws_dir = cfg.user_workspace_dir(user["id"]) / "advisor"
    ws_dir.mkdir(parents=True, exist_ok=True)
    # Validate attachment relpaths strictly stay inside ws_dir/attachments
    valid_attachments: list[dict[str, str]] = []
    att_root = (ws_dir / "attachments").resolve()
    for att in body.attachments or []:
        rel = str(att.get("relpath") or "").strip()
        if not rel:
            continue
        try:
            candidate = (ws_dir / rel).resolve()
            candidate.relative_to(att_root)
            if candidate.is_file():
                valid_attachments.append(
                    {"filename": str(att.get("filename") or candidate.name), "relpath": rel}
                )
        except (OSError, ValueError):
            continue

    thread = db.get_chat_thread(user["id"], body.thread_id) if body.thread_id else None
    if not thread:
        thread = db.get_or_create_default_thread(user["id"])
    display_msg = body.message
    if valid_attachments:
        att_names = ", ".join(a["filename"] for a in valid_attachments)
        display_msg = f"{body.message}\n\n_(Attached: {att_names})_"
    user_msg = db.add_chat_message(
        user["id"],
        thread["id"],
        role="user",
        content=display_msg,
        context=body.context,
    )
    overview = build_full_overview(db, market, user["id"], pricing_mode=body.pricing_mode)
    plans = db.list_rebalance_plans(user["id"])
    sel_plan_id = str((body.context or {}).get("selected_plan_id") or "").strip()
    active_plan = next((p for p in plans if p["id"] == sel_plan_id), None) if sel_plan_id else None
    if not active_plan:
        active_plan = next((p for p in plans if p["status"] == "active"), plans[0] if plans else None)
    treasury_curve = await asyncio.to_thread(market.get_treasury_yield_curve)

    prompt = build_advisor_prompt(
        user_message=body.message,
        overview=overview,
        policy=overview["policy"],
        target_buckets=overview["target_buckets"],
        active_plan=active_plan,
        client_context=body.context,
        attachments=valid_attachments,
        treasury_curve=treasury_curve,
        custom_prompt=load_custom_prompt(cfg.data_dir),
    )
    model = cfg.resolve_auto_model(user["role"], workflow="chat")
    # Drop an up-to-date sanitized portfolio JSON summary inside /workspace for Python verification scripts
    (ws_dir / "portfolio_state.json").write_text(
        json.dumps(
            {
                "total_value_usd": overview["total_value_usd"],
                "pricing_mode": overview["pricing_mode"],
                "allocations": overview["leaf_allocations"],
                "tax_buckets": overview["tax_buckets"],
                "guardrails": overview["guardrails"],
                "policy": overview["policy"],
                "treasury_yield_curve": treasury_curve,
                "active_checklist": active_plan,
                "saved_checklists": [
                    {"id": p["id"], "title": p["title"], "status": p["status"], "action_count": len(p.get("actions") or [])}
                    for p in plans
                ],
                "accounts": [
                    {
                        "id": a["id"],
                        "name": a["name"],
                        "institution": a["institution"],
                        "tax_bucket": a["tax_bucket"],
                        "is_auto_rebalancing": a.get("is_auto_rebalancing", False),
                        "total_value_usd": a["total_value_usd"],
                    }
                    for a in overview["accounts"]
                ],
                "holdings": [
                    {
                        "account_name": h["account_name"],
                        "tax_bucket": h["tax_bucket"],
                        "ticker": h["ticker"],
                        "name": h["name"],
                        "asset_kind": h.get("asset_kind", ""),
                        "rebalance_policy": h.get("rebalance_policy", "normal"),
                        "daf_priority": h.get("daf_priority", False),
                        "shares": h["shares"],
                        "value_usd": h["effective_value_usd"],
                        "cost_basis_usd": h["cost_basis_usd"],
                        "unrealized_gain_usd": h["unrealized_gain_usd"],
                        "has_short_term_lots": h["has_short_term_lots"],
                        "splits": h["splits"],
                    }
                    for h in overview["holdings"]
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    runner.prepare_workspace(
        ws_dir,
        user_role=user["role"],
        active_tab=str((body.context or {}).get("active_tab") or ""),
    )

    async def _event_gen():
        yield sse("user_message", {"message": user_msg})
        steps: list[dict[str, Any]] = []
        chunks: list[str] = []
        sanitizer = StreamingProposalSanitizer("portfolio-proposal")
        conv_id = thread.get("agy_conversation_id") or ""
        active_model = model
        final_text = ""
        pre_parsed_proposals: list[dict[str, Any]] = []
        error_text = ""
        usage: dict[str, Any] = {}
        duration = 0.0

        def _build_recovery_prompt() -> str:
            prior = [
                m for m in db.list_chat_messages(user["id"], thread["id"])
                if m.get("id") != user_msg.get("id")
            ]
            transcript = format_recovery_transcript(prior)
            return f"{transcript}\n\n{prompt}" if transcript else prompt

        run_kwargs: dict[str, Any] = {
            "scope_key": f"chat:{user['id']}",
            "turn_id": new_id("c"),
            "user_id": user["id"],
            "user_role": user["role"],
            "workspace_dir": ws_dir,
            "prompt": prompt,
            "conversation_id": conv_id,
            "model": model,
            "active_tab": str((body.context or {}).get("active_tab") or ""),
        }
        if isinstance(runner, ToolboxAgentRunner):
            run_kwargs["fallback_prompt"] = _build_recovery_prompt

        async for ev in runner.run_turn(**run_kwargs):
            kind = ev["type"]
            if kind == "init":
                if ev.get("conversation_id"):
                    conv_id = ev["conversation_id"]
                    db.update_thread_conversation_id(user["id"], thread["id"], conv_id)
                if ev.get("model"):
                    active_model = str(ev["model"])
                yield sse("init", ev)
            elif kind == "delta":
                chunks.append(ev["text"])
                safe_delta, prop_ev = sanitizer.feed_chunk(ev["text"])
                if safe_delta:
                    yield sse("delta", {"text": safe_delta})
                if prop_ev:
                    yield sse("proposal_building", prop_ev)
            elif kind == "proposal_building":
                yield sse("proposal_building", {"titles": list(ev.get("titles") or [])})
            elif kind == "step":
                steps.append(ev["step"])
                yield sse("step", {"step": ev["step"]})
            elif kind == "error":
                error_text = ev["error"]
                yield sse("error", {"error": error_text})
            elif kind == "result":
                if ev.get("conversation_id"):
                    conv_id = ev["conversation_id"]
                    db.update_thread_conversation_id(user["id"], thread["id"], conv_id)
                if ev.get("model"):
                    active_model = str(ev["model"])
                final_text = ev.get("response") or "".join(chunks)
                if isinstance(ev.get("proposals"), list) and ev["proposals"]:
                    pre_parsed_proposals = list(ev["proposals"])
                error_text = ev.get("error") or error_text
                usage = ev.get("usage") or {}
                duration = float(ev.get("duration_seconds") or 0.0)

        db.log_usage(
            user_id=user["id"],
            email=user["email"],
            user_role=user["role"],
            auth_mode=runner.auth_mode_for_role(user["role"]),
            workflow="chat",
            model=active_model,
            usage=usage,
            duration_seconds=duration,
        )

        if error_text and not final_text:
            yield sse("error", {"error": error_text})
            return

        tail = sanitizer.flush_chunk()
        if tail:
            yield sse("delta", {"text": tail})

        clean_md, parsed_proposals = extract_proposals_from_response(final_text)
        if not parsed_proposals and pre_parsed_proposals:
            parsed_proposals = [ensure_canonical_envelope(p) for p in pre_parsed_proposals]
        asst_msg = db.add_chat_message(
            user["id"],
            thread["id"],
            role="assistant",
            content=clean_md or final_text,
            steps=steps,
            context={"model": active_model, "duration_seconds": duration},
        )
        saved_proposals = []
        for p in parsed_proposals:
            saved_proposals.append(
                db.create_chat_proposal(
                    user["id"],
                    thread_id=thread["id"],
                    message_id=asst_msg["id"],
                    proposal_type=p.get("action") or p.get("proposal_type", ""),
                    title=p["title"],
                    summary=p["summary"],
                    payload=p["payload"],
                    meta=p.get("meta") if isinstance(p.get("meta"), dict) else {},
                )
            )
        asst_msg["proposals"] = saved_proposals
        yield sse("done", {"message": asst_msg, "model": active_model, "duration_seconds": duration})

    return StreamingResponse(
        _event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/chat/proposals/{proposal_id}/apply")
def apply_chat_proposal(
    request: Request,
    proposal_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = request.app.state.db
    proposal_registry = request.app.state.proposal_registry
    prop = db.get_chat_proposal(user["id"], proposal_id)
    if not prop:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    if prop["status"] == "applied":
        return {"ok": True, "proposal": prop, "already_applied": True}

    envelope = ensure_canonical_envelope(prop)
    ctx = _proposal_ctx(request, user["id"], summary=str(prop.get("summary") or ""))
    try:
        res = proposal_registry.apply_one(envelope, context=ctx, raise_on_error=True)
    except ProposalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    updated_prop = db.update_chat_proposal_envelope(user["id"], proposal_id, res["proposal"])
    assert updated_prop is not None
    return {
        "ok": True,
        "proposal": updated_prop,
        "result": dict(res.get("data") or {}),
        "summary": res.get("summary", ""),
        "undoable": bool(res.get("undoable")),
        "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
        "refresh_hints": list(res.get("refresh_hints") or []),
    }


@router.post("/api/chat/proposals/batch-apply")
@router.post("/api/advisor/proposals/batch-apply")
def batch_apply_chat_proposals(
    request: Request,
    body: BatchApplyProposalsRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = request.app.state.db
    proposal_registry = request.app.state.proposal_registry
    targets: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw_pid in body.proposal_ids:
        pid = str(raw_pid or "").strip()
        if not pid or pid in seen:
            continue
        seen.add(pid)
        prop = db.get_chat_proposal(user["id"], pid)
        if prop:
            targets.append(ensure_canonical_envelope(prop))
    if not targets:
        raise HTTPException(status_code=400, detail="No proposals provided to apply.")

    ctx = _proposal_ctx(request, user["id"])
    batch_res = proposal_registry.apply_batch(targets, context=ctx)
    persisted_applied: list[dict[str, Any]] = []
    for prop_env in batch_res.get("applied") or []:
        saved = db.update_chat_proposal_envelope(user["id"], str(prop_env["id"]), prop_env)
        persisted_applied.append(saved or prop_env)
    for prop_env in batch_res.get("failed") or []:
        if isinstance(prop_env, dict) and prop_env.get("id"):
            db.update_chat_proposal_envelope(user["id"], str(prop_env["id"]), prop_env)
    batch_res["applied"] = persisted_applied
    return batch_res


@router.post("/api/chat/proposals/{proposal_id}/undo")
@router.post("/api/advisor/proposals/{proposal_id}/undo")
def undo_chat_proposal(
    request: Request,
    proposal_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = request.app.state.db
    proposal_registry = request.app.state.proposal_registry
    prop = db.get_chat_proposal(user["id"], proposal_id)
    if not prop:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    envelope = ensure_canonical_envelope(prop)
    ctx = _proposal_ctx(request, user["id"])
    try:
        res = proposal_registry.undo_applied(envelope, context=ctx)
    except ProposalUndoExpiredError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ProposalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    updated_prop = db.update_chat_proposal_envelope(user["id"], proposal_id, res["proposal"])
    assert updated_prop is not None
    return {
        "ok": True,
        "proposal": updated_prop,
        "summary": res.get("summary", ""),
        "refresh_hints": list(res.get("refresh_hints") or []),
        "data": dict(res.get("data") or {}),
    }


@router.post("/api/chat/proposals/dismiss")
@router.post("/api/advisor/proposals/dismiss")
def batch_dismiss_chat_proposals(
    request: Request,
    body: DismissProposalsRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = request.app.state.db
    proposal_registry = request.app.state.proposal_registry
    ids = [str(pid).strip() for pid in body.proposal_ids if str(pid).strip()]
    if body.proposal_id.strip():
        ids.insert(0, body.proposal_id.strip())
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise HTTPException(status_code=400, detail="No proposal_id provided to dismiss.")
    dismissed: list[dict[str, Any]] = []
    for pid in ids:
        prop = db.get_chat_proposal(user["id"], pid)
        if not prop or prop.get("status") != "pending":
            continue
        res = proposal_registry.dismiss_one(ensure_canonical_envelope(prop), reason=body.reason)
        updated = db.update_chat_proposal_envelope(user["id"], pid, res["proposal"])
        dismissed.append(updated or res["proposal"])
    return {"ok": True, "dismissed": dismissed, "count": len(dismissed)}


@router.post("/api/chat/proposals/{proposal_id}/dismiss")
def dismiss_chat_proposal(
    request: Request,
    proposal_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = request.app.state.db
    proposal_registry = request.app.state.proposal_registry
    prop = db.get_chat_proposal(user["id"], proposal_id)
    if not prop:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    res = proposal_registry.dismiss_one(ensure_canonical_envelope(prop))
    updated = db.update_chat_proposal_envelope(user["id"], proposal_id, res["proposal"])
    if not updated:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    return {"ok": True, "proposal": updated}
