from __future__ import annotations

import asyncio
from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.analytics import build_analytics_bundle
from app.catalog import CATALOG_BY_KEY, EFFORTS, EXPERIMENT_CATALOG, GOALS, deal_experiments, normalize_effort
from app.routes.deps import (
    check_usage_limits,
    fire_focus_push_mark_done,
    get_current_user,
    get_runtime,
    parse_extract_request,
    user_tz,
    validate_date,
)
from app.routes.reminders import resync_user_push_safe
from toolbox_core.gemini_extract import ExtractionError
from toolbox_core.tz import today_in_tz, today_iso_in_tz

router = APIRouter()


class CatalogIdeaCreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=140)
    rule_text: str = ""
    why_it_helps: str = ""
    goal: str = "custom"
    effort: str = "low"
    target_days: int = 7


class ExperimentCreateRequest(BaseModel):
    catalog_key: str = ""
    title: str = ""
    rule_text: str = ""
    why_it_helps: str = ""
    goal: str = "custom"
    effort: str = ""
    lift: str = ""
    status: str = "active"
    start_date: str = ""
    target_days: int = 7


class ExperimentPatchRequest(BaseModel):
    title: str | None = None
    rule_text: str | None = None
    why_it_helps: str | None = None
    goal: str | None = None
    effort: str | None = None
    lift: str | None = None
    status: str | None = None
    start_date: str | None = None
    target_days: int | None = None
    verdict_helped: str | None = None
    verdict_effort: str | None = None
    verdict_note: str | None = None
    rotate_days: int | None = None
    rotate_after_date: str | None = None


class ExperimentExtendRequest(BaseModel):
    days: int = Field(default=7, ge=1, le=30)


class ExperimentCheckinRequest(BaseModel):
    local_date: str = ""
    status: str = "done"
    note: str = ""


