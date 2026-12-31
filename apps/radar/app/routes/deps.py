"""Shared FastAPI route dependencies and runtime helpers for Radar."""

from __future__ import annotations

import sys
from collections.abc import Mapping
from typing import Any

from fastapi import Request, Response
from toolbox_core.config import check_usage_budget
from toolbox_core.preferences import SuitePrefsDB, effective_suite_tz
from toolbox_core.sample_workspace import is_sample_user
from toolbox_core.tz import resolve_request_tz

from app.config import Settings
from app.db import RadarDB
from app.push_reminders import schedule_radar_daily_summary


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> RadarDB:
    return request.app.state.db


def get_suite_prefs_db(request: Request) -> SuitePrefsDB:
    return request.app.state.suite_prefs_db


def get_current_user(request: Request, response: Response) -> dict[str, Any]:
    return request.app.state.current_user(request, response)


def resolve_radar_tz(
    request: Request | None,
    user: Mapping[str, Any] | None = None,
    suite_prefs_db: SuitePrefsDB | None = None,
) -> str:
    """Resolve effective IANA timezone honoring pinned Tier-1 Suite timezone before request headers/cookies."""
    prefs_db = suite_prefs_db
    if prefs_db is None and request is not None:
        cand = getattr(request.app.state, "suite_prefs_db", None)
        if isinstance(cand, SuitePrefsDB):
            prefs_db = cand
    email = str((user or {}).get("email") or "").strip().lower()
    suite_tz = effective_suite_tz(prefs_db.get_prefs(email)) if (prefs_db is not None and email) else None
    return resolve_request_tz(request, suite_tz=suite_tz)


def trigger_radar_daily_summary(request: Request, user: Mapping[str, Any]) -> None:
    """Coalesce a background daily-summary sync to Cloudflare Worker KV if user has push enabled."""
    if is_sample_user(user):
        return
    push_client = getattr(request.app.state, "push_client", None)
    push_dispatcher = getattr(request.app.state, "push_dispatcher", None)
    db = getattr(request.app.state, "db", None)
    if push_client is None or push_dispatcher is None or db is None:
        return
    tz_name = resolve_radar_tz(request, user)
    schedule_radar_daily_summary(db, push_client, push_dispatcher, str(user["email"]), tz_name)


def check_radar_usage_budget(cfg: Settings, db: RadarDB, user: dict[str, Any]) -> None:
    check_usage_budget(cfg, user, db.get_monthly_usage)


def resolve_main_hook[T](name: str, default: T) -> T:
    """Resolve a module-level hook from ``app.main`` if loaded so test patches on ``app.main.<name>`` work."""
    main_mod = sys.modules.get("app.main")
    if main_mod is not None and hasattr(main_mod, name):
        return getattr(main_mod, name)
    return default
