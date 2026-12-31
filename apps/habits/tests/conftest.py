from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import (
    APP_KEY,
    APP_NAME,
    APP_TAGLINE,
    DEFAULT_PORT,
    ENV_PREFIX,
    SESSION_COOKIE,
    Settings,
    make_session_signer,
)
from app.db import FocusDB


class FakeCoachRunner:
    def __init__(self, reply_text: str) -> None:
        self.reply_text = reply_text
        self.calls: list[dict[str, Any]] = []

    def auth_mode_for_role(self, user_role: str) -> str:
        return "subscription" if user_role == "admin" else "api_key"

    async def cancel(self, scope_key: str) -> bool:
        return True

    async def run_turn(
        self,
        *,
        scope_key: str,
        turn_id: str,
        user_id: str,
        user_role: str,
        workspace_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
        active_tab: str = "",
    ) -> AsyncIterator[dict[str, Any]]:
        self.calls.append(
            {
                "user_id": user_id,
                "workspace_exists": (workspace_dir / "habits_snapshot.json").is_file(),
                "prompt": prompt,
                "active_tab": active_tab,
            }
        )
        yield {"type": "delta", "content": self.reply_text[:40]}
        yield {
            "type": "done",
            "content": self.reply_text,
            "conversation_id": "conv_fake_123",
            "usage": {"input_tokens": 120, "output_tokens": 80, "cached_tokens": 0},
            "steps": [],
            "model": model or "fake-model",
            "auth_mode": self.auth_mode_for_role(user_role),
            "duration_seconds": 0.42,
        }


def make_settings(tmp_path: Path, allowlist_file: Path | None = None) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        app_key=APP_KEY,
        app_name=APP_NAME,
        tagline=APP_TAGLINE,
        origin="http://127.0.0.1:8130",
        port=DEFAULT_PORT,
        app_secret_key="test-secret-key-at-least-32-chars-long",
        google_oauth_client_id="fake-client-id",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"son@example.com"}),
        allowlist_file=allowlist_file,
        wake_origin="https://wake.example.com",
        base_domain="",
        dev_bypass_email="admin@example.com",
        data_dir=data_dir,
        db_path=data_dir / "habits.db",
        activity_file=tmp_path / "last-active",
        env_prefix=ENV_PREFIX,
        gemini_api_key="fake-api-key",
        member_default_model="auto",
        member_default_effort="high",
        admin_default_model="auto",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "admin-gemini",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        root_dir=tmp_path,
    )


def login_as(client: TestClient, settings: Settings, email: str) -> None:
    resp = client.post("/api/auth/dev-login")
    assert resp.status_code == 200


def make_user_client(
    app: Any,
    cfg: Settings,
    *,
    email: str,
    name: str,
    role: str = "member",
) -> tuple[TestClient, dict[str, Any]]:
    db = FocusDB(cfg.db_path)
    user = db.upsert_user(email=email, name=name, picture="", role=role)
    signer = make_session_signer(cfg.app_secret_key)
    client = TestClient(app)
    client.cookies.set(SESSION_COOKIE, signer.sign_session(user["id"], user["email"], role))
    return client, user
