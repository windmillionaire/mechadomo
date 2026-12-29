"""Auth alias, user profile, and decision templates routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from app.routes.deps import (
    build_authed_payload,
    get_current_user,
    get_db,
    get_settings,
    get_signer,
    public_config_payload,
    touch_app_activity,
    user_tz,
)
from app.routes.schemas import ProfilePatchRequest
from app.templates_catalog import DECISION_TEMPLATES
from toolbox_core.auth import is_dev_bypass_allowed
from toolbox_core.tz import validate_tz

router = APIRouter()


@router.get("/api/public-config")
def public_config(request: Request) -> dict[str, Any]:
    return public_config_payload(get_settings(request), request=request)


@router.post("/api/auth/dev-login")
def auth_dev_login(request: Request) -> JSONResponse:
    cfg = get_settings(request)
    db = get_db(request)
    signer = get_signer(request)
    if not is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request):
        raise HTTPException(status_code=403, detail="Local dev sign-in is disabled.")
    email = cfg.dev_bypass_email
    role = cfg.role_for_email(email) or "admin"
    user = db.upsert_user(email, "Local Dev", "", role)
    touch_app_activity(cfg)
    resp = JSONResponse(build_authed_payload(cfg, db, request, user))
    token = signer.sign_session(user["id"], user["email"], user["role"], name=user["name"])
    signer.set_session_cookie(resp, token, secure=cfg.secure_cookies)
    return resp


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
    effective_tz = user_tz(request, db, user["id"], updated)
    return {"profile": {**updated, "effective_timezone": effective_tz}}


@router.get("/api/templates")
def list_templates(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    _ = user
    return {"templates": DECISION_TEMPLATES}
