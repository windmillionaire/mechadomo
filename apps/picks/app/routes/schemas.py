"""Pydantic request schemas and multimodal form/JSON request parser for Picks routes."""

from __future__ import annotations

from typing import Any

from fastapi import Request
from pydantic import BaseModel, Field
from toolbox_core.gemini_extract import DEFAULT_MAX_MEDIA_BYTES
from toolbox_core.uploads import parse_multipart_or_json


class UpsertLibraryPayload(BaseModel):
    medium: str
    title: str
    creator: str = ""
    translator: str = ""
    release_year: int | str | None = None
    genres: list[str] | str = Field(default_factory=list)
    subgenre: str = ""
    description: str = ""
    cover_url: str = ""
    trailer_url: str = ""
    runtime_or_pages: str = ""
    status: str = "want"
    rating: str = ""
    pass_reason: str = ""
    notes: str = ""
    source: str = "manual"
    item_id: str | None = None


class PatchLibraryPayload(BaseModel):
    title: str | None = None
    creator: str | None = None
    translator: str | None = None
    release_year: int | str | None = None
    genres: list[str] | str | None = None
    subgenre: str | None = None
    description: str | None = None
    cover_url: str | None = None
    trailer_url: str | None = None
    runtime_or_pages: str | None = None
    status: str | None = None
    rating: str | None = None
    pass_reason: str | None = None
    notes: str | None = None
    stack_rank: int | None = None
    in_progress: bool | None = None


class CsvImportPayload(BaseModel):
    medium: str
    csv_text: str


class ExploreStartPayload(BaseModel):
    medium: str = "book"
    genre: str = ""
    query: str = ""
    label: str = ""
    surprise: bool = False
    refiners: dict[str, Any] = Field(default_factory=dict)
    verify_external: bool = True


class ExploreRefinePayload(BaseModel):
    trail_id: str
    parent_step_id: str = ""
    label: str = ""
    steer_prompt: str = ""
    anchor_title: str = ""
    anchor_creator: str = ""
    reroll: bool = False
    refiners: dict[str, Any] = Field(default_factory=dict)
    verify_external: bool = True


class DeepLookPayload(BaseModel):
    medium: str
    title: str
    creator: str = ""
    release_year: int | None = None
    description: str = ""


class TasteNotesPayload(BaseModel):
    medium: str
    notes: str = ""


class PullSyncPayload(BaseModel):
    full: bool = False


class CreateThreadPayload(BaseModel):
    medium: str = "book"
    title: str = "Curator Chat"


class AdvisorChatPayload(BaseModel):
    message: str
    medium: str = "book"
    trail_id: str = ""
    active_tab: str = ""


def parse_bool_flag(raw: Any, default: bool = True) -> bool:
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return default
    val = str(raw).strip().lower()
    if val in {"0", "false", "no", "off"}:
        return False
    if val in {"1", "true", "yes", "on"}:
        return True
    return default


async def parse_media_research_request(request: Request) -> dict[str, Any]:
    """Parse JSON, form-urlencoded, or multipart research/quick-add payloads with streaming byte caps."""
    parsed = await parse_multipart_or_json(
        request,
        max_file_bytes=DEFAULT_MAX_MEDIA_BYTES,
        max_files=4,
        allow_json=True,
        file_field_hints=("file", "image", "media"),
        lowercase_field_names=True,
    )

    medium = parsed.first_field("medium")
    title = parsed.first_field("title")
    query = parsed.first_field("query")
    text = parsed.first_field("text")
    status = parsed.first_field("status", default="want")
    rating = parsed.first_field("rating")
    raw_verify = parsed.first_field("verify_external", default="")
    verify_external = parse_bool_flag(raw_verify, default=True) if raw_verify != "" else True

    upload = parsed.first_file("file", "image", "media") or parsed.first_file()
    media_bytes: bytes | None = None
    mime_type = ""
    filename = ""
    if upload is not None:
        media_bytes = upload.data
        mime_type = upload.content_type
        filename = upload.filename

    combined_query = " ".join((query or title or text or "").split())[:2000]
    return {
        "medium": medium.strip().lower(),
        "query": combined_query,
        "status": status.strip().lower(),
        "rating": rating.strip(),
        "verify_external": verify_external,
        "media_bytes": media_bytes,
        "mime_type": mime_type,
        "filename": filename,
    }
