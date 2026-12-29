"""Shared pytest fixtures, fake agent runners, and settings builders for Study Studio tests."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from io import BytesIO
from pathlib import Path
from typing import Any

from app.artifact_auth import SESSION_COOKIE, make_session_signer
from app.config import (
    APP_KEY,
    APP_NAME,
    APP_TAGLINE,
    DEFAULT_ARTIFACT_PORT,
    DEFAULT_PORT,
    ENV_PREFIX,
    Settings,
)

try:
    from PIL import Image
except ImportError:  # pragma: no cover - optional in minimal root test venv
    Image = None  # type: ignore[assignment]

CSRF_HEADERS: dict[str, str] = {"X-Requested-With": "StudyStudio"}


class FakeAgentRunner:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def is_running(self, topic_id: str) -> bool:
        return False

    async def cancel(self, topic_id: str) -> bool:
        return False

    async def run_turn(
        self,
        *,
        turn_id: str,
        user_id: str,
        user_role: str,
        topic_id: str,
        topic_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
    ) -> AsyncIterator[dict[str, Any]]:
        self.calls.append({
            "user_id": user_id,
            "user_role": user_role,
            "topic_id": topic_id,
            "prompt": prompt,
            "conversation_id": conversation_id,
            "model": model,
            "effort": effort,
        })
        yield {"type": "init", "conversation_id": conversation_id or "conv-123", "model": model or "default"}
        yield {
            "type": "step",
            "step": {
                "index": 1,
                "state": "DONE",
                "tool": "read_file",
                "detail": "uploads/exam.jpg",
                "duration": 0.2,
                "has_error": False,
            },
        }
        art_dir = topic_dir / "artifacts" / "exam-review"
        art_dir.mkdir(parents=True, exist_ok=True)
        (art_dir / "index.html").write_text("<h1>Exam Review</h1>", encoding="utf-8")
        (art_dir / "meta.json").write_text(
            json.dumps({"title": "Exam Review", "summary": "Missed concepts breakdown", "kind": "test-review"}),
            encoding="utf-8",
        )
        yield {"type": "delta", "text": "Here is what went wrong on **Problem 2**."}
        yield {
            "type": "result",
            "conversation_id": conversation_id or "conv-123",
            "status": "SUCCESS",
            "response": "Here is what went wrong on **Problem 2**.",
            "error": "",
            "usage": {"input_tokens": 1200, "output_tokens": 350, "thinking_tokens": 200, "cache_read_tokens": 500},
            "duration_seconds": 2.4,
        }


class CumulativeAgentRunner(FakeAgentRunner):
    def __init__(self) -> None:
        super().__init__()
        self._cum = {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "cache_read_tokens": 0}

    async def run_turn(
        self,
        *,
        turn_id: str,
        user_id: str,
        user_role: str,
        topic_id: str,
        topic_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
    ) -> AsyncIterator[dict[str, Any]]:
        deltas = (
            {"input_tokens": 40_000, "output_tokens": 20_000, "thinking_tokens": 4_000, "cache_read_tokens": 40_000}
            if not conversation_id
            else {"input_tokens": 4_000, "output_tokens": 1_000, "thinking_tokens": 400, "cache_read_tokens": 35_000}
        )
        for k, v in deltas.items():
            self._cum[k] += v
        yield {"type": "init", "conversation_id": conversation_id or "conv-cum", "model": model or "gemini-4-neon-high"}
        yield {
            "type": "result",
            "conversation_id": conversation_id or "conv-cum",
            "status": "SUCCESS",
            "response": "ok",
            "error": "",
            "usage": dict(self._cum),
            "usage_is_cumulative": bool(conversation_id),
            "duration_seconds": 3.0,
        }


class PracticeTestAgentRunner(FakeAgentRunner):
    def __init__(self) -> None:
        super().__init__()
        self.running = False
        self.fail_next_write = False

    def is_running(self, topic_id: str) -> bool:
        return self.running

    async def run_turn(
        self,
        *,
        turn_id: str,
        user_id: str,
        user_role: str,
        topic_id: str,
        topic_dir: Path,
        prompt: str,
        conversation_id: str = "",
        model: str = "",
        effort: str = "high",
    ) -> AsyncIterator[dict[str, Any]]:
        self.calls.append({
            "user_id": user_id,
            "user_role": user_role,
            "topic_id": topic_id,
            "prompt": prompt,
            "conversation_id": conversation_id,
            "model": model,
            "effort": effort,
        })
        conv_id = conversation_id or "conv-pt-1"
        yield {"type": "init", "conversation_id": conv_id, "model": model or "default"}

        if self.fail_next_write:
            self.fail_next_write = False
            yield {
                "type": "result",
                "conversation_id": conv_id,
                "status": "ERROR",
                "response": "",
                "error": "Simulated agent interruption",
                "usage": {},
                "duration_seconds": 0.5,
            }
            return

        if "test.json`" in prompt and "Generate Practice Test #" in prompt:
            m = re.search(r"Write ONLY the JSON file `artifacts/(practice-test-\d+)/test\.json`", prompt)
            assert m is not None
            slug = m.group(1)
            test_dir = topic_dir / "artifacts" / slug
            test_dir.mkdir(parents=True, exist_ok=True)
            (test_dir / "test.json").write_text(
                json.dumps({
                    "title": f"Practice Test ({slug})",
                    "instructions": "Show all steps.",
                    "estimated_minutes": 15,
                    "questions": [
                        {
                            "id": "q1",
                            "type": "multiple_choice",
                            "points": 10,
                            "topic_tag": "u-sub",
                            "prompt": "Evaluate $\\int 2x\\cos(x^2)\\,dx$.",
                            "choices": [
                                {"id": "A", "text": "$\\sin(x^2)+C$"},
                                {"id": "B", "text": "$-\\sin(x^2)+C$"},
                            ],
                            "answer_key": "A",
                            "rubric": "SECRET_RUBRIC_Q1",
                        },
                        {
                            "id": "q2",
                            "type": "free_response",
                            "points": 20,
                            "topic_tag": "partial fractions",
                            "prompt": "Integrate $\\frac{1}{x^2-1}$.",
                            "answer_key": "SECRET_KEY_Q2",
                            "rubric": "SECRET_RUBRIC_Q2",
                        },
                    ],
                }),
                encoding="utf-8",
            )
            reply = f"Created {slug}."
        elif "results.json`" in prompt and "Grade the student's submission" in prompt:
            m = re.search(r"artifacts/(practice-test-\d+)/results\.json", prompt)
            assert m is not None
            slug = m.group(1)
            test_dir = topic_dir / "artifacts" / slug
            (test_dir / "results.json").write_text(
                json.dumps({
                    "summary": "Great u-sub, small sign mistake on partial fractions.",
                    "strengths": ["u-sub"],
                    "focus_areas": ["partial fractions"],
                    "questions": [
                        {
                            "id": "q1",
                            "earned_points": 10,
                            "max_points": 10,
                            "status": "correct",
                            "feedback": "Spot on.",
                            "solution": "Let $u=x^2$.",
                        },
                        {
                            "id": "q2",
                            "earned_points": 14,
                            "max_points": 20,
                            "status": "partial",
                            "feedback": "Good setup in your photo, flipped sign on $B$.",
                            "solution": "$\\frac{1}{2}\\ln|\\frac{x-1}{x+1}|+C$.",
                        },
                    ],
                }),
                encoding="utf-8",
            )
            reply = "Graded: 24/30 (80%)."
        else:
            reply = "Regular reply."

        yield {"type": "delta", "text": reply}
        yield {
            "type": "result",
            "conversation_id": conv_id,
            "status": "SUCCESS",
            "response": reply,
            "error": "",
            "usage": {"input_tokens": 500, "output_tokens": 150, "thinking_tokens": 0, "cache_read_tokens": 0},
            "duration_seconds": 1.2,
        }


def make_settings(
    tmp_path: Path,
    *,
    member_limit: int = 0,
    admin_auth_mode: str = "antigravity",
    app_secret_key: str = "test-secret-key-not-for-prod",
    study_origin: str = "https://study.example.com",
    dev_bypass_email: str = "",
) -> Settings:
    data_dir = tmp_path / "data"
    (data_dir / "users").mkdir(parents=True, exist_ok=True)
    return Settings(
        app_key=APP_KEY,
        app_name=APP_NAME,
        tagline=APP_TAGLINE,
        env_prefix=ENV_PREFIX,
        origin=study_origin,
        port=DEFAULT_PORT,
        app_secret_key=app_secret_key,
        google_oauth_client_id="test-client-id.apps.googleusercontent.com",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset({"son@example.com", "daughter@example.com"}),
        allowlist_file=None,
        wake_origin="https://wake.example.com",
        base_domain="",
        dev_bypass_email=dev_bypass_email,
        data_dir=data_dir,
        db_path=data_dir / "studio.db",
        activity_file=tmp_path / "last-active",
        gemini_api_key="test-key",
        member_default_model="neon",
        member_default_effort="high",
        admin_default_model="",
        admin_default_effort="high",
        member_monthly_token_limit=member_limit,
        admin_gemini_dir=tmp_path / "admin-gemini",
        admin_auth_mode=admin_auth_mode,
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        root_dir=tmp_path,
        artifact_origin="https://artifacts.example.com",
        artifact_port=DEFAULT_ARTIFACT_PORT,
    )


def auth_cookie(settings: Settings, db_user: dict[str, Any]) -> dict[str, str]:
    signer = make_session_signer(settings.app_secret_key)
    return {SESSION_COOKIE: signer.sign_session(db_user["id"], db_user["email"], db_user["role"])}


# Minimal valid 1x1 JPEG used when Pillow is absent from the test environment
_MINIMAL_JPEG = (
    b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    b"\xff\xdb\x00C\x00\x08\x06\x06\x07\x06\x05\x08\x07\x07\x07\t\t\x08\n\x0c"
    b"\x14\r\x0c\x0b\x0b\x0c\x19\x12\x13\x0f\x14\x1d\x1a\x1f\x1e\x1d\x1a\x1c"
    b"\x1c $.' \",#\x1c\x1c(7),01444\x1f'9=82<.342\xff\xc0\x00\x0b\x08\x00\x01"
    b"\x00\x01\x01\x01\x11\x00\xff\xc4\x00\x1f\x00\x00\x01\x05\x01\x01\x01\x01"
    b"\x01\x01\x00\x00\x00\x00\x00\x00\x00\x00\x01\x02\x03\x04\x05\x06\x07\x08"
    b"\t\n\x0b\xff\xda\x00\x08\x01\x01\x00\x00?\x00\xfb\xd4\xff\xd9"
)


def make_jpeg(w: int, h: int) -> bytes:
    if Image is None:
        return _MINIMAL_JPEG
    buf = BytesIO()
    Image.new("RGB", (w, h), color=(40, 80, 120)).save(buf, format="JPEG")
    return buf.getvalue()
