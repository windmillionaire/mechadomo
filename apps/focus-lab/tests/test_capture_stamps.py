"""Tests for POLISH-FOCUS-2: SQLite Capture Stamps CRUD, export, isolation, and UI contract."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_focus_app
from tests.conftest import login_as, make_settings, make_user_client


def test_capture_stamps_crud_normalization_cap_export_and_isolation(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    anon = TestClient(app)
    client = TestClient(app)

    # Unauthenticated blocked
    assert anon.get("/api/stamps").status_code == 401
    assert anon.post("/api/stamps", json={"name": "Morning", "focus": 3}).status_code == 401

    login_as(client, cfg, "admin@example.com")

    # Initially empty on both /api/stamps and /api/dashboard
    assert client.get("/api/stamps").json()["stamps"] == []
    assert client.get("/api/dashboard?today=2026-12-24").json()["capture_stamps"] == []

    vyv = client.post(
        "/api/medications",
        json={"name": "Vyvanse", "dose": "30mg", "med_type": "stimulant"},
    ).json()["medication"]

    # Reject empty content (no rating/med/tag/note)
    assert client.post("/api/stamps", json={"name": "Empty stamp"}).status_code == 400
    # Reject whitespace-only name
    assert client.post("/api/stamps", json={"name": "   ", "focus": 3}).status_code == 400

    # Create a full stamp with rating, med_events, tags, and note
    res_create = client.post(
        "/api/stamps",
        json={
            "name": "Morning med + protein",
            "focus": 2,
            "mood": 3,
            "energy": 2,
            "med_events": [{"med_id": vyv["id"], "event": "took_med"}],
            "tags": ["ate_protein", "good_sleep"],
            "note": "Took with eggs",
        },
    )
    assert res_create.status_code == 200, res_create.text
    created = res_create.json()["stamp"]
    assert created["id"].startswith("stp_")
    assert created["name"] == "Morning med + protein"
    assert created["focus"] == 2
    assert created["mood"] == 3
    assert created["energy"] == 2
    assert created["med_event"] == "took_med"
    assert created["med_id"] == vyv["id"]
    assert created["med_name"] == "Vyvanse 30mg"
    assert created["med_events"] == [
        {
            "med_id": vyv["id"],
            "med_name": "Vyvanse 30mg",
            "med_type": "stimulant",
            "event": "took_med",
        }
    ]
    assert created["tags"] == ["ate_protein", "good_sleep"]
    assert created["note"] == "Took with eggs"

    # Dashboard includes capture_stamps
    dash = client.get("/api/dashboard?today=2026-12-24").json()
    assert len(dash["capture_stamps"]) == 1
    assert dash["capture_stamps"][0]["id"] == created["id"]

    # Case-insensitive same-name create updates in place instead of duplicating
    res_upsert = client.post(
        "/api/stamps",
        json={"name": "morning med + protein", "focus": 3, "tags": ["ate_protein"]},
    )
    assert res_upsert.status_code == 200
    assert res_upsert.json()["stamp"]["id"] == created["id"]
    assert res_upsert.json()["stamp"]["focus"] == 3
    assert len(client.get("/api/stamps").json()["stamps"]) == 1

    # Create a second stamp and test PATCH (rename + edit + duplicate-name guard)
    s2 = client.post(
        "/api/stamps",
        json={"name": "Afternoon dip", "focus": 1, "mood": 1, "med_event": "wearing_off"},
    ).json()["stamp"]
    assert s2["med_events"][0]["event"] == "wearing_off"

    patched = client.patch(
        f"/api/stamps/{s2['id']}",
        json={"name": "Late afternoon dip", "tags": ["caffeine"]},
    )
    assert patched.status_code == 200
    assert patched.json()["stamp"]["name"] == "Late afternoon dip"
    assert patched.json()["stamp"]["tags"] == ["caffeine"]
    assert patched.json()["stamp"]["focus"] == 1

    # Duplicate name on PATCH rejected with 400
    assert (
        client.patch(f"/api/stamps/{s2['id']}", json={"name": "Morning Med + Protein"}).status_code == 400
    )

    # Clearing all content on PATCH rejected with 400
    assert (
        client.patch(
            f"/api/stamps/{s2['id']}",
            json={"focus": None, "mood": None, "energy": None, "med_events": [], "tags": [], "note": ""},
        ).status_code
        == 400
    )

    # JSON export includes capture_stamps
    exp_json = client.get("/api/export?format=json").json()
    assert len(exp_json["data"]["capture_stamps"]) == 2

    # Strict per-user isolation: User B cannot see, edit, delete User A's stamps or med_id
    client_b, _ = make_user_client(app, cfg, email="son@example.com", name="Son")
    assert client_b.get("/api/stamps").json()["stamps"] == []
    assert client_b.patch(f"/api/stamps/{created['id']}", json={"name": "Hijack"}).status_code == 404
    assert client_b.delete(f"/api/stamps/{created['id']}").status_code == 404
    b_stamp = client_b.post(
        "/api/stamps",
        json={"name": "Own stamp", "med_events": [{"med_id": vyv["id"], "event": "took_med"}]},
    ).json()["stamp"]
    assert b_stamp["med_id"] == ""
    assert b_stamp["med_name"] == ""

    # Cap at 12 stamps per user
    for i in range(3, 13):
        assert client.post("/api/stamps", json={"name": f"Stamp {i}", "focus": 2}).status_code == 200
    assert len(client.get("/api/stamps").json()["stamps"]) == 12
    over_cap = client.post("/api/stamps", json={"name": "Stamp 13", "focus": 2})
    assert over_cap.status_code == 400
    assert "12" in over_cap.json()["detail"]

    # Delete removes stamp cleanly and 404s on repeat
    assert client.delete(f"/api/stamps/{s2['id']}").status_code == 200
    assert client.delete(f"/api/stamps/{s2['id']}").status_code == 404
    assert len(client.get("/api/stamps").json()["stamps"]) == 11


def test_capture_stamps_ui_markup_no_dead_localstorage_and_coarse_touch_targets(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)

    html = client.get("/").text
    assert 'id="quick-presets-bar"' in html
    assert 'id="quick-presets-row"' in html
    assert 'id="pulse-save-stamp-btn"' in html
    assert 'id="save-stamp-dialog"' in html
    assert 'id="save-stamp-form"' in html
    assert 'id="save-stamp-name"' in html
    assert 'placeholder="e.g. Morning med + protein"' in html

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    for js_file in static_dir.rglob("*.js"):
        src = js_file.read_text(encoding="utf-8")
        assert "focus.quickPresets" not in src, f"Stale localStorage preset key in {js_file}"
        assert "loadQuickPresetsFromStorage" not in src, f"Dead preset storage helper in {js_file}"

    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    assert ".preset-run-btn" in css
    assert ".preset-del-btn" in css
    # Coarse pointer >=44px touch targets
    coarse_idx = css.index("@media (pointer: coarse)")
    coarse_block = css[coarse_idx:]
    assert ".preset-run-btn" in coarse_block
    assert ".preset-del-btn" in coarse_block
    assert "var(--target-size)" in coarse_block
