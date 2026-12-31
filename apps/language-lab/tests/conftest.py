"""Shared test fakes and app fixtures for Language Lab tests."""

from __future__ import annotations

import json
import struct
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.audio_coach import AudioCoachError, GeminiAudioCoach, GeminiTTSClient, _wrap_pcm_as_wav
from app.config import APP_KEY, APP_NAME, APP_TAGLINE, DEFAULT_PORT, ENV_PREFIX, Settings
from app.main import create_language_app
from app.youtube import YouTubeCurator


def make_settings(tmp_path: Path, *, youtube_api_key: str = "") -> Settings:
    allowlist_dir = tmp_path / "allowlists"
    allowlist_dir.mkdir(parents=True, exist_ok=True)
    for app_key in ("language", "study", "travel"):
        (allowlist_dir / f"{app_key}.json").write_text(
            json.dumps({"admins": ["learner@example.com"], "members": ["member@example.com"]}),
            encoding="utf-8",
        )
    data_dir = tmp_path / "data"
    return Settings(
        app_key=APP_KEY,
        app_name=APP_NAME,
        tagline=APP_TAGLINE,
        env_prefix=ENV_PREFIX,
        origin="http://127.0.0.1:8140",
        port=DEFAULT_PORT,
        app_secret_key="test-secret-key-0123456789abcdef0123456789",
        google_oauth_client_id="",
        admin_emails=frozenset({"learner@example.com"}),
        member_emails=frozenset({"member@example.com"}),
        allowlist_file=allowlist_dir / "language.json",
        wake_origin="https://wake.example.com",
        base_domain="",
        dev_bypass_email="learner@example.com",
        data_dir=data_dir,
        db_path=data_dir / "language.db",
        activity_file=tmp_path / "last-active",
        gemini_api_key="fake-gemini-key",
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        admin_auth_mode="api_key",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-medium",
        admin_default_effort="medium",
        member_monthly_token_limit=0,
        sentry_release="language-lab@0.1.0",
        root_dir=tmp_path,
        youtube_api_key=youtube_api_key,
    )


class FakeAudioCoach(GeminiAudioCoach):
    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.calls: list[dict[str, Any]] = []

    def evaluate_speech(
        self,
        *,
        raw_bytes: bytes,
        mime_type: str,
        profile: dict[str, Any],
        prompt_text: str = "",
        target_text: str = "",
        mode: str = "neon",
        duration_sec: float = 0.0,
    ) -> dict[str, Any]:
        self.calls.append({"mime_type": mime_type, "mode": mode, "target": target_text})
        is_fast = mode == "fast"
        return {
            "intelligibility": "understood_with_accent",
            "headline": "A local in Barcelona will understand you right away.",
            "blind_heard": "Me pones un café con hielo pala llevar",
            "first_listen_clarity": "" if is_fast else "minor_effort",
            "ambiguous_spans": [] if is_fast else ["pala llevar"],
            "fixes": [
                {
                    "sound": "Single-tap r in 'para'",
                    "what_happened": "Sounded close to 'pala'",
                    "how_to_fix": "Tap the tongue tip once lightly behind your upper teeth.",
                }
            ],
            "natural_alt": "Bon dia! ¿Me pones un café con hielo para llevar?",
            "trouble_tags": [
                {
                    "tag": "single_tap_r",
                    "label": "Single-tap R clarity",
                    "category": "accent",
                    "tip": "Tap the tongue tip once cleanly behind upper teeth.",
                }
            ],
            "suggested_fsrs_grade": 3,
            "model_used": "gemini-helium" if is_fast else "gemini-4-neon",
            "eval_mode": "fast" if is_fast else "deep",
            "passes": 1 if is_fast else 2,
            "usage": {"input_tokens": 420, "output_tokens": 180, "cached_tokens": 0},
        }

    def evaluate_placement(
        self,
        *,
        profile: dict[str, Any],
        responses: list[dict[str, Any]],
    ) -> dict[str, Any]:
        return {
            "cefr_level": "B1",
            "summary": "Solid California Spanish foundation — ready for Barcelona listening speed.",
            "strengths": ["Clear everyday vocabulary", "Comfortable present tense"],
            "focus_areas": ["Spain vosotros listening", "Single-tap R clarity"],
            "recommended_daily_new": 14,
            "model_used": "gemini-4-neon",
            "usage": {"input_tokens": 300, "output_tokens": 120, "cached_tokens": 0},
        }


class FakeTTS(GeminiTTSClient):
    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.synth_count = 0

    def synthesize_or_get_cached(
        self,
        *,
        user_id: str,
        text: str,
        voice_dialect: str = "es-MX",
        speed: str = "normal",
    ) -> tuple[Path, bool, dict[str, int]]:
        path = self.cache_path(user_id, text, voice_dialect, speed)
        if path.is_file():
            return path, True, {}
        self.synth_count += 1
        pcm = struct.pack("<200h", *([0] * 200))
        path.write_bytes(_wrap_pcm_as_wav(pcm))
        return path, False, {"input_tokens": 25, "output_tokens": 120}


