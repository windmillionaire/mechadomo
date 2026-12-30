"""Admin monthly usage builder and legacy CSV export route for Study Studio."""

from __future__ import annotations

import csv
import io
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from app.config import Settings
from app.db import Database, current_month_prefix
from app.routes.deps import get_db, require_admin
from toolbox_core.csv_safe import sanitize_csv_row

router = APIRouter()

_MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


def _resolve_usage_month(month: str | None) -> str:
    if not month:
        return current_month_prefix()
    clean = month.strip()
    if not _MONTH_RE.match(clean):
        raise HTTPException(status_code=400, detail="Invalid month format. Expected YYYY-MM.")
    return clean


def build_study_usage(
    db: Database,
    cfg: Settings,
    user: dict[str, Any],
    month: str,
    *,
    is_admin: bool = False,
) -> dict[str, Any]:
    """Build standardized usage payload for ``register_settings_routes``."""
    me_raw = db.get_monthly_usage(user["id"], month)
    me_block: dict[str, Any] = {
        "total_tokens": int(me_raw.get("total_tokens") or 0),
        "cost_usd": float(me_raw.get("cost_usd") or 0.0),
        "turns": int(me_raw.get("turns") or 0),
        "input_tokens": int(me_raw.get("input_tokens") or 0),
        "output_tokens": int(me_raw.get("output_tokens") or 0),
        "cache_read_tokens": int(me_raw.get("cache_read_tokens") or 0),
    }

    app_block: dict[str, Any] | None = None
    if is_admin:
        include_admin_turns = cfg.admin_auth_mode == "api_key"
        app_raw = db.get_monthly_usage(None, month, include_admin_turns=include_admin_turns)
        users_usage = db.all_users_monthly_usage(month)
        by_user = [
            {
                "email": str(u.get("email") or ""),
                "total_tokens": int(u.get("input_tokens") or 0) + int(u.get("output_tokens") or 0),
                "cost_usd": float(u.get("estimated_cost_usd") or 0.0),
                "calls": int(u.get("turns") or 0),
            }
            for u in users_usage
        ]
        app_block = {
            "total_tokens": int(app_raw.get("total_tokens") or 0),
            "cost_usd": float(app_raw.get("cost_usd") or 0.0),
            "by_user": by_user,
        }

    return {
        "supported": True,
        "me": me_block,
        "app": app_block,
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
        writer.writerow(
            sanitize_csv_row([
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
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="study-usage-{active_month}.csv"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
