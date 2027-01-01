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
            "focus_sounds": ["Single-tap R", "pure_vowels", "single_tap_r"],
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
    assert drill_body["focus_sounds"] == ["single_tap_r", "pure_vowels"]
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
    assert no_key_client.post("/api/auth/dev").status_code == 200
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


def test_multi_profile_management_and_separate_profile_deck_review(tmp_path: Path) -> None:
    """Multiple profiles expose deck stats and can be reviewed/managed independently by profile_id."""
    client, _, _ = signed_in_client(tmp_path)

    # 1. Initial Spanish profile comes enriched with card/deck/due stats and is_active=True
    p0 = client.get("/api/profiles").json()
    assert len(p0["profiles"]) == 1
    es_prof = p0["profiles"][0]
    assert es_prof["is_active"] is True
    assert es_prof["card_count"] >= 15
    assert es_prof["deck_count"] >= 3
    assert es_prof["due_count"] == min(es_prof["daily_new_limit"], es_prof["card_count"])

    # 2. Add French with activate=False -> Spanish stays active, both profiles listed with stats
    fr_resp = client.post(
        "/api/profiles",
        json={"preset_key": "french_travel", "activate": False},
    )
    assert fr_resp.status_code == 200
    fr_body = fr_resp.json()
    fr_prof = fr_body["profile"]
    assert fr_prof["target_lang"] == "fr"
    assert fr_prof["is_active"] is False
    assert fr_prof["card_count"] >= 10
    assert fr_prof["due_count"] >= 1
    assert fr_body["active_profile"]["id"] == es_prof["id"]
    assert len(fr_body["profiles"]) == 2

    # 3. Add a custom German profile without explicit target_lang -> derives target_lang='de' & listening='de-DE'
    de_resp = client.post(
        "/api/profiles",
        json={
            "preset_key": "custom",
            "name": "German — Munich",
            "spoken_dialect": "de-DE",
            "cefr_level": "B1",
            "activate": False,
        },
    )
    assert de_resp.status_code == 200
    de_prof = de_resp.json()["profile"]
    assert de_prof["target_lang"] == "de"
    assert de_prof["listening_dialect"] == "de-DE"
    assert de_prof["card_count"] == 0
    assert de_prof["due_count"] == 0
    assert de_resp.json()["active_profile"]["id"] == es_prof["id"]

    # 4. Open & review French's deck separately via profile_id while Spanish stays active
    fr_queue = client.get(f"/api/review/queue?profile_id={fr_prof['id']}").json()
    assert fr_queue["profile"]["id"] == fr_prof["id"]
    assert fr_queue["total_cards"] == fr_prof["card_count"]
    assert any("Bonjour" in c["back"] for c in fr_queue["cards"])

    # Spanish active queue is untouched
    es_queue = client.get("/api/review/queue").json()
    assert es_queue["profile"]["id"] == es_prof["id"]
    assert not any("Bonjour" in c["back"] for c in es_queue["cards"])

    # 5. Add & import cards specifically into German's deck via profile_id
    added = client.post(
        "/api/cards",
        json={
            "profile_id": de_prof["id"],
            "deck": "Biergarten",
            "card_type": "speak",
            "front": "Ask for the check in German",
            "back": "Die Rechnung, bitte.",
        },
    )
    assert added.status_code == 200
    assert added.json()["card"]["profile_id"] == de_prof["id"]

    imported = client.post(
        "/api/cards/import",
        json={
            "profile_id": de_prof["id"],
            "cards": [
                {
                    "deck": "Transit",
                    "card_type": "recall",
                    "front": "Train station",
                    "back": "Der Bahnhof",
                }
            ],
        },
    )
    assert imported.status_code == 200
    assert imported.json()["imported"] == 1

    de_cards = client.get(f"/api/cards?profile_id={de_prof['id']}").json()
    assert de_cards["profile_id"] == de_prof["id"]
    assert de_cards["decks"] == ["Biergarten", "Transit"]
    assert len(de_cards["cards"]) == 2
    assert not any(c["deck"] == "Biergarten" for c in client.get("/api/cards").json()["cards"])

    # Grade one German card -> German due_count drops from 2 to 1, Spanish untouched
    de_card_id = de_cards["cards"][0]["id"]
    assert client.post("/api/review/grade", json={"card_id": de_card_id, "grade": 3}).status_code == 200
    refreshed = {p["id"]: p for p in client.get("/api/profiles").json()["profiles"]}
    assert refreshed[de_prof["id"]]["card_count"] == 2
    assert refreshed[de_prof["id"]]["due_count"] == 1
    assert refreshed[es_prof["id"]]["due_count"] == es_prof["due_count"]

    # Per-profile CSV export & placement calibration honor profile_id
    de_csv = client.get(f"/api/export?format=csv&profile_id={de_prof['id']}")
    assert de_csv.status_code == 200
    assert "Die Rechnung, bitte." in de_csv.text
    assert "café con hielo" not in de_csv.text

    pl_items = client.get(f"/api/placement/items?profile_id={fr_prof['id']}").json()
    assert pl_items["profile_id"] == fr_prof["id"]
    pl_eval = client.post(
        "/api/placement/evaluate",
        json={
            "profile_id": fr_prof["id"],
            "responses": [{"id": "p1", "prompt": "Order coffee", "answer": "Un café, s'il vous plaît."}],
        },
    ).json()
    assert pl_eval["profile"]["id"] == fr_prof["id"]
    assert pl_eval["profile"]["cefr_level"] == "B1"

    # Unknown profile_id fails cleanly with 404
    assert client.get("/api/review/queue?profile_id=prof_missing").status_code == 404
    assert client.get("/api/cards?profile_id=prof_missing").status_code == 404
    assert client.get("/api/export?format=json&profile_id=prof_missing").status_code == 404
    assert client.get("/api/placement/items?profile_id=prof_missing").status_code == 404

    # 6. Edit an inactive profile & delete an inactive profile without changing active Spanish profile
    patched = client.patch(f"/api/profiles/{fr_prof['id']}", json={"name": "French — Lyon"}).json()
    assert patched["profile"]["name"] == "French — Lyon"
    assert patched["active_profile"]["id"] == es_prof["id"]

    del_de = client.delete(f"/api/profiles/{de_prof['id']}").json()
    assert del_de["ok"] is True
    assert del_de["active_profile"]["id"] == es_prof["id"]
    assert len(del_de["profiles"]) == 2

    # Delete active Spanish profile -> falls over cleanly to French; deleting last remaining profile fails with 400
    del_es = client.delete(f"/api/profiles/{es_prof['id']}").json()
    assert del_es["ok"] is True
    assert del_es["active_profile"]["id"] == fr_prof["id"]
    assert len(del_es["profiles"]) == 1
    assert client.delete(f"/api/profiles/{fr_prof['id']}").status_code == 400


