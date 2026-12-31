"""Overview, internal sibling context bridge, Portfolio Planner bridge, and user settings routes."""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from app.analytics import (
    classify_tax_tx as _classify_tax_tx,
)
from app.analytics import (
    compute_overview,
    compute_tax_payment_schedule,
    expand_split_transactions,
    is_property_tax_slice,
)
from app.analytics import (
    infer_tax_jurisdiction as _infer_tax_jurisdiction,
)
from app.parsers import scrub_text
from app.portfolio_bridge import fetch_portfolio_context
from app.routes.deps import AppDeps, request_tz
from toolbox_core.bridges import verify_internal_bridge_request
from toolbox_core.tz import today_in_tz


class SettingsUpdateRequest(BaseModel):
    opaque_threshold_usd: float | None = Field(default=None, ge=0.0, le=100000.0)
    llc_label: str | None = Field(default=None, max_length=40)
    life_notes: str | None = Field(default=None, max_length=16000)


__all__ = ["_classify_tax_tx", "_infer_tax_jurisdiction", "SettingsUpdateRequest", "build_overview_router"]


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
        user_id = user["id"]
        all_txs = db.list_transactions(user_id, limit=25000)
        expanded_txs = expand_split_transactions(all_txs)
        yr_txs = [t for t in expanded_txs if str(t.get("tx_date") or "").startswith(yr_prefix)]
        user_settings = db.get_settings(user_id)

        property_tax_usd = 0.0
        charitable_cash_usd = 0.0
        llc_gross_inflows_usd = 0.0
        llc_gross_expenses_usd = 0.0
        llc_tx_count = 0
        ca_800_paid = False
        ca_800_paid_date = ""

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

            is_prop_tax = is_property_tax_slice(t, cat_slug, cat_name, haystack)
            if is_prop_tax and amt < 0:
                property_tax_usd += abs(amt)
            elif flow == "expense" and amt < 0 and (
                re.search(r"\b(charit|donat|giving|philanthrop)\b", f"{cat_slug} {cat_name}")
            ):
                charitable_cash_usd += abs(amt)

        tax_sched = compute_tax_payment_schedule(expanded_txs, yr)
        tax_paid_usd = float(tax_sched["paid_usd"])
        tax_refunds_usd = float(tax_sched["refunds_usd"])
        tax_payments = list(tax_sched["raw_payments"])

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
        all_accounts = db.list_accounts(user["id"], include_archived=True)
        accounts = [a for a in all_accounts if not a.get("archived")]
        archived_accounts = [a for a in all_accounts if a.get("archived")]
        imports = db.list_imports(user["id"], limit=500)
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
            imports=imports,
            archived_accounts_count=len(archived_accounts),
        )
        unreviewed_dups = overview.pop("unreviewed_duplicate_candidates", [])
        if unreviewed_dups and dup_review_manager.enabled:
            overview["triage"]["duplicates_scanning"] = dup_review_manager.schedule_screen(user)
        else:
            overview["triage"]["duplicates_scanning"] = False
        overview["accounts"] = accounts
        overview["archived_accounts"] = archived_accounts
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
