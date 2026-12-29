"""Shared test fixtures, settings factory, and static-bundle helpers for Giving Planner."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from app.config import APP_KEY, APP_NAME, APP_TAGLINE, ENV_PREFIX, Settings

APP_DIR = Path(__file__).resolve().parents[1]
STATIC_DIR = APP_DIR / "app" / "static"


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    data_dir = Path(overrides.pop("data_dir", tmp_path / "data"))
    data_dir.mkdir(parents=True, exist_ok=True)
    origin = overrides.pop("origin", overrides.pop("giving_origin", "http://127.0.0.1:8150"))
    activity_file = Path(
        overrides.pop("activity_file", overrides.pop("activity_touch_path", tmp_path / "run" / "last-active"))
    )
    defaults: dict[str, Any] = {
        "app_key": APP_KEY,
        "app_name": APP_NAME,
        "tagline": APP_TAGLINE,
        "env_prefix": ENV_PREFIX,
        "origin": origin,
        "port": 8150,
        "app_secret_key": "test-secret-key-giving-0123456789abcdef",
        "google_oauth_client_id": "",
        "admin_emails": frozenset({"alice@example.com"}),
        "member_emails": frozenset(),
        "allowlist_file": None,
        "wake_origin": "https://wake.example.com",
        "base_domain": "",
        "dev_bypass_email": "alice@example.com",
        "data_dir": data_dir,
        "db_path": data_dir / "giving.db",
        "activity_file": activity_file,
        "gemini_api_key": "",
        "member_default_model": "gemini-helium-high",
        "member_default_effort": "high",
        "admin_default_model": "gemini-4-neon-medium",
        "admin_default_effort": "medium",
        "member_monthly_token_limit": 0,
        "admin_gemini_dir": tmp_path / "gemini-admin",
        "agent_image": "study-agent:latest",
        "sandbox_network": "study_sandbox_net",
        "admin_auth_mode": "api_key",
        "root_dir": tmp_path,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def read_all_static_js(static_dir: Path = STATIC_DIR) -> str:
    """Return combined source of app.js, charts.js, and all split modules under static/js/."""
    parts: list[str] = []
    for path in sorted(static_dir.rglob("*.js")):
        parts.append(path.read_text(encoding="utf-8"))
    return "\n".join(parts)
