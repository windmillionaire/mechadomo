"""Overview, internal sibling context bridge, Portfolio Planner bridge, and user settings routes."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from app.analytics import compute_overview, expand_split_transactions
from app.parsers import scrub_text
from app.portfolio_bridge import fetch_portfolio_context
from app.routes.deps import AppDeps, request_tz
from toolbox_core.bridges import verify_internal_bridge_request
from toolbox_core.tz import today_in_tz


class SettingsUpdateRequest(BaseModel):
    opaque_threshold_usd: float | None = Field(default=None, ge=0.0, le=100000.0)
    llc_label: str | None = Field(default=None, max_length=40)
    life_notes: str | None = Field(default=None, max_length=16000)


def _infer_tax_jurisdiction(text: str) -> str:
    low = text.lower()
    if any(k in low for k in ("irs", "usataxpymt", "eftps", "u.s. treasury", "us treasury", "federal tax")):
        return "federal"
    if any(k in low for k in ("ftb", "franchise tax", "ca state", "california", "edd")):
        return "ca"
    if any(k in low for k in ("nyc", "new york city", "nyc dof", "dept of finance")):
        return "nyc"
    if any(k in low for k in ("nys", "ny dtf", "new york state", "nystax", "ny tax")):
        return "ny"
    if any(k in low for k in ("property tax", "county tax", "tax collector", "assessor")):
        return "property"
    return "other"


def _classify_tax_tx(
    tx_dt: str,
    kind: str,
    haystack: str,
    fallback_yr: int,
    memo_text: str = "",
) -> tuple[int, str]:
    """Map a tax payment/refund date to the tax year it actually applies to (IRS/CA/NY calendar)."""
    try:
        d_obj = date.fromisoformat(tx_dt[:10])
    except ValueError:
        return fallback_yr, ("refund" if kind == "refund" else "estimated_q1")

    low = haystack.lower()
    memo_low = memo_text.lower()

    explicit_yr_m = re.search(r"(?<![-/\d])(202[3-9])(?![-/\d])", memo_low)
    explicit_yr = int(explicit_yr_m.group(1)) if explicit_yr_m else None
    explicit_q = None
    if re.search(r"\bq1\b", memo_low):
        explicit_q = "estimated_q1"
    elif re.search(r"\bq2\b", memo_low):
        explicit_q = "estimated_q2"
    elif re.search(r"\bq3\b", memo_low):
        explicit_q = "estimated_q3"
    elif re.search(r"\bq4\b", memo_low):
        explicit_q = "estimated_q4"
    elif any(k in memo_low for k in ("4868", "extension", "ext")):
        explicit_q = "extension"
    elif any(k in memo_low for k in ("balance due", "tax due")):
        explicit_q = "balance_due"

    if kind == "refund":
        return (explicit_yr if explicit_yr is not None else d_obj.year - 1), "refund"

    if d_obj.month == 1 and d_obj.day <= 25:
        return (explicit_yr if explicit_yr is not None else d_obj.year - 1), (explicit_q or "estimated_q4")

    if d_obj.month <= 5 and any(k in low for k in ("4868", "extension", "ext ", "balance due", "tax due", "prior")):
        inferred = explicit_q or ("extension" if ("ext" in low or "4868" in low) else "balance_due")
        return (explicit_yr if explicit_yr is not None else d_obj.year - 1), inferred

    default_q = (
        "estimated_q1"
        if d_obj.month <= 4
        else "estimated_q2"
        if d_obj.month <= 6
        else "estimated_q3"
        if d_obj.month <= 9
        else "estimated_q4"
    )
    return (explicit_yr if explicit_yr is not None else d_obj.year), (explicit_q or default_q)


def build_overview_router(deps: AppDeps) -> APIRouter:
    router = APIRouter()
    cfg = deps.settings
    db = deps.db
    dup_review_manager = deps.duplicate_review_manager
    user_dep = Depends(deps.get_current_user)

    @router.get("/internal/context")
    def internal_spending_context(
        request: Request,
        email: str = Query(..., min_length=3, max_length=254),
        tax_year: int | None = Query(default=None),
    ) -> dict[str, Any]:
        """Read-only localhost tax/LLC cashflow bridge for sibling or local apps."""
        verify_internal_bridge_request(request, cfg.internal_context_token)

        norm_email = email.strip().lower()
        user = db.get_user_by_email(norm_email)
        if not user:
            return {"found": False, "email": norm_email}

        yr = int(tax_year or date.today().year)
        yr_prefix = f"{yr}-"
        next_yr_prefix = f"{yr + 1}-"
        user_id = user["id"]
        all_txs = db.list_transactions(user_id, limit=25000)
        expanded_txs = expand_split_transactions(all_txs)
        yr_txs = [t for t in expanded_txs if str(t.get("tx_date") or "").startswith(yr_prefix)]
        user_settings = db.get_settings(user_id)

        tax_payments: list[dict[str, Any]] = []
        tax_paid_usd = 0.0
        tax_refunds_usd = 0.0
        property_tax_usd = 0.0
        charitable_cash_usd = 0.0
        llc_gross_inflows_usd = 0.0
        llc_gross_expenses_usd = 0.0
        llc_tx_count = 0
        ca_800_paid = False
        ca_800_paid_date = ""

        def _is_property_tax_slice(tx: dict[str, Any], cat_slug: str, cat_name: str, haystack: str) -> bool:
            if "property_tax" in cat_slug:
                return True
            if tx.get("is_split_child"):
                leg_haystack = f"{cat_name} {tx.get('memo') or ''}".lower()
                if "property tax" in leg_haystack:
                    return True
                return str(tx.get("flow_kind") or "") == "tax" and "property tax" in haystack.lower()
            return "property tax" in haystack.lower()

        for t in yr_txs:
            amt = float(t.get("amount_usd") or 0.0)
            flow = str(t.get("flow_kind") or "expense")
            scope = str(t.get("entity_scope") or "personal")
            cat_slug = str(t.get("category_slug") or "").lower()
            cat_name = str(t.get("category_name") or "").lower()
            merchant = scrub_text(str(t.get("merchant_name") or t.get("raw_description") or ""))[:120]
            haystack = f"{merchant} {cat_name} {t.get('memo') or ''}"

            if scope == "llc":
                llc_tx_count += 1
                if flow == "income" and amt > 0:
                    llc_gross_inflows_usd += amt
                elif flow in {"expense", "tax"} and amt < 0:
                    llc_gross_expenses_usd += abs(amt)
                if amt < 0 and 799.0 <= abs(amt) <= 801.0 and any(
                    k in haystack.lower() for k in ("ftb", "franchise tax", "3522", "568", "llc tax", "california")
                ):
                    ca_800_paid = True
                    ca_800_paid_date = str(t.get("tx_date") or "")[:10]

            is_prop_tax = _is_property_tax_slice(t, cat_slug, cat_name, haystack)
            if is_prop_tax and amt < 0:
                property_tax_usd += abs(amt)
            elif flow == "expense" and amt < 0 and (
                re.search(r"\b(charit|donat|giving|philanthrop)\b", f"{cat_slug} {cat_name}")
            ):
                charitable_cash_usd += abs(amt)

        for t in expanded_txs:
            tx_dt = str(t.get("tx_date") or "")
            if not (tx_dt.startswith(yr_prefix) or tx_dt.startswith(next_yr_prefix)):
                continue
            amt = float(t.get("amount_usd") or 0.0)
            flow = str(t.get("flow_kind") or "expense")
            scope = str(t.get("entity_scope") or "personal")
            cat_slug = str(t.get("category_slug") or "").lower()
            cat_name = str(t.get("category_name") or "").lower()
            merchant = scrub_text(str(t.get("merchant_name") or t.get("raw_description") or ""))[:120]
            haystack = f"{merchant} {cat_name} {t.get('memo') or ''}"

            is_prop_tax = _is_property_tax_slice(t, cat_slug, cat_name, haystack)
            if flow != "tax" and not is_prop_tax:
                continue
            jurisdiction = "property" if is_prop_tax else _infer_tax_jurisdiction(haystack)
            kind = "refund" if amt > 0 else "payment"
            if jurisdiction == "property":
                if not tx_dt.startswith(yr_prefix):
                    continue
                assigned_yr, inferred_type = yr, "balance_due"
            else:
                assigned_yr, inferred_type = _classify_tax_tx(
                    tx_dt, kind, haystack, yr, str(t.get("memo") or "")
                )
                if assigned_yr != yr:
                    continue

            if kind == "payment":
                tax_paid_usd += abs(amt)
            else:
                tax_refunds_usd += amt
            tax_payments.append(
                {
                    "tx_date": tx_dt,
                    "amount_usd": round(abs(amt), 2),
                    "kind": kind,
                    "jurisdiction": jurisdiction,
                    "inferred_payment_type": inferred_type,
                    "inferred_tax_year": assigned_yr,
                    "merchant_name": merchant,
                    "entity_scope": scope,
                }
            )

        all_accounts = db.list_accounts(user_id, include_archived=True)
        llc_account_names = [
            scrub_text(str(a.get("name") or ""))[:80]
            for a in all_accounts
            if str(a.get("entity_scope") or "") == "llc" and not a.get("archived")
        ]
        overview = compute_overview(
            all_transactions=all_txs,
            accounts=all_accounts,
            categories=db.list_categories(user_id),
            user_settings=user_settings,
            scope="combined",
            timeframe="full_year",
            year=yr,
        )
        kpis = overview.get("kpis") or {}
        personal_split = (overview.get("entity_split") or {}).get("personal") or {}
        is_sample = bool(overview.get("is_sample_data")) or (
            bool(yr_txs)
            and all(
                str(t.get("source_type") or "").lower() == "sample"
                or str(t.get("tx_fingerprint") or "").startswith("sample:")
                for t in yr_txs
            )
        )
        return {
            "found": True,
            "email": norm_email,
            "tax_year": yr,
            "is_sample_data": is_sample,
            "llc_label": str(user_settings.get("llc_label") or "LLC"),
            "tax_paid_usd": round(tax_paid_usd, 2),
            "tax_refunds_usd": round(tax_refunds_usd, 2),
            "net_tax_outflow_usd": round(tax_paid_usd - tax_refunds_usd, 2),
            "property_tax_usd": round(property_tax_usd, 2),
            "charitable_cash_usd": round(charitable_cash_usd, 2),
            "tax_payments": tax_payments[:60],
            "llc": {
                "gross_inflows_usd": round(llc_gross_inflows_usd, 2),
                "gross_expenses_usd": round(llc_gross_expenses_usd, 2),
                "net_llc_funding_usd": round(float(kpis.get("net_llc_funding_usd") or 0.0), 2),
                "tx_count": llc_tx_count,
                "has_inflows": llc_gross_inflows_usd > 0.0,
                "has_llc_account": len(llc_account_names) > 0,
                "llc_account_names": llc_account_names,
                "ca_800_paid": ca_800_paid,
                "ca_800_paid_date": ca_800_paid_date,
            },
            "personal_baseline_spend_usd": round(float(personal_split.get("baseline_usd") or 0.0), 2),
        }

    @router.get("/api/overview")
    def get_overview(
        request: Request,
        scope: str = Query(default="combined", pattern="^(combined|personal|llc)$"),
        timeframe: str = Query(default="12m", pattern="^(12m|ytd|full_year|month|all|custom)$"),
        year: int | None = Query(default=None),
        month: str = Query(default=""),
        date_from: str = Query(default=""),
        date_to: str = Query(default=""),
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        all_txs = db.list_transactions(user["id"], limit=25000)
        accounts = db.list_accounts(user["id"])
        categories = db.list_categories(user["id"])
        user_settings = db.get_settings(user["id"])
        dup_reviews = db.list_duplicate_reviews(user["id"])
        ref_today = today_in_tz(request_tz(request, user))
        overview = compute_overview(
            all_transactions=all_txs,
            accounts=accounts,
            categories=categories,
            user_settings=user_settings,
            scope=scope,
            timeframe=timeframe,
            year=year,
            month=month,
            date_from=date_from,
            date_to=date_to,
            duplicate_reviews=dup_reviews,
            require_ai_review=dup_review_manager.enabled,
            today=ref_today,
        )
        unreviewed_dups = overview.pop("unreviewed_duplicate_candidates", [])
        if unreviewed_dups and dup_review_manager.enabled:
            overview["triage"]["duplicates_scanning"] = dup_review_manager.schedule_screen(user)
        else:
            overview["triage"]["duplicates_scanning"] = False
        overview["accounts"] = accounts
        overview["categories_master"] = categories
        overview["settings"] = user_settings
        overview["ai_suggestions"] = db.list_ai_suggestions(user["id"])
        return overview

    @router.get("/api/portfolio-context")
    def get_portfolio_context(user: dict[str, Any] = user_dep) -> dict[str, Any]:
        ctx = fetch_portfolio_context(cfg, user["email"])
        return {"portfolio": ctx}

    @router.get("/api/settings")
    def get_settings(user: dict[str, Any] = user_dep) -> dict[str, Any]:
        return {"settings": db.get_settings(user["id"])}

    @router.patch("/api/settings")
    def update_settings(
        body: SettingsUpdateRequest,
        user: dict[str, Any] = user_dep,
    ) -> dict[str, Any]:
        updated = db.update_settings(user["id"], body.model_dump(exclude_unset=True))
        return {"settings": updated}

    return router
