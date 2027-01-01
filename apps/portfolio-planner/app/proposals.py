"""Canonical Proposal Envelope v1 registry and 10s compensating Undo handlers for Portfolio Planner."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.db import Database
from app.portfolio_engine import compute_portfolio_overview, evaluate_wash_sale_risk
from toolbox_core.preferences import SuitePrefsDB, default_finance_defaults
from toolbox_core.proposals import (
    ProposalApplyResult,
    ProposalEnvelope,
    ProposalError,
    ProposalRegistry,
    normalize_proposal,
)

PROPOSAL_FENCE_TAG = "portfolio-proposal"

ALLOWED_PROPOSAL_ACTIONS: frozenset[str] = frozenset(
    {
        "update_targets",
        "update_policy",
        "classify_holding",
        "create_whatif",
        "add_rebalance_action",
        "update_rebalance_action",
        "remove_rebalance_action",
    }
)


@dataclass
class PortfolioProposalContext:
    user_id: str
    db: Database
    user_email: str = ""
    market: Any = None
    suite_prefs_db: Any = None
    today_iso: str = ""
    today_date: date | None = None
    selected_plan_id: str = ""
    pricing_mode: str = "statement"
    proposal_summary: str = ""


class UpdateTargetsPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    buckets: list[dict[str, Any]] = Field(..., min_length=1)


class UpdatePolicyPayload(BaseModel):
    model_config = ConfigDict(extra="allow")


class ClassifyHoldingPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    symbol_key: str = Field(..., min_length=1)
    display_name: str = ""
    asset_kind: str = "etf"
    splits: list[dict[str, Any]] = Field(..., min_length=1)
    expense_ratio_pct: float | None = None
    sector: str = ""


class CreateWhatIfPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    ticker: str = Field(default="")
    name: str = Field(default="")
    funding_source: str = Field(default="new_cash")
    target_account_id: str = Field(default="")
    trim_holding_id: str = Field(default="")
    sizing_mode: str = Field(default="pct_portfolio")
    sizing_value: float = Field(default=1.5)
    notes: str = Field(default="")


class AddRebalanceActionPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    plan_id: str = Field(default="")
    account_id: str = Field(default="")
    account_name: str = Field(default="")
    institution: str = Field(default="")
    tax_bucket: str = Field(default="taxable")
    action: str = Field(default="buy")
    ticker: str = Field(default="")
    target_ticker: str = Field(default="")
    bucket_name: str = Field(default="")
    amount_usd: float = Field(default=0.0)
    est_shares: float | None = None
    est_price_usd: float | None = None
    est_tax_usd: float | None = Field(default=None, ge=0.0)
    wash_sale_warning: bool | None = None
    rationale: str = Field(default="")
    tax_note: str = Field(default="")
    notes: str = Field(default="")


class UpdateRebalanceActionPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    action_id: str = Field(..., min_length=1)


class RemoveRebalanceActionPayload(BaseModel):
    model_config = ConfigDict(extra="allow")
    action_id: str = Field(default="")
    action_ids: list[str] = Field(default_factory=list)


# ── Apply & Compensating Undo Handlers ────────────────────────────────────────


def _apply_update_targets(
    payload: UpdateTargetsPayload, ctx: PortfolioProposalContext
) -> ProposalApplyResult:
    if not payload.buckets:
        raise ProposalError("Proposal has no buckets.", status_code=400)
    previous_buckets = ctx.db.list_target_buckets(ctx.user_id)
    updated = ctx.db.replace_target_buckets(ctx.user_id, payload.buckets)
    return ProposalApplyResult(
        summary=f"Updated {len(updated)} target allocation buckets.",
        undo_payload={"previous_buckets": previous_buckets},
        data={"target_buckets": updated},
        refresh_hints=["overview", "targets"],
    )


def _undo_update_targets(
    undo_payload: dict[str, Any], ctx: PortfolioProposalContext
) -> ProposalApplyResult:
    previous_buckets = undo_payload.get("previous_buckets")
    if not isinstance(previous_buckets, list):
        raise ProposalError("Undo snapshot is missing previous target buckets.", status_code=400)
    restored = ctx.db.restore_target_buckets(ctx.user_id, previous_buckets)
    return ProposalApplyResult(
        summary=f"Restored {len(restored)} previous target buckets.",
        data={"target_buckets": restored},
        refresh_hints=["overview", "targets"],
    )


def _apply_update_policy(
    payload: UpdatePolicyPayload, ctx: PortfolioProposalContext
) -> ProposalApplyResult:
    raw = payload.model_dump()
    previous_policy = ctx.db.get_policy(ctx.user_id)
    updated = ctx.db.update_policy(ctx.user_id, raw)
    return ProposalApplyResult(
        summary="Updated investment policy & guardrails.",
        undo_payload={"previous_policy": previous_policy},
        data={"policy": updated},
        refresh_hints=["overview", "targets", "policy"],
    )


def _undo_update_policy(
    undo_payload: dict[str, Any], ctx: PortfolioProposalContext
) -> ProposalApplyResult:
    previous = undo_payload.get("previous_policy")
    if not isinstance(previous, dict):
        raise ProposalError("Undo snapshot is missing previous policy.", status_code=400)
    restored = ctx.db.update_policy(ctx.user_id, previous)
    return ProposalApplyResult(
        summary="Restored previous investment policy.",
        data={"policy": restored},
        refresh_hints=["overview", "targets", "policy"],
    )


def _apply_classify_holding(
    payload: ClassifyHoldingPayload, ctx: PortfolioProposalContext
) -> ProposalApplyResult:
    buckets = ctx.db.list_target_buckets(ctx.user_id)
    by_slug = {b["slug"].lower(): b["id"] for b in buckets}
    resolved_splits = []
    for sp in payload.splits:
        bid = sp.get("bucket_id") or by_slug.get(str(sp.get("bucket_slug") or "").lower())
        if bid and float(sp.get("weight_pct") or 0) > 0:
            resolved_splits.append({"bucket_id": bid, "weight_pct": float(sp["weight_pct"])})
    if not resolved_splits:
        raise ProposalError(
            "Could not resolve bucket IDs for look-through splits.",
            status_code=400,
        )
    symbol_key = payload.symbol_key.strip().upper()
    existing = ctx.db.list_classifications(ctx.user_id).get(symbol_key)
    saved = ctx.db.upsert_classification(
        ctx.user_id,
        symbol_key=symbol_key,
        display_name=payload.display_name,
        asset_kind=payload.asset_kind or "etf",
        splits=resolved_splits,
        expense_ratio_pct=payload.expense_ratio_pct,
        sector=payload.sector,
        source="ai",
    )
    undo_payload: dict[str, Any] = (
        {"mode": "restore", "symbol_key": symbol_key, "previous": existing}
        if existing
        else {"mode": "delete", "symbol_key": symbol_key}
    )
    return ProposalApplyResult(
        summary=f"Saved look-through classification for {symbol_key}.",
        undo_payload=undo_payload,
        data={"classification": saved},
        refresh_hints=["overview", "holdings"],
    )


def _undo_classify_holding(
    undo_payload: dict[str, Any], ctx: PortfolioProposalContext
) -> ProposalApplyResult:
    symbol_key = str(undo_payload.get("symbol_key") or "").strip().upper()
    mode = str(undo_payload.get("mode") or "").strip().lower()
    if not symbol_key:
        raise ProposalError("Undo snapshot is missing symbol_key.", status_code=400)
    if mode == "delete":
        ctx.db.delete_classification(ctx.user_id, symbol_key)
        return ProposalApplyResult(
            summary=f"Removed classification for {symbol_key}.",
            data={"deleted_symbol_key": symbol_key},
            refresh_hints=["overview", "holdings"],
        )
    prev = undo_payload.get("previous")
    if not isinstance(prev, dict):
        raise ProposalError("Undo snapshot is missing previous classification.", status_code=400)
    restored = ctx.db.upsert_classification(
        ctx.user_id,
        symbol_key=symbol_key,
        display_name=str(prev.get("display_name") or ""),
        asset_kind=str(prev.get("asset_kind") or "etf"),
        splits=list(prev.get("splits") or []),
        expense_ratio_pct=prev.get("expense_ratio_pct"),
        sector=str(prev.get("sector") or ""),
        source=str(prev.get("source") or "user"),
    )
    return ProposalApplyResult(
        summary=f"Restored previous classification for {symbol_key}.",
        data={"classification": restored},
        refresh_hints=["overview", "holdings"],
    )


def _apply_create_whatif(
    payload: CreateWhatIfPayload, ctx: PortfolioProposalContext
) -> ProposalApplyResult:
    raw = payload.model_dump()
    existing_id = str(raw.get("id") or "").strip()
    previous = ctx.db.get_whatif_scenario(ctx.user_id, existing_id) if existing_id else None
    scenario = ctx.db.save_whatif_scenario(ctx.user_id, raw)
    undo_payload: dict[str, Any] = (
        {"mode": "restore", "scenario_id": scenario["id"], "previous": previous}
        if previous is not None
        else {"mode": "delete", "scenario_id": scenario["id"], "name": scenario["name"]}
    )
    return ProposalApplyResult(
        summary=f'Saved What-If scenario "{scenario["name"]}".',
        undo_payload=undo_payload,
        data={"scenario": scenario},
        refresh_hints=["whatif"],
    )


def _undo_create_whatif(
    undo_payload: dict[str, Any], ctx: PortfolioProposalContext
) -> ProposalApplyResult:
    mode = str(undo_payload.get("mode") or "").strip().lower()
    sid = str(undo_payload.get("scenario_id") or "").strip()
    if not sid:
        raise ProposalError("Undo snapshot is missing scenario_id.", status_code=400)
    if mode == "delete":
        ctx.db.delete_whatif_scenario(ctx.user_id, sid)
        return ProposalApplyResult(
            summary=f'Removed What-If scenario "{undo_payload.get("name") or sid}".',
            data={"deleted_scenario_id": sid},
            refresh_hints=["whatif"],
        )
    prev = undo_payload.get("previous")
    if not isinstance(prev, dict):
        raise ProposalError("Undo snapshot is missing previous What-If scenario.", status_code=400)
    restored = ctx.db.save_whatif_scenario(ctx.user_id, prev)
    return ProposalApplyResult(
        summary=f'Restored What-If scenario "{restored["name"]}".',
        data={"scenario": restored},
        refresh_hints=["whatif"],
    )


def _resolve_context_overview_and_policy(
    ctx: PortfolioProposalContext,
) -> tuple[dict[str, Any], dict[str, Any]]:
    latest = ctx.db.get_latest_snapshots_per_account(ctx.user_id)
    all_snaps = ctx.db.list_snapshots(ctx.user_id)
    buckets = ctx.db.list_target_buckets(ctx.user_id)
    classifications = ctx.db.list_classifications(ctx.user_id)
    policy = dict(ctx.db.get_policy(ctx.user_id))

    if isinstance(ctx.suite_prefs_db, SuitePrefsDB) and ctx.user_email.strip():
        ov_pref = ctx.suite_prefs_db.get_app_override(ctx.user_email, "portfolio")
        vals = ov_pref.get("values") if isinstance(ov_pref, Mapping) else None
        sync_enabled = bool(vals["sync_suite_tax_rates"]) if isinstance(vals, Mapping) and "sync_suite_tax_rates" in vals else True
        if sync_enabled:
            prefs = ctx.suite_prefs_db.get_prefs(ctx.user_email)
            fin = {**default_finance_defaults(), **dict(prefs.get("finance_defaults") or {})}
            if fin.get("ltcg_rate_pct") is not None:
                policy["default_ltcg_rate_pct"] = float(fin["ltcg_rate_pct"])
            if fin.get("stcg_rate_pct") is not None:
                policy["default_stcg_rate_pct"] = float(fin["stcg_rate_pct"])

    symbols = sorted(
        {
            h["ticker"].upper()
            for entry in latest
            for h in entry["holdings"]
            if h.get("ticker") and not h.get("is_cash")
        }
    )
    market_cache = ctx.market.get_cached(symbols) if (ctx.market is not None and symbols) else {}
    overview = compute_portfolio_overview(
        latest_account_snaps=latest,
        all_snapshots=all_snaps,
        target_buckets=buckets,
        classifications=classifications,
        policy=policy,
        market_cache=market_cache,
        pricing_mode="live" if ctx.pricing_mode == "live" else "statement",
        today=ctx.today_date,
    )
    return overview, policy


def _apply_add_rebalance_action(
    payload: AddRebalanceActionPayload, ctx: PortfolioProposalContext
) -> ProposalApplyResult:
    plans = ctx.db.list_rebalance_plans(ctx.user_id)
    preferred_plan_id = str(payload.plan_id or ctx.selected_plan_id or "").strip()
    plan = next((p for p in plans if p["id"] == preferred_plan_id), None) if preferred_plan_id else None
    if not plan:
        plan = next((p for p in plans if p["status"] == "active"), None)
    created_plan_id = ""
    if not plan:
        today_str = ctx.today_iso or "Today"
        plan = ctx.db.create_rebalance_plan(
            ctx.user_id,
            title=f"{today_str} — Advisor Action Checklist",
            mode="full_tax_aware",
            new_cash_usd=0.0,
            min_trade_usd=250.0,
            pricing_mode="live" if ctx.pricing_mode == "live" else "statement",
            summary={"notes": ["Created from AI Advisor proposal."]},
            actions=[],
        )
        created_plan_id = plan["id"]

    acc = ctx.db.get_account(ctx.user_id, payload.account_id) if payload.account_id else None
    action_side = str(payload.action or "buy").strip().lower()
    ticker_up = payload.ticker.strip().upper()
    tax_bucket = acc["tax_bucket"] if acc else (payload.tax_bucket or "taxable")
    amount_usd = float(payload.amount_usd or 0.0)
    tax_note = str(payload.tax_note or "").strip()
    est_tax_usd = round(max(0.0, float(payload.est_tax_usd)), 2) if payload.est_tax_usd is not None else 0.0
    wash_sale_warning = bool(payload.wash_sale_warning) if payload.wash_sale_warning is not None else False

    overview, policy = _resolve_context_overview_and_policy(ctx)
    holdings = overview.get("holdings") or []

    # Estimate capital gains tax on taxable sells when not explicitly provided
    if payload.est_tax_usd is None and action_side == "sell" and tax_bucket == "taxable" and ticker_up and amount_usd > 0:
        ltcg_rate = float(policy.get("default_ltcg_rate_pct") or 15.0) / 100.0
        stcg_rate = float(policy.get("default_stcg_rate_pct") or 32.0) / 100.0
        matching_lots = [
            h
            for h in holdings
            if not h.get("is_cash")
            and str(h.get("tax_bucket") or "taxable") == "taxable"
            and str(h.get("ticker") or "").strip().upper() == ticker_up
            and (not acc or h.get("account_id") == acc["id"])
            and h.get("unrealized_gain_usd") is not None
            and float(h.get("effective_value_usd") or 0.0) > 0
        ]
        if matching_lots:
            rem = amount_usd
            calc_tax = 0.0
            for lot in sorted(
                matching_lots,
                key=lambda h: (
                    1 if h.get("has_short_term_lots") else 0,
                    float(h["unrealized_gain_usd"]) / max(1.0, float(h["effective_value_usd"])),
                ),
            ):
                if rem <= 0:
                    break
                val = float(lot["effective_value_usd"])
                sell_slice = min(rem, val)
                rem -= sell_slice
                prop_gain = float(lot["unrealized_gain_usd"]) * (sell_slice / val)
                if prop_gain > 0:
                    rate = stcg_rate if lot.get("has_short_term_lots") else ltcg_rate
                    calc_tax += prop_gain * rate
            est_tax_usd = round(max(0.0, calc_tax), 2)
            if est_tax_usd > 0 and not tax_note:
                tax_note = f"Est. ${est_tax_usd:,.0f} capital gains tax."

    # Cross-account IRA/Roth 30-day wash-sale check
    planned_loss_sells: set[str] = set()
    for existing_act in plan.get("actions") or []:
        if (
            str(existing_act.get("action") or "").lower() == "sell"
            and str(existing_act.get("tax_bucket") or "taxable") == "taxable"
        ):
            e_sym = str(existing_act.get("ticker") or "").strip().upper()
            if any(
                h.get("tax_bucket") == "taxable"
                and not h.get("is_cash")
                and str(h.get("ticker") or "").strip().upper() == e_sym
                and h.get("unrealized_gain_usd") is not None
                and float(h["unrealized_gain_usd"]) < -1.0
                for h in holdings
            ):
                planned_loss_sells.add(e_sym)
    if action_side == "sell" and tax_bucket == "taxable" and ticker_up:
        if any(
            h.get("tax_bucket") == "taxable"
            and not h.get("is_cash")
            and str(h.get("ticker") or "").strip().upper() == ticker_up
            and h.get("unrealized_gain_usd") is not None
            and float(h["unrealized_gain_usd"]) < -1.0
            for h in holdings
        ):
            planned_loss_sells.add(ticker_up)

    flagged, warn_msg = evaluate_wash_sale_risk(
        holdings,
        {"action": action_side, "ticker": ticker_up, "tax_bucket": tax_bucket},
        planned_loss_sell_tickers=planned_loss_sells,
    )
    if flagged:
        wash_sale_warning = True
        if warn_msg and "wash-sale" not in tax_note.lower():
            tax_note = f"{tax_note} · {warn_msg}".strip(" ·")

    created = ctx.db.add_action_to_plan(
        ctx.user_id,
        plan["id"],
        {
            "account_id": acc["id"] if acc else None,
            "account_name": acc["name"] if acc else (payload.account_name or "Brokerage"),
            "institution": acc["institution"] if acc else payload.institution,
            "tax_bucket": tax_bucket,
            "action": action_side,
            "ticker": ticker_up,
            "target_ticker": payload.target_ticker.strip().upper(),
            "bucket_name": payload.bucket_name,
            "amount_usd": amount_usd,
            "est_shares": payload.est_shares,
            "est_price_usd": payload.est_price_usd,
            "rationale": payload.rationale or ctx.proposal_summary,
            "tax_note": tax_note,
            "est_tax_usd": est_tax_usd,
            "wash_sale_warning": wash_sale_warning,
            "notes": payload.notes,
        },
    )
    return ProposalApplyResult(
        summary=f"Added {created['action'].upper()} {created['ticker'] or 'trade'} to execution checklist.",
        undo_payload={
            "action_id": created["id"],
            "created_plan_id": created_plan_id,
        },
        data={"action": created, "plan_id": plan["id"]},
        refresh_hints=["rebalance"],
    )


def _undo_add_rebalance_action(
    undo_payload: dict[str, Any], ctx: PortfolioProposalContext
) -> ProposalApplyResult:
    action_id = str(undo_payload.get("action_id") or "").strip()
    if not action_id:
        raise ProposalError("Undo snapshot is missing action_id.", status_code=400)
    deleted = ctx.db.delete_rebalance_action(ctx.user_id, action_id)
    created_plan_id = str(undo_payload.get("created_plan_id") or "").strip()
    if created_plan_id:
        plan = ctx.db.get_rebalance_plan(ctx.user_id, created_plan_id)
        if plan and not plan.get("actions"):
            ctx.db.delete_rebalance_plan(ctx.user_id, created_plan_id)
    return ProposalApplyResult(
        summary="Removed checklist action item.",
        data={"deleted": deleted, "action_id": action_id},
        refresh_hints=["rebalance"],
    )


def _apply_update_rebalance_action(
    payload: UpdateRebalanceActionPayload, ctx: PortfolioProposalContext
) -> ProposalApplyResult:
    raw = payload.model_dump()
    action_id = payload.action_id.strip()
    if not action_id:
        raise ProposalError("Proposal is missing action_id.", status_code=400)
    previous = ctx.db.get_rebalance_action(ctx.user_id, action_id)
    if not previous:
        raise ProposalError("Checklist action item not found.", status_code=404)
    patch: dict[str, Any] = {}
    for k in (
        "ticker",
        "action",
        "amount_usd",
        "rationale",
        "tax_note",
        "bucket_name",
        "notes",
        "is_completed",
        "executed_amount_usd",
    ):
        if k in raw and raw[k] is not None:
            patch[k] = raw[k]
    if raw.get("account_id"):
        acc = ctx.db.get_account(ctx.user_id, str(raw["account_id"]))
        if acc:
            patch["account_id"] = acc["id"]
            patch["account_name"] = acc["name"]
            patch["institution"] = acc["institution"]
            patch["tax_bucket"] = acc["tax_bucket"]
    updated_act = ctx.db.update_rebalance_action(ctx.user_id, action_id, patch)
    if not updated_act:
        raise ProposalError("Checklist action item not found.", status_code=404)
    return ProposalApplyResult(
        summary=f"Updated checklist action {updated_act['ticker'] or action_id}.",
        undo_payload={"action_id": action_id, "previous": previous},
        data={"action": updated_act},
        refresh_hints=["rebalance"],
    )


def _undo_update_rebalance_action(
    undo_payload: dict[str, Any], ctx: PortfolioProposalContext
) -> ProposalApplyResult:
    action_id = str(undo_payload.get("action_id") or "").strip()
    prev = undo_payload.get("previous")
    if not action_id or not isinstance(prev, dict):
        raise ProposalError("Undo snapshot is missing previous checklist action.", status_code=400)
    restore_keys = (
        "ticker",
        "action",
        "amount_usd",
        "est_shares",
        "est_price_usd",
        "rationale",
        "tax_note",
        "bucket_name",
        "notes",
        "is_completed",
        "executed_amount_usd",
        "account_id",
        "account_name",
        "institution",
        "tax_bucket",
    )
    patch = {k: prev.get(k) for k in restore_keys if k in prev}
    restored = ctx.db.update_rebalance_action(ctx.user_id, action_id, patch)
    if not restored:
        raise ProposalError("Could not restore checklist action item.", status_code=404)
    return ProposalApplyResult(
        summary=f"Restored previous checklist action {restored['ticker'] or action_id}.",
        data={"action": restored},
        refresh_hints=["rebalance"],
    )


def _apply_remove_rebalance_action(
    payload: RemoveRebalanceActionPayload, ctx: PortfolioProposalContext
) -> ProposalApplyResult:
    raw_ids: list[str] = []
    if payload.action_id.strip():
        raw_ids.append(payload.action_id.strip())
    for item in payload.action_ids:
        clean = str(item or "").strip()
        if clean:
            raw_ids.append(clean)
    unique_ids = list(dict.fromkeys(raw_ids))
    if not unique_ids:
        raise ProposalError("Proposal is missing action_id or action_ids.", status_code=400)
    snapshots: list[dict[str, Any]] = []
    for aid in unique_ids:
        existing = ctx.db.get_rebalance_action(ctx.user_id, aid)
        if existing:
            snapshots.append(existing)
    removed = [aid for aid in unique_ids if ctx.db.delete_rebalance_action(ctx.user_id, aid)]
    if not removed:
        raise ProposalError(
            "Checklist action item(s) not found (may already be removed).",
            status_code=404,
        )
    return ProposalApplyResult(
        summary=f"Removed {len(removed)} checklist action item(s).",
        undo_payload={"removed_actions": [s for s in snapshots if s["id"] in removed]},
        data={"removed_action_ids": removed},
        refresh_hints=["rebalance"],
    )


def _undo_remove_rebalance_action(
    undo_payload: dict[str, Any], ctx: PortfolioProposalContext
) -> ProposalApplyResult:
    removed_actions = undo_payload.get("removed_actions")
    if not isinstance(removed_actions, list) or not removed_actions:
        raise ProposalError("Undo snapshot is missing removed checklist actions.", status_code=400)
    restored = ctx.db.restore_rebalance_actions(ctx.user_id, removed_actions)
    return ProposalApplyResult(
        summary=f"Restored {len(restored)} removed checklist action item(s).",
        data={"restored_actions": restored},
        refresh_hints=["rebalance"],
    )


class PortfolioProposalRegistry(ProposalRegistry):
    """ProposalRegistry subclass binding proposal_summary and legacy response keys."""

    @staticmethod
    def _coerce_proposal(
        proposal: Mapping[str, Any] | ProposalEnvelope,
    ) -> Mapping[str, Any] | ProposalEnvelope:
        if isinstance(proposal, Mapping) and not proposal.get("action") and proposal.get("proposal_type"):
            return {**proposal, "action": proposal["proposal_type"]}
        return proposal

    @staticmethod
    def _bind_context(proposal: Mapping[str, Any] | ProposalEnvelope, context: Any) -> Any:
        if not isinstance(context, PortfolioProposalContext):
            return context
        if isinstance(proposal, ProposalEnvelope):
            raw_summary = proposal.summary
        elif isinstance(proposal, Mapping):
            raw_summary = str(proposal.get("summary") or "")
        else:
            return context
        return replace(context, proposal_summary=raw_summary or context.proposal_summary)

    def apply_one(
        self,
        proposal: Mapping[str, Any] | ProposalEnvelope,
        *,
        context: Any = None,
        now: datetime | None = None,
        raise_on_error: bool = True,
    ) -> dict[str, Any]:
        coerced = self._coerce_proposal(proposal)
        res = super().apply_one(
            coerced,
            context=self._bind_context(coerced, context),
            now=now,
            raise_on_error=raise_on_error,
        )
        if res.get("ok") and isinstance(res.get("data"), dict) and "result" not in res["data"]:
            res["data"]["result"] = dict(res["data"])
        return res

    def undo_applied(
        self,
        proposal: Mapping[str, Any] | ProposalEnvelope,
        *,
        context: Any = None,
        now: datetime | None = None,
        window_seconds: float | None = None,
    ) -> dict[str, Any]:
        coerced = self._coerce_proposal(proposal)
        return super().undo_applied(
            coerced,
            context=self._bind_context(coerced, context),
            now=now,
            window_seconds=window_seconds,
        )


def build_proposal_registry(*, undo_window_seconds: float = 10.0) -> PortfolioProposalRegistry:
    """Create the canonical Portfolio Planner ProposalRegistry with 10s compensating Undo."""
    registry = PortfolioProposalRegistry(
        app_key="portfolio",
        fence_tag=PROPOSAL_FENCE_TAG,
        undo_window_seconds=undo_window_seconds,
    )

    registry.register(
        "update_targets",
        schema=UpdateTargetsPayload,
        description="Replace or update the user's target asset allocation buckets.",
        apply_fn=_apply_update_targets,
        undo_fn=_undo_update_targets,
        risk="medium",
        refresh_hints=("overview", "targets"),
    )
    registry.register(
        "update_policy",
        schema=UpdatePolicyPayload,
        description="Update investment policy guardrails, planning profile, outside assets, or IPS notes.",
        apply_fn=_apply_update_policy,
        undo_fn=_undo_update_policy,
        risk="low",
        refresh_hints=("overview", "targets", "policy"),
    )
    registry.register(
        "classify_holding",
        schema=ClassifyHoldingPayload,
        description="Save look-through allocation splits for a security symbol.",
        apply_fn=_apply_classify_holding,
        undo_fn=_undo_classify_holding,
        risk="low",
        refresh_hints=("overview", "holdings"),
    )
    registry.register(
        "create_whatif",
        schema=CreateWhatIfPayload,
        description="Save a What-If position sizing scenario.",
        apply_fn=_apply_create_whatif,
        undo_fn=_undo_create_whatif,
        risk="low",
        refresh_hints=("whatif",),
    )
    registry.register(
        "add_rebalance_action",
        schema=AddRebalanceActionPayload,
        description="Add a trade or action item to the active execution checklist.",
        apply_fn=_apply_add_rebalance_action,
        undo_fn=_undo_add_rebalance_action,
        risk="low",
        refresh_hints=("rebalance",),
    )
    registry.register(
        "update_rebalance_action",
        schema=UpdateRebalanceActionPayload,
        description="Modify an existing item on the active execution checklist.",
        apply_fn=_apply_update_rebalance_action,
        undo_fn=_undo_update_rebalance_action,
        risk="low",
        refresh_hints=("rebalance",),
    )
    registry.register(
        "remove_rebalance_action",
        schema=RemoveRebalanceActionPayload,
        description="Remove one or more items from the active execution checklist.",
        apply_fn=_apply_remove_rebalance_action,
        undo_fn=_undo_remove_rebalance_action,
        risk="medium",
        refresh_hints=("rebalance",),
    )
    return registry


def ensure_canonical_envelope(prop: dict[str, Any]) -> dict[str, Any]:
    """Normalize a stored or incoming portfolio proposal while preserving legacy ``proposal_type``."""
    raw = dict(prop)
    if not raw.get("action") and raw.get("proposal_type"):
        raw["action"] = raw["proposal_type"]
    env = normalize_proposal(raw)
    env["proposal_type"] = env["action"]
    for extra_key in ("thread_id", "message_id", "user_id", "created_at"):
        if extra_key in prop and extra_key not in env:
            env[extra_key] = prop[extra_key]
    return env
