"""Shared test fixtures, fakes, and static-bundle helpers for Health Tracker."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import APP_KEY, APP_NAME, APP_TAGLINE, ENV_PREFIX, Settings

APP_DIR = Path(__file__).resolve().parents[1]
STATIC_DIR = APP_DIR / "app" / "static"


class FakeRunner:
    def __init__(self, *, parse_response: dict[str, Any] | None = None, advisor_text: str = "") -> None:
        self.parse_response = parse_response
        self.advisor_text = advisor_text
        self.parse_calls: list[dict[str, Any]] = []
        self.turn_calls: list[dict[str, Any]] = []

    def auth_mode_for_role(self, user_role: str) -> str:
        return "subscription" if user_role == "admin" else "api_key"

    async def cancel(self, scope_key: str) -> bool:
        return True

    async def run_omni_parse(self, **kwargs: Any) -> dict[str, Any]:
        self.parse_calls.append(kwargs)
        if self.parse_response is None:
            return {"ok": False, "error": "fake disabled", "usage": {}}
        return {
            "ok": True,
            "parsed": self.parse_response,
            "usage": {"input_tokens": 120, "output_tokens": 80, "cached_tokens": 0},
            "model": "gemini-helium-low",
            "auth_mode": "subscription",
        }

    async def run_turn(self, **kwargs: Any):
        self.turn_calls.append(kwargs)
        yield {
            "type": "step",
            "step": {
                "index": 1,
                "tool": "run_command",
                "detail": "python stats",
                "duration": 0.4,
                "state": "DONE",
            },
        }
        yield {"type": "delta", "content": self.advisor_text}
        yield {
            "type": "done",
            "content": self.advisor_text,
            "conversation_id": "conv_fake_1",
            "usage": {"input_tokens": 500, "output_tokens": 200, "cached_tokens": 0},
            "steps": [
                {
                    "index": 1,
                    "tool": "run_command",
                    "detail": "python stats",
                    "duration": 0.4,
                    "state": "DONE",
                }
            ],
            "model": "gemini-4-neon-medium",
            "auth_mode": "subscription",
            "duration_seconds": 1.2,
        }


class FakePushClient:
    def __init__(self, *, configured: bool = True) -> None:
        self.configured = configured
        self.synced: list[dict[str, Any]] = []
        self.deleted: list[str] = []
        self.marked_done: list[dict[str, Any]] = []
        self.daily_summaries: list[dict[str, Any]] = []
        self.active_sub_ids: set[str] | None = None
        self.test_calls: list[dict[str, Any]] = []
        self.test_response: dict[str, Any] = {"ok": True, "sent": 1, "total": 1, "results": []}

    def sync_subscription(self, **kwargs: Any) -> dict[str, Any]:
        self.synced.append(kwargs)
        sub = kwargs.get("sub") or {}
        if self.active_sub_ids is not None and sub.get("sub_id"):
            self.active_sub_ids.add(str(sub["sub_id"]))
        return {"ok": True}

    def delete_subscription(self, *, sub_id: str) -> None:
        self.deleted.append(sub_id)
        if self.active_sub_ids is not None:
            self.active_sub_ids.discard(sub_id)

    def list_active_sub_ids(self, *, user_id: str) -> set[str] | None:
        return set(self.active_sub_ids) if self.active_sub_ids is not None else None

    def mark_done_safe(self, *, user_id: str, slot: str, local_date: str) -> bool:
        self.marked_done.append({"user_id": user_id, "slot": slot, "local_date": local_date})
        return True

    def update_daily_summary_safe(
        self,
        *,
        user_id: str,
        slot: str,
        local_date: str,
        body: str,
        title: str = "",
    ) -> bool:
        self.daily_summaries.append(
            {"user_id": user_id, "slot": slot, "local_date": local_date, "title": title, "body": body}
        )
        return True

    def send_test(
        self,
        *,
        user_id: str,
        sub_id: str = "",
        title: str | None = None,
        body: str | None = None,
    ) -> dict[str, Any]:
        self.test_calls.append({"user_id": user_id, "sub_id": sub_id, "title": title, "body": body})
        return self.test_response


def make_settings(tmp_path: Path, allowlist_path: Path | None = None) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        app_key=APP_KEY,
        app_name=APP_NAME,
        tagline=APP_TAGLINE,
        env_prefix=ENV_PREFIX,
        origin="http://127.0.0.1:8120",
        port=8120,
        app_secret_key="test-secret-key-very-long-123456",
        google_oauth_client_id="fake-client",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"member@example.com"}),
        allowlist_file=allowlist_path,
        wake_origin="https://wake.example.com",
        base_domain="",
        dev_bypass_email="admin@example.com",
        data_dir=data_dir,
        db_path=data_dir / "health.db",
        activity_file=tmp_path / "last-active",
        gemini_api_key="fake-key",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-high",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "admin-gemini",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        root_dir=tmp_path,
    )


def login(client: TestClient, email: str = "admin@example.com") -> None:
    r = client.post("/api/auth/dev-login", json={"email": email})
    assert r.status_code == 200, r.text


_login = login


def read_all_static_js(static_dir: Path = STATIC_DIR) -> str:
    """Return combined source of app.js and all split modules under static/js/."""
    parts: list[str] = []
    app_js = static_dir / "app.js"
    if app_js.is_file():
        parts.append(app_js.read_text(encoding="utf-8"))
    js_dir = static_dir / "js"
    if js_dir.is_dir():
        for path in sorted(js_dir.rglob("*.js")):
            parts.append(path.read_text(encoding="utf-8"))
    return "\n".join(parts)
