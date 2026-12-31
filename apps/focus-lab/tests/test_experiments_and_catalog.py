from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.main import create_focus_app
from tests.conftest import FakeCoachRunner, login_as, make_settings


def test_experiment_dealer_and_full_lifecycle(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # Deal 3 low+medium effort experiments (should never include high)
    deal1 = client.get("/api/catalog/deal?goal=all&effort=low_medium&count=3").json()
    assert len(deal1["items"]) == 3
    assert all(item["effort"] in {"low", "medium"} for item in deal1["items"])

    # Deal 3 more excluding first batch
    keys1 = [i["key"] for i in deal1["items"]]
    deal2 = client.get(f"/api/catalog/deal?goal=all&effort=low_medium&count=3&exclude={','.join(keys1)}").json()
    keys2 = [i["key"] for i in deal2["items"]]
    assert set(keys1).isdisjoint(set(keys2))

    # Start first dealt experiment
    chosen = deal1["items"][0]
    created = client.post(
        "/api/experiments",
        json={"catalog_key": chosen["key"], "start_date": "2026-12-18"},
    ).json()["experiment"]
    exp_id = created["id"]

    # Check in 4 days -> ready for verdict
    for d in ("2026-12-18", "2026-12-19", "2026-12-20", "2026-12-21"):
        r = client.put(f"/api/experiments/{exp_id}/checkin", json={"local_date": d, "status": "done"})
        assert r.status_code == 200

    dash = client.get("/api/dashboard?today=2026-12-24").json()
    exp_view = next(e for e in dash["analytics"]["experiments"] if e["id"] == exp_id)
    assert exp_view["ready_for_verdict"] is True
    assert exp_view["cycle_done"] == 4

    # Call verdict -> shelf with past rotate_after_date to verify rotate_ready
    patched = client.patch(
        f"/api/experiments/{exp_id}",
        json={
            "status": "shelved",
            "verdict_helped": "helped",
            "verdict_effort": "easy",
            "verdict_note": "Helped a lot until novelty faded",
            "rotate_after_date": "2026-12-23",
        },
    ).json()["experiment"]
    assert patched["status"] == "shelved"

    dash2 = client.get("/api/dashboard?today=2026-12-24").json()
    assert any(e["id"] == exp_id for e in dash2["analytics"]["rotate_ready"])

    # Ensure already-started catalog_key is not dealt again
    deal_after = client.get("/api/catalog/deal?goal=all&effort=all&count=6").json()
    assert all(item["key"] != chosen["key"] for item in deal_after["items"])


def test_active_experiment_partial_backfill_streak_days_remaining_and_impact(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    exp = client.post(
        "/api/experiments",
        json={"catalog_key": "protein_first", "start_date": "2026-12-20", "target_days": 7},
    ).json()["experiment"]
    eid = exp["id"]

    # Seed focus/mood pulses on both on-days and off-days for live impact preview
    for d, focus, mood in (
        ("2026-12-18", 1, 1),
        ("2026-12-19", 1, 2),
        ("2026-12-20", 3, 3),
        ("2026-12-21", 2, 2),
        ("2026-12-22", 3, 3),
        ("2026-12-23", 3, 3),
    ):
        assert client.post(
            "/api/pulses",
            json={"local_date": d, "time_label": "10:00", "focus": focus, "mood": mood},
        ).status_code == 200

    # Backfill 4 consecutive days including an honest 'partial' day
    for d, status in (
        ("2026-12-20", "done"),
        ("2026-12-21", "partial"),
        ("2026-12-22", "done"),
        ("2026-12-23", "done"),
    ):
        assert client.put(
            f"/api/experiments/{eid}/checkin",
            json={"local_date": d, "status": status},
        ).status_code == 200

    # Today (2026-12-24) is still unlogged -> streak continues from yesterday (4d), 2d left
    dash1 = client.get("/api/dashboard?today=2026-12-24").json()
    e1 = next(e for e in dash1["analytics"]["experiments"] if e["id"] == eid)
    assert e1["elapsed_days"] == 5
    assert e1["days_remaining"] == 2
    assert e1["cycle_done"] == 4
    assert e1["cycle_partial"] == 1
    assert e1["current_streak"] == 4
    assert e1["done_dates"] == ["2026-12-20", "2026-12-21", "2026-12-22", "2026-12-23"]
    assert e1["partial_dates"] == ["2026-12-21"]
    assert e1["impact"]["sufficient"] is True
    assert e1["impact"]["focus_on"] == 2.75
    assert e1["impact"]["focus_off"] == 1.0

    # Mark today partial -> streak increments to 5
    assert client.put(
        f"/api/experiments/{eid}/checkin",
        json={"local_date": "2026-12-24", "status": "partial"},
    ).status_code == 200
    dash2 = client.get("/api/dashboard?today=2026-12-24").json()
    e2 = next(e for e in dash2["analytics"]["experiments"] if e["id"] == eid)
    assert e2["today_status"] == "partial"
    assert e2["current_streak"] == 5
    assert e2["cycle_partial"] == 2

    # Mark today skipped -> streak resets to 0
    assert client.put(
        f"/api/experiments/{eid}/checkin",
        json={"local_date": "2026-12-24", "status": "skipped"},
    ).status_code == 200
    dash3 = client.get("/api/dashboard?today=2026-12-24").json()
    e3 = next(e for e in dash3["analytics"]["experiments"] if e["id"] == eid)
    assert e3["today_status"] == "skipped"
    assert e3["current_streak"] == 0

    # Clear today's check-in -> streak restores to 4
    assert client.delete(f"/api/experiments/{eid}/checkin/2026-12-24").status_code == 200
    dash4 = client.get("/api/dashboard?today=2026-12-24").json()
    e4 = next(e for e in dash4["analytics"]["experiments"] if e["id"] == eid)
    assert e4["today_status"] == ""
    assert e4["current_streak"] == 4


def test_pattern_matched_lab_deck_recommendations(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    vyv = client.post(
        "/api/medications",
        json={"name": "Vyvanse", "dose": "30mg", "med_type": "stimulant"},
    ).json()["medication"]

    # Seed signals:
    # - 4 med + caffeine days with low mood, phone_spiral, and afternoon crashes
    # - 4 med + no-caffeine days with high mood/focus (clean baseline)
    for d in ("2026-12-16", "2026-12-17", "2026-12-18", "2026-12-19"):
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T08:30:00+00:00",
                "time_label": "08:30",
                "focus": 1,
                "mood": 1,
                "energy": 3,
                "med_events": [{"med_id": vyv["id"], "event": "took_med"}],
                "tags": ["caffeine", "phone_spiral"],
            },
        ).status_code == 200
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T15:00:00+00:00",
                "time_label": "15:00",
                "focus": 1,
                "mood": 1,
                "energy": 1,
                "med_events": [{"med_id": vyv["id"], "event": "crash"}],
            },
        ).status_code == 200

    for d in ("2026-12-20", "2026-12-21", "2026-12-22", "2026-12-23"):
        assert client.post(
            "/api/pulses",
            json={
                "local_date": d,
                "occurred_at": f"{d}T08:30:00+00:00",
                "time_label": "08:30",
                "focus": 3,
                "mood": 3,
                "energy": 2,
                "med_events": [{"med_id": vyv["id"], "event": "took_med"}],
                "tags": ["ate_protein"],
            },
        ).status_code == 200

    deal = client.get(
        "/api/catalog/deal?goal=all&effort=low_medium&count=3&today=2026-12-24&window_days=30"
    ).json()
    items = deal["items"]
    assert len(items) == 3
    keys = [i["key"] for i in items]
    # Top matched recommendations should surface ahead of alphabetical defaults
    assert "no_caffeine_with_meds" in keys
    assert "phone_other_room_20m" in keys
    assert all(i.get("match_reason", "").startswith("Matched:") for i in items)

    # Goal-scoped meds deal surfaces crash & caffeine matched experiments
    meds_deal = client.get(
        "/api/catalog/deal?goal=meds&effort=low_medium&count=3&today=2026-12-24&window_days=30"
    ).json()["items"]
    meds_keys = [i["key"] for i in meds_deal]
    assert meds_keys[0] == "no_caffeine_with_meds"
    assert "afternoon_water_snack" in meds_keys
    assert all(i.get("match_reason", "").startswith("Matched:") for i in meds_deal)

    # Starting a matched experiment excludes it from future deals
    assert client.post(
        "/api/experiments",
        json={"catalog_key": "no_caffeine_with_meds", "start_date": "2026-12-24"},
    ).status_code == 200
    after = client.get(
        "/api/catalog/deal?goal=meds&effort=low_medium&count=3&today=2026-12-24&window_days=30"
    ).json()["items"]
    assert all(i["key"] != "no_caffeine_with_meds" for i in after)


