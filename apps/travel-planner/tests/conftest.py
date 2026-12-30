"""Shared pytest fixtures, fake agent runner, and fake booking extractor for Travel Planner tests."""

from __future__ import annotations

import json
import os
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.config import APP_KEY, APP_NAME, APP_TAGLINE, DEFAULT_PORT, ENV_PREFIX, Settings
from app.db import Database
from app.main import SESSION_COOKIE, SESSION_SALT
from toolbox_core.auth import TokenSigner

CSRF_HEADERS: dict[str, str] = {"X-Requested-With": "TravelPlanner"}


class FakeRunner:
    """Deterministic in-memory runner for testing multi-speaker turns, artifacts, and dual billing."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self._running: dict[str, dict[str, Any]] = {}
        self.next_artifact_writes: dict[str, dict[str, Any]] = {}
        self.next_plan_update: dict[str, Any] | None = None
        self.next_usage: dict[str, int] = {
            "input_tokens": 500,
            "output_tokens": 200,
            "thinking_tokens": 50,
            "cache_read_tokens": 0,
        }

    def is_running(self, trip_id: str) -> bool:
        return trip_id in self._running

    def active_turn_info(self, trip_id: str) -> dict[str, Any] | None:
        return self._running.get(trip_id)

    async def cancel(self, trip_id: str) -> bool:
        return self._running.pop(trip_id, None) is not None

    def auth_mode_for_role(self, user_role: str) -> str:
        return "subscription" if user_role == "admin" else "api_key"

    async def run_turn(
        self,
        *,
        turn_id: str,
        user_id: str,
        user_email: str,
        user_name: str,
        user_role: str,
        trip_id: str,
        trip_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
        active_tab: str = "",
        user_suite_notes: str = "",
    ) -> AsyncIterator[dict[str, Any]]:
        self.calls.append({
            "turn_id": turn_id,
            "user_id": user_id,
            "user_email": user_email,
            "user_role": user_role,
            "trip_id": trip_id,
            "prompt": prompt,
            "conversation_id": conversation_id,
            "model": model,
            "effort": effort,
            "active_tab": active_tab,
            "user_suite_notes": user_suite_notes,
            "has_trip_state": (trip_dir / "trip_state.json").is_file(),
            "has_transcript": (trip_dir / "chat_transcript.md").is_file(),
        })
        conv_out = conversation_id or f"conv-{user_id}"
        yield {"type": "init", "conversation_id": conv_out, "model": model or "gemini-4-neon-high"}
        yield {
            "type": "step",
            "step": {
                "index": 0,
                "state": "DONE",
                "tool": "search_web",
                "detail": "japan autumn",
                "duration": 0.4,
                "has_error": False,
            },
        }

        # Simulate agent writing structured JSON artifacts into /workspace/artifacts/<slug>/data.json
        for slug, payload in list(self.next_artifact_writes.items()):
            art_dir = trip_dir / "artifacts" / slug
            art_dir.mkdir(parents=True, exist_ok=True)
            data_file = art_dir / "data.json"
            data_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            # Bump mtime to guarantee change detection even within same millisecond
            st = data_file.stat()
            os.utime(data_file, ns=(st.st_atime_ns + 1_000_000, st.st_mtime_ns + 1_000_000))
        self.next_artifact_writes.clear()
        if self.next_plan_update is not None:
            (trip_dir / "plan_updates.json").write_text(
                json.dumps(self.next_plan_update, indent=2),
                encoding="utf-8",
            )
            self.next_plan_update = None

        reply = f"Researched for {user_name} ({self.auth_mode_for_role(user_role)})."
        yield {"type": "delta", "text": reply}
        yield {
            "type": "result",
            "conversation_id": conv_out,
            "status": "SUCCESS",
            "response": reply,
            "error": "",
            "usage": dict(self.next_usage),
            "usage_is_cumulative": False,
            "duration_seconds": 0.5,
        }


class FakeExtractor:
    """Deterministic in-memory booking screenshot extractor for testing."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.next_result: dict[str, Any] = {}

    def extract(
        self,
        *,
        raw_bytes: bytes = b"",
        mime_type: str = "",
        snippet_text: str = "",
        target: str = "schedule",
        trip_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from app.extractor import (
            normalize_extracted_decision,
            normalize_extracted_option,
            normalize_extracted_schedule,
        )

        self.calls.append({
            "size": len(raw_bytes),
            "mime_type": mime_type,
            "snippet_text": snippet_text,
            "target": target,
            "trip_context": trip_context or {},
        })
        raw = dict(self.next_result)
        if target == "decision":
            normalized = normalize_extracted_decision(raw)
        elif target == "option":
            normalized = normalize_extracted_option(raw)
        else:
            normalized = normalize_extracted_schedule(raw)
        return {
            "extracted": normalized,
            "model": "gemini-helium",
            "usage": {"input_tokens": 1200, "output_tokens": 180, "thinking_tokens": 0},
        }

    def prefill_decision(
        self,
        *,
        stage: str,
        option: dict[str, Any] | None = None,
        artifact: dict[str, Any] | None = None,
        trip_context: dict[str, Any] | None = None,
        title_hint: str = "",
        summary_hint: str = "",
    ) -> dict[str, Any]:
        from app.extractor import normalize_prefilled_decision

        ctx = trip_context or {}
        self.calls.append({
            "kind": "prefill_decision",
            "stage": stage,
            "option": option,
            "artifact_id": artifact.get("id") if isinstance(artifact, dict) else "",
            "title_hint": title_hint,
            "summary_hint": summary_hint,
            "trip_context": ctx,
        })
        valid_uploads = {
            str(u.get("filename"))
            for u in (ctx.get("uploads") or [])
            if isinstance(u, dict) and u.get("filename")
        }
        normalized = normalize_prefilled_decision(
            dict(self.next_result),
            legs=ctx.get("legs") or [],
            valid_uploads=valid_uploads,
        )
        return {
            "prefill": normalized,
            "model": "gemini-helium",
            "usage": {"input_tokens": 900, "output_tokens": 140, "thinking_tokens": 0},
        }


def build_settings(
    tmp_path: Path,
    allowlist_path: Path | None = None,
    member_limit: int = 0,
) -> Settings:
    data_dir = tmp_path / "data"
    (data_dir / "users").mkdir(parents=True, exist_ok=True)
    (data_dir / "trips").mkdir(parents=True, exist_ok=True)
    return Settings(
        app_key=APP_KEY,
        app_name=APP_NAME,
        tagline=APP_TAGLINE,
        env_prefix=ENV_PREFIX,
        origin="http://127.0.0.1:8090",
        port=DEFAULT_PORT,
        app_secret_key="test-secret-key-at-least-32-chars-long",
        google_oauth_client_id="fake-client-id",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"alice@example.com", "bob@example.com"}),
        allowlist_file=allowlist_path,
        wake_origin="https://wake.example.com",
        base_domain="",
        dev_bypass_email="",
        data_dir=data_dir,
        db_path=data_dir / "travel.db",
        activity_file=tmp_path / "last-active",
        gemini_api_key="fake-gemini-key",
        admin_gemini_dir=tmp_path / "admin-gemini",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        admin_default_model="gemini-4-neon-high",
        admin_default_effort="high",
        member_default_model="gemini-4-neon-high",
        member_default_effort="high",
        member_monthly_token_limit=member_limit,
        root_dir=tmp_path,
    )


