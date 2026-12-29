from __future__ import annotations

import json
import struct
import wave
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.audio_coach import AudioCoachError, GeminiAudioCoach, GeminiTTSClient, _wrap_pcm_as_wav
from app.config import Settings
from app.fsrs import preview_intervals, schedule_review
from app.main import create_language_app
from app.prompts import StreamingProposalSanitizer, extract_proposals
from app.youtube import YouTubeCurator, extract_youtube_id, parse_iso8601_duration


def _make_settings(tmp_path: Path, *, youtube_api_key: str = "") -> Settings:
    allowlist_dir = tmp_path / "allowlists"
    allowlist_dir.mkdir(parents=True, exist_ok=True)
    for app_key in ("language", "study", "travel"):
        (allowlist_dir / f"{app_key}.json").write_text(
            json.dumps({"admins": ["learner@example.com"], "members": ["member@example.com"]}),
            encoding="utf-8",
        )
    return Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        language_origin="http://127.0.0.1:8140",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-0123456789abcdef0123456789",
        admin_emails=frozenset({"learner@example.com"}),
        member_emails=frozenset({"member@example.com"}),
        gemini_api_key="fake-gemini-key",
        youtube_api_key=youtube_api_key,
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-medium",
        admin_default_effort="medium",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email="learner@example.com",
        allowlist_file=allowlist_dir / "language.json",
    )


