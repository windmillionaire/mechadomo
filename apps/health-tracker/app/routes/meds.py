"""Medications, supplements, stack logging, and medication event routes."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.analytics import compute_med_response
from app.extractor import MedExtractionError
from app.routes.deps import (
    RAW_IMAGE_CONSENT_DETAIL,
    check_usage_limits,
    fire_push_daily_summary,
    fire_push_mark_done,
    get_current_user,
    get_db,
    get_extractor,
    get_push,
    get_settings,
    read_extract_request,
    user_tz,
)
from app.routes.schemas import (
    MedCreateRequest,
    MedDoseChangeRequest,
    MedEventCreateRequest,
    MedEventUpdateRequest,
    MedStackLogRequest,
    MedUpdateRequest,
)
from toolbox_core.gemini_extract import ExtractionError
from toolbox_core.sample_workspace import is_sample_user
from toolbox_core.tz import today_in_tz, today_iso_in_tz

router = APIRouter()


@router.get("/api/meds")
def list_meds(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    db = get_db(request)
    return {
        "meds": db.list_meds(user["id"]),
        "recent_events": db.list_med_events(user["id"], limit=500),
        "dose_history": db.list_med_dose_history(user["id"]),
    }


@router.get("/api/meds/{med_id}/response")
def get_med_response(
    request: Request, med_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    med = db.get_med(uid, med_id)
    if not med:
        raise HTTPException(status_code=404, detail="Medication not found.")
    tz = user_tz(request, db, uid, user=user)
    return compute_med_response(
        med=med,
        med_events=db.list_med_events(uid, limit=2000),
        vitals=db.list_vitals(uid, limit=2000),
        entries=db.list_entries(uid, limit=2000),
        labs=db.list_labs(uid, limit=300),
        today=today_in_tz(tz),
    )


@router.post("/api/meds")
def create_med(
    request: Request, req: MedCreateRequest, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    db = get_db(request)
    data = req.model_dump()
    if not data.get("started_on"):
        data["started_on"] = today_iso_in_tz(user_tz(request, db, user["id"]))
    return db.create_med(user["id"], data)


@router.post("/api/meds/extract")
async def extract_med_from_photo(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    file_bytes, mime_type, filename, text, allow_raw_image = await read_extract_request(
        request, "Attach/paste a bottle photo or label text first."
    )
    if file_bytes and not allow_raw_image:
        raise HTTPException(status_code=400, detail=RAW_IMAGE_CONSENT_DETAIL)

    db = get_db(request)
    cfg = get_settings(request)
    extractor = get_extractor(request)
    await asyncio.to_thread(check_usage_limits, db, cfg, user, "api_key")
    try:
        res = await asyncio.to_thread(
            extractor.extract,
            raw_bytes=file_bytes,
            mime_type=mime_type,
            filename=filename,
            snippet_text=text,
        )
    except (MedExtractionError, ExtractionError) as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    if res.get("usage"):
        await asyncio.to_thread(
            db.record_usage,
            user["id"],
            workflow="med_extract",
            model=str(res.get("model") or "gemini-helium"),
            auth_mode="api_key",
            usage=res.get("usage"),
        )
    return {
        "ok": True,
        "extracted": res.get("extracted") or {},
        "model": str(res.get("model") or "gemini-helium"),
        "photo_purged": bool(file_bytes),
    }


@router.patch("/api/meds/{med_id}")
def update_med(
    request: Request, med_id: str, req: MedUpdateRequest, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    db = get_db(request)
    updates = req.model_dump(exclude_none=True)
    dose_eff = str(updates.pop("dose_effective_on", "") or "").strip()[:10]
    existing = db.get_med(user["id"], med_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Medication not found.")
    if dose_eff and "dose" in updates and str(updates["dose"]).strip() != str(existing.get("dose") or "").strip():
        db.record_med_dose_change(
            user["id"],
            med_id,
            dose=str(updates["dose"]).strip(),
            effective_on=dose_eff,
            change_reason=str(updates.get("change_note") or "").strip(),
        )
    updated = db.update_med(user["id"], med_id, updates) if updates else db.get_med(user["id"], med_id)
    if not updated:
        raise HTTPException(status_code=404, detail="Medication not found.")
    return updated


@router.post("/api/meds/{med_id}/dose-change")
def record_med_dose_change(
    request: Request,
    med_id: str,
    req: MedDoseChangeRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    eff_on = (req.effective_on or "").strip()[:10] or today_iso_in_tz(user_tz(request, db, user["id"]))
    result = db.record_med_dose_change(
        user["id"],
        med_id,
        dose=req.dose.strip(),
        effective_on=eff_on,
        change_reason=req.change_reason.strip(),
    )
    if not result:
        raise HTTPException(status_code=404, detail="Medication not found.")
    return {"ok": True, **result}


@router.delete("/api/meds/{med_id}/dose-history/{step_id}")
def delete_med_dose_history_step(
    request: Request,
    med_id: str,
    step_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    result = get_db(request).delete_med_dose_history_step(user["id"], med_id, step_id)
    if not result:
        raise HTTPException(status_code=404, detail="Dose history step not found.")
    return {"ok": True, **result}


@router.delete("/api/meds/{med_id}")
def delete_med(
    request: Request, med_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, bool]:
    if not get_db(request).delete_med(user["id"], med_id):
        raise HTTPException(status_code=404, detail="Medication not found.")
    return {"ok": True}


@router.post("/api/meds/log-stack")
def log_med_stack(
    request: Request, req: MedStackLogRequest, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    db = get_db(request)
    push = get_push(request)
    tz = user_tz(request, db, user["id"])
    ld = req.local_date or today_iso_in_tz(tz)
    taken_at = req.taken_at or f"{ld}T08:00"
    events = db.log_med_stack(
        user["id"],
        schedule_slot=req.schedule_slot,
        schedule_day=req.schedule_day,
        local_date=ld,
        taken_at=taken_at,
    )
    if req.schedule_slot == "morning" and events and not is_sample_user(user):
        fire_push_mark_done(push, user["id"], "morning", ld)
    if not is_sample_user(user):
        fire_push_daily_summary(db, push, user["id"], tz)
    return {"ok": True, "events": events}


@router.get("/api/med-events")
def list_med_events_route(
    request: Request,
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int = Query(default=400, ge=1, le=2000),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return {
        "events": get_db(request).list_med_events(
            user["id"],
            start_date=start_date,
            end_date=end_date,
            limit=limit,
        )
    }


@router.post("/api/med-events")
def create_med_event(
    request: Request, req: MedEventCreateRequest, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    db = get_db(request)
    tz = user_tz(request, db, user["id"])
    data = req.model_dump()
    if not data.get("local_date"):
        data["local_date"] = today_iso_in_tz(tz)
    ev = db.log_med_event(user["id"], data)
    fire_push_daily_summary(db, get_push(request), user["id"], tz)
    return ev


@router.patch("/api/med-events/{event_id}")
def update_med_event(
    request: Request,
    event_id: str,
    req: MedEventUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    updated = db.update_med_event(user["id"], event_id, req.model_dump(exclude_none=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Med event not found.")
    fire_push_daily_summary(db, get_push(request), user["id"], user_tz(request, db, user["id"]))
    return updated


@router.delete("/api/med-events/{event_id}")
def delete_med_event(
    request: Request, event_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, bool]:
    db = get_db(request)
    if not db.delete_med_event(user["id"], event_id):
        raise HTTPException(status_code=404, detail="Med event not found.")
    fire_push_daily_summary(db, get_push(request), user["id"], user_tz(request, db, user["id"]))
    return {"ok": True}
