"""AI Language Tutor threads, SSE streaming, and canonical proposal apply/batch/dismiss/undo routes."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.prompts import (
    StreamingProposalSanitizer,
    export_tutor_workspace,
    extract_proposals_with_malformed,
)
from app.proposals import VALID_PROPOSAL_ACTIONS, LanguageProposalContext
from app.routes.deps import AppRuntime, enforce_usage_caps, get_current_user, get_runtime
from toolbox_core.agent_runner import (
    ToolboxAgentRunner,
    format_recovery_transcript,
    format_sse_event,
)
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.proposals import ProposalError, ProposalUndoExpiredError
from toolbox_core.tz import resolve_request_tz

router = APIRouter()


class ThreadCreatePayload(BaseModel):
    title: str = "Language Tutor"


class TutorTurnPayload(BaseModel):
    message: str
    model: str = ""
    active_tab: str = ""


class ProposalActionPayload(BaseModel):
    message_id: str = ""
    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = ""


@router.get("/api/tutor/threads")
def list_tutor_threads(
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    prof = rt.db.get_active_profile(user["id"])
    threads = rt.db.list_threads(user["id"], prof["id"])
    if not threads:
        threads = [rt.db.create_thread(user["id"], prof["id"], f"{prof['name']} Tutor")]
    return {"threads": threads}


@router.post("/api/tutor/threads")
def create_tutor_thread(
    body: ThreadCreatePayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    prof = rt.db.get_active_profile(user["id"])
    thread = rt.db.create_thread(user["id"], prof["id"], body.title or f"{prof['name']} Tutor")
    return {"ok": True, "thread": thread}


@router.get("/api/tutor/threads/{thread_id}/messages")
def get_tutor_messages(
    thread_id: str,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    thread = rt.db.get_thread(user["id"], thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")
    return {"thread": thread, "messages": rt.db.list_messages(user["id"], thread_id)}


@router.delete("/api/tutor/threads/{thread_id}")
def delete_tutor_thread(
    thread_id: str,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if not rt.db.delete_thread(user["id"], thread_id):
        raise HTTPException(status_code=404, detail="Thread not found.")
    return {"ok": True}


@router.post("/api/tutor/cancel")
async def cancel_tutor_turn(
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    ok = await rt.agy_runner.cancel(user["id"])
    return {"ok": ok}


@router.post("/api/tutor/threads/{thread_id}/stream")
async def stream_tutor_turn(
    request: Request,
    thread_id: str,
    body: TutorTurnPayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    enforce_usage_caps(rt, user)
    thread = rt.db.get_thread(user["id"], thread_id)
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found.")
    msg_text = body.message.strip()
    if not msg_text:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    prof = rt.db.get_active_profile(user["id"])
    rt.db.add_message(user["id"], thread_id, role="user", content=msg_text)

    existing_msgs = rt.db.list_messages(user["id"], thread_id)
    if len(existing_msgs) <= 1 and thread["title"].endswith("Tutor"):
        short_title = msg_text.splitlines()[0][:52].strip()
        if len(short_title) >= 4:
            rt.db.update_thread(user["id"], thread_id, title=short_title)

    tz = resolve_request_tz(request)
    custom_prompt = load_custom_prompt(rt.cfg.data_dir)
    ws = export_tutor_workspace(
        rt.cfg.user_workspace_dir(user["id"]),
        profile=prof,
        trouble_spots=rt.db.list_trouble_spots(user["id"], prof["id"]),
        review_stats=rt.db.get_due_queue(user["id"], prof["id"], limit=10, tz_name=tz),
        recent_speaking=rt.db.list_speaking_attempts(user["id"], prof["id"], limit=10),
        recent_videos=rt.db.list_videos(user["id"], prof["id"], status="all"),
        custom_prompt=custom_prompt,
    )
    turn_prompt = (
        f"{msg_text}\n\n## Custom User Instructions\n{custom_prompt}"
        if custom_prompt and not thread.get("conversation_id")
        else msg_text
    )
    chosen_model = body.model.strip() or rt.cfg.resolve_auto_model(user["role"], workflow="chat")
    turn_id = uuid.uuid4().hex[:10]

    def _finalize_assistant_message(ev: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        raw_proposals = ev.get("proposals")
        malformed: list[str] = list(ev.get("malformed_proposals") or [])
        if isinstance(raw_proposals, list) and "clean_text" in ev:
            clean_prose = str(ev.get("clean_text") or "")
            proposals: list[dict[str, Any]] = []
            for p in raw_proposals:
                if not isinstance(p, dict):
                    continue
                act = str(p.get("action") or p.get("kind") or "").strip().lower()
                if act not in VALID_PROPOSAL_ACTIONS:
                    malformed.append(json.dumps(p, ensure_ascii=False))
                    continue
                item = dict(p)
                item["action"] = act
                item["kind"] = act
                proposals.append(item)
        else:
            raw_out = str(ev.get("raw_text") or ev.get("content") or "")
            clean_prose, proposals, parsed_malformed = extract_proposals_with_malformed(raw_out)
            malformed.extend(parsed_malformed)

        saved_msg = rt.db.add_message(
            user["id"],
            thread_id,
            role="assistant",
            content=clean_prose,
            proposals=proposals,
            steps=list(ev.get("steps") or []),
            model=str(ev.get("model") or chosen_model),
            duration_seconds=float(ev.get("duration_seconds") or 0.0),
        )
        if ev.get("conversation_id"):
            rt.db.update_thread(user["id"], thread_id, conversation_id=str(ev["conversation_id"]))
        usage = ev.get("usage") or {}
        rt.db.log_usage(
            user_id=user["id"],
            workflow="tutor_chat",
            model=str(ev.get("model") or chosen_model),
            auth_mode=str(ev.get("auth_mode") or "api_key"),
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            cached_tokens=usage.get("cached_tokens", 0),
        )
        return saved_msg, malformed

    def _build_recovery_prompt() -> str:
        prior = existing_msgs[:-1] if existing_msgs else []
        transcript = format_recovery_transcript(prior)
        base = (
            f"{msg_text}\n\n## Custom User Instructions\n{custom_prompt}"
            if custom_prompt
            else msg_text
        )
        return f"{transcript}\n\n{base}" if transcript else base

    async def _sse() -> AsyncIterator[str]:
        sanitizer = StreamingProposalSanitizer()
        if isinstance(rt.agy_runner, ToolboxAgentRunner):
            stream_iter = rt.agy_runner.stream_turn(
                scope_id=user["id"],
                turn_id=turn_id,
                user_id=user["id"],
                user_role=user["role"],
                workspace_dir=ws,
                prompt=turn_prompt,
                conversation_id=thread.get("conversation_id") or "",
                model=chosen_model,
                effort=rt.cfg.admin_default_effort if user["role"] == "admin" else rt.cfg.member_default_effort,
                active_tab=body.active_tab,
                fallback_prompt=_build_recovery_prompt,
            )
        else:
            stream_iter = rt.agy_runner.run_turn(
                scope_key=user["id"],
                turn_id=turn_id,
                user_id=user["id"],
                user_role=user["role"],
                workspace_dir=ws,
                prompt=turn_prompt,
                conversation_id=thread.get("conversation_id") or "",
                model=chosen_model,
                active_tab=body.active_tab,
            )

        try:
            async for ev in stream_iter:
                kind = ev.get("type")
                if kind == "delta":
                    safe_text, prop_ev = sanitizer.feed_snapshot(str(ev.get("content") or ""))
                    yield format_sse_event({"type": "delta", "content": safe_text})
                    if prop_ev is not None:
                        yield format_sse_event({"type": "proposal_building", **prop_ev})
                elif kind == "done":
                    saved_msg, malformed = _finalize_assistant_message(ev)
                    yield format_sse_event(
                        {
                            **ev,
                            "type": "done",
                            "clean_text": saved_msg["content"],
                            "proposals": saved_msg["proposals"],
                            "malformed_proposals": malformed,
                            "message": saved_msg,
                        }
                    )
                else:
                    yield format_sse_event(ev)
        except Exception as exc:
            yield format_sse_event({"type": "error", "error": str(exc), "message": str(exc)})

    return StreamingResponse(
        _sse(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/tutor/proposals/apply")
def apply_proposal(
    body: ProposalActionPayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    found = rt.db.find_proposal(user["id"], body.proposal_id, message_id=body.message_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    mid, proposals, idx = found
    target = proposals[idx]
    if target.get("status") == "applied":
        return {"ok": True, "already_applied": True, "proposal": target}

    prof = rt.db.get_active_profile(user["id"])
    ctx = LanguageProposalContext(user_id=user["id"], profile_id=prof["id"], db=rt.db)
    try:
        res = rt.proposal_registry.apply_one(target, context=ctx, raise_on_error=True)
    except ProposalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    updated = dict(res["proposal"])
    updated["kind"] = updated["action"]
    updated["applied_summary"] = res.get("summary", "")
    proposals[idx] = updated
    rt.db.update_message_proposals(user["id"], mid, proposals)
    return {
        "ok": True,
        "summary": res.get("summary", ""),
        "proposal": updated,
        "undoable": bool(res.get("undoable")),
        "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
        "refresh_hints": list(res.get("refresh_hints") or []),
        "data": dict(res.get("data") or {}),
    }


@router.post("/api/tutor/proposals/batch-apply")
def batch_apply_proposals(
    body: ProposalActionPayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    ids = [str(pid).strip() for pid in body.proposal_ids if str(pid).strip()]
    if body.proposal_id.strip():
        ids.insert(0, body.proposal_id.strip())
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise HTTPException(status_code=400, detail="No proposal_ids provided to apply.")

    prof = rt.db.get_active_profile(user["id"])
    ctx = LanguageProposalContext(user_id=user["id"], profile_id=prof["id"], db=rt.db)

    targets: list[tuple[str, dict[str, Any]]] = []
    for pid in ids:
        found = rt.db.find_proposal(user["id"], pid, message_id=body.message_id)
        if found is not None:
            mid, proposals, idx = found
            targets.append((mid, proposals[idx]))

    if not targets:
        raise HTTPException(status_code=404, detail="No matching proposals found.")

    batch_res = rt.proposal_registry.apply_batch([p for _, p in targets], context=ctx)
    mid_by_pid = {str(p.get("id") or ""): mid for mid, p in targets}
    for prop in [*(batch_res.get("applied") or []), *(batch_res.get("failed") or [])]:
        if isinstance(prop, dict) and prop.get("id"):
            updated = dict(prop)
            updated["kind"] = updated.get("action") or updated.get("kind") or ""
            if updated.get("meta", {}).get("result_summary"):
                updated["applied_summary"] = updated["meta"]["result_summary"]
            rt.db.replace_proposal(
                user["id"],
                str(updated["id"]),
                updated,
                message_id=mid_by_pid.get(str(updated["id"]), body.message_id),
            )
    return batch_res


@router.post("/api/tutor/proposals/dismiss")
def dismiss_proposal(
    body: ProposalActionPayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    ids = [str(pid).strip() for pid in body.proposal_ids if str(pid).strip()]
    if body.proposal_id.strip():
        ids.insert(0, body.proposal_id.strip())
    ids = list(dict.fromkeys(ids))
    if not ids:
        raise HTTPException(status_code=400, detail="No proposal_id provided to dismiss.")

    dismissed: list[dict[str, Any]] = []
    for pid in ids:
        found = rt.db.find_proposal(user["id"], pid, message_id=body.message_id)
        if found is None:
            if len(ids) == 1:
                raise HTTPException(status_code=404, detail="Proposal not found.")
            continue
        mid, proposals, idx = found
        target = proposals[idx]
        if target.get("status") != "pending":
            continue
        res = rt.proposal_registry.dismiss_one(target, reason=body.reason)
        updated = dict(res["proposal"])
        updated["kind"] = updated["action"]
        proposals[idx] = updated
        rt.db.update_message_proposals(user["id"], mid, proposals)
        dismissed.append(updated)

    return {
        "ok": True,
        "proposal": dismissed[0] if dismissed else None,
        "dismissed": dismissed,
        "count": len(dismissed),
    }


@router.post("/api/tutor/proposals/{proposal_id}/undo")
def undo_proposal(
    proposal_id: str,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    found = rt.db.find_proposal(user["id"], proposal_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    mid, proposals, idx = found
    target = proposals[idx]
    prof = rt.db.get_active_profile(user["id"])
    ctx = LanguageProposalContext(user_id=user["id"], profile_id=prof["id"], db=rt.db)
    try:
        res = rt.proposal_registry.undo_applied(target, context=ctx)
    except ProposalUndoExpiredError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ProposalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    updated = dict(res["proposal"])
    updated["kind"] = updated["action"]
    proposals[idx] = updated
    rt.db.update_message_proposals(user["id"], mid, proposals)
    return {
        "ok": True,
        "proposal": updated,
        "summary": res.get("summary", ""),
        "refresh_hints": list(res.get("refresh_hints") or []),
        "data": dict(res.get("data") or {}),
    }
