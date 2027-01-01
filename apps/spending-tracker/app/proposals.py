"""Spending Tracker canonical AI proposal registry with 10-second compensating Undo."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.db import Database
from app.parsers import is_generic_rule_pattern, validate_safe_regex
from toolbox_core.proposals import (
    DEFAULT_UNDO_WINDOW_SECONDS,
    ProposalApplyResult,
    ProposalEnvelope,
    ProposalError,
    ProposalRegistry,
)


@dataclass
class SpendingProposalContext:
    db: Database
    user_id: str
    reapply_rules_fn: Callable[[Database, str], int]


class CreateCategoryPayload(BaseModel):
    name: str = ""
    entity_scope: str = "personal"
    color: str = "#64748b"
    slug: str = ""
    tx_ids: list[str] = Field(default_factory=list)
    merchant_keys: list[str] = Field(default_factory=list)


class RenameCategoryPayload(BaseModel):
    category_slug: str = ""
    old_name: str = ""
    new_name: str = ""
    name: str = ""
    color: str = ""


class CreateRulePayload(BaseModel):
    pattern: str = ""
    match_type: str = "contains"
    account_scope: str = "any"
    clean_merchant: str = ""
    category_slug: str = ""
    flow_kind: str = ""
    entity_scope: str = ""
    is_one_off: bool | None = None
    apply_to_existing: bool = True


class RecategorizeTransactionsPayload(BaseModel):
    tx_ids: list[str] = Field(default_factory=list)
    merchant_keys: list[str] = Field(default_factory=list)
    category_slug: str = ""
    flow_kind: str = ""
    entity_scope: str = ""
    is_one_off: bool | None = None
    memo: str = ""


class FlagOneOffsPayload(BaseModel):
    tx_ids: list[str] = Field(default_factory=list)
    is_one_off: bool = True
    memo: str = ""


class UpdateLifeNotesPayload(BaseModel):
    notes: str = ""
    mode: str = "append"


def _valid_hex_color(raw: Any, fallback: str = "#64748b") -> str:
    s = str(raw or "").strip()
    if len(s) == 7 and s.startswith("#") and all(ch in "0123456789abcdefABCDEF" for ch in s[1:]):
        return s.lower()
    return fallback


def _resolve_category(all_cats: list[dict[str, Any]], ref: str) -> dict[str, Any] | None:
    key = str(ref or "").strip()
    if not key:
        return None
    for c in all_cats:
        if c.get("slug") == key:
            return c
    key_lower = key.lower()
    for c in all_cats:
        if str(c.get("name") or "").strip().lower() == key_lower:
            return c
    return None


def _partition_proposal_tx_ids(
    db: Database,
    user_id: str,
    raw_tx_ids: list[str],
    raw_merchant_keys: list[str],
) -> tuple[list[str], list[str], list[str]]:
    """Resolve non-split target tx_ids while separating synthetic ``::split:`` IDs and split parents.

    Returns ``(eligible_tx_ids, synthetic_split_ids, skipped_split_parent_ids)``.
    """
    clean_raw = list(dict.fromkeys(str(x).strip() for x in raw_tx_ids if str(x).strip()))
    synthetic_split_ids = [tid for tid in clean_raw if "::split:" in tid]
    direct_ids = [tid for tid in clean_raw if "::split:" not in tid]

    mkeys = {str(x).strip().upper() for x in raw_merchant_keys if str(x).strip()}
    skipped_parent_ids: list[str] = []
    candidate_ids: list[str] = list(direct_ids)
    if direct_ids:
        direct_split_parents = db.get_split_transaction_ids(user_id, direct_ids)
        if direct_split_parents:
            skipped_parent_ids.extend(tid for tid in direct_ids if tid in direct_split_parents)
            candidate_ids = [tid for tid in direct_ids if tid not in direct_split_parents]

    if mkeys:
        all_txs = db.list_transactions(user_id, limit=25000)
        for t in all_txs:
            if (t.get("merchant_key") or "").upper() not in mkeys:
                continue
            if t.get("is_split") or t.get("splits"):
                skipped_parent_ids.append(str(t["id"]))
            else:
                candidate_ids.append(str(t["id"]))

    return (
        list(dict.fromkeys(candidate_ids)),
        list(dict.fromkeys(synthetic_split_ids)),
        list(dict.fromkeys(skipped_parent_ids)),
    )


_TX_SNAPSHOT_FIELDS = (
    "merchant_name",
    "category_id",
    "flow_kind",
    "entity_scope",
    "is_one_off",
    "memo",
    "triage_reviewed",
    "manual_lock",
    "categorized_by",
)


def _tx_snapshot_from_row(tx: dict[str, Any]) -> dict[str, Any]:
    snap: dict[str, Any] = {"id": tx["id"]}
    for field in _TX_SNAPSHOT_FIELDS:
        val = tx.get(field)
        if field in {"is_one_off", "triage_reviewed", "manual_lock"}:
            snap[field] = bool(val)
        else:
            snap[field] = val
    return snap


class SpendingProposalRegistry(ProposalRegistry):
    """ProposalRegistry subclass preserving legacy detail/applied_count/proposal_id response keys."""

    @staticmethod
    def _coerce_proposal(
        proposal: Mapping[str, Any] | ProposalEnvelope,
    ) -> Mapping[str, Any] | ProposalEnvelope:
        if isinstance(proposal, Mapping) and not proposal.get("action") and proposal.get("proposal_type"):
            return {**proposal, "action": proposal["proposal_type"]}
        return proposal

    def apply_one(
        self,
        proposal: Mapping[str, Any] | ProposalEnvelope,
        *,
        context: Any = None,
        now: datetime | None = None,
        raise_on_error: bool = True,
    ) -> dict[str, Any]:
        coerced = self._coerce_proposal(proposal)
        res = super().apply_one(coerced, context=context, now=now, raise_on_error=raise_on_error)
        if res.get("ok") and isinstance(res.get("data"), dict) and "detail" not in res["data"]:
            res["data"]["detail"] = str(res.get("summary") or "")
        return res

    def apply_batch(
        self,
        proposals: Sequence[Mapping[str, Any] | ProposalEnvelope],
        *,
        context: Any = None,
        now: datetime | None = None,
        stop_on_error: bool = False,
    ) -> dict[str, Any]:
        coerced = [self._coerce_proposal(p) for p in proposals]
        out = super().apply_batch(coerced, context=context, now=now, stop_on_error=stop_on_error)
        out["applied_count"] = len(out.get("applied") or [])
        out["failed_count"] = len(out.get("failed") or [])
        for entry in out.get("results") or []:
            if isinstance(entry, dict) and "proposal_id" not in entry:
                prop = entry.get("proposal")
                if isinstance(prop, Mapping) and prop.get("id"):
                    entry["proposal_id"] = str(prop["id"])
        return out

    def undo_applied(
        self,
        proposal: Mapping[str, Any] | ProposalEnvelope,
        *,
        context: Any = None,
        now: datetime | None = None,
        window_seconds: float | None = None,
    ) -> dict[str, Any]:
        coerced = self._coerce_proposal(proposal)
        return super().undo_applied(coerced, context=context, now=now, window_seconds=window_seconds)


def build_proposal_registry(
    *,
    undo_window_seconds: float = DEFAULT_UNDO_WINDOW_SECONDS,
) -> SpendingProposalRegistry:
    registry = SpendingProposalRegistry(
        app_key="spending",
        fence_tag="spending-proposal",
        undo_window_seconds=undo_window_seconds,
    )

    # 1. create_category
    def _apply_create_category(
        payload: CreateCategoryPayload,
        ctx: SpendingProposalContext,
    ) -> ProposalApplyResult:
        name = payload.name.strip()[:80]
        if len(name) < 2:
            raise ProposalError(
                "Proposal category name must be at least 2 characters.",
                status_code=400,
            )
        scope = "llc" if payload.entity_scope.strip().lower() == "llc" else "personal"
        req_slug = payload.slug.strip()
        all_cats = ctx.db.list_categories(ctx.user_id)
        existing = (
            (_resolve_category(all_cats, req_slug) if req_slug else None)
            or next(
                (
                    c
                    for c in all_cats
                    if c["entity_scope"] == scope and c["name"].strip().lower() == name.lower()
                ),
                None,
            )
        )
        created_new = False
        if existing:
            cat = existing
            created_verb = f"Using existing category '{cat['name']}'"
        else:
            cat = ctx.db.create_category(
                ctx.user_id,
                name=name,
                entity_scope=scope,
                color=_valid_hex_color(payload.color),
                slug=req_slug,
            )
            created_new = True
            created_verb = f"Created category '{cat['name']}'"

        tx_ids, synthetic_split_ids, skipped_parent_ids = _partition_proposal_tx_ids(
            ctx.db, ctx.user_id, payload.tx_ids, payload.merchant_keys
        )
        skipped_split_count = len(synthetic_split_ids) + len(skipped_parent_ids)
        if not created_new and not tx_ids and skipped_split_count > 0:
            raise ProposalError(
                "Split transaction legs cannot be edited by proposals — open the parent row in the Split Transaction modal on the Transactions tab.",
                status_code=400,
            )
        snapshots = ctx.db.get_transactions_by_ids(ctx.user_id, tx_ids)
        moved = 0
        if tx_ids:
            moved = ctx.db.bulk_update_transactions(
                ctx.user_id,
                tx_ids,
                {"category_id": cat["id"], "entity_scope": scope, "triage_reviewed": True},
                mark_manual=True,
            )
        skip_suffix = (
            f" (skipped {skipped_split_count} split row(s) — edit via Split modal)"
            if skipped_split_count > 0
            else ""
        )
        detail = (
            f"{created_verb} and moved {moved} transaction(s){skip_suffix}."
            if moved
            else f"{created_verb}{skip_suffix}."
        )
        return ProposalApplyResult(
            summary=detail,
            undo_payload={
                "created_category_id": cat["id"] if created_new else "",
                "category_name": cat["name"],
                "tx_snapshots": snapshots,
            },
            data={"category": cat, "moved_count": moved, "skipped_split_count": skipped_split_count},
            refresh_hints=["categories", "transactions", "overview"],
        )

    def _undo_create_category(
        undo_payload: dict[str, Any],
        ctx: SpendingProposalContext,
    ) -> ProposalApplyResult:
        restored = ctx.db.restore_transaction_snapshots(
            ctx.user_id,
            list(undo_payload.get("tx_snapshots") or []),
        )
        created_id = str(undo_payload.get("created_category_id") or "").strip()
        cat_name = str(undo_payload.get("category_name") or "category")
        if created_id:
            ctx.db.delete_category(ctx.user_id, created_id)
            summary = f"Removed category '{cat_name}' and restored {restored} transaction(s)." if restored else f"Removed category '{cat_name}'."
        else:
            summary = f"Restored {restored} transaction(s)."
        return ProposalApplyResult(
            summary=summary,
            refresh_hints=["categories", "transactions", "overview"],
        )

    registry.register(
        "create_category",
        schema=CreateCategoryPayload,
        apply_fn=_apply_create_category,
        undo_fn=_undo_create_category,
        description="Create a spending category and optionally move transactions into it.",
        refresh_hints=("categories", "transactions", "overview"),
    )

    # 2. rename_category
    def _apply_rename_category(
        payload: RenameCategoryPayload,
        ctx: SpendingProposalContext,
    ) -> ProposalApplyResult:
        ref = (payload.category_slug or payload.old_name).strip()
        all_cats = ctx.db.list_categories(ctx.user_id)
        cat = _resolve_category(all_cats, ref)
        if not cat:
            raise ProposalError(f"Category '{ref}' not found.", status_code=404)
        new_name = (payload.new_name or payload.name).strip()[:80]
        if len(new_name) < 2:
            raise ProposalError(
                "New category name must be at least 2 characters.",
                status_code=400,
            )
        old_name = cat["name"]
        old_color = cat.get("color") or "#64748b"
        cat_patch: dict[str, Any] = {"name": new_name}
        if payload.color.strip():
            cat_patch["color"] = _valid_hex_color(payload.color, fallback=old_color)
        updated = ctx.db.update_category(ctx.user_id, cat["id"], cat_patch)
        return ProposalApplyResult(
            summary=f"Renamed category '{old_name}' to '{new_name}'.",
            undo_payload={
                "category_id": cat["id"],
                "old_name": old_name,
                "old_color": old_color,
            },
            data={"category": updated},
            refresh_hints=["categories", "overview"],
        )

    def _undo_rename_category(
        undo_payload: dict[str, Any],
        ctx: SpendingProposalContext,
    ) -> ProposalApplyResult:
        cat_id = str(undo_payload.get("category_id") or "").strip()
        old_name = str(undo_payload.get("old_name") or "").strip()
        old_color = str(undo_payload.get("old_color") or "#64748b").strip()
        if cat_id and old_name:
            ctx.db.update_category(ctx.user_id, cat_id, {"name": old_name, "color": old_color})
        return ProposalApplyResult(
            summary=f"Restored category name '{old_name}'.",
            refresh_hints=["categories", "overview"],
        )

    registry.register(
        "rename_category",
        schema=RenameCategoryPayload,
        apply_fn=_apply_rename_category,
        undo_fn=_undo_rename_category,
        description="Rename an existing spending category (and optionally update its color).",
        refresh_hints=("categories", "overview"),
    )

    # 3. create_rule
    def _apply_create_rule(
        payload: CreateRulePayload,
        ctx: SpendingProposalContext,
    ) -> ProposalApplyResult:
        pat = payload.pattern.strip()
        if len(pat) < 2 or is_generic_rule_pattern(pat):
            raise ProposalError(
                f"Proposal pattern '{pat}' is missing or too generic.",
                status_code=400,
            )
        if payload.match_type == "regex":
            try:
                validate_safe_regex(pat)
            except ValueError as exc:
                raise ProposalError(str(exc), status_code=400) from exc
        req_slug = payload.category_slug.strip()
        cat = _resolve_category(ctx.db.list_categories(ctx.user_id), req_slug) if req_slug else None
        if req_slug and not cat:
            raise ProposalError(
                f"Category '{req_slug}' does not exist yet — apply any 'Create Category' proposal first.",
                status_code=400,
            )

        prev_rule = ctx.db.find_rule_by_key(
            ctx.user_id,
            pattern=pat,
            match_type=payload.match_type,
            account_scope=payload.account_scope,
        )
        prev_tx_map: dict[str, dict[str, Any]] = {}
        if payload.apply_to_existing:
            for tx in ctx.db.list_transactions(ctx.user_id, limit=25000):
                prev_tx_map[tx["id"]] = _tx_snapshot_from_row(tx)

        saved_rule = ctx.db.upsert_rule(
            ctx.user_id,
            pattern=pat,
            match_type=payload.match_type,
            account_scope=payload.account_scope,
            clean_merchant=payload.clean_merchant,
            category_id=cat["id"] if cat else None,
            flow_kind=payload.flow_kind,
            entity_scope=payload.entity_scope,
            is_one_off=payload.is_one_off,
            source="ai",
        )

        reapplied = 0
        changed_snapshots: list[dict[str, Any]] = []
        if payload.apply_to_existing:
            reapplied = ctx.reapply_rules_fn(ctx.db, ctx.user_id)
            if reapplied > 0:
                for tx in ctx.db.list_transactions(ctx.user_id, limit=25000):
                    before = prev_tx_map.get(tx["id"])
                    if before is not None and _tx_snapshot_from_row(tx) != before:
                        changed_snapshots.append(before)

        prev_rule_snap = (
            {
                "pattern": prev_rule["pattern"],
                "match_type": prev_rule.get("match_type") or "contains",
                "account_scope": prev_rule.get("account_scope") or "any",
                "clean_merchant": prev_rule.get("clean_merchant") or "",
                "category_id": prev_rule.get("category_id"),
                "flow_kind": prev_rule.get("flow_kind") or "",
                "entity_scope": prev_rule.get("entity_scope") or "",
                "is_one_off": prev_rule.get("is_one_off"),
                "priority": int(prev_rule.get("priority") or 100),
                "source": prev_rule.get("source") or "user",
            }
            if prev_rule
            else None
        )
        return ProposalApplyResult(
            summary=f"Saved rule for '{pat}' (updated {reapplied} existing transactions).",
            undo_payload={
                "rule_id": saved_rule["id"],
                "pattern": pat,
                "previous_rule": prev_rule_snap,
                "tx_snapshots": changed_snapshots,
            },
            data={"rule": saved_rule, "reapplied_count": reapplied},
            refresh_hints=["rules", "transactions", "overview"],
        )

    def _undo_create_rule(
        undo_payload: dict[str, Any],
        ctx: SpendingProposalContext,
    ) -> ProposalApplyResult:
        rule_id = str(undo_payload.get("rule_id") or "").strip()
        pat = str(undo_payload.get("pattern") or "rule")
        prev_rule = undo_payload.get("previous_rule")
        if rule_id:
            if isinstance(prev_rule, dict):
                ctx.db.update_rule(
                    ctx.user_id,
                    rule_id,
                    pattern=str(prev_rule.get("pattern") or pat),
                    match_type=str(prev_rule.get("match_type") or "contains"),
                    account_scope=str(prev_rule.get("account_scope") or "any"),
                    clean_merchant=str(prev_rule.get("clean_merchant") or ""),
                    category_id=prev_rule.get("category_id"),
                    flow_kind=str(prev_rule.get("flow_kind") or ""),
                    entity_scope=str(prev_rule.get("entity_scope") or ""),
                    is_one_off=prev_rule.get("is_one_off"),
                    priority=int(prev_rule.get("priority") or 100),
                    source=str(prev_rule.get("source") or "user"),
                )
            else:
                ctx.db.delete_rule(ctx.user_id, rule_id)
        restored = ctx.db.restore_transaction_snapshots(
            ctx.user_id,
            list(undo_payload.get("tx_snapshots") or []),
        )
        verb = f"Restored previous rule for '{pat}'" if isinstance(prev_rule, dict) else f"Removed rule '{pat}'"
        summary = f"{verb} and reverted {restored} transaction(s)." if restored else f"{verb}."
        return ProposalApplyResult(
            summary=summary,
            refresh_hints=["rules", "transactions", "overview"],
        )

    registry.register(
        "create_rule",
        schema=CreateRulePayload,
        apply_fn=_apply_create_rule,
        undo_fn=_undo_create_rule,
        description="Save a reusable merchant categorization rule and optionally apply it to existing transactions.",
        refresh_hints=("rules", "transactions", "overview"),
    )

    # 4. recategorize_transactions
    def _apply_recategorize(
        payload: RecategorizeTransactionsPayload,
        ctx: SpendingProposalContext,
    ) -> ProposalApplyResult:
        tx_ids, synthetic_split_ids, skipped_parent_ids = _partition_proposal_tx_ids(
            ctx.db, ctx.user_id, payload.tx_ids, payload.merchant_keys
        )
        skipped_split_count = len(synthetic_split_ids) + len(skipped_parent_ids)
        if not tx_ids:
            if skipped_split_count > 0:
                raise ProposalError(
                    "Split transaction legs cannot be edited by proposals — open the parent row in the Split Transaction modal on the Transactions tab.",
                    status_code=400,
                )
            raise ProposalError("No matching transactions found to update.", status_code=400)
        patch: dict[str, Any] = {"triage_reviewed": True}
        if payload.category_slug.strip():
            req_slug = payload.category_slug.strip()
            cat = _resolve_category(ctx.db.list_categories(ctx.user_id), req_slug)
            if not cat:
                raise ProposalError(
                    f"Category '{req_slug}' does not exist yet — apply any 'Create Category' proposal first.",
                    status_code=400,
                )
            patch["category_id"] = cat["id"]
        if payload.flow_kind in {"expense", "tax", "transfer", "income", "refund"}:
            patch["flow_kind"] = payload.flow_kind
        if payload.entity_scope in {"personal", "llc"}:
            patch["entity_scope"] = payload.entity_scope
        if payload.is_one_off is not None:
            patch["is_one_off"] = bool(payload.is_one_off)
        if payload.memo:
            patch["memo"] = str(payload.memo)
        snapshots = ctx.db.get_transactions_by_ids(ctx.user_id, tx_ids)
        updated = ctx.db.bulk_update_transactions(ctx.user_id, tx_ids, patch, mark_manual=True)
        if updated == 0:
            raise ProposalError("No matching transactions found to update.", status_code=404)
        skip_suffix = (
            f" (skipped {skipped_split_count} split row(s) — edit via Split modal)"
            if skipped_split_count > 0
            else ""
        )
        return ProposalApplyResult(
            summary=f"Updated {updated} transaction(s){skip_suffix}.",
            undo_payload={"tx_snapshots": snapshots},
            data={"updated_count": updated, "skipped_split_count": skipped_split_count},
            refresh_hints=["transactions", "overview"],
        )

    def _undo_tx_snapshots(
        undo_payload: dict[str, Any],
        ctx: SpendingProposalContext,
    ) -> ProposalApplyResult:
        restored = ctx.db.restore_transaction_snapshots(
            ctx.user_id,
            list(undo_payload.get("tx_snapshots") or []),
        )
        return ProposalApplyResult(
            summary=f"Restored {restored} transaction(s).",
            refresh_hints=["transactions", "overview"],
        )

    registry.register(
        "recategorize_transactions",
        schema=RecategorizeTransactionsPayload,
        apply_fn=_apply_recategorize,
        undo_fn=_undo_tx_snapshots,
        description="Recategorize or update flow/scope/memo on specific transactions or merchant keys.",
        refresh_hints=("transactions", "overview"),
    )

    # 5. flag_one_offs
    def _apply_flag_one_offs(
        payload: FlagOneOffsPayload,
        ctx: SpendingProposalContext,
    ) -> ProposalApplyResult:
        tx_ids, synthetic_split_ids, skipped_parent_ids = _partition_proposal_tx_ids(
            ctx.db, ctx.user_id, payload.tx_ids, []
        )
        skipped_split_count = len(synthetic_split_ids) + len(skipped_parent_ids)
        if not tx_ids:
            if skipped_split_count > 0:
                raise ProposalError(
                    "Split transaction legs cannot be edited by proposals — open the parent row in the Split Transaction modal on the Transactions tab.",
                    status_code=400,
                )
            raise ProposalError("No matching transactions found to flag.", status_code=400)
        patch: dict[str, Any] = {"is_one_off": bool(payload.is_one_off)}
        if payload.memo:
            patch["memo"] = str(payload.memo)
        snapshots = ctx.db.get_transactions_by_ids(ctx.user_id, tx_ids)
        updated = ctx.db.bulk_update_transactions(ctx.user_id, tx_ids, patch, mark_manual=True)
        if updated == 0:
            raise ProposalError("No matching transactions found to flag.", status_code=404)
        skip_suffix = (
            f" (skipped {skipped_split_count} split row(s) — edit via Split modal)"
            if skipped_split_count > 0
            else ""
        )
        return ProposalApplyResult(
            summary=f"Flagged {updated} transaction(s){skip_suffix}.",
            undo_payload={"tx_snapshots": snapshots},
            data={"updated_count": updated, "skipped_split_count": skipped_split_count},
            refresh_hints=["transactions", "overview"],
        )

    registry.register(
        "flag_one_offs",
        schema=FlagOneOffsPayload,
        apply_fn=_apply_flag_one_offs,
        undo_fn=_undo_tx_snapshots,
        description="Flag or unflag extraordinary one-off transactions.",
        refresh_hints=("transactions", "overview"),
    )

    # 6. update_life_notes
    def _apply_update_life_notes(
        payload: UpdateLifeNotesPayload,
        ctx: SpendingProposalContext,
    ) -> ProposalApplyResult:
        cur = ctx.db.get_settings(ctx.user_id).get("life_notes") or ""
        new_text = payload.notes.strip()
        mode = payload.mode.strip().lower() or "append"
        merged = new_text if (mode == "replace" or not cur.strip()) else f"{cur.rstrip()}\n\n{new_text}"
        ctx.db.update_settings(ctx.user_id, {"life_notes": merged})
        return ProposalApplyResult(
            summary="Updated Life & Planning Notes.",
            undo_payload={"previous_life_notes": cur},
            refresh_hints=["settings"],
        )

    def _undo_update_life_notes(
        undo_payload: dict[str, Any],
        ctx: SpendingProposalContext,
    ) -> ProposalApplyResult:
        prev = str(undo_payload.get("previous_life_notes") or "")
        ctx.db.update_settings(ctx.user_id, {"life_notes": prev})
        return ProposalApplyResult(
            summary="Restored previous Life & Planning Notes.",
            refresh_hints=["settings"],
        )

    registry.register(
        "update_life_notes",
        schema=UpdateLifeNotesPayload,
        apply_fn=_apply_update_life_notes,
        undo_fn=_undo_update_life_notes,
        description="Append to or replace the user's Life & Planning Notes.",
        refresh_hints=("settings",),
    )

    return registry
