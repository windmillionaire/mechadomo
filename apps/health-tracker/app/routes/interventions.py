"""Regimen-linked medication and supplement trial routes."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app.routes.deps import get_current_user, get_db, user_tz
from app.routes.schemas import (
    InterventionCreateRequest,
    InterventionGraduateRequest,
    InterventionUpdateRequest,
)
from toolbox_core.tz import today_in_tz, today_iso_in_tz

router = APIRouter()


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
