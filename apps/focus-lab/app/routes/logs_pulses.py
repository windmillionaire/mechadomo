from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.analytics import (
    CONTEXT_TAG_LABELS,
    ENERGY_LABELS,
    FOCUS_LABELS,
    MED_FEEL_LABELS,
    MOOD_LABELS,
    build_analytics_bundle,
    suggest_tags_from_history,
)
from app.catalog import EFFORTS, GOALS
from app.db import VALID_MED_EVENTS
from app.routes.deps import (
    fire_focus_push_mark_done,
    get_current_user,
    get_runtime,
    user_tz,
    validate_date,
)
from toolbox_core.tz import today_iso_in_tz, validate_tz

router = APIRouter()


class DailyLogRequest(BaseModel):
    focus: int | None = None
    mood: int | None = None
    energy: int | None = None
    med_status: str = ""
    med_time_slot: str = ""
    med_feel_tags: list[str] = Field(default_factory=list)
    context_tags: list[str] = Field(default_factory=list)
    note: str = ""


class PulseMedEvent(BaseModel):
    med_id: str = ""
    med_name: str = ""
    med_type: str = ""
    event: str = ""


class PulseCreateRequest(BaseModel):
    local_date: str = ""
    occurred_at: str = ""
    time_label: str = ""
    tz: str = ""
    focus: int | None = None
    mood: int | None = None
    energy: int | None = None
    med_event: str = ""
    med_id: str = ""
    med_name: str = ""
    med_events: list[PulseMedEvent] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    activity: str = ""
    note: str = ""
    client_id: str = ""


class PulsePatchRequest(BaseModel):
    local_date: str | None = None
    occurred_at: str | None = None
    time_label: str | None = None
    focus: int | None = None
    mood: int | None = None
    energy: int | None = None
    med_event: str | None = None
    med_id: str | None = None
    med_name: str | None = None
    med_events: list[PulseMedEvent] | None = None
    tags: list[str] | None = None
    activity: str | None = None
    note: str | None = None


class OfflineSyncItem(BaseModel):
    kind: str
    client_id: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)


class OfflineSyncRequest(BaseModel):
    items: list[OfflineSyncItem] = Field(default_factory=list)


class CaptureStampCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    focus: int | None = None
    mood: int | None = None
    energy: int | None = None
    med_event: str = ""
    med_id: str = ""
    med_name: str = ""
    med_events: list[PulseMedEvent] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    note: str = ""
    sort_order: int | None = None


class CaptureStampPatchRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=40)
    focus: int | None = None
    mood: int | None = None
    energy: int | None = None
    med_event: str | None = None
    med_id: str | None = None
    med_name: str | None = None
    med_events: list[PulseMedEvent] | None = None
    tags: list[str] | None = None
    note: str | None = None
    sort_order: int | None = None