@router.get("/api/catalog/deal")
def get_catalog_deal(
    request: Request,
    goal: str = Query(default="all"),
    effort: str = Query(default=""),
    lift: str = Query(default=""),
    exclude: str = Query(default=""),
    count: int = Query(default=3, ge=1, le=6),
    today: str = Query(default=""),
    window_days: int = Query(default=30, ge=7, le=90),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    tz = user_tz(rt, request, uid)
    experiments = rt.db.list_experiments(uid)
    existing = {str(e["catalog_key"]) for e in experiments if e.get("catalog_key")}
    custom_ideas = rt.db.list_custom_ideas(uid)
    today_str = validate_date(today, fallback=today_iso_in_tz(tz))
    since = (date.fromisoformat(today_str) - timedelta(days=max(60, window_days))).isoformat()
    analytics = build_analytics_bundle(
        daily_logs=rt.db.list_daily_logs(uid, since_date=since, limit=120),
        pulses=rt.db.list_pulses(uid, since_date=since, limit=1000),
        experiments=experiments,
        checkins=rt.db.list_experiment_checkins(uid, since_date=since),
        today_str=today_str,
        window_days=window_days,
        user_tags=rt.db.list_user_tags(uid),
        medications=rt.db.list_medications(uid),
        facet_config=rt.db.get_facet_config(uid),
        tz_name=tz,
    )
    excluded = {k.strip() for k in exclude.split(",") if k.strip()}
    chosen_effort = (effort or lift or "low_medium").strip().lower()
    result = deal_experiments(
        existing_catalog_keys=existing,
        goal=goal.strip().lower(),
        effort=chosen_effort,
        exclude_keys=excluded,
        count=count,
        custom_ideas=custom_ideas,
        analytics=analytics,
    )
    return {**result, "goals": GOALS, "efforts": EFFORTS}


@router.get("/api/catalog/all")
def get_catalog_all(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    existing = {
        str(e["catalog_key"]): e["status"]
        for e in rt.db.list_experiments(uid)
        if e.get("catalog_key")
    }
    custom_ideas = rt.db.list_custom_ideas(uid)
    items = [
        {
            **idea,
            "effort": normalize_effort(idea.get("effort")),
            "is_custom": True,
            "user_status": existing.get(idea["key"], ""),
        }
        for idea in custom_ideas
    ] + [
        {**item, "is_custom": False, "source": "builtin", "user_status": existing.get(item["key"], "")}
        for item in EXPERIMENT_CATALOG
    ]
    return {"items": items, "goals": GOALS, "efforts": EFFORTS}


@router.post("/api/catalog/ideas")
def create_catalog_idea(
    request: Request,
    req: CatalogIdeaCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    try:
        idea = rt.db.create_custom_idea(user["id"], {**req.model_dump(), "source": "user"})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"idea": idea}


@router.delete("/api/catalog/ideas/{idea_id}")
def delete_catalog_idea(
    request: Request,
    idea_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    rt = get_runtime(request)
    if not rt.db.delete_custom_idea(user["id"], idea_id):
        raise HTTPException(status_code=404, detail="Idea not found.")
    return {"ok": True}


@router.get("/api/experiments")
def list_experiments(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    rt = get_runtime(request)
    return {"experiments": rt.db.list_experiments(user["id"])}


@router.post("/api/experiments")
def create_experiment(
    request: Request,
    req: ExperimentCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    tz = user_tz(rt, request, uid)
    data = req.model_dump()
    tpl: dict[str, Any] | None = None
    if req.catalog_key:
        if req.catalog_key in CATALOG_BY_KEY:
            tpl = CATALOG_BY_KEY[req.catalog_key]
        else:
            tpl = next((i for i in rt.db.list_custom_ideas(uid) if i["key"] == req.catalog_key), None)
    if tpl:
        data["title"] = req.title.strip() or tpl["title"]
        data["rule_text"] = req.rule_text.strip() or tpl["rule_text"]
        data["why_it_helps"] = req.why_it_helps.strip() or tpl.get("why_it_helps", "")
        data["goal"] = tpl["goal"]
        data["effort"] = normalize_effort(tpl.get("effort"))
        data["target_days"] = req.target_days or tpl.get("target_days", 7)
    else:
        data["effort"] = normalize_effort(req.effort or req.lift or "low")
    if not str(data.get("title") or "").strip():
        raise HTTPException(status_code=400, detail="Experiment title is required.")
    data["start_date"] = validate_date(req.start_date, fallback=today_iso_in_tz(tz))
    created = rt.db.create_experiment(uid, data)
    return {"experiment": created}


@router.post("/api/experiments/extract")
async def extract_experiment_from_input(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    file_bytes, mime_type, filename, text, mode = await parse_extract_request(
        request, empty_detail="Paste a therapy note, ADHD tip screenshot, or idea first."
    )
    auth_mode = rt.coach.auth_mode_for_role(user["role"])
    await asyncio.to_thread(check_usage_limits, rt, user, auth_mode)
    clean_mode = "habit" if str(mode or "").strip().lower() == "habit" else "experiment"
    try:
        res = await asyncio.to_thread(
            rt.extractor.extract_experiment,
            raw_bytes=file_bytes,
            mime_type=mime_type,
            filename=filename,
            snippet_text=text,
            mode=clean_mode,
        )
    except ExtractionError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
    return {
        "ok": True,
        "extracted": res.get("extracted") or {},
        "model": str(res.get("model") or "gemini-helium"),
        "photo_purged": bool(file_bytes),
    }


@router.patch("/api/experiments/{experiment_id}")
def patch_experiment(
    request: Request,
    experiment_id: str,
    req: ExperimentPatchRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    tz = user_tz(rt, request, user["id"])
    today_dt = today_in_tz(tz)
    updates = req.model_dump(exclude_none=True)
    if "start_date" in updates:
        updates["start_date"] = validate_date(updates["start_date"], fallback=today_dt.isoformat())
    updated = rt.db.update_experiment(user["id"], experiment_id, updates, today_date=today_dt)
    if not updated:
        raise HTTPException(status_code=404, detail="Experiment not found.")
    if str(updated.get("status") or "") in {"shelved", "archived"}:
        if rt.db.disable_reminders_for_target(user["id"], experiment_id) > 0:
            resync_user_push_safe(request, user)
    return {"experiment": updated}


@router.post("/api/experiments/{experiment_id}/extend")
def extend_experiment(
    request: Request,
    experiment_id: str,
    req: ExperimentExtendRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    tz = user_tz(rt, request, user["id"])
    today_dt = today_in_tz(tz)
    try:
        updated = rt.db.extend_experiment(
            user["id"],
            experiment_id,
            days=req.days,
            today_date=today_dt,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not updated:
        raise HTTPException(status_code=404, detail="Experiment not found.")
    start_d = date.fromisoformat(str(updated["start_date"])[:10])
    target_end_date = (start_d + timedelta(days=max(1, int(updated["target_days"])) - 1)).isoformat()
    return {
        "experiment": updated,
        "extended_by": req.days,
        "target_end_date": target_end_date,
    }


@router.delete("/api/experiments/{experiment_id}")
def delete_experiment(
    request: Request,
    experiment_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    rt = get_runtime(request)
    if not rt.db.delete_experiment(user["id"], experiment_id):
        raise HTTPException(status_code=404, detail="Experiment not found.")
    if rt.db.delete_reminders_for_target(user["id"], experiment_id) > 0:
        resync_user_push_safe(request, user)
    return {"ok": True}


@router.put("/api/experiments/{experiment_id}/checkin")
def put_experiment_checkin(
    request: Request,
    experiment_id: str,
    req: ExperimentCheckinRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    tz = user_tz(rt, request, user["id"])
    day = validate_date(req.local_date, fallback=today_iso_in_tz(tz))
    saved = rt.db.upsert_experiment_checkin(user["id"], experiment_id, day, req.status, req.note)
    if not saved:
        raise HTTPException(status_code=404, detail="Experiment not found.")
    if str(req.status or "").strip().lower() in {"done", "partial", "skipped"}:
        fire_focus_push_mark_done(rt, user["email"], day, slot=experiment_id.strip().lower())
    return {"checkin": saved}


@router.delete("/api/experiments/{experiment_id}/checkin/{local_date}")
def delete_experiment_checkin(
    request: Request,
    experiment_id: str,
    local_date: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    rt = get_runtime(request)
    tz = user_tz(rt, request, user["id"])
    rt.db.delete_experiment_checkin(
        user["id"], experiment_id, validate_date(local_date, fallback=today_iso_in_tz(tz))
    )
    return {"ok": True}