def test_multimodal_extract_endpoints_and_canonical_svg_close_buttons(tmp_path: Path) -> None:
    import base64
    from dataclasses import replace
    from unittest.mock import MagicMock, patch

    from toolbox_core.testing import audit_close_button_glyphs

    cfg = replace(make_settings(tmp_path), gemini_api_key="test-gemini-key")
    app = create_focus_app(cfg, coach_runner=FakeCoachRunner("ok"))
    anon = TestClient(app)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    png_bytes = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
    )

    def _mock_gemini(payload: dict[str, Any]) -> MagicMock:
        m = MagicMock()
        m.ok = True
        m.status_code = 200
        m.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]
        }
        return m

    # Unauth & empty validation
    for route in ("/api/medications/extract", "/api/experiments/extract"):
        assert anon.post(route, data={"text": "sample"}).status_code == 401
        assert client.post(route).status_code == 400

    # 1. POST /api/medications/extract (Rx bottle photo -> normalized fields + photo purged)
    med_payload = {
        "name": "Vyvanse",
        "dose": "30mg",
        "med_type": "stimulant",
        "notes": "Take 1 capsule every morning with breakfast",
    }
    with patch("toolbox_core.gemini_extract.requests.post", return_value=_mock_gemini(med_payload)):
        r_med = client.post(
            "/api/medications/extract",
            files={"file": ("rx_bottle.png", png_bytes, "image/png")},
        )
    assert r_med.status_code == 200, r_med.text
    med_body = r_med.json()
    assert med_body["ok"] is True
    assert med_body["photo_purged"] is True
    assert med_body["extracted"] == med_payload

    # Text-only medication extraction + fallback normalization on unknown med_type
    with patch(
        "toolbox_core.gemini_extract.requests.post",
        return_value=_mock_gemini({"name": "Magnesium Glycinate", "dose": "400mg", "med_type": "supplement", "notes": "bedtime"}),
    ):
        r_med_txt = client.post("/api/medications/extract", data={"text": "Magnesium Glycinate 400mg bedtime"})
    assert r_med_txt.status_code == 200
    assert r_med_txt.json()["photo_purged"] is False
    assert r_med_txt.json()["extracted"]["med_type"] == "supplement"

    # 2. POST /api/experiments/extract (therapy note screenshot + trial_days snapping)
    exp_payload = {
        "name": "Phone in hallway for 20m",
        "rule": "Leave phone outside the room during the first 20-minute study block.",
        "area": "focus",
        "effort": "low",
        "trial_days": 10,  # snaps to nearest valid option (7)
    }
    with patch("toolbox_core.gemini_extract.requests.post", return_value=_mock_gemini(exp_payload)):
        r_exp = client.post(
            "/api/experiments/extract",
            files={"file": ("adhd_tip.png", png_bytes, "image/png")},
            data={"mode": "experiment"},
        )
    assert r_exp.status_code == 200, r_exp.text
    exp_body = r_exp.json()
    assert exp_body["ok"] is True
    assert exp_body["photo_purged"] is True
    assert exp_body["extracted"]["name"] == "Phone in hallway for 20m"
    assert exp_body["extracted"]["area"] == "focus"
    assert exp_body["extracted"]["effort"] == "low"
    assert exp_body["extracted"]["trial_days"] == 7

    # Habit mode text-only extraction
    habit_payload = {
        "name": "Morning protein before meds",
        "rule": "Eat 20g+ protein within 30 minutes of taking morning medication.",
        "area": "meds",
        "effort": "low",
        "trial_days": 14,
    }
    with patch("toolbox_core.gemini_extract.requests.post", return_value=_mock_gemini(habit_payload)):
        r_hab = client.post("/api/experiments/extract", data={"text": "Protein before Vyvanse", "mode": "habit"})
    assert r_hab.status_code == 200
    assert r_hab.json()["extracted"]["area"] == "meds"
    assert r_hab.json()["extracted"]["trial_days"] == 14

    # 3. Missing GEMINI_API_KEY returns graceful 503
    no_key_cfg = replace(make_settings(tmp_path / "nokey"), gemini_api_key="")
    c_nokey = TestClient(create_focus_app(no_key_cfg, coach_runner=FakeCoachRunner("ok")))
    login_as(c_nokey, no_key_cfg, "admin@example.com")
    r_503 = c_nokey.post("/api/medications/extract", data={"text": "Vyvanse 30mg"})
    assert r_503.status_code == 503
    assert "GEMINI_API_KEY" in r_503.json()["detail"]

    # 4. Canonical SVG close-button audit, content-hashed assets, unified Autofill toggles, and untouched #pulse-form
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    assert audit_close_button_glyphs(static_dir) == []
    assert not (static_dir / "sw.js").exists()
    assert not (static_dir / "markdown.js").exists()
    assert not (static_dir / "offline_queue.js").exists()
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")

    assert "btn btn-icon icon-btn" not in html
    assert "@layer app" in css
    assert 'id="med-mode-toggle"' in html
    assert 'id="exp-mode-toggle"' in html
    assert 'id="pulse-form"' in html
    assert "<!-- TOOLBOX_UI_HEAD -->" in html
    assert 'href="/static/styles.css"' in html
    assert 'src="/static/app.js"' in html
    patterns_js = (static_dir / "js" / "views" / "patterns.js").read_text(encoding="utf-8")
    assert 'from "../../charts.js"' in patterns_js
    assert "?v=" not in html
    assert "?v=" not in app_js
    for js_file in static_dir.rglob("*.js"):
        assert "?v=" not in js_file.read_text(encoding="utf-8"), f"Manual ?v= in {js_file}"

    sw_resp = client.get("/sw.js")
    assert sw_resp.status_code == 200
    assert "/static/v/" in sw_resp.text
    assert "/js/advisor.js" in sw_resp.text
    assert "/js/views/patterns.js" in sw_resp.text
    assert "/_toolbox/ui/v/" in sw_resp.text