def test_tabs_separated_profile_table_and_tab_bar_alignment_markup() -> None:
    """Verify exact tabs, shared workspace profile switcher, removed redundant chrome, and tab alignment."""
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    profile_js = (static_dir / "js" / "views" / "profile.js").read_text(encoding="utf-8")
    review_js = (static_dir / "js" / "views" / "review.js").read_text(encoding="utf-8")
    state_js = (static_dir / "js" / "state.js").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")

    # Primary tabs are strictly Review / Watch / Speak / Profile
    for tab_id, label in (
        ('id="tab-review"', "<span>Review</span>"),
        ('id="tab-watch"', "<span>Watch</span>"),
        ('id="tab-speak"', "<span>Speak</span>"),
        ('id="tab-profile"', "<span>Profile</span>"),
    ):
        assert tab_id in html and label in html
    assert 'id="tab-decks"' not in html
    assert "Decks &amp; Profile" not in html

    # No <select> profile switcher, no redundant Review '<- Profiles' link, no Profile tab duplicate exports
    assert 'id="profile-switcher"' not in html
    assert 'id="deck-profiles-link"' not in html
    assert 'id="profile-export-json-link"' not in html
    assert 'id="profile-export-csv-link"' not in html
    assert "flashcard-mode-chip" not in review_js
    assert "viewedProfileId" not in state_js and "viewedProfileId" not in app_js
    assert "getDeckProfile" not in state_js and "getDeckProfile" not in app_js

    profile_section_start = html.index('id="panel-profile"')
    review_section_start = html.index('id="panel-review"')
    shared_header_section = html[:review_section_start]
    profile_section = html[profile_section_start:]
    review_section = html[review_section_start:profile_section_start]

    # Shared active-profile switcher lives in workspace header above all panels (Review/Watch/Speak)
    assert 'id="workspace-profile-bar"' in shared_header_section
    assert 'id="workspace-profile-chips"' in shared_header_section
    assert 'id="profile-picker-btn"' in shared_header_section

    assert "tb-table-wrapper stackable" in profile_section
    assert 'id="profiles-table-body"' in profile_section
    assert 'id="add-profile-btn"' in profile_section
    assert 'id="cards-table-body"' not in profile_section

    # Separated Deck (Study + Cards) lives inside Review tab with Print Sheet kept in Cards
    assert 'id="deck-study-pane"' in review_section
    assert 'id="deck-cards-pane"' in review_section
    assert 'id="cards-table-body"' in review_section
    assert 'id="open-print-sheet-btn"' in review_section

    # Per-profile Deck links in profile.js target #tab=review&profile=...
    assert "#tab=review&profile=" in profile_js
    assert "profile-deck-link" in profile_js

    # .tabs-bar is centered to match .main-inner (1060px + 1rem padding-inline)
    assert ".tabs-bar {" in css
    assert "inline-size: min(100%, 1060px);" in css
    assert "margin-inline: auto;" in css


def test_fsrs_single_step_grade_undo_and_offline_sync_compatibility(tmp_path: Path) -> None:
    """Atomic 1-step grade Undo restores exact FSRS snapshot, rejects stale logs, and supports offline client_review_id."""
    client, _, _ = signed_in_client(tmp_path)
    q0 = client.get("/api/review/queue").json()
    card = q0["cards"][0]
    orig_due = card["due_at"]
    assert card["state"] == "new"
    assert card["reps"] == 0
    assert card["lapses"] == 0
    assert card["leitner_box"] == 1
    assert card["is_leech"] is False

    # 1. Grade fresh card (Good = 3) -> returns review_log_id
    g1 = client.post(
        "/api/review/grade",
        json={"card_id": card["id"], "grade": 3, "elapsed_ms": 1800, "client_review_id": "cli-undo-1"},
    )
    assert g1.status_code == 200
    g1_body = g1.json()
    log1_id = g1_body["review_log_id"]
    assert log1_id.startswith("rev_")
    assert g1_body["card"]["reps"] == 1
    assert g1_body["card"]["state"] == "review"
    assert client.get("/api/review/queue").json()["reviewed_today"] == 1

    # Undo by review_log_id restores exact pre-review snapshot & review count
    u1 = client.post("/api/review/undo", json={"review_log_id": log1_id})
    assert u1.status_code == 200
    u1_body = u1.json()
    assert u1_body["ok"] is True
    assert u1_body["undone_log_id"] == log1_id
    assert u1_body["undone_grade"] == 3
    restored = u1_body["card"]
    assert restored["state"] == "new"
    assert restored["reps"] == 0
    assert restored["lapses"] == 0
    assert restored["stability"] == 0.0
    assert restored["due_at"] == orig_due
    assert client.get("/api/review/queue").json()["reviewed_today"] == 0

    # Double-undo of already-removed review log returns 404
    assert client.post("/api/review/undo", json={"review_log_id": log1_id}).status_code == 404

    # 2. Multi-step sequence: grade Good -> grade Again; trying to undo older log1 returns 409 Conflict
    r_a = client.post("/api/review/grade", json={"card_id": card["id"], "grade": 3}).json()
    post_a = r_a["card"]
    r_b = client.post("/api/review/grade", json={"card_id": card["id"], "grade": 1}).json()
    assert r_b["card"]["state"] == "relearning"
    assert r_b["card"]["lapses"] == 1

    assert client.post("/api/review/undo", json={"review_log_id": r_a["review_log_id"]}).status_code == 409

    # Undoing the latest log (r_b) restores exact post-r_a state
    u_b = client.post("/api/review/undo", json={"review_log_id": r_b["review_log_id"]}).json()
    assert u_b["card"]["state"] == post_a["state"]
    assert u_b["card"]["stability"] == post_a["stability"]
    assert u_b["card"]["difficulty"] == post_a["difficulty"]
    assert u_b["card"]["reps"] == post_a["reps"]
    assert u_b["card"]["lapses"] == 0
    assert u_b["card"]["due_at"] == post_a["due_at"]

    # 3. Offline review synced via /api/review/sync can be undone by client_review_id
    card2 = q0["cards"][1]
    sync_resp = client.post(
        "/api/review/sync",
        json={"reviews": [{"card_id": card2["id"], "grade": 4, "client_review_id": "offline-sync-undo-1"}]},
    ).json()
    assert sync_resp["synced"] == 1
    u_off = client.post("/api/review/undo", json={"client_review_id": "offline-sync-undo-1"})
    assert u_off.status_code == 200
    assert u_off.json()["card"]["state"] == "new"
    assert u_off.json()["card"]["reps"] == 0

    # Validation: empty undo payload returns 400
    assert client.post("/api/review/undo", json={}).status_code == 400


