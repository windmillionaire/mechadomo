"""Usage builder and JSON export routes for Learn."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app.db import Database
from app.routes.deps import get_db, get_suite_prefs_db, require_user
from toolbox_core.preferences import effective_suite_tz
from toolbox_core.tz import resolve_request_tz, today_iso_in_tz

router = APIRouter()


def build_learn_usage(
    db: Database,
    user: dict[str, Any],
    month: str,
    *,
    is_admin: bool = False,
) -> dict[str, Any]:
    """Build standardized usage payload for ``register_settings_routes``."""
    me_raw = db.get_monthly_usage(user["id"], month_key=month)
    me_block: dict[str, Any] = {
        "total_tokens": int(me_raw.get("total_tokens") or 0),
        "cost_usd": float(me_raw.get("cost_usd") or 0.0),
        "calls": int(me_raw.get("calls") or 0),
    }
    app_block: dict[str, Any] | None = None
    if is_admin:
        app_raw = db.get_monthly_usage(None, month_key=month)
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
def api_export(request: Request, user: dict[str, Any] = Depends(require_user)) -> JSONResponse:
    db = get_db(request)
    suite_tz = effective_suite_tz(get_suite_prefs_db(request).get_prefs(user["email"]))
    today = today_iso_in_tz(resolve_request_tz(request, suite_tz=suite_tz))
    data = db.export_user_data(user["id"])
    return JSONResponse(
        content=data,
        headers={
            "Content-Disposition": f'attachment; filename="learn-export-{today}.json"',
            "Cache-Control": "no-store",
        },
    )
