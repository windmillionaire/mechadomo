from __future__ import annotations

import asyncio
import inspect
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
from app.extractor import match_checkin_tags_locally
from app.presets import HEALTH_BRIDGE_FIELDS, HEALTH_BRIDGE_METRICS, presets_public_summary
from app.routes.deps import (
    check_usage_limits,
    fire_focus_push_mark_done,
    get_current_user,
    get_runtime,
    sync_health_metrics_for_user,
    user_tz,
    validate_date,
)
from toolbox_core.gemini_extract import ExtractionError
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


class DailyCheckinRequest(BaseModel):
    text: str = Field(min_length=1, max_length=1500)
    local_date: str = ""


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
    metric_values: dict[str, float] = Field(default_factory=dict)
    med_event: str = ""
    med_id: str = ""
    med_name: str = ""
    med_events: list[PulseMedEvent] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    activity: str = ""
    note: str = ""
    client_id: str = ""


class MetricsConfigPatchRequest(BaseModel):
    goal_preset: str | None = None
    goal_statement: str | None = None
    metrics: list[dict[str, Any]] | None = None
    apply_preset: bool = False


class MetricValueCreateRequest(BaseModel):
    local_date: str = ""
    occurred_at: str = ""
    metric_key: str = Field(min_length=1, max_length=40)
    value_num: float
    note: str = ""
    replace_day: bool = False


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
    med_id: str = Query(default=""),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    profile = rt.db.get_profile(uid)
    tz = user_tz(rt, request, uid, profile)
    today_str = validate_date(today, fallback=today_iso_in_tz(tz))
    since = (date.fromisoformat(today_str) - timedelta(days=max(60, window_days + 14))).isoformat()

    gm = rt.db.get_goal_and_metrics(uid)
    experiments = rt.db.list_experiments(uid)
    health_bridge_cfg = bool(
        rt.bridge_hub is not None and "health" in rt.bridge_hub.configured_apps()
    )
    health_sync = (
        sync_health_metrics_for_user(rt, user, gm["metrics"], force=False, experiments=experiments)
        if health_bridge_cfg
        else {
            "configured": False,
            "connected": False,
            "synced_points": 0,
            "available_metrics": [],
            "available_fields": [],
            "med_regimen": [],
        }
    )

    daily_logs = rt.db.list_daily_logs(uid, since_date=since, limit=150)
    pulses = rt.db.list_pulses(uid, since_date=since, limit=1200)
    metric_values = rt.db.list_metric_values(uid, since_date=since, limit=2000)
    checkins = rt.db.list_experiment_checkins(uid, since_date=since)
    experiment_sessions = rt.db.list_experiment_sessions(uid, since_date=since, limit=1500)
    health_daily = rt.db.list_health_daily_cache(uid, since_date=since)
    health_catalog = rt.db.get_cached_health_catalog(uid)

    # Merge static Health field catalog with live/cached dynamic fields (incl. user's meds & sample_days)
    dyn_by_key = {
        str(f.get("key") or ""): f
        for f in (health_sync.get("available_fields") or health_catalog.get("available_fields") or [])
        if isinstance(f, dict) and f.get("key")
    }
    merged_health_fields: list[dict[str, Any]] = []
    seen_hf: set[str] = set()
    for k, base_f in HEALTH_BRIDGE_FIELDS.items():
        seen_hf.add(k)
        merged_health_fields.append({**base_f, **(dyn_by_key.get(k) or {})})
    for k, dyn_f in dyn_by_key.items():
        if k not in seen_hf:
            seen_hf.add(k)
            merged_health_fields.append(dyn_f)

    today_log = rt.db.get_daily_log(uid, today_str)
    today_pulses = rt.db.list_pulses(uid, local_date=today_str, limit=50)
    today_metric_values = rt.db.list_metric_values(uid, local_date=today_str, limit=50)
    all_user_tags = rt.db.list_user_tags(uid, include_inactive=True)
    active_tags = [t for t in all_user_tags if int(t.get("active") or 0) == 1]
    has_hidden_defaults = any(
        t.get("source") == "default" and int(t.get("active") or 0) == 0 for t in all_user_tags
    )
    reminders = rt.db.list_reminders(uid)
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
        metric_values=metric_values,
        metrics_config=gm["metrics"],
        goal_preset=gm["goal_preset"],
        goal_statement=gm["goal_statement"],
        facet_config=facet_config,
        tz_name=tz,
        experiment_sessions=experiment_sessions,
        health_daily_cache=health_daily,
        health_catalog={"available_fields": merged_health_fields, "med_regimen": health_catalog.get("med_regimen") or []},
    )

    f_cfg = facet_config["facets"]
    daily_logs_since = (date.fromisoformat(today_str) - timedelta(days=max(14, window_days + 7))).isoformat()
    window_daily_logs = [
        d for d in daily_logs if str(d.get("local_date") or "")[:10] >= daily_logs_since
    ]
    return {
        "today": today_str,
        "effective_timezone": tz,
        "health_bridge_configured": health_bridge_cfg,
        "health_sync": health_sync,
        "goal_preset": gm["goal_preset"],
        "goal_statement": gm["goal_statement"],
        "metrics_config": gm["metrics"],
        "presets": presets_public_summary(health_bridge_available=health_bridge_cfg),
        "health_metrics_catalog": list(HEALTH_BRIDGE_METRICS.values()),
        "health_fields_catalog": merged_health_fields,
        "health_med_regimen": health_sync.get("med_regimen") or health_catalog.get("med_regimen") or [],
        "today_log": today_log,
        "today_pulses": today_pulses,
        "today_metric_values": today_metric_values,
        "recent_daily_logs": window_daily_logs,
        "recent_activities": recent_activities,
        "user_tags": active_tags,
        "tag_suggestions": tag_suggestions,
        "has_hidden_defaults": has_hidden_defaults,
        "reminders": reminders,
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


@router.get("/api/metrics")
def get_metrics_config(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    rt = get_runtime(request)
    gm = rt.db.get_goal_and_metrics(user["id"])
    health_bridge_cfg = bool(
        rt.bridge_hub is not None and "health" in rt.bridge_hub.configured_apps()
    )
    return {
        **gm,
        "presets": presets_public_summary(health_bridge_available=health_bridge_cfg),
        "health_metrics_catalog": list(HEALTH_BRIDGE_METRICS.values()),
    }


@router.patch("/api/metrics")
def patch_metrics_config(
    request: Request,
    req: MetricsConfigPatchRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    health_bridge_cfg = bool(
        rt.bridge_hub is not None and "health" in rt.bridge_hub.configured_apps()
    )
    updated = rt.db.update_goal_and_metrics(
        user["id"],
        goal_preset=req.goal_preset,
        goal_statement=req.goal_statement,
        metrics=req.metrics,
        apply_preset=req.apply_preset,
        health_bridge_available=health_bridge_cfg,
    )
    # Trigger immediate Health sync if any Health-sourced metric was configured
    if health_bridge_cfg and any(m.get("source") == "health" for m in updated["metrics"]):
        sync_health_metrics_for_user(rt, user, updated["metrics"], force=True)
    return updated


@router.post("/api/health-sync")
def post_health_sync(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    gm = rt.db.get_goal_and_metrics(user["id"])
    experiments = rt.db.list_experiments(user["id"])
    status = sync_health_metrics_for_user(
        rt, user, gm["metrics"], force=True, experiments=experiments
    )
    if not status.get("configured"):
        raise HTTPException(status_code=503, detail="Health Tracker bridge is not configured.")
    if not status.get("connected"):
        raise HTTPException(
            status_code=502,
            detail=str(status.get("reason") or "Health Tracker is currently unreachable."),
        )
    return {"ok": True, **status}


@router.post("/api/metric-values")
def post_metric_value(
    request: Request,
    req: MetricValueCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    tz = user_tz(rt, request, user["id"])
    day = validate_date(req.local_date, fallback=today_iso_in_tz(tz))
    try:
        if req.replace_day:
            gm = rt.db.get_goal_and_metrics(user["id"])
            matched_m = next((m for m in gm["metrics"] if m["key"] == req.metric_key), None)
            slot = str((matched_m or {}).get("slot") or "")
            saved = rt.db.set_day_outcome_value(
                user["id"],
                local_date=day,
                metric_key=req.metric_key,
                value_num=req.value_num,
                slot=slot,
                occurred_at=req.occurred_at,
                note=req.note,
            )
        else:
            saved = rt.db.upsert_metric_value(
                user["id"],
                local_date=day,
                metric_key=req.metric_key,
                value_num=req.value_num,
                occurred_at=req.occurred_at,
                source="manual",
                note=req.note,
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    fire_focus_push_mark_done(rt, user["email"], day, slot="evening")
    return {"metric_value": saved}


@router.delete("/api/metric-values/day/{local_date}/{metric_key}")
def delete_metric_value_for_day(
    request: Request,
    local_date: str,
    metric_key: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    rt = get_runtime(request)
    tz = user_tz(rt, request, user["id"])
    day = validate_date(local_date, fallback=today_iso_in_tz(tz))
    gm = rt.db.get_goal_and_metrics(user["id"])
    matched_m = next((m for m in gm["metrics"] if m["key"] == metric_key), None)
    slot = str((matched_m or {}).get("slot") or "")
    rt.db.delete_manual_metric_value_for_day(user["id"], day, metric_key, slot=slot)
    return {"ok": True}


@router.delete("/api/metric-values/{value_id}")
def delete_metric_value(
    request: Request,
    value_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    rt = get_runtime(request)
    if not rt.db.delete_metric_value(user["id"], value_id):
        raise HTTPException(status_code=404, detail="Metric value not found.")
    return {"ok": True}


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
    saved = rt.db.upsert_daily_log(user["id"], day, req.model_dump(exclude_unset=True))
    fire_focus_push_mark_done(rt, user["email"], day, slot="evening")
    if str(req.med_status or "").strip().lower() in {"taken", "half"}:
        fire_focus_push_mark_done(rt, user["email"], day, slot="morning")
    return {"daily_log": saved}


@router.post("/api/daily-checkin")
async def post_daily_checkin(
    request: Request,
    req: DailyCheckinRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    """Save today's freeform Daily Check-In and auto-match / create tags via fast AI extraction."""
    rt = get_runtime(request)
    uid = user["id"]
    clean_text = str(req.text or "").strip()[:1500]
    if not clean_text:
        raise HTTPException(status_code=400, detail="Write a quick check-in note first.")

    tz = user_tz(rt, request, uid, user=user)
    day = validate_date(req.local_date, fallback=today_iso_in_tz(tz))

    def _load_context() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        tags = rt.db.list_user_tags(uid)
        rem_targets = {
            str(r.get("target_id") or "")
            for r in rt.db.list_reminders(uid, enabled_only=True)
            if r.get("target_id")
        }
        unreminded = [
            e
            for e in rt.db.list_experiments(uid)
            if e.get("status") == "playbook" and str(e.get("id") or "") not in rem_targets
        ]
        return tags, unreminded

    active_tags, unreminded_habits = await asyncio.to_thread(_load_context)

    used_ai = False
    fallback_reason = ""
    extracted: dict[str, Any] | None = None

    auth_mode = rt.coach.auth_mode_for_role(user["role"])
    try:
        await asyncio.to_thread(check_usage_limits, rt, user, auth_mode)
        extract_fn = rt.extractor.extract_checkin_tags
        ext_kwargs: dict[str, Any] = {
            "text": clean_text,
            "existing_tags": active_tags,
        }
        if "habits" in inspect.signature(extract_fn).parameters:
            ext_kwargs["habits"] = unreminded_habits
        ai_res = await asyncio.to_thread(extract_fn, **ext_kwargs)
        extracted = ai_res.get("extracted") or {}
        used_ai = True
    except HTTPException as exc:
        fallback_reason = str(exc.detail or "AI budget limit reached")
    except ExtractionError as exc:
        fallback_reason = str(exc)
    except Exception:
        fallback_reason = "AI tag matching temporarily unavailable"

    if not extracted:
        extracted = match_checkin_tags_locally(
            clean_text,
            active_tags,
            habits=unreminded_habits,
        )

    def _commit() -> dict[str, Any]:
        created_tags: list[dict[str, Any]] = []
        matched_slugs = list(extracted.get("matched_slugs") or [])
        final_slugs: list[str] = []
        seen: set[str] = set()
        for slug in matched_slugs:
            if slug and slug not in seen:
                seen.add(slug)
                final_slugs.append(slug)

        if used_ai:
            for item in (extracted.get("new_tags") or [])[:2]:
                lbl = str(item.get("label") or "").strip()[:32]
                cat = str(item.get("category") or "context").strip().lower()
                if not lbl:
                    continue
                try:
                    created = rt.db.add_user_tag(
                        uid,
                        label=lbl,
                        category=cat,
                        source="advisor",
                    )
                except ValueError:
                    continue
                created_tags.append(created)
                c_slug = str(created.get("slug") or "")
                if c_slug and c_slug not in seen:
                    seen.add(c_slug)
                    final_slugs.append(c_slug)

        refreshed_tags = rt.db.list_user_tags(uid)
        tag_by_slug = {str(t["slug"]): t for t in refreshed_tags}
        feel_slugs = [
            s for s in final_slugs if str((tag_by_slug.get(s) or {}).get("category") or "") == "feel"
        ]
        saved_log = rt.db.upsert_daily_log(
            uid,
            day,
            {
                "note": clean_text,
                "context_tags": final_slugs,
                "med_feel_tags": feel_slugs,
            },
        )
        matched_tag_objs = [tag_by_slug[s] for s in final_slugs if s in tag_by_slug]

        unreminded_by_id = {str(h["id"]): h for h in unreminded_habits}
        existing_day_checkins = {
            str(c["experiment_id"]): str(c.get("status") or "")
            for c in rt.db.list_experiment_checkins(uid, since_date=day)
            if str(c.get("local_date") or "")[:10] == day
        }
        completed_habits: list[dict[str, str]] = []
        for hid in extracted.get("completed_habit_ids") or []:
            h_obj = unreminded_by_id.get(str(hid))
            if not h_obj:
                continue
            cur_st = existing_day_checkins.get(str(hid), "")
            if cur_st in {"done", "skipped"}:
                continue
            if rt.db.upsert_experiment_checkin(uid, str(hid), day, "done", ""):
                completed_habits.append({"id": str(hid), "title": str(h_obj.get("title") or "")})

        summary_text = str(extracted.get("summary") or "").strip()
        if not summary_text:
            parts: list[str] = []
            if created_tags:
                parts.append(
                    f"Matched {len(matched_tag_objs)} tag{'' if len(matched_tag_objs) == 1 else 's'} "
                    f"({len(created_tags)} new)"
                )
            elif matched_tag_objs:
                parts.append(
                    f"Matched {len(matched_tag_objs)} tag{'' if len(matched_tag_objs) == 1 else 's'}"
                )
            if completed_habits:
                parts.append(
                    f"checked off {len(completed_habits)} habit{'' if len(completed_habits) == 1 else 's'}"
                )
            summary_text = f"{', '.join(parts)}." if parts else "Saved check-in note."

        return {
            "ok": True,
            "daily_log": saved_log,
            "matched_tags": matched_tag_objs,
            "created_tags": created_tags,
            "completed_habits": completed_habits,
            "user_tags": refreshed_tags,
            "used_ai": used_ai,
            "fallback_reason": fallback_reason,
            "summary": summary_text,
        }

    result = await asyncio.to_thread(_commit)
    fire_focus_push_mark_done(rt, user["email"], day, slot="evening")
    return result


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
    raw_mv = data.pop("metric_values", None) or {}
    clean_mv: dict[str, float] = {}
    if isinstance(raw_mv, dict):
        for mk, mv in raw_mv.items():
            if mv is None:
                continue
            try:
                clean_mv[str(mk)] = float(mv)
            except (TypeError, ValueError):
                continue

    has_pulse_fields = any(
        [
            data["focus"] is not None,
            data["mood"] is not None,
            data["energy"] is not None,
            has_valid_med_event,
            has_valid_med_events,
            bool(data["tags"]),
            bool(str(data["activity"]).strip()),
            bool(str(data["note"]).strip()),
        ]
    )
    if not has_pulse_fields and not clean_mv:
        raise HTTPException(status_code=400, detail="Enter at least one metric, rating, tag, or note.")

    saved_metrics: list[dict[str, Any]] = []
    for mk, mv in clean_mv.items():
        saved_metrics.append(
            rt.db.upsert_metric_value(
                user["id"],
                local_date=data["local_date"],
                metric_key=mk,
                value_num=mv,
                occurred_at=str(data.get("occurred_at") or ""),
                source="manual",
                note=str(data.get("note") or "") if not has_pulse_fields else "",
            )
        )

    saved = rt.db.create_pulse(user["id"], data) if has_pulse_fields else None
    fire_focus_push_mark_done(rt, user["email"], data["local_date"], slot="evening")
    return {"pulse": saved, "metric_values": saved_metrics}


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
                    raw_vnum = p.get("variable_num")
                    vnum: float | None = (
                        None if (raw_vnum is None or raw_vnum == "") else float(raw_vnum)
                    )
                    saved_ci = rt.db.upsert_experiment_checkin(
                        uid,
                        eid,
                        day,
                        status,
                        str(p.get("note") or ""),
                        helpful=str(p.get("helpful") or ""),
                        logged_time=str(p.get("logged_time") or ""),
                        variable_num=vnum,
                    )
                    if saved_ci and status.strip().lower() in {"done", "partial", "skipped"}:
                        fire_focus_push_mark_done(rt, user["email"], day, slot=eid.strip().lower())
            elif item.kind == "experiment_session":
                eid = str(p.get("experiment_id") or "")
                day = validate_date(str(p.get("local_date") or ""), fallback=today_fb)
                raw_onum = p.get("outcome_num")
                if raw_onum is None or raw_onum == "":
                    raise ValueError("outcome_num is required for experiment_session.")
                onum = float(raw_onum)
                raw_svnum = p.get("variable_num")
                svnum: float | None = (
                    None if (raw_svnum is None or raw_svnum == "") else float(raw_svnum)
                )
                saved_sess = rt.db.create_experiment_session(
                    uid,
                    eid,
                    local_date=day,
                    exposure=str(p.get("exposure") or "with"),
                    outcome_num=onum,
                    variable_num=svnum,
                    occurred_at=str(p.get("occurred_at") or ""),
                    time_label=str(p.get("time_label") or ""),
                    note=str(p.get("note") or ""),
                )
                if saved_sess:
                    fire_focus_push_mark_done(rt, user["email"], day, slot=eid.strip().lower())
            synced.append(item.client_id)
        except Exception as exc:
            errors.append({"client_id": item.client_id, "error": str(exc)})
    return {"synced": synced, "errors": errors}
