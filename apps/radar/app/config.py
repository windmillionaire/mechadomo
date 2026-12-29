"""Configuration loader for Radar (backed by toolbox_core)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from toolbox_core.config import (
    BaseToolboxSettings,
    build_suite_switcher_payload,
    load_base_settings_kwargs,
    touch_activity,
)

APP_KEY = "radar"
APP_NAME = "Radar"
APP_TAGLINE = (
    "Personal places & events radar with neighborhood lookup, Leaflet maps, "
    "Google Places verification, and AI Scout discovery"
)
ENV_PREFIX = "RADAR"

__all__ = [
    "APP_KEY",
    "APP_NAME",
    "APP_TAGLINE",
    "ENV_PREFIX",
    "Settings",
    "build_suite_switcher_payload",
    "load_settings",
    "touch_activity",
]


@dataclass(frozen=True)
class Settings(BaseToolboxSettings):
    google_places_api_key: str = ""
    fast_model: str = "gemini-helium"
    deep_model: str = "gemini-helium"

    @property
    def google_places_configured(self) -> bool:
        return bool(self.google_places_api_key.strip())


def load_settings(app_dir: Path | None = None) -> Settings:
    base_dir = (app_dir or Path(__file__).resolve().parents[1]).resolve()
    base_kwargs = load_base_settings_kwargs(
        APP_KEY,
        APP_NAME,
        APP_TAGLINE,
        ENV_PREFIX,
        8210,
        app_dir=base_dir,
        default_admin_auth_mode="antigravity",
        default_db_filename=f"{APP_KEY}.db",
        ensure_data_dir=True,
    )
    if base_kwargs.get("admin_gemini_dir") is None:
        base_kwargs["admin_gemini_dir"] = Path.home() / ".gemini"

    return Settings(
        **base_kwargs,
        google_places_api_key=os.environ.get("GOOGLE_PLACES_API_KEY", "").strip(),
        fast_model=os.environ.get("RADAR_FAST_MODEL", "gemini-helium").strip() or "gemini-helium",
        deep_model=os.environ.get("RADAR_DEEP_MODEL", "gemini-helium").strip() or "gemini-helium",
    )
