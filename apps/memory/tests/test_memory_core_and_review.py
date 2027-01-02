"""Unit & API tests for Memory decks, cards, interleaved FSRS queue, undo, insights, and sync."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _tiny_png() -> bytes:
    import base64

    # 1x1 PNG
    return base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )


def test_decks_cards_interleaving_and_global_due_badge_invariance(
    memory_client: tuple[TestClient, Any],
) -> None:
    client, _app = memory_client

    # Create two decks: Spanish (capped at 1 new/day, TTS es-MX) and People (unlimited)
    r1 = client.post(
        "/api/decks",
        json={"name": "Spanish (MX)", "daily_new_limit": 1, "tts_dialect": "es-MX"},
    )
    assert r1.status_code == 200
    d_es = r1.json()["deck"]

    r2 = client.post("/api/decks", json={"name": "People & Names"})
    assert r2.status_code == 200
    d_ppl = r2.json()["deck"]

    # Add 2 new cards to Spanish (only 1 should enter queue due to daily_new_limit=1)
    assert (
        client.post(
            "/api/cards",
            json={"deck": "Spanish (MX)", "front": "Hola", "back": "Hello", "audio_first": True},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/cards",
            json={"deck": "Spanish (MX)", "card_type": "cloze", "front": "Yo {{c1::soy}} Ana."},
        ).status_code
        == 200
    )
    # Add 2 new cards to People & Names
    assert (
        client.post(
            "/api/cards",
            json={"deck": "People & Names", "front": "Neighbor", "back": "Maya"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/cards",
            json={"deck": "People & Names", "front": "Barista", "back": "Carlos"},
        ).status_code
        == 200
    )

    # All Decks queue: 1 Spanish + 2 People = 3 due total, interleaved across decks
    q_all = client.get("/api/review/queue").json()
    assert q_all["due_total"] == 3
    assert q_all["queue_due_count"] == 3
    assert len(q_all["cards"]) == 3
    assert q_all["cards"][0]["deck_id"] != q_all["cards"][1]["deck_id"]

    # Filtering to Spanish MUST NOT corrupt global due_total (remains 3!)
    q_es = client.get(f"/api/review/queue?deck_id={d_es['id']}").json()
    assert q_es["due_total"] == 3
    assert q_es["queue_due_count"] == 1
    assert len(q_es["cards"]) == 1
    assert q_es["cards"][0]["effective_tts_dialect"] == "es-MX"

    # Grade the Spanish card, then undo it cleanly
    cid = q_es["cards"][0]["id"]
    g = client.post(
        "/api/review/grade",
        json={"card_id": cid, "grade": 3, "client_review_id": "rev_c1"},
    )
    assert g.status_code == 200
    rev_id = g.json()["review_id"]
    assert g.json()["card"]["reps"] == 1

    # Duplicate client_review_id is idempotent
    g_dup = client.post(
        "/api/review/grade",
        json={"card_id": cid, "grade": 3, "client_review_id": "rev_c1"},
    )
    assert g_dup.status_code == 200
    assert g_dup.json()["duplicate"] is True

    # Undo restores card to new state
    u = client.post("/api/review/undo", json={"review_id": rev_id})
    assert u.status_code == 200
    assert u.json()["card"]["state"] == "new"
    assert u.json()["card"]["reps"] == 0

    # Offline batch sync
    sync = client.post(
        "/api/review/sync",
        json={
            "reviews": [
                {"card_id": cid, "grade": 3, "client_review_id": "off_1"},
                {"card_id": cid, "grade": 3, "client_review_id": "off_1"},
            ]
        },
    )
    assert sync.status_code == 200
    assert sync.json()["synced"] == 1
    assert sync.json()["deduped"] == 1

    # Insights endpoint
    ins = client.get("/api/review/insights").json()
    assert len(ins["forecast"]) == 7
    assert ins["counts"]["total"] == 4
    assert d_ppl["id"]


def test_card_media_upload_svg_sanitization_and_export(
    memory_client: tuple[TestClient, Any],
) -> None:
    client, _app = memory_client
    payload = {
        "deck": "People & Names",
        "front": "Met at conference",
        "back": "Dr. Lin",
        "svg_markup": '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script><circle cx="5" cy="5" r="4" onclick="x()"/></svg>',
    }
    resp = client.post(
        "/api/cards",
        data={"payload_json": json.dumps(payload)},
        files={"file": ("face.png", _tiny_png(), "image/png")},
    )
    assert resp.status_code == 200
    card = resp.json()["card"]
    assert card["has_front_media"] is True
    assert "<script" not in card["svg_markup"]
    assert "onclick" not in card["svg_markup"]

    img_resp = client.get(card["front_media_url"])
    assert img_resp.status_code == 200
    assert img_resp.headers["content-type"].startswith("image/")

    csv_resp = client.get("/api/export?format=csv")
    assert csv_resp.status_code == 200
    assert "Dr. Lin" in csv_resp.text


def test_share_target_fallback_and_sample_workspace(memory_settings: Settings) -> None:
    app = create_app(settings=memory_settings)
    client = TestClient(app, base_url="http://127.0.0.1:8220")
    r_post = client.post("/share-target", follow_redirects=False)
    assert r_post.status_code == 303
    assert "share_error=sw_not_ready" in r_post.headers["location"]

    # Seed sample workspace directly and verify sample decks exist
    from app.db.sample_data import seed_memory_sample

    seed_memory_sample(app.state.db, "admin+sample@example.test")
    sample_user = app.state.db.get_user_by_email("admin+sample@example.test")
    assert sample_user is not None
    decks = app.state.db.list_decks(sample_user["id"])
    names = {d["name"] for d in decks}
    assert {"Spanish (MX)", "Astrophysics", "Linear Algebra", "People & Names"}.issubset(names)
    assert Path(memory_settings.db_path).is_file()

    # Exercise real HTTP Sample Workspace enter / reset / exit endpoints
    assert client.post("/api/auth/dev").status_code == 200
    r_enter = client.post("/api/sample-workspace/enter", json={"scenario": "rich", "role": "member"})
    assert r_enter.status_code == 200, r_enter.text
    r_decks = client.get("/api/decks")
    assert r_decks.status_code == 200
    deck_names = {d["name"] for d in r_decks.json()["decks"]}
    assert {"Spanish (MX)", "Astrophysics", "Linear Algebra", "People & Names"}.issubset(deck_names)

    r_empty = client.post("/api/sample-workspace/enter", json={"scenario": "empty", "role": "member"})
    assert r_empty.status_code == 200, r_empty.text
    assert client.get("/api/decks").json()["decks"] == []

    r_reset = client.post("/api/sample-workspace/reset", json={"scenario": "rich"})
    assert r_reset.status_code == 200, r_reset.text
    assert len(client.get("/api/decks").json()["decks"]) == 4

    r_exit = client.post("/api/sample-workspace/exit")
    assert r_exit.status_code == 200, r_exit.text


def test_memory_advisor_threads_and_katex_csp(memory_settings: Settings) -> None:
    app = create_app(settings=memory_settings)
    client = TestClient(app, base_url="http://127.0.0.1:8220")
    assert client.post("/api/auth/dev").status_code == 200

    # Advisor threads route uses user_id owner column cleanly (no SQLite column mismatch)
    r_list = client.get("/api/advisor/threads")
    assert r_list.status_code == 200
    assert r_list.json()["threads"] == []

    r_create = client.post("/api/advisor/threads", json={"title": "Leech review"})
    assert r_create.status_code == 200
    tid = r_create.json()["thread"]["id"]
    r_list2 = client.get("/api/advisor/threads")
    assert r_list2.status_code == 200
    assert any(t["id"] == tid for t in r_list2.json()["threads"])

    # Shell HTML CSP allows KaTeX CDN script/style/font
    r_home = client.get("/")
    assert r_home.status_code == 200
    csp = r_home.headers.get("content-security-policy", "")
    assert "https://cdn.jsdelivr.net" in csp