class _FakeAudioCoach(GeminiAudioCoach):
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
        return {
            "intelligibility": "understood_with_accent",
            "headline": "A local in Barcelona will understand you right away.",
            "blind_heard": "Me pones un café con hielo pala llevar",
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
            "model_used": "gemini-helium" if mode == "fast" else "gemini-4-neon",
            "eval_mode": "fast" if mode == "fast" else "neon",
            "passes": 1 if mode == "fast" else 2,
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


class _FakeTTS(GeminiTTSClient):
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


class _FakeYouTube(YouTubeCurator):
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


class _FakeRunner:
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


def _signed_in_client(tmp_path: Path, *, youtube_api_key: str = "yt-test-key") -> tuple[TestClient, _FakeAudioCoach, _FakeTTS]:
    settings = _make_settings(tmp_path, youtube_api_key=youtube_api_key)
    coach = _FakeAudioCoach(settings)
    tts = _FakeTTS(settings)
    yt = _FakeYouTube(settings)
    app = create_language_app(
        settings,
        audio_coach=coach,
        tts_client=tts,
        youtube_curator=yt,
        runner=_FakeRunner(),  # type: ignore[arg-type]
    )
    client = TestClient(app)
    resp = client.post("/api/auth/dev-login")
    assert resp.status_code == 200
    return client, coach, tts


# ── Pure Unit Tests ──

def test_fsrs_progression_and_lapse() -> None:
    t0 = datetime(2026, 12, 25, 12, 0, tzinfo=UTC)
    previews = preview_intervals(None, now=t0)
    assert set(previews.keys()) == {"1", "2", "3", "4"}
    assert previews["1"] == "10m"

    r1 = schedule_review(None, 3, now=t0)
    assert r1["state"] == "review"
    assert r1["reps"] == 1
    assert r1["interval_days"] >= 1.0

    r2 = schedule_review(r1, 4, now=t0 + timedelta(days=r1["interval_days"]))
    assert r2["reps"] == 2
    assert r2["interval_days"] > r1["interval_days"]

    lapse = schedule_review(r2, 1, now=t0 + timedelta(days=r1["interval_days"] + 5))
    assert lapse["state"] == "relearning"
    assert lapse["lapses"] == 1
    assert lapse["interval_label"] == "10m"


def test_youtube_url_and_duration_parsing() -> None:
    assert extract_youtube_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert extract_youtube_id("https://youtu.be/dQw4w9WgXcQ?t=12") == "dQw4w9WgXcQ"
    assert extract_youtube_id("https://m.youtube.com/shorts/dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    assert parse_iso8601_duration("PT7M42S") == 462
    assert parse_iso8601_duration("PT1H2M5S") == 3725


def test_pcm_wav_wrapping_creates_valid_riff() -> None:
    pcm = struct.pack("<100h", *([0] * 100))
    wav_bytes = _wrap_pcm_as_wav(pcm, sample_rate=24000)
    assert wav_bytes[:4] == b"RIFF"
    with wave.open(BytesIO(wav_bytes), "rb") as wf:
        assert wf.getframerate() == 24000
        assert wf.getnchannels() == 1


def test_streaming_proposal_sanitizer_zero_leak() -> None:
    san = StreamingProposalSanitizer()
    s1, ev1 = san.feed_snapshot("Hello!\n```language-pro")
    assert "```" not in s1
    assert ev1 is not None and ev1["building"] is True

    full = (
        'Hello!\n```language-proposal\n{"kind":"add_cards","title":"Tapas","payload":{"cards":[]}}\n```\nDone!'
    )
    s2, _ = san.feed_snapshot(full)
    assert "language-proposal" not in s2
    prose, props = extract_proposals(full)
    assert prose == "Hello!\n\nDone!"
    assert len(props) == 1
    assert props[0]["kind"] == "add_cards"


# ── End-to-End FastAPI Integration Tests ──

def test_auth_suite_switcher_and_starter_seeding_with_opt_in_presets(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    anon = TestClient(create_language_app(settings))
    for auth_path in ("/api/bootstrap", "/api/me", "/api/auth/me"):
        resp = anon.get(auth_path)
        assert resp.status_code == 401
        assert "suite" not in resp.text

    client, _, _ = _signed_in_client(tmp_path)
    assert client.get("/healthz").json()["ok"] is True

    # Default first-login profile is neutral General Travel Spanish (no personal bio)
    me = client.get("/api/auth/me").json()
    assert me["authenticated"] is True
    assert me["profile"]["preset_key"] == "spanish_travel"
    assert me["profile"]["spoken_dialect"] == "es-MX"
    assert me["profile"]["listening_dialect"] == "es-MX"
    assert me["profile"]["secondary_lang"] == ""
    assert "california" not in (me["profile"]["notes"] or "").lower()

    suite_keys = [a["key"] for a in me["suite"]["suite_apps"]]
    assert "language" in suite_keys
    assert "study" in suite_keys

    q = client.get("/api/review/queue").json()
    assert q["total_cards"] >= 15
    deck_names = {d["deck"] for d in q["decks"]}
    assert {"Cafés & Dining", "Transit & Directions", "Shopping & Everyday"}.issubset(deck_names)

    # Opt-in Barcelona preset still seeds Spain/Catalan decks cleanly
    bcn_resp = client.post("/api/profiles", json={"preset_key": "barcelona_from_mx"})
    assert bcn_resp.status_code == 200
    bcn = bcn_resp.json()["profile"]
    assert bcn["preset_key"] == "barcelona_from_mx"
    assert bcn["spoken_dialect"] == "es-MX"
    assert bcn["listening_dialect"] == "es-ES"
    assert bcn["secondary_lang"] == "ca"
    assert "california" not in (bcn["notes"] or "").lower()
    bcn_q = client.get("/api/review/queue").json()
    assert bcn_q["total_cards"] >= 30
    bcn_decks = {d["deck"] for d in bcn_q["decks"]}
    assert {"Ordering & Tapas", "Spain Ear & Vocab Swaps", "Catalan Signs & Greetings"}.issubset(bcn_decks)

    # French and Japanese presets seed balanced decks (>=10 cards and >=3 drills each)
    for preset_key, expected_lang in (("french_travel", "fr"), ("japanese_travel", "ja")):
        pr = client.post("/api/profiles", json={"preset_key": preset_key})
        assert pr.status_code == 200
        assert pr.json()["profile"]["target_lang"] == expected_lang
        pq = client.get("/api/review/queue").json()
        assert pq["total_cards"] >= 10
        drills = client.get("/api/speak/drills").json()["drills"]
        assert len(drills) >= 3


def test_fsrs_review_and_offline_sync_dedup(tmp_path: Path) -> None:
    client, _, _ = _signed_in_client(tmp_path)
    queue = client.get("/api/review/queue").json()
    card = queue["cards"][0]

    r = client.post(
        "/api/review/grade",
        json={"card_id": card["id"], "grade": 3, "elapsed_ms": 2200, "client_review_id": "cli-1"},
    )
    assert r.status_code == 200
    assert r.json()["card"]["reps"] == 1

    # Offline batch sync deduplicates cli-1 and applies a second card review
    card2 = queue["cards"][1]
    sync = client.post(
        "/api/review/sync",
        json={
            "reviews": [
                {"card_id": card["id"], "grade": 3, "client_review_id": "cli-1"},
                {"card_id": card2["id"], "grade": 4, "client_review_id": "cli-2"},
            ]
        },
    ).json()
    assert sync["deduped"] == 1
    assert sync["synced"] == 1


def test_two_pass_neon_and_fast_helium_accent_evaluation_and_trouble_log(tmp_path: Path) -> None:
    client, coach, tts = _signed_in_client(tmp_path)
    card = client.get("/api/review/queue").json()["cards"][0]

    # Test iOS audio/mp4 upload in Neon 2-Pass mode
    res = client.post(
        "/api/speak/evaluate",
        files={"audio": ("speech.m4a", b"fake-mp4-audio-bytes", "audio/mp4")},
        data={"card_id": card["id"], "target_text": card["back"], "duration_sec": "3.4"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["attempt"]["intelligibility"] == "understood_with_accent"
    assert body["passes"] == 2
    assert body["audio_url"].startswith("/api/speak/recording/")
    assert client.get(body["audio_url"]).status_code == 200

    # Trouble spot logged automatically
    drills = client.get("/api/speak/drills").json()
    assert any(ts["tag"] == "single_tap_r" for ts in drills["trouble_spots"])

    # Switch preference to Fast Helium mode
    pref = client.patch("/api/preferences", json={"accent_mode": "fast"}).json()
    assert pref["accent_mode"] == "fast"
    res_fast = client.post(
        "/api/speak/evaluate",
        files={"audio": ("speech.webm", b"fake-webm-bytes", "audio/webm;codecs=opus")},
        data={"target_text": card["back"], "duration_sec": "2.1"},
    )
    assert res_fast.status_code == 200
    assert res_fast.json()["attempt"]["eval_mode"] == "fast"
    assert len(coach.calls) == 2

    # Cached TTS hits disk on second fetch
    t1 = client.get(f"/api/tts/card/{card['id']}?speed=normal")
    assert t1.status_code == 200
    assert t1.headers.get("x-tts-cached") == "0"
    t2 = client.get(f"/api/tts/card/{card['id']}?speed=normal")
    assert t2.status_code == 200
    assert t2.headers.get("x-tts-cached") == "1"
    assert tts.synth_count == 1


def test_youtube_curate_paste_analyze_and_mine_to_flashcards(tmp_path: Path) -> None:
    client, _, _ = _signed_in_client(tmp_path, youtube_api_key="yt-key-123")

    cur = client.post("/api/videos/curate", json={"query": "Barcelona tapas", "topic_tag": "Food"}).json()
    assert cur["added_count"] == 1
    vid_id = cur["videos"][0]["id"]

    analyzed = client.post(f"/api/videos/{vid_id}/analyze").json()["video"]
    assert analyzed["breakdown"]["dialect_tag"] == "Spain (Barcelona)"
    kp = analyzed["breakdown"]["key_phrases"][0]

    mined = client.post(
        f"/api/videos/{vid_id}/mine",
        json={
            "phrase": kp["phrase"],
            "meaning": kp["meaning"],
            "note": kp["note"],
            "card_type": "speak",
            "start_sec": kp["start_sec"],
            "end_sec": kp["end_sec"],
        },
    ).json()
    assert mined["card"]["deck"] == "YouTube Immersion"
    assert mined["card"]["source"] == "youtube"

    # Paste URL works too
    pasted = client.post("/api/videos/add", json={"url": "https://youtu.be/abcDEF12345"}).json()
    assert pasted["video"]["youtube_id"] == "abcDEF12345"


def test_tutor_streaming_zero_leak_and_proposal_apply_plus_placement_and_export(tmp_path: Path) -> None:
    client, _, _ = _signed_in_client(tmp_path)
    threads = client.get("/api/tutor/threads").json()["threads"]
    tid = threads[0]["id"]

    with client.stream("POST", f"/api/tutor/threads/{tid}/stream", json={"message": "Add bakery cards"}) as resp:
        assert resp.status_code == 200
        raw_sse = "".join(resp.iter_text())

    # Zero-leak: raw proposal JSON fence never appears in delta events
    for line in raw_sse.splitlines():
        if line.startswith("data:"):
            ev = json.loads(line[5:].strip())
            if ev["type"] == "delta":
                assert "```language-proposal" not in ev["content"]

    msgs = client.get(f"/api/tutor/threads/{tid}/messages").json()["messages"]
    assistant = next(m for m in msgs if m["role"] == "assistant")
    assert len(assistant["proposals"]) == 1
    prop = assistant["proposals"][0]

    applied = client.post(
        "/api/tutor/proposals/apply",
        json={"message_id": assistant["id"], "proposal_id": prop["id"]},
    ).json()
    assert applied["ok"] is True
    assert "Added 1 flashcard" in applied["summary"]

    # Placement calibration updates profile CEFR
    pl = client.post(
        "/api/placement/evaluate",
        json={"responses": [{"id": "p1", "prompt": "Say hi", "answer": "Hola, una mesa para dos."}]},
    ).json()
    assert pl["profile"]["cefr_level"] == "B1"

    # Export JSON & CSV + Admin usage
    assert client.get("/api/export?format=json").status_code == 200
    assert "deck,card_type,front" in client.get("/api/export?format=csv").text
    usage = client.get("/api/admin/usage").json()
    assert usage["calls"] >= 2


def test_timezone_local_midnight_review_cap_and_streak(tmp_path: Path, monkeypatch) -> None:
    """At 01:30 UTC (5:30 PM PST Dec 24), reviews logged at 01:15 UTC count toward Pacific today and streak."""
    from zoneinfo import ZoneInfo

    import app.db as db_mod
    import app.tz as tz_mod

    fixed_utc = datetime(2026, 12, 25, 1, 30, 0, tzinfo=UTC)
    monkeypatch.setattr(db_mod, "utc_now_dt", lambda: fixed_utc)
    monkeypatch.setattr(
        tz_mod,
        "now_in_tz",
        lambda tz_name: fixed_utc.astimezone(ZoneInfo(tz_mod.validate_tz(tz_name) or "UTC")),
    )

    client, _, _ = _signed_in_client(tmp_path)

    # Grab a starter card and record two reviews:
    # 1) Dec 23 20:00 PST (= Dec 24 04:00 UTC)
    # 2) Dec 24 17:15 PST (= Dec 25 01:15 UTC)
    q0 = client.get("/api/review/queue", headers={"X-Timezone": "America/Los_Angeles"}).json()
    card_id = q0["cards"][0]["id"]
    card_id_2 = q0["cards"][1]["id"]

    r1 = client.post(
        "/api/review/grade",
        json={"card_id": card_id, "grade": 3, "reviewed_at": "2026-12-24T04:00:00Z"},
    )
    assert r1.status_code == 200
    r2 = client.post(
        "/api/review/grade",
        json={"card_id": card_id_2, "grade": 3, "reviewed_at": "2026-12-25T01:15:00Z"},
    )
    assert r2.status_code == 200

    # In America/Los_Angeles (Dec 24 17:30 PST):
    # - r1 was Dec 23 20:00 PST (yesterday)
    # - r2 was Dec 24 17:15 PST (today)
    # So reviewed_today == 1 AND streak_days == 2!
    q_la = client.get("/api/review/queue", headers={"X-Timezone": "America/Los_Angeles"}).json()
    assert q_la["effective_timezone"] == "America/Los_Angeles"
    assert q_la["reviewed_today"] == 1
    assert q_la["streak_days"] == 2

    # In UTC (Dec 25 01:30 UTC), both timestamps land on separate UTC days (Dec 24 & Dec 25),
    # while a review at Dec 24 16:30 PST (= Dec 25 00:30 UTC) stays in Dec 24 PST (NOT reset at 4 PM PST!)
    r3 = client.post(
        "/api/review/grade",
        json={"card_id": q0["cards"][2]["id"], "grade": 3, "reviewed_at": "2026-12-24T22:00:00Z"},
    )
    assert r3.status_code == 200
    # Dec 24 22:00Z = Dec 24 14:00 PST (same Pacific day as r2!), whereas in UTC it's yesterday!
    q_la_after = client.get("/api/review/queue", headers={"X-Timezone": "America/Los_Angeles"}).json()
    q_utc_after = client.get("/api/review/queue", headers={"X-Timezone": "UTC"}).json()
    assert q_la_after["reviewed_today"] == 2  # both 14:00 PST and 17:15 PST are Dec 24 PST
    assert q_utc_after["reviewed_today"] == 1  # only 01:15 UTC is Dec 25 UTC

    # Export filename honors toolbox_tz cookie
    client.cookies.set("toolbox_tz", "America/Los_Angeles")
    exp = client.get("/api/export?format=json")
    assert exp.status_code == 200
    assert "language-lab-export-2026-12-24.json" in exp.headers.get("Content-Disposition", "")


def test_public_config_endpoint_dev_login_alias_and_custom_profile_video_queries(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, youtube_api_key="yt-custom-key")
    yt = _FakeYouTube(settings)
    app = create_language_app(
        settings,
        audio_coach=_FakeAudioCoach(settings),
        tts_client=_FakeTTS(settings),
        youtube_curator=yt,
        runner=_FakeRunner(),  # type: ignore[arg-type]
    )
    client = TestClient(app)

    # /api/public-config replaces /api/config (Cloudflare WAF compatibility)
    pub = client.get("/api/public-config")
    assert pub.status_code == 200
    assert pub.json()["app"] == "language-lab"
    assert pub.json()["dev_bypass_enabled"] is True
    assert client.get("/api/config").status_code == 404

    # Both /api/auth/dev-login and compatibility alias /api/auth/dev work locally
    assert client.post("/api/auth/dev").status_code == 200
    assert client.post("/api/auth/dev-login").status_code == 200

    # Create a custom German profile (preset_key == "custom")
    created = client.post(
        "/api/profiles",
        json={
            "preset_key": "custom",
            "name": "German — Berlin Trip",
            "target_lang": "de",
            "spoken_dialect": "de-DE",
            "listening_dialect": "de-DE",
            "cefr_level": "B1",
            "goal_title": "Berlin Trip",
            "interests": ["bakeries", "train travel"],
        },
    )
    assert created.status_code == 200
    prof = created.json()["profile"]
    assert prof["preset_key"] == "custom"
    assert prof["target_lang"] == "de"

    # /api/videos must NOT fall back to Barcelona Spanish queries
    vids = client.get("/api/videos").json()
    queries = vids["suggested_queries"]
    assert len(queries) >= 2
    assert all(q["lang"] == "de" and q["region"] == "DE" for q in queries)
    assert all("barcelona" not in q["query"].lower() and "tapas" not in q["query"].lower() for q in queries)
    assert any("german" in q["query"].lower() and "berlin trip" in q["query"].lower() for q in queries)
    assert any("bakeries" in q["query"].lower() for q in queries)

    # /api/videos/curate with empty query uses the custom profile's language, region, and query
    cur = client.post("/api/videos/curate", json={})
    assert cur.status_code == 200
    assert len(yt.search_calls) == 1
    call = yt.search_calls[0]
    assert call["relevance_language"] == "de"
    assert call["region_code"] == "DE"
    assert "german" in call["query"].lower()
    assert "barcelona" not in call["query"].lower()


def test_custom_prompt_override_suite_modes_csrf_and_sandbox_isolation(tmp_path: Path, monkeypatch) -> None:
    from dataclasses import replace

    from app.agent_runner import DockerAgyRunner
    from app.config import derive_suite_app_url, get_suite_apps_for_user

    # 1. Suite switcher works in base_domain (no wake_origin) and local modes
    assert derive_suite_app_url("", "language", base_domain="example.org") == "https://language.example.org"
    assert derive_suite_app_url("", "language") == "http://127.0.0.1:8140"

    settings = replace(
        _make_settings(tmp_path),
        wake_origin="",
        base_domain="example.org",
        admin_auth_mode="antigravity",
    )
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "custom_prompt.md").write_text(
        "Prefer colloquial Catalan street signs alongside Mexican Spanish.",
        encoding="utf-8",
    )

    no_wake = get_suite_apps_for_user(
        "learner@example.com",
        settings.allowlist_file,
        "",
        "language",
        base_domain="example.org",
    )
    assert no_wake["wake_origin"] == ""
    assert any(a["url"] == "https://language.example.org" and a["current"] for a in no_wake["suite_apps"])

    runner = _FakeRunner()
    app = create_language_app(
        settings,
        audio_coach=_FakeAudioCoach(settings),
        tts_client=_FakeTTS(settings),
        youtube_curator=_FakeYouTube(settings),
        runner=runner,  # type: ignore[arg-type]
    )
    client = TestClient(app)
    assert client.post("/api/auth/dev-login").status_code == 200

    # Cross-origin mutation rejected by Origin CSRF middleware
    bad_csrf = client.post(
        "/api/cards",
        json={"front": "Hello", "back": "Hola"},
        headers={"Origin": "https://evil.example"},
    )
    assert bad_csrf.status_code == 403

    # /api/auth/me exposes empty wake_origin with valid domain URLs
    me = client.get("/api/auth/me").json()
    assert me["suite"]["wake_origin"] == ""
    assert any(a["url"] == "https://study.example.org" for a in me["suite"]["suite_apps"])

    # Tutor turn appends data/custom_prompt.md into workspace AGENTS.md & turn prompt, passes active_tab
    threads = client.get("/api/tutor/threads").json()["threads"]
    tid = threads[0]["id"]
    with client.stream(
        "POST",
        f"/api/tutor/threads/{tid}/stream",
        json={"message": "Give me café phrases", "active_tab": "speak"},
    ) as resp:
        assert resp.status_code == 200
        _ = "".join(resp.iter_text())

    assert len(runner.turn_calls) == 1
    turn_call = runner.turn_calls[0]
    assert "Prefer colloquial Catalan street signs alongside Mexican Spanish." in turn_call["prompt"]
    assert turn_call["active_tab"] == "speak"
    agents_md = (turn_call["workspace_dir"] / "AGENTS.md").read_text(encoding="utf-8")
    assert "Prefer colloquial Catalan street signs alongside Mexican Spanish." in agents_md

    # 2. DockerAgyRunner isolates admin OAuth dir and respects env resource overrides
    src_admin = settings.admin_gemini_dir
    (src_admin / "antigravity-cli").mkdir(parents=True)
    (src_admin / "antigravity-cli" / "antigravity-oauth-token-unified").write_text("tok", encoding="utf-8")
    (src_admin / "conversation_summaries.db").write_text("sqlite-lock", encoding="utf-8")
    monkeypatch.setenv("TOOLBOX_SANDBOX_MEMORY", "3g")
    real_runner = DockerAgyRunner(settings)
    cmd, env_file, auth_mode = real_runner._build_docker_cmd(
        container_name="app-run-language-test",
        user_id="usr_1",
        user_role="admin",
        workspace_dir=settings.user_workspace_dir("usr_1"),
        prompt="hola",
        model="gemini-4-neon-medium",
        effort="medium",
    )
    assert env_file is None
    assert auth_mode == "subscription"
    assert "wake-hub.keep-awake=true" in cmd
    assert "--memory=3g" in cmd
    iso_dir = settings.users_dir / "usr_1" / "gemini-state" / "admin"
    assert f"{iso_dir}:/home/student/.gemini" in cmd
    assert f"{src_admin}:/home/student/.gemini" not in cmd
    assert (iso_dir / "antigravity-cli" / "antigravity-oauth-token-unified").is_file()
    assert not (iso_dir / "conversation_summaries.db").exists()


def test_multimodal_cards_and_drills_extract_endpoints(tmp_path: Path, monkeypatch) -> None:
    from dataclasses import replace

    import app.extractor as ext_mod
    from toolbox_core.gemini_extract import ExtractionError

    client, _, _ = _signed_in_client(tmp_path)

    captured_calls: list[dict[str, Any]] = []

    def _fake_extract_cards(**kwargs: Any) -> dict[str, Any]:
        captured_calls.append(kwargs)
        if not str(kwargs.get("text") or "").strip() and not kwargs.get("media_bytes"):
            raise ExtractionError("Provide text or an image/PDF to extract.", status_code=400)
        if kwargs.get("media_bytes"):
            return {
                "cards": [
                    {
                        "deck": "Signs & Menus",
                        "card_type": "sign",
                        "front": "Pa amb tomàquet",
                        "back": "Toasted bread rubbed with tomato and olive oil",
                        "example": "Voldria un pa amb tomàquet, si us plau.",
                        "tts_dialect": "ca",
                        "notes": "Classic Catalan starter across Barcelona.",
                    },
                    {
                        "deck": "Signs & Menus",
                        "card_type": "sign",
                        "front": "Patates braves",
                        "back": "Crispy fried potatoes with spicy brava sauce",
                        "example": "Compartim unes patates braves?",
                        "tts_dialect": "ca",
                        "notes": "Spelled 'patatas bravas' in Castilian Spanish.",
                    },
                ]
            }
        return {
            "cards": [
                {
                    "deck": "Ordering & Tapas",
                    "card_type": "speak",
                    "front": "Ask for an iced coffee to go",
                    "back": "¿Me pones un café con hielo para llevar, por favor?",
                    "example": "Hola, ¿me pones un café con hielo para llevar?",
                    "tts_dialect": "es-MX",
                    "notes": "In Spain, 'poner' is the natural verb for ordering at a bar.",
                }
            ]
        }

    monkeypatch.setattr(ext_mod, "extract_structured_json", _fake_extract_cards)

    # 1. Text-only single flashcard extraction uses active Barcelona profile context
    r_single = client.post(
        "/api/cards/extract",
        data={"text": "How do I order an iced coffee to go in Barcelona?"},
    )
    assert r_single.status_code == 200
    body_single = r_single.json()
    assert body_single["ok"] is True
    assert body_single["deck"] == "Ordering & Tapas"
    assert body_single["card_type"] == "speak"
    assert body_single["tts_dialect"] == "es-MX"
    assert body_single["front"] == "Ask for an iced coffee to go"
    assert "café con hielo" in body_single["back"]
    assert len(body_single["cards"]) == 1
    assert "es-MX" in captured_calls[-1]["system_prompt"]

    # 2. Create a second profile (French) and pass explicit profile_id with menu photo upload
    fr_prof = client.post(
        "/api/profiles",
        json={
            "preset_key": "custom",
            "name": "French — Paris Trip",
            "target_lang": "fr",
            "spoken_dialect": "fr-FR",
            "listening_dialect": "fr-FR",
            "cefr_level": "B1",
        },
    ).json()["profile"]

    fake_png = b"\x89PNG\r\n\x1a\nfake-menu-image"
    r_multi = client.post(
        "/api/cards/extract",
        data={"text": "Tapas menu photo", "profile_id": fr_prof["id"]},
        files={"file": ("menu.png", fake_png, "image/png")},
    )
    assert r_multi.status_code == 200
    body_multi = r_multi.json()
    assert body_multi["profile_id"] == fr_prof["id"]
    assert len(body_multi["cards"]) == 2
    assert body_multi["cards"][0]["voice_dialect"] == "ca"
    assert "fr-FR" in captured_calls[-1]["system_prompt"]
    assert captured_calls[-1]["media_bytes"] == fake_png

    # Batch import extracted cards via existing POST /api/cards/import
    imp = client.post("/api/cards/import", json={"cards": body_multi["cards"]})
    assert imp.status_code == 200
    assert imp.json()["imported"] == 2

    # 3. Empty input returns 400
    r_empty = client.post("/api/cards/extract", data={"text": "   "})
    assert r_empty.status_code == 400

    # 4. Speaking drill extraction (text + photo) with enum normalization
    def _fake_extract_drill(**kwargs: Any) -> dict[str, Any]:
        captured_calls.append(kwargs)
        if not str(kwargs.get("text") or "").strip() and not kwargs.get("media_bytes"):
            raise ExtractionError("Provide text or an image/PDF to extract.", status_code=400)
        return {
            "title": "Ordering Vermut in Gràcia",
            "category": "scenario",
            "cefr_level": "B1",
            "instructions": "Greet the bartender and order two glasses of house vermut with olives.",
            "reference_phrase": "Hola, ¿nos pones dos vermuts de la casa con aceitunas, por favor?",
        }

    monkeypatch.setattr(ext_mod, "extract_structured_json", _fake_extract_drill)

    r_drill = client.post(
        "/api/drills/extract",
        data={"text": "Ordering vermut in Gràcia"},
        files={"file": ("cafe.jpg", b"\xff\xd8\xff\xe0fake-jpeg", "image/jpeg")},
    )
    assert r_drill.status_code == 200
    drill_body = r_drill.json()
    assert drill_body["ok"] is True
    assert drill_body["title"] == "Ordering Vermut in Gràcia"
    assert drill_body["category"] == "scenario"
    assert drill_body["cefr_level"] == "B1"
    assert "vermut" in drill_body["instructions"].lower()
    assert "vermuts" in drill_body["reference_phrase"].lower()
    assert captured_calls[-1]["mime_type"] == "image/jpeg"

    r_drill_empty = client.post("/api/drills/extract", data={})
    assert r_drill_empty.status_code == 400

    # 5. Missing GEMINI_API_KEY propagates 503 cleanly through real extract_structured_json
    monkeypatch.undo()
    no_key_settings = replace(_make_settings(tmp_path / "nokey"), gemini_api_key="")
    no_key_client = TestClient(
        create_language_app(
            no_key_settings,
            audio_coach=_FakeAudioCoach(no_key_settings),
            tts_client=_FakeTTS(no_key_settings),
            youtube_curator=_FakeYouTube(no_key_settings),
            runner=_FakeRunner(),  # type: ignore[arg-type]
        )
    )
    assert no_key_client.post("/api/auth/dev-login").status_code == 200
    r_503 = no_key_client.post("/api/cards/extract", data={"text": "Hola"})
    assert r_503.status_code == 503
    r_bad_mime = no_key_client.post(
        "/api/drills/extract",
        files={"file": ("notes.txt", b"plain text", "text/plain")},
    )
    # Missing API key checked first -> 503; with key set, bad mime -> 400
    assert r_bad_mime.status_code == 503
    r_bad_mime_keyed = client.post(
        "/api/drills/extract",
        files={"file": ("notes.txt", b"plain text", "text/plain")},
    )
    assert r_bad_mime_keyed.status_code == 400
    assert client.post("/api/cards/extract", data={"text": "   "}).status_code == 400
    assert client.post("/api/drills/extract", data={"text": "   "}).status_code == 400


def test_shared_ui_chassis_versioned_assets_sw_and_bootstrap(tmp_path: Path) -> None:
    import re

    from app.agent_runner import LanguageAgentRunner
    from toolbox_core.agent_runner import ToolboxAgentRunner

    settings = _make_settings(tmp_path)
    runner = LanguageAgentRunner(settings)
    assert isinstance(runner, ToolboxAgentRunner)
    assert runner.enable_feedback is True
    assert runner.inject_custom_prompt is True
    assert runner.write_manifest is True
    assert runner.proposal_fence_tag == "language-proposal"

    client, _, _ = _signed_in_client(tmp_path)

    # 1. Index HTML wires /_toolbox/ui/v/<hash>/, importmap, Ochre Bronze accent, and versioned /static/v/
    index_resp = client.get("/")
    assert index_resp.status_code == 200
    html_text = index_resp.text
    assert "/_toolbox/ui/v/" in html_text
    assert '<script type="importmap">' in html_text
    assert '"toolbox-ui"' in html_text
    assert "#8f510c" in html_text
    assert "?v=" not in html_text

    ui_match = re.search(r'/_toolbox/ui/v/([0-9a-f]+)/tokens\.css', html_text)
    assert ui_match is not None
    ui_hash = ui_match.group(1)

    for asset in ("ui.js", "icons.svg", "tokens.css", "components.css", "advisor.css"):
        r = client.get(f"/_toolbox/ui/v/{ui_hash}/{asset}")
        assert r.status_code == 200
        assert "immutable" in r.headers.get("cache-control", "")

    static_match = re.search(r'/static/v/([0-9a-f]+)/styles\.css', html_text)
    assert static_match is not None
    r_css = client.get(static_match.group(0))
    assert r_css.status_code == 200
    assert "immutable" in r_css.headers.get("cache-control", "")

    # 2. Service worker imports sw-runtime.js (Wake-Portal 530/opaqueredirect) + audio cache + CLEAR_USER_CACHES
    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"
    assert "no-cache" in sw.headers.get("cache-control", "")
    assert f"/_toolbox/ui/v/{ui_hash}/sw-runtime.js" in sw.text
    assert "language-data-audio-v1" in sw.text
    sw_rt = client.get(f"/_toolbox/ui/v/{ui_hash}/sw-runtime.js")
    assert sw_rt.status_code == 200
    assert "530" in sw_rt.text
    assert "opaqueredirect" in sw_rt.text
    assert "CLEAR_USER_CACHES" in sw_rt.text

    # 3. Authenticated /api/bootstrap, /api/me, and /api/auth/me all expose canonical envelope + profile
    for path in ("/api/bootstrap", "/api/me", "/api/auth/me"):
        r = client.get(path)
        assert r.status_code == 200
        body = r.json()
        assert body["authenticated"] is True
        assert body["user"]["email"] == "learner@example.com"
        assert body["profile"]["preset_key"] == "spanish_travel"
        assert "suite" in body


class _MultiProposalRunner:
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


def test_proposal_batch_apply_dismiss_and_10s_compensating_undo(tmp_path: Path) -> None:
    import time

    settings = _make_settings(tmp_path)
    app = create_language_app(
        settings,
        audio_coach=_FakeAudioCoach(settings),
        tts_client=_FakeTTS(settings),
        youtube_curator=_FakeYouTube(settings),
        runner=_MultiProposalRunner(),  # type: ignore[arg-type]
        proposal_undo_window_seconds=10.0,
    )
    client = TestClient(app)
    assert client.post("/api/auth/dev-login").status_code == 200

    tid = client.get("/api/tutor/threads").json()["threads"][0]["id"]
    with client.stream("POST", f"/api/tutor/threads/{tid}/stream", json={"message": "Build bundle"}) as resp:
        assert resp.status_code == 200
        _ = "".join(resp.iter_text())

    msgs = client.get(f"/api/tutor/threads/{tid}/messages").json()["messages"]
    assistant = next(m for m in msgs if m["role"] == "assistant")
    props = assistant["proposals"]
    assert len(props) == 3
    assert all(p.get("title") for p in props)

    # Batch-apply first 2 proposals (add_cards + add_speak_drill) and dismiss the 3rd
    batch = client.post(
        "/api/tutor/proposals/batch-apply",
        json={"message_id": assistant["id"], "proposal_ids": [props[0]["id"], props[1]["id"]]},
    )
    assert batch.status_code == 200
    assert batch.json()["count"] == 2
    assert any(c["deck"] == "Undo Test Deck" for c in client.get("/api/cards").json()["cards"])
    assert any(d["title"] == "Undoable Tap-R Drill" for d in client.get("/api/speak/drills").json()["drills"])

    # Undo both applied proposals within the 10-second window
    u0 = client.post(f"/api/tutor/proposals/{props[0]['id']}/undo")
    assert u0.status_code == 200
    assert u0.json()["proposal"]["status"] == "undone"
    assert not any(c["deck"] == "Undo Test Deck" for c in client.get("/api/cards").json()["cards"])

    u1 = client.post(f"/api/tutor/proposals/{props[1]['id']}/undo")
    assert u1.status_code == 200
    assert u1.json()["proposal"]["status"] == "undone"
    assert not any(d["title"] == "Undoable Tap-R Drill" for d in client.get("/api/speak/drills").json()["drills"])

    # Batch-dismiss the 3rd proposal
    dis = client.post(
        "/api/tutor/proposals/dismiss",
        json={"message_id": assistant["id"], "proposal_ids": [props[2]["id"]]},
    )
    assert dis.status_code == 200
    assert dis.json()["count"] == 1

    # Expired undo window returns 409 Conflict
    exp_settings = _make_settings(tmp_path / "expired")
    exp_app = create_language_app(
        exp_settings,
        audio_coach=_FakeAudioCoach(exp_settings),
        tts_client=_FakeTTS(exp_settings),
        youtube_curator=_FakeYouTube(exp_settings),
        runner=_MultiProposalRunner(),  # type: ignore[arg-type]
        proposal_undo_window_seconds=0.01,
    )
    exp_client = TestClient(exp_app)
    assert exp_client.post("/api/auth/dev-login").status_code == 200
    exp_tid = exp_client.get("/api/tutor/threads").json()["threads"][0]["id"]
    with exp_client.stream("POST", f"/api/tutor/threads/{exp_tid}/stream", json={"message": "Update"}) as resp:
        assert resp.status_code == 200
        _ = "".join(resp.iter_text())
    exp_msg = next(
        m for m in exp_client.get(f"/api/tutor/threads/{exp_tid}/messages").json()["messages"] if m["role"] == "assistant"
    )
    upd_prop = next(p for p in exp_msg["proposals"] if p["action"] == "update_profile")
    ap = exp_client.post(
        "/api/tutor/proposals/apply",
        json={"message_id": exp_msg["id"], "proposal_id": upd_prop["id"]},
    )
    assert ap.status_code == 200
    assert exp_client.get("/api/bootstrap").json()["profile"]["cefr_level"] == "B2"
    time.sleep(0.05)
    expired_undo = exp_client.post(f"/api/tutor/proposals/{upd_prop['id']}/undo")
    assert expired_undo.status_code == 409


def test_recording_path_traversal_and_audio_coach_thread_safety(tmp_path: Path) -> None:
    import threading

    client, _, _ = _signed_in_client(tmp_path)
    # Path traversal attempts on recording endpoint are rejected
    assert client.get("/api/speak/recording/..%2Fsecret.wav").status_code in {400, 404}
    assert client.get("/api/speak/recording/foo..bar.wav").status_code == 400

    # Thread-local sessions in GeminiAudioCoach and GeminiTTSClient yield distinct Session objects per thread
    settings = _make_settings(tmp_path)
    coach = GeminiAudioCoach(settings)
    tts = GeminiTTSClient(settings)
    barrier = threading.Barrier(2, timeout=5)

    def _worker():
        coach_session, tts_session = coach._get_session(), tts._get_session()
        barrier.wait()
        assert coach_session is coach._get_session()
        assert tts_session is tts._get_session()
        return coach_session, tts_session

    with ThreadPoolExecutor(max_workers=2) as pool:
        workers = [pool.submit(_worker) for _ in range(2)]
        first, second = (worker.result() for worker in workers)
    assert first[0] is not second[0]
    assert first[1] is not second[1]


def test_review_sync_acknowledges_only_persisted_ids(tmp_path: Path) -> None:
    client, _, _ = _signed_in_client(tmp_path)
    card_id = client.get("/api/review/queue").json()["cards"][0]["id"]
    reviews = [{"card_id": card_id, "grade": 1, "client_review_id": f"rev{i}"} for i in range(201)]
    url = "/api/review/sync"
    assert client.post(url, json={"reviews": reviews}).status_code == 422
    result = client.post(url, json={"reviews": reviews[:200]}).json()
    assert result["accepted_ids"] == [r["client_review_id"] for r in reviews[:200]]
    batch = [reviews[0], reviews[200], {**reviews[0], "card_id": "gone", "client_review_id": "missing"},
             {**reviews[0], "grade": 5, "client_review_id": "invalid"}]
    result = client.post(url, json={"reviews": batch}).json()
    assert result["accepted_ids"] == ["rev200"]
    assert result["duplicate_ids"] == ["rev0"]
    assert result["rejected_ids"] == ["missing", "invalid"]
    assert result["ok"] is False

    with ThreadPoolExecutor(max_workers=2) as pool:
        retry = {**reviews[0], "client_review_id": "concurrent"}
        replay = list(pool.map(lambda _: client.post(url, json={"reviews": [retry]}).json(), range(2)))
    assert sorted(r["synced"] for r in replay) == [0, 1]
    assert sorted(r["deduped"] for r in replay) == [0, 1]
