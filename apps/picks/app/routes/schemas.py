"""Pydantic request schemas and multimodal form/JSON request parser for Picks routes."""

from __future__ import annotations

from email.parser import BytesParser
from email.policy import default as email_default_policy
from typing import Any
from urllib.parse import parse_qs

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field
from starlette.datastructures import UploadFile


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


class CsvImportPayload(BaseModel):
    medium: str
    csv_text: str


class ExploreStartPayload(BaseModel):
    medium: str = "book"
    genre: str = ""
    query: str = ""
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
    """Parse JSON, form-urlencoded, or multipart research/quick-add payloads (stdlib fallback if no multipart)."""
    content_type = (request.headers.get("content-type") or "").lower()
    medium = ""
    title = ""
    query = ""
    text = ""
    status = "want"
    rating = ""
    verify_external = True
    media_bytes: bytes | None = None
    mime_type = ""
    filename = ""

    if "application/json" in content_type or not content_type:
        try:
            body = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
        medium = str(body.get("medium") or "")
        title = str(body.get("title") or "")
        query = str(body.get("query") or "")
        text = str(body.get("text") or "")
        status = str(body.get("status") or "want")
        rating = str(body.get("rating") or "")
        verify_external = parse_bool_flag(body.get("verify_external"), default=True)
    elif "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        try:
            form = await request.form()
            medium = str(form.get("medium") or "")
            title = str(form.get("title") or "")
            query = str(form.get("query") or "")
            text = str(form.get("text") or "")
            status = str(form.get("status") or "want")
            rating = str(form.get("rating") or "")
            verify_external = parse_bool_flag(form.get("verify_external"), default=True)
            upload = form.get("file") or form.get("image") or form.get("media")
            if isinstance(upload, UploadFile):
                raw_filename = str(upload.filename or "")
                raw_mime = str(upload.content_type or "")
                if raw_filename or raw_mime:
                    media_bytes = await upload.read()
                    mime_type = raw_mime
                    filename = raw_filename
        except (RuntimeError, AssertionError) as exc:
            if "python-multipart" not in str(exc):
                raise HTTPException(status_code=400, detail="Could not parse form payload.") from exc
            raw_body = await request.body()
            if "multipart/form-data" in content_type:
                raw_ct = request.headers.get("content-type") or ""
                header_bytes = f"Content-Type: {raw_ct}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1")
                msg = BytesParser(policy=email_default_policy).parsebytes(header_bytes + raw_body)
                if msg.is_multipart():
                    for part in msg.iter_parts():
                        raw_disp = part.get_param("name", header="content-disposition")
                        if isinstance(raw_disp, tuple):
                            disp_name = (raw_disp[2] or "").strip().lower()
                        elif isinstance(raw_disp, str):
                            disp_name = raw_disp.strip().lower()
                        else:
                            disp_name = ""
                        part_filename = part.get_filename() or ""
                        raw_payload = part.get_payload(decode=True)
                        payload = raw_payload if isinstance(raw_payload, bytes) else b""
                        if part_filename or disp_name in {"file", "image", "media"}:
                            if media_bytes is None:
                                media_bytes = payload
                                mime_type = part.get_content_type() or ""
                                filename = part_filename
                        elif disp_name == "medium":
                            medium = payload.decode("utf-8", errors="replace")
                        elif disp_name == "title":
                            title = payload.decode("utf-8", errors="replace")
                        elif disp_name == "query":
                            query = payload.decode("utf-8", errors="replace")
                        elif disp_name == "text":
                            text = payload.decode("utf-8", errors="replace")
                        elif disp_name == "status":
                            status = payload.decode("utf-8", errors="replace")
                        elif disp_name == "rating":
                            rating = payload.decode("utf-8", errors="replace")
                        elif disp_name == "verify_external":
                            verify_external = parse_bool_flag(
                                payload.decode("utf-8", errors="replace"), default=True
                            )
            else:
                parsed = parse_qs(raw_body.decode("utf-8", errors="replace"), keep_blank_values=True)
                medium = (parsed.get("medium") or [""])[0]
                title = (parsed.get("title") or [""])[0]
                query = (parsed.get("query") or [""])[0]
                text = (parsed.get("text") or [""])[0]
                status = (parsed.get("status") or ["want"])[0]
                rating = (parsed.get("rating") or [""])[0]
                if "verify_external" in parsed:
                    verify_external = parse_bool_flag(parsed["verify_external"][0], default=True)
    else:
        raise HTTPException(
            status_code=415,
            detail="Unsupported Content-Type. Send application/json or multipart/form-data.",
        )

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
