from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.routes.deps import get_current_user, get_runtime, user_tz
from toolbox_core.tz import validate_tz

router = APIRouter()


class ProfilePatchRequest(BaseModel):
    timezone: str | None = None
    med_name: str | None = None
    med_typical_dose: str | None = None
    notes: str | None = None


class FacetsPatchRequest(BaseModel):
    facets: dict[str, Any] = Field(default_factory=dict)
    show_meds: bool | None = None
    continuity: str = "mapped"
    value_maps: dict[str, Any] | None = None


@router.get("/api/profile")
def get_profile(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    rt = get_runtime(request)
    prof = rt.db.get_profile(user["id"])
    return {"profile": {**prof, "effective_timezone": user_tz(rt, request, user["id"], prof, user=user)}}


@router.patch("/api/profile")
def patch_profile(
    request: Request,
    req: ProfilePatchRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    updates = req.model_dump(exclude_none=True)
    if "timezone" in updates:
        raw_tz = str(updates["timezone"]).strip()
        if raw_tz == "" or raw_tz.lower() == "auto":
            updates["timezone"] = ""
        else:
            valid_tz = validate_tz(raw_tz)
            if not valid_tz:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid IANA timezone: {raw_tz!r} (leave blank for Auto).",
                )
            updates["timezone"] = valid_tz
    prof = rt.db.update_profile(user["id"], updates)
    return {"profile": {**prof, "effective_timezone": user_tz(rt, request, user["id"], prof, user=user)}}


@router.get("/api/facets")
def get_facets(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    rt = get_runtime(request)
    return {"facet_config": rt.db.get_facet_config(user["id"])}


@router.patch("/api/facets")
def patch_facets(
    request: Request,
    req: FacetsPatchRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    raw = req.model_dump(exclude_unset=True)
    updates: dict[str, Any] = {}
    if "facets" in raw:
        updates["facets"] = raw["facets"]
    if "show_meds" in raw:
        updates["show_meds"] = raw["show_meds"]
    updated = rt.db.update_facet_config(
        user["id"],
        updates,
        continuity=req.continuity,
        value_maps=req.value_maps,
    )
    return {"facet_config": updated}


@router.post("/api/facets/reset")
def reset_facets(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    rt = get_runtime(request)
    return {"facet_config": rt.db.reset_facet_config(user["id"])}
