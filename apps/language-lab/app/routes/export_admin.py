"""JSON/CSV data export and standardized monthly usage builder."""

from __future__ import annotations

import csv
import io
import json
from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response

from app.db import Database
from app.routes.deps import (
    AppRuntime,
    get_current_user,
    get_runtime,
    resolve_user_profile,
    resolve_user_tz,
)
from toolbox_core.csv_safe import sanitize_csv_row
from toolbox_core.tz import today_iso_in_tz

router = APIRouter()


def build_language_usage(
    db: Database,
    user: dict[str, Any],
    month: str,
    *,
    is_admin: bool = False,
) -> dict[str, Any]:
    """Build standardized usage payload for ``register_settings_routes``."""
    me_raw = db.get_monthly_usage(user_id=user["id"], month_key=month)
    me_block: dict[str, Any] = {
        "total_tokens": int(me_raw.get("total_tokens") or 0),
        "cost_usd": float(me_raw.get("cost_usd") or 0.0),
        "calls": int(me_raw.get("calls") or 0),
    }
    app_block: dict[str, Any] | None = None
    if is_admin:
        app_raw = db.get_monthly_usage(month_key=month)
        app_block = {
            "total_tokens": int(app_raw.get("total_tokens") or 0),
            "cost_usd": float(app_raw.get("cost_usd") or 0.0),
            "by_user": db.get_monthly_usage_by_user(month),
        }
    return {
        "supported": True,
        "me": me_block,
        "app": app_block,
    }


@router.get("/api/export")
def export_data(
    request: Request,
    format: str = Query(default="json"),
    profile_id: str = Query(default=""),
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    prof = resolve_user_profile(rt, user["id"], profile_id)
    today_local = today_iso_in_tz(resolve_user_tz(request, rt, user))
    data = rt.db.export_user_data(user["id"], prof["id"])
    if format.lower() == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            ["deck", "card_type", "front", "back", "example", "notes", "voice_dialect", "state", "reps", "due_at"]
        )
        for c in data["cards"]:
            writer.writerow(
                sanitize_csv_row(
                    [
                        c["deck"],
                        c["card_type"],
                        c["front"],
                        c["back"],
                        c["example"],
                        c["notes"],
                        c["voice_dialect"],
                        c["state"],
                        c["reps"],
                        c["due_at"],
                    ]
                )
            )
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="language-lab-cards-{today_local}.csv"',
                "Cache-Control": "no-store",
            },
        )
    return Response(
        content=json.dumps(data, indent=2, ensure_ascii=False),
        media_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="language-lab-export-{today_local}.json"',
            "Cache-Control": "no-store",
        },
    )
