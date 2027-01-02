"""Profile, sample data, dashboard, doctor summary, export, and nudges routes."""

from __future__ import annotations

import csv
import io
import threading
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse

from app.analytics import build_daily_series, build_doctor_summary, compute_dashboard
from app.analytics.series import METRIC_META, slugify_med_name
from app.parsers import now_in_tz
from app.push_client import PushClientError
from app.routes.deps import (
    get_current_user,
    get_db,
    get_effective_profile,
    get_push,
    get_settings,
    get_suite_prefs_db,
    user_tz,
)
from app.routes.schemas import ProfileUpdateRequest
from toolbox_core.bridges import build_context_envelope, verify_internal_bridge_request
from toolbox_core.csv_safe import sanitize_csv_dict
from toolbox_core.tz import today_in_tz, today_iso_in_tz, validate_tz

router = APIRouter()


_BRIDGE_EXPORT_METRICS: tuple[tuple[str, int], ...] = (
    ("sleep_hours", 1),
    ("sleep_quality", 1),
    ("awakenings", 1),
    ("hrv_ms", 1),
    ("resting_hr", 1),
    ("bp_systolic", 1),
    ("bp_diastolic", 1),
    ("weight_lb", 0),
    ("active_min", 0),
    ("symptom_count", 0),
)

