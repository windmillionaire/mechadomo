"""Execution checklist (rebalance plans/actions) and What-If flyer sizing lab routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.portfolio_engine import (
    analyze_whatif_scenario,
    apply_completed_plan_as_interim_snapshots,
    evaluate_wash_sale_risk,
    generate_rebalance_draft,
)
from app.routes.deps import build_full_overview, get_current_user, request_tz
from toolbox_core.tz import today_in_tz, today_iso_in_tz

router = APIRouter()


class RebalanceActionCreateRequest(BaseModel):
    account_id: str | None = None
    account_name: str = ""
    institution: str = ""
    tax_bucket: str = "taxable"
    action: str = "buy"
    ticker: str
    target_ticker: str = ""
    bucket_id: str = ""
    bucket_name: str = ""
    amount_usd: float = Field(gt=0.0)
    est_shares: float | None = None
    est_price_usd: float | None = None
    rationale: str = ""
    tax_note: str = ""
    est_tax_usd: float = Field(default=0.0, ge=0.0)
    wash_sale_warning: bool | None = None
    notes: str = ""


class RebalancePreviewRequest(BaseModel):
    mode: str = Field(default="deploy_cash", pattern="^(deploy_cash|raise_cash|full_tax_aware)$")
    new_cash_usd: float = Field(default=0.0, ge=0.0)
    daf_gift_usd: float = Field(default=0.0, ge=0.0)
    cash_withdraw_usd: float = Field(default=0.0, ge=0.0)
    min_trade_usd: float | None = Field(default=None, ge=0.0)
    pricing_mode: str = Field(default="statement", pattern="^(statement|live)$")


class RebalancePlanCreateRequest(BaseModel):
    title: str = ""
    mode: str = "manual"
    new_cash_usd: float = Field(default=0.0, ge=0.0)
    daf_gift_usd: float = Field(default=0.0, ge=0.0)
    cash_withdraw_usd: float = Field(default=0.0, ge=0.0)
    min_trade_usd: float | None = Field(default=None, ge=0.0)
    pricing_mode: str = "statement"
    empty: bool = True
    summary: dict[str, Any] | None = None
    actions: list[RebalanceActionCreateRequest] = Field(default_factory=list)


class RebalanceActionUpdateRequest(BaseModel):
    account_id: str | None = None
    is_completed: bool | None = None
    executed_amount_usd: float | None = Field(default=None, gt=0.0)
    est_price_usd: float | None = Field(default=None, gt=0.0)
    amount_usd: float | None = Field(default=None, gt=0.0)
    est_tax_usd: float | None = Field(default=None, ge=0.0)
    wash_sale_warning: bool | None = None
    action: str | None = None
    notes: str | None = None
    rationale: str | None = None
    tax_note: str | None = None
    bucket_name: str | None = None
    ticker: str | None = None


class WhatIfAnalyzeRequest(BaseModel):
    ticker: str = Field(..., min_length=1, max_length=16)
    funding_source: str = "new_cash"
    target_account_id: str = ""
    trim_holding_id: str = ""
    sizing_mode: str = "pct_portfolio"
    sizing_value: float = Field(default=1.5, ge=0.0)
    pricing_mode: str = "statement"
    refresh_market: bool = True


class WhatIfSaveRequest(WhatIfAnalyzeRequest):
    id: str = ""
    name: str = ""
    notes: str = Field(default="", max_length=500)
    last_result: dict[str, Any] = Field(default_factory=dict)


class WhatIfUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    notes: str | None = Field(default=None, max_length=500)


class WhatIfPromoteRequest(BaseModel):
    plan_id: str = ""
    ticker: str
    funding_source: str = "new_cash"
    target_account_id: str = ""
    trim_holding_id: str = ""
    trade_usd: float = Field(gt=0.0)
    est_shares: float | None = None
    est_price_usd: float | None = None
    rationale: str = ""
    tax_note: str = ""
    est_funding_tax_usd: float = 0.0
    pricing_mode: str = Field(default="statement", pattern="^(statement|live)$")


# ── Execution Checklist Plans & Deterministic Rebalance Preview ───────────────


@router.post("/api/rebalance/preview")
def preview_rebalance_draft(
    request: Request,
    body: RebalancePreviewRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Read-only deterministic Bogleheads 5/25 & tax-aware rebalance worksheet solver."""
    overview = build_full_overview(
        request.app.state.db,
        request.app.state.market,
        user["id"],
        pricing_mode=body.pricing_mode,
        today=today_in_tz(request_tz(request, user)),
        suite_prefs_db=getattr(request.app.state, "suite_prefs_db", None),
        user_email=str(user.get("email") or ""),
    )
    draft = generate_rebalance_draft(
        overview=overview,
        mode=body.mode,
        new_cash_usd=body.new_cash_usd,
        daf_gift_usd=body.daf_gift_usd,
        cash_withdraw_usd=body.cash_withdraw_usd,
        min_trade_usd=body.min_trade_usd,
    )
    return {"draft": draft}