def test_mined_clip_provenance_and_leitner_leech_hydration(tmp_path: Path) -> None:
    """Mined YouTube cards expose clip provenance & video_title; cards expose CORE-3 leitner_box and is_leech."""
    client, _, _ = signed_in_client(tmp_path, youtube_api_key="yt-key-123")
    cur = client.post("/api/videos/curate", json={"query": "Barcelona tapas", "topic_tag": "Food"}).json()
    vid = cur["videos"][0]

    mined = client.post(
        f"/api/videos/{vid['id']}/mine",
        json={
            "phrase": "Ponme una caña, por favor.",
            "meaning": "Get me a draft beer, please.",
            "card_type": "listen",
            "deck": "YouTube Immersion",
            "start_sec": 42,
            "end_sec": 47,
        },
    ).json()["card"]

    assert mined["video_id"] == vid["youtube_id"]
    assert mined["clip_start_sec"] == 42
    assert mined["clip_end_sec"] == 47
    assert mined["video_title"] == vid["title"]
    assert mined["video_record_id"] == vid["id"]
    assert mined["leitner_box"] == 1
    assert mined["is_leech"] is False

    # Also verify /api/cards returns leitner_box and is_leech after 3 lapses
    for _ in range(2):
        client.post("/api/review/grade", json={"card_id": mined["id"], "grade": 1})
    mid_cards = {c["id"]: c for c in client.get("/api/cards").json()["cards"]}
    assert mid_cards[mined["id"]]["lapses"] == 2
    assert mid_cards[mined["id"]]["leitner_box"] == 2
    assert mid_cards[mined["id"]]["is_leech"] is False

    client.post("/api/review/grade", json={"card_id": mined["id"], "grade": 1})
    after_cards = {c["id"]: c for c in client.get("/api/cards").json()["cards"]}
    assert after_cards[mined["id"]]["lapses"] == 3
    assert after_cards[mined["id"]]["is_leech"] is True


def test_wave_c_ui_primitives_and_js_helpers_node_runtime(tmp_path: Path) -> None:
    """Verify CORE-1/2/4 wiring in static assets and exercise pure JS helpers + offline undo via Node."""
    import subprocess

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    review_js = (static_dir / "js" / "views" / "review.js").read_text(encoding="utf-8")
    decks_js = (static_dir / "js" / "views" / "decks.js").read_text(encoding="utf-8")

    # LANGUAGE-1: inline Undo button, .tb-kbd-hint, listen masking, clip jump
    assert 'id="review-undo-btn"' in html
    assert "tb-kbd-hint" in html and "tb-kbd-hint" in review_js
    assert "jumpToSourceClip" in review_js

    # LANGUAGE-2: trajectory badge, trouble filter pill, dual-track deck
    assert 'id="speak-trajectory-wrap"' in html
    assert 'id="speak-drill-filter-btn"' in html
    assert ".dual-track-deck" in css

    # LANGUAGE-3: Leitner strip, CORE-2 sortable table, CORE-1 fold-over print & printSection
    assert 'id="leitner-filter-strip"' in html
    assert 'id="cards-table"' in html
    assert 'command="--sort"' in html
    assert 'class="tb-sort-btn"' in html
    assert 'id="print-sheet-dialog"' in html
    assert 'id="print-sheet-root"' in html
    assert "wireSortableTable" in decks_js
    assert "printSection" in decks_js
    assert "tb-print-cols-2-fold" in decks_js

    # Exercise pure JS helpers in Node (parseListenFront, parseClozeFront, buildHighlightedBlindSegments, leitnerBoxForCard)
    script = f"""
const reviewSrc = await import("node:fs").then(fs => fs.readFileSync({str(static_dir / "js/views/review.js")!r}, "utf8"));
const audioSrc = await import("node:fs").then(fs => fs.readFileSync({str(static_dir / "js/audio.js")!r}, "utf8"));
const decksSrc = await import("node:fs").then(fs => fs.readFileSync({str(static_dir / "js/views/decks.js")!r}, "utf8"));

function extractFn(src, name) {{
  const idx = src.indexOf("export function " + name);
  if (idx < 0) throw new Error("Missing " + name);
  let depth = 0, started = false, end = idx;
  for (let i = idx; i < src.length; i++) {{
    if (src[i] === "{{") {{ depth++; started = true; }}
    else if (src[i] === "}}") {{ depth--; if (started && depth === 0) {{ end = i + 1; break; }} }}
  }}
  return src.slice(idx, end).replace(/^export /, "");
}}

const parseListenFront = new Function(extractFn(reviewSrc, "parseListenFront") + "; return parseListenFront;")();
const parseClozeFront = new Function(extractFn(reviewSrc, "parseClozeFront") + "; return parseClozeFront;")();
const matchFix = (() => {{
  const idx = audioSrc.indexOf("function _matchSpanToFixIndex");
  let depth = 0, started = false, end = idx;
  for (let i = idx; i < audioSrc.length; i++) {{
    if (audioSrc[i] === "{{") {{ depth++; started = true; }}
    else if (audioSrc[i] === "}}") {{ depth--; if (started && depth === 0) {{ end = i + 1; break; }} }}
  }}
  return audioSrc.slice(idx, end);
}})();
const buildHighlightedBlindSegments = new Function(
  matchFix + ";" + extractFn(audioSrc, "buildHighlightedBlindSegments") + "; return buildHighlightedBlindSegments;"
)();
const leitnerBoxForCard = new Function(extractFn(decksSrc, "leitnerBoxForCard") + "; return leitnerBoxForCard;")();

const l1 = parseListenFront("A local says: «Sigue derecho dos cuadras.»");
if (l1.cue !== "A local says:" || l1.script !== "«Sigue derecho dos cuadras.»") throw new Error("parseListenFront failed: " + JSON.stringify(l1));

const c1 = parseClozeFront("Complete: «¿Este plato ___ nueces?» (Does this dish contain nuts?)", "lleva — «¿Este plato lleva nueces?»");
if (!c1.hasBlank || c1.fillText !== "lleva" || c1.hint !== "Does this dish contain nuts?") throw new Error("parseClozeFront failed: " + JSON.stringify(c1));

const b1 = buildHighlightedBlindSegments(
  "Me pones un café con hielow pala llevar",
  ["hielow", "pala llevar", "missing span"],
  [
    {{ sound: "Single-tap R", what_happened: "para sounded like pala", how_to_fix: "tap once" }},
    {{ sound: "Pure vowels", what_happened: "hielow glided", how_to_fix: "hold lips still" }},
  ]
);
const blurrySegs = b1.segments.filter(s => s.blurry);
if (blurrySegs.length !== 2 || blurrySegs[0].fixIndex !== 1 || blurrySegs[1].fixIndex !== 0) throw new Error("blurry span match failed: " + JSON.stringify(b1));
if (b1.unmatchedSpans.length !== 1 || b1.unmatchedSpans[0].text !== "missing span") throw new Error("unmatched span failed");

if (leitnerBoxForCard({{ state: "new", reps: 0 }}) !== 1) throw new Error("box 1 failed");
if (leitnerBoxForCard({{ state: "review", reps: 3, interval_days: 10 }}) !== 3) throw new Error("box 3 failed");
if (leitnerBoxForCard({{ state: "review", reps: 9, interval_days: 65 }}) !== 5) throw new Error("box 5 failed");
console.log("OK");
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Node helper check failed:\n{proc.stderr}\n{proc.stdout}"
    assert "OK" in proc.stdout


def test_review_offline_queue_undo_js_runtime() -> None:
    """Exercise real review.js submitReviewGrade + undoLastReviewGrade across offline, online, and synced states."""
    import subprocess

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    review_url = (static_dir / "js" / "views" / "review.js").as_uri()
    state_url = (static_dir / "js" / "state.js").as_uri()

    script = f"""
