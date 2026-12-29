"""Shared test helpers and fake AI runners for the Decisions test suite."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import APP_KEY, APP_NAME, APP_TAGLINE, ENV_PREFIX, Settings
from app.main import create_decisions_app


class FakeCoachRunner:
    def __init__(self, chunks: list[str] | None = None) -> None:
        self.chunks = chunks or []
        self.last_prompt = ""

    def auth_mode_for_role(self, user_role: str) -> str:
        return "subscription" if user_role == "admin" else "api_key"

    async def cancel(self, scope_key: str) -> bool:
        _ = scope_key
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
        _ = (scope_key, turn_id, user_id, user_role, workspace_dir, effort, active_tab)
        self.last_prompt = prompt
        acc = ""
        for ch in self.chunks:
            acc += ch
            yield {"type": "delta", "content": acc}
        yield {
            "type": "done",
            "content": acc,
            "conversation_id": conversation_id or "conv_fake_001",
            "usage": {"input_tokens": 120, "output_tokens": 80, "total_tokens": 200},
            "steps": [],
            "model": model or "gemini-test",
            "auth_mode": "subscription",
            "duration_seconds": 0.4,
        }


def make_settings(
    tmp_path: Path,
    *,
    origin: str = "http://127.0.0.1:8170",
    dev_email: str = "admin@example.com",
) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        app_key=APP_KEY,
        app_name=APP_NAME,
        tagline=APP_TAGLINE,
        env_prefix=ENV_PREFIX,
        origin=origin,
        port=8170,
        app_secret_key="0" * 64,
        google_oauth_client_id="test-client-id.apps.googleusercontent.com",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"member@example.com"}),
        allowlist_file=None,
        wake_origin="",
        base_domain="",
        dev_bypass_email=dev_email,
        data_dir=data_dir,
        db_path=data_dir / "decisions.db",
        activity_file=tmp_path / "last-active",
        gemini_api_key="",
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        admin_default_model="auto",
        admin_default_effort="high",
        member_default_model="auto",
        member_default_effort="high",
        member_monthly_token_limit=0,
        root_dir=tmp_path,
    )


def client_authed(tmp_path: Path, coach: Any | None = None) -> TestClient:
    cfg = make_settings(tmp_path)
    app = create_decisions_app(cfg, coach_runner=coach)
    client = TestClient(app, base_url="http://127.0.0.1:8170")
    resp = client.post("/api/auth/dev")
    assert resp.status_code == 200
    assert resp.json()["authenticated"] is True
    return client


def guided_board(client: TestClient) -> dict[str, Any]:
    created = client.post(
        "/api/decisions",
        json={
            "brain_dump": "Should I transfer to art school?",
            "options": [{"title": "Transfer"}, {"title": "Stay"}, {"title": "Take a gap term"}],
            "criteria": [
                {"name": "Creative Growth", "weight": 3},
                {"name": "Financial Safety", "weight": 4},
                {"name": "Friends Nearby", "weight": 3},
            ],
        },
    ).json()["decision"]
    opts = {o["title"]: o["id"] for o in created["options"]}
    crits = {c["name"]: c["id"] for c in created["criteria"]}
    # Transfer wins creativity, Stay wins money; friends track money (no conflict with it).
    grid = {
        ("Transfer", "Creative Growth"): 5,
        ("Stay", "Creative Growth"): 2,
        ("Take a gap term", "Creative Growth"): 3,
        ("Transfer", "Financial Safety"): 2,
        ("Stay", "Financial Safety"): 5,
        ("Take a gap term", "Financial Safety"): 3,
        ("Transfer", "Friends Nearby"): 2,
        ("Stay", "Friends Nearby"): 5,
        ("Take a gap term", "Friends Nearby"): 3,
    }
    for (o, c), sc in grid.items():
        assert (
            client.put(
                f"/api/decisions/{created['id']}/scores",
                json={"option_id": opts[o], "criterion_id": crits[c], "score": sc},
            ).status_code
            == 200
        )
    return {"id": created["id"], "opts": opts, "crits": crits}
