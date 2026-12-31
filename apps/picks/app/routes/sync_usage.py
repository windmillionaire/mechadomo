"""External sync connector routes for Picks."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from toolbox_core.sample_workspace import is_sample_user

from app.routes.deps import get_current_user, get_sync_mgr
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
def sync_flush(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if is_sample_user(user):
        raise HTTPException(status_code=403, detail="External sync is disabled in Sample Workspace.")
    sync_mgr = get_sync_mgr(request)
    result = sync_mgr.flush_push(user["email"])
    return {"result": result, "sync": sync_mgr.get_status(user["email"])}


@router.post("/api/sync/pull")
def sync_pull(
    request: Request,
    body: PullSyncPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if is_sample_user(user):
        raise HTTPException(status_code=403, detail="External sync is disabled in Sample Workspace.")
    sync_mgr = get_sync_mgr(request)
    if body.full:
        result = sync_mgr.pull_now(user["email"], full=True, background=True)
    else:
        result = sync_mgr.pull_now(user["email"], full=False)
    return {"result": result, "sync": sync_mgr.get_status(user["email"])}