import module from "node:module";

// In-memory offline reviewQueue stub matching offline_queue.js API
const queuedItems = new Map();
const fetchCalls = [];
let fetchMode = "offline";

const mockToolboxUi = `
export function createQueryEpoch() {{
  let seq = 0;
  return {{
    next() {{ const id = ++seq; return {{ isCurrent: () => id === seq, signal: undefined }}; }},
    abort() {{ seq++; }},
  }};
}}
export function showToast() {{ return {{ dismiss() {{}} }}; }}
export function showUndoToast() {{ return {{ dismiss() {{}} }}; }}
export function swapPanel(_root, fn) {{ fn?.(); }}
export function tbIcon() {{ return globalThis.document.createElement("span"); }}
export function formatModelLabel(m) {{ return String(m || ""); }}
export function scrollIntoViewSafe() {{}}
export function getTimezoneHeaders() {{ return {{}}; }}
export function getEffectiveTimezone() {{ return "UTC"; }}
export function syncTimezoneCookie() {{}}
export function checkServerAwake() {{ return Promise.resolve(true); }}
export function createOfflineQueue() {{
  return {{
    enqueue: async (kind, payload, clientId, owner) => {{
      const rec = {{ client_id: clientId, kind, payload, user_scope: owner }};
      globalThis.__queuedItems.set(clientId, rec);
      return rec;
    }},
    list: async () => Array.from(globalThis.__queuedItems.values()),
    remove: async (ids) => {{ for (const id of ids) globalThis.__queuedItems.delete(id); }},
    count: async () => globalThis.__queuedItems.size,
    clear: async () => globalThis.__queuedItems.clear(),
    setUserScope: () => {{}},
    claimUnowned: async () => {{}},
  }};
}}
`;

globalThis.__queuedItems = queuedItems;

module.registerHooks({{
  resolve(specifier, context, nextResolve) {{
    if (specifier === "toolbox-ui") {{
      return {{ url: "data:text/javascript," + encodeURIComponent(mockToolboxUi), shortCircuit: true }};
    }}
    return nextResolve(specifier, context);
  }},
}});

// Minimal DOM stub for review.js rendering
const elements = new Map();
function makeEl(tag = "div", id = "") {{
  const el = {{
    tagName: tag.toUpperCase(),
    id,
    hidden: false,
    disabled: false,
    className: "",
    textContent: "",
    value: "",
    dataset: {{}},
    style: {{ setProperty() {{}} }},
    children: [],
    classList: {{
      add() {{}},
      remove() {{}},
      toggle() {{}},
      contains() {{ return false; }},
    }},
    setAttribute() {{}},
    removeAttribute() {{}},
    getAttribute() {{ return ""; }},
    addEventListener() {{}},
    removeEventListener() {{}},
    append(...nodes) {{ this.children.push(...nodes); }},
    replaceChildren(...nodes) {{ this.children = [...nodes]; }},
    querySelector() {{ return null; }},
    querySelectorAll() {{ return []; }},
  }};
  if (id) elements.set(id, el);
  return el;
}}

globalThis.window = globalThis;
globalThis.document = {{
  getElementById(id) {{
    if (!elements.has(id)) makeEl("div", id);
    return elements.get(id);
  }},
  createElement: (tag) => makeEl(tag),
  createTextNode: (t) => ({{ textContent: t }}),
  querySelector: () => null,
  querySelectorAll: () => [],
  activeElement: null,
}};
globalThis.fetch = async (url, opts = {{}}) => {{
  fetchCalls.push({{ url, method: opts.method || "GET", body: opts.body ? JSON.parse(opts.body) : null }});
  if (fetchMode === "offline") {{
    throw new Error("Network offline");
  }}
  if (url === "/api/review/grade") {{
    return {{
      ok: true,
      status: 200,
      json: async () => ({{ ok: true, review_log_id: "rev_srv_1", card: {{ id: "c1", reps: 1, state: "review" }} }}),
    }};
  }}
  if (url === "/api/review/undo") {{
    return {{
      ok: true,
      status: 200,
      json: async () => ({{ ok: true, card: {{ id: "c1", reps: 0, state: "new", front: "Hola", back: "Hello", deck: "Basics", card_type: "recall" }} }}),
    }};
  }}
  return {{ ok: true, status: 200, json: async () => ({{}}) }};
}};

