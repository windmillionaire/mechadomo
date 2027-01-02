"""Streaming tutor turn, turn pinning, and cancellation routes for Study Studio."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import sentry_sdk
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict

from app.artifact_auth import ArtifactTokenSigner
from app.config import Settings
from app.db import Database
from app.practice_tests import collect_topic_mistakes
from app.prompts import (
    DEFAULT_STUDY_LEVEL,
    DEFAULT_TUTOR_MODE,
    build_turn_prompt,
    ensure_topic_workspace,
    normalize_study_level,
    normalize_tutor_mode,
    study_level_label,
    write_topic_study_state,
)
from app.routes.deps import (
    check_member_budget,
    get_artifact_signer,
    get_current_user,
    get_db,
    get_runner,
    get_settings,
    load_user_ai_prefs,
    resolve_model,
    sse_event,
    touch_app_activity,
)
from app.routes.schemas import TurnCreateRequest, TurnUpdateRequest
from app.uploads import discover_artifacts
from toolbox_core.agent_runner import ToolboxAgentRunner, format_recovery_transcript
from toolbox_core.memory import (
    SAVE_MEMORY_CARD_ACTION,
    MemoryBridgeClient,
    SaveMemoryCardPayload,
    apply_save_memory_card,
    undo_save_memory_card,
)
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.proposals import (
    ProposalError,
    ProposalRegistry,
    ProposalUndoExpiredError,
    extract_proposals_from_text,
    normalize_proposal,
)

router = APIRouter()


class _StudyProposalActionPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    proposal_id: str = ""
    proposal: dict[str, Any] | None = None
    payload_overrides: dict[str, Any] | None = None
    reason: str = ""


def _build_study_proposal_registry(
    *,
    email: str,
    client: MemoryBridgeClient,
    deck_override: str = "",
    source_url: str = "",
) -> ProposalRegistry:
    reg = ProposalRegistry(app_key="study", fence_tag="study-proposal", undo_window_seconds=10.0)
    reg.register(
        SAVE_MEMORY_CARD_ACTION,
        schema=SaveMemoryCardPayload,
        description="Save 1 or more spaced-repetition flashcards to Memory.",
        apply_fn=lambda payload, _ctx: apply_save_memory_card(
            payload,
            email=email,
            app_key="study",
            client=client,
            deck_override=deck_override,
            source_url=source_url,
        ),
        undo_fn=lambda undo_payload, _ctx: undo_save_memory_card(
            undo_payload,
            email=email,
            client=client,
        ),
        risk="low",
        refresh_hints=("memory",),
    )
    return reg


async def stream_topic_turn(
    *,
    cfg: Settings,
    db: Database,
    artifact_signer: ArtifactTokenSigner,
    agent_runner: Any,
    user: dict[str, Any],
    topic: dict[str, Any],
    topic_dir: Path,
    display_prompt: str,
    effective_prompt: str,
    attachments: list[str],
    model: str,
    effort: str,
    on_complete: Callable[[], str | None] | None = None,
    user_suite_notes: str = "",
) -> StreamingResponse:
    """Create a turn record and stream sandboxed agent events over SSE."""
    topic_id = topic["id"]
    topic_level = normalize_study_level(topic.get("level"))
    topic_tutor_mode = normalize_tutor_mode(topic.get("tutor_mode"))
    turn = await asyncio.to_thread(
        db.create_turn,
        topic_id=topic_id,
        user_prompt=display_prompt,
        attachments=attachments,
        model=model,
        effort=effort,
        level=topic_level,
        tutor_mode=topic_tutor_mode,
    )

    async def event_stream() -> AsyncIterator[str]:
        yield sse_event(
            "turn_started",
            {"turn_id": turn["id"], "display_prompt": display_prompt, "attachments": attachments},
        )
        deltas: list[str] = []
        steps: list[dict[str, Any]] = []
        proposals: list[dict[str, Any]] = []
        conv_id = topic["agy_conversation_id"]
        final_status = "ERROR"
        final_response = ""
        final_error = ""
        usage_obj: dict[str, Any] = {}
        duration_s = 0.0
        mem_configured = bool(cfg.memory_configured)

        def _build_recovery_prompt() -> str:
            prior = [t for t in db.list_turns(topic_id) if t.get("id") != turn["id"]]
            parts: list[str] = []
            title = " ".join(str(topic.get("title") or "").split()).strip()
            desc = " ".join(str(topic.get("description") or "").split()).strip()
            if title or desc:
                line = f"Topic: {title}" if title else "Topic"
                line += f" — Level: {study_level_label(topic_level)}"
                if desc:
                    line += f" — Notes: {desc}"
                parts.append(f"[{line}]")
            transcript = format_recovery_transcript(prior)
            if transcript:
                parts.append(transcript)
            parts.append(effective_prompt)
            return "\n\n".join(parts)

        run_kwargs: dict[str, Any] = {
            "turn_id": turn["id"],
            "user_id": user["id"],
            "user_role": user["role"],
            "topic_id": topic_id,
            "topic_dir": topic_dir,
            "prompt": effective_prompt,
            "conversation_id": conv_id,
            "model": model,
            "effort": effort,
        }
        if isinstance(agent_runner, ToolboxAgentRunner):
            run_kwargs["user_email"] = user["email"]
            run_kwargs["fallback_prompt"] = _build_recovery_prompt
            if user_suite_notes:
                run_kwargs["user_suite_notes"] = user_suite_notes

        try:
            async for ev in agent_runner.run_turn(**run_kwargs):
                await asyncio.to_thread(touch_app_activity, cfg)
                etype = ev.get("type")
                if etype == "init":
                    if ev.get("conversation_id"):
                        conv_id = ev["conversation_id"]
                        await asyncio.to_thread(
                            db.update_topic,
                            topic_id,
                            user["id"],
                            agy_conversation_id=conv_id,
                        )
                    yield sse_event("init", {"conversation_id": conv_id, "model": ev.get("model", model)})
                elif etype == "delta":
                    text = str(ev.get("text") or "")
                    deltas.append(text)
                    yield sse_event("delta", {"text": text})
                elif etype == "proposal_building":
                    yield sse_event(
                        "proposal_building",
                        {
                            "building": bool(ev.get("building")),
                            "count": int(ev.get("count") or 0),
                            "titles": list(ev.get("titles") or []),
                        },
                    )
                elif etype == "proposals":
                    if mem_configured:
                        items = [
                            p
                            for p in (ev.get("items") or [])
                            if isinstance(p, dict)
                            and str(p.get("action") or "").strip().lower() == SAVE_MEMORY_CARD_ACTION
                        ]
                        if items:
                            proposals = items
                elif etype == "step":
                    step = ev["step"]
                    idx = step.get("index")
                    replaced = False
                    if idx is not None:
                        for pos, existing in enumerate(steps):
                            if existing.get("index") == idx:
                                steps[pos] = step
                                replaced = True
                                break
                    if not replaced:
                        steps.append(step)
                    yield sse_event("step", {"step": step})
                elif etype == "error":
                    final_error = str(ev.get("error") or "Agent error.")
                    final_status = "ERROR"
                    yield sse_event("error", {"error": final_error})
                elif etype == "result":
                    if ev.get("conversation_id"):
                        conv_id = ev["conversation_id"]
                        await asyncio.to_thread(
                            db.update_topic,
                            topic_id,
                            user["id"],
                            agy_conversation_id=conv_id,
                        )
                    final_status = str(ev.get("status") or "SUCCESS")
                    final_response = str(ev.get("response") or "".join(deltas))
                    if mem_configured:
                        ev_props = [
                            p
                            for p in (ev.get("proposals") or [])
                            if isinstance(p, dict)
                            and str(p.get("action") or "").strip().lower() == SAVE_MEMORY_CARD_ACTION
                        ]
                        if ev_props:
                            proposals = ev_props
                        elif not proposals and "```study-proposal" in final_response:
                            cleaned, extracted, _bad = extract_proposals_from_text(
                                final_response, "study-proposal"
                            )
                            filtered = [
                                p
                                for p in extracted
                                if str(p.get("action") or "").strip().lower() == SAVE_MEMORY_CARD_ACTION
                            ]
                            if filtered:
                                proposals = filtered
                                final_response = cleaned
                    final_error = str(ev.get("error") or "")
                    raw_usage = ev.get("usage") or {}
                    if ev.get("usage_is_cumulative"):
                        prior = await asyncio.to_thread(
                            db.topic_token_totals,
                            topic_id,
                            exclude_turn_id=turn["id"],
                        )
                        usage_obj = {
                            k: (
                                int(raw_usage.get(k) or 0) - prior[k]
                                if int(raw_usage.get(k) or 0) >= prior[k]
                                else int(raw_usage.get(k) or 0)
                            )
                            for k in ("input_tokens", "output_tokens", "thinking_tokens", "cache_read_tokens")
                        }
                    else:
                        usage_obj = raw_usage
                    duration_s = float(ev.get("duration_seconds") or 0.0)
        except Exception as exc:  # noqa: BLE001
            sentry_sdk.capture_exception(exc)
            final_status = "ERROR"
            final_error = str(exc)
            yield sse_event("error", {"error": final_error})
        finally:
            await asyncio.to_thread(
                db.finish_turn,
                turn["id"],
                status=final_status,
                response_md=final_response or "".join(deltas),
                steps=steps,
                proposals=proposals,
                error=final_error,
                input_tokens=int(usage_obj.get("input_tokens") or 0),
                output_tokens=int(usage_obj.get("output_tokens") or 0),
                thinking_tokens=int(usage_obj.get("thinking_tokens") or 0),
                cache_read_tokens=int(usage_obj.get("cache_read_tokens") or 0),
                duration_seconds=duration_s,
            )

        open_artifact_path: str | None = None
        if on_complete is not None:
            try:
                open_artifact_path = await asyncio.to_thread(on_complete)
            except Exception as exc:  # noqa: BLE001
                sentry_sdk.capture_exception(exc)

        artifacts = await asyncio.to_thread(discover_artifacts, topic_dir)
        mistakes_data = await asyncio.to_thread(
            collect_topic_mistakes,
            topic_dir,
            db.list_mistake_notes(topic_id),
        )
        artifact_token = artifact_signer.sign_artifact_scope(user["id"], topic_id)
        done_payload: dict[str, Any] = {
            "turn_id": turn["id"],
            "status": final_status,
            "model": model,
            "level": topic_level,
            "tutor_mode": topic_tutor_mode,
            "response": final_response or "".join(deltas),
            "proposals": proposals,
            "error": final_error,
            "steps": steps,
            "usage": usage_obj,
            "duration_seconds": duration_s,
            "artifacts": artifacts,
            "mistakes_summary": mistakes_data["summary"],
            "artifact_token": artifact_token,
        }
        if open_artifact_path:
            done_payload["open_artifact_path"] = open_artifact_path
        yield sse_event("done", done_payload)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.patch("/api/topics/{topic_id}/turns/{turn_id}")
def patch_turn(
    request: Request,
    topic_id: str,
    turn_id: str,
    body: TurnUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    turn = db.set_turn_pinned(topic_id, turn_id, user["id"], body.is_pinned)
    if not turn:
        raise HTTPException(status_code=404, detail="Turn not found.")
    topic = db.get_topic(topic_id, user["id"])
    if topic:
        topic_dir = ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic.get("level") or DEFAULT_STUDY_LEVEL,
            topic_tutor_mode=topic.get("tutor_mode") or DEFAULT_TUTOR_MODE,
        )
        snapshot = write_topic_study_state(
            topic_dir,
            mistakes_data=collect_topic_mistakes(topic_dir, db.list_mistake_notes(topic_id)),
            turns=db.list_turns(topic_id),
        )
        ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic.get("level") or DEFAULT_STUDY_LEVEL,
            topic_tutor_mode=topic.get("tutor_mode") or DEFAULT_TUTOR_MODE,
            study_snapshot=snapshot,
        )
    return {"turn": turn}


@router.post("/api/topics/{topic_id}/cancel")
async def cancel_turn(
    request: Request,
    topic_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    db = get_db(request)
    agent_runner = get_runner(request)
    topic = await asyncio.to_thread(db.get_topic, topic_id, user["id"])
    if not topic:
        raise HTTPException(status_code=404, detail="Topic not found.")
    canceled = await agent_runner.cancel(topic_id)
    return {"canceled": canceled}


def _study_mem_client(request: Request) -> MemoryBridgeClient:
    attached = getattr(request.app.state, "memory_bridge_client", None)
    if attached is not None and hasattr(attached, "is_configured"):
        return attached
    return MemoryBridgeClient(settings=get_settings(request))


@router.post("/api/topics/{topic_id}/proposals/apply")
def apply_topic_proposal(
    request: Request,
    topic_id: str,
    body: _StudyProposalActionPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    topic = db.get_topic(topic_id, user["id"])
    if not topic:
        raise HTTPException(status_code=404, detail="Topic not found.")
    mem_client = _study_mem_client(request)
    if not mem_client.is_configured:
        raise HTTPException(status_code=503, detail="Memory bridge is not configured.")

    pid = (
        body.proposal_id
        or (str(body.proposal.get("id") or "") if isinstance(body.proposal, dict) else "")
    ).strip()
    found = db.find_turn_proposal(topic_id, pid) if pid else None
    turn_id = found[0] if found else ""
    if found is not None:
        envelope = found[1]
        if envelope.get("status") == "applied":
            return {"ok": True, "already_applied": True, "proposal": envelope, "summary": "Already applied."}
    elif isinstance(body.proposal, dict):
        try:
            envelope = normalize_proposal(body.proposal)
        except ProposalError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    else:
        raise HTTPException(status_code=404, detail="Proposal not found.")

    deck_override = (
        str(body.payload_overrides.get("deck") or "").strip()
        if isinstance(body.payload_overrides, dict)
        else ""
    )
    if deck_override:
        updated_payload = dict(envelope.get("payload") or {})
        updated_payload["deck"] = deck_override
        envelope = {**envelope, "payload": updated_payload}

    source_url = (
        f"{cfg.study_origin.rstrip('/')}/#topic={topic_id}&turn={turn_id}"
        if turn_id
        else f"{cfg.study_origin.rstrip('/')}/#topic={topic_id}"
    )
    reg = _build_study_proposal_registry(
        email=str(user["email"]),
        client=mem_client,
        deck_override=deck_override,
        source_url=source_url,
    )
    try:
        res = reg.apply_one(envelope, raise_on_error=True)
    except ProposalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    applied_prop = res["proposal"]
    db.replace_turn_proposal(topic_id, str(applied_prop["id"]), applied_prop)
    return {
        "ok": True,
        "action": applied_prop["action"],
        "proposal": applied_prop,
        "summary": res.get("summary", ""),
        "undoable": bool(res.get("undoable")),
        "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
        **dict(res.get("data") or {}),
    }


@router.post("/api/topics/{topic_id}/proposals/dismiss")
def dismiss_topic_proposal(
    request: Request,
    topic_id: str,
    body: _StudyProposalActionPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    if not db.get_topic(topic_id, user["id"]):
        raise HTTPException(status_code=404, detail="Topic not found.")
    pid = (
        body.proposal_id
        or (str(body.proposal.get("id") or "") if isinstance(body.proposal, dict) else "")
    ).strip()
    found = db.find_turn_proposal(topic_id, pid) if pid else None
    if found is None:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    reg = ProposalRegistry(app_key="study", fence_tag="study-proposal")
    res = reg.dismiss_one(found[1], reason=body.reason)
    db.replace_turn_proposal(topic_id, pid, res["proposal"])
    return {"ok": True, "proposal": res["proposal"]}


@router.post("/api/topics/{topic_id}/proposals/undo")
def undo_topic_proposal(
    request: Request,
    topic_id: str,
    body: _StudyProposalActionPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    if not db.get_topic(topic_id, user["id"]):
        raise HTTPException(status_code=404, detail="Topic not found.")
    mem_client = _study_mem_client(request)
    if not mem_client.is_configured:
        raise HTTPException(status_code=503, detail="Memory bridge is not configured.")
    pid = (
        body.proposal_id
        or (str(body.proposal.get("id") or "") if isinstance(body.proposal, dict) else "")
    ).strip()
    found = db.find_turn_proposal(topic_id, pid) if pid else None
    if found is None:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    reg = _build_study_proposal_registry(email=str(user["email"]), client=mem_client)
    try:
        res = reg.undo_applied(found[1])
    except ProposalUndoExpiredError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ProposalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    db.replace_turn_proposal(topic_id, pid, res["proposal"])
    return {"ok": True, "proposal": res["proposal"], "summary": res.get("summary", "")}


@router.post("/api/topics/{topic_id}/turns")
async def create_turn_stream(
    request: Request,
    topic_id: str,
    body: TurnCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    cfg = get_settings(request)
    db = get_db(request)
    artifact_signer = get_artifact_signer(request)
    agent_runner = get_runner(request)

    prompt_text = body.prompt.strip()
    if not prompt_text:
        raise HTTPException(status_code=400, detail="Prompt cannot be empty.")

    def _prepare_turn() -> tuple[dict[str, Any], Path, list[str], str, str, str, str]:
        topic = db.get_topic(topic_id, user["id"])
        if not topic:
            raise HTTPException(status_code=404, detail="Topic not found.")
        if agent_runner.is_running(topic_id):
            raise HTTPException(status_code=409, detail="Another turn is already running in this topic.")

        check_member_budget(cfg, db, user)

        known_files = {u["filename"] for u in db.list_uploads(topic_id)}
        attachments = [name for name in body.attachments if name in known_files]

        ai_tier, user_suite_notes = load_user_ai_prefs(request, user)
        model = resolve_model(cfg, user, body.model, topic["model"], "chat", tier=ai_tier)
        effort = (body.effort if body.effort is not None else topic["effort"]) or "high"
        topic_level = normalize_study_level(topic.get("level"))
        topic_tutor_mode = normalize_tutor_mode(topic.get("tutor_mode"))
        topic_dir = ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic_level,
            topic_tutor_mode=topic_tutor_mode,
        )
        study_snapshot = write_topic_study_state(
            topic_dir,
            mistakes_data=collect_topic_mistakes(topic_dir, db.list_mistake_notes(topic_id)),
            turns=db.list_turns(topic_id),
        )
        ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic_level,
            topic_tutor_mode=topic_tutor_mode,
            study_snapshot=study_snapshot,
        )

        is_first_turn = not bool(topic["agy_conversation_id"])
        prev_level = db.last_turn_level(topic_id)
        level_changed = bool(prev_level and prev_level != topic_level)
        prev_mode = db.last_turn_tutor_mode(topic_id)
        mode_changed = bool(prev_mode and prev_mode != topic_tutor_mode)
        custom_prompt = load_custom_prompt(cfg.data_dir)
        effective_prompt = build_turn_prompt(
            prompt_text,
            attachments,
            body.artifact_context,
            topic_title=topic["title"] if is_first_turn else "",
            topic_description=topic["description"] if is_first_turn else "",
            topic_level=topic_level,
            level_changed=level_changed,
            tutor_mode=topic_tutor_mode,
            mode_changed=mode_changed,
            custom_prompt=custom_prompt if is_first_turn else "",
        )
        return topic, topic_dir, attachments, model, effort, effective_prompt, user_suite_notes

    (
        topic,
        topic_dir,
        attachments,
        model,
        effort,
        effective_prompt,
        user_suite_notes,
    ) = await asyncio.to_thread(_prepare_turn)
    return await stream_topic_turn(
        cfg=cfg,
        db=db,
        artifact_signer=artifact_signer,
        agent_runner=agent_runner,
        user=user,
        topic=topic,
        topic_dir=topic_dir,
        display_prompt=prompt_text,
        effective_prompt=effective_prompt,
        attachments=attachments,
        model=model,
        effort=effort,
        user_suite_notes=user_suite_notes,
    )