def sign_in_test_client(
    app: Any,
    settings: Settings,
    email: str,
    name: str,
    role: str,
) -> TestClient:
    db = Database(settings.db_path)
    user = db.upsert_user(email=email, name=name, role=role)
    signer = TokenSigner(
        settings.app_secret_key,
        cookie_name=SESSION_COOKIE,
        salt=SESSION_SALT,
    )
    token = signer.sign_session(user["id"], user["email"], user["role"])
    client = TestClient(app)
    client.cookies.set(SESSION_COOKIE, token)
    return client


@pytest.fixture
def make_settings(tmp_path: Path) -> Callable[..., Settings]:
    def _factory(allowlist_path: Path | None = None, member_limit: int = 0) -> Settings:
        return build_settings(tmp_path, allowlist_path=allowlist_path, member_limit=member_limit)

    return _factory


@pytest.fixture
def sign_in_client() -> Callable[[Any, Settings, str, str, str], TestClient]:
    return sign_in_test_client


@pytest.fixture
def fake_runner() -> FakeRunner:
    return FakeRunner()


@pytest.fixture
def fake_runner_factory() -> Callable[[], FakeRunner]:
    return FakeRunner


@pytest.fixture
def fake_extractor() -> FakeExtractor:
    return FakeExtractor()


@pytest.fixture
def csrf_headers() -> dict[str, str]:
    return dict(CSRF_HEADERS)
