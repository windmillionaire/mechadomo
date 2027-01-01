"""Monthly usage summary builder for Study Studio Settings/Usage routes."""

from __future__ import annotations

from typing import Any

from app.config import Settings
from app.db import Database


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
