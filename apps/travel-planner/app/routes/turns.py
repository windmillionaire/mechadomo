"""Shared multi-speaker AI chat turns, board generation, and cancellation routes."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import sentry_sdk
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict

from app.config import Settings
from app.db import STAGES, Database
from app.events import TripEventHub
from app.prompts import (
    build_generate_artifact_prompts,
    build_turn_prompt,
    ensure_trip_workspace,
)
from app.routes.deps import (
    check_member_budget,
    get_current_user,
    get_db,
    get_event_hub,
    get_runner,
    get_settings,
    get_suite_prefs_db,
    require_trip,
    resolve_model,
    schedule_bundle,
    sse_event,
    touch_app_activity,
)
from app.routes.schemas import ArtifactGenerateRequest, TurnCreateRequest
from app.templates import (
    TEMPLATE_CATALOG,
    consume_workspace_plan_updates,
    next_artifact_slug,
    snapshot_artifact_mtimes,
    sync_workspace_artifacts_to_db,
)
from app.tz import resolve_request_tz, today_iso_in_tz
from toolbox_core.agent_runner import ToolboxAgentRunner, format_recovery_transcript
from toolbox_core.memory import (
    SAVE_MEMORY_CARD_ACTION,
    MemoryBridgeClient,
    SaveMemoryCardPayload,
    apply_save_memory_card,
    undo_save_memory_card,
)
from toolbox_core.overrides import load_custom_prompt
from toolbox_core.preferences import default_suite_prefs, effective_suite_tz
from toolbox_core.proposals import (
    ProposalError,
    ProposalRegistry,
    ProposalUndoExpiredError,
    extract_proposals_from_text,
    normalize_proposal,
)

router = APIRouter()


class _TravelProposalActionPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    proposal_id: str = ""
    proposal: dict[str, Any] | None = None
    payload_overrides: dict[str, Any] | None = None
    reason: str = ""


def _build_travel_proposal_registry(
    *,
    email: str,
    client: MemoryBridgeClient,
    deck_override: str = "",
) -> ProposalRegistry:
    reg = ProposalRegistry(app_key="travel", fence_tag="travel-proposal", undo_window_seconds=10.0)
    reg.register(
        SAVE_MEMORY_CARD_ACTION,
        schema=SaveMemoryCardPayload,
        description="Save 1 or more spaced-repetition flashcards to Memory.",
        apply_fn=lambda payload, _ctx: apply_save_memory_card(
            payload,
            email=email,
            app_key="travel",
            client=client,
            deck_override=deck_override,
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


def _load_travel_user_prefs(request: Request, user: dict[str, Any]) -> tuple[dict[str, Any], str]:
    prefs_db = get_suite_prefs_db(request)
    email = str(user.get("email") or "").strip().lower()
    if prefs_db is None or not email:
        return default_suite_prefs(), ""
    suite_prefs = prefs_db.get_prefs(email)
    app_override = prefs_db.get_app_override(email, "travel")
    parts = [
        str(suite_prefs.get("suite_ai_notes") or "").strip(),
        str(app_override.get("ai_notes") or "").strip(),
    ]
    combined_notes = "\n\n".join(p for p in parts if p)
    return suite_prefs, combined_notes


async def _stream_trip_turn(
    *,
    cfg: Settings,
    db: Database,
    agent_runner: Any,
    event_hub: TripEventHub,
    user: dict[str, Any],
    trip: dict[str, Any],
    stage_context: str,
    display_prompt: str,
    effective_prompt: str,
    attachments: list[str],
    model: str,
    effort: str,
    user_suite_notes: str = "",
    preferred_slug: str = "",
    preferred_leg_id: str = "",
) -> StreamingResponse:
    trip_id = trip["id"]
    auth_mode = agent_runner.auth_mode_for_role(user["role"])

    def _init_turn() -> tuple[Path, dict[str, int], str, dict[str, Any]]:
        t_dir = ensure_trip_workspace(cfg.trips_dir, db, trip_id)
        mtimes = snapshot_artifact_mtimes(t_dir)
        sess = db.get_agent_session(trip_id, user["id"])
        conv = sess["agy_conversation_id"] if sess else ""
        created_turn = db.create_turn(
            trip_id=trip_id,
            user_id=user["id"],
            user_email=user["email"],
            user_name=user["name"],
            auth_mode=auth_mode,
            stage_context=stage_context,
            user_prompt=display_prompt,
            attachments=attachments,
            model=model,
            effort=effort,
        )
        return t_dir, mtimes, conv, created_turn

    trip_dir, before_mtimes, existing_conv_id, turn = await asyncio.to_thread(_init_turn)

    async def event_stream() -> AsyncIterator[str]:
        started_payload = {
            "turn_id": turn["id"],
            "seq": turn["seq"],
            "user_email": user["email"],
            "user_name": user["name"],
            "auth_mode": auth_mode,
            "stage_context": stage_context,
            "display_prompt": display_prompt,
            "attachments": attachments,
            "created_at": turn["created_at"],
        }
        yield sse_event("turn_started", started_payload)
        event_hub.publish(trip_id, "turn_started", started_payload)

        deltas: list[str] = []
        steps: list[dict[str, Any]] = []
        proposals: list[dict[str, Any]] = []
        conv_id = existing_conv_id
        final_status = "ERROR"
        final_response = ""
        final_error = ""
        usage_obj: dict[str, Any] = {}
        duration_s = 0.0
        mem_configured = bool(cfg.memory_configured)

        def _build_recovery_prompt() -> str:
            prior = [t for t in db.list_turns(trip_id) if t.get("id") != turn["id"]]
            transcript = format_recovery_transcript(prior)
            if not transcript:
                return effective_prompt
            return f"{transcript}\n\n{effective_prompt}"

        run_kwargs: dict[str, Any] = {
            "turn_id": turn["id"],
            "user_id": user["id"],
            "user_email": user["email"],
            "user_name": user["name"],
            "user_role": user["role"],
            "trip_id": trip_id,
            "trip_dir": trip_dir,
            "prompt": effective_prompt,
            "conversation_id": conv_id,
            "model": model,
            "effort": effort,
            "active_tab": stage_context,
        }
        if isinstance(agent_runner, ToolboxAgentRunner):
            run_kwargs["fallback_prompt"] = _build_recovery_prompt
            if user_suite_notes:
                run_kwargs["user_suite_notes"] = user_suite_notes
        elif user_suite_notes:
            try:
                rt_params = inspect.signature(agent_runner.run_turn).parameters
                if "user_suite_notes" in rt_params or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in rt_params.values()
                ):
                    run_kwargs["user_suite_notes"] = user_suite_notes
            except (TypeError, ValueError):
                pass

        try:
            async for ev in agent_runner.run_turn(**run_kwargs):
                await asyncio.to_thread(touch_app_activity, cfg)
                etype = ev.get("type")
                if etype == "init":
                    if ev.get("conversation_id"):
                        conv_id = ev["conversation_id"]
                        await asyncio.to_thread(
                            db.upsert_agent_session,
                            trip_id,
                            user["id"],
                            agy_conversation_id=conv_id,
                            last_synced_seq=turn["seq"],
                        )
                    init_payload = {
                        "turn_id": turn["id"],
                        "conversation_id": conv_id,
                        "model": ev.get("model", model),
                    }
                    yield sse_event("init", init_payload)
                elif etype == "delta":
                    text = str(ev.get("text") or "")
                    deltas.append(text)
                    delta_payload = {"turn_id": turn["id"], "text": text}
                    yield sse_event("delta", delta_payload)
                    event_hub.publish(trip_id, "turn_delta", delta_payload)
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
                    step_payload = {"turn_id": turn["id"], "step": step}
                    yield sse_event("step", step_payload)
                    event_hub.publish(trip_id, "turn_step", step_payload)
                elif etype == "error":
                    final_error = str(ev.get("error") or "Agent error.")
                    final_status = "ERROR"
                    yield sse_event("error", {"turn_id": turn["id"], "error": final_error})
                elif etype == "result":
                    if ev.get("conversation_id"):
                        conv_id = ev["conversation_id"]
                        await asyncio.to_thread(
                            db.upsert_agent_session,
                            trip_id,
                            user["id"],
                            agy_conversation_id=conv_id,
                            last_synced_seq=turn["seq"],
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
                        elif not proposals and "```travel-proposal" in final_response:
                            cleaned, extracted, _bad = extract_proposals_from_text(
                                final_response, "travel-proposal"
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
                            db.session_token_totals,
                            trip_id,
                            user["id"],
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
            yield sse_event("error", {"turn_id": turn["id"], "error": final_error})
        finally:

            def _finish_db() -> None:
                db.finish_turn(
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
                if conv_id:
                    db.upsert_agent_session(
                        trip_id,
                        user["id"],
                        agy_conversation_id=conv_id,
                        last_synced_seq=turn["seq"],
                    )

            await asyncio.to_thread(_finish_db)

        def _post_process_workspace() -> tuple[
            list[dict[str, Any]],
            str | None,
            dict[str, Any] | None,
            dict[str, Any] | None,
            dict[str, Any] | None,
            list[dict[str, Any]] | None,
        ]:
            synced_artifacts, opened_id = sync_workspace_artifacts_to_db(
                db,
                trip_id,
                trip_dir,
                actor_email=user["email"],
                actor_name=user["name"],
                before_mtimes=before_mtimes,
                preferred_slug=preferred_slug,
                preferred_leg_id=preferred_leg_id,
            )
            plan_res = consume_workspace_plan_updates(
                db,
                trip_id,
                trip_dir,
                turn_id=turn["id"],
                actor_email=user["email"],
                actor_name=user["name"],
                actor_role=user["role"],
            )
            bundle_res: dict[str, Any] | None = None
            fresh_trip_res: dict[str, Any] | None = None
            pending_list_res: list[dict[str, Any]] | None = None
            if plan_res:
                ensure_trip_workspace(cfg.trips_dir, db, trip_id)
                if plan_res["mode"] == "applied":
                    bundle_res = schedule_bundle(db, trip_id)
                    fresh_trip_res = db.get_trip(trip_id)
                elif plan_res["mode"] == "pending":
                    pending_list_res = db.list_pending_plan_updates(trip_id)
            return synced_artifacts, opened_id, plan_res, bundle_res, fresh_trip_res, pending_list_res

        artifacts, open_artifact_id, plan_result, bundle, fresh_trip, pending_list = await asyncio.to_thread(
            _post_process_workspace
        )

        done_payload: dict[str, Any] = {
            "turn_id": turn["id"],
            "seq": turn["seq"],
            "user_email": user["email"],
            "user_name": user["name"],
            "auth_mode": auth_mode,
            "model": model,
            "status": final_status,
            "response": final_response or "".join(deltas),
            "proposals": proposals,
            "error": final_error,
            "steps": steps,
            "usage": usage_obj,
            "duration_seconds": duration_s,
            "artifacts": artifacts,
            "open_artifact_id": open_artifact_id,
        }

        if plan_result:
            if plan_result["mode"] == "applied" and bundle is not None:
                done_payload["plan_applied"] = plan_result
                done_payload["schedule_bundle"] = bundle
                if fresh_trip:
                    done_payload["trip"] = fresh_trip
                event_hub.publish(trip_id, "decision_updated", bundle)
                if fresh_trip and plan_result.get("current_stage"):
                    event_hub.publish(trip_id, "trip_updated", {"trip": fresh_trip})
            elif plan_result["mode"] == "pending" and pending_list is not None:
                done_payload["pending_plan_updates"] = pending_list
                done_payload["pending_update_created"] = plan_result["pending_update"]
                event_hub.publish(
                    trip_id,
                    "pending_updates_changed",
                    {"pending_plan_updates": pending_list},
                )

        yield sse_event("done", done_payload)
        event_hub.publish(trip_id, "turn_done", done_payload)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/api/trips/{trip_id}/turns")
async def create_turn_stream(
    request: Request,
    trip_id: str,
    body: TurnCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    cfg = get_settings(request)
    db = get_db(request)
    agent_runner = get_runner(request)
    event_hub = get_event_hub(request)

    prompt_text = body.prompt.strip()
    if not prompt_text:
        raise HTTPException(status_code=400, detail="Prompt cannot be empty.")

    def _prepare_turn() -> tuple[dict[str, Any], str, str, list[str], str, str, str]:
        trip = require_trip(request, trip_id, user)
        if agent_runner.is_running(trip_id):
            raise HTTPException(status_code=409, detail="Another participant's AI turn is currently running.")

        check_member_budget(cfg, db, user)

        user_suite_prefs, user_suite_notes = _load_travel_user_prefs(request, user)
        ai_tier = str(user_suite_prefs.get("ai_tier") or "auto").strip().lower()

        known_files = {u["filename"] for u in db.list_uploads(trip_id)}
        attachments = [name for name in body.attachments if name in known_files]
        stage = body.stage_context if body.stage_context in STAGES else trip["current_stage"]
        model = resolve_model(cfg, user, body.model, "", "chat", tier=ai_tier)
        effort = (cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort) or "high"

        session = db.get_agent_session(trip_id, user["id"])
        last_seq = session["last_synced_seq"] if session else 0
        intervening = db.turns_after_seq(trip_id, last_seq)
        viewer_tz = resolve_request_tz(request, suite_tz=effective_suite_tz(user_suite_prefs))

        custom_prompt = load_custom_prompt(cfg.data_dir)
        effective_prompt = build_turn_prompt(
            speaker_name=user["name"],
            speaker_role=user["role"],
            stage_context=stage,
            user_prompt=prompt_text,
            attachments=attachments,
            viewing_context=body.viewing_context,
            intervening_turns=intervening,
            is_first_for_speaker=session is None,
            viewer_date=today_iso_in_tz(viewer_tz),
            viewer_tz=viewer_tz,
            custom_prompt=custom_prompt if session is None else "",
        )
        return trip, stage, effective_prompt, attachments, model, effort, user_suite_notes

    trip, stage, effective_prompt, attachments, model, effort, user_suite_notes = await asyncio.to_thread(_prepare_turn)

    return await _stream_trip_turn(
        cfg=cfg,
        db=db,
        agent_runner=agent_runner,
        event_hub=event_hub,
        user=user,
        trip=trip,
        stage_context=stage,
        display_prompt=prompt_text,
        effective_prompt=effective_prompt,
        attachments=attachments,
        model=model,
        effort=effort,
        user_suite_notes=user_suite_notes,
    )


@router.post("/api/trips/{trip_id}/artifacts/generate")
async def generate_artifact_stream(
    request: Request,
    trip_id: str,
    body: ArtifactGenerateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    cfg = get_settings(request)
    db = get_db(request)
    agent_runner = get_runner(request)
    event_hub = get_event_hub(request)

    def _prepare_artifact() -> tuple[dict[str, Any], str, str, str, str, str, str, str, str]:
        trip = require_trip(request, trip_id, user)
        if agent_runner.is_running(trip_id):
            raise HTTPException(status_code=409, detail="Another participant's AI turn is currently running.")

        check_member_budget(cfg, db, user)

        user_suite_prefs, user_suite_notes = _load_travel_user_prefs(request, user)
        ai_tier = str(user_suite_prefs.get("ai_tier") or "auto").strip().lower()

        existing = db.get_artifact(trip_id, body.artifact_id) if body.artifact_id else None
        if body.artifact_id and not existing:
            raise HTTPException(status_code=404, detail="Artifact to refine not found.")

        tpl = existing["template_type"] if existing else body.template_type
        if tpl not in TEMPLATE_CATALOG:
            raise HTTPException(status_code=400, detail=f"Unknown template '{tpl}'.")

        stage = body.stage if body.stage in STAGES else (existing["stage"] if existing else TEMPLATE_CATALOG[tpl]["stage"])
        leg_id = body.leg_id or (existing["leg_id"] if existing else "")
        leg_name = ""
        if leg_id:
            for leg in db.list_legs(trip_id):
                if leg["id"] == leg_id:
                    leg_name = leg["name"]
                    break

        if existing:
            slug = existing["slug"]
        else:
            existing_slugs = {a["slug"] for a in db.list_artifacts(trip_id)}
            hint = f"{leg_name}-{tpl.replace('_', '-')}" if leg_name else tpl.replace("_", "-")
            slug = next_artifact_slug(existing_slugs, tpl, hint)

        option_count = max(2, min(10, int(body.option_count or 4)))
        display_prompt, gen_instructions = build_generate_artifact_prompts(
            template_type=tpl,
            slug=slug,
            stage=stage,
            focus=body.focus,
            option_count=option_count,
            leg_name=leg_name,
            existing_artifact=existing,
        )

        session = db.get_agent_session(trip_id, user["id"])
        last_seq = session["last_synced_seq"] if session else 0
        intervening = db.turns_after_seq(trip_id, last_seq)
        viewer_tz = resolve_request_tz(request, suite_tz=effective_suite_tz(user_suite_prefs))

        custom_prompt = load_custom_prompt(cfg.data_dir)
        effective_prompt = build_turn_prompt(
            speaker_name=user["name"],
            speaker_role=user["role"],
            stage_context=stage,
            user_prompt=gen_instructions,
            attachments=[],
            intervening_turns=intervening,
            is_first_for_speaker=session is None,
            viewer_date=today_iso_in_tz(viewer_tz),
            viewer_tz=viewer_tz,
            custom_prompt=custom_prompt if session is None else "",
        )

        workflow = "board_refine" if existing else ("day_plan" if tpl == "day_plan_proposal" else "board_generate")
        model = resolve_model(cfg, user, body.model, "", workflow, tier=ai_tier)
        effort = (cfg.admin_default_effort if user["role"] == "admin" else cfg.member_default_effort) or "high"
        return trip, stage, display_prompt, effective_prompt, model, effort, slug, leg_id, user_suite_notes

    (
        trip,
        stage,
        display_prompt,
        effective_prompt,
        model,
        effort,
        slug,
        leg_id,
        user_suite_notes,
    ) = await asyncio.to_thread(_prepare_artifact)

    return await _stream_trip_turn(
        cfg=cfg,
        db=db,
        agent_runner=agent_runner,
        event_hub=event_hub,
        user=user,
        trip=trip,
        stage_context=stage,
        display_prompt=display_prompt,
        effective_prompt=effective_prompt,
        attachments=[],
        model=model,
        effort=effort,
        user_suite_notes=user_suite_notes,
        preferred_slug=slug,
        preferred_leg_id=leg_id,
    )


@router.post("/api/trips/{trip_id}/cancel")
async def cancel_turn(
    request: Request,
    trip_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    agent_runner = get_runner(request)
    await asyncio.to_thread(require_trip, request, trip_id, user)
    active = agent_runner.active_turn_info(trip_id)
    if not active:
        return {"canceled": False}
    if user["role"] != "admin" and active.get("user_email") != user["email"]:
        raise HTTPException(status_code=403, detail="Only the admin or active speaker can cancel this turn.")
    canceled = await agent_runner.cancel(trip_id)
    return {"canceled": canceled}


def _travel_mem_client(request: Request) -> MemoryBridgeClient:
    attached = getattr(request.app.state, "memory_bridge_client", None)
    if attached is not None and hasattr(attached, "is_configured"):
        return attached
    return MemoryBridgeClient(settings=get_settings(request))


@router.post("/api/trips/{trip_id}/proposals/apply")
def apply_trip_proposal(
    request: Request,
    trip_id: str,
    body: _TravelProposalActionPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    require_trip(request, trip_id, user)
    mem_client = _travel_mem_client(request)
    if not mem_client.is_configured:
        raise HTTPException(status_code=503, detail="Memory bridge is not configured.")

    pid = (
        body.proposal_id
        or (str(body.proposal.get("id") or "") if isinstance(body.proposal, dict) else "")
    ).strip()
    found = db.find_turn_proposal(trip_id, pid) if pid else None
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

    reg = _build_travel_proposal_registry(
        email=str(user["email"]),
        client=mem_client,
        deck_override=deck_override,
    )
    try:
        res = reg.apply_one(envelope, raise_on_error=True)
    except ProposalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    applied_prop = res["proposal"]
    db.replace_turn_proposal(trip_id, str(applied_prop["id"]), applied_prop)
    return {
        "ok": True,
        "action": applied_prop["action"],
        "proposal": applied_prop,
        "summary": res.get("summary", ""),
        "undoable": bool(res.get("undoable")),
        "undo_window_seconds": float(res.get("undo_window_seconds") or 0.0),
        **dict(res.get("data") or {}),
    }


@router.post("/api/trips/{trip_id}/proposals/dismiss")
def dismiss_trip_proposal(
    request: Request,
    trip_id: str,
    body: _TravelProposalActionPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    require_trip(request, trip_id, user)
    pid = (
        body.proposal_id
        or (str(body.proposal.get("id") or "") if isinstance(body.proposal, dict) else "")
    ).strip()
    found = db.find_turn_proposal(trip_id, pid) if pid else None
    if found is None:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    reg = ProposalRegistry(app_key="travel", fence_tag="travel-proposal")
    res = reg.dismiss_one(found[1], reason=body.reason)
    db.replace_turn_proposal(trip_id, pid, res["proposal"])
    return {"ok": True, "proposal": res["proposal"]}


@router.post("/api/trips/{trip_id}/proposals/undo")
def undo_trip_proposal(
    request: Request,
    trip_id: str,
    body: _TravelProposalActionPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    require_trip(request, trip_id, user)
    mem_client = _travel_mem_client(request)
    if not mem_client.is_configured:
        raise HTTPException(status_code=503, detail="Memory bridge is not configured.")
    pid = (
        body.proposal_id
        or (str(body.proposal.get("id") or "") if isinstance(body.proposal, dict) else "")
    ).strip()
    found = db.find_turn_proposal(trip_id, pid) if pid else None
    if found is None:
        raise HTTPException(status_code=404, detail="Proposal not found.")
    reg = _build_travel_proposal_registry(email=str(user["email"]), client=mem_client)
    try:
        res = reg.undo_applied(found[1])
    except ProposalUndoExpiredError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ProposalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    db.replace_turn_proposal(trip_id, pid, res["proposal"])
    return {"ok": True, "proposal": res["proposal"], "summary": res.get("summary", "")}
