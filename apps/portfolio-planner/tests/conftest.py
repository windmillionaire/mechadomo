"""Shared test fixtures and settings factory for Portfolio Planner."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import Settings

APP_DIR = Path(__file__).resolve().parents[1]


def make_settings(
    tmp_path: Path,
    *,
    allowlist_file: Path | None = None,
    internal_context_token: str = "",
    **overrides: Any,
) -> Settings:
    data_dir = Path(overrides.pop("data_dir", tmp_path / "data"))
    cfg: dict[str, Any] = {
        "app_key": "portfolio",
        "app_name": "Portfolio Planner",
        "tagline": "Test workspace",
        "origin": "http://testserver",
        "port": 8100,
        "app_secret_key": "test-secret-key-1234567890abcdef",
        "google_oauth_client_id": "",
        "admin_emails": frozenset({"alice@example.com"}),
        "member_emails": frozenset({"bob@example.com"}),
        "allowlist_file": allowlist_file,
        "wake_origin": "https://wake.example.com",
        "base_domain": "",
        "dev_bypass_email": "alice@example.com",
        "data_dir": data_dir,
        "db_path": data_dir / "portfolio.db",
        "activity_file": tmp_path / "last-active",
        "env_prefix": "PORTFOLIO",
        "gemini_api_key": "",
        "internal_context_token": internal_context_token,
        "admin_gemini_dir": tmp_path / "gemini-admin",
        "agent_image": "study-agent:latest",
        "sandbox_network": "study_sandbox_net",
        "admin_default_model": "gemini-4-neon-high",
        "admin_default_effort": "high",
        "member_default_model": "gemini-4-neon-high",
        "member_default_effort": "high",
        "member_monthly_token_limit": 0,
        "root_dir": tmp_path,
    }
    cfg.update(overrides)
    return Settings(**cfg)


def login(client: TestClient, email: str = "alice@example.com") -> dict[str, Any]:
    resp = client.post("/api/auth/dev-login", json={"email": email})
    assert resp.status_code == 200
    return resp.json()["user"]
