from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_focus_app
from tests.conftest import FakeCoachRunner, login_as, make_settings


def test_experiment_full_lifecycle_verdict_and_rotate_ready(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # Start a starter-catalog experiment
    created = client.post(
        "/api/experiments",
        json={"catalog_key": "morning_daylight_2m", "start_date": "2026-12-18"},
    ).json()["experiment"]
    exp_id = created["id"]
    assert created["title"] == "2 minutes of daylight"

    # Check in 4 days mid-trial -> NOT ready for verdict until trial window finishes
    for d in ("2026-12-18", "2026-12-19", "2026-12-20", "2026-12-21"):
        r = client.put(f"/api/experiments/{exp_id}/checkin", json={"local_date": d, "status": "done"})
        assert r.status_code == 200

    dash_mid = client.get("/api/dashboard?today=2026-12-22").json()
    exp_mid = next(e for e in dash_mid["analytics"]["experiments"] if e["id"] == exp_id)
    assert exp_mid["ready_for_verdict"] is False

    # On final day of 7-day trial (day 7) -> ready for verdict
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

    # Seed focus/mood pulses on 4 on-days and 4 off-days for honest noise-guarded impact
    for d, focus, mood in (
        ("2026-12-16", 1, 1),
        ("2026-12-17", 1, 1),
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
    assert e1["impact"]["status"] == "positive"
    assert e1["impact"]["on_avg"] == 2.75
    assert e1["impact"]["off_avg"] == 1.0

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


def test_patch_experiment_honors_explicit_start_date_and_validates_bounds(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    created = client.post(
        "/api/experiments",
        json={
            "title": "No caffeine after 1 PM",
            "rule_text": "Stop caffeine by 1 PM",
            "start_date": "2026-12-24",
            "target_days": 10,
        },
    ).json()["experiment"]
    eid = created["id"]
    assert created["start_date"] == "2026-12-24"

    # Backdating an ALREADY-ACTIVE experiment persists start_date and updates elapsed_days + Phase A/B split!
    patched = client.patch(
        f"/api/experiments/{eid}",
        json={"start_date": "2026-12-18"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["experiment"]["start_date"] == "2026-12-18"

    dash = client.get("/api/dashboard?today=2026-12-24").json()
    e_view = next(e for e in dash["analytics"]["experiments"] if e["id"] == eid)
    assert e_view["start_date"] == "2026-12-18"
    assert e_view["elapsed_days"] == 7
    assert e_view["impact"]["phase_change_date"] == "2026-12-18"

    # Explicit start_date is also honored when transitioning status into active
    client.patch(f"/api/experiments/{eid}", json={"status": "shelved"})
    restarted = client.patch(
        f"/api/experiments/{eid}",
        json={"status": "active", "start_date": "2026-12-20"},
    )
    assert restarted.status_code == 200
    assert restarted.json()["experiment"]["start_date"] == "2026-12-20"

    # Invalid / distant-future dates are rejected with 400
    assert client.patch(f"/api/experiments/{eid}", json={"start_date": "not-a-date"}).status_code == 400
    assert client.patch(f"/api/experiments/{eid}", json={"start_date": "2099-01-01"}).status_code == 400
    assert client.post("/api/experiments", json={"title": "Bad date", "start_date": "2099-01-01"}).status_code == 400


def test_canonical_svg_close_buttons_sw_precache_and_unified_design_modal(tmp_path: Path) -> None:
    from toolbox_core.testing import audit_close_button_glyphs

    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=FakeCoachRunner("ok"))
    client = TestClient(app)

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
    assert 'id="custom-exp-dialog"' not in html
    assert 'id="custom-exp-kind"' not in html
    assert 'id="design-exp-dialog"' in html
    assert 'id="design-guided-btn"' in html
    assert 'id="design-manual-panel"' in html
    assert 'id="design-manual-cadence"' in html
    assert 'id="design-manual-var-source"' in html
    assert 'id="design-manual-var-health-field"' in html
    assert 'id="design-manual-start-date"' in html
    assert 'id="add-habit-telemetry-disclosure"' in html
    assert 'id="nav-switch"' in html
    assert "<!-- TOOLBOX_UI_HEAD -->" in html
    assert 'href="/static/styles.css"' in html
    assert 'src="/static/app.js"' in html
    experiments_js = (static_dir / "js" / "views" / "experiments.js").read_text(encoding="utf-8")
    assert 'from "../../charts.js"' in experiments_js
    assert "?v=" not in html
    assert "?v=" not in app_js
    for js_file in static_dir.rglob("*.js"):
        assert "?v=" not in js_file.read_text(encoding="utf-8"), f"Manual ?v= in {js_file}"

    sw_resp = client.get("/sw.js")
    assert sw_resp.status_code == 200
    assert "/static/v/" in sw_resp.text
    assert "/js/advisor.js" in sw_resp.text
    assert "/js/views/experiments.js" in sw_resp.text
    assert "/_toolbox/ui/v/" in sw_resp.text
    # Stale Focus Lab API paths pruned from SW precache
    for dead_sw_path in ("/api/pulses", "/api/stamps", "/api/catalog/deal", "/api/catalog/all"):
        assert dead_sw_path not in sw_resp.text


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

    # 2. Seed 4 days in the pre-trial baseline window (2026-12-10..2026-12-19) with low scores (1/1/2)
    for d in ("2026-12-14", "2026-12-15", "2026-12-16", "2026-12-19"):
        assert (
            client.post(
                "/api/pulses",
                json={"local_date": d, "time_label": "10:00", "focus": 1, "mood": 1, "energy": 2},
            ).status_code
            == 200
        )

    # 3. Start experiment on 2026-12-20 and log 4 done days with high scores (3/3/3)
    exp = client.post(
        "/api/experiments",
        json={"title": "Morning walk", "rule_text": "10m walk", "start_date": "2026-12-20", "target_days": 7},
    ).json()["experiment"]
    for d in ("2026-12-20", "2026-12-21", "2026-12-22", "2026-12-23"):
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

    # 4. Experiment with <4 on-days reports honest 'gathering' status rather than noisy stats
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

    # Pre-trial baseline uses 2026-12-10..2026-12-19 (off_avg == 1.0, not diluted by Nov days!)
    m_imp = exps_by_id[exp["id"]]["impact"]
    assert m_imp["sufficient"] is True
    assert m_imp["status"] == "positive"
    assert m_imp["baseline_label"] == "Pre-trial baseline"
    assert m_imp["off_days"] == 4
    assert m_imp["on_days"] == 4
    assert m_imp["on_avg"] == 3.0
    assert m_imp["off_avg"] == 1.0
    assert m_imp["delta"] == 2.0
    assert exps_by_id[exp["id"]]["target_end_date"] == "2026-12-26"

    # Fewer than 4 paired days stays honestly in gathering state
    fb_imp = exps_by_id[exp_fb["id"]]["impact"]
    assert fb_imp["sufficient"] is False
    assert fb_imp["status"] == "gathering"
    assert fb_imp["on_days"] == 2


def test_extend_experiment_endpoint_overdue_isolation_and_markup(tmp_path: Path) -> None:
    from datetime import date, timedelta

    from tests.conftest import make_user_client

    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    today = date.today()
    start_complete = (today - timedelta(days=6)).isoformat()
    exp = client.post(
        "/api/experiments",
        json={"title": "Desk stretch", "rule_text": "Stretch 5m", "start_date": start_complete, "target_days": 7},
    ).json()["experiment"]
    eid = exp["id"]

    # Check in 5 days across a completed 7-day trial window -> ready_for_verdict is True
    for offset in range(5):
        day = (today - timedelta(days=6 - offset)).isoformat()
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
    expected_end = (date.fromisoformat(start_complete) + timedelta(days=13)).isoformat()
    assert ext_body["target_end_date"] == expected_end

    dash_after = client.get(f"/api/dashboard?today={today.isoformat()}").json()
    e_after = next(e for e in dash_after["analytics"]["experiments"] if e["id"] == eid)
    assert e_after["target_days"] == 14
    assert e_after["target_end_date"] == expected_end
    assert e_after["days_remaining"] == 7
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
    assert "Keep testing (+7d)" in html
