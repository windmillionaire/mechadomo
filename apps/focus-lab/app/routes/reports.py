from __future__ import annotations

import csv
import io
import json
from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app.analytics import build_analytics_bundle, build_prescriber_summary_markdown
from app.db import utc_now_iso
from app.routes.deps import get_current_user, get_runtime, user_tz, validate_date
from toolbox_core.csv_safe import sanitize_csv_row
from toolbox_core.tz import today_iso_in_tz

router = APIRouter()


@router.get("/api/summary/prescriber")
def get_prescriber_summary(
    request: Request,
    today: str = Query(default=""),
    window_days: int = Query(default=30, ge=7, le=90),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    rt = get_runtime(request)
    uid = user["id"]
    profile = rt.db.get_profile(uid)
    tz = user_tz(rt, request, uid, profile, user=user)
    today_str = validate_date(today, fallback=today_iso_in_tz(tz))
    since = (date.fromisoformat(today_str) - timedelta(days=max(60, window_days + 14))).isoformat()
    since_win = (date.fromisoformat(today_str) - timedelta(days=max(6, window_days - 1))).isoformat()
    daily_logs = rt.db.list_daily_logs(uid, since_date=since, limit=150)
    pulses = rt.db.list_pulses(uid, since_date=since, limit=1200)
    experiments = rt.db.list_experiments(uid)
    checkins = rt.db.list_experiment_checkins(uid, since_date=since)
    facet_config = rt.db.get_facet_config(uid)
    user_tags = rt.db.list_user_tags(uid)
    medications = rt.db.list_medications(uid)
    medication_changes = rt.db.list_medication_changes(uid)
    analytics = build_analytics_bundle(
        daily_logs=daily_logs,
        pulses=pulses,
        experiments=experiments,
        checkins=checkins,
        today_str=today_str,
        window_days=window_days,
        user_tags=user_tags,
        medications=medications,
        medication_changes=medication_changes,
        facet_config=facet_config,
        tz_name=tz,
    )
    markdown = build_prescriber_summary_markdown(
        profile=profile,
        analytics=analytics,
        daily_logs=daily_logs,
        pulses=pulses,
        medications=medications,
        medication_changes=medication_changes,
        facet_config=facet_config,
    )
    recent_notes: list[dict[str, Any]] = []
    for p in pulses:
        if str(p.get("local_date") or "")[:10] < since_win:
            continue
        note_txt = str(p.get("note") or "").strip()
        act_txt = str(p.get("activity") or "").strip()
        if note_txt or act_txt:
            recent_notes.append(
                {
                    "local_date": str(p.get("local_date") or "")[:10],
                    "time_label": str(p.get("time_label") or ""),
                    "activity": act_txt,
                    "note": note_txt,
                }
            )
            if len(recent_notes) >= 12:
                break
    if len(recent_notes) < 12:
        for d in daily_logs:
            if str(d.get("local_date") or "")[:10] < since_win:
                continue
            note_txt = str(d.get("note") or "").strip()
            if note_txt:
                recent_notes.append(
                    {
                        "local_date": str(d.get("local_date") or "")[:10],
                        "time_label": "",
                        "activity": "",
                        "note": note_txt,
                    }
                )
                if len(recent_notes) >= 12:
                    break
    return {
        "today": today_str,
        "window_days": window_days,
        "markdown": markdown,
        "mood_watch": analytics["mood_watch"],
        "analytics": analytics,
        "medications": medications,
        "medication_changes": medication_changes,
        "facet_config": facet_config,
        "profile": {
            "timezone": profile.get("timezone", ""),
            "effective_timezone": tz,
            "med_name": profile.get("med_name", ""),
            "med_typical_dose": profile.get("med_typical_dose", ""),
            "notes": profile.get("notes", ""),
        },
        "recent_notes": recent_notes,
    }


@router.get("/api/export")
def export_user_data(
    request: Request,
    format: str = Query(default="json"),
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    rt = get_runtime(request)
    uid = user["id"]
    fmt = (format or "json").strip().lower()
    if fmt not in {"json", "csv"}:
        raise HTTPException(status_code=400, detail="Unsupported export format. Use 'json' or 'csv'.")

    tz = user_tz(rt, request, uid, user=user)
    today_local = today_iso_in_tz(tz)
    pulses = rt.db.list_pulses(uid, limit=10000)

    if fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "id",
                "local_date",
                "occurred_at",
                "time_label",
                "tz",
                "focus",
                "mood",
                "energy",
                "med_event",
                "med_name",
                "med_events",
                "tags",
                "activity",
                "note",
            ]
        )
        for p in pulses:
            med_events_csv = "; ".join(
                f"{e['med_name']}:{e['event']}" if e.get("med_name") else str(e.get("event") or "")
                for e in (p.get("med_events") or [])
                if isinstance(e, dict) and e.get("event")
            )
            writer.writerow(
                sanitize_csv_row(
                    [
                        p.get("id", ""),
                        p.get("local_date", ""),
                        p.get("occurred_at", ""),
                        p.get("time_label", ""),
                        p.get("tz", ""),
                        "" if p.get("focus") is None else p["focus"],
                        "" if p.get("mood") is None else p["mood"],
                        "" if p.get("energy") is None else p["energy"],
                        p.get("med_event", ""),
                        p.get("med_name", ""),
                        med_events_csv,
                        ",".join(p.get("tags") or []),
                        p.get("activity", ""),
                        p.get("note", ""),
                    ]
                )
            )
        return Response(
            content=buf.getvalue().encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="focus-export-{today_local}.csv"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    profile = rt.db.get_profile(uid)
    payload = {
        "schema_version": 1,
        "app": "focus",
        "exported_at": utc_now_iso(),
        "user": {"id": uid, "email": user["email"]},
        "data": {
            "profile": {
                "timezone": profile.get("timezone", ""),
                "effective_timezone": tz,
                "med_name": profile.get("med_name", ""),
                "med_typical_dose": profile.get("med_typical_dose", ""),
                "notes": profile.get("notes", ""),
            },
            "facet_config": rt.db.get_facet_config(uid),
            "medications": rt.db.list_medications(uid),
            "medication_changes": rt.db.list_medication_changes(uid, limit=1000),
            "tags": rt.db.list_user_tags(uid, include_inactive=True),
            "dismissed_tag_suggestions": sorted(rt.db.list_dismissed_tag_suggestions(uid)),
            "capture_stamps": rt.db.list_capture_stamps(uid, limit=50),
            "reminders": rt.db.list_reminders(uid),
            "pulses": pulses,
            "daily_logs": rt.db.list_daily_logs(uid, limit=10000),
            "experiments": rt.db.list_experiments(uid),
            "experiment_checkins": rt.db.list_experiment_checkins(uid),
            "custom_ideas": rt.db.list_custom_ideas(uid, include_archived=True),
        },
    }
    return Response(
        content=json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="focus-export-{today_local}.json"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
