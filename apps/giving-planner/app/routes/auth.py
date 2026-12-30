"""Authentication, public configuration, and localhost internal context bridge routes."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response

from app.routes.deps import (
    bootstrap_for_user,
    build_user_overview,
    get_db,
    get_settings,
    get_signer,
    public_boot_config,
    set_session_cookie,
    touch_app_activity,
)
from app.routes.schemas import GoogleAuthRequest
from toolbox_core.auth import AuthError, is_dev_bypass_allowed, verify_google_id_token
from toolbox_core.bridges import verify_internal_bridge_request

router = APIRouter()


@router.get("/internal/context")
def internal_giving_context(
    request: Request,
    email: str = Query(..., min_length=3, max_length=254),
    tax_year: int | None = Query(default=None),
) -> dict[str, Any]:
    """Read-only localhost charitable giving summary bridge for sibling or local apps."""
    cfg = get_settings(request)
    db = get_db(request)
    verify_internal_bridge_request(request, cfg.internal_context_token)

    norm_email = email.strip().lower()
    user = db.get_user_by_email(norm_email)
    if not user:
        return {"found": False, "email": norm_email}

    yr = tax_year or date.today().year
    ov, _ = build_user_overview(
        cfg,
        db,
        user,
        timeframe="full_year",
        year=yr,
        channel="all",
        include_portfolio=False,
    )
    kpis = ov["kpis"]
    return {
        "found": True,
        "email": norm_email,
        "tax_year": yr,
        "is_sample_data": ov["is_sample_data"],
        "daf_contributions_fmv_usd": kpis["total_contributed_usd"],
        "daf_stock_contributions_fmv_usd": kpis["stock_contributed_usd"],
        "daf_cash_contributions_fmv_usd": kpis["cash_contributed_usd"],
        "direct_charitable_grants_usd": kpis["direct_granted_usd"],
        "total_deductible_giving_usd": round(
            float(kpis["total_contributed_usd"]) + float(kpis["direct_granted_usd"]), 2
        ),
        "daf_grants_distributed_usd": kpis["daf_granted_usd"],
        "avoided_capital_gains_usd": kpis["avoided_gain_usd"],
        "daf_balance_usd": kpis["daf_balance_usd"],
        "daf_balance_as_of": kpis["daf_balance_as_of"],
    }


@router.get("/api/public-config")
@router.get("/api/config")
def public_config(request: Request) -> dict[str, Any]:
    return public_boot_config(get_settings(request), request=request)


@router.post("/api/auth/google")
def auth_google(request: Request, body: GoogleAuthRequest, response: Response) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    signer = get_signer(request)
    try:
        info = verify_google_id_token(body.credential, cfg.google_oauth_client_id)
        role = cfg.role_for_email(info["email"])
        if not role:
            raise AuthError("This Google account is not on the allowlist.")
    except AuthError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    user = db.upsert_user(
        email=info["email"],
        name=info["name"],
        picture=info["picture"],
        role=role,
    )
    set_session_cookie(response, signer, cfg, user)
    touch_app_activity(cfg)
    return bootstrap_for_user(cfg, db, user)


@router.post("/api/auth/dev-login")
def auth_dev_login(request: Request, response: Response) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    signer = get_signer(request)
    if not is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request):
        raise HTTPException(status_code=403, detail="Local dev bypass login is disabled.")
    user = db.upsert_user(
        email=cfg.dev_bypass_email,
        name="Local Developer",
        picture="",
        role="admin",
    )
    set_session_cookie(response, signer, cfg, user)
    touch_app_activity(cfg)
    return bootstrap_for_user(cfg, db, user)


@router.post("/api/auth/logout")
def auth_logout(request: Request, response: Response) -> dict[str, bool]:
    cfg = get_settings(request)
    signer = get_signer(request)
    signer.clear_session_cookie(response, secure=cfg.secure_cookies)
    return {"ok": True}