# Unified Health telemetry fields exposed to Habits (usable as Variables and/or Outcomes).
_BRIDGE_FIELD_SPECS: tuple[dict[str, Any], ...] = (
    {"key": "sleep_hours", "label": "Sleep Duration", "category": "sleep", "value_type": "number", "unit": "hrs", "good_dir": "higher", "default_lag_days": 1, "step": 0.25, "min_val": 0.0, "max_val": 18.0, "usable_as": ["variable", "outcome"]},
    {"key": "sleep_quality", "label": "Sleep Quality", "category": "sleep", "value_type": "number", "unit": "/5", "good_dir": "higher", "default_lag_days": 1, "step": 1.0, "min_val": 1.0, "max_val": 5.0, "usable_as": ["variable", "outcome"]},
    {"key": "awakenings", "label": "Night Awakenings", "category": "sleep", "value_type": "number", "unit": "/night", "good_dir": "lower", "default_lag_days": 1, "step": 1.0, "min_val": 0.0, "max_val": 20.0, "usable_as": ["variable", "outcome"]},
    {"key": "hrv_ms", "label": "Overnight HRV", "category": "sleep", "value_type": "number", "unit": "ms", "good_dir": "higher", "default_lag_days": 1, "step": 1.0, "min_val": 5.0, "max_val": 250.0, "usable_as": ["variable", "outcome"]},
    {"key": "resting_hr", "label": "Resting HR", "category": "sleep", "value_type": "number", "unit": "bpm", "good_dir": "lower", "default_lag_days": 1, "step": 1.0, "min_val": 30.0, "max_val": 140.0, "usable_as": ["variable", "outcome"]},
    {"key": "bedtime_min", "label": "Bedtime", "category": "sleep", "value_type": "time_min", "unit": "time", "good_dir": "lower", "default_lag_days": 1, "step": 15.0, "min_val": 1080.0, "max_val": 1800.0, "usable_as": ["variable", "outcome"]},
    {"key": "wake_time_min", "label": "Wake Time", "category": "sleep", "value_type": "time_min", "unit": "time", "good_dir": "neutral", "default_lag_days": 0, "step": 15.0, "min_val": 180.0, "max_val": 780.0, "usable_as": ["variable", "outcome"]},
    {"key": "bp_systolic", "label": "Systolic BP", "category": "vitals", "value_type": "number", "unit": "mmHg", "good_dir": "lower", "default_lag_days": 1, "step": 1.0, "min_val": 70.0, "max_val": 220.0, "usable_as": ["variable", "outcome"]},
    {"key": "bp_diastolic", "label": "Diastolic BP", "category": "vitals", "value_type": "number", "unit": "mmHg", "good_dir": "lower", "default_lag_days": 1, "step": 1.0, "min_val": 40.0, "max_val": 140.0, "usable_as": ["variable", "outcome"]},
    {"key": "pulse", "label": "Pulse", "category": "vitals", "value_type": "number", "unit": "bpm", "good_dir": "lower", "default_lag_days": 0, "step": 1.0, "min_val": 35.0, "max_val": 160.0, "usable_as": ["variable", "outcome"]},
    {"key": "weight_lb", "label": "Weight", "category": "vitals", "value_type": "number", "unit": "lb", "good_dir": "lower", "default_lag_days": 0, "step": 0.2, "min_val": 40.0, "max_val": 500.0, "usable_as": ["variable", "outcome"]},
    {"key": "body_fat_pct", "label": "Body Fat", "category": "vitals", "value_type": "number", "unit": "%", "good_dir": "lower", "default_lag_days": 0, "step": 0.1, "min_val": 3.0, "max_val": 65.0, "usable_as": ["variable", "outcome"]},
    {"key": "active_min", "label": "Active Minutes", "category": "activity", "value_type": "number", "unit": "min", "good_dir": "higher", "default_lag_days": 0, "step": 5.0, "min_val": 0.0, "max_val": 480.0, "usable_as": ["variable", "outcome"]},
    {"key": "walk_min", "label": "Walking Minutes", "category": "activity", "value_type": "number", "unit": "min", "good_dir": "higher", "default_lag_days": 0, "step": 5.0, "min_val": 0.0, "max_val": 360.0, "usable_as": ["variable", "outcome"]},
    {"key": "kcal_est", "label": "Calories", "category": "nutrition", "value_type": "number", "unit": "kcal", "good_dir": "neutral", "default_lag_days": 0, "step": 50.0, "min_val": 0.0, "max_val": 6000.0, "usable_as": ["variable", "outcome"]},
    {"key": "protein_g", "label": "Protein", "category": "nutrition", "value_type": "number", "unit": "g", "good_dir": "higher", "default_lag_days": 0, "step": 5.0, "min_val": 0.0, "max_val": 350.0, "usable_as": ["variable", "outcome"]},
    {"key": "fiber_g", "label": "Fiber", "category": "nutrition", "value_type": "number", "unit": "g", "good_dir": "higher", "default_lag_days": 0, "step": 2.0, "min_val": 0.0, "max_val": 120.0, "usable_as": ["variable", "outcome"]},
    {"key": "sodium_mg", "label": "Sodium", "category": "nutrition", "value_type": "number", "unit": "mg", "good_dir": "lower", "default_lag_days": 0, "step": 100.0, "min_val": 0.0, "max_val": 8000.0, "usable_as": ["variable", "outcome"]},
    {"key": "dinner_time_min", "label": "Dinner Time", "category": "nutrition", "value_type": "time_min", "unit": "time", "good_dir": "lower", "default_lag_days": 0, "step": 15.0, "min_val": 960.0, "max_val": 1435.0, "usable_as": ["variable"]},
    {"key": "last_meal_time_min", "label": "Last Meal Time", "category": "nutrition", "value_type": "time_min", "unit": "time", "good_dir": "lower", "default_lag_days": 0, "step": 15.0, "min_val": 600.0, "max_val": 1435.0, "usable_as": ["variable"]},
    {"key": "caffeine_mg", "label": "Caffeine", "category": "substances", "value_type": "number", "unit": "mg", "good_dir": "lower", "default_lag_days": 0, "step": 25.0, "min_val": 0.0, "max_val": 1000.0, "usable_as": ["variable"]},
    {"key": "last_caffeine_time_min", "label": "Last Caffeine Time", "category": "substances", "value_type": "time_min", "unit": "time", "good_dir": "lower", "default_lag_days": 0, "step": 15.0, "min_val": 240.0, "max_val": 1435.0, "usable_as": ["variable"]},
    {"key": "std_drinks", "label": "Alcohol Drinks", "category": "substances", "value_type": "number", "unit": "drinks", "good_dir": "lower", "default_lag_days": 0, "step": 0.5, "min_val": 0.0, "max_val": 15.0, "usable_as": ["variable"]},
    {"key": "had_alcohol", "label": "Had Alcohol", "category": "substances", "value_type": "boolean", "unit": "", "good_dir": "lower", "default_lag_days": 0, "step": 1.0, "min_val": 0.0, "max_val": 1.0, "usable_as": ["variable"]},
    {"key": "had_substance", "label": "Other Substance", "category": "substances", "value_type": "boolean", "unit": "", "good_dir": "neutral", "default_lag_days": 0, "step": 1.0, "min_val": 0.0, "max_val": 1.0, "usable_as": ["variable"]},
    {"key": "symptom_count", "label": "Daily Symptoms", "category": "symptoms", "value_type": "number", "unit": "/day", "good_dir": "lower", "default_lag_days": 0, "step": 1.0, "min_val": 0.0, "max_val": 20.0, "usable_as": ["variable", "outcome"]},
)