const {{ state }} = await import({state_url!r});
const {{ submitReviewGrade, undoLastReviewGrade }} = await import({review_url!r});

const sampleCard = {{
  id: "c1",
  profile_id: "p1",
  deck: "Basics",
  card_type: "recall",
  front: "Hello",
  back: "Hola",
  state: "new",
  reps: 0,
  interval_previews: {{ "1": "10m", "2": "12h", "3": "1d", "4": "4d" }},
}};

function resetSession() {{
  queuedItems.clear();
  fetchCalls.length = 0;
  state.user = {{ id: "usr_1", accent_mode: "deep" }};
  state.profile = {{ id: "p1", name: "Spanish", target_lang: "es", spoken_dialect: "es-MX", listening_dialect: "es-MX", cefr_level: "A2", due_count: 5, card_count: 5 }};
  state.profiles = [state.profile];
  state.reviewDeckFilter = "";
  state.reviewQueue = {{
    profile: state.profile,
    cards: [{{ ...sampleCard }}],
    due_total: 5,
    profile_due_total: 5,
    queue_due_total: 5,
    remaining_new: 5,
    reviewed_today: 2,
    streak_days: 3,
    decks: [{{ deck: "Basics", total: 5, due_review: 0, new_count: 5, new_available: 5, due_available: 5 }}],
  }};
  state.reviewIndex = 0;
  state.cardRevealed = true;
  state.lastReviewUndo = null;
  state.lastReviewUndoToast = null;
}}

// Case 1: Offline grade -> enqueues in offline queue -> Undo removes locally with ZERO /api/review/undo call
resetSession();
fetchMode = "offline";
await submitReviewGrade(sampleCard, 3);
if (queuedItems.size !== 1) throw new Error("Expected 1 queued offline review");
if (state.reviewIndex !== 1 || state.reviewQueue.due_total !== 4 || state.reviewQueue.reviewed_today !== 3) {{
  throw new Error("Optimistic advance counters wrong");
}}
await undoLastReviewGrade();
if (queuedItems.size !== 0) throw new Error("Expected offline queue entry to be removed on Undo");
if (fetchCalls.some(c => c.url === "/api/review/undo")) throw new Error("Offline undo should not call server undo");
if (state.reviewIndex !== 0 || state.reviewQueue.due_total !== 5 || state.reviewQueue.reviewed_today !== 2 || !state.cardRevealed) {{
  throw new Error("Offline undo did not restore session state");
}}

// Case 2: Online grade -> Undo calls /api/review/undo with review_log_id and restores card
resetSession();
fetchMode = "online";
await submitReviewGrade(sampleCard, 3);
if (state.lastReviewUndo?.reviewLogId !== "rev_srv_1") throw new Error("Expected review_log_id stored");
await undoLastReviewGrade();
const undoCall = fetchCalls.find(c => c.url === "/api/review/undo");
if (!undoCall || undoCall.body.review_log_id !== "rev_srv_1") throw new Error("Expected server /api/review/undo with review_log_id");
if (state.reviewIndex !== 0 || state.lastReviewUndo !== null) throw new Error("Online undo did not restore reviewIndex");

// Case 3: Offline grade that already synced before Undo -> queue empty -> falls back to /api/review/undo by client_review_id
resetSession();
fetchMode = "offline";
await submitReviewGrade(sampleCard, 4);
const cid = state.lastReviewUndo.clientReviewId;
queuedItems.clear(); // simulate background syncPendingReviews() flushing queue
fetchMode = "online";
await undoLastReviewGrade();
const syncedUndoCall = fetchCalls.find(c => c.url === "/api/review/undo");
if (!syncedUndoCall || syncedUndoCall.body.client_review_id !== cid) throw new Error("Expected synced offline undo by client_review_id");

console.log("OFFLINE_UNDO_OK");
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Offline queue undo Node test failed:\n{proc.stderr}\n{proc.stdout}"
    assert "OFFLINE_UNDO_OK" in proc.stdout


