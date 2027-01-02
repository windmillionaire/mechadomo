"""Configuration loader for Memory (backed by toolbox_core.BaseToolboxSettings)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from toolbox_core.config import BaseToolboxSettings, load_base_settings_kwargs
from toolbox_core.tts import DEFAULT_TTS_MODEL

APP_KEY = "memory"
APP_NAME = "Memory"
APP_TAGLINE = "Unified spaced-repetition flashcards, decks, and quick recall"
ENV_PREFIX = "MEMORY"
DEFAULT_PORT = 8220
APP_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Settings(BaseToolboxSettings):
    tts_model: str = DEFAULT_TTS_MODEL
    fast_model: str = "gemini-helium"

    def _safe_user_slug(self, user_id: str) -> str:
        return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(user_id))[:80] or "user"

    def user_media_dir(self, user_id: str) -> Path:
        path = self.users_dir / self._safe_user_slug(user_id) / "card-media"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def user_tts_dir(self, user_id: str) -> Path:
        path = self.users_dir / self._safe_user_slug(user_id) / "tts"
        path.mkdir(parents=True, exist_ok=True)
        return path


def load_settings() -> Settings:
    base = load_base_settings_kwargs(
        APP_KEY,
        APP_NAME,
        APP_TAGLINE,
        ENV_PREFIX,
        DEFAULT_PORT,
        app_dir=APP_ROOT,
        default_db_filename="memory.db",
        ensure_data_dir=True,
    )
    return Settings(
        **base,
        tts_model=os.environ.get("MEMORY_TTS_MODEL", DEFAULT_TTS_MODEL).strip() or DEFAULT_TTS_MODEL,
        fast_model=os.environ.get("MEMORY_FAST_MODEL", "gemini-helium").strip() or "gemini-helium",
    )