def _enrich_actions_wash_sale(
    request: Request,
    user: dict[str, Any],
    items: list[dict[str, Any]],
    *,
    pricing_mode: str = "statement",
) -> None:
    if not items:
        return
    overview = build_full_overview(
        request.app.state.db,
        request.app.state.market,
        user["id"],
        pricing_mode=pricing_mode,
        today=today_in_tz(request_tz(request, user)),
        suite_prefs_db=getattr(request.app.state, "suite_prefs_db", None),
        user_email=str(user.get("email") or ""),
    )
    holdings = overview.get("holdings") or []
    planned_loss_sells: set[str] = set()
    for item in items:
        if str(item.get("action") or "").lower() == "sell" and str(item.get("tax_bucket") or "taxable") == "taxable":
            sym = str(item.get("ticker") or "").upper()
            if any(
                h.get("tax_bucket") == "taxable"
                and not h.get("is_cash")
                and str(h.get("ticker") or "").upper() == sym
                and h.get("unrealized_gain_usd") is not None
                and float(h["unrealized_gain_usd"]) < -1.0
                for h in holdings
            ):
                planned_loss_sells.add(sym)

    for item in items:
        flagged, warn_msg = evaluate_wash_sale_risk(
            holdings, item, planned_loss_sell_tickers=planned_loss_sells
        )
        if flagged:
            item["wash_sale_warning"] = True
            if warn_msg and "wash-sale" not in str(item.get("tax_note") or "").lower():
                item["tax_note"] = f"{item.get('tax_note') or ''} · {warn_msg}".strip(" ·")
        elif item.get("wash_sale_warning") is None:
            item["wash_sale_warning"] = False


