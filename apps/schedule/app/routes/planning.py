"""Guided 4-step planning session routes."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import ValidationError

from app.guided import generate_plan_note, generate_reality_check, parse_brain_dump
from app.planner import analyze_horizon, pack_tasks_into_days
from app.proposals import planned_task_fields
from app.routes.deps import (
    check_usage_limits,
    get_current_user,
    get_runtime,
    horizon_capacities_and_load,
    parse_backlog_ids_list,
    parse_form_or_multipart,
    user_today,
    validate_date,
)
from app.routes.schemas import (
    PlanApplyRequest,
    PlanDraftRequest,
    PlanParseRequest,
    PlanRealityCheckRequest,
    PlanSessionCreateRequest,
    PlanSessionPatchRequest,
)
from toolbox_core.gemini_extract import ExtractionError
from toolbox_core.proposals import ProposalError
from toolbox_core.uploads import MAX_UPLOAD_BYTES, read_request_body_capped

router = APIRouter()


@router.get("/api/plan/active")
def get_active_plan(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    today_iso = user_today(request, db, user["id"])
    session = db.get_active_planning_session(user["id"])
    return {"today": today_iso, "session": session}


@router.post("/api/plan/sessions")
def create_plan_session(
    req: PlanSessionCreateRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    today_iso = user_today(request, db, user["id"])
    h_start = validate_date(req.horizon_start) if req.horizon_start else today_iso
    session = db.create_planning_session(
        user["id"],
        horizon_start=h_start,
        horizon_days=req.horizon_days,
        brain_dump=req.brain_dump,
        state={"day_overrides": req.day_overrides, "tasks": [], "day_hints": []},
    )
    caps, existing_load, _ = horizon_capacities_and_load(
        db,
        user["id"],
        horizon_start=session["horizon_start"],
        horizon_days=session["horizon_days"],
        day_overrides=req.day_overrides,
    )
    return {"session": session, "day_capacities": caps, "existing_day_load": existing_load}


@router.patch("/api/plan/sessions/{session_id}")
def patch_plan_session(
    session_id: str,
    req: PlanSessionPatchRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    updates = req.model_dump(exclude_none=True)
    if "horizon_start" in updates and updates["horizon_start"]:
        updates["horizon_start"] = validate_date(updates["horizon_start"])
    session = db.update_planning_session(user["id"], session_id, updates)
    if not session:
        raise HTTPException(status_code=404, detail="Planning session not found.")
    return {"session": session}


@router.post("/api/plan/sessions/{session_id}/parse")
async def parse_plan_dump(
    session_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    db = rt.db
    cfg = rt.cfg
    uid = user["id"]

    def _check_and_load_session() -> dict[str, Any]:
        check_usage_limits(db, cfg, user, api_key_call=True)
        found = db.get_planning_session(uid, session_id)
        if not found:
            raise HTTPException(status_code=404, detail="Planning session not found.")
        return found

    session = await asyncio.to_thread(_check_and_load_session)

    content_type = (request.headers.get("content-type") or "").lower()
    brain_dump = ""
    include_backlog_ids: list[str] = []
    media_bytes: bytes | None = None
    mime_type = ""
    filename = ""

    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        fields, uploaded = await parse_form_or_multipart(request)
        for key in ("brain_dump", "text", "raw_dump"):
            vals = fields.get(key) or []
            if vals and vals[0].strip():
                brain_dump = vals[0]
                break
        include_backlog_ids = parse_backlog_ids_list(fields.get("include_backlog_ids") or [])
        if uploaded is not None:
            raw, up_ct, up_name = uploaded
            if not raw:
                raise HTTPException(status_code=400, detail="Uploaded file is empty.")
            media_bytes = raw
            mime_type = up_ct
            filename = up_name
    else:
        raw_json_bytes = await read_request_body_capped(request, MAX_UPLOAD_BYTES)
        try:
            raw_body = json.loads(raw_json_bytes.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
        if not isinstance(raw_body, dict):
            raise HTTPException(status_code=400, detail="Expected a JSON object.")
        try:
            req = PlanParseRequest.model_validate(raw_body)
        except ValidationError as exc:
            raise HTTPException(status_code=422, detail=exc.errors()) from exc
        brain_dump = req.brain_dump
        include_backlog_ids = list(req.include_backlog_ids)

    def _load_horizon_context() -> tuple[str, dict[str, Any], list[dict[str, Any]]]:
        eff_today = user_today(request, db, uid)
        prof = db.get_profile(uid)
        day_overrides = (session.get("state") or {}).get("day_overrides") or {}
        caps_out, _, _ = horizon_capacities_and_load(
            db,
            uid,
            horizon_start=session["horizon_start"],
            horizon_days=session["horizon_days"],
            day_overrides=day_overrides,
        )
        return eff_today, prof, caps_out

    today_iso, profile, caps = await asyncio.to_thread(_load_horizon_context)
    horizon_dates = [c["date"] for c in caps]

    try:
        parsed, usage = await asyncio.to_thread(
            parse_brain_dump,
            cfg,
            dump_text=brain_dump,
            today_iso=today_iso,
            horizon_dates=horizon_dates,
            day_capacities=caps,
            available_tags=profile.get("tags") or [],
            media_bytes=media_bytes,
            mime_type=mime_type,
            filename=filename,
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    def _persist_parsed() -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        if usage:
            db.record_usage(uid, workflow="guided_parse", model="gemini-4-neon", usage=usage)

        tasks_list = list(parsed.get("tasks") or [])
        if include_backlog_ids:
            backlog_by_id = {t["id"]: t for t in db.list_tasks(uid, statuses=("todo",), scheduled_date="")}
            for bid in include_backlog_ids:
                bt = backlog_by_id.get(bid)
                if not bt:
                    continue
                tasks_list.append(
                    {
                        "draft_id": f"bl_{bt['id']}",
                        "existing_task_id": bt["id"],
                        "title": bt["title"],
                        "tier": bt["tier"],
                        "tag": bt["tag"],
                        "effort": bt["effort"],
                        "est_minutes": bt["est_minutes"],
                        "due_date": bt["due_date"],
                        "preferred_date": "",
                        "preferred_slot": bt["time_slot"] or "anytime",
                        "estimate_note": "Pulled in from Backlog",
                        "split_suggestion": [],
                        "included": True,
                        "source": "backlog",
                    }
                )

        upd = db.update_planning_session(
            uid,
            session_id,
            {
                "current_step": 2,
                "brain_dump": brain_dump,
                "state": {
                    "tasks": tasks_list,
                    "day_hints": parsed.get("day_hints") or [],
                },
            },
        )
        return tasks_list, upd

    tasks_out, updated = await asyncio.to_thread(_persist_parsed)
    return {
        "session": updated,
        "tasks": tasks_out,
        "day_hints": parsed.get("day_hints") or [],
        "used_ai": bool(parsed.get("used_ai")),
    }


@router.post("/api/plan/sessions/{session_id}/reality-check")
def plan_reality_check(
    session_id: str,
    req: PlanRealityCheckRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    db = rt.db
    cfg = rt.cfg
    uid = user["id"]
    check_usage_limits(db, cfg, user, api_key_call=True)
    session = db.get_planning_session(uid, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Planning session not found.")
    state = session.get("state") or {}
    day_overrides = req.day_overrides or state.get("day_overrides") or {}
    tasks = req.tasks if req.tasks else (state.get("tasks") or [])
    caps, existing_load, _ = horizon_capacities_and_load(
        db,
        uid,
        horizon_start=session["horizon_start"],
        horizon_days=session["horizon_days"],
        day_overrides=day_overrides,
    )
    analysis = analyze_horizon(caps, tasks, existing_day_load=existing_load)
    note, usage = generate_reality_check(cfg, analysis=analysis, tasks=tasks)
    if usage:
        db.record_usage(uid, workflow="guided_reality_check", model="gemini-4-neon", usage=usage)
    updated = db.update_planning_session(
        uid,
        session_id,
        {
            "current_step": 3,
            "state": {
                "tasks": tasks,
                "day_overrides": day_overrides,
                "analysis": analysis,
                "reality_note": note,
            },
        },
    )
    return {"session": updated, "analysis": analysis, "reality_note": note}


@router.post("/api/plan/sessions/{session_id}/draft")
def plan_draft(
    session_id: str,
    req: PlanDraftRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    db = rt.db
    cfg = rt.cfg
    uid = user["id"]
    check_usage_limits(db, cfg, user, api_key_call=True)
    session = db.get_planning_session(uid, session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Planning session not found.")
    state = session.get("state") or {}
    day_overrides = req.day_overrides or state.get("day_overrides") or {}
    tasks = req.tasks if req.tasks else (state.get("tasks") or [])
    caps, existing_load, existing_deep = horizon_capacities_and_load(
        db,
        uid,
        horizon_start=session["horizon_start"],
        horizon_days=session["horizon_days"],
        day_overrides=day_overrides,
    )
    packed = pack_tasks_into_days(
        tasks,
        caps,
        existing_day_load=existing_load,
        existing_deep_count=existing_deep,
    )
    plan_note, usage = generate_plan_note(cfg, packed=packed)
    if usage:
        db.record_usage(uid, workflow="guided_draft", model="gemini-4-neon", usage=usage)
    updated = db.update_planning_session(
        uid,
        session_id,
        {
            "current_step": 4,
            "state": {
                "tasks": tasks,
                "day_overrides": day_overrides,
                "draft": packed,
                "plan_note": plan_note,
            },
        },
    )
    return {"session": updated, "draft": packed, "plan_note": plan_note}


@router.post("/api/plan/sessions/{session_id}/apply")
def plan_apply(
    session_id: str,
    req: PlanApplyRequest,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_runtime(request).db
    uid = user["id"]
    with db.transaction():
        session = db.get_planning_session(uid, session_id)
        if not session:
            raise HTTPException(status_code=404, detail="Planning session not found.")
        if session["status"] == "applied":
            return {"ok": True, "replayed": True, "created_count": 0, "updated_count": 0, "tasks": []}
        if session["status"] != "draft":
            raise HTTPException(status_code=409, detail="This plan is no longer active.")
        today_iso = user_today(request, db, uid)
        state = session.get("state") or {}
        day_overrides = req.day_overrides or state.get("day_overrides") or {}
        if not isinstance(day_overrides, dict):
            raise HTTPException(status_code=400, detail="Invalid day settings.")
        for d_iso, ov in day_overrides.items():
            if not validate_date(str(d_iso)) or not isinstance(ov, dict):
                raise HTTPException(status_code=400, detail="Invalid day settings.")

        items = req.tasks
        if not items:
            draft = state.get("draft") or {}
            items = list(draft.get("placed") or []) + list(draft.get("overflow") or [])

        prepared = []
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                raise HTTPException(status_code=400, detail="Invalid task in draft.")
            if not item.get("included", True):
                continue
            try:
                fields = planned_task_fields(item)
            except ProposalError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            existing_id = str(item.get("existing_task_id") or "").strip()
            if existing_id and not db.get_task(uid, existing_id):
                raise HTTPException(status_code=409, detail="A task in the plan no longer exists.")
            prepared.append((index, existing_id, fields))

        for d_iso, ov in day_overrides.items():
            db.upsert_day_setting(
                uid,
                d_iso,
                available_mins=ov.get("available_mins") if ov.get("available_mins") is not None else None,
                energy=ov.get("energy"),
                anchors=ov.get("anchors") if isinstance(ov.get("anchors"), list) else None,
                note=ov.get("note"),
            )

        created_tasks: list[dict[str, Any]] = []
        updated_tasks: list[dict[str, Any]] = []
        for index, existing_id, fields in prepared:
            if existing_id:
                # Preserve the existing task's original notes.
                fields.pop("notes")
                updated = db.update_task(uid, existing_id, fields, today_iso=today_iso, count_rollover=False)
                if not updated:
                    raise HTTPException(status_code=409, detail="A task in the plan no longer exists.")
                updated_tasks.append(updated)
            else:
                created_tasks.append(db.create_task(uid, client_id=f"plan:{session_id}:{index}", **fields))

        db.update_planning_session(uid, session_id, {"status": "applied"})
        return {
            "ok": True,
            "created_count": len(created_tasks),
            "updated_count": len(updated_tasks),
            "tasks": created_tasks + updated_tasks,
        }