@router.get("/api/dashboard")
def get_dashboard(
    request: Request,
    today: str = Query(default=""),
    window_days: int = Query(default=30, ge=7, le=90),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    profile = rt.db.get_profile(uid)
    tz = user_tz(rt, request, uid, profile)
    today_str = validate_date(today, fallback=today_iso_in_tz(tz))
    since = (date.fromisoformat(today_str) - timedelta(days=max(60, window_days + 14))).isoformat()

    daily_logs = rt.db.list_daily_logs(uid, since_date=since, limit=150)
    pulses = rt.db.list_pulses(uid, since_date=since, limit=1200)
    experiments = rt.db.list_experiments(uid)
    checkins = rt.db.list_experiment_checkins(uid, since_date=since)

    today_log = rt.db.get_daily_log(uid, today_str)
    today_pulses = rt.db.list_pulses(uid, local_date=today_str, limit=50)
    all_user_tags = rt.db.list_user_tags(uid, include_inactive=True)
    active_tags = [t for t in all_user_tags if int(t.get("active") or 0) == 1]
    has_hidden_defaults = any(
        t.get("source") == "default" and int(t.get("active") or 0) == 0 for t in all_user_tags
    )
    medications = rt.db.list_medications(uid)
    medication_changes = rt.db.list_medication_changes(uid)
    capture_stamps = rt.db.list_capture_stamps(uid)
    facet_config = rt.db.get_facet_config(uid)
    dismissed_slugs = rt.db.list_dismissed_tag_suggestions(uid)
    tag_suggestions = suggest_tags_from_history(
        pulses=pulses,
        existing_tag_slugs={t["slug"] for t in active_tags} | dismissed_slugs,
    )
    recent_activities = rt.db.list_recent_activities(uid, limit=24)
    analytics = build_analytics_bundle(
        daily_logs=daily_logs,
        pulses=pulses,
        experiments=experiments,
        checkins=checkins,
        today_str=today_str,
        window_days=window_days,
        user_tags=active_tags,
        medications=medications,
        medication_changes=medication_changes,
        facet_config=facet_config,
        tz_name=tz,
    )

    f_cfg = facet_config["facets"]
    health_bridge_cfg = bool(
        rt.bridge_hub is not None and "health" in rt.bridge_hub.configured_apps()
    )
    return {
        "today": today_str,
        "effective_timezone": tz,
        "health_bridge_configured": health_bridge_cfg,
        "today_log": today_log,
        "today_pulses": today_pulses,
        "recent_daily_logs": daily_logs[:14],
        "recent_activities": recent_activities,
        "user_tags": active_tags,
        "tag_suggestions": tag_suggestions,
        "has_hidden_defaults": has_hidden_defaults,
        "medications": medications,
        "medication_changes": medication_changes,
        "capture_stamps": capture_stamps,
        "facet_config": facet_config,
        "analytics": analytics,
        "profile": {**profile, "effective_timezone": tz},
        "meta": {
            "goals": GOALS,
            "efforts": EFFORTS,
            "focus_labels": {int(k): v for k, v in f_cfg["focus"]["options"].items()} if f_cfg.get("focus") else FOCUS_LABELS,
            "mood_labels": {int(k): v for k, v in f_cfg["mood"]["options"].items()} if f_cfg.get("mood") else MOOD_LABELS,
            "energy_labels": {int(k): v for k, v in f_cfg["energy"]["options"].items()} if f_cfg.get("energy") else ENERGY_LABELS,
            "context_tags": CONTEXT_TAG_LABELS,
            "med_feel_tags": MED_FEEL_LABELS,
        },
    }


@router.put("/api/daily/{local_date}")
def put_daily_log(
    request: Request,
    local_date: str,
    req: DailyLogRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    tz = user_tz(rt, request, user["id"], user=user)
    day = validate_date(local_date, fallback=today_iso_in_tz(tz))
    saved = rt.db.upsert_daily_log(user["id"], day, req.model_dump())
    fire_focus_push_mark_done(rt, user["email"], day, slot="evening")
    if str(req.med_status or "").strip().lower() in {"taken", "half"}:
        fire_focus_push_mark_done(rt, user["email"], day, slot="morning")
    return {"daily_log": saved}


@router.get("/api/pulses")
def list_pulses(
    request: Request,
    local_date: str = Query(default=""),
    days: int = Query(default=14, ge=1, le=90),
    today: str = Query(default=""),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    tz = user_tz(rt, request, uid)
    today_fb = today_iso_in_tz(tz)
    if local_date:
        items = rt.db.list_pulses(uid, local_date=validate_date(local_date, fallback=today_fb))
    else:
        ref_today = date.fromisoformat(validate_date(today, fallback=today_fb))
        since = (ref_today - timedelta(days=days - 1)).isoformat()
        items = rt.db.list_pulses(uid, since_date=since, limit=1000)
    return {"pulses": items}


@router.post("/api/pulses")
def create_pulse(
    request: Request,
    req: PulseCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    tz = user_tz(rt, request, user["id"])
    data = req.model_dump()
    data["local_date"] = validate_date(req.local_date, fallback=today_iso_in_tz(tz))
    data["tz"] = validate_tz(req.tz) or tz
    if not str(data.get("occurred_at") or "").strip():
        data.pop("occurred_at", None)
    has_valid_med_events = any(
        str(ev.get("event") or "").strip().lower() in (VALID_MED_EVENTS - {""})
        for ev in (data.get("med_events") or [])
        if isinstance(ev, dict)
    )
    has_valid_med_event = str(data.get("med_event") or "").strip().lower() in (VALID_MED_EVENTS - {""})
    if (
        data["focus"] is None
        and data["mood"] is None
        and data["energy"] is None
        and not has_valid_med_event
        and not has_valid_med_events
        and not data["tags"]
        and not str(data["activity"]).strip()
        and not str(data["note"]).strip()
    ):
        raise HTTPException(status_code=400, detail="Select at least one facet, tag, activity, or note.")
    saved = rt.db.create_pulse(user["id"], data)
    fire_focus_push_mark_done(rt, user["email"], data["local_date"], slot="evening")
    took_med = str(data.get("med_event") or "").strip().lower() == "took_med" or any(
        str(ev.get("event") or "").strip().lower() == "took_med"
        for ev in (data.get("med_events") or [])
        if isinstance(ev, dict)
    )
    if took_med:
        fire_focus_push_mark_done(rt, user["email"], data["local_date"], slot="morning")
    return {"pulse": saved}


@router.patch("/api/pulses/{pulse_id}")
def patch_pulse(
    request: Request,
    pulse_id: str,
    req: PulsePatchRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    updates = req.model_dump(exclude_unset=True)
    if "local_date" in updates and updates["local_date"] is not None:
        updates["local_date"] = validate_date(str(updates["local_date"]))
    try:
        updated = rt.db.update_pulse(user["id"], pulse_id, updates)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not updated:
        raise HTTPException(status_code=404, detail="Moment not found.")
    return {"pulse": updated}


@router.delete("/api/pulses/{pulse_id}")
def delete_pulse(
    request: Request,
    pulse_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    rt = get_runtime(request)
    if not rt.db.delete_pulse(user["id"], pulse_id):
        raise HTTPException(status_code=404, detail="Moment not found.")
    return {"ok": True}


@router.get("/api/stamps")
def list_capture_stamps(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    return {"stamps": rt.db.list_capture_stamps(user["id"])}


@router.post("/api/stamps")
def create_capture_stamp(
    request: Request,
    req: CaptureStampCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    try:
        saved = rt.db.create_capture_stamp(user["id"], req.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"stamp": saved, "stamps": rt.db.list_capture_stamps(user["id"])}


@router.patch("/api/stamps/{stamp_id}")
def patch_capture_stamp(
    request: Request,
    stamp_id: str,
    req: CaptureStampPatchRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    updates = req.model_dump(exclude_unset=True)
    try:
        updated = rt.db.update_capture_stamp(user["id"], stamp_id, updates)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not updated:
        raise HTTPException(status_code=404, detail="Capture stamp not found.")
    return {"stamp": updated}


@router.delete("/api/stamps/{stamp_id}")
def delete_capture_stamp(
    request: Request,
    stamp_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    rt = get_runtime(request)
    if not rt.db.delete_capture_stamp(user["id"], stamp_id):
        raise HTTPException(status_code=404, detail="Capture stamp not found.")
    return {"ok": True}


@router.post("/api/offline/sync")
def sync_offline(
    request: Request,
    req: OfflineSyncRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    tz = user_tz(rt, request, uid)
    today_fb = today_iso_in_tz(tz)
    synced: list[str] = []
    errors: list[dict[str, str]] = []
    for item in req.items[:50]:
        try:
            p = item.payload
            if item.kind == "daily_log":
                day = validate_date(str(p.get("local_date") or ""), fallback=today_fb)
                rt.db.upsert_daily_log(uid, day, p)
                fire_focus_push_mark_done(rt, user["email"], day, slot="evening")
            elif item.kind == "pulse":
                pulse_payload = dict(p)
                pulse_payload["local_date"] = validate_date(
                    str(p.get("local_date") or ""), fallback=today_fb
                )
                pulse_payload["tz"] = validate_tz(str(p.get("tz") or "")) or tz
                if item.client_id and not pulse_payload.get("client_id"):
                    pulse_payload["client_id"] = item.client_id
                rt.db.create_pulse(uid, pulse_payload)
                fire_focus_push_mark_done(rt, user["email"], pulse_payload["local_date"], slot="evening")
            elif item.kind == "experiment_checkin":
                eid = str(p.get("experiment_id") or "")
                day = validate_date(str(p.get("local_date") or ""), fallback=today_fb)
                status = str(p.get("status") or "done")
                if status == "clear":
                    rt.db.delete_experiment_checkin(uid, eid, day)
                else:
                    rt.db.upsert_experiment_checkin(uid, eid, day, status, str(p.get("note") or ""))
            synced.append(item.client_id)
        except Exception as exc:
            errors.append({"client_id": item.client_id, "error": str(exc)})
    return {"synced": synced, "errors": errors}
