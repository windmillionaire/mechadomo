"""Pydantic request schemas for Study Studio API routes."""

from __future__ import annotations

from pydantic import BaseModel, Field


class TopicCreateRequest(BaseModel):
    title: str = ""
    description: str = ""
    model: str = ""
    effort: str = ""
    level: str = ""
    prompt: str = ""
    filenames: list[str] = Field(default_factory=list)


class TopicUpdateRequest(BaseModel):
    title: str | None = None
    description: str | None = None
    model: str | None = None
    effort: str | None = None
    level: str | None = None


class TurnCreateRequest(BaseModel):
    prompt: str
    attachments: list[str] = Field(default_factory=list)
    artifact_context: str = ""
    model: str | None = None
    effort: str | None = None


class TurnUpdateRequest(BaseModel):
    is_pinned: bool


class PracticeTestCreateRequest(BaseModel):
    question_count: int = 5
    difficulty: str = "match"
    question_mix: str = "mixed"
    focus: str = ""
    model: str | None = None
    effort: str | None = None


class PracticeTestRetakeRequest(BaseModel):
    mode: str = "missed"


class PracticeTestAnswerPayload(BaseModel):
    choice: str = ""
    text: str = ""
    photos: list[str] = Field(default_factory=list)


class PracticeTestSubmitRequest(BaseModel):
    answers: dict[str, PracticeTestAnswerPayload] = Field(default_factory=dict)
    retry: bool = False
    model: str | None = None
    effort: str | None = None
