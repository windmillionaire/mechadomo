"""Custom telemetry trackers, timestamped readings, and zero-LLM daily check-in routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.parsers import now_in_tz
from app.routes.deps import (
    fire_push_daily_summary,
    fire_push_mark_done,
    get_current_user,
    get_db,
    get_push,
    user_tz,
)
from app.routes.schemas import (
    DailyCheckinSkipRequest,
    TrackerCreateRequest,
    TrackerLogCreateRequest,
    TrackerLogUpdateRequest,
    TrackerUpdateRequest,
)
from toolbox_core.sample_workspace import is_sample_user
from toolbox_core.tz import today_iso_in_tz

router = APIRouter()


@router.get("/api/trackers")
def list_trackers(
    request: Request,
    start_date: str | None = None,
    end_date: str | None = None,
    tracker_id: str | None = None,
    limit: int = Query(default=400, ge=1, le=2000),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    return {
        "trackers": db.list_trackers(uid),
        "recent_logs": db.list_tracker_logs(
            uid,
            start_date=start_date,
            end_date=end_date,
            tracker_id=tracker_id,
            limit=limit,
        ),
    }


@router.post("/api/trackers")
def create_tracker(
    request: Request,
    req: TrackerCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    data = req.model_dump()
    if data.get("prompt_in_checkin") is None:
        data["prompt_in_checkin"] = str(data.get("cadence") or "daily").lower() != "as_needed"
    try:
        created = db.create_tracker(user["id"], data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not is_sample_user(user):
        fire_push_daily_summary(db, get_push(request), user["id"], user_tz(request, db, user["id"]))
    return created


@router.patch("/api/trackers/{tracker_id}")
def update_tracker(
    request: Request,
    tracker_id: str,
    req: TrackerUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    updated = db.update_tracker(user["id"], tracker_id, req.model_dump(exclude_none=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Tracker not found.")
    if not is_sample_user(user):
        fire_push_daily_summary(db, get_push(request), user["id"], user_tz(request, db, user["id"]))
    return updated


@router.delete("/api/trackers/{tracker_id}")
def delete_tracker(
    request: Request,
    tracker_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    db = get_db(request)
    if not db.delete_tracker(user["id"], tracker_id):
        raise HTTPException(status_code=404, detail="Tracker not found.")
    if not is_sample_user(user):
        fire_push_daily_summary(db, get_push(request), user["id"], user_tz(request, db, user["id"]))
    return {"ok": True}


@router.post("/api/trackers/{tracker_id}/logs")
def create_tracker_log(
    request: Request,
    tracker_id: str,
    req: TrackerLogCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    tz = user_tz(request, db, user["id"])
    now_local = now_in_tz(tz)
    ld = (req.local_date or now_local.date().isoformat())[:10]
    occ = req.occurred_at or f"{ld}T{now_local.strftime('%H:%M')}"
    try:
        created = db.create_tracker_log(
            user["id"],
            tracker_id,
            {
                "value_num": req.value_num,
                "local_date": ld,
                "occurred_at": occ,
                "note": req.note,
                "source": req.source or "tap",
            },
            replace_daily=bool(req.replace_daily),
        )
    except ValueError as exc:
        status = 404 if "not found" in str(exc).lower() else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    if not is_sample_user(user):
        fire_push_daily_summary(db, get_push(request), user["id"], tz)
    return created


@router.patch("/api/tracker-logs/{log_id}")
def update_tracker_log(
    request: Request,
    log_id: str,
    req: TrackerLogUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    updated = db.update_tracker_log(user["id"], log_id, req.model_dump(exclude_none=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Tracker reading not found.")
    if not is_sample_user(user):
        fire_push_daily_summary(db, get_push(request), user["id"], user_tz(request, db, user["id"]))
    return updated


@router.delete("/api/tracker-logs/{log_id}")
def delete_tracker_log(
    request: Request,
    log_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    db = get_db(request)
    if not db.delete_tracker_log(user["id"], log_id):
        raise HTTPException(status_code=404, detail="Tracker reading not found.")
    if not is_sample_user(user):
        fire_push_daily_summary(db, get_push(request), user["id"], user_tz(request, db, user["id"]))
    return {"ok": True}


@router.post("/api/daily-checkin/complete")
def complete_daily_checkin_direct(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    tz = user_tz(request, db, uid)
    today_str = today_iso_in_tz(tz)
    rec = db.mark_daily_checkin_completed(uid, today_str)
    th = db.get_checkin_thread(uid, today_str)
    if th:
        db.mark_checkin_thread_completed(uid, th["id"])
    if not is_sample_user(user):
        fire_push_mark_done(get_push(request), uid, "evening", today_str)
    return {"ok": True, "date": today_str, "checkin": rec}


@router.post("/api/daily-checkin/skip")
def skip_daily_checkin_item(
    request: Request,
    req: DailyCheckinSkipRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    tz = user_tz(request, db, uid)
    ld = (req.local_date or today_iso_in_tz(tz))[:10]
    rec = db.set_daily_checkin_skipped(uid, ld, req.key, skipped=bool(req.skipped))
    if not is_sample_user(user):
        fire_push_daily_summary(db, get_push(request), uid, tz)
    return {"ok": True, "date": ld, "checkin": rec}