@router.get("/internal/context")
def internal_health_context(
    request: Request,
    email: str = Query(..., min_length=3, max_length=254),
    days: int = Query(default=90, ge=7, le=365),
) -> JSONResponse:
    """Read-only localhost bridge exposing meds, daily variables/inputs, and outcome telemetry."""
    cfg = get_settings(request)
    db = get_db(request)
    verify_internal_bridge_request(request, cfg.internal_context_token)

    norm_email = email.strip().lower()
    user = db.get_user_by_email(norm_email)
    if not user:
        return JSONResponse(
            content=build_context_envelope(
                "health",
                found=False,
                data={
                    "med_regimen": [],
                    "daily_metrics": [],
                    "available_metrics": [],
                    "available_fields": [],
                },
            ),
            headers={"Cache-Control": "no-store"},
        )

    uid = user["id"]
    prof = get_effective_profile(request, db, uid, user=user)
    tz = user_tz(request, db, uid, prof, user=user)
    end_dt = today_in_tz(tz)

    all_meds = db.list_meds(uid)
    active_meds: list[dict[str, Any]] = []
    med_by_slug: dict[str, dict[str, Any]] = {}
    for m in all_meds:
        if not m.get("active"):
            continue
        mname = str(m.get("name") or "").strip()
        if not mname:
            continue
        mslug = slugify_med_name(mname)
        item_m = {
            "name": mname,
            "kind": str(m.get("kind") or "medication").strip(),
            "dose": str(m.get("dose") or "").strip(),
            "schedule_slot": str(m.get("schedule_slot") or "morning").strip(),
            "notes": str(m.get("notes") or "").strip(),
            "intended_effect": str(m.get("intended_effect") or "").strip(),
        }
        active_meds.append(item_m)
        if mslug and mslug not in med_by_slug:
            med_by_slug[mslug] = {**item_m, "id": str(m.get("id") or ""), "slug": mslug}

    entries = db.list_entries(uid, limit=2500)
    vitals = db.list_vitals(uid, limit=2500)
    med_events = db.list_med_events(uid, limit=2500)
    active_trackers = db.list_trackers(uid, active_only=True)
    tracker_logs = db.list_tracker_logs(uid, limit=2500)
    series = build_daily_series(
        entries,
        vitals,
        med_events,
        trackers=active_trackers,
        tracker_logs=tracker_logs,
        days=days,
        end_date=end_dt,
    )

    # Discover any med slugs logged in med_events even if inactive/PRN, and any substances logged
    sub_by_slug: dict[str, str] = {}
    for row in series:
        for mslug, info in (row.get("meds_taken") or {}).items():
            if mslug and mslug not in med_by_slug:
                med_by_slug[mslug] = {
                    "id": str(info.get("regimen_id") or ""),
                    "slug": mslug,
                    "name": str(info.get("name") or mslug.replace("_", " ").title()),
                    "kind": "medication",
                    "dose": str(info.get("dose") or ""),
                    "schedule_slot": "prn",
                    "notes": "",
                    "intended_effect": "",
                }
        for sslug, sinfo in (row.get("substances") or {}).items():
            if sslug and sslug not in sub_by_slug:
                sub_by_slug[sslug] = str(sinfo.get("name") or sslug.replace("_", " ").title())

    zero_when_unlogged = {
        "active_min",
        "walk_min",
        "symptom_count",
        "kcal_est",
        "protein_g",
        "fiber_g",
        "sodium_mg",
        "caffeine_mg",
        "std_drinks",
    }
    meal_dependent_zero = {"kcal_est", "protein_g", "fiber_g", "sodium_mg"}

    field_counts: dict[str, int] = {spec["key"]: 0 for spec in _BRIDGE_FIELD_SPECS}
    med_taken_counts: dict[str, int] = {slug: 0 for slug in med_by_slug}
    med_time_counts: dict[str, int] = {slug: 0 for slug in med_by_slug}
    sub_taken_counts: dict[str, int] = {slug: 0 for slug in sub_by_slug}
    sub_time_counts: dict[str, int] = {slug: 0 for slug in sub_by_slug}
    tracker_day_counts: dict[str, int] = {str(t["key"]): 0 for t in active_trackers}
    daily_metrics: list[dict[str, Any]] = []

    for row in series:
        has_any = bool(row.get("has_any_log"))
        has_meals = int(row.get("meal_count") or 0) > 0
        item: dict[str, Any] = {"date": row["date"], "has_any_log": has_any}
        has_signal = False

        for spec in _BRIDGE_FIELD_SPECS:
            k = spec["key"]
            val = row.get(k)
            if val is None:
                continue
            if k in meal_dependent_zero and not has_meals and float(val) == 0.0:
                continue
            if k in zero_when_unlogged and not has_any and float(val) == 0.0:
                continue
            if k in {"had_alcohol", "had_substance"}:
                if not has_any:
                    continue
                item[k] = bool(val)
                field_counts[k] += 1
                has_signal = True
                continue
            item[k] = val
            field_counts[k] += 1
            has_signal = True

        # Per-medication daily adherence & taken time
        meds_row = row.get("meds_taken") or {}
        if meds_row or has_any:
            meds_out: dict[str, dict[str, Any]] = {}
            for mslug in med_by_slug:
                info = meds_row.get(mslug)
                taken = bool(info and info.get("taken"))
                t_min = info.get("time_min") if info else None
                item[f"med_{mslug}_taken"] = 1.0 if taken else 0.0
                if taken:
                    med_taken_counts[mslug] += 1
                    has_signal = True
                    meds_out[mslug] = {
                        "taken": True,
                        "count": int(info.get("count") or 1),
                        "time_min": t_min,
                        "dose": str(info.get("dose") or ""),
                    }
                    if t_min is not None:
                        item[f"med_{mslug}_time_min"] = float(t_min)
                        med_time_counts[mslug] += 1
            if meds_out:
                item["meds"] = meds_out

        # Per-substance daily presence & time
        subs_row = row.get("substances") or {}
        if subs_row or has_any:
            for sslug in sub_by_slug:
                sinfo = subs_row.get(sslug)
                used = bool(sinfo and int(sinfo.get("count") or 0) > 0)
                t_min = sinfo.get("time_min") if sinfo else None
                item[f"substance_{sslug}_taken"] = 1.0 if used else 0.0
                if used:
                    sub_taken_counts[sslug] += 1
                    has_signal = True
                    if t_min is not None:
                        item[f"substance_{sslug}_time_min"] = float(t_min)
                        sub_time_counts[sslug] += 1

        # Custom tracker daily aggregated values
        for trk in active_trackers:
            tkey = str(trk["key"])
            tval = row.get(f"tracker_{tkey}")
            if tval is not None:
                item[f"tracker_{tkey}"] = float(tval)
                tracker_day_counts[tkey] += 1
                has_signal = True

        if has_signal or has_any:
            item["late_caffeine_13"] = bool(row.get("late_caffeine_13"))
            item["had_alcohol"] = bool(row.get("had_alcohol"))
            item["had_substance"] = bool(row.get("had_substance"))
            item["late_dinner"] = bool(row.get("late_dinner"))
            item["high_sodium_day"] = bool(row.get("high_sodium_day"))
            daily_metrics.append(item)

    available_metrics: list[dict[str, Any]] = []
    for key, default_lag in _BRIDGE_EXPORT_METRICS:
        meta = METRIC_META.get(key) or {}
        available_metrics.append(
            {
                "key": key,
                "label": str(meta.get("label") or key),
                "unit": str(meta.get("unit") or ""),
                "good_dir": str(meta.get("good_dir") or "higher"),
                "default_lag_days": default_lag,
                "sample_days": field_counts.get(key, 0),
            }
        )

    available_fields: list[dict[str, Any]] = [
        {**spec, "sample_days": field_counts.get(spec["key"], 0)}
        for spec in _BRIDGE_FIELD_SPECS
    ]
    for trk in active_trackers:
        tkey = str(trk["key"])
        bridge_key = f"tracker_{tkey}"
        ttype = str(trk.get("input_type") or "scale")
        smin = float(trk.get("scale_min") or 1) if ttype == "scale" else 0.0
        smax = float(trk.get("scale_max") or 5) if ttype == "scale" else (1.0 if ttype == "boolean" else 1000.0)
        tunit = str(trk.get("unit") or (f"/{int(smax)}" if ttype == "scale" else ""))
        tdir = str(trk.get("good_dir") or "higher")
        tstep = 1.0 if ttype in {"scale", "boolean"} else 0.5
        tsamples = tracker_day_counts.get(tkey, 0)
        available_fields.append(
            {
                "key": bridge_key,
                "label": str(trk["label"]),
                "category": "trackers",
                "value_type": "boolean" if ttype == "boolean" else "number",
                "unit": tunit,
                "good_dir": tdir,
                "direction": "lower" if tdir == "lower" else "higher",
                "default_lag_days": 0,
                "step": tstep,
                "min_val": smin,
                "max_val": smax,
                "usable_as": ["variable", "outcome"],
                "sample_days": tsamples,
                "tracker_id": trk["id"],
                "tracker_cadence": trk.get("cadence") or "daily",
            }
        )
        available_metrics.append(
            {
                "key": bridge_key,
                "label": str(trk["label"]),
                "unit": tunit,
                "good_dir": tdir,
                "default_lag_days": 0,
                "sample_days": tsamples,
            }
        )

    for sslug, sname in sub_by_slug.items():
        available_fields.append(
            {
                "key": f"substance_{sslug}_taken",
                "label": f"{sname} used",
                "category": "substances",
                "value_type": "boolean",
                "unit": "",
                "good_dir": "neutral",
                "default_lag_days": 0,
                "step": 1.0,
                "min_val": 0.0,
                "max_val": 1.0,
                "usable_as": ["variable"],
                "sample_days": sub_taken_counts.get(sslug, 0),
            }
        )
        available_fields.append(
            {
                "key": f"substance_{sslug}_time_min",
                "label": f"{sname} time",
                "category": "substances",
                "value_type": "time_min",
                "unit": "time",
                "good_dir": "neutral",
                "default_lag_days": 0,
                "step": 15.0,
                "min_val": 0.0,
                "max_val": 1435.0,
                "usable_as": ["variable"],
                "sample_days": sub_time_counts.get(sslug, 0),
            }
        )
    for mslug, minfo in med_by_slug.items():
        mname = minfo["name"]
        mdose = minfo.get("dose") or ""
        lbl_base = f"{mname} ({mdose})" if mdose else mname
        available_fields.append(
            {
                "key": f"med_{mslug}_taken",
                "label": f"{lbl_base} taken",
                "category": "medications",
                "value_type": "boolean",
                "unit": "",
                "good_dir": "neutral",
                "default_lag_days": 0,
                "step": 1.0,
                "min_val": 0.0,
                "max_val": 1.0,
                "usable_as": ["variable"],
                "sample_days": med_taken_counts.get(mslug, 0),
                "med_id": minfo.get("id") or "",
                "med_slug": mslug,
                "med_name": mname,
                "med_dose": mdose,
            }
        )
        available_fields.append(
            {
                "key": f"med_{mslug}_time_min",
                "label": f"{lbl_base} time",
                "category": "medications",
                "value_type": "time_min",
                "unit": "time",
                "good_dir": "neutral",
                "default_lag_days": 0,
                "step": 15.0,
                "min_val": 0.0,
                "max_val": 1435.0,
                "usable_as": ["variable"],
                "sample_days": med_time_counts.get(mslug, 0),
                "med_id": minfo.get("id") or "",
                "med_slug": mslug,
                "med_name": mname,
                "med_dose": mdose,
            }
        )

    highlights: list[str] = []
    if active_meds:
        highlights.append(f"{len(active_meds)} active medication/supplement regimen item(s)")
    if daily_metrics:
        highlights.append(f"{len(daily_metrics)} day(s) of daily health telemetry ({days}d window)")

    return JSONResponse(
        content=build_context_envelope(
            "health",
            found=True,
            data={
                "med_regimen": active_meds,
                "daily_metrics": daily_metrics,
                "available_metrics": available_metrics,
                "available_fields": available_fields,
                "today": end_dt.isoformat(),
                "window_days": days,
            },
            highlights=highlights,
        ),
        headers={"Cache-Control": "no-store"},
    )


