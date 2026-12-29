"""FSRS reviews, offline sync deduplication, local-midnight timezones, and multimodal card/drill extraction tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

import app.db.cards as cards_db_mod
import app.extractor as ext_mod
import toolbox_core.tz as tz_mod
from app.main import create_language_app
from tests.conftest import (
    FakeAudioCoach,
    FakeRunner,
    FakeTTS,
    FakeYouTube,
    make_settings,
    signed_in_client,
)
from toolbox_core.gemini_extract import ExtractionError


def test_fsrs_review_and_offline_sync_dedup(tmp_path: Path) -> None:
    client, _, _ = signed_in_client(tmp_path)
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


def test_timezone_local_midnight_review_cap_and_streak(tmp_path: Path, monkeypatch) -> None:
    """At 01:30 UTC (5:30 PM PST Dec 24), reviews logged at 01:15 UTC count toward Pacific today and streak."""
    fixed_utc = datetime(2026, 12, 25, 1, 30, 0, tzinfo=UTC)
    monkeypatch.setattr(cards_db_mod, "utc_now_dt", lambda: fixed_utc)
    monkeypatch.setattr(
        tz_mod,
        "now_in_tz",
        lambda tz_name=None: fixed_utc.astimezone(ZoneInfo(tz_mod.validate_tz(tz_name) or "UTC")),
    )

    client, _, _ = signed_in_client(tmp_path)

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


def test_review_sync_acknowledges_only_persisted_ids(tmp_path: Path) -> None:
    client, _, _ = signed_in_client(tmp_path)
    card_id = client.get("/api/review/queue").json()["cards"][0]["id"]
    reviews = [{"card_id": card_id, "grade": 1, "client_review_id": f"rev{i}"} for i in range(201)]
    url = "/api/review/sync"
    assert client.post(url, json={"reviews": reviews}).status_code == 422
    result = client.post(url, json={"reviews": reviews[:200]}).json()
    assert result["accepted_ids"] == [r["client_review_id"] for r in reviews[:200]]
    batch = [
        reviews[0],
        reviews[200],
        {**reviews[0], "card_id": "gone", "client_review_id": "missing"},
        {**reviews[0], "grade": 5, "client_review_id": "invalid"},
    ]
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


def test_multimodal_cards_and_drills_extract_endpoints(tmp_path: Path, monkeypatch) -> None:
    client, _, _ = signed_in_client(tmp_path)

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

    # 1. Text-only single flashcard extraction uses active profile context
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
    no_key_settings = replace(make_settings(tmp_path / "nokey"), gemini_api_key="")
    no_key_client = TestClient(
        create_language_app(
            no_key_settings,
            audio_coach=FakeAudioCoach(no_key_settings),
            tts_client=FakeTTS(no_key_settings),
            youtube_curator=FakeYouTube(no_key_settings),
            runner=FakeRunner(),  # type: ignore[arg-type]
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
