"""Pydantic request schemas for Learn API routes."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class PreferencesPatchRequest(BaseModel):
    pinned_domains: list[str] | None = None
    hidden_domains: list[str] | None = None
    custom_domains: list[dict[str, Any]] | None = None


class DealTopicsRequest(BaseModel):
    count: int = Field(default=4, ge=2, le=6)


class SurpriseRequest(BaseModel):
    domain_key: str = ""
    deep: bool = False


class LessonCreateRequest(BaseModel):
    topic: str = Field(min_length=1, max_length=240)
    domain_key: str = "general"
    domain_name: str = ""
    parent_lesson_id: str | None = None
    parent_section_id: str = ""
    deep: bool = False
    force_new: bool = False


class LessonPatchRequest(BaseModel):
    status: str = Field(pattern="^(reading|completed)$")


class SectionExpandRequest(BaseModel):
    focus: str = Field(default="", max_length=240)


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


class RecommendationsRequest(BaseModel):
    scope_type: str = Field(pattern="^(lesson|domain|trail)$")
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


class LessonShareCreateRequest(BaseModel):
    recipient_emails: list[str] = Field(default_factory=list, max_length=20)
    note: str = Field(default="", max_length=300)
    include_trail: bool = True
    target_artifact_slug: str = Field(default="", max_length=120)
    target_section_id: str = Field(default="", max_length=80)
