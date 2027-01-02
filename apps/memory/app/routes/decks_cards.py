"""Deck CRUD, flashcard CRUD/extraction, media serving, leech rewriter, and native TTS routes."""

from __future__ import annotations

import asyncio
import json
import mimetypes
import re
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from toolbox_core.gemini_extract import DEFAULT_MAX_MEDIA_BYTES, ExtractionError
from toolbox_core.tts import TTSError
from toolbox_core.uploads import UploadError, parse_multipart_or_json

from app import memory_ai
from app.routes.deps import (
    enforce_usage_caps,
    get_db,
    get_settings,
    get_tts,
    require_user,
    resolve_card_media_file,
    resolve_user_tz,
    save_card_image_bytes,
)

router = APIRouter()


class DeckCreatePayload(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    daily_new_limit: int | None = Field(default=None, ge=1, le=200)
    tts_dialect: str = Field(default="", max_length=24)


class DeckUpdatePayload(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, max_length=300)
    daily_new_limit: int | None = Field(default=None, ge=1, le=200)
    clear_daily_new_limit: bool = False
    tts_dialect: str | None = Field(default=None, max_length=24)
    archived: bool | None = None


class CardCreatePayload(BaseModel):
    deck: str = Field(default="General", min_length=1, max_length=80)
    deck_id: str = Field(default="", max_length=80)
    card_type: Literal["basic", "cloze"] = "basic"
    front: str = Field(min_length=1, max_length=1200)
    back: str = Field(default="", max_length=2000)
    hint: str = Field(default="", max_length=300)
    notes: str = Field(default="", max_length=1200)
    tags: list[str] = Field(default_factory=list)
    svg_markup: str = Field(default="", max_length=120_000)
    tts_dialect: str = Field(default="", max_length=24)
    audio_first: bool = False
    audio_text: str = Field(default="", max_length=500)
    media_side: Literal["front", "back"] = "front"


class CardUpdatePayload(BaseModel):
    deck: str | None = Field(default=None, max_length=80)
    deck_id: str | None = Field(default=None, max_length=80)
    card_type: Literal["basic", "cloze"] | None = None
    front: str | None = Field(default=None, max_length=1200)
    back: str | None = Field(default=None, max_length=2000)
    hint: str | None = Field(default=None, max_length=300)
    notes: str | None = Field(default=None, max_length=1200)
    tags: list[str] | None = None
    svg_markup: str | None = Field(default=None, max_length=120_000)
    tts_dialect: str | None = Field(default=None, max_length=24)
    audio_first: bool | None = None
    audio_text: str | None = Field(default=None, max_length=500)
    suspended: bool | None = None


class BulkCardsPayload(BaseModel):
    deck: str = Field(default="General", max_length=80)
    daily_new_limit: int | None = Field(default=None, ge=1, le=200)
    tts_dialect: str = Field(default="", max_length=24)
    cards: list[dict[str, Any]] = Field(default_factory=list, max_length=250)


class TTSPhrasePayload(BaseModel):
    text: str = Field(min_length=1, max_length=450)
    voice_dialect: str = Field(default="en-US", max_length=24)
    speed: str = Field(default="normal", max_length=12)


# ── Decks ──


@router.get("/api/decks")
def api_list_decks(
    request: Request,
    include_archived: bool = Query(default=False),
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    tz_name = resolve_user_tz(request, user)
    decks = db.list_decks(user["id"], tz_name=tz_name, include_archived=include_archived)
    return {"decks": decks}


@router.post("/api/decks")
def api_create_deck(
    body: DeckCreatePayload,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    deck = db.ensure_deck(
        user["id"],
        body.name,
        description=body.description,
        daily_new_limit=body.daily_new_limit,
        tts_dialect=body.tts_dialect,
    )
    return {"ok": True, "deck": deck}


@router.patch("/api/decks/{deck_id}")
def api_update_deck(
    deck_id: str,
    body: DeckUpdatePayload,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    try:
        deck = db.update_deck(
            user["id"],
            deck_id,
            name=body.name,
            description=body.description,
            daily_new_limit=body.daily_new_limit,
            clear_daily_new_limit=body.clear_daily_new_limit,
            tts_dialect=body.tts_dialect,
            archived=body.archived,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deck:
        raise HTTPException(status_code=404, detail="Deck not found.")
    return {"ok": True, "deck": deck}


@router.delete("/api/decks/{deck_id}")
def api_delete_deck(
    deck_id: str,
    request: Request,
    move_to_deck_id: str = Query(default=""),
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    if not db.delete_deck(user["id"], deck_id, move_cards_to_deck_id=move_to_deck_id):
        raise HTTPException(status_code=404, detail="Deck not found.")
    return {"ok": True}


# ── Cards ──


@router.get("/api/cards")
def api_list_cards(
    request: Request,
    deck_id: str = Query(default=""),
    source_app: str = Query(default=""),
    tag: str = Query(default=""),
    q: str = Query(default=""),
    only_leeches: bool = Query(default=False),
    include_suspended: bool = Query(default=True),
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    cards = db.list_cards(
        user["id"],
        deck_id=deck_id,
        source_app=source_app,
        tag=tag,
        query=q,
        only_leeches=only_leeches,
        include_suspended=include_suspended,
    )
    return {"cards": cards}


@router.post("/api/cards")
async def api_create_card(
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    content_type = (request.headers.get("content-type") or "").lower()
    uploaded_bytes: bytes | None = None
    uploaded_mime = ""
    raw_data: dict[str, Any] = {}

    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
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
        for k, vals in parsed.fields.items():
            if k == "payload_json" or not vals:
                continue
            v = vals[0]
            if k == "tags":
                try:
                    raw_data[k] = json.loads(v)
                except ValueError:
                    raw_data[k] = [t.strip() for t in v.split(",") if t.strip()]
            elif k == "audio_first":
                raw_data[k] = v.strip().lower() in {"1", "true", "yes", "on"}
            else:
                raw_data[k] = v
        up = parsed.first_file()
        if up is not None:
            uploaded_bytes = up.data
            uploaded_mime = up.content_type
    else:
        try:
            raw_body = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Invalid JSON request body.") from exc
        if not isinstance(raw_body, dict):
            raise HTTPException(status_code=422, detail="Expected JSON object.")
        raw_data = raw_body

    try:
        body = CardCreatePayload.model_validate(raw_data)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if body.card_type == "basic" and not body.back.strip():
        raise HTTPException(status_code=400, detail="Basic cards require both front and back.")

    card = db.create_card(
        user["id"],
        deck=body.deck,
        deck_id=body.deck_id,
        card_type=body.card_type,
        front=body.front,
        back=body.back,
        hint=body.hint,
        notes=body.notes,
        tags=body.tags,
        svg_markup=body.svg_markup,
        tts_dialect=body.tts_dialect,
        audio_first=body.audio_first,
        audio_text=body.audio_text,
    )
    if uploaded_bytes:
        rel = save_card_image_bytes(
            cfg,
            user_id=user["id"],
            card_id=card["id"],
            side=body.media_side,
            raw_bytes=uploaded_bytes,
            mime_type=uploaded_mime,
        )
        updated = db.set_card_media_path(user["id"], card["id"], body.media_side, rel)
        if updated:
            card = updated
    return {"ok": True, "card": card}


@router.post("/api/cards/bulk")
def api_create_cards_bulk(
    body: BulkCardsPayload,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    res = db.create_cards_bulk(
        user["id"],
        body.cards,
        default_deck=body.deck,
        daily_new_limit=body.daily_new_limit,
        tts_dialect=body.tts_dialect,
    )
    return {"ok": True, **res}


@router.post("/api/cards/extract")
async def api_extract_cards(
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    await asyncio.to_thread(enforce_usage_caps, request, user)
    try:
        parsed = await parse_multipart_or_json(
            request, max_file_bytes=DEFAULT_MAX_MEDIA_BYTES, max_files=1
        )
    except UploadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    text = parsed.first_field("text")
    deck_hint = parsed.first_field("deck")
    media_bytes: bytes | None = None
    mime_type = ""
    filename = ""
    up = parsed.first_file()
    if up is not None:
        media_bytes = up.data
        mime_type = up.content_type
        filename = up.filename

    try:
        extracted, usage, model_used = await asyncio.to_thread(
            memory_ai.extract_cards_from_input,
            cfg,
            text=text,
            media_bytes=media_bytes,
            mime_type=mime_type,
            filename=filename,
            deck_hint=deck_hint,
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    if usage:
        await asyncio.to_thread(
            db.record_usage, user["id"], workflow="cards_extract", model=model_used, usage=usage
        )
    return {"ok": True, **extracted}


@router.patch("/api/cards/{card_id}")
def api_update_card(
    card_id: str,
    body: CardUpdatePayload,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    card = db.update_card(user["id"], card_id, body.model_dump(exclude_none=True))
    if not card:
        raise HTTPException(status_code=404, detail="Card not found.")
    return {"ok": True, "card": card}


@router.delete("/api/cards/{card_id}")
def api_delete_card(
    card_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    if not db.delete_card(user["id"], card_id):
        raise HTTPException(status_code=404, detail="Card not found.")
    return {"ok": True}


@router.post("/api/cards/{card_id}/media/{side}")
async def api_upload_card_media(
    card_id: str,
    side: Literal["front", "back"],
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    if not db.get_card(user["id"], card_id):
        raise HTTPException(status_code=404, detail="Card not found.")
    try:
        parsed = await parse_multipart_or_json(
            request, max_file_bytes=DEFAULT_MAX_MEDIA_BYTES, max_files=1
        )
    except UploadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    up = parsed.first_file()
    if up is None:
        raise HTTPException(status_code=400, detail="Provide an image file.")
    rel = save_card_image_bytes(
        cfg,
        user_id=user["id"],
        card_id=card_id,
        side=side,
        raw_bytes=up.data,
        mime_type=up.content_type,
    )
    card = db.set_card_media_path(user["id"], card_id, side, rel)
    return {"ok": True, "card": card}


@router.get("/api/cards/{card_id}/media/{side}")
def api_get_card_media(
    card_id: str,
    side: Literal["front", "back"],
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> FileResponse:
    cfg = get_settings(request)
    db = get_db(request)
    rel = db.get_card_media_path(user["id"], card_id, side)
    target = resolve_card_media_file(cfg, user["id"], rel) if rel else None
    if not target:
        raise HTTPException(status_code=404, detail="Card image not found.")
    media_type = mimetypes.guess_type(target.name)[0] or "image/png"
    return FileResponse(
        target,
        media_type=media_type,
        headers={"Cache-Control": "private, max-age=604800"},
    )


@router.post("/api/cards/{card_id}/rewrite-leech")
async def api_rewrite_leech(
    card_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    await asyncio.to_thread(enforce_usage_caps, request, user)
    card = db.get_card(user["id"], card_id)
    if not card:
        raise HTTPException(status_code=404, detail="Card not found.")
    try:
        suggestion, usage, model_used = await asyncio.to_thread(
            memory_ai.rewrite_leech_card,
            cfg,
            front=card["front"],
            back=card["back"],
            hint=card["hint"],
            notes=card["notes"],
            lapses=card["lapses"],
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    if usage:
        await asyncio.to_thread(
            db.record_usage, user["id"], workflow="rewrite_leech", model=model_used, usage=usage
        )
    return {"ok": True, "suggestion": suggestion}


# ── Cached Native TTS ──


def _spoken_text_for_card(card: dict[str, Any]) -> str:
    if card.get("audio_text"):
        return str(card["audio_text"]).strip()
    front = str(card.get("front") or "")
    quoted = re.search(r"«([^»]+)»", front)
    if quoted:
        return quoted.group(1).strip()
    if card.get("card_type") == "cloze":
        return re.sub(r"\{\{c\d+::([^}:]+)(?:::[^}]*)?\}\}", r"\1", front).strip()
    if card.get("audio_first"):
        return front.strip()
    return str(card.get("back") or front).strip()


@router.get("/api/tts/card/{card_id}")
def api_tts_card(
    card_id: str,
    request: Request,
    speed: str = Query(default="normal"),
    user: dict[str, Any] = Depends(require_user),
) -> FileResponse:
    db = get_db(request)
    tts = get_tts(request)
    card = db.get_card(user["id"], card_id)
    if not card:
        raise HTTPException(status_code=404, detail="Card not found.")
    enforce_usage_caps(request, user)
    spoken = _spoken_text_for_card(card)
    dialect = card.get("effective_tts_dialect") or "en-US"
    try:
        wav_path, cached, usage = tts.synthesize_or_get_cached(
            user_id=user["id"],
            text=spoken,
            voice_dialect=dialect,
            speed=speed,
        )
    except TTSError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    if not cached and usage:
        db.record_usage(user["id"], workflow="tts", model=tts.tts_model, usage=usage)
    return FileResponse(
        wav_path,
        media_type="audio/wav",
        headers={"Cache-Control": "private, max-age=604800", "X-TTS-Cached": "1" if cached else "0"},
    )


@router.post("/api/tts/phrase")
def api_tts_phrase(
    body: TTSPhrasePayload,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> FileResponse:
    db = get_db(request)
    tts = get_tts(request)
    enforce_usage_caps(request, user)
    try:
        wav_path, cached, usage = tts.synthesize_or_get_cached(
            user_id=user["id"],
            text=body.text,
            voice_dialect=body.voice_dialect,
            speed=body.speed,
        )
    except TTSError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    if not cached and usage:
        db.record_usage(user["id"], workflow="tts", model=tts.tts_model, usage=usage)
    return FileResponse(
        wav_path,
        media_type="audio/wav",
        headers={"Cache-Control": "private, max-age=604800", "X-TTS-Cached": "1" if cached else "0"},
    )
