"""Shared pytest fixtures and test helpers for Picks."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.config import Settings

APP_DIR = Path(__file__).resolve().parents[1]


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    defaults: dict[str, Any] = {
        "app_key": "picks",
        "app_name": "Picks",
        "tagline": "Test workspace",
        "origin": "http://127.0.0.1:8200",
        "port": 8200,
        "app_secret_key": "a" * 64,
        "google_oauth_client_id": "test-client.apps.googleusercontent.com",
        "admin_emails": frozenset({"admin@example.com"}),
        "member_emails": frozenset(),
        "allowlist_file": None,
        "wake_origin": "",
        "base_domain": "",
        "dev_bypass_email": "",
        "data_dir": tmp_path / "data",
        "db_path": tmp_path / "data" / "picks.db",
        "activity_file": tmp_path / "data" / ".last-active",
        "gemini_api_key": "",
        "tmdb_api_key": "",
        "youtube_api_key": "",
        "admin_gemini_dir": tmp_path / "empty-gemini",
    }
    defaults.update(overrides)
    return Settings(**defaults)
