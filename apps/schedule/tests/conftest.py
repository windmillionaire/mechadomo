"""Shared test helpers and FakeCoachRunner for Schedule tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import APP_KEY, APP_NAME, APP_TAGLINE, DEFAULT_PORT, ENV_PREFIX, Settings
from app.main import create_schedule_app
from app.prompts import StreamingProposalSanitizer, extract_proposals_with_malformed
from app.proposals import PROPOSAL_FENCE_TAG


class FakeCoachRunner:
    def __init__(self, responses: list[str] | None = None) -> None:
        self.responses = list(responses or ["Here is a balanced plan."])
        self.calls: list[dict[str, Any]] = []

    def is_running(self, scope_key: str) -> bool:
        return False

    async def cancel(self, scope_key: str) -> bool:
        return False

    def auth_mode_for_role(self, user_role: str) -> str:
        return "api_key"

    async def stream_turn(
        self,
        *,
        scope_id: str,
        user_id: str,
        user_role: str,
        workspace_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
        active_tab: str = "",
        user_suite_notes: str = "",
    ) -> AsyncIterator[dict[str, Any]]:
        self.calls.append(
            {
                "scope_key": scope_id,
                "user_id": user_id,
                "prompt": prompt,
                "conversation_id": conversation_id,
                "model": model,
                "active_tab": active_tab,
                "user_suite_notes": user_suite_notes,
            }
        )
        text = self.responses.pop(0) if self.responses else "Done."
        sanitizer = StreamingProposalSanitizer(PROPOSAL_FENCE_TAG)
        half, prop_ev = sanitizer.feed_snapshot(text[: max(1, len(text) // 2)])
        yield {"type": "delta", "content": half}
        if prop_ev:
            yield {"type": "proposal_building", **prop_ev}
        full, prop_ev2 = sanitizer.feed_snapshot(text)
        yield {"type": "delta", "content": full}
        if prop_ev2:
            yield {"type": "proposal_building", **prop_ev2}
        clean_md, proposals, malformed = extract_proposals_with_malformed(text, fence_tag=PROPOSAL_FENCE_TAG)
        yield {
            "type": "done",
            "content": text,
            "clean_text": clean_md,
            "proposals": proposals,
            "malformed": malformed,
            "conversation_id": conversation_id or "conv_fake_1",
            "usage": {"input_tokens": 120, "output_tokens": 80, "total_tokens": 200},
            "steps": [],
            "model": model or "gemini-test",
            "auth_mode": "api_key",
            "duration_seconds": 0.25,
        }


def make_settings(
    tmp_path: Path,
    *,
    dev_email: str = "parent@example.com",
    gemini_api_key: str = "",
) -> Settings:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return Settings(
        app_key=APP_KEY,
        app_name=APP_NAME,
        tagline=APP_TAGLINE,
        env_prefix=ENV_PREFIX,
        origin="http://127.0.0.1:8180",
        port=DEFAULT_PORT,
        app_secret_key="0" * 64,
        google_oauth_client_id="",
        admin_emails=frozenset({"parent@example.com"}),
        member_emails=frozenset({"teen@example.com", "sibling@example.com"}),
        allowlist_file=None,
        wake_origin="",
        base_domain="",
        dev_bypass_email=dev_email,
        data_dir=data_dir,
        db_path=data_dir / "schedule.db",
        activity_file=tmp_path / "last-active",
        root_dir=Path(__file__).resolve().parents[1],
        gemini_api_key=gemini_api_key,
        member_default_model="auto",
        member_default_effort="high",
        admin_default_model="auto",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "admin-gemini",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
    )


def authed_client(
    tmp_path: Path,
    *,
    dev_email: str = "parent@example.com",
    runner: FakeCoachRunner | None = None,
    gemini_api_key: str = "",
    proposal_undo_window_seconds: float = 10.0,
) -> TestClient:
    settings = make_settings(tmp_path, dev_email=dev_email, gemini_api_key=gemini_api_key)
    app = create_schedule_app(
        settings,
        coach_runner=runner,
        proposal_undo_window_seconds=proposal_undo_window_seconds,
    )
    client = TestClient(app, base_url="http://127.0.0.1:8180")
    resp = client.post("/api/auth/dev", headers={"Origin": "http://127.0.0.1:8180"})
    assert resp.status_code == 200
    return client