def test_placement_diagnostic_persistence_and_editable_profile_interests(tmp_path: Path) -> None:
    """Placement diagnostic report & editable profile interests persist cleanly and render in profile.js/dialogs.js."""
    import re
    import subprocess

    client, _, _ = signed_in_client(tmp_path)
    active = client.get("/api/profiles").json()["active_profile"]

    # 1. Edit profile interests via PATCH /api/profiles/{id}
    patched = client.patch(
        f"/api/profiles/{active['id']}",
        json={"interests": ["architecture", "indie cinema", "bakery mornings"]},
    )
    assert patched.status_code == 200
    updated_prof = patched.json()["profile"]
    assert updated_prof["interests"] == ["architecture", "indie cinema", "bakery mornings"]

    # Persisted on GET /api/profiles and reflected in GET /api/videos suggested_queries
    fetched_active = client.get("/api/profiles").json()["active_profile"]
    assert fetched_active["interests"] == ["architecture", "indie cinema", "bakery mornings"]
    vids_data = client.get(f"/api/videos?profile_id={active['id']}").json()
    topics = [q["topic"].lower() for q in vids_data["suggested_queries"]]
    assert "architecture" in topics
    assert "indie cinema" in topics

    # 2. Placement diagnostic persists strengths, focus_areas, recommended_daily_new & evaluated_at
    pl = client.post(
        "/api/placement/evaluate",
        json={
            "profile_id": active["id"],
            "responses": [{"id": "p1", "prompt": "Order coffee", "answer": "Un café con leche, por favor."}],
        },
    )
    assert pl.status_code == 200
    pl_body = pl.json()
    placement = pl_body["placement"]
    assert placement["cefr_level"] == "B1"
    assert placement["recommended_daily_new"] == 14
    assert len(placement["strengths"]) == 2
    assert len(placement["focus_areas"]) == 2
    assert placement.get("evaluated_at")

    # Reloaded profile retains full placement_json payload
    boot_prof = client.get("/api/bootstrap").json()["profile"]
    assert boot_prof["placement"]["cefr_level"] == "B1"
    assert boot_prof["placement"]["recommended_daily_new"] == 14
    assert boot_prof["placement"]["strengths"] == placement["strengths"]
    assert boot_prof["placement"]["focus_areas"] == placement["focus_areas"]

    # 3. Verify HTML autofill suppression + placeholder length on #profile-interests-input
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    m = re.search(r'<input\b[^>]*id="profile-interests-input"[^>]*>', html)
    assert m is not None, "#profile-interests-input missing in index.html"
    tag_html = m.group(0)
    for attr in (
        'autocomplete="off"',
        'data-1p-ignore="true"',
        'data-lpignore="true"',
        'data-bwignore="true"',
        'data-form-type="other"',
    ):
        assert attr in tag_html, f"Missing autofill guard {attr} on #profile-interests-input"
    ph = re.search(r'placeholder="([^"]+)"', tag_html)
    assert ph is not None and len(ph.group(1)) <= 30

    # 4. Exercise real profile.js + dialogs.js helpers in Node
    profile_url = (static_dir / "js" / "views" / "profile.js").as_uri()
    dialogs_url = (static_dir / "js" / "modals" / "dialogs.js").as_uri()
    state_url = (static_dir / "js" / "state.js").as_uri()

    script = f"""
import module from "node:module";

const mockToolboxUi = `
export function confirmDialog() {{ return Promise.resolve(true); }}
export function flushPendingUndoCommits() {{}}
export function preserveViewportState(_s, fn) {{ fn?.(); }}
export function showToast() {{}}
export function tbIcon() {{ return globalThis.document.createElement("span"); }}
export function attachAutofillPane() {{ return {{ open() {{}}, reset() {{}}, setMode() {{}}, setStatus() {{}}, runExtract() {{}} }}; }}
export function closeDialog() {{}}
export function disableAutofill(el) {{ return el; }}
export function focusIfFinePointer() {{}}
export function openDialog() {{}}
export function scrollIntoViewSafe() {{}}
export function formatModelLabel(m) {{ return String(m || ""); }}
export function getTimezoneHeaders() {{ return {{}}; }}
export function getEffectiveTimezone() {{ return "UTC"; }}
export function syncTimezoneCookie() {{}}
`;

module.registerHooks({{
  resolve(specifier, context, nextResolve) {{
    if (specifier === "toolbox-ui") {{
      return {{ url: "data:text/javascript," + encodeURIComponent(mockToolboxUi), shortCircuit: true }};
    }}
    return nextResolve(specifier, context);
  }},
}});

const elements = new Map();
function makeEl(tag = "div", id = "") {{
  const el = {{
    tagName: tag.toUpperCase(),
    id,
    hidden: false,
    disabled: false,
    className: "",
    textContent: "",
    value: "",
    dataset: {{}},
    style: {{}},
    children: [],
    get childElementCount() {{ return this.children.length; }},
    setAttribute() {{}},
    getAttribute() {{ return ""; }},
    addEventListener() {{}},
    append(...nodes) {{ this.children.push(...nodes); }},
    replaceChildren(...nodes) {{ this.children = [...nodes]; }},
    querySelector() {{ return null; }},
    querySelectorAll() {{ return []; }},
  }};
  if (id) elements.set(id, el);
  return el;
}}

globalThis.window = globalThis;
globalThis.document = {{
  getElementById(id) {{
    if (!elements.has(id)) makeEl("div", id);
    return elements.get(id);
  }},
  createElement: (tag) => makeEl(tag),
  querySelector: () => null,
  querySelectorAll: () => [],
}};

const {{ state }} = await import({state_url!r});
const {{ hasPlacementReport, renderPlacementReport, renderProfilesTab }} = await import({profile_url!r});
const {{ parseInterestsInput }} = await import({dialogs_url!r});

const parsed = parseInterestsInput("cafés, transit; Cafés\\ncinema ,  ");
if (JSON.stringify(parsed) !== JSON.stringify(["cafés", "transit", "cinema"])) {{
  throw new Error("parseInterestsInput failed: " + JSON.stringify(parsed));
}}
if (hasPlacementReport({{}}) !== false) throw new Error("Empty placement should return false");

const samplePlacement = {{
  cefr_level: "B1",
  summary: "Ready for everyday conversation.",
  strengths: ["Clear vowels", "Solid café vocabulary"],
  focus_areas: ["Single-tap R", "Listening speed"],
  recommended_daily_new: 14,
  evaluated_at: "2026-12-31T03:00:00Z",
}};
if (hasPlacementReport(samplePlacement) !== true) throw new Error("Non-empty placement should return true");

state.profile = {{
  id: "prof_1",
  name: "Spanish — Travel",
  target_lang: "es",
  spoken_dialect: "es-MX",
  listening_dialect: "es-ES",
  cefr_level: "B1",
  daily_new_limit: 14,
  notes: "Focus on clarity.",
  interests: ["architecture", "indie cinema"],
  placement: samplePlacement,
  is_active: true,
}};
state.profiles = [state.profile];
renderProfilesTab();

function allText(node) {{
  return [node.textContent || "", ...(node.children || []).map(allText)].join(" ");
}}
const interestText = allText(document.getElementById("profile-interests-list"));
if (!interestText.includes("architecture") || !interestText.includes("indie cinema")) {{
  throw new Error("Interests did not render on Profile tab: " + interestText);
}}
const placementSec = document.getElementById("profile-placement-section");
if (placementSec.hidden !== false) throw new Error("Placement section should be visible");
const reportText = allText(document.getElementById("profile-placement-report"));
for (const expected of ["Calibrated Level: B1", "Recommended: 14 new / day", "Clear vowels", "Single-tap R", "Ready for everyday conversation."]) {{
  if (!reportText.includes(expected)) throw new Error("Missing placement report text: " + expected);
}}
if (!document.getElementById("profile-placement-date").textContent.includes("2026-12-31")) {{
  throw new Error("Missing evaluated_at date on placement section");
}}

// Also verify direct renderPlacementReport call (used by dialogs.js on submit)
const modalBox = makeEl("div");
renderPlacementReport(modalBox, samplePlacement);
const modalText = allText(modalBox);
if (!modalText.includes("Strengths") || !modalText.includes("Focus Areas") || !modalText.includes("Recommended: 14 new / day")) {{
  throw new Error("renderPlacementReport failed in modal host: " + modalText);
}}

console.log("PROFILE_PLACEMENT_OK");
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Profile/Placement Node test failed:\n{proc.stderr}\n{proc.stdout}"
    assert "PROFILE_PLACEMENT_OK" in proc.stdout


def test_placement_items_honest_written_prompts_and_stripped_answers(tmp_path: Path) -> None:
    """LANGUAGE-2: Placement Check uses honest written prompts and strips target/expected answers."""
    client, _, _ = signed_in_client(tmp_path)

    es_resp = client.get("/api/placement/items")
    assert es_resp.status_code == 200
    es_items = es_resp.json()["items"]
    assert len(es_items) == 5
    by_id = {item["id"]: item for item in es_items}
    for pid in ("p1", "p2", "p3"):
        assert by_id[pid]["kind"] == "write"
        assert by_id[pid]["prompt"].startswith("Write how you would say in Spanish:")
        assert "say out loud" not in by_id[pid]["prompt"].lower()
    for item in es_items:
        assert "target" not in item
        assert "expected" not in item

    # Non-Spanish default items also strip answer keys
    fr_prof = client.post(
        "/api/profiles",
        json={"preset_key": "french_travel", "activate": False},
    ).json()["profile"]
    fr_items = client.get(f"/api/placement/items?profile_id={fr_prof['id']}").json()["items"]
    assert len(fr_items) >= 3
    for item in fr_items:
        assert "target" not in item
        assert "expected" not in item


def test_review_queue_profile_vs_subdeck_counts_and_workspace_switcher(tmp_path: Path) -> None:
    """LANGUAGE-3 & LANGUAGE-5: profile_due_total stays pinned on sub-deck filter & shared switcher renders."""
    import subprocess

    client, _, _ = signed_in_client(tmp_path)
    active = client.get("/api/profiles").json()["active_profile"]

    # Add 15 new cards into a single deck so its raw new_count exceeds daily_new_limit (12)
    extra_cards = [
        {"deck": "Big Deck", "card_type": "recall", "front": f"Prompt {i}", "back": f"Target {i}"}
        for i in range(15)
    ]
    assert client.post("/api/cards/import", json={"cards": extra_cards}).status_code == 200

    q_all = client.get("/api/review/queue").json()
    assert q_all["profile_due_total"] == active["daily_new_limit"]
    assert q_all["queue_due_total"] == q_all["profile_due_total"]
    assert q_all["remaining_new"] == active["daily_new_limit"]
    big_deck = next(d for d in q_all["decks"] if d["deck"] == "Big Deck")
    assert big_deck["new_count"] == 15
    assert big_deck["new_available"] == active["daily_new_limit"]
    assert big_deck["due_available"] == active["daily_new_limit"]
    assert all(d["due_available"] <= q_all["profile_due_total"] for d in q_all["decks"])

    # Add a 1-card deck, grade it -> filtering to that now-0-due deck keeps profile_due_total > 0!
    one_card = client.post(
        "/api/cards",
        json={"deck": "Solo Deck", "card_type": "recall", "front": "Solo front", "back": "Solo back"},
    ).json()["card"]
    q_solo_before = client.get("/api/review/queue?deck=Solo+Deck").json()
    assert q_solo_before["queue_due_total"] == 1
    assert q_solo_before["profile_due_total"] == active["daily_new_limit"]

    assert client.post("/api/review/grade", json={"card_id": one_card["id"], "grade": 3}).status_code == 200
    q_solo_after = client.get("/api/review/queue?deck=Solo+Deck").json()
    assert q_solo_after["queue_due_total"] == 0
    assert q_solo_after["cards"] == []
    assert q_solo_after["profile_due_total"] == active["daily_new_limit"] - 1
    assert q_solo_after["remaining_new"] == active["daily_new_limit"] - 1

    # Node runtime check: review.js pins #tab-due-badge/'All Decks'/#kpi-due to profile_due_total,
    # optimistically decrements active sub-deck chip on grade, restores on Undo,
    # and renderWorkspaceProfileBar shows across Review/Watch/Speak for 2+ profiles.
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    review_url = (static_dir / "js" / "views" / "review.js").as_uri()
    state_url = (static_dir / "js" / "state.js").as_uri()

    script = f"""
