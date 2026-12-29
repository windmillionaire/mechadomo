"""Public config, profile, routine presets, and JSON export routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from app.routes.deps import active_preset, get_current_user, get_runtime, public_config_payload
from app.routes.schemas import PresetCreateRequest, PresetPatchRequest, ProfilePatchRequest
from toolbox_core.tz import validate_tz

router = APIRouter()


@router.get("/api/public-config")
def public_config(request: Request) -> dict[str, Any]:
    rt = get_runtime(request)
    return public_config_payload(rt.cfg, request=request)


@router.get("/api/profile")
def get_profile(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    prof = db.get_profile(user["id"])
    active, presets = active_preset(db, user["id"], prof)
    return {"profile": prof, "active_preset": active, "presets": presets}


@router.patch("/api/profile")
def patch_profile(
    req: ProfilePatchRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    updates = req.model_dump(exclude_none=True)
    if "timezone" in updates and updates["timezone"]:
        if not validate_tz(updates["timezone"]):
            raise HTTPException(status_code=400, detail="Invalid IANA timezone.")
    prof = db.update_profile(user["id"], updates)
    active, presets = active_preset(db, user["id"], prof)
    return {"profile": prof, "active_preset": active, "presets": presets}


@router.get("/api/presets")
def list_presets(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    return {"presets": db.list_presets(user["id"])}


@router.post("/api/presets")
def create_preset(
    req: PresetCreateRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    preset = db.create_preset(
        user["id"],
        name=req.name,
        kind=req.kind,
        weekday_mins=req.weekday_mins,
        anchors=req.anchors,
        buffer_pct=req.buffer_pct,
        activate=req.activate,
    )
    return {"preset": preset, "presets": db.list_presets(user["id"]), "profile": db.get_profile(user["id"])}


@router.patch("/api/presets/{preset_id}")
def patch_preset(
    preset_id: str,
    req: PresetPatchRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    preset = db.update_preset(user["id"], preset_id, req.model_dump(exclude_none=True))
    if not preset:
        raise HTTPException(status_code=404, detail="Routine preset not found.")
    return {"preset": preset, "presets": db.list_presets(user["id"])}


@router.post("/api/presets/{preset_id}/activate")
def activate_preset(
    preset_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    preset = db.activate_preset(user["id"], preset_id)
    if not preset:
        raise HTTPException(status_code=404, detail="Routine preset not found.")
    return {"preset": preset, "profile": db.get_profile(user["id"])}


@router.delete("/api/presets/{preset_id}")
def delete_preset(
    preset_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    ok = db.delete_preset(user["id"], preset_id)
    if not ok:
        raise HTTPException(status_code=400, detail="Cannot delete the last remaining routine preset.")
    return {"ok": True, "presets": db.list_presets(user["id"]), "profile": db.get_profile(user["id"])}


@router.get("/api/export")
def export_data(
    request: Request,
    format: str = Query(default="json"),
    user: dict[str, Any] = Depends(get_current_user),
) -> JSONResponse:
    if format != "json":
        raise HTTPException(status_code=400, detail="Only format=json is supported.")
    db = get_runtime(request).db
    data = db.export_user_data(user["id"])
    return JSONResponse(
        content=data,
        headers={"Content-Disposition": 'attachment; filename="schedule-export.json"'},
    )
