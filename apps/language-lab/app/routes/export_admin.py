"""JSON/CSV data export and admin monthly usage routes."""

from __future__ import annotations

import csv
import io
import json
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app.db import current_month_prefix
from app.routes.deps import AppRuntime, get_current_user, get_runtime
from toolbox_core.tz import resolve_request_tz, today_iso_in_tz

router = APIRouter()

_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")


@router.get("/api/export")
def export_data(
    request: Request,
    format: str = Query(default="json"),
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    prof = rt.db.get_active_profile(user["id"])
    today_local = today_iso_in_tz(resolve_request_tz(request))
    data = rt.db.export_user_data(user["id"], prof["id"])
    if format.lower() == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            ["deck", "card_type", "front", "back", "example", "notes", "voice_dialect", "state", "reps", "due_at"]
        )
        for c in data["cards"]:
            writer.writerow(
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
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="language-lab-cards-{today_local}.csv"'},
        )
    return Response(
        content=json.dumps(data, indent=2, ensure_ascii=False),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="language-lab-export-{today_local}.json"'},
    )


@router.get("/api/admin/usage")
def admin_usage(
    month: str = Query(default=""),
    rt: AppRuntime = Depends(get_runtime),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access required.")
    mk = month.strip() if _MONTH_RE.match(month.strip()) else current_month_prefix()
    return rt.db.get_monthly_usage(month_key=mk)