@router.put("/api/profile")
def update_profile(
    request: Request,
    req: ProfileUpdateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    push = get_push(request)
    prefs_db = get_suite_prefs_db(request)
    updates = req.model_dump(exclude_none=True)
    if "timezone" in updates:
        raw_tz = str(updates["timezone"]).strip()
        if raw_tz == "" or raw_tz.lower() == "auto":
            updates["timezone"] = ""
        else:
            valid_tz = validate_tz(raw_tz)
            if not valid_tz:
                raise HTTPException(
                    status_code=400,
                    detail=f"Invalid IANA timezone: {raw_tz!r} (leave blank for Auto).",
                )
            updates["timezone"] = valid_tz
    prof = db.update_profile(user["id"], updates)
    if prefs_db is not None and "units" in updates:
        norm_units = str(updates["units"] or "").strip().lower()
        if norm_units in {"us", "metric"}:
            prefs_db.update_prefs(user["email"], {"units": norm_units})
    eff_tz = user_tz(request, db, user["id"], prof, user=user)
    if "timezone" in updates and push.configured:
        subs = db.list_push_subscriptions(user["id"])
        if subs:
            prefs = db.get_push_preferences(user["id"])
            sp = prefs_db.get_prefs(user["email"]) if prefs_db is not None else {}

            def _resync_tz() -> None:
                for sub in subs:
                    try:
                        push.sync_subscription(
                            user_id=user["id"],
                            sub=sub,
                            prefs=prefs,
                            timezone=eff_tz,
                            quiet_hours_start=str(sp.get("quiet_hours_start") or ""),
                            quiet_hours_end=str(sp.get("quiet_hours_end") or ""),
                        )
                    except (PushClientError, TypeError):
                        try:
                            push.sync_subscription(user_id=user["id"], sub=sub, prefs=prefs, timezone=eff_tz)
                        except PushClientError:
                            pass

            threading.Thread(target=_resync_tz, daemon=True).start()
    return {**prof, "effective_timezone": eff_tz}


@router.post("/api/sample/seed")
def seed_sample(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    db = get_db(request)
    tz = user_tz(request, db, user["id"], user=user)
    counts = db.seed_sample_data(user["id"], today=today_in_tz(tz))
    return {"ok": True, **counts}


@router.post("/api/sample/clear")
def clear_sample(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    db = get_db(request)
    removed = db.clear_sample_data(user["id"])
    return {"ok": True, "removed": removed}


@router.get("/api/dashboard")
def get_dashboard(
    request: Request,
    days: int = Query(default=30, ge=7, le=365),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    profile = get_effective_profile(request, db, uid, user=user)
    tz = user_tz(request, db, uid, profile, user=user)
    entries = db.list_entries(uid, limit=1500)
    vitals = db.list_vitals(uid, limit=2000)
    meds = db.list_meds(uid)
    med_events = db.list_med_events(uid, limit=1500)
    labs = db.list_labs(uid, limit=300)
    interventions = db.list_interventions(uid)
    checkins = db.list_intervention_checkins(uid)
    trackers = db.list_trackers(uid)
    tracker_logs = db.list_tracker_logs(uid, limit=2000)
    now_local = now_in_tz(tz)
    ref_today = now_local.date()
    today_s = ref_today.isoformat()
    checkin_thread = db.get_checkin_thread(uid, today_s)
    checkin_msg_cnt = len(db.list_messages(uid, checkin_thread["id"])) if checkin_thread else 0
    daily_checkin = db.get_daily_checkin(uid, today_s)
    dash = compute_dashboard(
        profile=profile,
        entries=entries,
        vitals=vitals,
        meds=meds,
        med_events=med_events,
        labs=labs,
        interventions=interventions,
        checkins=checkins,
        trackers=trackers,
        tracker_logs=tracker_logs,
        daily_checkin=daily_checkin,
        days=days,
        today=ref_today,
        local_hour=now_local.hour,
        checkin_thread=checkin_thread,
        checkin_thread_msg_count=checkin_msg_cnt,
    )
    dash["profile"] = {**profile, "effective_timezone": tz}
    dash["effective_timezone"] = tz
    return dash


@router.get("/api/doctor-summary")
def get_doctor_summary(
    request: Request,
    days: int = Query(default=90, ge=7, le=365),
    labs_mode: str = Query(default="none"),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    uid = user["id"]
    profile = get_effective_profile(request, db, uid, user=user)
    tz = user_tz(request, db, uid, profile, user=user)
    eff_labs_mode = labs_mode if labs_mode in {"none", "abnormal", "all"} else "none"
    return build_doctor_summary(
        profile=profile,
        entries=db.list_entries(uid, limit=1500),
        vitals=db.list_vitals(uid, limit=2000),
        meds=db.list_meds(uid),
        med_events=db.list_med_events(uid, limit=1500),
        labs=db.list_labs(uid, limit=300),
        interventions=db.list_interventions(uid),
        checkins=db.list_intervention_checkins(uid),
        days=days,
        labs_mode=eff_labs_mode,
        today=today_in_tz(tz),
    )


@router.get("/api/export")
def export_user_data(
    request: Request,
    format: str = Query(default="json"),
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    fmt = (format or "json").strip().lower()
    if fmt not in {"json", "csv"}:
        raise HTTPException(status_code=400, detail="Unsupported export format. Use 'json' or 'csv'.")
    db = get_db(request)
    uid = user["id"]
    tz = user_tz(request, db, uid, user=user)
    now_utc = datetime.now(UTC).replace(microsecond=0)
    today_str = today_iso_in_tz(tz)
    exported_at = now_utc.isoformat().replace("+00:00", "Z")
    headers = {
        "Content-Disposition": f'attachment; filename="health-export-{today_str}.{fmt}"',
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
    }

    entries = db.list_entries(uid, limit=2000)
    vitals = db.list_vitals(uid, limit=3000)
    med_events = db.list_med_events(uid, limit=2000)
    trackers = db.list_trackers(uid)
    tracker_logs = db.list_tracker_logs(uid, limit=3000)

    if fmt == "json":
        payload = {
            "schema_version": 1,
            "app": "health",
            "exported_at": exported_at,
            "user": {"id": uid, "email": user["email"]},
            "data": {
                "profile": db.get_profile(uid),
                "entries": entries,
                "vitals": vitals,
                "meds": db.list_meds(uid),
                "med_events": med_events,
                "labs": db.list_labs(uid, limit=1000),
                "custom_trackers": trackers,
                "custom_tracker_logs": tracker_logs,
                "interventions": db.list_interventions(uid),
                "intervention_checkins": db.list_intervention_checkins(uid),
                "protocols": db.list_protocols(uid),
                "weekly_reviews": db.list_weekly_reviews(uid, limit=100),
            },
        }
        return JSONResponse(content=payload, headers=headers)

    # Tabular CSV combining user entries, vitals, custom tracker logs & PRN med events (newest first)
    csv_fields = [
        "record_kind",
        "id",
        "local_date",
        "timestamp",
        "type",
        "title",
        "tags",
        "kcal",
        "protein_g",
        "fiber_g",
        "sodium_mg",
        "duration_min",
        "caffeine_mg",
        "std_drinks",
        "value",
        "unit",
        "weight_lb",
        "systolic",
        "diastolic",
        "pulse",
        "sleep_hours",
        "sleep_quality",
        "energy",
        "mood",
        "stress",
        "notes",
    ]
    rows: list[dict[str, Any]] = []
    for e in entries:
        m = e.get("metrics") or {}
        rows.append(
            {
                "record_kind": "entry",
                "id": e["id"],
                "local_date": e["local_date"],
                "timestamp": e.get("occurred_at") or e["local_date"],
                "type": e["entry_type"],
                "title": e["title"],
                "tags": ",".join(e.get("tags") or []),
                "kcal": m.get("kcal", ""),
                "protein_g": m.get("protein_g", ""),
                "fiber_g": m.get("fiber_g", ""),
                "sodium_mg": m.get("sodium_mg", ""),
                "duration_min": m.get("duration_min", ""),
                "caffeine_mg": m.get("caffeine_mg", ""),
                "std_drinks": m.get("std_drinks", ""),
                "value": m.get("dose_mg", m.get("amount", "")),
                "unit": "mg" if m.get("dose_mg") is not None else m.get("unit", ""),
                "weight_lb": "",
                "systolic": "",
                "diastolic": "",
                "pulse": "",
                "sleep_hours": "",
                "sleep_quality": "",
                "energy": "",
                "mood": "",
                "stress": "",
                "notes": e.get("notes", ""),
            }
        )
    for v in vitals:
        rows.append(
            {
                "record_kind": "vital",
                "id": v["id"],
                "local_date": v["local_date"],
                "timestamp": v.get("recorded_at") or v["local_date"],
                "type": v["vital_type"],
                "title": "",
                "tags": "",
                "kcal": "",
                "protein_g": "",
                "fiber_g": "",
                "sodium_mg": "",
                "duration_min": "",
                "caffeine_mg": "",
                "std_drinks": "",
                "value": "",
                "unit": "",
                "weight_lb": "" if v.get("weight_lb") is None else v["weight_lb"],
                "systolic": "" if v.get("systolic") is None else v["systolic"],
                "diastolic": "" if v.get("diastolic") is None else v["diastolic"],
                "pulse": "" if v.get("pulse") is None else v["pulse"],
                "sleep_hours": "" if v.get("sleep_hours") is None else v["sleep_hours"],
                "sleep_quality": "" if v.get("sleep_quality") is None else v["sleep_quality"],
                "energy": "" if v.get("energy") is None else v["energy"],
                "mood": "" if v.get("mood") is None else v["mood"],
                "stress": "" if v.get("stress") is None else v["stress"],
                "notes": v.get("notes", ""),
            }
        )
    trackers_by_id = {t["id"]: t for t in trackers}
    for tl in tracker_logs:
        tmeta = trackers_by_id.get(tl["tracker_id"]) or {}
        rows.append(
            {
                "record_kind": "tracker_log",
                "id": tl["id"],
                "local_date": tl["local_date"],
                "timestamp": tl.get("occurred_at") or tl["local_date"],
                "type": tmeta.get("key", "tracker"),
                "title": tmeta.get("label", "Tracker"),
                "tags": "",
                "kcal": "",
                "protein_g": "",
                "fiber_g": "",
                "sodium_mg": "",
                "duration_min": "",
                "caffeine_mg": "",
                "std_drinks": "",
                "value": tl["value_num"],
                "unit": tmeta.get("unit", ""),
                "weight_lb": "",
                "systolic": "",
                "diastolic": "",
                "pulse": "",
                "sleep_hours": "",
                "sleep_quality": "",
                "energy": "",
                "mood": "",
                "stress": "",
                "notes": tl.get("note", ""),
            }
        )
    for me in med_events:
        if me.get("regimen_id") and str(me.get("schedule_slot") or "").lower() != "prn":
            continue
        rows.append(
            {
                "record_kind": "prn_med",
                "id": me["id"],
                "local_date": me["local_date"],
                "timestamp": me.get("taken_at") or me["local_date"],
                "type": "prn_med",
                "title": me.get("med_name", ""),
                "tags": "",
                "kcal": "",
                "protein_g": "",
                "fiber_g": "",
                "sodium_mg": "",
                "duration_min": "",
                "caffeine_mg": "",
                "std_drinks": "",
                "value": me.get("dose", ""),
                "unit": "",
                "weight_lb": "",
                "systolic": "",
                "diastolic": "",
                "pulse": "",
                "sleep_hours": "",
                "sleep_quality": "",
                "energy": "",
                "mood": "",
                "stress": "",
                "notes": me.get("notes", ""),
            }
        )
    rows.sort(key=lambda r: str(r["timestamp"]), reverse=True)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=csv_fields)
    writer.writeheader()
    writer.writerows(sanitize_csv_dict(r) for r in rows)
    return Response(content=buf.getvalue(), media_type="text/csv; charset=utf-8", headers=headers)


@router.delete("/api/nudges/{nudge_id}")
def delete_nudge(
    request: Request, nudge_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, bool]:
    if not get_db(request).delete_nudge_note(user["id"], nudge_id):
        raise HTTPException(status_code=404, detail="Nudge not found.")
    return {"ok": True}
