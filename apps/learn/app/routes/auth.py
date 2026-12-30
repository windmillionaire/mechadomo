"""Authentication, public config, usage, and JSON export routes for Learn."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from app.routes.deps import (
    get_db,
    get_settings,
    get_signer,
    public_config_payload,
    require_user,
    set_session_cookie,
)
from app.routes.schemas import GoogleAuthRequest
from toolbox_core.auth import AuthError, is_dev_bypass_allowed, verify_google_id_token

router = APIRouter()


@router.get("/api/public-config")
def api_public_config(request: Request) -> dict[str, Any]:
    return public_config_payload(get_settings(request), request=request)


@router.post("/api/auth/google")
def auth_google(body: GoogleAuthRequest, request: Request, response: Response) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    signer = get_signer(request)
    try:
        info = verify_google_id_token(body.credential, cfg.google_oauth_client_id)
    except AuthError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    role = cfg.role_for_email(info["email"])
    if not role:
        raise HTTPException(status_code=403, detail="This Google account is not on the allowlist.")
    user = db.upsert_user(
        email=info["email"],
        name=info["name"],
        picture=info["picture"],
        role=role,
    )
    set_session_cookie(response, signer, cfg, user)
    return {"ok": True, "user": user}


@router.post("/api/auth/dev")
@router.post("/api/auth/dev-login")
def auth_dev(request: Request, response: Response) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    signer = get_signer(request)
    if not is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request):
        raise HTTPException(status_code=403, detail="Local dev sign-in is disabled.")
    role = cfg.role_for_email(cfg.dev_bypass_email) or "admin"
    user = db.upsert_user(
        email=cfg.dev_bypass_email,
        name=cfg.dev_bypass_email.split("@")[0].title(),
        role=role,
    )
    set_session_cookie(response, signer, cfg, user)
    return {"ok": True, "user": user}


@router.post("/api/auth/logout")
def auth_logout(request: Request, response: Response) -> dict[str, bool]:
    cfg = get_settings(request)
    signer = get_signer(request)
    signer.clear_session_cookie(response, secure=cfg.secure_cookies)
    return {"ok": True}


@router.get("/api/usage")
def api_usage(request: Request, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
    db = get_db(request)
    out: dict[str, Any] = {"me": db.get_monthly_usage(user["id"])}
    if user["role"] == "admin":
        out["app"] = db.get_monthly_usage(None)
    return out


@router.get("/api/export")
def api_export(request: Request, user: dict[str, Any] = Depends(require_user)) -> JSONResponse:
    db = get_db(request)
    data = db.export_user_data(user["id"])
    return JSONResponse(
        content=data,
        headers={"Content-Disposition": 'attachment; filename="learn-export.json"'},
    )
