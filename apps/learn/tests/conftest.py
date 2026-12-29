"""Shared test fixtures and static-bundle helpers for Learn."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import APP_KEY, APP_NAME, APP_TAGLINE, ENV_PREFIX, Settings
from app.main import create_learn_app

APP_DIR = Path(__file__).resolve().parents[1]
STATIC_DIR = APP_DIR / "app" / "static"


def make_settings(
    tmp_path: Path,
    *,
    youtube_api_key: str = "",
    wake_origin: str = "",
    google_oauth_client_id: str = "",
    app_secret_key: str = "0" * 64,
    allowlist_file: Path | None = None,
    base_domain: str = "",
    member_emails: frozenset[str] | None = None,
    admin_auth_mode: str = "antigravity",
    gemini_api_key: str = "",
    origin: str = "http://127.0.0.1:8190",
) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        app_key=APP_KEY,
        app_name=APP_NAME,
        tagline=APP_TAGLINE,
        origin=origin,
        port=8190,
        app_secret_key=app_secret_key,
        google_oauth_client_id=google_oauth_client_id,
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"member@example.com"}) if member_emails is None else member_emails,
        allowlist_file=allowlist_file,
        wake_origin=wake_origin,
        base_domain=base_domain,
        dev_bypass_email="admin@example.com",
        data_dir=data_dir,
        db_path=data_dir / "learn.db",
        activity_file=tmp_path / "last-active",
        env_prefix=ENV_PREFIX,
        gemini_api_key=gemini_api_key,
        admin_gemini_dir=tmp_path / "admin-gemini",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        admin_auth_mode=admin_auth_mode,
        admin_default_model="auto",
        admin_default_effort="high",
        member_default_model="auto",
        member_default_effort="high",
        member_monthly_token_limit=0,
        root_dir=tmp_path,
        artifact_origin="http://127.0.0.1:8191",
        artifact_port=8191,
        youtube_api_key=youtube_api_key,
        fast_model="gemini-helium",
        lesson_model="gemini-helium",
        image_model="gemini-nano-banana-3",
    )


def authed_client(tmp_path: Path, *, youtube_api_key: str = "") -> tuple[TestClient, Settings]:
    settings = make_settings(tmp_path, youtube_api_key=youtube_api_key)
    app = create_learn_app(settings)
    client = TestClient(app, base_url="http://127.0.0.1:8190")
    resp = client.post("/api/auth/dev")
    assert resp.status_code == 200
    return client, settings


def read_all_static_js(static_dir: Path = STATIC_DIR) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(static_dir.rglob("*.js")))
