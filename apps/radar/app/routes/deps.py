"""Shared FastAPI route dependencies and runtime helpers for Radar."""

from __future__ import annotations

import sys
from typing import Any

from fastapi import Request, Response
from toolbox_core.config import check_usage_budget

from app.config import Settings
from app.db import RadarDB


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> RadarDB:
    return request.app.state.db


def get_current_user(request: Request, response: Response) -> dict[str, Any]:
    return request.app.state.current_user(request, response)


def check_radar_usage_budget(cfg: Settings, db: RadarDB, user: dict[str, Any]) -> None:
    check_usage_budget(cfg, user, db.get_monthly_usage)


def resolve_main_hook[T](name: str, default: T) -> T:
    """Resolve a module-level hook from ``app.main`` if loaded so test patches on ``app.main.<name>`` work."""
    main_mod = sys.modules.get("app.main")
    if main_mod is not None and hasattr(main_mod, name):
        return getattr(main_mod, name)
    return default