import module from "node:module";

const mockToolboxUi = `
export function createQueryEpoch() {{ return {{ next() {{ return {{ isCurrent: () => true, signal: undefined }}; }} }}; }}
export function showToast() {{ return {{ dismiss() {{}} }}; }}
export function showUndoToast() {{ return {{ dismiss() {{}} }}; }}
export function swapPanel(_r, fn) {{ fn?.(); }}
export function tbIcon() {{ return globalThis.document.createElement("span"); }}
export function formatModelLabel(m) {{ return String(m || ""); }}
export function scrollIntoViewSafe() {{}}
export function getTimezoneHeaders() {{ return {{}}; }}
export function getEffectiveTimezone() {{ return "UTC"; }}
export function syncTimezoneCookie() {{}}
export function checkServerAwake() {{ return Promise.resolve(true); }}
export function createOfflineQueue() {{
  return {{
    enqueue: async () => ({{}}),
    list: async () => [],
    remove: async () => {{}},
    count: async () => 0,
    clear: async () => {{}},
    setUserScope: () => {{}},
    claimUnowned: async () => {{}},
  }};
}}
`;

module.registerHooks({{
  resolve(specifier, context, nextResolve) {{
    if (specifier === "toolbox-ui") {{
      return {{ url: "data:text/javascript," + encodeURIComponent(mockToolboxUi), shortCircuit: true }};
    }}
    return nextResolve(specifier, context);
  }},
}});

const elements = new Map();
function makeEl(tag = "div", id = "") {{
  const attrs = new Map();
  const el = {{
    tagName: tag.toUpperCase(),
    id,
    hidden: false,
    disabled: false,
    className: "",
    textContent: "",
    value: "",
    dataset: {{}},
    style: {{ setProperty() {{}} }},
    children: [],
    classList: {{
      add() {{}},
      remove() {{}},
      toggle() {{}},
      contains() {{ return false; }},
    }},
    setAttribute(k, v) {{ attrs.set(k, String(v)); }},
    getAttribute(k) {{ return attrs.get(k) ?? ""; }},
    removeAttribute(k) {{ attrs.delete(k); }},
    addEventListener() {{}},
    append(...nodes) {{ this.children.push(...nodes); }},
    replaceChildren(...nodes) {{ this.children = [...nodes]; }},
    querySelector(sel) {{
      if (sel === "span") return this.children.find((c) => c.tagName === "SPAN") || null;
      return null;
    }},
    querySelectorAll() {{ return []; }},
  }};
  if (id) elements.set(id, el);
  return el;
}}

