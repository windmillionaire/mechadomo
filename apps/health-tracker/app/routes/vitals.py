"""Vitals CRUD routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.routes.deps import (
    fire_push_daily_summary,
    fire_push_mark_done,
    get_current_user,
    get_db,
    get_push,
    user_tz,
)
from app.routes.schemas import VitalCreateRequest, VitalUpdateRequest
from toolbox_core.sample_workspace import is_sample_user
from toolbox_core.tz import today_iso_in_tz

router = APIRouter(prefix="/api/vitals")


@router.get("")
def list_vitals(
    request: Request,
    start_date: str | None = None,
    end_date: str | None = None,
    vital_type: str | None = None,
    limit: int = Query(default=200, ge=1, le=1000),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return {
        "vitals": get_db(request).list_vitals(
            user["id"], start_date=start_date, end_date=end_date, vital_type=vital_type, limit=limit
        )
    }


@router.post("")
def create_vital(
    request: Request, req: VitalCreateRequest, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    if req.vital_type == "bp" and (req.systolic is None or req.diastolic is None):
        raise HTTPException(
            status_code=400,
            detail="Blood pressure readings require both systolic and diastolic values.",
        )
    db = get_db(request)
    push = get_push(request)
    tz = user_tz(request, db, user["id"])
    today_s = today_iso_in_tz(tz)
    if req.vital_type == "checkin":
        ld = (req.local_date or today_s)[:10]
        rec = req.recorded_at or f"{ld}T12:00"
        row = db.upsert_daily_checkin(
            user["id"],
            local_date=ld,
            recorded_at=rec,
            energy=req.energy,
            mood=req.mood,
            stress=req.stress,
            notes=req.notes,
        )
        if req.energy is not None:
            chk_thr = db.get_checkin_thread(user["id"], ld)
            if chk_thr:
                db.mark_checkin_thread_completed(user["id"], chk_thr["id"])
            if not is_sample_user(user):
                fire_push_mark_done(push, user["id"], "evening", ld)
        if not is_sample_user(user):
            fire_push_daily_summary(db, push, user["id"], tz)
        return row
    data = req.model_dump()
    if not data.get("local_date"):
        data["local_date"] = today_s
    row = db.create_vital(user["id"], data)
    if (
        not is_sample_user(user)
        and req.vital_type in {"bp", "weight"}
        and (req.time_of_day == "am" or str(row.get("recorded_at") or "")[11:13] < "12")
    ):
        fire_push_mark_done(push, user["id"], "morning", str(row["local_date"])[:10])
    if not is_sample_user(user):
        fire_push_daily_summary(db, push, user["id"], tz)
    return row


@router.patch("/{vital_id}")
def update_vital(
    request: Request, vital_id: str, req: VitalUpdateRequest, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    db = get_db(request)
    existing = db.get_vital(user["id"], vital_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Vital not found.")
    updates = req.model_dump(exclude_unset=True)
    if existing.get("vital_type") == "bp":
        next_sys = updates["systolic"] if "systolic" in updates else existing.get("systolic")
        next_dia = updates["diastolic"] if "diastolic" in updates else existing.get("diastolic")
        if next_sys is None or next_dia is None:
            raise HTTPException(
                status_code=400,
                detail="Blood pressure readings require both systolic and diastolic values.",
            )
    updated = db.update_vital(user["id"], vital_id, updates)
    if not updated:
        raise HTTPException(status_code=404, detail="Vital not found.")
    fire_push_daily_summary(db, get_push(request), user["id"], user_tz(request, db, user["id"]))
    return updated


@router.delete("/{vital_id}")
def delete_vital(
    request: Request, vital_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, bool]:
    db = get_db(request)
    if not db.delete_vital(user["id"], vital_id):
        raise HTTPException(status_code=404, detail="Vital not found.")
    fire_push_daily_summary(db, get_push(request), user["id"], user_tz(request, db, user["id"]))
    return {"ok": True}
