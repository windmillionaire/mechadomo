"""Pydantic request schemas for Giving Planner API routes."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class GoogleAuthRequest(BaseModel):
    credential: str


class SettingsUpdateRequest(BaseModel):
    daf_provider: str | None = None
    annual_giving_target_usd: float | None = None
    target_pct_of_portfolio: float | None = None
    review_cadence_months: int | None = None
    marginal_fed_state_rate_pct: float | None = None
    ltcg_rate_pct: float | None = None
    thesis_notes: str | None = None
    sync_suite_tax_rates: bool | None = None


class ClearSampleRequest(BaseModel):
    force: bool = False


class CauseCreateRequest(BaseModel):
    name: str
    target_pct: float = 0.0
    color: str = "#4a6318"
    description: str = ""
    slug: str = ""


class CauseUpdateRequest(BaseModel):
    name: str | None = None
    target_pct: float | None = None
    color: str | None = None
    description: str | None = None
    sort_order: int | None = None


class OrgCreateRequest(BaseModel):
    name: str
    ein: str = ""
    cause_bucket_id: str | None = None
    status: str = "active"
    verdict: str = "unreviewed"
    city: str = ""
    state: str = ""
    website: str = ""
    summary_notes: str = ""


class OrgUpdateRequest(BaseModel):
    name: str | None = None
    ein: str | None = None
    cause_bucket_id: str | None = None
    status: str | None = None
    verdict: str | None = None
    city: str | None = None
    state: str | None = None
    website: str | None = None
    summary_notes: str | None = None
    last_reviewed_at: str | None = None


class OrgEnrichRequest(BaseModel):
    ein: str = ""
    force_refresh: bool = False


class OrgAuditRequest(BaseModel):
    verdict: str = "keep"
    reviewed_at: str = ""
    score_evidence: int | None = None
    score_cost_effectiveness: int | None = None
    score_room_for_funding: int | None = None
    score_transparency: int | None = None
    score_alignment: int | None = None
    external_ratings: dict[str, Any] | None = None
    rationale_md: str = ""


class GrantCreateRequest(BaseModel):
    org_id: str | None = None
    org_name: str = ""
    ein: str = ""
    cause_bucket_id: str | None = None
    grant_date: str
    paid_date: str = ""
    amount_usd: float
    channel: str = "daf"
    status: str = "approved"
    designation: str = ""
    is_recurring: bool = False
    cwa_received: bool = False
    memo: str = ""


class GrantUpdateRequest(BaseModel):
    org_id: str | None = None
    grant_date: str | None = None
    paid_date: str | None = None
    amount_usd: float | None = None
    channel: str | None = None
    status: str | None = None
    designation: str | None = None
    is_recurring: bool | None = None
    cwa_received: bool | None = None
    memo: str | None = None


class ContributionCreateRequest(BaseModel):
    contrib_date: str
    fmv_usd: float
    asset_kind: str = "stock"
    asset_source: str = ""
    symbol: str = ""
    asset_description: str = ""
    shares: float | None = None
    cost_basis_usd: float | None = None
    status: str = "complete"
    memo: str = ""


class ContributionUpdateRequest(BaseModel):
    contrib_date: str | None = None
    date_estimated: bool | None = None
    asset_kind: str | None = None
    symbol: str | None = None
    asset_description: str | None = None
    shares: float | None = None
    fmv_usd: float | None = None
    cost_basis_usd: float | None = None
    status: str | None = None
    memo: str | None = None


class DafCheckpointRequest(BaseModel):
    as_of_date: str
    balance_usd: float
    notes: str = ""
    holdings: list[dict[str, Any]] | None = None


class SlateItemInput(BaseModel):
    id: str | None = None
    item_id: str | None = None
    org_id: str
    amount_usd: float
    designation: str = ""
    rationale: str = ""


class SlateUpsertRequest(BaseModel):
    title: str
    target_budget_usd: float = 0.0
    notes: str = ""
    items: list[SlateItemInput] = Field(default_factory=list)


class SlateExecuteRequest(BaseModel):
    grant_date: str = ""
    channel: str = "daf"
    item_ids: list[str] | None = None


class AdvisorThreadCreateRequest(BaseModel):
    title: str = "New Giving Audit"


class AdvisorMessageRequest(BaseModel):
    message: str
    timeframe: str = "12m"
    year: int | None = None
    channel: str = "all"
    custom_from: str = ""
    custom_to: str = ""
    client_context: dict[str, Any] | None = None


class ApplyProposalPayload(BaseModel):
    proposal_id: str = ""
    id: str = ""
    action: str = ""
    proposal_type: str = ""
    title: str = ""
    summary: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class BatchApplyProposalsPayload(BaseModel):
    proposal_ids: list[str] = Field(default_factory=list)
    proposals: list[dict[str, Any]] = Field(default_factory=list)


class DismissProposalsPayload(BaseModel):
    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = ""
