"""Trip CRUD, live SSE event stream, and multi-stop leg routes."""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import AsyncIterator
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.db.sample_data import SAMPLE_COTRAVELER_EMAILS
from app.exports import compute_cost_rollup, resolve_trip_days
from app.prompts import ensure_trip_workspace
from app.routes.deps import (
    compute_dated_legs,
    get_current_user,
    get_db,
    get_event_hub,
    get_runner,
    get_settings,
    require_admin,
    require_trip,
    schedule_bundle,
    sse_event,
)
from app.routes.schemas import (
    LegInput,
    LegReorderRequest,
    LegUpdateRequest,
    ShiftDatesRequest,
    TripCreateRequest,
    TripUpdateRequest,
)
from app.tz import validate_tz
from toolbox_core.sample_workspace import is_sample_actor_authorized, is_sample_user

router = APIRouter()


# ── Trips & Per-Trip Participant Access ──────────────────────────────────


@router.get("/api/trips")
def list_trips(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    return {"trips": db.list_trips_for_user(email=user["email"], role=user["role"])}


@router.post("/api/trips")
def create_trip(
    request: Request,
    body: TripCreateRequest,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    if is_sample_user(admin):
        admin_email = str(admin["email"]).strip().lower()
        valid_emails = {admin_email, *SAMPLE_COTRAVELER_EMAILS}
        cleaned_members = sorted(
            {
                admin_email,
                *(e.strip().lower() for e in body.member_emails if e.strip().lower() in valid_emails),
            }
        )
    else:
        admins, members = cfg.effective_allowlists()
        valid_emails = admins | members
        cleaned_members = [
            e.strip().lower()
            for e in body.member_emails
            if e.strip().lower() in valid_emails
        ]
    default_effort = cfg.admin_default_effort
    trip = db.create_trip(
        title=body.title,
        description=body.description,
        home_origin=body.home_origin,
        budget_notes=body.budget_notes,
        current_stage=body.current_stage,
        model=body.model or "",
        effort=body.effort or default_effort,
        created_by_email=admin["email"],
        member_emails=cleaned_members,
    )
    if body.legs:
        db.replace_legs(trip["id"], [leg.model_dump() for leg in body.legs])
        trip = db.get_trip(trip["id"]) or trip
    ensure_trip_workspace(cfg.trips_dir, db, trip["id"])
    return {"trip": trip}


@router.get("/api/trips/{trip_id}")
def get_trip_detail(
    request: Request,
    trip_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    agent_runner = get_runner(request)
    trip = require_trip(request, trip_id, user)
    ensure_trip_workspace(cfg.trips_dir, db, trip_id)
    legs = db.list_legs(trip_id)
    decisions = db.list_decisions(trip_id)
    artifacts = db.list_artifacts(trip_id)
    schedule_items = db.list_schedule_items(trip_id)
    days = resolve_trip_days(legs, decisions, schedule_items)
    ideas_pool = [it for it in schedule_items if not it.get("day_date") and it.get("day_index") is None]
    return {
        "trip": trip,
        "legs": legs,
        "decisions": decisions,
        "artifacts": artifacts,
        "schedule_items": schedule_items,
        "days": days,
        "ideas_pool": ideas_pool,
        "cost_rollup": compute_cost_rollup(decisions, schedule_items),
        "pending_plan_updates": db.list_pending_plan_updates(trip_id),
        "turns": db.list_turns(trip_id),
        "uploads": db.list_uploads(trip_id),
        "running": agent_runner.is_running(trip_id),
        "active_turn": agent_runner.active_turn_info(trip_id),
    }


@router.patch("/api/trips/{trip_id}")
def patch_trip(
    request: Request,
    trip_id: str,
    body: TripUpdateRequest,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, admin)
    member_emails = None
    if body.member_emails is not None:
        if is_sample_user(admin):
            admin_email = str(admin["email"]).strip().lower()
            valid = {admin_email, *SAMPLE_COTRAVELER_EMAILS}
            member_emails = sorted(
                {
                    admin_email,
                    *(e.strip().lower() for e in body.member_emails if e.strip().lower() in valid),
                }
            )
        else:
            admins, members = cfg.effective_allowlists()
            valid = admins | members
            member_emails = [e.strip().lower() for e in body.member_emails if e.strip().lower() in valid]
    updated = db.update_trip(
        trip_id,
        title=body.title,
        description=body.description,
        home_origin=body.home_origin,
        budget_notes=body.budget_notes,
        current_stage=body.current_stage,
        model=body.model,
        effort=body.effort,
        member_emails=member_emails,
        updated_by_email=admin["email"],
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Trip not found.")
    ensure_trip_workspace(cfg.trips_dir, db, trip_id)
    event_hub.publish(trip_id, "trip_updated", {"trip": updated})
    return {"trip": updated}


@router.delete("/api/trips/{trip_id}")
async def delete_trip(
    request: Request,
    trip_id: str,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, bool]:
    cfg = get_settings(request)
    db = get_db(request)
    agent_runner = get_runner(request)
    await asyncio.to_thread(require_trip, request, trip_id, admin)
    if agent_runner.is_running(trip_id):
        await agent_runner.cancel(trip_id)

    def _delete_and_purge() -> bool:
        if not db.delete_trip(trip_id):
            return False
        trip_dir = (cfg.trips_dir / trip_id).resolve()
        if trip_dir.is_dir():
            shutil.rmtree(trip_dir, ignore_errors=True)
        return True

    if not await asyncio.to_thread(_delete_and_purge):
        raise HTTPException(status_code=404, detail="Trip not found.")
    return {"ok": True}


@router.get("/api/trips/{trip_id}/events")
async def trip_events_stream(
    trip_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    cfg = get_settings(request)
    db = get_db(request)
    agent_runner = get_runner(request)
    event_hub = get_event_hub(request)
    await asyncio.to_thread(require_trip, request, trip_id, user)
    queue = event_hub.subscribe(trip_id)

    def _still_has_access() -> bool:
        if user.get("is_sample_workspace") is True:
            actor_email = str(user.get("actor_email") or "")
            if not is_sample_actor_authorized(cfg, actor_email):
                return False
            role: str | None = str(user.get("role") or "")
        else:
            role = cfg.role_for_email(user["email"])
        return bool(role and db.user_can_access_trip(trip_id, email=user["email"], role=role))

    async def _stream() -> AsyncIterator[str]:
        try:
            yield sse_event(
                "connected",
                {"trip_id": trip_id, "active_turn": agent_runner.active_turn_info(trip_id)},
            )
            while True:
                if await request.is_disconnected():
                    break
                # Periodically re-verify allowlist & trip access without touching idle timer
                if not await asyncio.to_thread(_still_has_access):
                    yield sse_event("access_revoked", {"reason": "Access removed"})
                    break
                try:
                    etype, payload = await asyncio.wait_for(queue.get(), timeout=25.0)
                    yield sse_event(etype, payload)
                except TimeoutError:
                    # Passive keepalive comment: intentionally does NOT touch last-active
                    yield ": keepalive\n\n"
        finally:
            event_hub.unsubscribe(trip_id, queue)

    return StreamingResponse(
        _stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ── Legs (Multi-City Stops) ──────────────────────────────────────────────


@router.post("/api/trips/{trip_id}/legs")
def create_leg(
    request: Request,
    trip_id: str,
    body: LegInput,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, admin)
    if body.timezone.strip() and not validate_tz(body.timezone):
        raise HTTPException(status_code=400, detail=f"Invalid IANA timezone: {body.timezone!r}")
    leg = db.create_leg(trip_id, **body.model_dump())
    bundle = schedule_bundle(db, trip_id)
    event_hub.publish(trip_id, "schedule_updated", bundle)
    return {"leg": leg, **bundle}


@router.patch("/api/trips/{trip_id}/legs/{leg_id}")
def update_leg(
    request: Request,
    trip_id: str,
    leg_id: str,
    body: LegUpdateRequest,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, admin)
    if body.timezone is not None and body.timezone.strip() and not validate_tz(body.timezone):
        raise HTTPException(status_code=400, detail=f"Invalid IANA timezone: {body.timezone!r}")
    leg = db.update_leg(trip_id, leg_id, **body.model_dump(exclude_none=True))
    if not leg:
        raise HTTPException(status_code=404, detail="Leg not found.")
    bundle = schedule_bundle(db, trip_id)
    event_hub.publish(trip_id, "schedule_updated", bundle)
    return {"leg": leg, **bundle}


@router.delete("/api/trips/{trip_id}/legs/{leg_id}")
def delete_leg(
    request: Request,
    trip_id: str,
    leg_id: str,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, admin)
    if not db.delete_leg(trip_id, leg_id):
        raise HTTPException(status_code=404, detail="Leg not found.")
    bundle = schedule_bundle(db, trip_id)
    event_hub.publish(trip_id, "schedule_updated", bundle)
    return {"ok": True, **bundle}


@router.post("/api/trips/{trip_id}/legs/reorder")
def reorder_legs(
    request: Request,
    trip_id: str,
    body: LegReorderRequest,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, admin)
    db.reorder_legs(trip_id, body.leg_ids)
    bundle = schedule_bundle(db, trip_id)
    event_hub.publish(trip_id, "schedule_updated", bundle)
    return bundle


@router.post("/api/trips/{trip_id}/legs/shift-dates")
def shift_leg_dates(
    request: Request,
    trip_id: str,
    body: ShiftDatesRequest,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, admin)
    legs = db.list_legs(trip_id)
    if not legs:
        raise HTTPException(status_code=400, detail="Add at least one trip stop first.")

    old_first_start: date | None = None
    for leg in legs:
        raw_old = (leg.get("start_date") or "").strip()
        if len(raw_old) == 10:
            try:
                old_first_start = date.fromisoformat(raw_old)
                break
            except ValueError:
                continue

    new_first_start: date | None = None
    raw_new = (body.start_date or "").strip()
    if len(raw_new) == 10:
        try:
            new_first_start = date.fromisoformat(raw_new)
        except ValueError:
            new_first_start = None
    if new_first_start is None:
        raise HTTPException(status_code=400, detail="Valid YYYY-MM-DD start_date required.")

    dated = compute_dated_legs(legs, raw_new)
    for leg in dated:
        db.update_leg(trip_id, leg["id"], start_date=leg["start_date"], end_date=leg["end_date"])

    shifted_items_count = 0
    if body.shift_schedule_items and old_first_start is not None:
        delta_days = (new_first_start - old_first_start).days
        if delta_days != 0:
            shifted_items_count = db.shift_schedule_item_dates(trip_id, delta_days)

    bundle = schedule_bundle(db, trip_id)
    event_hub.publish(trip_id, "schedule_updated", bundle)
    return {"shifted_items_count": shifted_items_count, **bundle}
