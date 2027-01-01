"""Pydantic request schemas for Decisions."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class DecisionCreateRequest(BaseModel):
    title: str = ""
    mode: str = ""
    brain_dump: str = ""
    core_question: str = ""
    reversibility: str = "two_way"
    deadline: str = ""
    good_enough_bar: str = ""
    out_of_scope: str = ""
    options: list[dict[str, Any]] = Field(default_factory=list)
    criteria: list[dict[str, Any]] = Field(default_factory=list)
    parked: list[dict[str, Any]] = Field(default_factory=list)


class DecisionPatchRequest(BaseModel):
    title: str | None = None
    mode: str | None = None
    status: str | None = None
    current_step: int | None = None
    brain_dump: str | None = None
    core_question: str | None = None
    reversibility: str | None = None
    deadline: str | None = None
    good_enough_bar: str | None = None
    out_of_scope: str | None = None
    stress_test: dict[str, Any] | None = None
    chosen_option_id: str | None = None
    decision_reason: str | None = None
    first_step: str | None = None
    first_step_done: bool | None = None
    pivot_trigger: str | None = None
    confidence: int | None = None
    revisit_date: str | None = None


class OptionCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=2000)
    summary: str = ""
    pros: list[str] = Field(default_factory=list)
    cons: list[str] = Field(default_factory=list)


class OptionRefineRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class OptionPatchRequest(BaseModel):
    title: str | None = None
    summary: str | None = None
    pros: list[str] | None = None
    cons: list[str] | None = None
    status: str | None = None
    gut_reaction: str | None = None
    gut_note: str | None = None


class CriterionCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=400)
    description: str = ""
    weight: int = 3
    is_dealbreaker: bool = False


class CriterionPatchRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    weight: int | None = None
    is_dealbreaker: bool | None = None
    clear_scores: bool = False


class PriorityRefineRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class PairwiseWeightsRequest(BaseModel):
    comparisons: list[dict[str, str]] = Field(default_factory=list)


class GeneratePrioritiesRequest(BaseModel):
    count: int = Field(default=5, ge=2, le=6)


class GenerateOptionsRequest(BaseModel):
    count: int = Field(default=4, ge=2, le=5)


class GenerateScoresRequest(BaseModel):
    only_missing: bool = False


class GenerateCommitDraftRequest(BaseModel):
    chosen_option_id: str = ""


class GuideRequest(BaseModel):
    step: str = Field(min_length=1, max_length=20)
    refresh: bool = False


class GuidedFrameRequest(BaseModel):
    answers: dict[str, str] = Field(default_factory=dict)


class GuidedRankRequest(BaseModel):
    answers: list[dict[str, str]] = Field(default_factory=list)


class GuidedCheckRequest(BaseModel):
    option_a: str = Field(min_length=1)
    option_b: str = Field(min_length=1)
    criterion_id: str = Field(min_length=1)
    answer: str = Field(pattern="^(a|b|same)$")


class ScoreUpsertRequest(BaseModel):
    option_id: str = Field(min_length=1)
    criterion_id: str = Field(min_length=1)
    score: int = 3
    dealbreaker_failed: bool = False
    note: str = ""


class ParkedCreateRequest(BaseModel):
    text: str = Field(min_length=1, max_length=400)
    kind: str = "worry"


class ParkedPatchRequest(BaseModel):
    resolved: bool | None = None
    text: str | None = None
    kind: str | None = None


class CommitDecisionRequest(BaseModel):
    chosen_option_id: str = ""
    decision_reason: str = ""
    first_step: str = ""
    pivot_trigger: str = ""
    confidence: int | None = None
    revisit_date: str = ""


class OutcomeCreateRequest(BaseModel):
    outcome_rating: str = Field(min_length=1)
    worry_happened: str = Field(min_length=1)
    takeaway: str = ""


class AdvisorThreadCreateRequest(BaseModel):
    title: str = "AI Adviser"
    decision_id: str = ""


class AdvisorChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    decision_id: str = ""
    today: str = ""
    model: str = "auto"
    active_tab: str = ""


class BatchApplyProposalsRequest(BaseModel):
    proposal_ids: list[str] = Field(default_factory=list)


class DismissProposalsRequest(BaseModel):
    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = ""
