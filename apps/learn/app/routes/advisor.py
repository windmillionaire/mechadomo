"""AI Guide drawer threads, SSE chat streaming, and Canonical Proposals v1 routes."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.prompts import list_lesson_artifacts, write_workspace_context
from app.routes.deps import (
    check_usage_caps,
    get_applied_proposals_cache,
    get_db,
    get_proposal_registry,
    get_runner,
    get_settings,
    get_signer,
    make_proposal_ctx,
    require_user,
)
from app.routes.schemas import (
    AdvisorChatRequest,
    AdvisorThreadCreateRequest,
    BatchApplyProposalsRequest,
    DismissProposalsRequest,
    ProposalApplyRequest,
)
from toolbox_core.agent_runner import (
    ToolboxAgentRunner,
    format_recovery_transcript,
    format_sse_event,
)
from toolbox_core.proposals import ProposalError, ProposalUndoExpiredError, normalize_proposal

logger = logging.getLogger("learn.routes.advisor")

router = APIRouter()


def _remember_proposal(
    request: Request,
    user_id: str,
    proposal: dict[str, Any],
) -> None:
    db = get_db(request)
    cache = get_applied_proposals_cache(request)
    pid = str(proposal.get("id") or "")
    if not pid:
        return
    db.replace_advisor_proposal(user_id, pid, proposal)
    cache[(user_id, pid)] = dict(proposal)
    if len(cache) > 400:
        oldest_key = next(iter(cache))
        cache.pop(oldest_key, None)


def _load_proposal_for_user(
    request: Request,
    user_id: str,
    proposal_id: str,
) -> dict[str, Any] | None:
    db = get_db(request)
    cache = get_applied_proposals_cache(request)
    pid = (proposal_id or "").strip()
    if not pid:
        return None
    found = db.find_advisor_proposal(user_id, pid)
    if found is not None:
        return found[1]
    cached = cache.get((user_id, pid))
    return dict(cached) if cached is not None else None


@router.get("/api/advisor/threads")
def api_list_threads(
    request: Request,
    lesson_id: str | None = None,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    return {"threads": db.list_advisor_threads(user["id"], lesson_id=lesson_id)}


@router.post("/api/advisor/threads")
def api_create_thread(
    body: AdvisorThreadCreateRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    thread = db.create_advisor_thread(
        user["id"],
        lesson_id=body.lesson_id,
        title=body.title,
    )
    return {"thread": thread}


@router.get("/api/advisor/threads/{thread_id}")
def api_get_thread(
    thread_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    thread = db.get_advisor_thread(user["id"], thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")
    return {"thread": thread}


@router.delete("/api/advisor/threads/{thread_id}")
def api_delete_thread(
    thread_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, bool]:
    db = get_db(request)
    if not db.delete_advisor_thread(user["id"], thread_id):
        raise HTTPException(status_code=404, detail="Thread not found.")
    return {"ok": True}


@router.post("/api/advisor/threads/{thread_id}/cancel")
async def api_cancel_thread(
    thread_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, bool]:
    db = get_db(request)
    runner = get_runner(request)
    if not db.get_advisor_thread(user["id"], thread_id):
        raise HTTPException(status_code=404, detail="Thread not found.")
    cancelled = await runner.cancel(thread_id)
    return {"cancelled": cancelled}


@router.post("/api/advisor/threads/{thread_id}/chat")
async def api_advisor_chat(
    thread_id: str,
    body: AdvisorChatRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> StreamingResponse:
    cfg = get_settings(request)
    db = get_db(request)
    signer = get_signer(request)
    runner = get_runner(request)
    check_usage_caps(cfg, db, user)
    thread = db.get_advisor_thread(user["id"], thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")
    if runner.is_running(thread_id):
        raise HTTPException(status_code=409, detail="A guide turn is already running on this thread.")

    active_lesson_id = body.lesson_id or thread.get("lesson_id")
    lesson_bundle = (
        db.get_lesson_bundle(user["id"], active_lesson_id)
        if active_lesson_id
        else None
    )
    workspace_dir = (
        cfg.lesson_dir(user["id"], active_lesson_id)
        if active_lesson_id and lesson_bundle
        else cfg.user_workspace_dir(user["id"])
    )
    atlas_snap = None if lesson_bundle else db.get_atlas_payload(user["id"])["stats"]
    write_workspace_context(
        workspace_dir,
        data_dir=cfg.data_dir,
        lesson_bundle=lesson_bundle,
        atlas_summary=atlas_snap,
    )

    db.add_advisor_message(user["id"], thread_id, role="user", content=body.message.strip())

    role = user["role"]
    req_model = (body.model or "auto").strip()
    if req_model == "auto":
        resolved_model = "gemini-helium-medium"
    else:
        resolved_model = req_model
    effort = "medium"

    prompt_parts = [body.message.strip()]
    if body.artifact_context:
        prompt_parts.append(f"\n[Current interactive artifact state: {body.artifact_context.strip()}]")
    if body.build_artifact and lesson_bundle:
        prompt_parts.append(
            "\nPlease create a clean, phone-and-desktop-responsive interactive HTML artifact at "
            "`artifacts/<slug>/index.html` and `artifacts/<slug>/meta.json` that makes this topic click visually."
        )
    full_prompt = "\n".join(prompt_parts)
    prior_msgs = list(thread.get("messages") or [])

    def _build_recovery_prompt() -> str:
        transcript = format_recovery_transcript(prior_msgs)
        return f"{transcript}\n\n{full_prompt}" if transcript else full_prompt

    async def _sse() -> AsyncIterator[str]:
        try:
            stream_kwargs: dict[str, Any] = {
                "user_id": user["id"],
                "user_role": role,
                "scope_id": thread_id,
                "workspace_dir": workspace_dir,
                "prompt": full_prompt,
                "conversation_id": str(thread.get("conversation_id") or ""),
                "model": resolved_model,
                "effort": effort,
                "active_tab": body.active_tab or ("explore" if lesson_bundle else ""),
            }
            if isinstance(runner, ToolboxAgentRunner):
                stream_kwargs["fallback_prompt"] = _build_recovery_prompt
            async for ev in runner.stream_turn(**stream_kwargs):
                if ev.get("type") == "done":
                    clean_text = str(ev.get("clean_text") or ev.get("content") or "")
                    proposals_list = list(ev.get("proposals") or [])
                    final_model = str(ev.get("model") or resolved_model)
                    saved_msg = db.add_advisor_message(
                        user["id"],
                        thread_id,
                        role="assistant",
                        content=clean_text,
                        proposals=proposals_list,
                        steps=list(ev.get("steps") or []),
                        model=final_model,
                    )
                    db.update_advisor_thread(
                        user["id"],
                        thread_id,
                        conversation_id=str(ev.get("conversation_id") or ""),
                        model=final_model,
                    )
                    if ev.get("usage"):
                        db.record_usage(
                            user["id"],
                            workflow="advisor_artifact" if body.build_artifact else "advisor_chat",
                            model=final_model,
                            usage=ev["usage"],
                            auth_mode=str(
                                ev.get("auth_mode")
                                or (
                                    "subscription"
                                    if (role == "admin" and cfg.admin_auth_mode != "api_key")
                                    else "api_key"
                                )
                            ),
                        )
                    done_ev = {**ev, "message": saved_msg}
                    if active_lesson_id and lesson_bundle:
                        arts = list_lesson_artifacts(workspace_dir)
                        done_ev["artifacts"] = arts
                        done_ev["artifact_token"] = signer.sign_artifact_scope(user["id"], active_lesson_id)
                        done_ev["artifact_origin"] = cfg.artifact_origin
                    yield format_sse_event(done_ev)
                else:
                    yield format_sse_event(ev)
        except Exception as exc:
            logger.exception("Advisor stream failed")
            yield format_sse_event({"type": "error", "error": str(exc), "message": str(exc)})

    return StreamingResponse(
        _sse(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/proposals/apply")
@router.post("/api/advisor/proposals/apply")
async def api_apply_proposal(
    body: ProposalApplyRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    signer = get_signer(request)
    proposal_registry = get_proposal_registry(request)

    lookup_id = (body.proposal_id or body.id or "").strip()
    stored = _load_proposal_for_user(request, user["id"], lookup_id) if lookup_id else None
    if stored is not None:
        envelope = stored
    else:
        raw: dict[str, Any] = {
            "action": body.action.strip(),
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

    ctx = make_proposal_ctx(cfg, db, signer, user, lesson_id=body.lesson_id)
    try:
        res = await asyncio.to_thread(
            proposal_registry.apply_one,
            envelope,
            context=ctx,
            raise_on_error=True,
        )
    except ProposalError as exc:
        status = ctx.last_http_status or exc.status_code
        raise HTTPException(status_code=status, detail=str(exc)) from exc

    applied_prop = res["proposal"]
    _remember_proposal(request, user["id"], applied_prop)
    extra_data = dict(res.get("data") or {})
    return {
        "ok": True,
        "action": applied_prop["action"],
        "proposal": applied_prop,
        "summary": res.get("summary", ""),
        "undoable": bool(res.get("undoable")),
        "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
        "refresh_hints": list(res.get("refresh_hints") or []),
        **extra_data,
    }


@router.post("/api/advisor/proposals/batch-apply")
async def api_batch_apply_proposals(
    body: BatchApplyProposalsRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    signer = get_signer(request)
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

    ctx = make_proposal_ctx(cfg, db, signer, user, lesson_id=body.lesson_id)
    batch_res = await asyncio.to_thread(proposal_registry.apply_batch, targets, context=ctx)
    for prop in batch_res.get("applied") or []:
        _remember_proposal(request, user["id"], prop)
    for prop in batch_res.get("failed") or []:
        if isinstance(prop, dict) and prop.get("id"):
            _remember_proposal(request, user["id"], prop)
    return batch_res


@router.post("/api/advisor/proposals/dismiss")
def api_dismiss_proposals(
    body: DismissProposalsRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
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


@router.post("/api/advisor/proposals/{proposal_id}/undo")
async def api_undo_proposal(
    proposal_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    signer = get_signer(request)
    proposal_registry = get_proposal_registry(request)

    stored = _load_proposal_for_user(request, user["id"], proposal_id)
    if stored is None:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    ctx = make_proposal_ctx(cfg, db, signer, user)
    try:
        res = await asyncio.to_thread(proposal_registry.undo_applied, stored, context=ctx)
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