class FakeYouTube(YouTubeCurator):
    def __init__(self, settings: Settings) -> None:
        super().__init__(settings)
        self.search_calls: list[dict[str, Any]] = []

    def fetch_video_metadata(self, youtube_id: str) -> dict[str, Any]:
        return {
            "youtube_id": youtube_id,
            "title": "Cómo pedir tapas en El Born (Barcelona)",
            "channel": "Barcelona Real Spanish",
            "thumbnail_url": f"https://i.ytimg.com/vi/{youtube_id}/hqdefault.jpg",
            "duration_sec": 345,
        }

    def search_curated_videos(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.search_calls.append(dict(kwargs))
        if not self.settings.youtube_api_key:
            raise AudioCoachError("Missing YT key", status_code=503)
        return [
            {
                "youtube_id": "dQw4w9WgXcQ",
                "title": "Un día comiendo tapas en Gràcia",
                "channel": "Español en España",
                "duration_sec": 410,
                "thumbnail_url": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
                "has_captions": True,
                "view_count": 42000,
            }
        ]

    def analyze_video_with_gemini(
        self,
        *,
        youtube_id: str,
        profile: dict[str, Any],
        already_analyzed_sec_today: int = 0,
        video_duration_sec: int = 0,
    ) -> dict[str, Any]:
        return {
            "breakdown": {
                "summary": "Natural walkthrough of ordering coffee and tapas in Gràcia.",
                "speech_pace": "moderate",
                "dialect_tag": "Spain (Barcelona)",
                "cefr_estimate": "B1",
                "dialect_notes": ["Uses '¿Me pones...?' and 'vale' constantly."],
                "key_phrases": [
                    {
                        "id": "kp_1",
                        "start_sec": 42,
                        "end_sec": 47,
                        "timestamp": "0:42",
                        "phrase": "Ponme una caña y unas bravas, por favor.",
                        "meaning": "Get me a draft beer and patatas bravas, please.",
                        "note": "Casual Spain ordering verb 'poner'.",
                        "card_type": "speak",
                    }
                ],
                "comprehension_checks": [
                    {"question": "What does the host order first?", "answer": "A caña and patatas bravas."}
                ],
                "model_used": "gemini-4-neon",
            },
            "usage": {"input_tokens": 1800, "output_tokens": 450, "cached_tokens": 0},
            "model_used": "gemini-4-neon",
        }


class FakeRunner:
    def __init__(self) -> None:
        self.turn_calls: list[dict[str, Any]] = []

    async def cancel(self, scope_key: str) -> bool:
        return True

    async def run_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        self.turn_calls.append(kwargs)
        chunk1 = "Great progress on your Barcelona deck! Here are two new cards:\n\n```language-pro"
        chunk2 = (
            chunk1
            + 'posal\n{"kind":"add_cards","title":"Add 2 Bakery Cards","summary":"Fresh Gràcia bakery phrases.",'
            + '"payload":{"cards":[{"deck":"Ordering & Tapas","card_type":"speak",'
            + '"front":"Ask for a croissant","back":"¿Me pones un croissant?","voice_dialect":"es-MX"}]}}\n```'
        )
        yield {"type": "delta", "content": chunk1}
        yield {"type": "delta", "content": chunk2}
        yield {
            "type": "done",
            "content": chunk2,
            "conversation_id": "conv-fake-1",
            "usage": {"input_tokens": 500, "output_tokens": 220, "cached_tokens": 0},
            "steps": [],
            "model": "gemini-4-neon-medium",
            "auth_mode": "api_key",
            "duration_seconds": 1.4,
        }


class MultiProposalRunner:
    async def cancel(self, scope_key: str) -> bool:
        return True

    async def run_turn(self, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        content = (
            "Here is your personalized study bundle:\n\n"
            "```language-proposal\n"
            + json.dumps(
                {
                    "action": "add_cards",
                    "title": "Add 2 Gràcia Cards",
                    "summary": "Ordering vermut and café.",
                    "payload": {
                        "cards": [
                            {
                                "deck": "Undo Test Deck",
                                "card_type": "speak",
                                "front": "Order vermut",
                                "back": "¿Me pones un vermut de la casa?",
                                "voice_dialect": "es-MX",
                            }
                        ]
                    },
                }
            )
            + "\n```\n\n"
            "```language-proposal\n"
            + json.dumps(
                {
                    "action": "add_speak_drill",
                    "title": "Vermut Bar Drill",
                    "summary": "Quick tap-R drill.",
                    "payload": {
                        "title": "Undoable Tap-R Drill",
                        "category": "minimal_pairs",
                        "difficulty": "B1",
                        "prompt": "Say 'pero' vs 'perro' clearly.",
                        "target_phrase": "Pero el perro corre rápido.",
                    },
                }
            )
            + "\n```\n\n"
            "```language-proposal\n"
            + json.dumps(
                {
                    "action": "update_profile",
                    "title": "Raise Level to B2",
                    "summary": "Bump CEFR target.",
                    "payload": {"cefr_level": "B2", "daily_new_limit": 20},
                }
            )
            + "\n```"
        )
        yield {"type": "delta", "content": content}
        yield {
            "type": "done",
            "content": content,
            "conversation_id": "conv-multi-1",
            "usage": {"input_tokens": 100, "output_tokens": 100, "cached_tokens": 0},
            "steps": [{"tool": "read_profile", "label": "Read profile", "duration": 0.2}],
            "model": "gemini-4-neon-medium",
            "auth_mode": "api_key",
            "duration_seconds": 0.8,
        }


def signed_in_client(
    tmp_path: Path, *, youtube_api_key: str = "yt-test-key"
) -> tuple[TestClient, FakeAudioCoach, FakeTTS]:
    settings = make_settings(tmp_path, youtube_api_key=youtube_api_key)
    coach = FakeAudioCoach(settings)
    tts = FakeTTS(settings)
    yt = FakeYouTube(settings)
    app = create_language_app(
        settings,
        audio_coach=coach,
        tts_client=tts,
        youtube_curator=yt,
        runner=FakeRunner(),  # type: ignore[arg-type]
    )
    client = TestClient(app)
    resp = client.post("/api/auth/dev-login")
    assert resp.status_code == 200
    return client, coach, tts
