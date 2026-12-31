"""Portfolio overview, market quotes/yields, exports, targets, policy, and classifications."""

from __future__ import annotations

import csv
import io
import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from app.market_data import _is_quotable_symbol
from app.privacy import suggest_classification
from app.routes.deps import (
    build_full_overview,
    get_current_user,
    request_tz,
    resolve_effective_policy,
)
from toolbox_core.csv_safe import sanitize_csv_row
from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.tz import today_in_tz

logger = logging.getLogger("portfolio_planner.routes.portfolio")
router = APIRouter()


class TargetBucketPayload(BaseModel):
    id: str = ""
    parent_id: str | None = None
    slug: str = ""
    name: str = Field(..., min_length=1, max_length=80)
    target_pct: float = Field(ge=0.0, le=100.0)
    is_flyer_sleeve: bool = False
    preferred_tax_bucket: str = "any"
    proxy_tickers: list[str] = Field(default_factory=list)
    color: str = "#1c6b5e"


class TargetsReplaceRequest(BaseModel):
    buckets: list[TargetBucketPayload]


class OutsideAssetPayload(BaseModel):
    id: str = ""
    name: str = Field(..., min_length=1, max_length=100)
    category: str = "primary_residence"
    estimated_value_usd: float = Field(default=0.0, ge=0.0)
    debt_usd: float = Field(default=0.0, ge=0.0)
    annual_cashflow_usd: float | None = None
    notes: str = ""


class PolicyUpdateRequest(BaseModel):
    review_cadence: str | None = None
    last_reviewed_at: str | None = None
    drift_abs_threshold_pct: float | None = None
    drift_rel_threshold_pct: float | None = None
    max_flyer_sleeve_pct: float | None = None
    max_single_stock_pct: float | None = None
    max_sector_pct: float | None = None
    default_ltcg_rate_pct: float | None = None
    default_stcg_rate_pct: float | None = None
    min_trade_usd: float | None = None
    legacy_handling_mode: str | None = None
    whatif_basis: str | None = None
    current_age: int | None = Field(default=None, ge=1, le=120)
    annual_spending_usd: float | None = Field(default=None, ge=0.0)
    other_annual_income_usd: float | None = Field(default=None, ge=0.0)
    outside_assets: list[OutsideAssetPayload] | None = None
    ips_notes: str | None = None
    sync_suite_tax_rates: bool | None = None


class SplitItem(BaseModel):
    bucket_id: str
    weight_pct: float = Field(gt=0.0, le=100.0)


class ClassificationUpsertRequest(BaseModel):
    symbol_key: str = Field(..., min_length=1, max_length=80)
    display_name: str = ""
    asset_kind: str = "etf"
    splits: list[SplitItem]
    expense_ratio_pct: float | None = Field(default=None, ge=0.0, le=10.0)
    sector: str = ""


class MarkReviewedRequest(BaseModel):
    decision: str = "Stayed the Course"
    note: str = Field(default="", max_length=400)


