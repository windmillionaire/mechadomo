"""Configuration loader for Picks (backed by toolbox_core)."""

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

APP_KEY = "picks"
APP_NAME = "Picks"
APP_TAGLINE = (
    "Interactive book & movie suggestions tuned to your library, "
    "with verified covers, trailers, and shelf sync"
)
ENV_PREFIX = "PICKS"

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
    tmdb_api_key: str = ""
    youtube_api_key: str = ""
    fast_model: str = "gemini-helium"
    deep_model: str = "gemini-helium"

    @property
    def tmdb_configured(self) -> bool:
        return bool(self.tmdb_api_key.strip())


def load_settings(app_dir: Path | None = None) -> Settings:
    base_dir = (app_dir or Path(__file__).resolve().parents[1]).resolve()
    base_kwargs = load_base_settings_kwargs(
        APP_KEY,
        APP_NAME,
        APP_TAGLINE,
        ENV_PREFIX,
        8200,
        app_dir=base_dir,
        default_admin_auth_mode="antigravity",
        default_db_filename=f"{APP_KEY}.db",
        ensure_data_dir=True,
    )
    if base_kwargs.get("admin_gemini_dir") is None:
        base_kwargs["admin_gemini_dir"] = Path.home() / ".gemini"

    return Settings(
        **base_kwargs,
        tmdb_api_key=os.environ.get("TMDB_API_KEY", "").strip(),
        youtube_api_key=os.environ.get("YOUTUBE_API_KEY", "").strip(),
        fast_model=os.environ.get("PICKS_FAST_MODEL", "gemini-helium").strip() or "gemini-helium",
        deep_model=os.environ.get("PICKS_DEEP_MODEL", "gemini-helium").strip() or "gemini-helium",
    )
