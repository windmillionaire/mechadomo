"""External sync connector and admin AI usage summary routes for Picks."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.routes.deps import get_current_user, get_db, get_settings, get_sync_mgr
from app.routes.schemas import PullSyncPayload

router = APIRouter()


@router.get("/api/sync/status")
def sync_status(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    sync_mgr = get_sync_mgr(request)
    return {"sync": sync_mgr.get_status(user["email"])}


@router.post("/api/sync/flush")
async def sync_flush(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    sync_mgr = get_sync_mgr(request)
    result = await asyncio.to_thread(sync_mgr.flush_push, user["email"])
    return {"result": result, "sync": sync_mgr.get_status(user["email"])}


@router.post("/api/sync/pull")
async def sync_pull(
    request: Request,
    body: PullSyncPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    sync_mgr = get_sync_mgr(request)
    if body.full:
        result = sync_mgr.pull_now(user["email"], full=True, background=True)
    else:
        result = await asyncio.to_thread(sync_mgr.pull_now, user["email"], full=False)
    return {"result": result, "sync": sync_mgr.get_status(user["email"])}


@router.get("/api/usage")
def get_usage(
    request: Request,
    month: str = Query(default=""),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin access required.")
    cfg = get_settings(request)
    db = get_db(request)
    app_summary = db.monthly_usage(None, month=month)
    return {
        "month": app_summary["month"],
        "app": app_summary,
        "users": db.monthly_usage_by_user(month=month),
        "limits": cfg.effective_limits(),
    }
