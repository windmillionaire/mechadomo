"""System, sibling context bridge, demo seeding, and clear routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.db.sample_data import seed_demo_portfolio
from app.routes.deps import (
    build_full_overview,
    delete_disk_file_safely,
    get_current_user,
    request_tz,
)
from toolbox_core.bridges import verify_internal_bridge_request
from toolbox_core.tz import today_in_tz

router = APIRouter()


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

    overview = build_full_overview(
        db,
        market,
        user["id"],
        pricing_mode="statement",
        suite_prefs_db=getattr(request.app.state, "suite_prefs_db", None),
        user_email=norm_email,
    )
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
    fee_summary = overview.get("fee_summary") or {}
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
        "weighted_expense_ratio_pct": round(float(fee_summary.get("weighted_expense_ratio_pct") or 0.0), 4),
        "annual_fee_usd": round(float(fee_summary.get("annual_fee_usd") or 0.0), 2),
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

    seed_demo_portfolio(db, user["id"])
    return {
        "overview": build_full_overview(
            db,
            market,
            user["id"],
            pricing_mode="statement",
            today=today_in_tz(request_tz(request, user)),
            suite_prefs_db=getattr(request.app.state, "suite_prefs_db", None),
            user_email=str(user.get("email") or ""),
        )
    }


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
        "overview": build_full_overview(
            db,
            market,
            user["id"],
            pricing_mode="statement",
            today=today_in_tz(request_tz(request, user)),
            suite_prefs_db=getattr(request.app.state, "suite_prefs_db", None),
            user_email=str(user.get("email") or ""),
        ),
    }
