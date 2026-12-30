"""System, sibling context bridge, dev-login, demo seeding, and clear routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.routes.deps import (
    build_full_overview,
    delete_disk_file_safely,
    get_current_user,
    public_boot_config,
    suite_for_user,
)
from toolbox_core.auth import is_dev_bypass_allowed
from toolbox_core.bridges import verify_internal_bridge_request
from toolbox_core.config import touch_activity

router = APIRouter()


class DevLoginRequest(BaseModel):
    email: str = ""


class PortfolioClearRequest(BaseModel):
    scope: str = Field(pattern="^(sample|all)$")


@router.get("/favicon.ico")
def favicon() -> Response:
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
        '<rect width="32" height="32" rx="8" fill="#1e663b"/>'
        '<text x="16" y="22" text-anchor="middle" fill="#ffffff" '
        'font-family="system-ui,sans-serif" font-size="18" font-weight="700">P</text>'
        "</svg>"
    )
    return Response(content=svg, media_type="image/svg+xml")


@router.get("/api/public-config")
@router.get("/api/config")
def public_config(request: Request) -> dict[str, Any]:
    return public_boot_config(request.app.state.settings, request=request)


@router.post("/api/auth/dev-login")
def auth_dev_login(body: DevLoginRequest, request: Request, response: Response) -> dict[str, Any]:
    cfg = request.app.state.settings
    db = request.app.state.db
    signer = request.app.state.signer
    if not is_dev_bypass_allowed(cfg.dev_bypass_email, cfg.secure_cookies, request=request):
        raise HTTPException(status_code=403, detail="Dev login is disabled.")
    email = (body.email or cfg.dev_bypass_email).strip().lower()
    role = cfg.role_for_email(email) or "admin"
    user = db.upsert_user(email=email, name=email.split("@")[0].title(), picture="", role=role)
    token = signer.sign_session(user["id"], user["email"], user["role"])
    signer.set_session_cookie(response, token, secure=cfg.secure_cookies)
    touch_activity(cfg.activity_file, data_dir=cfg.data_dir)
    suite = suite_for_user(cfg, user)
    return {
        "user": user,
        "suite": suite,
        "suite_apps": suite["suite_apps"],
        "wake_origin": suite["wake_origin"],
        "is_admin": suite["is_admin"],
    }


@router.get("/internal/context")
def internal_portfolio_context(
    request: Request,
    email: str = Query(..., min_length=3, max_length=254),
) -> dict[str, Any]:
    """Read-only localhost summary bridge for sibling apps (e.g. Spending Tracker)."""
    cfg = request.app.state.settings
    db = request.app.state.db
    market = request.app.state.market
    verify_internal_bridge_request(request, cfg.internal_context_token)

    norm_email = email.strip().lower()
    user = db.get_user_by_email(norm_email)
    if not user:
        return {"found": False, "email": norm_email}

    overview = build_full_overview(db, market, user["id"], pricing_mode="statement")
    policy = overview.get("policy") or {}
    all_holdings = overview.get("holdings") or []
    fi_cash_usd = round(
        sum(
            float(h.get("effective_value_usd") or 0.0)
            for h in all_holdings
            if h.get("is_cash")
            or h.get("asset_kind") in {"bond", "cash"}
            or any(
                k in str(sp.get("bucket_name") or "").lower()
                for sp in (h.get("splits") or [])
                for k in ("bond", "treasur", "tips", "cash")
            )
        ),
        2,
    )
    outside_assets = policy.get("outside_assets") or []
    total_out_val = sum(float(a.get("estimated_value_usd") or 0.0) for a in outside_assets)
    total_out_debt = sum(float(a.get("debt_usd") or 0.0) for a in outside_assets)
    net_outside = round(max(0.0, total_out_val - total_out_debt), 2)
    total_investable = round(float(overview.get("total_value_usd") or 0.0), 2)
    as_of_dates = sorted(
        str(a.get("as_of_date") or "")
        for a in (overview.get("accounts") or [])
        if a.get("as_of_date")
    )
    return {
        "found": True,
        "email": norm_email,
        "as_of_date": as_of_dates[-1] if as_of_dates else "",
        "is_sample_portfolio": bool(overview.get("is_sample_portfolio")),
        "total_investable_usd": total_investable,
        "core_investable_usd": round(float(overview.get("core_value_usd") or total_investable), 2),
        "legacy_value_usd": round(float(overview.get("legacy_value_usd") or 0.0), 2),
        "legacy_pct_of_total": round(float(overview.get("legacy_pct_of_total") or 0.0), 2),
        "fixed_income_and_cash_usd": fi_cash_usd,
        "tax_buckets": [
            {
                "key": tb.get("key", ""),
                "label": tb.get("label", ""),
                "value_usd": round(float(tb.get("value_usd") or 0.0), 2),
                "pct": round(float(tb.get("pct") or 0.0), 2),
            }
            for tb in (overview.get("tax_buckets") or [])
        ],
        "leaf_allocations": [
            {
                "slug": b.get("slug", ""),
                "name": b.get("name", ""),
                "actual_usd": round(float(b.get("actual_usd") or 0.0), 2),
                "actual_pct": round(float(b.get("actual_pct") or 0.0), 2),
                "target_pct": round(float(b.get("target_pct") or 0.0), 2),
                "drift_pct": round(float(b.get("drift_pct") or 0.0), 2),
            }
            for b in (overview.get("leaf_allocations") or [])
        ],
        "accounts": [
            {
                "name": a.get("name", ""),
                "institution": a.get("institution", ""),
                "tax_bucket": a.get("tax_bucket", ""),
                "account_type": a.get("account_type", ""),
                "total_value_usd": round(float(a.get("total_value_usd") or 0.0), 2),
                "as_of_date": a.get("as_of_date", ""),
                "is_auto_rebalancing": bool(a.get("is_auto_rebalancing")),
            }
            for a in (overview.get("accounts") or [])
        ],
        "life_context": {
            "current_age": policy.get("current_age"),
            "annual_spending_usd": policy.get("annual_spending_usd"),
            "other_annual_income_usd": round(float(policy.get("other_annual_income_usd") or 0.0), 2),
            "outside_assets": outside_assets,
            "net_outside_equity_usd": net_outside,
            "combined_net_worth_usd": round(total_investable + net_outside, 2),
            "ips_notes": policy.get("ips_notes") or "",
        },
    }


@router.post("/api/demo/seed")
def seed_sample_portfolio(
    request: Request, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    db = request.app.state.db
    market = request.app.state.market
    if db.list_accounts(user["id"]):
        raise HTTPException(status_code=400, detail="Sample portfolio can only be loaded into an empty workspace.")

    acc_tax = db.create_account(
        user["id"],
        name="Fidelity Individual Brokerage",
        institution="Fidelity",
        account_mask="****4821",
        account_type="taxable_brokerage",
        tax_bucket="taxable",
        is_sample=True,
    )
    acc_roth = db.create_account(
        user["id"],
        name="Fidelity Roth IRA",
        institution="Fidelity",
        account_mask="****9034",
        account_type="roth_ira",
        tax_bucket="tax_free",
        is_sample=True,
    )
    acc_401k = db.create_account(
        user["id"],
        name="Employer 401(k)",
        institution="Vanguard",
        account_mask="****1172",
        account_type="401k",
        tax_bucket="tax_deferred",
        is_sample=True,
    )

    # Older snapshot so timeline chart immediately comes alive!
    db.create_snapshot(
        user["id"],
        account_id=acc_tax["id"],
        as_of_date="2025-12-31",
        source_type="manual",
        is_sample=True,
        holdings=[
            {"ticker": "VTI", "name": "Vanguard Total Stock Market ETF", "shares": 420, "price_usd": 280.0, "market_value_usd": 117600.0, "cost_basis_usd": 84000.0},
            {"ticker": "VXUS", "name": "Vanguard Total International Stock ETF", "shares": 420, "price_usd": 60.0, "market_value_usd": 25200.0, "cost_basis_usd": 24000.0},
            {"ticker": "SPAXX", "name": "Fidelity Government Money Market", "shares": 16000, "price_usd": 1.0, "market_value_usd": 16000.0, "cost_basis_usd": 16000.0, "is_cash": True},
        ],
    )
    db.create_snapshot(
        user["id"],
        account_id=acc_roth["id"],
        as_of_date="2025-12-31",
        source_type="manual",
        is_sample=True,
        holdings=[
            {"ticker": "QQQ", "name": "Invesco QQQ Trust", "shares": 95, "price_usd": 500.0, "market_value_usd": 47500.0, "cost_basis_usd": 31000.0},
            {"ticker": "NVDA", "name": "NVIDIA Corp", "shares": 50, "price_usd": 130.0, "market_value_usd": 6500.0, "cost_basis_usd": 3800.0},
        ],
    )
    db.create_snapshot(
        user["id"],
        account_id=acc_401k["id"],
        as_of_date="2025-12-31",
        source_type="manual",
        is_sample=True,
        holdings=[
            {"ticker": "VFIFX", "name": "Vanguard Target Retirement 2050", "shares": 1300, "price_usd": 52.0, "market_value_usd": 67600.0},
            {"ticker": "BND", "name": "Vanguard Total Bond Market ETF", "shares": 320, "price_usd": 72.0, "market_value_usd": 23040.0},
        ],
    )

    # Latest drifted snapshot (US Equities drifted overweight, Intl underweight!)
    db.create_snapshot(
        user["id"],
        account_id=acc_tax["id"],
        as_of_date="2026-11-30",
        source_type="manual",
        is_sample=True,
        holdings=[
            {"ticker": "VTI", "name": "Vanguard Total Stock Market ETF", "shares": 420, "price_usd": 325.0, "market_value_usd": 136500.0, "cost_basis_usd": 84000.0},
            {"ticker": "VXUS", "name": "Vanguard Total International Stock ETF", "shares": 420, "price_usd": 62.0, "market_value_usd": 26040.0, "cost_basis_usd": 24000.0},
            {"ticker": "SPAXX", "name": "Fidelity Government Money Market", "shares": 24000, "price_usd": 1.0, "market_value_usd": 24000.0, "cost_basis_usd": 24000.0, "is_cash": True},
        ],
    )
    db.create_snapshot(
        user["id"],
        account_id=acc_roth["id"],
        as_of_date="2026-11-30",
        source_type="manual",
        is_sample=True,
        holdings=[
            {"ticker": "QQQ", "name": "Invesco QQQ Trust", "shares": 95, "price_usd": 565.0, "market_value_usd": 53675.0, "cost_basis_usd": 31000.0},
            {"ticker": "NVDA", "name": "NVIDIA Corp", "shares": 50, "price_usd": 148.0, "market_value_usd": 7400.0, "cost_basis_usd": 3800.0},
        ],
    )
    db.create_snapshot(
        user["id"],
        account_id=acc_401k["id"],
        as_of_date="2026-11-30",
        source_type="manual",
        is_sample=True,
        holdings=[
            {"ticker": "VFIFX", "name": "Vanguard Target Retirement 2050", "shares": 1300, "price_usd": 56.5, "market_value_usd": 73450.0},
            {"ticker": "BND", "name": "Vanguard Total Bond Market ETF", "shares": 320, "price_usd": 73.5, "market_value_usd": 23520.0},
        ],
    )
    return {"overview": build_full_overview(db, market, user["id"], pricing_mode="statement")}


@router.post("/api/portfolio/clear")
def clear_portfolio_data(
    request: Request,
    body: PortfolioClearRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = request.app.state.settings
    db = request.app.state.db
    market = request.app.state.market
    if body.scope == "all":
        stmt_dir = cfg.user_statements_dir(user["id"])
        for snap in db.list_snapshots(user["id"]):
            if snap.get("raw_file_path"):
                delete_disk_file_safely(snap["raw_file_path"], stmt_dir)
        for imp in db.list_staged_imports(user["id"], limit=-1):
            if imp.get("raw_file_path"):
                delete_disk_file_safely(imp["raw_file_path"], stmt_dir)

    counts = db.clear_user_portfolio_data(user["id"], only_sample=body.scope == "sample")
    return {
        "deleted": counts,
        "overview": build_full_overview(db, market, user["id"], pricing_mode="statement"),
    }
