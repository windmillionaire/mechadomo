"""Localhost internal context bridge route for Giving Planner."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request

from app.routes.deps import (
    build_user_overview,
    get_db,
    get_settings,
    request_tz,
)
from toolbox_core.bridges import verify_internal_bridge_request
from toolbox_core.tz import today_in_tz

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

    prefs_db = getattr(request.app.state, "suite_prefs_db", None)
    ref_today = today_in_tz(request_tz(request, user))
    yr = tax_year or ref_today.year
    ov, _ = build_user_overview(
        cfg,
        db,
        user,
        timeframe="full_year",
        year=yr,
        channel="all",
        include_portfolio=False,
        reference_date=ref_today,
        suite_prefs_db=prefs_db,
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