globalThis.window = globalThis;
globalThis.document = {{
  getElementById(id) {{
    if (!elements.has(id)) makeEl("div", id);
    return elements.get(id);
  }},
  createElement: (tag) => makeEl(tag),
  createTextNode: (t) => ({{ textContent: t }}),
  querySelector: () => null,
  querySelectorAll: () => [],
  activeElement: null,
}};
globalThis.fetch = async (url) => {{
  if (url === "/api/review/grade") {{
    return {{ ok: true, status: 200, json: async () => ({{ ok: true, review_log_id: "rev_1", card: {{ id: "c_a1" }} }}) }};
  }}
  if (url === "/api/review/undo") {{
    return {{ ok: true, status: 200, json: async () => ({{ ok: true, card: {{ id: "c_a1", deck: "Deck A", state: "new", front: "F", back: "B", card_type: "recall" }} }}) }};
  }}
  return {{ ok: true, status: 200, json: async () => ({{}}) }};
}};

const {{ state }} = await import({state_url!r});
const {{
  renderReviewTab,
  renderWorkspaceProfileBar,
  submitReviewGrade,
  undoLastReviewGrade,
}} = await import({review_url!r});

const pEs = {{ id: "p_es", name: "Spanish — Travel", target_lang: "es", spoken_dialect: "es-MX", listening_dialect: "es-MX", cefr_level: "B1", due_count: 10, card_count: 20 }};
const pFr = {{ id: "p_fr", name: "French — Paris", target_lang: "fr", spoken_dialect: "fr-FR", listening_dialect: "fr-FR", cefr_level: "A2", due_count: 6, card_count: 12 }};
state.user = {{ id: "u1", accent_mode: "deep" }};
state.profile = pEs;
state.profiles = [pEs, pFr];

// Shared workspace profile bar visibility across tabs (2+ profiles)
for (const tab of ["review", "watch", "speak"]) {{
  state.activeTab = tab;
  renderWorkspaceProfileBar();
  if (document.getElementById("workspace-profile-bar").hidden !== false) {{
    throw new Error("Expected #workspace-profile-bar visible on tab " + tab);
  }}
  if (document.getElementById("workspace-profile-chips").children.length !== 2) {{
    throw new Error("Expected 2 profile chips on tab " + tab);
  }}
}}
state.activeTab = "profile";
renderWorkspaceProfileBar();
if (document.getElementById("workspace-profile-bar").hidden !== true) {{
  throw new Error("Expected #workspace-profile-bar hidden on profile tab");
}}
state.activeTab = "review";
state.profiles = [pEs];
renderWorkspaceProfileBar();
if (document.getElementById("workspace-profile-bar").hidden !== true) {{
  throw new Error("Expected #workspace-profile-bar hidden with 1 profile");
}}

// Filtered sub-deck preserves profile_due_total on All Decks, #kpi-due, and #tab-due-badge
state.profiles = [pEs, pFr];
state.reviewDeckFilter = "Deck A";
const cardA = {{ id: "c_a1", profile_id: "p_es", deck: "Deck A", card_type: "recall", front: "Hi", back: "Hola", state: "new", reps: 0, interval_previews: {{ "3": "1d" }} }};
state.reviewQueue = {{
  profile: pEs,
  cards: [cardA],
  profile_due_total: 10,
  queue_due_total: 3,
  due_total: 3,
  remaining_new: 10,
  reviewed_today: 0,
  streak_days: 4,
  decks: [
    {{ deck: "Deck A", total: 3, due_review: 0, new_count: 3, new_available: 3, due_available: 3 }},
    {{ deck: "Deck B", total: 12, due_review: 0, new_count: 12, new_available: 10, due_available: 10 }},
  ],
}};
state.reviewIndex = 0;
state.cardRevealed = true;
renderReviewTab();

function readChipCounts() {{
  const map = new Map();
  for (const btn of document.getElementById("review-deck-chips").children) {{
    const label = btn.children[0]?.textContent || "";
    const cnt = btn.children[1]?.children[0]?.textContent || "";
    map.set(label, Number(cnt));
  }}
  return map;
}}

const beforeCounts = readChipCounts();
if (beforeCounts.get("All Decks") !== 10 || beforeCounts.get("Deck A") !== 3 || beforeCounts.get("Deck B") !== 10) {{
  throw new Error("Unexpected initial chip counts: " + JSON.stringify([...beforeCounts]));
}}
if (document.getElementById("kpi-due").textContent !== "10") throw new Error("Expected #kpi-due pinned to 10");
if (document.getElementById("tab-due-badge").textContent !== "10") throw new Error("Expected #tab-due-badge pinned to 10");

// Grading a card in Deck A decrements All Decks (10->9), Deck A (3->2), AND caps Deck B (10->9)
await submitReviewGrade(cardA, 3);
const afterCounts = readChipCounts();
if (afterCounts.get("All Decks") !== 9 || afterCounts.get("Deck A") !== 2 || afterCounts.get("Deck B") !== 9) {{
  throw new Error("Unexpected post-grade chip counts: " + JSON.stringify([...afterCounts]));
}}
if (document.getElementById("tab-due-badge").textContent !== "9") throw new Error("Expected #tab-due-badge decremented to 9");

// Undo restores exact counts across All Decks, Deck A, and Deck B
await undoLastReviewGrade();
const undoneCounts = readChipCounts();
if (undoneCounts.get("All Decks") !== 10 || undoneCounts.get("Deck A") !== 3 || undoneCounts.get("Deck B") !== 10) {{
  throw new Error("Unexpected post-undo chip counts: " + JSON.stringify([...undoneCounts]));
}}
console.log("REVIEW_COUNTS_AND_SWITCHER_OK");
"""
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Review counts/switcher Node test failed:\n{proc.stderr}\n{proc.stdout}"
    assert "REVIEW_COUNTS_AND_SWITCHER_OK" in proc.stdout

