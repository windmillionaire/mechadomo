"""FSRS review queue, flashcard CRUD/extraction, and cached native TTS routes."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.audio_coach import AudioCoachError
from app.extractor import extract_cards
from app.fsrs import parse_iso_utc
from app.routes.deps import (
    AppRuntime,
    enforce_usage_caps,
    get_current_user,
    get_runtime,
    parse_form_or_json,
    resolve_user_profile,
    resolve_user_tz,
)
from toolbox_core.gemini_extract import DEFAULT_MAX_MEDIA_BYTES, ExtractionError

router = APIRouter()


class CardCreatePayload(BaseModel):
    profile_id: str = ""
    deck: str = "General"
    card_type: str = "recall"
    front: str
    back: str
    example: str = ""
    notes: str = ""
    voice_dialect: str = ""
    video_id: str = ""
    clip_start_sec: int = 0
    clip_end_sec: int = 0


class CardUpdatePayload(BaseModel):
    deck: str | None = None
    card_type: str | None = None
    front: str | None = None
    back: str | None = None
    example: str | None = None
    notes: str | None = None
    voice_dialect: str | None = None
    suspended: bool | None = None


class CardImportPayload(BaseModel):
    profile_id: str = ""
    cards: list[dict[str, Any]]


class ReviewGradePayload(BaseModel):
    card_id: str
    grade: int
    elapsed_ms: int = 0
    speaking_attempt_id: str = ""
    client_review_id: str = ""
    reviewed_at: str = ""


class ReviewSyncPayload(BaseModel):
    reviews: list[ReviewGradePayload] = Field(max_length=200)


class ReviewUndoPayload(BaseModel):
    review_log_id: str = ""
    client_review_id: str = ""
    card_id: str = ""


class TTSPhrasePayload(BaseModel):
    text: str
    voice_dialect: str = "es-MX"
    speed: str = "normal"


# ── FSRS Review Queue ──


@router.get("/api/review/queue")
def review_queue(
    request: Request,
    profile_id: str = Query(default=""),
    deck: str = Query(default=""),
    limit: int = Query(default=30, ge=1, le=100),
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    prof = resolve_user_profile(rt, user["id"], profile_id)
    tz = resolve_user_tz(request, rt, user)
    queue = rt.db.get_due_queue(user["id"], prof["id"], deck=deck, limit=limit, tz_name=tz)
    return {"profile": prof, "effective_timezone": tz, **queue}


@router.post("/api/review/grade")
def review_grade(
    body: ReviewGradePayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if body.grade not in {1, 2, 3, 4}:
        raise HTTPException(status_code=400, detail="Grade must be 1, 2, 3, or 4.")
    res = rt.db.record_review(
        user["id"],
        body.card_id,
        grade=body.grade,
        elapsed_ms=body.elapsed_ms,
        speaking_attempt_id=body.speaking_attempt_id,
        client_review_id=body.client_review_id,
        reviewed_at=parse_iso_utc(body.reviewed_at),
    )
    if not res:
        raise HTTPException(status_code=404, detail="Card not found.")
    return {"ok": True, **res}


@router.post("/api/review/undo")
def review_undo(
    body: ReviewUndoPayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if not (body.review_log_id.strip() or body.client_review_id.strip() or body.card_id.strip()):
        raise HTTPException(
            status_code=400,
            detail="Provide review_log_id, client_review_id, or card_id.",
        )
    try:
        res = rt.db.undo_review(
            user["id"],
            review_log_id=body.review_log_id,
            client_review_id=body.client_review_id,
            card_id=body.card_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not res:
        raise HTTPException(status_code=404, detail="Review log not found.")
    return {"ok": True, **res}


@router.post("/api/review/sync")
def review_sync(
    body: ReviewSyncPayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    accepted_ids: list[str] = []
    duplicate_ids: list[str] = []
    rejected_ids: list[str] = []
    for item in body.reviews:
        rid = item.client_review_id
        if not rid.strip() or item.grade not in {1, 2, 3, 4}:
            rejected_ids.append(rid)
            continue
        res = rt.db.record_review(
            user["id"],
            item.card_id,
            grade=item.grade,
            elapsed_ms=item.elapsed_ms,
            speaking_attempt_id=item.speaking_attempt_id,
            client_review_id=item.client_review_id,
            reviewed_at=parse_iso_utc(item.reviewed_at),
        )
        if not res:
            rejected_ids.append(rid)
        elif res.get("deduped"):
            duplicate_ids.append(rid)
        else:
            accepted_ids.append(rid)
    return {
        "ok": not rejected_ids,
        "synced": len(accepted_ids),
        "deduped": len(duplicate_ids),
        "accepted_ids": accepted_ids,
        "duplicate_ids": duplicate_ids,
        "rejected_ids": rejected_ids,
    }


# ── Flashcards ──


@router.get("/api/cards")
def list_cards(
    profile_id: str = Query(default=""),
    deck: str = Query(default=""),
    card_type: str = Query(default=""),
    search: str = Query(default=""),
    include_suspended: bool = Query(default=True),
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    prof = resolve_user_profile(rt, user["id"], profile_id)
    cards = rt.db.list_cards(
        user["id"],
        prof["id"],
        deck=deck,
        card_type=card_type,
        search=search,
        include_suspended=include_suspended,
    )
    decks = rt.db.list_card_decks(user["id"], prof["id"])
    return {"profile_id": prof["id"], "profile": prof, "decks": decks, "cards": cards}


@router.post("/api/cards")
def create_card(
    body: CardCreatePayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if not body.front.strip() or not body.back.strip():
        raise HTTPException(status_code=400, detail="Both front and back are required.")
    prof = resolve_user_profile(rt, user["id"], body.profile_id)
    card = rt.db.add_card(
        user["id"],
        prof["id"],
        deck=body.deck,
        card_type=body.card_type,
        front=body.front,
        back=body.back,
        example=body.example,
        notes=body.notes,
        voice_dialect=body.voice_dialect or prof["spoken_dialect"],
        source="manual",
        video_id=body.video_id,
        clip_start_sec=body.clip_start_sec,
        clip_end_sec=body.clip_end_sec,
    )
    return {"ok": True, "card": card}


@router.post("/api/cards/import")
def import_cards(
    body: CardImportPayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    prof = resolve_user_profile(rt, user["id"], body.profile_id)
    created = rt.db.add_cards_bulk(user["id"], prof["id"], body.cards[:250], source="import")
    return {"ok": True, "imported": len(created), "cards": created}


@router.post("/api/cards/extract")
async def extract_cards_route(
    request: Request,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    await asyncio.to_thread(enforce_usage_caps, rt, user)
    fields, files = await parse_form_or_json(request, max_file_bytes=DEFAULT_MAX_MEDIA_BYTES)
    text = fields.get("text", "")
    pid = fields.get("profile_id", "").strip()

    def _resolve_profile() -> dict[str, Any]:
        return (rt.db.get_profile(user["id"], pid) if pid else None) or rt.db.get_active_profile(user["id"])

    prof = await asyncio.to_thread(_resolve_profile)
    media_tuple = files.get("file") or files.get("image") or files.get("media")
    media_bytes = media_tuple[0] if media_tuple else None
    mime_type = media_tuple[1] if media_tuple else ""
    filename = media_tuple[2] if media_tuple else ""
    try:
        extracted = await asyncio.to_thread(
            extract_cards,
            api_key=rt.cfg.gemini_api_key,
            profile=prof,
            text=text,
            media_bytes=media_bytes,
            mime_type=mime_type,
            filename=filename,
            model=rt.cfg.fast_accent_model,
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return {"ok": True, "profile_id": prof["id"], **extracted}


@router.patch("/api/cards/{card_id}")
def update_card(
    card_id: str,
    body: CardUpdatePayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    card = rt.db.update_card(user["id"], card_id, body.model_dump(exclude_none=True))
    if not card:
        raise HTTPException(status_code=404, detail="Card not found.")
    return {"ok": True, "card": card}


@router.delete("/api/cards/{card_id}")
def delete_card(
    card_id: str,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if not rt.db.delete_card(user["id"], card_id):
        raise HTTPException(status_code=404, detail="Card not found.")
    return {"ok": True}


# ── Cached Native TTS ──


@router.get("/api/tts/card/{card_id}")
def tts_card(
    card_id: str,
    speed: str = Query(default="normal"),
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> FileResponse:
    card = rt.db.get_card(user["id"], card_id)
    if not card:
        raise HTTPException(status_code=404, detail="Card not found.")
    if card["card_type"] == "listen":
        quoted = re.search(r"«([^»]+)»", card["front"])
        spoken_text = quoted.group(1) if quoted else (card["example"] or card["front"])
    elif card["card_type"] == "sign":
        spoken_text = re.sub(r"^(?:SIGN|MENU):\s*", "", card["front"], flags=re.IGNORECASE)
    else:
        spoken_text = card["back"]

    enforce_usage_caps(rt, user)
    try:
        wav_path, cached, usage = rt.tts.synthesize_or_get_cached(
            user_id=user["id"],
            text=spoken_text,
            voice_dialect=card.get("voice_dialect") or "es-MX",
            speed=speed,
        )
    except AudioCoachError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    if not cached and usage:
        rt.db.log_usage(
            user_id=user["id"],
            workflow="tts",
            model=rt.cfg.tts_model,
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
        )
    return FileResponse(
        wav_path,
        media_type="audio/wav",
        headers={"Cache-Control": "private, max-age=604800", "X-TTS-Cached": "1" if cached else "0"},
    )


@router.post("/api/tts/phrase")
def tts_phrase(
    body: TTSPhrasePayload,
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> FileResponse:
    enforce_usage_caps(rt, user)
    try:
        wav_path, cached, usage = rt.tts.synthesize_or_get_cached(
            user_id=user["id"],
            text=body.text,
            voice_dialect=body.voice_dialect,
            speed=body.speed,
        )
    except AudioCoachError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    if not cached and usage:
        rt.db.log_usage(
            user_id=user["id"],
            workflow="tts",
            model=rt.cfg.tts_model,
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
        )
    return FileResponse(
        wav_path,
        media_type="audio/wav",
        headers={"Cache-Control": "private, max-age=604800", "X-TTS-Cached": "1" if cached else "0"},
    )
