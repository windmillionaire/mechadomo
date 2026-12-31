"""Pydantic request schemas and Gemini extraction schema for Decisions."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.db import DEFAULT_MODE, VALID_MODES, VALID_PARKED_KINDS, VALID_REVERSIBILITY

DECISION_EXTRACT_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING"},
        "mode": {"type": "STRING"},
        "reversibility": {"type": "STRING"},
        "core_question": {"type": "STRING"},
        "deadline": {"type": "STRING"},
        "good_enough_bar": {"type": "STRING"},
        "brain_dump": {"type": "STRING"},
        "options": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "title": {"type": "STRING"},
                    "summary": {"type": "STRING"},
                },
                "required": ["title"],
            },
        },
        "criteria": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "name": {"type": "STRING"},
                    "weight": {"type": "INTEGER"},
                    "is_dealbreaker": {"type": "BOOLEAN"},
                },
                "required": ["name"],
            },
        },
        "parked": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "kind": {"type": "STRING"},
                    "text": {"type": "STRING"},
                },
                "required": ["text"],
            },
        },
    },
    "required": ["title"],
}

DECISION_EXTRACT_SYSTEM_PROMPT = (
    "You extract a calm, structured decision draft from pasted notes, emails, job offers, quotes, "
    "screenshots, or PDFs. Return concise JSON matching the schema.\n"
    "- title: crisp question or decision title (<= 120 chars).\n"
    "- mode: 'guided' (default), 'quick' (simple reversible choice), or 'deep' (high-stakes irreversible choice).\n"
    "- reversibility: 'two_way' (easy to undo), 'costly' (costly to undo), or 'one_way' (hard to undo).\n"
    "- core_question: single clarifying question.\n"
    "- deadline: short deadline text if mentioned, else empty string.\n"
    "- good_enough_bar: concise criterion for a good-enough outcome if inferable.\n"
    "- brain_dump: concise, factual summary of context/numbers/constraints from the source.\n"
    "- options: 2-5 concrete options mentioned or clearly implied.\n"
    "- criteria: 2-5 single-pole positive priorities (higher=better, never 'X vs Y'), weight 1-5.\n"
    "- parked: worries, open unknowns, or constraints mentioned (kind: 'worry', 'unknown', or 'constraint')."
)


def postprocess_extracted_decision(raw: dict[str, Any]) -> dict[str, Any]:
    title = " ".join(str(raw.get("title") or "").split())[:160] or "Untitled decision"
    raw_mode = str(raw.get("mode") or DEFAULT_MODE).strip().lower()
    mode = raw_mode if raw_mode in VALID_MODES else DEFAULT_MODE
    raw_rev = str(raw.get("reversibility") or "two_way").strip().lower()
    reversibility = raw_rev if raw_rev in VALID_REVERSIBILITY else "two_way"

    options: list[dict[str, str]] = []
    for item in raw.get("options") or []:
        if isinstance(item, str) and item.strip():
            options.append({"title": item.strip()[:200], "summary": ""})
        elif isinstance(item, dict) and str(item.get("title") or "").strip():
            options.append(
                {
                    "title": str(item["title"]).strip()[:200],
                    "summary": str(item.get("summary") or "").strip()[:300],
                }
            )

    criteria: list[dict[str, Any]] = []
    for item in raw.get("criteria") or []:
        if isinstance(item, str) and item.strip():
            criteria.append({"name": item.strip()[:120], "weight": 3, "is_dealbreaker": False})
        elif isinstance(item, dict) and str(item.get("name") or "").strip():
            try:
                w = max(1, min(5, int(item.get("weight") or 3)))
            except (TypeError, ValueError):
                w = 3
            criteria.append(
                {
                    "name": str(item["name"]).strip()[:120],
                    "weight": w,
                    "is_dealbreaker": bool(item.get("is_dealbreaker")),
                }
            )

    parked: list[dict[str, str]] = []
    for item in raw.get("parked") or []:
        if isinstance(item, str) and item.strip():
            parked.append({"kind": "worry", "text": item.strip()[:300]})
        elif isinstance(item, dict) and str(item.get("text") or "").strip():
            k = str(item.get("kind") or "worry").strip().lower()
            parked.append(
                {
                    "kind": k if k in VALID_PARKED_KINDS else "worry",
                    "text": str(item["text"]).strip()[:300],
                }
            )

    return {
        "title": title,
        "mode": mode,
        "reversibility": reversibility,
        "core_question": str(raw.get("core_question") or "").strip()[:400],
        "deadline": str(raw.get("deadline") or "").strip()[:80],
        "good_enough_bar": str(raw.get("good_enough_bar") or "").strip()[:400],
        "brain_dump": str(raw.get("brain_dump") or "").strip()[:6000],
        "options": options[:6],
        "criteria": criteria[:6],
        "parked": parked[:6],
    }


class ProfilePatchRequest(BaseModel):
    timezone: str | None = None
    default_mode: str | None = None
    notes: str | None = None


class DecisionCreateRequest(BaseModel):
    title: str = ""
    mode: str = ""
    template_key: str = ""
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
