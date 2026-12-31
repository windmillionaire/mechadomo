"""Pydantic request schemas for Learn API routes."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class GoogleAuthRequest(BaseModel):
    credential: str = Field(min_length=10)


class PreferencesPatchRequest(BaseModel):
    fast_mode: bool | None = None
    pinned_domains: list[str] | None = None
    hidden_domains: list[str] | None = None
    custom_domains: list[dict[str, Any]] | None = None


class DealTopicsRequest(BaseModel):
    count: int = Field(default=4, ge=2, le=6)


class SurpriseRequest(BaseModel):
    domain_key: str = ""
    deep: bool = False
    fast_mode: bool | None = None


class LessonCreateRequest(BaseModel):
    topic: str = Field(min_length=1, max_length=240)
    domain_key: str = "general"
    domain_name: str = ""
    parent_lesson_id: str | None = None
    parent_section_id: str = ""
    deep: bool = False
    fast_mode: bool | None = None
    force_new: bool = False


class LessonPatchRequest(BaseModel):
    status: str = Field(pattern="^(reading|completed)$")


class LessonDeepenRequest(BaseModel):
    fast_mode: bool | None = None


class SectionExpandRequest(BaseModel):
    focus: str = Field(default="", max_length=240)
    fast_mode: bool | None = None


class MediaGenerateRequest(BaseModel):
    section_id: str = Field(default="", max_length=80)
    prompt_hint: str = Field(default="", max_length=600)
    style: str = Field(default="diagram", pattern="^(|diagram|drawing|painting|photorealistic)$")
    replace_media_id: str = Field(default="", max_length=80)


class QuizSubmitRequest(BaseModel):
    answers: dict[str, Any] = Field(default_factory=dict)


class CardDraftRequest(BaseModel):
    lesson_id: str = ""
    section_id: str = ""
    source_heading: str = ""
    source_text: str = Field(min_length=1, max_length=3000)


class CardCreateRequest(BaseModel):
    front: str = Field(min_length=1, max_length=800)
    back: str = Field(min_length=1, max_length=1600)
    hint: str = Field(default="", max_length=300)
    lesson_id: str | None = None
    section_id: str = ""
    domain_key: str = "general"
    domain_name: str = "General"
    lesson_title: str = ""
    media_id: str = ""
    svg_markup: str = ""


class CardPatchRequest(BaseModel):
    front: str | None = None
    back: str | None = None
    hint: str | None = None
    suspended: bool | None = None


class ReviewGradeRequest(BaseModel):
    card_id: str = Field(min_length=1)
    grade: int = Field(ge=1, le=4)
    elapsed_ms: int = Field(default=0, ge=0)
    client_review_id: str = Field(default="", max_length=120)
    reviewed_at: str = Field(default="", max_length=64)


class ReviewUndoRequest(BaseModel):
    review_id: str = Field(default="", max_length=120)
    client_review_id: str = Field(default="", max_length=120)


class RecommendationsRequest(BaseModel):
    scope_type: str = Field(pattern="^(lesson|domain|trail|recent)$")
    scope_key: str = Field(default="", max_length=120)


class ShelfCreateRequest(BaseModel):
    kind: str = Field(default="book", pattern="^(book|video)$")
    title: str = Field(min_length=1, max_length=220)
    creator: str = Field(default="", max_length=160)
    why: str = Field(default="", max_length=500)
    url: str = Field(default="", max_length=500)
    thumbnail_url: str = Field(default="", max_length=500)
    meta: dict[str, Any] = Field(default_factory=dict)
    domain_key: str = "general"
    domain_name: str = "General"
    lesson_id: str | None = None
    lesson_title: str = ""
    note: str = Field(default="", max_length=500)


class ShelfPatchRequest(BaseModel):
    status: str | None = Field(default=None, pattern="^(saved|done)$")
    note: str | None = Field(default=None, max_length=500)


class AdvisorThreadCreateRequest(BaseModel):
    lesson_id: str | None = None
    title: str = "Guide"


class AdvisorChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    lesson_id: str | None = None
    artifact_context: str = Field(default="", max_length=600)
    build_artifact: bool = False
    model: str = "auto"
    active_tab: str = Field(default="", max_length=40)


class ProposalApplyRequest(BaseModel):
    proposal_id: str = ""
    id: str = ""
    title: str = ""
    action: str = ""
    summary: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    lesson_id: str | None = None


class BatchApplyProposalsRequest(BaseModel):
    proposal_ids: list[str] = Field(default_factory=list)
    proposals: list[dict[str, Any]] = Field(default_factory=list)
    lesson_id: str | None = None


class DismissProposalsRequest(BaseModel):
    proposal_id: str = ""
    proposal_ids: list[str] = Field(default_factory=list)
    reason: str = ""


class LessonShareCreateRequest(BaseModel):
    recipient_emails: list[str] = Field(default_factory=list, max_length=20)
    note: str = Field(default="", max_length=300)
    include_trail: bool = True
    target_artifact_slug: str = Field(default="", max_length=120)
    target_section_id: str = Field(default="", max_length=80)
