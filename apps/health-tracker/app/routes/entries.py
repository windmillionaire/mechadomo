"""Health entries CRUD routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.routes.deps import fire_push_daily_summary, get_current_user, get_db, get_push, user_tz
from app.routes.schemas import EntryCreateRequest, EntryUpdateRequest
from toolbox_core.tz import today_iso_in_tz

router = APIRouter(prefix="/api/entries")


@router.get("")
def list_entries(
    request: Request,
    start_date: str | None = None,
    end_date: str | None = None,
    entry_type: str | None = None,
    needs_review: bool = False,
    search: str = "",
    limit: int = Query(default=200, ge=1, le=1000),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    items = get_db(request).list_entries(
        user["id"],
        start_date=start_date,
        end_date=end_date,
        entry_type=entry_type,
        needs_review_only=needs_review,
        search=search,
        limit=limit,
    )
    return {"entries": items}


@router.post("")
def create_entry(
    request: Request, req: EntryCreateRequest, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    db = get_db(request)
    tz = user_tz(request, db, user["id"])
    data = req.model_dump()
    if not data.get("local_date"):
        data["local_date"] = today_iso_in_tz(tz)
    created = db.create_entry(user["id"], data)
    fire_push_daily_summary(db, get_push(request), user["id"], tz)
    return created


@router.patch("/{entry_id}")
def update_entry(
    request: Request, entry_id: str, req: EntryUpdateRequest, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    db = get_db(request)
    updated = db.update_entry(user["id"], entry_id, req.model_dump(exclude_none=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Entry not found.")
    fire_push_daily_summary(db, get_push(request), user["id"], user_tz(request, db, user["id"]))
    return updated


@router.delete("/{entry_id}")
def delete_entry(
    request: Request, entry_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, bool]:
    db = get_db(request)
    if not db.delete_entry(user["id"], entry_id):
        raise HTTPException(status_code=404, detail="Entry not found.")
    fire_push_daily_summary(db, get_push(request), user["id"], user_tz(request, db, user["id"]))
    return {"ok": True}
