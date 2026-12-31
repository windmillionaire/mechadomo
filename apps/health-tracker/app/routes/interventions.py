"""Interventions, habits, experiments, check-ins, and saved protocols routes."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app.analytics import compute_dashboard
from app.extractor import MedExtractionError
from app.routes.deps import (
    RAW_IMAGE_CONSENT_DETAIL,
    check_usage_limits,
    get_current_user,
    get_db,
    get_extractor_method,
    get_settings,
    read_extract_request,
    user_tz,
)
from app.routes.schemas import (
    InterventionCheckinRequest,
    InterventionCreateRequest,
    InterventionGraduateRequest,
    InterventionUpdateRequest,
    ProtocolCreateRequest,
    ProtocolUpdateRequest,
)
from toolbox_core.gemini_extract import ExtractionError
from toolbox_core.tz import today_in_tz, today_iso_in_tz

router = APIRouter()


# ── Interventions & Playbook ──────────────────────────────────────────────────


@router.get("/api/interventions")
def list_interventions(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    profile = db.get_profile(uid)
    tz = user_tz(request, db, uid, profile)
    dash = compute_dashboard(
        profile=profile,
        entries=db.list_entries(uid, limit=1500),
        vitals=db.list_vitals(uid, limit=2000),
        meds=db.list_meds(uid),
        med_events=db.list_med_events(uid, limit=1500),
        labs=db.list_labs(uid, limit=100),
        interventions=db.list_interventions(uid),
        checkins=db.list_intervention_checkins(uid),
        days=90,
        today=today_in_tz(tz),
    )
    return {
        "interventions": dash["interventions"],
        "regression_alerts": dash["regression_alerts"],
    }


@router.post("/api/interventions")
def create_intervention(
    request: Request,
    req: InterventionCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    data = req.model_dump()
    start_s = data.get("start_date") or today_iso_in_tz(user_tz(request, db, user["id"]))
    data["start_date"] = start_s
    if not data.get("planned_end_date") and data.get("status") in {"testing", "idea"}:
        data["planned_end_date"] = (
            date.fromisoformat(start_s) + timedelta(days=int(data.get("duration_days") or 14))
        ).isoformat()
    return db.create_intervention(user["id"], data)


@router.post("/api/interventions/extract")
async def extract_intervention_from_input(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    file_bytes, mime_type, filename, text, allow_raw_image = await read_extract_request(
        request, "Paste doctor advice, a screenshot, or a habit idea first."
    )
    if file_bytes and not allow_raw_image:
        raise HTTPException(status_code=400, detail=RAW_IMAGE_CONSENT_DETAIL)
    db = get_db(request)
    cfg = get_settings(request)
    await asyncio.to_thread(check_usage_limits, db, cfg, user, "api_key")
    try:
        res = await asyncio.to_thread(
            get_extractor_method(request, "extract_intervention"),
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
            workflow="intervention_extract",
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


@router.patch("/api/interventions/{intervention_id}")
def update_intervention(
    request: Request,
    intervention_id: str,
    req: InterventionUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    tz = user_tz(request, db, user["id"])
    ref_today = today_in_tz(tz)
    updates = req.model_dump(exclude_none=True)
    dur = updates.pop("duration_days", None)
    if dur is not None and "planned_end_date" not in updates:
        existing = db.get_intervention(user["id"], intervention_id)
        if not existing:
            raise HTTPException(status_code=404, detail="Intervention not found.")
        base_start = str(updates.get("start_date") or existing.get("start_date") or ref_today.isoformat())[:10]
        try:
            updates["planned_end_date"] = (date.fromisoformat(base_start) + timedelta(days=int(dur))).isoformat()
        except ValueError:
            updates["planned_end_date"] = (ref_today + timedelta(days=int(dur))).isoformat()
    updated = db.update_intervention(
        user["id"],
        intervention_id,
        updates,
        today_date=ref_today,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Intervention not found.")
    return updated


@router.delete("/api/interventions/{intervention_id}")
def delete_intervention(
    request: Request, intervention_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, bool]:
    if not get_db(request).delete_intervention(user["id"], intervention_id):
        raise HTTPException(status_code=404, detail="Intervention not found.")
    return {"ok": True}


@router.post("/api/interventions/{intervention_id}/checkin")
def checkin_intervention(
    request: Request,
    intervention_id: str,
    req: InterventionCheckinRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    ld = (req.local_date or today_iso_in_tz(user_tz(request, db, user["id"])))[:10]
    if req.status == "clear":
        db.delete_intervention_checkin(user["id"], intervention_id, ld)
        return {"ok": True, "cleared": True}
    try:
        row = db.upsert_intervention_checkin(
            user["id"],
            intervention_id,
            local_date=ld,
            status=req.status if req.status in {"done", "missed", "partial"} else "done",
            source="manual",
            notes=req.notes,
        )
        return {"ok": True, "checkin": row}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Intervention not found.") from exc


@router.post("/api/interventions/{intervention_id}/graduate")
def graduate_intervention(
    request: Request,
    intervention_id: str,
    req: InterventionGraduateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    existing = db.get_intervention(user["id"], intervention_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Intervention not found.")
    updates: dict[str, Any] = {"status": "playbook"}
    if req.proven_effect_summary.strip():
        updates["proven_effect_summary"] = req.proven_effect_summary.strip()
    if req.outcome_notes.strip():
        updates["outcome_notes"] = req.outcome_notes.strip()
    updated = db.update_intervention(user["id"], intervention_id, updates)
    return {"ok": True, "intervention": updated}


# ── Saved Protocols & Reference Guides ────────────────────────────────────────


@router.get("/api/protocols")
def list_protocols(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {"protocols": get_db(request).list_protocols(user["id"])}


@router.post("/api/protocols")
def create_protocol(
    request: Request, req: ProtocolCreateRequest, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    return get_db(request).create_protocol(user["id"], req.model_dump())


@router.post("/api/protocols/extract")
async def extract_protocol_from_input(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    file_bytes, mime_type, filename, text, allow_raw_image = await read_extract_request(
        request, "Attach/paste a discharge sheet, handout photo, or guide text first."
    )
    if file_bytes and not allow_raw_image:
        raise HTTPException(status_code=400, detail=RAW_IMAGE_CONSENT_DETAIL)
    db = get_db(request)
    cfg = get_settings(request)
    await asyncio.to_thread(check_usage_limits, db, cfg, user, "api_key")
    try:
        res = await asyncio.to_thread(
            get_extractor_method(request, "extract_protocol"),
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
            workflow="protocol_extract",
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


@router.patch("/api/protocols/{protocol_id}")
def update_protocol(
    request: Request,
    protocol_id: str,
    req: ProtocolUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    updated = get_db(request).update_protocol(user["id"], protocol_id, req.model_dump(exclude_none=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Protocol not found.")
    return updated


@router.delete("/api/protocols/{protocol_id}")
def delete_protocol(
    request: Request, protocol_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, bool]:
    if not get_db(request).delete_protocol(user["id"], protocol_id):
        raise HTTPException(status_code=404, detail="Protocol not found.")
    return {"ok": True}
