"""AI flashcard generation and drafting routes for Learn (saved to Memory)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import ValidationError

from app import learn_ai
from app.routes.deps import (
    check_usage_caps,
    get_db,
    get_settings,
    parse_card_draft_form,
    require_user,
)
from app.routes.schemas import CardDraftRequest
from toolbox_core.gemini_extract import ExtractionError

router = APIRouter()


@router.post("/api/lessons/{lesson_id}/cards/generate")
def api_generate_lesson_cards(
    lesson_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    check_usage_caps(cfg, db, user)
    bundle = db.get_lesson_bundle(user["id"], lesson_id)
    if not bundle:
        raise HTTPException(status_code=404, detail="Lesson not found.")
    drafts, usage, model_used = learn_ai.generate_lesson_cards(
        cfg,
        lesson_bundle=bundle,
    )
    if usage.get("total_tokens"):
        db.record_usage(user["id"], workflow="cards_generate", model=model_used, usage=usage)
    return {"cards": drafts}


@router.post("/api/cards/draft")
async def api_draft_card(
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    await asyncio.to_thread(check_usage_caps, cfg, db, user)
    content_type = (request.headers.get("content-type") or "").lower()

    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        text, lesson_id, media_bytes, mime_type, filename = await parse_card_draft_form(
            request, content_type
        )
        lesson_title = ""
        domain_name = ""
        if lesson_id:
            row = await asyncio.to_thread(db.get_lesson_row, user["id"], lesson_id)
            if row:
                lesson_title = str(row["title"])
                domain_name = str(row["domain_name"])

        if not text and not media_bytes:
            raise HTTPException(
                status_code=400,
                detail="Provide text, a URL, or an image/PDF to extract a flashcard.",
            )

        try:
            draft, model_used = await asyncio.to_thread(
                learn_ai.extract_flashcard_draft,
                cfg,
                text=text,
                media_bytes=media_bytes,
                mime_type=mime_type,
                filename=filename,
                lesson_title=lesson_title,
                domain_name=domain_name,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        return {"draft": draft, "model_used": model_used}

    try:
        raw_json = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid JSON request body.") from exc
    try:
        body = CardDraftRequest.model_validate(raw_json)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=exc.errors()) from exc

    lesson_title = "Topic"
    domain_name = "General"
    if body.lesson_id:
        row = await asyncio.to_thread(db.get_lesson_row, user["id"], body.lesson_id)
        if row:
            lesson_title = str(row["title"])
            domain_name = str(row["domain_name"])
    draft, usage, model_used = await asyncio.to_thread(
        learn_ai.draft_flashcard,
        cfg,
        lesson_title=lesson_title,
        domain_name=domain_name,
        source_heading=body.source_heading,
        source_text=body.source_text,
    )
    if usage.get("total_tokens"):
        await asyncio.to_thread(
            db.record_usage,
            user["id"],
            workflow="card_draft",
            model=model_used,
            usage=usage,
        )
    return {"draft": draft, "model_used": model_used}
