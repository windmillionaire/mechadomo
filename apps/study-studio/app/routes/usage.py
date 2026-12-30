"""Admin monthly usage summary and CSV export routes for Study Studio."""

from __future__ import annotations

import csv
import io
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app.db import current_month_prefix
from app.routes.deps import get_db, get_settings, require_admin

router = APIRouter()

_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")


def _resolve_usage_month(month: str | None) -> str:
    if not month:
        return current_month_prefix()
    clean = month.strip()
    if not _MONTH_RE.match(clean):
        raise HTTPException(status_code=400, detail="Invalid month format. Expected YYYY-MM.")
    return clean


@router.get("/api/usage/summary")
@router.get("/api/admin/usage")
def admin_usage(
    request: Request,
    month: str | None = Query(default=None),
    _admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    active_month = _resolve_usage_month(month)
    return {
        "month": active_month,
        "available_months": db.list_usage_months(),
        "users": db.all_users_monthly_usage(active_month),
        "app_api_usage": db.app_monthly_api_usage(
            active_month,
            include_admin_turns=(cfg.admin_auth_mode == "api_key"),
        ),
        "limits": cfg.effective_limits(),
        "model_defaults": {
            k: v for k, v in cfg.effective_model_defaults().items() if not k.startswith("_")
        },
    }


@router.get("/api/usage/export")
def admin_usage_export(
    request: Request,
    month: str | None = Query(default=None),
    _admin: dict[str, Any] = Depends(require_admin),
) -> Response:
    db = get_db(request)
    active_month = _resolve_usage_month(month)
    users_usage = db.all_users_monthly_usage(active_month)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "month",
        "email",
        "name",
        "role",
        "turns",
        "input_tokens",
        "output_tokens",
        "thinking_tokens",
        "cache_read_tokens",
        "estimated_cost_usd",
    ])
    for u in users_usage:
        writer.writerow([
            active_month,
            u["email"],
            u["name"],
            u["role"],
            u["turns"],
            u["input_tokens"],
            u["output_tokens"],
            u["thinking_tokens"],
            u["cache_read_tokens"],
            f"{float(u.get('estimated_cost_usd') or 0.0):.2f}",
        ])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="study-usage-{active_month}.csv"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
