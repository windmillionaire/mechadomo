from __future__ import annotations

import csv
import io
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app.db import utc_now_iso
from app.routes.deps import get_current_user, get_runtime, user_tz
from toolbox_core.csv_safe import sanitize_csv_row
from toolbox_core.tz import today_iso_in_tz

router = APIRouter()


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
    metric_values = rt.db.list_metric_values(uid, limit=10000)

    if fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "kind",
                "id",
                "local_date",
                "occurred_at",
                "time_label",
                "metric_key",
                "value_num",
                "source",
                "focus",
                "mood",
                "energy",
                "tags",
                "note",
            ]
        )
        for p in pulses:
            writer.writerow(
                sanitize_csv_row(
                    [
                        "pulse",
                        p.get("id", ""),
                        p.get("local_date", ""),
                        p.get("occurred_at", ""),
                        p.get("time_label", ""),
                        "",
                        "",
                        "manual",
                        "" if p.get("focus") is None else p["focus"],
                        "" if p.get("mood") is None else p["mood"],
                        "" if p.get("energy") is None else p["energy"],
                        ",".join(p.get("tags") or []),
                        p.get("note", ""),
                    ]
                )
            )
        for mv in metric_values:
            writer.writerow(
                sanitize_csv_row(
                    [
                        "metric",
                        mv.get("id", ""),
                        mv.get("local_date", ""),
                        mv.get("occurred_at", ""),
                        "",
                        mv.get("metric_key", ""),
                        mv.get("value_num", ""),
                        mv.get("source", "manual"),
                        "",
                        "",
                        "",
                        "",
                        mv.get("note", ""),
                    ]
                )
            )
        return Response(
            content=buf.getvalue().encode("utf-8"),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="habits-export-{today_local}.csv"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    profile = rt.db.get_profile(uid)
    gm = rt.db.get_goal_and_metrics(uid)
    payload = {
        "schema_version": 2,
        "app": "habits",
        "exported_at": utc_now_iso(),
        "user": {"id": uid, "email": user["email"]},
        "data": {
            "goal_preset": gm["goal_preset"],
            "goal_statement": gm["goal_statement"],
            "metrics_config": gm["metrics"],
            "facet_config": rt.db.get_facet_config(uid),
            "profile": {
                "timezone": profile.get("timezone", ""),
                "effective_timezone": tz,
                "notes": profile.get("notes", ""),
            },
            "tags": rt.db.list_user_tags(uid, include_inactive=True),
            "reminders": rt.db.list_reminders(uid),
            "metric_values": metric_values,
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
            "Content-Disposition": f'attachment; filename="habits-export-{today_local}.json"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
