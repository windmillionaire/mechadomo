"""Canonical trip decisions (lock/edit/prefill) and pending plan update approval routes."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app.db import STAGES
from app.extractor import ExtractionError
from app.prompts import ensure_trip_workspace
from app.routes.deps import (
    check_member_budget,
    compute_dated_legs,
    get_db,
    get_event_hub,
    get_extractor,
    get_settings,
    require_admin,
    require_trip,
    schedule_bundle,
)
from app.routes.schemas import (
    DecisionCreateRequest,
    DecisionPrefillRequest,
    DecisionUpdateRequest,
)
from app.templates import _clean_url, apply_plan_updates_to_db

router = APIRouter()


@router.post("/api/trips/{trip_id}/decisions/prefill")
async def prefill_decision_with_helium(
    request: Request,
    trip_id: str,
    body: DecisionPrefillRequest,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    booking_extractor = get_extractor(request)
    trip = require_trip(request, trip_id, admin)
    check_member_budget(cfg, db, admin, api_key_call=True)
    stage = body.stage.strip().lower()
    if stage not in STAGES:
        stage = "destinations"

    artifact: dict[str, Any] | None = None
    option_obj: dict[str, Any] | None = None
    if body.artifact_id.strip():
        artifact = db.get_artifact(trip_id, body.artifact_id.strip())
        if artifact and body.option_id.strip():
            for opt in (artifact.get("data") or {}).get("options") or []:
                if opt.get("id") == body.option_id.strip():
                    option_obj = opt
                    break

    legs = db.list_legs(trip_id)
    decisions = db.list_decisions(trip_id)
    uploads = db.list_uploads(trip_id)
    turns = db.list_turns(trip_id)[-10:]

    title_hint = body.title_hint.strip()[:160]
    summary_hint = body.summary_hint.strip()[:300]
    if body.decision_id.strip():
        existing = next((d for d in decisions if d.get("id") == body.decision_id.strip()), None)
        if existing:
            if not title_hint:
                title_hint = str(existing.get("title") or "")[:160]
            if not summary_hint:
                summary_hint = str(existing.get("summary") or "")[:300]
            if not artifact and existing.get("artifact_id"):
                artifact = db.get_artifact(trip_id, str(existing["artifact_id"]))
                if artifact and existing.get("option_id"):
                    for opt in (artifact.get("data") or {}).get("options") or []:
                        if opt.get("id") == existing["option_id"]:
                            option_obj = opt
                            break

    trip_context = {
        "trip_title": trip.get("title", ""),
        "home_origin": trip.get("home_origin", ""),
        "budget_notes": trip.get("budget_notes", ""),
        "description": trip.get("description", ""),
        "legs": legs,
        "decisions": decisions,
        "uploads": uploads,
        "recent_turns": turns,
    }

    try:
        result = await asyncio.to_thread(
            booking_extractor.prefill_decision,
            stage=stage,
            option=option_obj,
            artifact=artifact,
            trip_context=trip_context,
            title_hint=title_hint,
            summary_hint=summary_hint,
        )
    except ExtractionError as exc:
        status_code = 503 if "GEMINI_API_KEY" in str(exc) else 422
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc

    usage = result.get("usage") or {}
    model_used = str(result.get("model") or "gemini-helium")
    if usage:
        db.record_api_usage(
            admin["id"],
            workflow="decision_prefill",
            model=model_used,
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            cached_tokens=int(usage.get("cached_tokens") or usage.get("cache_read_tokens") or 0),
        )

    return {
        "prefill": result["prefill"],
        "model": model_used,
        "usage": usage,
    }


@router.post("/api/trips/{trip_id}/decisions")
def create_decision(
    request: Request,
    trip_id: str,
    body: DecisionCreateRequest,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, admin)
    title = body.title.strip()
    summary = body.summary.strip()
    details = dict(body.details or {})
    booking_url = body.booking_url.strip()
    estimated_cost = body.estimated_cost
    currency = body.currency
    leg_id = body.leg_id.strip()
    option_obj: dict[str, Any] | None = None
    art_tpl = ""

    if body.artifact_id and body.option_id:
        art = db.get_artifact(trip_id, body.artifact_id)
        if art:
            art_tpl = art["template_type"]
            if not leg_id and art.get("leg_id"):
                leg_id = art["leg_id"]
            for opt in (art.get("data") or {}).get("options") or []:
                if opt.get("id") == body.option_id:
                    option_obj = opt
                    break

    if option_obj:
        details = {**option_obj, **details}
        if not title:
            title = str(
                option_obj.get("name")
                or option_obj.get("title")
                or option_obj.get("route_label")
                or "Selection"
            )
        if not summary:
            summary = str(
                option_obj.get("tagline")
                or option_obj.get("summary")
                or option_obj.get("neighborhood")
                or option_obj.get("carrier")
                or ""
            )
        if not booking_url and option_obj.get("booking_url"):
            booking_url = str(option_obj["booking_url"])
        if estimated_cost is None:
            for cost_key in ("total_estimate", "estimated_price", "nightly_rate"):
                if option_obj.get(cost_key) is not None:
                    estimated_cost = float(option_obj[cost_key])
                    break
        if option_obj.get("currency"):
            currency = str(option_obj["currency"])

        # Optionally populate trip legs when locking a destination or multi-leg route
        if body.apply_legs and body.stage == "destinations":
            if art_tpl == "route_options" and option_obj.get("legs"):
                dated = compute_dated_legs(option_obj["legs"], body.trip_start_date)
                db.replace_legs(trip_id, dated)
            elif art_tpl == "destination_comparison":
                single_leg = [{
                    "name": option_obj.get("name") or title,
                    "country": option_obj.get("country") or "",
                    "nights": max(1, int(option_obj.get("suggested_days") or 5)),
                    "lat": option_obj.get("lat"),
                    "lng": option_obj.get("lng"),
                    "notes": option_obj.get("tagline") or "",
                }]
                dated = compute_dated_legs(single_leg, body.trip_start_date)
                db.replace_legs(trip_id, dated)

    dec = db.create_decision(
        trip_id=trip_id,
        stage=body.stage,
        title=title or "Locked Decision",
        summary=summary,
        leg_id=leg_id,
        artifact_id=body.artifact_id,
        option_id=body.option_id,
        details=details,
        booking_status=body.booking_status,
        booking_url=_clean_url(booking_url),
        confirmation_code=body.confirmation_code,
        estimated_cost=estimated_cost,
        currency=currency,
        attachment_filename=body.attachment_filename,
        locked_by_email=admin["email"],
        locked_by_name=admin["name"],
        replace_same_leg_stage=body.replace_existing,
    )
    bundle = schedule_bundle(db, trip_id)
    event_hub.publish(trip_id, "decision_updated", {"decision": dec, **bundle})
    return {"decision": dec, **bundle}


@router.patch("/api/trips/{trip_id}/decisions/{decision_id}")
def patch_decision(
    request: Request,
    trip_id: str,
    decision_id: str,
    body: DecisionUpdateRequest,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, admin)
    fields = body.model_dump(exclude_none=True)
    if "booking_url" in fields:
        fields["booking_url"] = _clean_url(fields["booking_url"])
    updated = db.update_decision(trip_id, decision_id, **fields)
    if not updated:
        raise HTTPException(status_code=404, detail="Decision not found.")
    bundle = schedule_bundle(db, trip_id)
    event_hub.publish(trip_id, "decision_updated", {"decision": updated, **bundle})
    return {"decision": updated, **bundle}


@router.delete("/api/trips/{trip_id}/decisions/{decision_id}")
def delete_decision(
    request: Request,
    trip_id: str,
    decision_id: str,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, admin)
    if not db.delete_decision(trip_id, decision_id):
        raise HTTPException(status_code=404, detail="Decision not found.")
    bundle = schedule_bundle(db, trip_id)
    event_hub.publish(trip_id, "decision_updated", bundle)
    return {"ok": True, **bundle}


@router.post("/api/trips/{trip_id}/pending-updates/{update_id}/approve")
def approve_pending_plan_update(
    request: Request,
    trip_id: str,
    update_id: str,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, admin)
    pending = db.get_pending_plan_update(trip_id, update_id)
    if not pending or pending.get("status") != "pending":
        raise HTTPException(status_code=404, detail="Pending plan update not found.")
    applied = apply_plan_updates_to_db(
        db,
        trip_id,
        pending["payload"],
        actor_email=admin["email"],
        actor_name=admin["name"],
    )
    db.resolve_pending_plan_update(
        trip_id,
        update_id,
        status="approved",
        resolved_by_email=admin["email"],
    )
    ensure_trip_workspace(cfg.trips_dir, db, trip_id)
    bundle = schedule_bundle(db, trip_id)
    fresh_trip = db.get_trip(trip_id)
    pending_list = db.list_pending_plan_updates(trip_id)
    event_hub.publish(trip_id, "decision_updated", bundle)
    event_hub.publish(trip_id, "pending_updates_changed", {"pending_plan_updates": pending_list})
    if fresh_trip and applied.get("current_stage"):
        event_hub.publish(trip_id, "trip_updated", {"trip": fresh_trip})
    return {
        "ok": True,
        "applied": applied,
        "trip": fresh_trip,
        "pending_plan_updates": pending_list,
        **bundle,
    }


@router.post("/api/trips/{trip_id}/pending-updates/{update_id}/dismiss")
def dismiss_pending_plan_update(
    request: Request,
    trip_id: str,
    update_id: str,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, admin)
    ok = db.resolve_pending_plan_update(
        trip_id,
        update_id,
        status="dismissed",
        resolved_by_email=admin["email"],
    )
    if not ok:
        raise HTTPException(status_code=404, detail="Pending plan update not found.")
    pending_list = db.list_pending_plan_updates(trip_id)
    event_hub.publish(trip_id, "pending_updates_changed", {"pending_plan_updates": pending_list})
    return {"ok": True, "pending_plan_updates": pending_list}
