"""Board, day-capacity settings, and task CRUD/extract/reorder/rollover/split routes."""

from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.guided import extract_task_fields
from app.planner import compute_day_capacity
from app.routes.deps import (
    active_preset,
    build_board_payload,
    check_usage_limits,
    get_current_user,
    get_runtime,
    parse_form_or_multipart,
    user_today,
    validate_date,
)
from app.routes.schemas import (
    DaySettingPutRequest,
    TaskCreateRequest,
    TaskPatchRequest,
    TaskReorderRequest,
    TaskRolloverRequest,
    TaskSplitRequest,
)
from toolbox_core.gemini_extract import ExtractionError

router = APIRouter()


@router.get("/api/board")
def get_board(
    request: Request,
    start: str = Query(default=""),
    days: int = Query(default=7, ge=1, le=14),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    today_iso = user_today(request, db, user["id"])
    start_iso = validate_date(start) if start else today_iso
    return build_board_payload(db, user["id"], today_iso=today_iso, start_iso=start_iso, days=days)


@router.put("/api/days/{date_iso}")
def put_day_setting(
    date_iso: str,
    req: DaySettingPutRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    clean_date = validate_date(date_iso)
    setting = db.upsert_day_setting(
        user["id"],
        clean_date,
        available_mins=req.available_mins,
        clear_available_mins=req.clear_available_mins,
        energy=req.energy,
        anchors=req.anchors,
        note=req.note,
    )
    prof = db.get_profile(user["id"])
    preset, _ = active_preset(db, user["id"], prof)
    cap = compute_day_capacity(clean_date, profile=prof, preset=preset, day_setting=setting)
    return {"setting": setting, "capacity": cap}


@router.post("/api/tasks")
def create_task(
    req: TaskCreateRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    sdate = validate_date(req.scheduled_date) if req.scheduled_date else ""
    ddate = validate_date(req.due_date) if req.due_date else ""
    try:
        task = db.create_task(
            user["id"],
            title=req.title,
            notes=req.notes,
            tier=req.tier,
            tag=req.tag,
            effort=req.effort,
            est_minutes=req.est_minutes,
            due_date=ddate,
            scheduled_date=sdate,
            time_slot=req.time_slot,
            status=req.status,
            parent_id=req.parent_id,
            client_id=req.client_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"task": task}


@router.patch("/api/tasks/{task_id}")
def patch_task(
    task_id: str,
    req: TaskPatchRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    updates = req.model_dump(exclude_none=True)
    if "scheduled_date" in updates and updates["scheduled_date"]:
        updates["scheduled_date"] = validate_date(updates["scheduled_date"])
    if "due_date" in updates and updates["due_date"]:
        updates["due_date"] = validate_date(updates["due_date"])
    today_iso = user_today(request, db, user["id"])
    task = db.update_task(user["id"], task_id, updates, today_iso=today_iso)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found.")
    return {"task": task}


@router.delete("/api/tasks/{task_id}")
def delete_task(
    task_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    if not db.delete_task(user["id"], task_id):
        raise HTTPException(status_code=404, detail="Task not found.")
    return {"ok": True}


@router.post("/api/tasks/extract")
async def extract_task(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    check_usage_limits(rt.db, rt.cfg, user, api_key_call=True)
    content_type = (request.headers.get("content-type") or "").lower()
    text = ""
    today = ""
    media_bytes: bytes | None = None
    mime_type = ""
    filename = ""

    if "application/json" in content_type or not content_type:
        try:
            raw_body = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
        if not isinstance(raw_body, dict):
            raise HTTPException(status_code=400, detail="Expected a JSON object.")
        text = str(raw_body.get("text") or "")
        today = str(raw_body.get("today") or "")
    elif "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        fields, uploaded = await parse_form_or_multipart(request)
        text = (fields.get("text") or [""])[0]
        today = (fields.get("today") or [""])[0]
        if uploaded is not None:
            raw, up_ct, up_name = uploaded
            if not raw:
                raise HTTPException(status_code=400, detail="Uploaded file is empty.")
            media_bytes = raw
            mime_type = up_ct
            filename = up_name
    else:
        raise HTTPException(
            status_code=415,
            detail="Unsupported Content-Type. Send application/json or multipart/form-data.",
        )

    clean_text = (text or "").strip()
    if not clean_text and not media_bytes:
        raise HTTPException(
            status_code=400,
            detail="Provide task text or attach an image/PDF to extract.",
        )

    today_iso = validate_date(today) if today.strip() else user_today(request, rt.db, user["id"])
    profile = rt.db.get_profile(user["id"])

    try:
        extracted = await asyncio.to_thread(
            extract_task_fields,
            rt.cfg,
            text=clean_text,
            media_bytes=media_bytes,
            mime_type=mime_type,
            filename=filename,
            today_iso=today_iso,
            available_tags=profile.get("tags") or [],
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    return {"ok": True, "task": extracted, "fields": extracted, **extracted}


@router.post("/api/tasks/reorder")
def reorder_tasks(
    req: TaskReorderRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    sdate = validate_date(req.scheduled_date) if req.scheduled_date else ""
    today_iso = user_today(request, db, user["id"])
    updated = db.reorder_tasks(
        user["id"],
        scheduled_date=sdate,
        ordered_ids=req.ordered_ids,
        time_slot=req.time_slot,
        today_iso=today_iso,
    )
    return {"ok": True, "tasks": updated}


@router.post("/api/tasks/rollover")
def rollover_tasks(
    req: TaskRolloverRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    today_iso = user_today(request, db, user["id"])
    target = ""
    if req.action == "today":
        target = today_iso
    elif req.action == "tomorrow":
        target = (date.fromisoformat(today_iso) + timedelta(days=1)).isoformat()
    elif req.action == "date":
        target = validate_date(req.target_date)
        if not target:
            raise HTTPException(status_code=400, detail="target_date is required for action='date'.")
    updated = db.rollover_tasks(
        user["id"],
        task_ids=req.task_ids,
        action=req.action,
        target_date=target,
        today_iso=today_iso,
    )
    return {"ok": True, "tasks": updated}


@router.post("/api/tasks/{task_id}/split")
def split_task(
    task_id: str,
    req: TaskSplitRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    created = db.split_task(
        user["id"],
        task_id,
        req.chunks,
        replace_original=req.replace_original,
    )
    if not created:
        raise HTTPException(status_code=404, detail="Task not found or no valid chunks provided.")
    return {"ok": True, "tasks": created}