def test_experiment_matched_7d_pre_trial_baseline_and_fallback(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # 1. Seed older non-done days (20-23 days before trial) with high scores (3/3/3)
    #    to verify they do NOT dilute the matched 7-day pre-trial window.
    for d in ("2026-11-26", "2026-11-27", "2026-11-28", "2026-11-29"):
        assert (
            client.post(
                "/api/pulses",
                json={"local_date": d, "time_label": "10:00", "focus": 3, "mood": 3, "energy": 3},
            ).status_code
            == 200
        )

    # 2. Seed 3 days in the matched 7-day pre-trial window (2026-12-13..2026-12-19) with low scores (1/1/2)
    for d in ("2026-12-14", "2026-12-16", "2026-12-19"):
        assert (
            client.post(
                "/api/pulses",
                json={"local_date": d, "time_label": "10:00", "focus": 1, "mood": 1, "energy": 2},
            ).status_code
            == 200
        )

    # 3. Start experiment on 2026-12-20 and log 3 done days with high scores (3/3/3)
    exp = client.post(
        "/api/experiments",
        json={"title": "Morning walk", "rule_text": "10m walk", "start_date": "2026-12-20", "target_days": 7},
    ).json()["experiment"]
    for d in ("2026-12-20", "2026-12-21", "2026-12-22"):
        assert (
            client.post(
                "/api/pulses",
                json={"local_date": d, "time_label": "10:00", "focus": 3, "mood": 3, "energy": 3},
            ).status_code
            == 200
        )
        assert (
            client.put(f"/api/experiments/{exp['id']}/checkin", json={"local_date": d, "status": "done"}).status_code
            == 200
        )

    # 4. Also create a second experiment starting 2026-12-05 whose 7d pre-trial window (Nov 28..Dec 4)
    #    Wait: pick start_date 2026-12-08 so pre-trial [Dec 1..Dec 7] has 0 logged days -> fallback!
    exp_fb = client.post(
        "/api/experiments",
        json={"title": "No phone before noon", "rule_text": "Phone away", "start_date": "2026-12-08", "target_days": 7},
    ).json()["experiment"]
    for d in ("2026-12-08", "2026-12-09"):
        assert (
            client.post(
                "/api/pulses",
                json={"local_date": d, "time_label": "10:00", "focus": 2, "mood": 2, "energy": 2},
            ).status_code
            == 200
        )
        assert (
            client.put(
                f"/api/experiments/{exp_fb['id']}/checkin", json={"local_date": d, "status": "done"}
            ).status_code
            == 200
        )

    dash = client.get("/api/dashboard?today=2026-12-24&window_days=30").json()
    exps_by_id = {e["id"]: e for e in dash["analytics"]["experiments"]}

    # Matched 7-day pre-trial debrief uses ONLY 2026-12-13..2026-12-19 (focus_off == 1.0, not diluted!)
    m_imp = exps_by_id[exp["id"]]["impact"]
    assert m_imp["sufficient"] is True
    assert m_imp["baseline_mode"] == "pre_trial_7d"
    assert m_imp["baseline_label"] == "Pre-trial 7d"
    assert m_imp["baseline_start"] == "2026-12-13"
    assert m_imp["baseline_end"] == "2026-12-19"
    assert m_imp["pre_trial_days"] == 3
    assert m_imp["off_days"] == 3
    assert m_imp["on_days"] == 3
    assert m_imp["focus_on"] == 3.0
    assert m_imp["focus_off"] == 1.0
    assert m_imp["focus_delta"] == 2.0
    assert m_imp["mood_delta"] == 2.0
    assert m_imp["energy_delta"] == 1.0
    assert exps_by_id[exp["id"]]["target_end_date"] == "2026-12-26"

    # Insufficient pre-trial window (<2 days) falls back cleanly to non-done days with explicit label
    fb_imp = exps_by_id[exp_fb["id"]]["impact"]
    assert fb_imp["sufficient"] is True
    assert fb_imp["baseline_mode"] == "all_off_days"
    assert fb_imp["baseline_label"] == "Non-done days"
    assert fb_imp["baseline_start"] == ""
    assert fb_imp["baseline_end"] == ""
    assert fb_imp["pre_trial_days"] == 0
    assert fb_imp["on_days"] == 2
    assert fb_imp["off_days"] >= 4


def test_extend_experiment_endpoint_overdue_isolation_and_markup(tmp_path: Path) -> None:
    from datetime import date, timedelta

    from tests.conftest import make_user_client

    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    today = date.today()
    start_recent = (today - timedelta(days=5)).isoformat()
    exp = client.post(
        "/api/experiments",
        json={"title": "Desk stretch", "rule_text": "Stretch 5m", "start_date": start_recent, "target_days": 7},
    ).json()["experiment"]
    eid = exp["id"]

    # Check in 5 days so experiment is ready_for_verdict
    for offset in range(5):
        day = (today - timedelta(days=5 - offset)).isoformat()
        assert (
            client.put(f"/api/experiments/{eid}/checkin", json={"local_date": day, "status": "done"}).status_code
            == 200
        )

    dash_before = client.get(f"/api/dashboard?today={today.isoformat()}").json()
    e_before = next(e for e in dash_before["analytics"]["experiments"] if e["id"] == eid)
    assert e_before["ready_for_verdict"] is True
    assert e_before["target_days"] == 7

    # Extend +7d -> target_days becomes 14, target_end_date shifts +7d, ready_for_verdict clears
    ext = client.post(f"/api/experiments/{eid}/extend", json={"days": 7})
    assert ext.status_code == 200, ext.text
    ext_body = ext.json()
    assert ext_body["extended_by"] == 7
    assert ext_body["experiment"]["target_days"] == 14
    expected_end = (date.fromisoformat(start_recent) + timedelta(days=13)).isoformat()
    assert ext_body["target_end_date"] == expected_end

    dash_after = client.get(f"/api/dashboard?today={today.isoformat()}").json()
    e_after = next(e for e in dash_after["analytics"]["experiments"] if e["id"] == eid)
    assert e_after["target_days"] == 14
    assert e_after["target_end_date"] == expected_end
    assert e_after["days_remaining"] == 8
    assert e_after["ready_for_verdict"] is False

    # Overdue experiment (started 20 days ago, target_days=7) extends from elapsed_days (21) + 7 = 28
    start_overdue = (today - timedelta(days=20)).isoformat()
    exp_old = client.post(
        "/api/experiments",
        json={"title": "Hydrate", "rule_text": "Water bottle", "start_date": start_overdue, "target_days": 7},
    ).json()["experiment"]
    ext_old = client.post(f"/api/experiments/{exp_old['id']}/extend", json={"days": 7})
    assert ext_old.status_code == 200
    assert ext_old.json()["experiment"]["target_days"] == 28
    assert ext_old.json()["target_end_date"] == (today + timedelta(days=7)).isoformat()

    # Non-active experiment cannot be extended (400)
    assert client.patch(f"/api/experiments/{eid}", json={"status": "playbook"}).status_code == 200
    assert client.post(f"/api/experiments/{eid}/extend", json={"days": 7}).status_code == 400

    # Invalid days rejected (422)
    assert client.post(f"/api/experiments/{exp_old['id']}/extend", json={"days": 0}).status_code == 422
    assert client.post(f"/api/experiments/{exp_old['id']}/extend", json={"days": 31}).status_code == 422

    # Strict per-user isolation (404 for another user)
    client_b, _ = make_user_client(app, cfg, email="son@example.com", name="Son")
    assert client_b.post(f"/api/experiments/{exp_old['id']}/extend", json={"days": 7}).status_code == 404
    assert client.post("/api/experiments/exp_missing/extend", json={"days": 7}).status_code == 404

    # Shell HTML contains #verdict-extend-btn inside #verdict-dialog
    html = client.get("/").text
    assert 'id="verdict-dialog"' in html
    assert 'id="verdict-extend-btn"' in html
    assert "Extend +7d" in html
