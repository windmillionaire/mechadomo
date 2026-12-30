"""User profile and decision templates routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from app.routes.deps import (
    get_current_user,
    get_db,
    user_tz,
)
from app.routes.schemas import ProfilePatchRequest
from app.templates_catalog import DECISION_TEMPLATES
from toolbox_core.tz import validate_tz

router = APIRouter()


@router.patch("/api/profile")
def patch_profile(
    request: Request,
    req: ProfilePatchRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    tz_clean: str | None = None
    if req.timezone is not None:
        raw_tz = req.timezone.strip()
        if raw_tz and not validate_tz(raw_tz):
            raise HTTPException(status_code=400, detail="Invalid IANA timezone name.")
        tz_clean = raw_tz
    updated = db.update_profile(
        user["id"],
        timezone=tz_clean,
        default_mode=req.default_mode,
        notes=req.notes,
    )
    effective_tz = user_tz(request, db, user["id"], updated, user=user)
    return {"profile": {**updated, "effective_timezone": effective_tz}}


@router.get("/api/templates")
def list_templates(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    _ = user
    return {"templates": DECISION_TEMPLATES}
