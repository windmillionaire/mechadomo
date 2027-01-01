"""Schedule items, ideas pool, day proposals, and offline /plan API routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from app.exports import build_offline_plan_payload, build_user_export_payload
from app.routes.deps import (
    get_current_user,
    get_db,
    get_event_hub,
    require_trip,
    schedule_bundle,
)
from app.routes.schemas import (
    ApplyProposalRequest,
    ApprovalToggleRequest,
    CommentCreateRequest,
    ScheduleItemCreateRequest,
    ScheduleItemUpdateRequest,
    ScheduleReorderRequest,
)
from app.templates import _clean_url

router = APIRouter()


@router.post("/api/trips/{trip_id}/schedule/items")
def create_schedule_item(
    request: Request,
    trip_id: str,
    body: ScheduleItemCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, user)
    # If promoting an option that is already sitting unscheduled in Ideas Pool, update in place
    existing_pool_match: dict[str, Any] | None = None
    if body.source_artifact_id and body.source_option_id and (body.day_date or body.day_index is not None):
        for candidate in db.list_schedule_items(trip_id):
            if (
                candidate.get("source_artifact_id") == body.source_artifact_id
                and candidate.get("source_option_id") == body.source_option_id
                and not candidate.get("day_date")
                and candidate.get("day_index") is None
            ):
                existing_pool_match = candidate
                break

    item_fields = body.model_dump()
    item_fields["booking_url"] = _clean_url(item_fields.get("booking_url"))

    if existing_pool_match:
        update_fields = {
            k: v for k, v in item_fields.items() if k not in {"source_artifact_id", "source_option_id"}
        }
        item = db.update_schedule_item(
            trip_id,
            existing_pool_match["id"],
            **update_fields,
        )
        assert item is not None
    else:
        item = db.create_schedule_item(
            trip_id=trip_id,
            created_by_email=user["email"],
            created_by_name=user["name"],
            **item_fields,
        )
    bundle = schedule_bundle(db, trip_id)
    event_hub.publish(trip_id, "schedule_updated", bundle)
    return {"item": item, **bundle}


@router.patch("/api/trips/{trip_id}/schedule/items/{item_id}")
def update_schedule_item(
    request: Request,
    trip_id: str,
    item_id: str,
    body: ScheduleItemUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, user)
    existing = db.get_schedule_item(trip_id, item_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Schedule item not found.")
    if user["role"] != "admin" and existing.get("created_by_email") != user["email"]:
        raise HTTPException(status_code=403, detail="Only the admin or item creator can edit this item.")
    fields = body.model_dump(exclude_none=True, exclude={"clear_day"})
    if "booking_url" in fields:
        fields["booking_url"] = _clean_url(fields["booking_url"])
    if body.clear_day:
        fields["day_date"] = ""
        fields["day_index"] = None
    updated = db.update_schedule_item(trip_id, item_id, **fields)
    if not updated:
        raise HTTPException(status_code=404, detail="Schedule item not found.")
    bundle = schedule_bundle(db, trip_id)
    event_hub.publish(trip_id, "schedule_updated", bundle)
    return {"item": updated, **bundle}


@router.delete("/api/trips/{trip_id}/schedule/items/{item_id}")
def delete_schedule_item(
    request: Request,
    trip_id: str,
    item_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, user)
    existing = db.get_schedule_item(trip_id, item_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Schedule item not found.")
    if user["role"] != "admin" and existing.get("created_by_email") != user["email"]:
        raise HTTPException(status_code=403, detail="Only the admin or item creator can remove this item.")
    db.delete_schedule_item(trip_id, item_id)
    bundle = schedule_bundle(db, trip_id)
    event_hub.publish(trip_id, "schedule_updated", bundle)
    return {"ok": True, **bundle}


@router.post("/api/trips/{trip_id}/schedule/reorder")
def reorder_schedule_items_route(
    request: Request,
    trip_id: str,
    body: ScheduleReorderRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, user)
    db.reorder_schedule_items(trip_id, body.item_ids)
    bundle = schedule_bundle(db, trip_id)
    event_hub.publish(trip_id, "schedule_updated", bundle)
    return bundle


@router.post("/api/trips/{trip_id}/schedule/items/{item_id}/comments")
def add_schedule_comment(
    request: Request,
    trip_id: str,
    item_id: str,
    body: CommentCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, user)
    if not db.get_schedule_item(trip_id, item_id):
        raise HTTPException(status_code=404, detail="Schedule item not found.")
    text = body.body.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Comment cannot be empty.")
    comment = db.add_schedule_comment(
        item_id=item_id,
        user_email=user["email"],
        user_name=user["name"],
        body=text[:1500],
    )
    bundle = schedule_bundle(db, trip_id)
    event_hub.publish(trip_id, "schedule_updated", bundle)
    return {"comment": comment, **bundle}


@router.delete("/api/trips/{trip_id}/schedule/items/{item_id}/comments/{comment_id}")
def delete_schedule_comment(
    request: Request,
    trip_id: str,
    item_id: str,
    comment_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, user)
    if not db.get_schedule_item(trip_id, item_id):
        raise HTTPException(status_code=404, detail="Schedule item not found.")
    ok = db.delete_schedule_comment(
        item_id=item_id,
        comment_id=comment_id,
        requester_email=user["email"],
        requester_role=user["role"],
    )
    if not ok:
        raise HTTPException(status_code=404, detail="Comment not found or not permitted.")
    bundle = schedule_bundle(db, trip_id)
    event_hub.publish(trip_id, "schedule_updated", bundle)
    return {"ok": True, **bundle}


@router.post("/api/trips/{trip_id}/schedule/items/{item_id}/approvals/toggle")
def toggle_schedule_approval(
    request: Request,
    trip_id: str,
    item_id: str,
    body: ApprovalToggleRequest | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, user)
    if not db.get_schedule_item(trip_id, item_id):
        raise HTTPException(status_code=404, detail="Schedule item not found.")
    active_vote, approvals = db.toggle_schedule_approval(
        item_id=item_id,
        user_email=user["email"],
        user_name=user["name"],
        vote=(body.vote if body else "yes"),
    )
    bundle = schedule_bundle(db, trip_id)
    event_hub.publish(trip_id, "schedule_updated", bundle)
    return {"approved": bool(active_vote), "vote": active_vote, "approvals": approvals, **bundle}


@router.post("/api/trips/{trip_id}/schedule/apply-proposal")
def apply_day_plan_proposal(
    request: Request,
    trip_id: str,
    body: ApplyProposalRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, user)
    art = db.get_artifact(trip_id, body.artifact_id)
    if not art or art["template_type"] != "day_plan_proposal":
        raise HTTPException(status_code=404, detail="Day plan proposal artifact not found.")

    legs = db.list_legs(trip_id)
    legs_by_name = {leg["name"].strip().lower(): leg["id"] for leg in legs}
    days_data = (art.get("data") or {}).get("days") or []
    created_count = 0
    updated_count = 0
    skipped_count = 0

    for day in days_data:
        if body.day_id and day.get("id") != body.day_id:
            continue
        day_date = str(day.get("day_date") or "").strip()
        day_index = day.get("day_index")
        norm_day_index = int(day_index) if day_index is not None else None
        leg_id = legs_by_name.get(str(day.get("leg_name") or "").strip().lower(), "")
        if body.replace_unbooked:
            db.clear_unbooked_day_items(
                trip_id,
                day_date=day_date,
                day_index=norm_day_index,
                created_by_email=None if user["role"] == "admin" else user["email"],
            )
        for blk in day.get("blocks") or []:
            blk_id = str(blk.get("id") or "").strip()
            item_fields: dict[str, Any] = {
                "leg_id": leg_id,
                "day_date": day_date,
                "day_index": norm_day_index,
                "time_slot": str(blk.get("time_slot") or "anytime"),
                "start_time": str(blk.get("start_time") or ""),
                "title": str(blk.get("title") or "Activity"),
                "category": str(blk.get("category") or "sight"),
                "location_name": str(blk.get("location_name") or ""),
                "address": str(blk.get("address") or ""),
                "local_address": str(blk.get("local_address") or ""),
                "lat": blk.get("lat"),
                "lng": blk.get("lng"),
                "notes": str(blk.get("notes") or ""),
                "booking_status": "to_book" if blk.get("reservation_needed") else "idea",
                "booking_url": _clean_url(blk.get("booking_url")),
                "estimated_cost": blk.get("estimated_cost"),
                "currency": str(blk.get("currency") or "USD"),
            }
            existing = (
                db.find_schedule_item_by_source(
                    trip_id,
                    source_artifact_id=art["id"],
                    source_option_id=blk_id,
                )
                if blk_id
                else None
            )
            if existing:
                can_edit = user["role"] == "admin" or existing.get("created_by_email") == user["email"]
                if existing.get("booking_status") == "booked" or not can_edit:
                    skipped_count += 1
                    continue
                update_fields = dict(item_fields)
                if (
                    existing.get("time_slot") != item_fields["time_slot"]
                    or existing.get("start_time") != item_fields["start_time"]
                ):
                    update_fields["position"] = db._default_schedule_position(
                        item_fields["time_slot"], item_fields["start_time"]
                    )
                db.update_schedule_item(trip_id, existing["id"], **update_fields)
                updated_count += 1
            else:
                db.create_schedule_item(
                    trip_id=trip_id,
                    source_artifact_id=art["id"],
                    source_option_id=blk_id,
                    created_by_email=user["email"],
                    created_by_name=user["name"],
                    **item_fields,
                )
                created_count += 1

    bundle = schedule_bundle(db, trip_id)
    event_hub.publish(trip_id, "schedule_updated", bundle)
    return {
        "added_count": created_count,
        "updated_count": updated_count,
        "skipped_count": skipped_count,
        **bundle,
    }


@router.get("/api/plan/index")
def offline_plan_index(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    trips = db.list_trips_for_user(email=user["email"], role=user["role"])
    return {
        "user": {"email": user["email"], "name": user["name"], "role": user["role"]},
        "trips": [
            {
                "id": t["id"],
                "title": t["title"],
                "description": t["description"],
                "current_stage": t["current_stage"],
                "updated_at": t["updated_at"],
                "legs_preview": t.get("legs_preview", []),
                "decision_counts": t.get("decision_counts", {}),
            }
            for t in trips
        ],
    }


@router.get("/api/trips/{trip_id}/plan")
def get_offline_plan(
    request: Request,
    trip_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    require_trip(request, trip_id, user)
    plan = build_offline_plan_payload(db, trip_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Trip not found.")
    return plan


@router.get("/api/export")
def export_user_trips(
    request: Request,
    fmt: str = Query(default="json", alias="format"),
    user: dict[str, Any] = Depends(get_current_user),
) -> JSONResponse:
    if (fmt or "json").strip().lower() != "json":
        raise HTTPException(status_code=400, detail="Only format=json is supported.")
    db = get_db(request)
    payload = build_user_export_payload(db, user)
    return JSONResponse(
        content=payload,
        headers={
            "Content-Disposition": 'attachment; filename="travel-export.json"',
            "Cache-Control": "no-store",
        },
    )
