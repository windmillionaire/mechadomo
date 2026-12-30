"""Authentication and public configuration routes for Health Tracker."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response

from app.routes.deps import (
    get_db,
    get_settings,
    get_signer,
    public_config_payload,
    set_session_cookie,
    touch_app_activity,
)
from app.routes.schemas import DevLoginRequest, GoogleAuthRequest
from toolbox_core.auth import AuthError, is_dev_bypass_allowed, verify_google_id_token

router = APIRouter()


@router.get("/api/public-config")
def public_config(request: Request) -> dict[str, Any]:
    cfg = get_settings(request)
    payload = public_config_payload(cfg)
    dev_bypass = is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request)
    payload["dev_bypass_enabled"] = dev_bypass
    payload["dev_bypass_active"] = dev_bypass
    return payload


@router.post("/api/auth/google")
def auth_google(request: Request, req: GoogleAuthRequest, response: Response) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    signer = get_signer(request)
    try:
        info = verify_google_id_token(req.credential, cfg.google_oauth_client_id)
        role = cfg.role_for_email(info["email"])
        if not role:
            raise AuthError("This Google account is not on the allowlist.")
    except AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    user = db.upsert_user(
        email=info["email"],
        name=info["name"],
        picture=info["picture"],
        role=role,
    )
    token = signer.sign_session(user["id"], user["email"], user["role"])
    set_session_cookie(response, token, cfg)
    touch_app_activity(cfg)
    return {"ok": True, "user": user}


@router.post("/api/auth/dev-login")
def auth_dev_login(request: Request, req: DevLoginRequest, response: Response) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    signer = get_signer(request)
    if not is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request):
        raise HTTPException(status_code=403, detail="Dev bypass login is disabled.")
    email = (req.email or cfg.dev_bypass_email).strip().lower()
    role = cfg.role_for_email(email) or "admin"
    user = db.upsert_user(email=email, name=email.split("@")[0], picture="", role=role)
    token = signer.sign_session(user["id"], user["email"], user["role"])
    set_session_cookie(response, token, cfg)
    return {"ok": True, "user": user}


@router.post("/api/auth/logout")
def auth_logout(request: Request, response: Response) -> dict[str, bool]:
    cfg = get_settings(request)
    signer = get_signer(request)
    signer.clear_session_cookie(response, secure=cfg.secure_cookies)
    return {"ok": True}
