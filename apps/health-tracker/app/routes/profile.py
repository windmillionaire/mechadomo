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
from app.analytics.series import METRIC_META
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
    ("energy", 0),
    ("mood", 0),
    ("stress", 0),
    ("active_min", 0),
    ("symptom_count", 0),
)


@router.get("/internal/context")
def internal_health_context(
    request: Request,
    email: str = Query(..., min_length=3, max_length=254),
    days: int = Query(default=90, ge=7, le=365),
) -> JSONResponse:
    """Read-only localhost bridge exposing active meds and daily telemetry metrics."""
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
                data={"med_regimen": [], "daily_metrics": [], "available_metrics": []},
            ),
            headers={"Cache-Control": "no-store"},
        )

    uid = user["id"]
    prof = get_effective_profile(request, db, uid, user=user)
    tz = user_tz(request, db, uid, prof, user=user)
    end_dt = today_in_tz(tz)

    active_meds = [
        {
            "name": str(m.get("name") or "").strip(),
            "kind": str(m.get("kind") or "medication").strip(),
            "dose": str(m.get("dose") or "").strip(),
            "schedule_slot": str(m.get("schedule_slot") or "morning").strip(),
            "notes": str(m.get("notes") or "").strip(),
            "intended_effect": str(m.get("intended_effect") or "").strip(),
        }
        for m in db.list_meds(uid)
        if m.get("active") and str(m.get("name") or "").strip()
    ]

    entries = db.list_entries(uid, limit=2500)
    vitals = db.list_vitals(uid, limit=2500)
    med_events = db.list_med_events(uid, limit=2500)
    series = build_daily_series(entries, vitals, med_events, days=days, end_date=end_dt)

    metric_counts: dict[str, int] = {k: 0 for k, _ in _BRIDGE_EXPORT_METRICS}
    daily_metrics: list[dict[str, Any]] = []
    for row in series:
        item: dict[str, Any] = {"date": row["date"]}
        has_metric = False
        for key, _lag in _BRIDGE_EXPORT_METRICS:
            val = row.get(key)
            if val is not None and not (key in {"active_min", "symptom_count"} and val == 0 and not row.get("has_any_log")):
                item[key] = val
                metric_counts[key] += 1
                has_metric = True
        if has_metric or row.get("has_any_log"):
            item["late_caffeine_13"] = bool(row.get("late_caffeine_13"))
            item["had_alcohol"] = bool(row.get("had_alcohol"))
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
                "sample_days": metric_counts[key],
            }
        )

    highlights: list[str] = []
    if active_meds:
        highlights.append(f"{len(active_meds)} active medication/supplement regimen item(s)")
    if daily_metrics:
        highlights.append(f"{len(daily_metrics)} day(s) of daily health metrics ({days}d window)")

    return JSONResponse(
        content=build_context_envelope(
            "health",
            found=True,
            data={
                "med_regimen": active_meds,
                "daily_metrics": daily_metrics,
                "available_metrics": available_metrics,
                "today": end_dt.isoformat(),
                "window_days": days,
            },
            highlights=highlights,
        ),
        headers={"Cache-Control": "no-store"},
    )


@router.get("/api/profile")
def get_profile(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    db = get_db(request)
    prof = get_effective_profile(request, db, user["id"], user=user)
    return {**prof, "effective_timezone": user_tz(request, db, user["id"], prof, user=user)}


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
    now_local = now_in_tz(tz)
    ref_today = now_local.date()
    checkin_thread = db.get_checkin_thread(uid, ref_today.isoformat())
    checkin_msg_cnt = len(db.list_messages(uid, checkin_thread["id"])) if checkin_thread else 0
    dash = compute_dashboard(
        profile=profile,
        entries=entries,
        vitals=vitals,
        meds=meds,
        med_events=med_events,
        labs=labs,
        interventions=interventions,
        checkins=checkins,
        days=days,
        today=ref_today,
        local_hour=now_local.hour,
        checkin_thread=checkin_thread,
        checkin_thread_msg_count=checkin_msg_cnt,
    )
    dash["profile"] = {**profile, "effective_timezone": tz}
    dash["effective_timezone"] = tz
    dash["protocols"] = db.list_protocols(uid)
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
                "med_events": db.list_med_events(uid, limit=2000),
                "labs": db.list_labs(uid, limit=1000),
                "interventions": db.list_interventions(uid),
                "intervention_checkins": db.list_intervention_checkins(uid),
                "protocols": db.list_protocols(uid),
                "weekly_reviews": db.list_weekly_reviews(uid, limit=100),
            },
        }
        return JSONResponse(content=payload, headers=headers)

    # Tabular CSV combining user entries & vitals (newest first)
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