@router.post("/api/rebalance/plans")
def create_rebalance_plan(
    request: Request,
    body: RebalancePlanCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = request.app.state.db
    today_s = today_iso_in_tz(request_tz(request, user))
    title = body.title.strip() or f"{today_s} — Action Checklist"
    resolved_actions: list[dict[str, Any]] = []
    for act in body.actions or []:
        item = act.model_dump()
        acc_id = str(item.get("account_id") or "").strip()
        if acc_id:
            acc = db.get_account(user["id"], acc_id)
            if acc:
                item["account_id"] = acc["id"]
                if not item.get("account_name"):
                    item["account_name"] = acc["name"]
                if not item.get("institution"):
                    item["institution"] = acc["institution"]
                item["tax_bucket"] = acc["tax_bucket"]
            else:
                item["account_id"] = None
        resolved_actions.append(item)
    _enrich_actions_wash_sale(request, user, resolved_actions, pricing_mode=body.pricing_mode)
    summary = (
        dict(body.summary)
        if isinstance(body.summary, dict)
        else {
            "notes": (
                ["Created as an empty checklist."]
                if not resolved_actions
                else [f"Created checklist with {len(resolved_actions)} item(s)."]
            )
        }
    )
    saved = db.create_rebalance_plan(
        user["id"],
        title=title,
        mode=body.mode or "manual",
        new_cash_usd=body.new_cash_usd,
        daf_gift_usd=body.daf_gift_usd,
        cash_withdraw_usd=body.cash_withdraw_usd,
        min_trade_usd=float(body.min_trade_usd or 0.0),
        pricing_mode=body.pricing_mode,
        summary=summary,
        actions=resolved_actions,
    )
    return {"plan": saved}


@router.get("/api/rebalance/plans")
def list_rebalance_plans(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return {"plans": request.app.state.db.list_rebalance_plans(user["id"])}


@router.post("/api/rebalance/plans/{plan_id}/actions")
def add_rebalance_action(
    request: Request,
    plan_id: str,
    body: RebalanceActionCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    item = body.model_dump()
    acc_id = str(item.get("account_id") or "").strip()
    if acc_id:
        acc = request.app.state.db.get_account(user["id"], acc_id)
        if acc:
            item["account_id"] = acc["id"]
            if not item.get("account_name"):
                item["account_name"] = acc["name"]
            if not item.get("institution"):
                item["institution"] = acc["institution"]
            item["tax_bucket"] = acc["tax_bucket"]
    _enrich_actions_wash_sale(request, user, [item])
    try:
        act = request.app.state.db.add_action_to_plan(user["id"], plan_id, item)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"action": act}


@router.patch("/api/rebalance/actions/{action_id}")
def update_rebalance_action(
    request: Request,
    action_id: str,
    body: RebalanceActionUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = request.app.state.db
    patch = body.model_dump(exclude_none=True)
    for key in ("est_price_usd", "executed_amount_usd"):
        if key in body.model_fields_set:
            patch[key] = getattr(body, key)
    acc_id = patch.pop("account_id", None)
    if acc_id:
        acc = db.get_account(user["id"], str(acc_id))
        if acc:
            patch["account_id"] = acc["id"]
            patch["account_name"] = acc["name"]
            patch["institution"] = acc["institution"]
            patch["tax_bucket"] = acc["tax_bucket"]
    try:
        act = db.update_rebalance_action(user["id"], action_id, patch)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not act:
        raise HTTPException(status_code=404, detail="Action item not found.")
    return {"action": act}


@router.delete("/api/rebalance/actions/{action_id}")
def delete_rebalance_action(
    request: Request,
    action_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    if not request.app.state.db.delete_rebalance_action(user["id"], action_id):
        raise HTTPException(status_code=404, detail="Action item not found.")
    return {"ok": True}


@router.post("/api/rebalance/plans/{plan_id}/apply-interim")
def apply_plan_interim(
    request: Request,
    plan_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        snaps = apply_completed_plan_as_interim_snapshots(
            request.app.state.db, user["id"], plan_id, today=today_in_tz(request_tz(request, user))
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"snapshots": snaps}


@router.delete("/api/rebalance/plans/{plan_id}")
def delete_rebalance_plan(
    request: Request,
    plan_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    if not request.app.state.db.delete_rebalance_plan(user["id"], plan_id):
        raise HTTPException(status_code=404, detail="Rebalance plan not found.")
    return {"ok": True}


# ── What-If / Flyer Sizing Lab ────────────────────────────────────────────────


@router.post("/api/whatif/analyze")
def whatif_analyze(
    request: Request,
    body: WhatIfAnalyzeRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = request.app.state.db
    market = request.app.state.market
    overview = build_full_overview(
        db,
        market,
        user["id"],
        pricing_mode=body.pricing_mode,
        today=today_in_tz(request_tz(request, user)),
        suite_prefs_db=getattr(request.app.state, "suite_prefs_db", None),
        user_email=str(user.get("email") or ""),
    )
    cand_sym = body.ticker.strip().upper()
    held_syms = [h["ticker"].upper() for h in overview["holdings"] if h.get("ticker") and not h.get("is_cash")]
    all_syms = sorted(set(held_syms) | {cand_sym})
    if body.refresh_market:
        cache = market.refresh_symbols(all_syms, force=False, include_analytics=True)
    else:
        cache = market.get_cached(all_syms)
    try:
        result = analyze_whatif_scenario(
            overview=overview,
            target_buckets=overview["target_buckets"],
            policy=overview["policy"],
            market_cache=cache,
            ticker=cand_sym,
            funding_source=body.funding_source,
            target_account_id=body.target_account_id,
            trim_holding_id=body.trim_holding_id,
            sizing_mode=body.sizing_mode,
            sizing_value=body.sizing_value,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"result": result}


@router.get("/api/whatif/scenarios")
def list_whatif(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {"scenarios": request.app.state.db.list_whatif_scenarios(user["id"])}


@router.post("/api/whatif/scenarios")
def save_whatif(
    request: Request,
    body: WhatIfSaveRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    saved = request.app.state.db.save_whatif_scenario(user["id"], body.model_dump())
    return {"scenario": saved}


@router.patch("/api/whatif/scenarios/{scenario_id}")
def update_whatif(
    request: Request,
    scenario_id: str,
    body: WhatIfUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    patch = body.model_dump(exclude_none=True)
    updated = request.app.state.db.update_whatif_scenario(user["id"], scenario_id, patch)
    if not updated:
        raise HTTPException(status_code=404, detail="Scenario not found.")
    return {"scenario": updated}


@router.delete("/api/whatif/scenarios/{scenario_id}")
def delete_whatif(
    request: Request,
    scenario_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    if not request.app.state.db.delete_whatif_scenario(user["id"], scenario_id):
        raise HTTPException(status_code=404, detail="Scenario not found.")
    return {"ok": True}


@router.post("/api/whatif/promote-to-plan")
def promote_whatif_to_plan(
    request: Request,
    body: WhatIfPromoteRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = request.app.state.db
    market = request.app.state.market
    plans = db.list_rebalance_plans(user["id"])
    target_plan = None
    if body.plan_id:
        target_plan = next((p for p in plans if p["id"] == body.plan_id), None)
    if not target_plan:
        target_plan = next((p for p in plans if p["status"] == "active"), None)
    if not target_plan:
        target_plan = db.create_rebalance_plan(
            user["id"],
            title=f"{today_iso_in_tz(request_tz(request, user))} — Action Checklist",
            mode="full_tax_aware",
            new_cash_usd=body.trade_usd if body.funding_source == "new_cash" else 0.0,
            min_trade_usd=250.0,
            pricing_mode=body.pricing_mode,
            summary={"notes": ["Created from What-If Lab."]},
            actions=[],
        )

    acc = db.get_account(user["id"], body.target_account_id) if body.target_account_id else None
    created_actions: list[dict[str, Any]] = []

    # Optional trim sell leg first if funding by trimming an existing holding
    if body.funding_source == "trim_holding" and body.trim_holding_id:
        overview = build_full_overview(
            db,
            market,
            user["id"],
            pricing_mode=body.pricing_mode,
            today=today_in_tz(request_tz(request, user)),
            suite_prefs_db=getattr(request.app.state, "suite_prefs_db", None),
            user_email=str(user.get("email") or ""),
        )
        trim_h = next((h for h in overview["holdings"] if h["id"] == body.trim_holding_id), None)
        if trim_h:
            created_actions.append(
                db.add_action_to_plan(
                    user["id"],
                    target_plan["id"],
                    {
                        "account_id": trim_h["account_id"],
                        "account_name": trim_h["account_name"],
                        "institution": trim_h["institution"],
                        "tax_bucket": trim_h["tax_bucket"],
                        "action": "sell",
                        "ticker": trim_h["ticker"] or trim_h["name"],
                        "target_ticker": body.ticker.upper(),
                        "amount_usd": body.trade_usd,
                        "est_price_usd": trim_h.get("effective_price_usd"),
                        "est_shares": round(body.trade_usd / trim_h["effective_price_usd"], 4)
                        if trim_h.get("effective_price_usd")
                        else None,
                        "rationale": f"Trim {trim_h['ticker'] or trim_h['name']} to fund {body.ticker.upper()} flyer.",
                        "tax_note": body.tax_note or "Verify tax lots before selling.",
                        "est_tax_usd": body.est_funding_tax_usd,
                    },
                )
            )

    flyer_buckets = [b for b in db.list_target_buckets(user["id"]) if b.get("is_flyer_sleeve")]
    fb = flyer_buckets[0] if flyer_buckets else None
    created_actions.append(
        db.add_action_to_plan(
            user["id"],
            target_plan["id"],
            {
                "account_id": acc["id"] if acc else None,
                "account_name": acc["name"] if acc else "Brokerage Account",
                "institution": acc["institution"] if acc else "Brokerage",
                "tax_bucket": acc["tax_bucket"] if acc else "taxable",
                "action": "buy",
                "ticker": body.ticker.upper(),
                "bucket_id": fb["id"] if fb else "",
                "bucket_name": fb["name"] if fb else "Flyers",
                "amount_usd": body.trade_usd,
                "est_shares": body.est_shares,
                "est_price_usd": body.est_price_usd,
                "rationale": body.rationale or f"What-If Lab flyer position in {body.ticker.upper()}.",
                "tax_note": body.tax_note or "New flyer position.",
                "est_tax_usd": 0.0,
            },
        )
    )
    return {"plan": db.get_rebalance_plan(user["id"], target_plan["id"]), "added_actions": created_actions}
