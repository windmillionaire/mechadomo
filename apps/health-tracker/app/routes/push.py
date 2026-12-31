"""Web Push notification settings, subscriptions, and test dispatch routes backed by ``toolbox_core.push``."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Request

from app.push_client import HEALTH_PUSH_SLOTS, build_health_reminder_rules
from app.routes.deps import (
    compute_live_evening_rundown,
    fire_push_daily_summary,
    get_current_user,
    get_db,
    get_push,
    user_tz,
)
from toolbox_core.push import register_push_routes


def register_health_push_routes(app: FastAPI) -> Callable[..., dict[str, Any]]:
    """Mount Health Tracker's ``/api/push/*`` routes preserving ``user_id`` KV keys & flat JSON shape."""
    cfg = app.state.settings
    db = app.state.db
    push = app.state.push_client
    suite_prefs_db = getattr(app.state, "suite_prefs_db", None)

    def _resolve_tz(request: Request, user: dict[str, Any]) -> str:
        return user_tz(request, get_db(request), user["id"], user=user)

    def _on_after_sync(user: dict[str, Any], tz: str, request: Request) -> None:
        fire_push_daily_summary(get_db(request), get_push(request), user["id"], tz)

    def _build_test_payload(user: dict[str, Any], tz: str, request: Request) -> dict[str, str]:
        _, rundown = compute_live_evening_rundown(get_db(request), user["id"], tz)
        return {
            "title": "Evening Health Check-In",
            "body": rundown,
            "url": "/#tab=today&checkin=1",
            "icon": "/_toolbox/ui/push-icons/health-evening.png",
        }

    return register_push_routes(
        app,
        settings=cfg,
        get_current_user=get_current_user,
        push_client=push,
        store=db,
        slots=HEALTH_PUSH_SLOTS,
        resolve_tz=_resolve_tz,
        build_rules=lambda prefs, _user, suite_prefs: build_health_reminder_rules(
            prefs, suite_prefs=suite_prefs
        ),
        on_after_sync=_on_after_sync,
        build_test_payload=_build_test_payload,
        user_key_fn=lambda u: str(u["id"]),
        suite_prefs_db=suite_prefs_db,
    )


__all__ = ["register_health_push_routes"]
