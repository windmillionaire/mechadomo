"""Declarative ProposalRegistry for Tax Checkup with 10s compensating Undo."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.db import Database
from toolbox_core.proposals import (
    DEFAULT_UNDO_WINDOW_SECONDS,
    ProposalApplyResult,
    ProposalRegistry,
)

PROPOSAL_FENCE_TAG = "tax-proposal"


@dataclass
class TaxProposalContext:
    """Execution context passed into every Tax Checkup proposal handler."""

    user_id: str
    tax_year: int
    db: Database
    proposal_title: str = ""
    proposal_summary: str = ""


class _FlexPayload(BaseModel):
    model_config = ConfigDict(extra="allow")

    def as_dict(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)


class AddIncomePayload(_FlexPayload):
    tax_year: int | None = None
    category: str = "other"
    label: str = "Income"
    payer: str = ""
    amount_usd: float = 0.0
    fed_withheld_usd: float = 0.0
    ca_withheld_usd: float = 0.0
    ny_withheld_usd: float = 0.0
    nyc_withheld_usd: float = 0.0
    state_source: str = "auto"
    event_date: str = ""
    memo: str = ""


class UpdateIncomePayload(_FlexPayload):
    item_id: str | None = None
    id: str | None = None
    category: str | None = None
    label: str | None = None
    payer: str | None = None
    amount_usd: float | None = None
    fed_withheld_usd: float | None = None
    ca_withheld_usd: float | None = None
    ny_withheld_usd: float | None = None
    nyc_withheld_usd: float | None = None
    state_source: str | None = None
    event_date: str | None = None
    memo: str | None = None


class DeleteIncomePayload(_FlexPayload):
    item_id: str | None = None
    id: str | None = None


class AddDeductionPayload(_FlexPayload):
    tax_year: int | None = None
    category: str = "other_itemized"
    label: str = "Deduction"
    recipient: str = ""
    amount_usd: float = 0.0
    cost_basis_usd: float | None = None
    event_date: str = ""
    receipt_verified: bool = False
    memo: str = ""


class UpdateDeductionPayload(_FlexPayload):
    item_id: str | None = None
    id: str | None = None
    category: str | None = None
    label: str | None = None
    recipient: str | None = None
    amount_usd: float | None = None
    cost_basis_usd: float | None = None
    event_date: str | None = None
    receipt_verified: bool | None = None
    memo: str | None = None


class DeleteDeductionPayload(_FlexPayload):
    item_id: str | None = None
    id: str | None = None


class AddTaxPaymentPayload(_FlexPayload):
    tax_year: int | None = None
    jurisdiction: str = "federal"
    payment_type: str = "estimated_q1"
    pay_date: str = ""
    amount_usd: float = 0.0
    memo: str = ""


class UpdateTaxPaymentPayload(_FlexPayload):
    payment_id: str | None = None
    id: str | None = None
    tax_year: int | None = None
    jurisdiction: str | None = None
    payment_type: str | None = None
    pay_date: str | None = None
    amount_usd: float | None = None
    memo: str | None = None


class DeleteTaxPaymentPayload(_FlexPayload):
    payment_id: str | None = None
    id: str | None = None


class AddChecklistPayload(_FlexPayload):
    title: str | None = None
    detail: str = ""
    category: str = "tax_deadline"
    due_date: str = ""
    notes: str = ""
    step_key: str | None = None


class UpdateChecklistPayload(_FlexPayload):
    step_id: str | None = None
    step_key: str | None = None
    id: str | None = None
    title: str | None = None
    detail: str | None = None
    category: str | None = None
    due_date: str | None = None
    completed: bool | None = None
    completed_date: str | None = None
    notes: str | None = None


class DeleteChecklistPayload(_FlexPayload):
    step_id: str | None = None
    step_key: str | None = None
    id: str | None = None


class AddExpectedDocumentPayload(_FlexPayload):
    tax_year: int | None = None
    form_type: str = "Other"
    issuer: str = "Institution"
    account_mask: str = ""
    status: str = "expected"
    received_date: str = ""
    notes: str = ""


class UpdateProfilePayload(_FlexPayload):
    tax_year: int | None = None
    filing_status: str | None = None
    residency_mode: str | None = None
    nyc_resident: bool | None = None
    move_date: str | None = None
    ca_days: int | None = None
    ny_days: int | None = None
    prior_year_fed_agi: float | None = None
    prior_year_fed_tax: float | None = None
    prior_year_ca_tax: float | None = None
    prior_year_ny_tax: float | None = None
    capital_loss_carryforward_usd: float | None = None
    charitable_carryforward_usd: float | None = None
    nyc_pied_a_terre_enabled: bool | None = None
    nyc_property_class: str | None = None
    nyc_dof_market_value_usd: float | None = None
    nyc_exempt_reason: str | None = None
    tax_notes: str | None = None


class UpdateSideEntityPayload(_FlexPayload):
    entity_id: str | None = None
    id: str | None = None
    name: str | None = None
    entity_type: str | None = None
    formation_state: str | None = None
    ca_nexus: bool | None = None
    ny_nexus: bool | None = None
    tax_treatment: str | None = None
    gross_revenue_usd: float | None = None
    expenses_usd: float | None = None
    ca_568_status: str | None = None
    ca_sos_cancelled_date: str | None = None
    renewal_due_date: str | None = None
    notes: str | None = None


class SaveScenarioPayload(_FlexPayload):
    tax_year: int | None = None
    name: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    notes: str = ""


class UpdateTaxNotesPayload(_FlexPayload):
    tax_year: int | None = None
    mode: str = "replace"
    tax_notes: str = ""


def _resolve_year(payload_year: int | None, ctx: TaxProposalContext) -> int:
    if payload_year is not None:
        return max(2024, min(2030, int(payload_year)))
    return int(ctx.tax_year)


def build_proposal_registry(
    *,
    undo_window_seconds: float = DEFAULT_UNDO_WINDOW_SECONDS,
) -> ProposalRegistry:
    """Register all 17 Tax Checkup proposal actions with compensating 10s Undo."""
    registry = ProposalRegistry(
        app_key="tax",
        fence_tag=PROPOSAL_FENCE_TAG,
        undo_window_seconds=undo_window_seconds,
    )

    # ── Income Items ──────────────────────────────────────────────────────────

    def _apply_add_income(p: AddIncomePayload, ctx: TaxProposalContext) -> ProposalApplyResult:
        yr = _resolve_year(p.tax_year, ctx)
        created = ctx.db.create_income(ctx.user_id, yr, p.as_dict())
        return ProposalApplyResult(
            summary=f"Added income item for {yr}.",
            undo_payload={"item_id": created["id"]},
            data={"item": created},
            refresh_hints=("overview", "income"),
        )

    def _undo_add_income(undo: dict[str, Any], ctx: TaxProposalContext) -> str:
        iid = str(undo.get("item_id") or "")
        if iid:
            ctx.db.delete_income(ctx.user_id, iid)
        return "Reverted added income item."

    registry.register(
        "add_income_item",
        schema=AddIncomePayload,
        description="Add a W-2, dividend, interest, capital gain, or IRA income line item.",
        apply_fn=_apply_add_income,
        undo_fn=_undo_add_income,
        refresh_hints=("overview", "income"),
    )

    def _apply_update_income(p: UpdateIncomePayload, ctx: TaxProposalContext) -> ProposalApplyResult:
        iid = str(p.item_id or p.id or "")
        before = ctx.db.get_income(ctx.user_id, iid) if iid else None
        if not before:
            raise LookupError("Income item not found to update.")
        updated = ctx.db.update_income(ctx.user_id, iid, p.as_dict()) or before
        return ProposalApplyResult(
            summary="Updated income item.",
            undo_payload={"before": before},
            data={"item": updated},
            refresh_hints=("overview", "income"),
        )

    def _undo_update_income(undo: dict[str, Any], ctx: TaxProposalContext) -> str:
        before = undo.get("before")
        if isinstance(before, dict):
            ctx.db.restore_income(ctx.user_id, before)
        return "Restored previous income item."

    registry.register(
        "update_income_item",
        schema=UpdateIncomePayload,
        description="Update an existing income line item by item_id.",
        apply_fn=_apply_update_income,
        undo_fn=_undo_update_income,
        refresh_hints=("overview", "income"),
    )

    def _apply_delete_income(p: DeleteIncomePayload, ctx: TaxProposalContext) -> ProposalApplyResult:
        iid = str(p.item_id or p.id or "")
        before = ctx.db.get_income(ctx.user_id, iid) if iid else None
        deleted = bool(iid and ctx.db.delete_income(ctx.user_id, iid))
        return ProposalApplyResult(
            summary="Removed income item." if deleted else "Income item already removed.",
            undo_payload={"before": before} if before else {},
            refresh_hints=("overview", "income"),
        )

    def _undo_delete_income(undo: dict[str, Any], ctx: TaxProposalContext) -> str:
        before = undo.get("before")
        if isinstance(before, dict):
            ctx.db.restore_income(ctx.user_id, before)
        return "Restored deleted income item."

    registry.register(
        "delete_income_item",
        schema=DeleteIncomePayload,
        description="Delete an income line item by item_id.",
        apply_fn=_apply_delete_income,
        undo_fn=_undo_delete_income,
        risk="medium",
        refresh_hints=("overview", "income"),
    )

    # ── Deductions ────────────────────────────────────────────────────────────

    def _apply_add_deduction(p: AddDeductionPayload, ctx: TaxProposalContext) -> ProposalApplyResult:
        yr = _resolve_year(p.tax_year, ctx)
        created = ctx.db.create_deduction(ctx.user_id, yr, p.as_dict())
        return ProposalApplyResult(
            summary=f"Added deduction item for {yr}.",
            undo_payload={"item_id": created["id"]},
            data={"item": created},
            refresh_hints=("overview", "deductions"),
        )

    def _undo_add_deduction(undo: dict[str, Any], ctx: TaxProposalContext) -> str:
        did = str(undo.get("item_id") or "")
        if did:
            ctx.db.delete_deduction(ctx.user_id, did)
        return "Reverted added deduction item."

    registry.register(
        "add_deduction_item",
        schema=AddDeductionPayload,
        description="Add a SALT, mortgage, charitable, HSA, or other deduction item.",
        apply_fn=_apply_add_deduction,
        undo_fn=_undo_add_deduction,
        refresh_hints=("overview", "deductions"),
    )

    def _apply_update_deduction(p: UpdateDeductionPayload, ctx: TaxProposalContext) -> ProposalApplyResult:
        did = str(p.item_id or p.id or "")
        before = ctx.db.get_deduction(ctx.user_id, did) if did else None
        if not before:
            raise LookupError("Deduction item not found to update.")
        updated = ctx.db.update_deduction(ctx.user_id, did, p.as_dict()) or before
        return ProposalApplyResult(
            summary="Updated deduction item.",
            undo_payload={"before": before},
            data={"item": updated},
            refresh_hints=("overview", "deductions"),
        )

    def _undo_update_deduction(undo: dict[str, Any], ctx: TaxProposalContext) -> str:
        before = undo.get("before")
        if isinstance(before, dict):
            ctx.db.restore_deduction(ctx.user_id, before)
        return "Restored previous deduction item."

    registry.register(
        "update_deduction_item",
        schema=UpdateDeductionPayload,
        description="Update an existing deduction line item by item_id.",
        apply_fn=_apply_update_deduction,
        undo_fn=_undo_update_deduction,
        refresh_hints=("overview", "deductions"),
    )

    def _apply_delete_deduction(p: DeleteDeductionPayload, ctx: TaxProposalContext) -> ProposalApplyResult:
        did = str(p.item_id or p.id or "")
        before = ctx.db.get_deduction(ctx.user_id, did) if did else None
        deleted = bool(did and ctx.db.delete_deduction(ctx.user_id, did))
        return ProposalApplyResult(
            summary="Removed deduction item." if deleted else "Deduction item already removed.",
            undo_payload={"before": before} if before else {},
            refresh_hints=("overview", "deductions"),
        )

    def _undo_delete_deduction(undo: dict[str, Any], ctx: TaxProposalContext) -> str:
        before = undo.get("before")
        if isinstance(before, dict):
            ctx.db.restore_deduction(ctx.user_id, before)
        return "Restored deleted deduction item."

    registry.register(
        "delete_deduction_item",
        schema=DeleteDeductionPayload,
        description="Delete a deduction line item by item_id.",
        apply_fn=_apply_delete_deduction,
        undo_fn=_undo_delete_deduction,
        risk="medium",
        refresh_hints=("overview", "deductions"),
    )

    # ── Tax Payments ──────────────────────────────────────────────────────────

    def _apply_add_payment(p: AddTaxPaymentPayload, ctx: TaxProposalContext) -> ProposalApplyResult:
        yr = _resolve_year(p.tax_year, ctx)
        created = ctx.db.create_payment(ctx.user_id, yr, p.as_dict())
        return ProposalApplyResult(
            summary=f"Logged tax payment for {yr}.",
            undo_payload={"payment_id": created["id"]},
            data={"item": created},
            refresh_hints=("overview", "payments"),
        )

    def _undo_add_payment(undo: dict[str, Any], ctx: TaxProposalContext) -> str:
        pid = str(undo.get("payment_id") or "")
        if pid:
            ctx.db.delete_payment(ctx.user_id, pid)
        return "Reverted logged tax payment."

    registry.register(
        "add_tax_payment",
        schema=AddTaxPaymentPayload,
        description="Log an estimated, extension, balance-due, or refund tax payment.",
        apply_fn=_apply_add_payment,
        undo_fn=_undo_add_payment,
        refresh_hints=("overview", "payments"),
    )

    def _apply_update_payment(p: UpdateTaxPaymentPayload, ctx: TaxProposalContext) -> ProposalApplyResult:
        pid = str(p.payment_id or p.id or "")
        before = ctx.db.get_payment(ctx.user_id, pid) if pid else None
        if not before:
            raise LookupError("Tax payment not found to update.")
        updated = ctx.db.update_payment(ctx.user_id, pid, p.as_dict()) or before
        return ProposalApplyResult(
            summary=f"Updated tax payment ({updated['tax_year']}).",
            undo_payload={"before": before},
            data={"item": updated},
            refresh_hints=("overview", "payments"),
        )

    def _undo_update_payment(undo: dict[str, Any], ctx: TaxProposalContext) -> str:
        before = undo.get("before")
        if isinstance(before, dict):
            ctx.db.restore_payment(ctx.user_id, before)
        return "Restored previous tax payment."

    registry.register(
        "update_tax_payment",
        schema=UpdateTaxPaymentPayload,
        description="Update a tax payment's quarter, amount, memo, or assigned tax_year.",
        apply_fn=_apply_update_payment,
        undo_fn=_undo_update_payment,
        refresh_hints=("overview", "payments"),
    )

    def _apply_delete_payment(p: DeleteTaxPaymentPayload, ctx: TaxProposalContext) -> ProposalApplyResult:
        pid = str(p.payment_id or p.id or "")
        before = ctx.db.get_payment(ctx.user_id, pid) if pid else None
        deleted = bool(pid and ctx.db.delete_payment(ctx.user_id, pid))
        return ProposalApplyResult(
            summary="Removed tax payment." if deleted else "Tax payment already removed.",
            undo_payload={"before": before} if before else {},
            refresh_hints=("overview", "payments"),
        )

    def _undo_delete_payment(undo: dict[str, Any], ctx: TaxProposalContext) -> str:
        before = undo.get("before")
        if isinstance(before, dict):
            ctx.db.restore_payment(ctx.user_id, before)
        return "Restored deleted tax payment."

    registry.register(
        "delete_tax_payment",
        schema=DeleteTaxPaymentPayload,
        description="Delete a tax payment by payment_id.",
        apply_fn=_apply_delete_payment,
        undo_fn=_undo_delete_payment,
        risk="medium",
        refresh_hints=("overview", "payments"),
    )

    # ── Checklist Items ───────────────────────────────────────────────────────

    def _apply_add_checklist(p: AddChecklistPayload, ctx: TaxProposalContext) -> ProposalApplyResult:
        data = p.as_dict()
        data["title"] = p.title or ctx.proposal_title or "Tax Action Item"
        step = ctx.db.create_move_step(ctx.user_id, data)
        due_note = f" (due {step['due_date']})" if step.get("due_date") else ""
        return ProposalApplyResult(
            summary=f"Added checklist task{due_note}.",
            undo_payload={"step_id": step["id"]},
            data={"step": step},
            refresh_hints=("overview", "move"),
        )

    def _undo_add_checklist(undo: dict[str, Any], ctx: TaxProposalContext) -> str:
        sid = str(undo.get("step_id") or "")
        if sid:
            ctx.db.delete_move_step(ctx.user_id, sid)
        return "Reverted added checklist task."

    registry.register(
        "add_checklist_item",
        schema=AddChecklistPayload,
        description="Create a dated tax or CA-to-NYC move action item.",
        apply_fn=_apply_add_checklist,
        undo_fn=_undo_add_checklist,
        refresh_hints=("overview", "move"),
    )

    def _apply_update_checklist(p: UpdateChecklistPayload, ctx: TaxProposalContext) -> ProposalApplyResult:
        raw = p.as_dict()
        before = None
        updated_step = None
        for ref in (p.step_id, p.step_key, p.id):
            if ref:
                existing = ctx.db.get_move_step(ctx.user_id, str(ref))
                if existing:
                    before = existing
                    updated_step = ctx.db.update_move_step(ctx.user_id, str(ref), raw) or existing
                    break
        if updated_step is None:
            # Recreate cleanly if referenced step was deleted or regenerated so Apply / Apply All succeeds
            updated_step = ctx.db.create_move_step(
                ctx.user_id,
                {
                    **raw,
                    "title": p.title or ctx.proposal_title or "Tax Action Item",
                    "detail": p.detail or ctx.proposal_summary,
                },
            )
            undo_payload: dict[str, Any] = {"existed": False, "created_id": updated_step["id"]}
        else:
            undo_payload = {"existed": True, "before": before}
        due_note = f" (due {updated_step['due_date']})" if updated_step.get("due_date") else ""
        return ProposalApplyResult(
            summary=f"Saved checklist task{due_note}.",
            undo_payload=undo_payload,
            data={"step": updated_step},
            refresh_hints=("overview", "move"),
        )

    def _undo_update_checklist(undo: dict[str, Any], ctx: TaxProposalContext) -> str:
        if undo.get("existed") and isinstance(undo.get("before"), dict):
            ctx.db.restore_move_step(ctx.user_id, undo["before"])
            return "Restored previous checklist task."
        cid = str(undo.get("created_id") or "")
        if cid:
            ctx.db.delete_move_step(ctx.user_id, cid)
        return "Reverted recreated checklist task."

    registry.register(
        "update_checklist_item",
        schema=UpdateChecklistPayload,
        description="Update due date, notes, or completion status of a move/tax checklist task.",
        apply_fn=_apply_update_checklist,
        undo_fn=_undo_update_checklist,
        refresh_hints=("overview", "move"),
    )

    def _apply_delete_checklist(p: DeleteChecklistPayload, ctx: TaxProposalContext) -> ProposalApplyResult:
        ref = str(p.step_id or p.step_key or p.id or "")
        before = ctx.db.get_move_step(ctx.user_id, ref) if ref else None
        deleted = bool(ref and ctx.db.delete_move_step(ctx.user_id, ref))
        return ProposalApplyResult(
            summary="Removed checklist task." if deleted else "Checklist task already removed.",
            undo_payload={"before": before} if before else {},
            refresh_hints=("overview", "move"),
        )

    def _undo_delete_checklist(undo: dict[str, Any], ctx: TaxProposalContext) -> str:
        before = undo.get("before")
        if isinstance(before, dict):
            ctx.db.restore_move_step(ctx.user_id, before)
        return "Restored deleted checklist task."

    registry.register(
        "delete_checklist_item",
        schema=DeleteChecklistPayload,
        description="Delete a checklist task by step_id or step_key.",
        apply_fn=_apply_delete_checklist,
        undo_fn=_undo_delete_checklist,
        risk="medium",
        refresh_hints=("overview", "move"),
    )

    # ── Expected Documents ────────────────────────────────────────────────────

    def _apply_add_document(p: AddExpectedDocumentPayload, ctx: TaxProposalContext) -> ProposalApplyResult:
        yr = _resolve_year(p.tax_year, ctx)
        data = p.as_dict()
        data["status"] = data.get("status") or "expected"
        created = ctx.db.create_document(ctx.user_id, yr, data)
        return ProposalApplyResult(
            summary=f"Added expected form for {yr}.",
            undo_payload={"doc_id": created["id"]},
            data={"document": created},
            refresh_hints=("overview", "docs"),
        )

    def _undo_add_document(undo: dict[str, Any], ctx: TaxProposalContext) -> str:
        did = str(undo.get("doc_id") or "")
        if did:
            ctx.db.delete_document(ctx.user_id, did)
        return "Reverted added expected form."

    registry.register(
        "add_expected_document",
        schema=AddExpectedDocumentPayload,
        description="Add an expected tax form or receipt to the document tracker.",
        apply_fn=_apply_add_document,
        undo_fn=_undo_add_document,
        refresh_hints=("overview", "docs"),
    )

    # ── Profile ───────────────────────────────────────────────────────────────

    def _apply_update_profile(p: UpdateProfilePayload, ctx: TaxProposalContext) -> ProposalApplyResult:
        yr = _resolve_year(p.tax_year, ctx)
        before = ctx.db.get_or_create_profile(ctx.user_id, yr)
        updated = ctx.db.update_profile(ctx.user_id, yr, p.as_dict())
        return ProposalApplyResult(
            summary=f"Updated {yr} tax profile.",
            undo_payload={"tax_year": yr, "before": before},
            data={"profile": updated},
            refresh_hints=("overview", "profile"),
        )

    def _undo_update_profile(undo: dict[str, Any], ctx: TaxProposalContext) -> str:
        before = undo.get("before")
        yr = int(undo.get("tax_year") or ctx.tax_year)
        if isinstance(before, dict):
            ctx.db.restore_profile(ctx.user_id, yr, before)
        return f"Restored previous {yr} tax profile."

    registry.register(
        "update_profile",
        schema=UpdateProfilePayload,
        description="Update filing status, residency mode, move date, safe harbor, or NYC Pied-a-Terre settings.",
        apply_fn=_apply_update_profile,
        undo_fn=_undo_update_profile,
        refresh_hints=("overview", "profile"),
    )

    # ── Side Entity ───────────────────────────────────────────────────────────

    def _apply_update_entity(p: UpdateSideEntityPayload, ctx: TaxProposalContext) -> ProposalApplyResult:
        eid = str(p.entity_id or p.id or "")
        ents = ctx.db.list_side_entities(ctx.user_id)
        target_id = eid if any(e["id"] == eid for e in ents) else (ents[0]["id"] if ents else "")
        raw = p.as_dict()
        if target_id:
            before = ctx.db.get_side_entity(ctx.user_id, target_id)
            updated = ctx.db.update_side_entity(ctx.user_id, target_id, raw) or before
            return ProposalApplyResult(
                summary="Updated side entity.",
                undo_payload={"existed": True, "before": before},
                data={"entity": updated},
                refresh_hints=("overview", "move"),
            )
        created = ctx.db.create_side_entity(ctx.user_id, raw)
        return ProposalApplyResult(
            summary="Created side entity.",
            undo_payload={"existed": False, "created_id": created["id"]},
            data={"entity": created},
            refresh_hints=("overview", "move"),
        )

    def _undo_update_entity(undo: dict[str, Any], ctx: TaxProposalContext) -> str:
        if undo.get("existed") and isinstance(undo.get("before"), dict):
            ctx.db.restore_side_entity(ctx.user_id, undo["before"])
            return "Restored previous side entity."
        cid = str(undo.get("created_id") or "")
        if cid:
            ctx.db.delete_side_entity(ctx.user_id, cid)
        return "Reverted created side entity."

    registry.register(
        "update_side_entity",
        schema=UpdateSideEntityPayload,
        description="Update or create a side entity / hobby LLC compliance record.",
        apply_fn=_apply_update_entity,
        undo_fn=_undo_update_entity,
        refresh_hints=("overview", "move"),
    )

    # ── Scenarios ─────────────────────────────────────────────────────────────

    def _apply_save_scenario(p: SaveScenarioPayload, ctx: TaxProposalContext) -> ProposalApplyResult:
        yr = _resolve_year(p.tax_year, ctx)
        sc = ctx.db.create_scenario(
            ctx.user_id,
            yr,
            str(p.name or ctx.proposal_title or "Tax Scenario"),
            dict(p.params or {}),
            str(p.notes or ""),
        )
        return ProposalApplyResult(
            summary=f"Saved scenario for {yr}.",
            undo_payload={"scenario_id": sc["id"]},
            data={"scenario": sc},
            refresh_hints=("overview", "planning"),
        )

    def _undo_save_scenario(undo: dict[str, Any], ctx: TaxProposalContext) -> str:
        sid = str(undo.get("scenario_id") or "")
        if sid:
            ctx.db.delete_scenario(ctx.user_id, sid)
        return "Reverted saved scenario."

    registry.register(
        "save_scenario",
        schema=SaveScenarioPayload,
        description="Save a What-If tax scenario for comparison.",
        apply_fn=_apply_save_scenario,
        undo_fn=_undo_save_scenario,
        refresh_hints=("overview", "planning"),
    )

    # ── Tax Notes ─────────────────────────────────────────────────────────────

    def _apply_update_tax_notes(p: UpdateTaxNotesPayload, ctx: TaxProposalContext) -> ProposalApplyResult:
        yr = _resolve_year(p.tax_year, ctx)
        before = ctx.db.get_or_create_profile(ctx.user_id, yr)
        existing = str(before.get("tax_notes") or "").strip()
        incoming = str(p.tax_notes or "").strip()
        new_notes = f"{existing}\n\n{incoming}".strip() if (p.mode == "append" and existing) else incoming
        ctx.db.update_profile(ctx.user_id, yr, {"tax_notes": new_notes})
        return ProposalApplyResult(
            summary=f"Updated {yr} tax notes.",
            undo_payload={"tax_year": yr, "before": before},
            refresh_hints=("overview", "profile"),
        )

    def _undo_update_tax_notes(undo: dict[str, Any], ctx: TaxProposalContext) -> str:
        before = undo.get("before")
        yr = int(undo.get("tax_year") or ctx.tax_year)
        if isinstance(before, dict):
            ctx.db.restore_profile(ctx.user_id, yr, before)
        return f"Restored previous {yr} tax notes."

    registry.register(
        "update_tax_notes",
        schema=UpdateTaxNotesPayload,
        description="Append or replace personal planning notes for a tax year.",
        apply_fn=_apply_update_tax_notes,
        undo_fn=_undo_update_tax_notes,
        refresh_hints=("overview", "profile"),
    )

    return registry
