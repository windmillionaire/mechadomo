"""Scheduled push reminder CRUD routes backed by SQLite + Cloudflare Worker sync."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.routes.deps import get_current_user, get_runtime
from toolbox_core.push import PushClientError

logger = logging.getLogger("habits.reminders")

router = APIRouter()


class ReminderCreateRequest(BaseModel):
    target_type: str = "custom"
    target_id: str = ""
    title: str = Field(min_length=1, max_length=120)
    body: str = ""
    time_hhmm: str = Field(min_length=5, max_length=5)
    days_of_week: list[int] = Field(default_factory=list)
    enabled: bool = True
    skip_if_done: bool = True
    url: str = ""
    upsert_by_target: bool = False


class ReminderPatchRequest(BaseModel):
    title: str | None = None
    body: str | None = None
    time_hhmm: str | None = None
    days_of_week: list[int] | None = None
    enabled: bool | None = None
    skip_if_done: bool | None = None
    url: str | None = None


def resync_user_push_safe(request: Request, user: dict[str, Any]) -> bool:
    """Resync active Web Push subscriptions to Cloudflare Worker without failing local saves."""
    resync_fn = getattr(request.app.state, "_push_resync_user", None)
    if not callable(resync_fn):
        return False
    try:
        synced = resync_fn(user, request)
        return bool(synced)
    except (PushClientError, Exception) as exc:  # noqa: BLE001
        logger.debug("Reminder push resync skipped: %s", exc)
        return False


@router.get("/api/reminders")
def list_reminders(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    return {"reminders": rt.db.list_reminders(user["id"])}


@router.post("/api/reminders")
def create_reminder(
    request: Request,
    req: ReminderCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    data = req.model_dump()
    upsert_by_target = bool(data.pop("upsert_by_target", False))
    ttype = str(data.get("target_type") or "custom").strip().lower()
    tid = str(data.get("target_id") or "").strip()
    if tid:
        if ttype in {"habit", "experiment"} and not rt.db.get_experiment(uid, tid):
            raise HTTPException(status_code=404, detail="Target habit or experiment not found.")
        if ttype == "medication" and not any(m["id"] == tid for m in rt.db.list_medications(uid)):
            raise HTTPException(status_code=404, detail="Target medication not found.")
    try:
        saved = rt.db.create_reminder(uid, data, upsert_by_target=upsert_by_target)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    push_synced = resync_user_push_safe(request, user)
    return {
        "reminder": saved,
        "reminders": rt.db.list_reminders(uid),
        "push_synced": push_synced,
    }


@router.patch("/api/reminders/{reminder_id}")
def patch_reminder(
    request: Request,
    reminder_id: str,
    req: ReminderPatchRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    try:
        updated = rt.db.update_reminder(uid, reminder_id, req.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not updated:
        raise HTTPException(status_code=404, detail="Reminder not found.")
    push_synced = resync_user_push_safe(request, user)
    return {
        "reminder": updated,
        "reminders": rt.db.list_reminders(uid),
        "push_synced": push_synced,
    }


@router.delete("/api/reminders/{reminder_id}")
def delete_reminder(
    request: Request,
    reminder_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    if not rt.db.delete_reminder(uid, reminder_id):
        raise HTTPException(status_code=404, detail="Reminder not found.")
    push_synced = resync_user_push_safe(request, user)
    return {
        "ok": True,
        "reminders": rt.db.list_reminders(uid),
        "push_synced": push_synced,
    }