@router.get("/api/market/treasury-curve")
def get_treasury_curve(
    request: Request,
    force: bool = Query(default=False),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    _ = user
    market = request.app.state.market
    curve = market.get_treasury_yield_curve(force=force)
    return {"curve": curve}


@router.get("/api/market/quote")
def lookup_market_quote(
    request: Request,
    ticker: str = Query(..., min_length=1, max_length=16),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Lightweight single-ticker quote & metadata lookup for manual holding entry."""
    mkt = request.app.state.market
    db = request.app.state.db
    sym = re.sub(r"[^A-Za-z0-9.\-]", "", ticker.strip()).upper()
    if not sym or not _is_quotable_symbol(sym):
        return {
            "ticker": sym or ticker.strip().upper(),
            "available": False,
            "name": "",
            "price_usd": None,
            "currency": "USD",
            "sector": "",
            "quote_type": "",
            "quote_as_of": "",
            "source": mkt.primary_provider,
            "suggested_asset_kind": "other",
            "error": "Not a quotable ticker symbol.",
        }

    cached = mkt.get_cached([sym])
    rec: dict[str, Any] = dict(cached.get(sym) or {})
    fetch_error = ""
    try:
        refreshed = mkt.refresh_symbols(
            [sym],
            force=False,
            include_analytics=False,
        )
        if refreshed and sym in refreshed:
            rec = dict(refreshed[sym])
    except Exception as exc:
        logger.warning("Single-ticker quote lookup failed for %s: %s", sym, exc)
        fetch_error = str(exc)

    name = str(rec.get("name") or "").strip()
    price_usd = rec.get("quote_price")
    target_buckets = db.list_target_buckets(user["id"])
    sugg = suggest_classification(sym, name or sym, False, target_buckets)
    available = price_usd is not None or bool(name)
    return {
        "ticker": sym,
        "available": available,
        "name": name,
        "price_usd": price_usd,
        "currency": str(rec.get("currency") or "USD"),
        "sector": str(rec.get("sector") or ""),
        "quote_type": str(rec.get("quote_type") or ""),
        "quote_as_of": str(rec.get("quote_as_of") or ""),
        "source": mkt.primary_provider,
        "suggested_asset_kind": sugg["asset_kind"],
        "error": "" if available else (fetch_error or f"No market quote found for {sym}."),
    }


@router.get("/api/portfolio/overview")
def portfolio_overview(
    request: Request,
    pricing_mode: str = Query(default="statement", pattern="^(statement|live)$"),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    ref_today = today_in_tz(request_tz(request, user))
    return build_full_overview(
        request.app.state.db,
        request.app.state.market,
        user["id"],
        pricing_mode=pricing_mode,
        today=ref_today,
        suite_prefs_db=getattr(request.app.state, "suite_prefs_db", None),
        user_email=str(user.get("email") or ""),
    )


@router.post("/api/portfolio/refresh-prices")
def refresh_prices(
    request: Request,
    include_analytics: bool = Query(default=True),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = request.app.state.db
    market = request.app.state.market
    latest = db.get_latest_snapshots_per_account(user["id"])
    symbols = sorted(
        {
            h["ticker"].upper()
            for entry in latest
            for h in entry["holdings"]
            if h.get("ticker") and not h.get("is_cash")
        }
    )
    if symbols:
        market.refresh_symbols(symbols, force=True, include_analytics=include_analytics)
    ref_today = today_in_tz(request_tz(request, user))
    return build_full_overview(
        db,
        market,
        user["id"],
        pricing_mode="live",
        today=ref_today,
        suite_prefs_db=getattr(request.app.state, "suite_prefs_db", None),
        user_email=str(user.get("email") or ""),
    )


@router.post("/api/portfolio/mark-reviewed")
def mark_reviewed(
    request: Request,
    body: MarkReviewedRequest | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = request.app.state.db
    market = request.app.state.market
    ref_today = today_in_tz(request_tz(request, user))
    suite_prefs_db = getattr(request.app.state, "suite_prefs_db", None)
    user_email = str(user.get("email") or "")

    pre_overview = build_full_overview(
        db,
        market,
        user["id"],
        pricing_mode="statement",
        today=ref_today,
        suite_prefs_db=suite_prefs_db,
        user_email=user_email,
    )
    decision = body.decision if body is not None else "Stayed the Course"
    note = body.note if body is not None else ""
    db.update_policy(user["id"], {"last_reviewed_at": ref_today.isoformat()})
    review_log = db.create_review_log(
        user["id"],
        reviewed_at=ref_today.isoformat(),
        decision=decision,
        total_value_usd=float(pre_overview.get("total_value_usd") or 0.0),
        core_value_usd=float(pre_overview.get("core_value_usd") or 0.0),
        drift_count=int(pre_overview.get("drift_count") or 0),
        note=note,
    )
    overview = build_full_overview(
        db,
        market,
        user["id"],
        pricing_mode="statement",
        today=ref_today,
        suite_prefs_db=suite_prefs_db,
        user_email=user_email,
    )
    return {
        "policy": overview["policy"],
        "review_status": overview["review_status"],
        "review_log": review_log,
        "review_logs": overview["review_logs"],
    }


@router.get("/api/export")
def export_portfolio_data(
    request: Request,
    format: str = Query(default="json", pattern="^(json|csv)$"),
    pricing_mode: str = Query(default="statement", pattern="^(statement|live)$"),
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    """Authenticated, strictly user-scoped data portability export (JSON or holdings CSV)."""
    db = request.app.state.db
    market = request.app.state.market
    tz = request_tz(request, user)
    ref_today = today_in_tz(tz)
    overview = build_full_overview(
        db,
        market,
        user["id"],
        pricing_mode=pricing_mode,
        today=ref_today,
        suite_prefs_db=getattr(request.app.state, "suite_prefs_db", None),
        user_email=str(user.get("email") or ""),
    )
    today = ref_today.isoformat()
    base_headers = {
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }

    if format == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "account_name",
                "institution",
                "account_mask",
                "tax_bucket",
                "as_of_date",
                "ticker",
                "name",
                "asset_kind",
                "splits",
                "rebalance_policy",
                "daf_priority",
                "is_cash",
                "has_short_term_lots",
                "shares",
                "price_usd",
                "market_value_usd",
                "cost_basis_usd",
                "unrealized_gain_usd",
            ]
        )
        acc_map = {a["id"]: a for a in (overview.get("accounts") or [])}
        for h in overview.get("holdings") or []:
            acc = acc_map.get(h.get("account_id"), {})
            splits_str = "; ".join(
                f"{s.get('bucket_name', '')} {round(float(s.get('weight_pct') or 0), 2)}%"
                for s in (h.get("splits") or [])
            )
            writer.writerow(
                sanitize_csv_row(
                    [
                        h.get("account_name") or acc.get("name", ""),
                        h.get("institution") or acc.get("institution", ""),
                        acc.get("account_mask", ""),
                        h.get("tax_bucket") or acc.get("tax_bucket", ""),
                        acc.get("as_of_date", ""),
                        h.get("ticker", ""),
                        h.get("name", ""),
                        h.get("asset_kind", ""),
                        splits_str,
                        h.get("rebalance_policy", "normal"),
                        bool(h.get("daf_priority")),
                        bool(h.get("is_cash")),
                        bool(h.get("has_short_term_lots")),
                        "" if h.get("shares") is None else h.get("shares"),
                        "" if h.get("effective_price_usd") is None else h.get("effective_price_usd"),
                        h.get("effective_value_usd", h.get("market_value_usd", "")),
                        "" if h.get("cost_basis_usd") is None else h.get("cost_basis_usd"),
                        "" if h.get("unrealized_gain_usd") is None else h.get("unrealized_gain_usd"),
                    ]
                )
            )
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={
                **base_headers,
                "Content-Disposition": f'attachment; filename="portfolio-export-{today}.csv"',
            },
        )

    # Sanitize snapshots & accounts so internal disk paths are never leaked in exports
    sanitized_snapshots = []
    for snap in db.list_snapshots(user["id"]):
        clean_snap = {k: v for k, v in snap.items() if k != "raw_file_path"}
        sanitized_snapshots.append(clean_snap)

    sanitized_accounts = []
    for acc in overview.get("accounts") or []:
        clean_acc = dict(acc)
        if isinstance(clean_acc.get("latest_snapshot"), dict):
            clean_acc["latest_snapshot"] = {
                k: v for k, v in clean_acc["latest_snapshot"].items() if k != "raw_file_path"
            }
        sanitized_accounts.append(clean_acc)

    envelope = {
        "schema_version": 1,
        "app": "portfolio",
        "exported_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "user": {"id": user["id"], "email": user["email"]},
        "data": {
            "pricing_mode": pricing_mode,
            "total_value_usd": overview.get("total_value_usd"),
            "core_value_usd": overview.get("core_value_usd"),
            "legacy_value_usd": overview.get("legacy_value_usd"),
            "policy": overview.get("policy"),
            "target_buckets": overview.get("target_buckets"),
            "classifications": overview.get("classifications"),
            "accounts": sanitized_accounts,
            "snapshots": sanitized_snapshots,
            "rebalance_plans": db.list_rebalance_plans(user["id"]),
            "whatif_scenarios": db.list_whatif_scenarios(user["id"]),
            "review_logs": db.list_review_logs(user["id"], limit=100),
        },
    }
    return Response(
        content=json.dumps(envelope, indent=2),
        media_type="application/json; charset=utf-8",
        headers={
            **base_headers,
            "Content-Disposition": f'attachment; filename="portfolio-export-{today}.json"',
        },
    )


@router.put("/api/targets")
def replace_targets(
    request: Request,
    body: TargetsReplaceRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if not body.buckets:
        raise HTTPException(status_code=400, detail="At least one target bucket is required.")
    buckets = request.app.state.db.replace_target_buckets(user["id"], [b.model_dump() for b in body.buckets])
    return {"target_buckets": buckets}


@router.patch("/api/policy")
def update_policy(
    request: Request,
    body: PolicyUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    patch = body.model_dump(exclude_unset=True)
    explicit_sync = patch.pop("sync_suite_tax_rates", None)
    prefs_db = getattr(request.app.state, "suite_prefs_db", None)
    email = str(user.get("email") or "").strip().lower()
    if isinstance(prefs_db, SuitePrefsDB) and email:
        fin = prefs_db.get_prefs(email).get("finance_defaults") or {}
        if explicit_sync is not None:
            prefs_db.update_app_override(
                email,
                "portfolio",
                values={"sync_suite_tax_rates": bool(explicit_sync)},
            )
            if explicit_sync:
                if fin.get("ltcg_rate_pct") is not None:
                    patch["default_ltcg_rate_pct"] = float(fin["ltcg_rate_pct"])
                if fin.get("stcg_rate_pct") is not None:
                    patch["default_stcg_rate_pct"] = float(fin["stcg_rate_pct"])
        elif "default_ltcg_rate_pct" in patch or "default_stcg_rate_pct" in patch:
            ltcg_diff = (
                "default_ltcg_rate_pct" in patch
                and fin.get("ltcg_rate_pct") is not None
                and abs(float(patch["default_ltcg_rate_pct"]) - float(fin["ltcg_rate_pct"])) > 1e-6
            )
            stcg_diff = (
                "default_stcg_rate_pct" in patch
                and fin.get("stcg_rate_pct") is not None
                and abs(float(patch["default_stcg_rate_pct"]) - float(fin["stcg_rate_pct"])) > 1e-6
            )
            if ltcg_diff or stcg_diff:
                prefs_db.update_app_override(
                    email,
                    "portfolio",
                    values={"sync_suite_tax_rates": False},
                )
    raw_policy = request.app.state.db.update_policy(user["id"], patch)
    effective_policy, _fin = resolve_effective_policy(
        raw_policy,
        suite_prefs_db=prefs_db,
        user_email=email,
    )
    return {"policy": effective_policy}


@router.put("/api/classifications")
def upsert_classification(
    request: Request,
    body: ClassificationUpsertRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    total_w = sum(s.weight_pct for s in body.splits)
    if total_w <= 0:
        raise HTTPException(status_code=400, detail="Look-through split weights must be positive.")
    cls = request.app.state.db.upsert_classification(
        user["id"],
        symbol_key=body.symbol_key,
        display_name=body.display_name,
        asset_kind=body.asset_kind,
        splits=[s.model_dump() for s in body.splits],
        expense_ratio_pct=body.expense_ratio_pct,
        sector=body.sector,
        source="user",
    )
    return {"classification": cls}
