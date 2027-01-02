"""Authenticated loopback internal bridge routes for cross-app Memory integration."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from toolbox_core.bridges import build_context_envelope, verify_internal_bridge_request
from toolbox_core.gemini_extract import DEFAULT_MAX_MEDIA_BYTES, ExtractionError
from toolbox_core.preferences import effective_suite_tz
from toolbox_core.uploads import UploadError, parse_multipart_or_json

from app import memory_ai
from app.routes.deps import get_db, get_settings, get_suite_prefs_db, save_card_image_bytes

router = APIRouter()


class InternalDeckPatchPayload(BaseModel):
    email: str = Field(min_length=1)
    name: str = Field(min_length=1, max_length=80)
    daily_new_limit: int | None = Field(default=None, ge=1, le=200)
    tts_dialect: str | None = Field(default=None, max_length=24)


class InternalBulkCardsPayload(BaseModel):
    email: str = Field(min_length=1)
    deck: str = Field(default="General", max_length=80)
    daily_new_limit: int | None = Field(default=None, ge=1, le=200)
    tts_dialect: str = Field(default="", max_length=24)
    cards: list[dict[str, Any]] = Field(default_factory=list, max_length=250)


class InternalDraftPayload(BaseModel):
    email: str = Field(min_length=1)
    source_text: str = Field(default="", max_length=8000)
    source_heading: str = Field(default="", max_length=240)
    deck_hint: str = Field(default="", max_length=80)
    source_app: str = Field(default="", max_length=40)


def _verify(request: Request) -> None:
    cfg = get_settings(request)
    verify_internal_bridge_request(request, cfg.internal_context_token)


def _tz_for_email(request: Request, email: str) -> str:
    return effective_suite_tz(get_suite_prefs_db(request).get_prefs(email)) or "UTC"


@router.get("/internal/context")
def internal_context(
    request: Request,
    email: str = Query(default=""),
    source_app: str = Query(default=""),
) -> dict[str, Any]:
    _verify(request)
    clean_email = email.strip().lower()
    if not clean_email:
        return build_context_envelope("memory", found=False, data={})
    db = get_db(request)
    user = db.get_user_by_email(clean_email)
    if not user:
        return build_context_envelope("memory", found=False, data={})
    tz_name = _tz_for_email(request, clean_email)
    decks = db.list_decks(user["id"], tz_name=tz_name)
    insights = db.get_review_insights(user["id"], tz_name=tz_name)
    summary = db.get_summary_for_source(user["id"], source_app=source_app, tz_name=tz_name)
    leeches = db.list_cards(user["id"], only_leeches=True, include_suspended=False, limit=10)
    due_total = int(summary["global_due_count"])
    highlights = [
        f"{due_total} cards due across {len(decks)} deck{'s' if len(decks) != 1 else ''}",
        f"{summary['reviewed_today']} reviewed today · {insights['streak_days']}d streak",
    ]
    if leeches:
        highlights.append(f"{len(leeches)} leech card{'s' if len(leeches) != 1 else ''} needing care")
    return build_context_envelope(
        "memory",
        found=True,
        highlights=highlights,
        data={
            "due_total": due_total,
            "source_due_count": summary["due_count"],
            "total_cards": insights["counts"]["active"],
            "reviewed_today": summary["reviewed_today"],
            "streak_days": insights["streak_days"],
            "decks": [
                {
                    "id": d["id"],
                    "name": d["name"],
                    "due_total": d["due_total"],
                    "active_cards": d["active_cards"],
                    "daily_new_limit": d["daily_new_limit"],
                    "tts_dialect": d["tts_dialect"],
                }
                for d in decks
            ],
            "top_leeches": [
                {"id": c["id"], "deck": c["deck"], "front": c["front"][:120], "lapses": c["lapses"]}
                for c in leeches
            ],
        },
    )


@router.get("/internal/memory/decks")
def internal_list_decks(
    request: Request,
    email: str = Query(default=""),
) -> dict[str, Any]:
    _verify(request)
    clean_email = email.strip().lower()
    if not clean_email:
        return {"decks": []}
    db = get_db(request)
    user = db.get_user_by_email(clean_email)
    if not user:
        return {"decks": []}
    tz_name = _tz_for_email(request, clean_email)
    return {"decks": db.list_decks(user["id"], tz_name=tz_name)}


@router.patch("/internal/memory/decks")
def internal_patch_deck(
    body: InternalDeckPatchPayload,
    request: Request,
) -> dict[str, Any]:
    _verify(request)
    db = get_db(request)
    user = db.ensure_user_for_bridge(body.email)
    deck = db.update_deck_by_name(
        user["id"],
        body.name,
        daily_new_limit=body.daily_new_limit,
        tts_dialect=body.tts_dialect,
    )
    return {"ok": True, "deck": deck}


@router.get("/internal/memory/summary")
def internal_summary(
    request: Request,
    email: str = Query(default=""),
    source_app: str = Query(default=""),
) -> dict[str, Any]:
    _verify(request)
    clean_email = email.strip().lower()
    if not clean_email:
        return {"due_count": 0, "global_due_count": 0, "total_cards": 0, "reviewed_today": 0, "by_source_id": {}, "by_deck": {}}
    db = get_db(request)
    user = db.get_user_by_email(clean_email)
    if not user:
        return {"due_count": 0, "global_due_count": 0, "total_cards": 0, "reviewed_today": 0, "by_source_id": {}, "by_deck": {}}
    tz_name = _tz_for_email(request, clean_email)
    return db.get_summary_for_source(user["id"], source_app=source_app, tz_name=tz_name)


@router.get("/internal/memory/cards")
def internal_list_cards(
    request: Request,
    email: str = Query(default=""),
    source_app: str = Query(default=""),
    source_id: str = Query(default=""),
) -> dict[str, Any]:
    _verify(request)
    clean_email = email.strip().lower()
    if not clean_email or not source_app.strip():
        return {"cards": []}
    db = get_db(request)
    user = db.get_user_by_email(clean_email)
    if not user:
        return {"cards": []}
    cards = db.list_cards_for_source(user["id"], source_app=source_app, source_id=source_id)
    return {"cards": cards}


@router.post("/internal/memory/cards")
async def internal_create_card(request: Request) -> dict[str, Any]:
    _verify(request)
    cfg = get_settings(request)
    db = get_db(request)
    content_type = (request.headers.get("content-type") or "").lower()
    media_bytes: bytes | None = None
    media_mime = ""
    raw_data: dict[str, Any] = {}

    if "multipart/form-data" in content_type:
        try:
            parsed = await parse_multipart_or_json(
                request, max_file_bytes=DEFAULT_MAX_MEDIA_BYTES, max_files=1
            )
        except UploadError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        raw_json = parsed.first_field("payload_json").strip()
        if raw_json:
            try:
                loaded = json.loads(raw_json)
                if isinstance(loaded, dict):
                    raw_data.update(loaded)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="Invalid payload_json.") from exc
        up = parsed.first_file()
        if up is not None:
            media_bytes = up.data
            media_mime = up.content_type
    else:
        try:
            body = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid JSON.") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=422, detail="Expected JSON object.")
        raw_data = body

    email = str(raw_data.get("email") or "").strip().lower()
    front = str(raw_data.get("front") or "").strip()
    back = str(raw_data.get("back") or "").strip()
    ctype = "cloze" if str(raw_data.get("card_type") or "").lower() == "cloze" else "basic"
    if not email or not front or (ctype == "basic" and not back):
        raise HTTPException(status_code=400, detail="email, front, and back (for basic cards) are required.")

    raw_tags = raw_data.get("tags")
    clean_tags: list[str] = raw_tags if isinstance(raw_tags, list) else []
    raw_ref = raw_data.get("source_ref")
    clean_ref: dict[str, Any] | None = raw_ref if isinstance(raw_ref, dict) else None
    user = db.ensure_user_for_bridge(email)
    card = db.create_card(
        user["id"],
        deck=str(raw_data.get("deck") or "General"),
        card_type=ctype,
        front=front,
        back=back,
        hint=str(raw_data.get("hint") or ""),
        notes=str(raw_data.get("notes") or ""),
        tags=clean_tags,
        svg_markup=str(raw_data.get("svg_markup") or ""),
        tts_dialect=str(raw_data.get("tts_dialect") or ""),
        audio_first=bool(raw_data.get("audio_first")),
        audio_text=str(raw_data.get("audio_text") or ""),
        daily_new_limit=raw_data.get("daily_new_limit"),
        source_app=str(raw_data.get("source_app") or ""),
        source_id=str(raw_data.get("source_id") or ""),
        source_ref=clean_ref,
        source_label=str(raw_data.get("source_label") or ""),
        source_url=str(raw_data.get("source_url") or ""),
        dedupe_key=str(raw_data.get("dedupe_key") or ""),
    )
    if media_bytes:
        side = "back" if str(raw_data.get("media_side") or "") == "back" else "front"
        rel = save_card_image_bytes(
            cfg,
            user_id=user["id"],
            card_id=card["id"],
            side=side,
            raw_bytes=media_bytes,
            mime_type=media_mime,
        )
        updated = db.set_card_media_path(user["id"], card["id"], side, rel)
        if updated:
            card = updated
    return {"ok": True, "card": card}


@router.post("/internal/memory/cards/bulk")
def internal_create_cards_bulk(
    body: InternalBulkCardsPayload,
    request: Request,
) -> dict[str, Any]:
    _verify(request)
    db = get_db(request)
    user = db.ensure_user_for_bridge(body.email)
    res = db.create_cards_bulk(
        user["id"],
        body.cards,
        default_deck=body.deck,
        daily_new_limit=body.daily_new_limit,
        tts_dialect=body.tts_dialect,
    )
    return {"ok": True, **res}


@router.delete("/internal/memory/cards/{card_id}")
def internal_delete_card(
    card_id: str,
    request: Request,
    email: str = Query(default=""),
) -> dict[str, Any]:
    _verify(request)
    clean_email = email.strip().lower()
    if not clean_email:
        raise HTTPException(status_code=400, detail="email is required.")
    db = get_db(request)
    user = db.get_user_by_email(clean_email)
    if not user:
        return {"ok": True, "deleted": False}
    deleted = db.delete_card(user["id"], card_id)
    return {"ok": True, "deleted": deleted}


@router.post("/internal/memory/draft")
async def internal_draft_card(
    body: InternalDraftPayload,
    request: Request,
) -> dict[str, Any]:
    _verify(request)
    cfg = get_settings(request)
    db = get_db(request)
    user = db.ensure_user_for_bridge(body.email)
    try:
        draft, usage, model_used = await asyncio.to_thread(
            memory_ai.draft_single_card,
            cfg,
            source_text=body.source_text,
            source_heading=body.source_heading,
            deck_hint=body.deck_hint,
            source_app=body.source_app,
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    if usage:
        await asyncio.to_thread(
            db.record_usage, user["id"], workflow="bridge_card_draft", model=model_used, usage=usage
        )
    return {"ok": True, "draft": draft}
