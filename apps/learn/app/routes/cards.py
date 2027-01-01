"""Flashcards CRUD, AI card drafting/autofill, and FSRS review routes."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import ValidationError

from app import learn_ai
from app.routes.deps import (
    check_usage_caps,
    get_db,
    get_settings,
    get_suite_prefs_db,
    parse_card_draft_form,
    require_user,
)
from app.routes.schemas import (
    CardCreateRequest,
    CardDraftRequest,
    CardPatchRequest,
    ReviewGradeRequest,
    ReviewUndoRequest,
)
from toolbox_core.gemini_extract import ExtractionError
from toolbox_core.preferences import effective_suite_tz
from toolbox_core.tz import resolve_request_tz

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


@router.get("/api/cards")
def api_list_cards(
    request: Request,
    domain_key: str = "",
    lesson_id: str = "",
    q: str = "",
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    return {
        "cards": db.list_cards(
            user["id"],
            domain_key=domain_key,
            lesson_id=lesson_id,
            query=q,
            include_suspended=True,
        )
    }


@router.post("/api/cards")
def api_create_card(
    body: CardCreateRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    clean_svg = learn_ai.sanitize_svg(body.svg_markup) if body.svg_markup else ""
    card = db.create_card(
        user["id"],
        front=body.front,
        back=body.back,
        hint=body.hint,
        lesson_id=body.lesson_id,
        section_id=body.section_id,
        domain_key=body.domain_key,
        domain_name=body.domain_name,
        lesson_title=body.lesson_title,
        media_id=body.media_id,
        svg_markup=clean_svg,
    )
    return {"card": card}


@router.patch("/api/cards/{card_id}")
def api_patch_card(
    card_id: str,
    body: CardPatchRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    card = db.update_card(
        user["id"],
        card_id,
        front=body.front,
        back=body.back,
        hint=body.hint,
        suspended=body.suspended,
        clear_visual=bool(body.clear_visual),
    )
    if not card:
        raise HTTPException(status_code=404, detail="Card not found.")
    return {"card": card}


@router.delete("/api/cards/{card_id}")
def api_delete_card(
    card_id: str,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, bool]:
    db = get_db(request)
    if not db.delete_card(user["id"], card_id):
        raise HTTPException(status_code=404, detail="Card not found.")
    return {"ok": True}


@router.get("/api/review/queue")
def api_review_queue(
    request: Request,
    domain_key: str = "",
    limit: int = Query(default=30, ge=1, le=100),
    include_upcoming: bool = False,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    suite_tz = effective_suite_tz(get_suite_prefs_db(request).get_prefs(user["email"]))
    tz_name = resolve_request_tz(request, suite_tz=suite_tz)
    return db.get_due_queue(
        user["id"],
        domain_key=domain_key,
        limit=limit,
        include_upcoming=include_upcoming,
        tz_name=tz_name,
    )


@router.post("/api/review/grade")
def api_review_grade(
    body: ReviewGradeRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    res = db.record_card_review(
        user["id"],
        body.card_id,
        grade=body.grade,
        elapsed_ms=body.elapsed_ms,
        client_review_id=body.client_review_id,
        reviewed_at=body.reviewed_at,
    )
    if not res:
        raise HTTPException(status_code=404, detail="Card not found.")
    return res


@router.post("/api/review/undo")
def api_review_undo(
    body: ReviewUndoRequest,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    try:
        return db.undo_last_review(
            user["id"],
            review_id=body.review_id,
            client_review_id=body.client_review_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/api/review/insights")
def api_review_insights(
    request: Request,
    domain_key: str = "",
    days: int = Query(default=7, ge=1, le=30),
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    suite_tz = effective_suite_tz(get_suite_prefs_db(request).get_prefs(user["email"]))
    tz_name = resolve_request_tz(request, suite_tz=suite_tz)
    return db.get_review_insights(
        user["id"],
        tz_name=tz_name,
        days=days,
        domain_key=domain_key,
    )
