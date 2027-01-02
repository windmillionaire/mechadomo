"""FSRS review queue, grading, undo, offline sync, and deck insights routes for Memory."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.push_reminders import sync_memory_push_done
from app.routes.deps import get_db, get_push_client, require_user, resolve_user_tz

router = APIRouter()


class ReviewGradePayload(BaseModel):
    card_id: str
    grade: int
    elapsed_ms: int = 0
    client_review_id: str = ""
    reviewed_at: str = ""


class ReviewUndoPayload(BaseModel):
    review_id: str = ""
    client_review_id: str = ""
    card_id: str = ""


class ReviewSyncPayload(BaseModel):
    reviews: list[ReviewGradePayload] = Field(max_length=200)


@router.get("/api/review/queue")
def api_review_queue(
    request: Request,
    deck_id: str = Query(default=""),
    source_app: str = Query(default=""),
    tag: str = Query(default=""),
    limit: int = Query(default=30, ge=1, le=100),
    include_upcoming: bool = Query(default=False),
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    tz_name = resolve_user_tz(request, user)
    queue = db.get_due_queue(
        user["id"],
        deck_id=deck_id,
        source_app=source_app,
        tag=tag,
        limit=limit,
        include_upcoming=include_upcoming,
        tz_name=tz_name,
    )
    return {"effective_timezone": tz_name, **queue}


@router.post("/api/review/grade")
def api_review_grade(
    body: ReviewGradePayload,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    if body.grade not in {1, 2, 3, 4}:
        raise HTTPException(status_code=400, detail="Grade must be 1, 2, 3, or 4.")
    db = get_db(request)
    res = db.record_review(
        user["id"],
        body.card_id,
        grade=body.grade,
        elapsed_ms=body.elapsed_ms,
        client_review_id=body.client_review_id,
        reviewed_at=body.reviewed_at,
    )
    if not res:
        raise HTTPException(status_code=404, detail="Card not found.")
    tz_name = resolve_user_tz(request, user)
    sync_memory_push_done(db, get_push_client(request), user=user, tz_name=tz_name)
    return {"ok": True, **res}


@router.post("/api/review/undo")
def api_review_undo(
    body: ReviewUndoPayload,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    try:
        res = db.undo_review(
            user["id"],
            review_id=body.review_id,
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
def api_review_sync(
    body: ReviewSyncPayload,
    request: Request,
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    accepted: list[str] = []
    deduped: list[str] = []
    rejected: list[str] = []
    for item in body.reviews:
        rid = item.client_review_id.strip()
        if not rid or item.grade not in {1, 2, 3, 4}:
            rejected.append(rid)
            continue
        res = db.record_review(
            user["id"],
            item.card_id,
            grade=item.grade,
            elapsed_ms=item.elapsed_ms,
            client_review_id=rid,
            reviewed_at=item.reviewed_at,
        )
        if not res:
            rejected.append(rid)
        elif res.get("duplicate"):
            deduped.append(rid)
        else:
            accepted.append(rid)
    if accepted:
        tz_name = resolve_user_tz(request, user)
        sync_memory_push_done(db, get_push_client(request), user=user, tz_name=tz_name)
    return {
        "ok": not rejected,
        "synced": len(accepted),
        "deduped": len(deduped),
        "accepted_ids": accepted,
        "duplicate_ids": deduped,
        "rejected_ids": rejected,
    }


@router.get("/api/review/insights")
def api_review_insights(
    request: Request,
    deck_id: str = Query(default=""),
    user: dict[str, Any] = Depends(require_user),
) -> dict[str, Any]:
    db = get_db(request)
    tz_name = resolve_user_tz(request, user)
    return db.get_review_insights(user["id"], deck_id=deck_id, tz_name=tz_name)
