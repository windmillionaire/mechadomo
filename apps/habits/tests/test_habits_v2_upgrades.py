"""Tests for HABITS-1 (SCED visual analysis & NAP), HABITS-2 (Franklin 7-day ledger & 21d rhythm),
HABITS-3 (chart-linked Day Inspector, honest backfill, lab-notebook notes & unified Variable/Outcome edit),
and bundled icon/naming hygiene fixes."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.main import create_focus_app
from tests.conftest import FakeCoachRunner, login_as, make_settings, make_user_client


def _seed_sleep_series(client: TestClient, start: date, values: list[float]) -> None:
    for idx, val in enumerate(values):
        d = (start + timedelta(days=idx)).isoformat()
        resp = client.post(
            "/api/metric-values",
            json={"local_date": d, "metric_key": "sleep_hours", "value_num": val},
        )
        assert resp.status_code == 200, resp.text


def test_habits_1_sced_medians_iqr_nap_outliers_baseline_trend_and_retest(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=FakeCoachRunner("ok"))
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    admin_id = client.get("/api/me").json()["user"]["id"]
    app.state.runtime.db.update_goal_and_metrics(admin_id, goal_preset="sleep", apply_preset=True)

    # Scenario 1: Outlier-resistant median + NAP on a 20-day series (Dec 12..Dec 31 outcome dates)
    # Trial starts Dec 21 (+1d lag -> phase_change_date = Dec 22).
    # Phase A (10 baseline nights Dec 12..Dec 21): steady ~6.8 hrs
    # Phase B (10 trial nights Dec 22..Dec 31): 9 nights ~7.5 hrs + 1 extreme outlier night (4.6 hrs on Dec 25)
    phase_a = [6.8, 6.9, 6.6, 7.0, 6.7, 6.8, 7.1, 6.7, 6.9, 6.8]
    phase_b = [7.4, 7.5, 7.3, 4.6, 7.6, 7.4, 7.7, 7.5, 7.4, 7.6]
    _seed_sleep_series(client, date(2026, 12, 12), phase_a + phase_b)

    exp = client.post(
        "/api/experiments",
        json={
            "title": "No caffeine after 1 PM",
            "rule_text": "Stop caffeine by 1 PM",
            "cadence": "daily",
            "target_metric": "sleep_hours",
            "start_date": "2026-12-21",
            "target_days": 10,
        },
    ).json()["experiment"]
    for i in range(10):
        action_day = (date(2026, 12, 21) + timedelta(days=i)).isoformat()
        assert (
            client.put(
                f"/api/experiments/{exp['id']}/checkin",
                json={
                    "local_date": action_day,
                    "status": "done",
                    "note": "Red-eye flight" if action_day == "2026-12-24" else "",
                },
            ).status_code
            == 200
        )

    dash = client.get("/api/dashboard?today=2026-12-31&window_days=30").json()
    e_out = next(e for e in dash["analytics"]["experiments"] if e["id"] == exp["id"])
    imp = e_out["impact"]
    assert imp["phase_change_date"] == "2026-12-22"
    assert imp["off_median"] == 6.8
    assert imp["on_median"] == 7.45
    assert imp["median_delta"] == 0.65
    # Mean delta is pulled down to ~+0.37 by the 4.6h outlier, while median stays resilient at +0.65
    assert imp["delta"] < imp["median_delta"] - 0.2
    assert imp["on_q1"] is not None and imp["on_q3"] is not None
    assert imp["off_q1"] is not None and imp["off_q3"] is not None
    assert imp["nap_pct"] == 90
    assert imp["nap_counts"]["favorable"] == 9
    assert imp["nap_counts"]["total"] == 10
    assert imp["baseline_trending_favorable"] is False
    assert "2026-12-25" in imp["outlier_dates"]

    # Scenario 2: Rising pre-trial baseline triggers baseline_trending_favorable caution
    app_trend = create_focus_app(make_settings(tmp_path / "trend"), coach_runner=FakeCoachRunner("ok"))
    c_trend = TestClient(app_trend)
    login_as(c_trend, make_settings(tmp_path / "trend"), "admin@example.com")
    trend_admin_id = c_trend.get("/api/me").json()["user"]["id"]
    app_trend.state.runtime.db.update_goal_and_metrics(
        trend_admin_id, goal_preset="sleep", apply_preset=True
    )

    rising_a = [6.1, 6.3, 6.4, 6.5, 6.7, 6.8, 7.0, 7.1, 7.2, 7.4]
    steady_b = [7.4, 7.5, 7.6, 7.5, 7.7, 7.5, 7.6, 7.8, 7.6, 7.7]
    _seed_sleep_series(c_trend, date(2026, 12, 12), rising_a + steady_b)
    exp_t = c_trend.post(
        "/api/experiments",
        json={
            "title": "Evening stretch",
            "rule_text": "Stretch 10m before bed",
            "target_metric": "sleep_hours",
            "start_date": "2026-12-21",
            "target_days": 10,
        },
    ).json()["experiment"]
    for i in range(10):
        d = (date(2026, 12, 21) + timedelta(days=i)).isoformat()
        assert c_trend.put(f"/api/experiments/{exp_t['id']}/checkin", json={"local_date": d, "status": "done"}).status_code == 200

    dash_t = c_trend.get("/api/dashboard?today=2026-12-31&window_days=30").json()
    imp_t = next(e for e in dash_t["analytics"]["experiments"] if e["id"] == exp_t["id"])["impact"]
    assert imp_t["baseline_trending_favorable"] is True
    assert imp_t["baseline_slope"] is not None and imp_t["baseline_slope"] > 0.1

    # Scenario 3: Per-session With-vs-Without computes medians, quartiles & NAP
    sess_exp = client.post(
        "/api/experiments",
        json={
            "title": "Brown noise sprints",
            "rule_text": "Play brown noise during work blocks",
            "cadence": "session",
            "target_metric": "focus",
            "start_date": "2026-12-26",
        },
    ).json()["experiment"]
    for mode, score in (("with", 3.0), ("with", 3.0), ("with", 3.0), ("with", 2.0), ("without", 1.0), ("without", 1.0), ("without", 2.0)):
        assert (
            client.post(
                f"/api/experiments/{sess_exp['id']}/sessions",
                json={"local_date": "2026-12-30", "exposure": mode, "outcome_num": score},
            ).status_code
            == 200
        )

    # Scenario 4: A-B-A-B Replication parent_comparison when graduating & spawning Re-test
    assert (
        client.patch(
            f"/api/experiments/{exp['id']}",
            json={"status": "playbook", "verdict_helped": "helped", "verdict_effort": "easy"},
        ).status_code
        == 200
    )
    retest = client.post(
        f"/api/experiments/{exp['id']}/retest",
        json={"start_date": "2026-12-26", "target_days": 7},
    ).json()["experiment"]
    for i in range(5):
        d = (date(2026, 12, 26) + timedelta(days=i)).isoformat()
        assert client.put(f"/api/experiments/{retest['id']}/checkin", json={"local_date": d, "status": "done"}).status_code == 200

    dash_r = client.get("/api/dashboard?today=2026-12-31&window_days=30").json()
    by_id = {e["id"]: e for e in dash_r["analytics"]["experiments"]}
    s_imp = by_id[sess_exp["id"]]["impact"]
    assert s_imp["on_median"] == 3.0
    assert s_imp["off_median"] == 1.0
    assert s_imp["nap_pct"] is not None and s_imp["nap_pct"] >= 85
    assert s_imp["nap_counts"]["total"] == 4

    pc = by_id[retest["id"]]["impact"]["parent_comparison"]
    assert pc is not None
    assert pc["parent_id"] == exp["id"]
    assert pc["parent_nap_pct"] == 90
    assert pc["parent_median_delta"] == 0.65


def test_habits_2_rolling_21d_consistency_drift_health_parity_and_print_metadata(
    tmp_path: Path, monkeypatch: Any
) -> None:
    cfg = replace(
        make_settings(tmp_path),
        health_bridge_url="http://127.0.0.1:8120/internal/context",
        health_bridge_token="health-tok-habits2",
    )
    app = create_focus_app(cfg, coach_runner=FakeCoachRunner("ok"))
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    today = date(2026, 12, 31)
    # Seed 21 days of Health caffeine data
    health_rows = [
        {
            "date": (today - timedelta(days=20 - i)).isoformat(),
            "has_any_log": True,
            "last_caffeine_time_min": 690.0 if i % 7 != 5 else 930.0,  # 11:30 AM except Saturdays
            "sleep_hours": 7.6,
        }
        for i in range(21)
    ]
    monkeypatch.setattr(
        app.state.bridge_hub,
        "fetch_one",
        lambda *_a, **_kw: {
            "app_key": "health",
            "configured": True,
            "connected": True,
            "found": True,
            "data": {"daily_metrics": health_rows, "available_metrics": ["sleep_hours"]},
        },
    )
    assert client.post("/api/health-sync").status_code == 200

    # 1. Graduated Health-sourced habit: steady ~86% 21d rhythm + live today_display + Health dots
    h_health = client.post(
        "/api/experiments",
        json={
            "title": "No caffeine after 1 PM",
            "rule_text": "Finish caffeine by 1 PM",
            "status": "playbook",
            "variable_config": {
                "label": "Caffeine cutoff",
                "source": "health",
                "type": "health_rule",
                "health_field": "last_caffeine_time_min",
                "rule_op": "absent_or_lte",
                "rule_value": 780,
                "unit": "time",
            },
            "target_metric": "sleep_hours",
            "evidence_summary": "Sleep +0.7 hrs · 10d trial",
            "start_date": (today - timedelta(days=20)).isoformat(),
        },
    ).json()["experiment"]

    # 2. Proven habit that has drifted quietly (<45% in last 14 days)
    h_drift = client.post(
        "/api/experiments",
        json={
            "title": "Morning protein (30g+)",
            "rule_text": "30g protein before noon",
            "status": "playbook",
            "target_metric": "focus",
            "evidence_summary": "Focus +0.6/3 · 7d trial",
            "start_date": (today - timedelta(days=20)).isoformat(),
        },
    ).json()["experiment"]
    # Done 3 days 16–18 days ago, only 2 days in last 14 days -> quiet_drift = True
    for off in (18, 17, 16, 10, 4):
        assert (
            client.put(
                f"/api/experiments/{h_drift['id']}/checkin",
                json={"local_date": (today - timedelta(days=off)).isoformat(), "status": "done"},
            ).status_code
            == 200
        )

    # 3. Brand-new habit started 3 days ago and done all 3 days -> 100% (not penalized for pre-start days!)
    h_new = client.post(
        "/api/experiments",
        json={
            "title": "Take Vitamin D3",
            "rule_text": "With breakfast",
            "status": "playbook",
            "start_date": (today - timedelta(days=2)).isoformat(),
        },
    ).json()["experiment"]
    for off in (2, 1, 0):
        assert (
            client.put(
                f"/api/experiments/{h_new['id']}/checkin",
                json={"local_date": (today - timedelta(days=off)).isoformat(), "status": "done"},
            ).status_code
            == 200
        )

    dash = client.get(f"/api/dashboard?today={today.isoformat()}&window_days=30").json()
    by_id = {e["id"]: e for e in dash["analytics"]["experiments"]}

    hh = by_id[h_health["id"]]
    assert hh["variable_config"]["source"] == "health"
    assert hh["today_source"] == "health"
    assert "On track" in hh["today_display"]
    assert hh["rolling_consistency_21d"] >= 80
    assert hh["quiet_drift"] is False
    assert len(hh["recent_dates"]) == 7
    assert any(d["source"] == "health" for d in hh["recent_dates"])

    hd = by_id[h_drift["id"]]
    assert hd["recent_14d_rate"] is not None and hd["recent_14d_rate"] < 45
    assert hd["quiet_drift"] is True

    hn = by_id[h_new["id"]]
    assert hn["consistency_21d_days"] == 3
    assert hn["rolling_consistency_21d"] == 100
    assert hn["quiet_drift"] is False

    # Settings API reports data_actions.print == True
    st = client.get("/api/suite/settings").json()
    assert st["data_actions"]["print"] is True
    assert st["app"]["ai_notes"]["label"] == "Habits Notes"


def test_habits_3_day_backfill_no_double_average_notes_sessions_and_full_patch(
    tmp_path: Path, monkeypatch: Any
) -> None:
    cfg = replace(
        make_settings(tmp_path),
        health_bridge_url="http://127.0.0.1:8120/internal/context",
        health_bridge_token="health-tok-habits3",
    )
    app = create_focus_app(cfg, coach_runner=FakeCoachRunner("ok"))
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    monkeypatch.setattr(
        app.state.bridge_hub,
        "fetch_one",
        lambda *_a, **_kw: {
            "app_key": "health",
            "configured": True,
            "connected": True,
            "found": True,
            "data": {
                "daily_metrics": [
                    {"date": "2026-12-20", "has_any_log": True, "sleep_hours": 6.4, "last_caffeine_time_min": 840.0},
                    {"date": "2026-12-21", "has_any_log": True, "sleep_hours": 7.5, "last_caffeine_time_min": 720.0},
                ],
                "available_metrics": ["sleep_hours"],
            },
        },
    )

    # 1. Expanded recent_daily_logs covers full window_days (e.g. 25 days ago inside 30d window)
    old_day = "2026-12-05"
    assert (
        client.put(
            f"/api/daily/{old_day}",
            json={"note": "Travel day reflection", "context_tags": ["late_night"]},
        ).status_code
        == 200
    )
    dash_30 = client.get("/api/dashboard?today=2026-12-30&window_days=30").json()
    daily_dates = {d["local_date"] for d in dash_30["recent_daily_logs"]}
    assert old_day in daily_dates

    # 2. Manual day-outcome backfill with replace_day=True avoids double-averaging existing pulses
    #    AND preserves daily_log note & context_tags!
    backfill_day = "2026-12-22"
    assert (
        client.put(
            f"/api/daily/{backfill_day}",
            json={"focus": 1, "note": "Keep this note", "context_tags": ["ate_protein"]},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/pulses",
            json={"local_date": backfill_day, "time_label": "10:00", "focus": 1, "mood": 3, "note": "Morning pulse"},
        ).status_code
        == 200
    )
    # Replace Focus for Dec 22 with 3 -> must become exactly 3.0 (NOT averaged with 1 -> 1.67 or 2.0)
    r_rep = client.post(
        "/api/metric-values",
        json={"local_date": backfill_day, "metric_key": "focus", "value_num": 3, "replace_day": True},
    )
    assert r_rep.status_code == 200, r_rep.text
    dash_bf = client.get("/api/dashboard?today=2026-12-24&window_days=14").json()
    focus_series = next(ms for ms in dash_bf["analytics"]["metric_series"] if ms["key"] == "focus")
    mood_series = next(ms for ms in dash_bf["analytics"]["metric_series"] if ms["key"] == "mood")
    f_pt = next(p for p in focus_series["points"] if p["date"] == backfill_day)
    m_pt = next(p for p in mood_series["points"] if p["date"] == backfill_day)
    assert f_pt["value"] == 3.0
    assert m_pt["value"] == 3.0  # Mood on that same pulse was untouched!
    dl_after = next(d for d in dash_bf["recent_daily_logs"] if d["local_date"] == backfill_day)
    assert dl_after["note"] == "Keep this note"
    assert dl_after["context_tags"] == ["ate_protein"]

    # 3. Override Health outcome manually and revert via DELETE /api/metric-values/day/{date}/{key}
    admin_id = client.get("/api/me").json()["user"]["id"]
    app.state.runtime.db.update_goal_and_metrics(
        admin_id, goal_preset="sleep", apply_preset=True, health_bridge_available=True
    )
    assert client.post("/api/health-sync").status_code == 200
    assert (
        client.post(
            "/api/metric-values",
            json={"local_date": "2026-12-20", "metric_key": "sleep_hours", "value_num": 8.0, "replace_day": True},
        ).status_code
        == 200
    )
    d_ov = client.get("/api/dashboard?today=2026-12-24&window_days=14").json()
    s_ov = next(ms for ms in d_ov["analytics"]["metric_series"] if ms["key"] == "sleep_hours")
    assert next(p for p in s_ov["points"] if p["date"] == "2026-12-20")["value"] == 8.0
    assert next(p for p in s_ov["points"] if p["date"] == "2026-12-20")["source"] == "manual"

    # Strict user isolation on day delete
    client_b, _ = make_user_client(app, cfg, email="son@example.com", name="Son")
    assert client_b.delete("/api/metric-values/day/2026-12-20/sleep_hours").status_code == 200
    # User A's manual override still intact after User B called delete!
    d_still = client.get("/api/dashboard?today=2026-12-24&window_days=14").json()
    s_still = next(ms for ms in d_still["analytics"]["metric_series"] if ms["key"] == "sleep_hours")
    assert next(p for p in s_still["points"] if p["date"] == "2026-12-20")["value"] == 8.0

    # User A reverts -> Health reading 6.4 returns
    assert client.delete("/api/metric-values/day/2026-12-20/sleep_hours").status_code == 200
    d_rev = client.get("/api/dashboard?today=2026-12-24&window_days=14").json()
    s_rev = next(ms for ms in d_rev["analytics"]["metric_series"] if ms["key"] == "sleep_hours")
    assert next(p for p in s_rev["points"] if p["date"] == "2026-12-20")["value"] == 6.4
    assert next(p for p in s_rev["points"] if p["date"] == "2026-12-20")["source"] == "health"

    # 4. Timed experiment backfill keeps explicit time & lab-notebook note on both recent_checkins and scatter_points
    mag = client.post(
        "/api/experiments",
        json={
            "title": "Magnesium timing",
            "rule_text": "Log exact evening dose time",
            "variable_config": {"label": "Magnesium time", "source": "manual", "type": "timed", "unit": "time"},
            "target_metric": "sleep_hours",
            "track_time": True,
            "start_date": "2026-12-19",
        },
    ).json()["experiment"]
    assert (
        client.put(
            f"/api/experiments/{mag['id']}/checkin",
            json={
                "local_date": "2026-12-20",
                "status": "done",
                "logged_time": "20:45",
                "note": "Took right after dinner",
            },
        ).status_code
        == 200
    )
    d_mag = client.get("/api/dashboard?today=2026-12-24&window_days=14").json()
    mag_view = next(e for e in d_mag["analytics"]["experiments"] if e["id"] == mag["id"])
    ci_row = next(r for r in mag_view["recent_checkins"] if r["date"] == "2026-12-20")
    assert ci_row["logged_time"] == "20:45"
    assert ci_row["note"] == "Took right after dinner"
    sc_pt = next(p for p in mag_view["impact"]["scatter_points"] if p["date"] == "2026-12-20")
    assert sc_pt["note"] == "Took right after dinner"

    # 5. Session PATCH updates note/exposure/outcome with strict per-user isolation
    sess_exp = client.post(
        "/api/experiments",
        json={
            "title": "Pomodoro sprint",
            "rule_text": "25m blocks",
            "cadence": "session",
            "target_metric": "focus",
            "start_date": "2026-12-20",
        },
    ).json()["experiment"]
    created_s = client.post(
        f"/api/experiments/{sess_exp['id']}/sessions",
        json={"local_date": "2026-12-21", "exposure": "with", "outcome_num": 2.0, "note": ""},
    ).json()["session"]
    assert (
        client_b.patch(
            f"/api/experiments/{sess_exp['id']}/sessions/{created_s['id']}",
            json={"note": "unauthorized"},
        ).status_code
        == 404
    )
    patched_s = client.patch(
        f"/api/experiments/{sess_exp['id']}/sessions/{created_s['id']}",
        json={"note": "Quiet library block", "outcome_num": 3.0, "time_label": "09:15"},
    )
    assert patched_s.status_code == 200, patched_s.text
    assert patched_s.json()["session"]["note"] == "Quiet library block"
    assert patched_s.json()["session"]["outcome_num"] == 3.0
    assert patched_s.json()["session"]["time_label"] == "09:15"

    # 6. Full Variable & Outcome PATCH updates Health rule threshold AND outcome_config.lag_days
    patch_exp = client.patch(
        f"/api/experiments/{mag['id']}",
        json={
            "variable_config": {
                "label": "Caffeine cutoff",
                "source": "health",
                "type": "health_rule",
                "health_field": "last_caffeine_time_min",
                "rule_op": "absent_or_lte",
                "rule_value": "14:00",
                "unit": "time",
            },
            "outcome_config": {
                "key": "sleep_hours",
                "label": "Sleep",
                "type": "number",
                "unit": "hrs",
                "direction": "higher",
                "lag_days": 0,
                "source": "health",
                "health_field": "sleep_hours",
            },
            "target_metric": "sleep_hours",
        },
    )
    assert patch_exp.status_code == 200, patch_exp.text
    updated_exp = patch_exp.json()["experiment"]
    assert updated_exp["variable_config"]["source"] == "health"
    assert updated_exp["variable_config"]["rule_value"] == 840.0
    assert updated_exp["outcome_config"]["lag_days"] == 0

    d_patch = client.get("/api/dashboard?today=2026-12-24&window_days=14").json()
    p_view = next(e for e in d_patch["analytics"]["experiments"] if e["id"] == mag["id"])
    assert p_view["impact"]["target_lag_days"] == 0
    assert p_view["variable_config"]["rule_value"] == 840.0


def test_habits_v2_frontend_hygiene_icons_and_contracts() -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    charts_js = (static_dir / "charts.js").read_text(encoding="utf-8")
    exp_js = (static_dir / "js" / "views" / "experiments.js").read_text(encoding="utf-8")
    log_js = (static_dir / "js" / "views" / "log_capture.js").read_text(encoding="utf-8")
    dialogs_js = (static_dir / "js" / "modals" / "dialogs.js").read_text(encoding="utf-8")
    api_js = (static_dir / "js" / "api.js").read_text(encoding="utf-8")
    auth_js = (static_dir / "js" / "auth.js").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")

    # Icon fix + stale Focus naming fixes
    assert 'name="refresh"' not in html
    assert '<tb-icon name="retry" size="sm"></tb-icon>' in html
    assert "habits-export-" in api_js and "focus-export-" not in api_js
    assert 'dataCachePrefix: "habits-data-"' in auth_js and "focus-data-" not in auth_js

    # HABITS-1 contracts
    assert 'id="detail-stat-mode-bar"' in html
    assert 'id="detail-replication-strip"' in html
    assert 'id="detail-sced-caution"' in html
    assert "sced-phase-divider" in charts_js
    assert "tb-stacked-bar" in exp_js
    assert "tb-delta-pos" in exp_js

    # HABITS-2 & Wave 3 Card Action Footer / Shared Overflow contracts
    assert 'id="habits-toolbar"' in html
    assert 'id="habits-pocket-sheet"' in html
    assert "printSection" in exp_js
    assert "createCardActions" in exp_js
    assert "createOverflowButton" in exp_js
    assert "habit-overflow" not in html
    assert "habit-overflow" not in exp_js
    assert ".habit-overflow" not in css
    assert ".playbook-actions" not in css
    assert ".exp-card-chevron" not in css
    assert "--tb-card-pad-t" in css
    assert "Weekly Ledger" in html
    assert ".habits-pocket-sheet" in css
    assert ".doctor-sheet {" not in css.split("@media print")[1]

    # HABITS-3 / Wave 2 consolidation contracts
    advisor_js = (static_dir / "js" / "advisor.js").read_text(encoding="utf-8")
    assert 'id="day-inspector-dialog"' in html
    assert 'id="detail-backfill-btn"' in html
    # Unified Experiment Create/Edit inside #design-exp-dialog (HABITS-2 & HABITS-4)
    assert 'id="custom-exp-dialog"' not in html
    assert 'id="design-manual-start-date"' in html
    assert 'id="design-manual-var-source"' in html
    assert 'id="design-manual-lag"' in html
    assert 'id="add-habit-telemetry-disclosure"' in html
    assert "openEditHabitDialog" in dialogs_js and "openEditHabitDialog" in exp_js
    # Mobile detail subtitle & SCED label clamping + timeline tick spacing (HABITS-3)
    assert "detail-mobile-meta" in exp_js and ".detail-mobile-meta" in css
    assert "isCompact ? 3 : 6" in charts_js
    assert "text-anchor" in charts_js
    assert "onSelectDate" in charts_js and "renderScatterChart" in charts_js
    assert "isToday && exp?.track_time" in log_js
    assert "replace_day: true" in dialogs_js
    # Advisor proposals & tag picker removal (HABITS-2 & HABITS-5)
    assert "update_experiment" in advisor_js
    assert "update_facets" not in advisor_js and "add_catalog_idea" not in advisor_js
    assert "removeTagFromPicker" in log_js and "btn-chip-close" in log_js


def test_offline_sync_preserves_checkin_fields_and_replays_sessions(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=FakeCoachRunner("ok"))
    client_a = TestClient(app)
    login_as(client_a, cfg, "admin@example.com")

    daily_exp = client_a.post(
        "/api/experiments",
        json={
            "title": "Evening magnesium",
            "rule_text": "Log exact dose and time",
            "cadence": "daily",
            "variable_config": {"label": "Magnesium", "source": "manual", "type": "number", "unit": "mg"},
            "track_time": True,
            "target_metric": "sleep_hours",
            "start_date": "2026-12-20",
        },
    ).json()["experiment"]

    sess_exp = client_a.post(
        "/api/experiments",
        json={
            "title": "Brown noise blocks",
            "rule_text": "Work blocks with vs without brown noise",
            "cadence": "session",
            "target_metric": "focus",
            "start_date": "2026-12-20",
        },
    ).json()["experiment"]

    # Seed a check-in to verify offline clear removes it
    assert (
        client_a.put(
            f"/api/experiments/{daily_exp['id']}/checkin",
            json={"local_date": "2026-12-21", "status": "done"},
        ).status_code
        == 200
    )

    # User B cannot write to or clear User A's experiments via /api/offline/sync
    client_b, _ = make_user_client(app, cfg, email="son@example.com", name="Son")
    b_sync = client_b.post(
        "/api/offline/sync",
        json={
            "items": [
                {
                    "kind": "experiment_checkin",
                    "client_id": "b_chk",
                    "payload": {"experiment_id": daily_exp["id"], "local_date": "2026-12-21", "status": "clear"},
                },
                {
                    "kind": "experiment_session",
                    "client_id": "b_ses",
                    "payload": {
                        "experiment_id": sess_exp["id"],
                        "local_date": "2026-12-22",
                        "exposure": "with",
                        "outcome_num": 3,
                    },
                },
            ]
        },
    )
    assert b_sync.status_code == 200

    # User A replays queued experiment_checkin (preserving logged_time, variable_num, helpful, note),
    # experiment_checkin clear, experiment_session logs, and a malformed session item
    sync_res = client_a.post(
        "/api/offline/sync",
        json={
            "items": [
                {
                    "kind": "experiment_checkin",
                    "client_id": "exp_1",
                    "payload": {
                        "experiment_id": daily_exp["id"],
                        "local_date": "2026-12-22",
                        "status": "done",
                        "helpful": "helped",
                        "logged_time": "20:45",
                        "variable_num": 350.5,
                        "note": "Queued offline after dinner",
                    },
                },
                {
                    "kind": "experiment_checkin",
                    "client_id": "exp_clear",
                    "payload": {
                        "experiment_id": daily_exp["id"],
                        "local_date": "2026-12-21",
                        "status": "clear",
                    },
                },
                {
                    "kind": "experiment_session",
                    "client_id": "ses_1",
                    "payload": {
                        "experiment_id": sess_exp["id"],
                        "local_date": "2026-12-22",
                        "occurred_at": "2026-12-22T10:30:00+00:00",
                        "time_label": "10:30",
                        "exposure": "with",
                        "outcome_num": 3,
                        "variable_num": 25,
                        "note": "Quiet offline sprint",
                    },
                },
                {
                    "kind": "experiment_session",
                    "client_id": "ses_2",
                    "payload": {
                        "experiment_id": sess_exp["id"],
                        "local_date": "2026-12-22",
                        "time_label": "14:15",
                        "exposure": "without",
                        "outcome_num": 1,
                        "note": "Open office chatter",
                    },
                },
                {
                    "kind": "experiment_session",
                    "client_id": "ses_bad",
                    "payload": {
                        "experiment_id": sess_exp["id"],
                        "local_date": "2026-12-22",
                        "exposure": "with",
                    },
                },
            ]
        },
    )
    assert sync_res.status_code == 200, sync_res.text
    body = sync_res.json()
    assert body["synced"] == ["exp_1", "exp_clear", "ses_1", "ses_2"]
    assert len(body["errors"]) == 1
    assert body["errors"][0]["client_id"] == "ses_bad"

    exp_data = client_a.get("/api/export?format=json").json()["data"]
    assert len(exp_data["experiment_checkins"]) == 1
    ci = exp_data["experiment_checkins"][0]
    assert ci["local_date"] == "2026-12-22"
    assert ci["status"] == "done"
    assert ci["helpful"] == "helped"
    assert ci["logged_time"] == "20:45"
    assert ci["variable_num"] == 350.5
    assert ci["note"] == "Queued offline after dinner"

    sessions = exp_data["experiment_sessions"]
    assert len(sessions) == 2
    s_with = next(s for s in sessions if s["exposure"] == "with")
    assert s_with["outcome_num"] == 3.0
    assert s_with["variable_num"] == 25.0
    assert s_with["time_label"] == "10:30"
    assert s_with["note"] == "Quiet offline sprint"
    s_without = next(s for s in sessions if s["exposure"] == "without")
    assert s_without["outcome_num"] == 1.0
    assert s_without["time_label"] == "14:15"
    assert s_without["note"] == "Open office chatter"


def test_habits_polish_tag_suggestions_offline_icons_and_dead_css_contracts() -> None:
    import json
    import re

    repo_root = Path(__file__).resolve().parents[3]
    manifest = json.loads(
        (repo_root / "packages" / "toolbox-core" / "toolbox_core" / "ui" / "static" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    allowed_icons = set(manifest["icons"]["allowed"])
    forbidden_icons = set(manifest["icons"]["forbidden"])

    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    log_js = (static_dir / "js" / "views" / "log_capture.js").read_text(encoding="utf-8")
    offline_js = (static_dir / "js" / "offline.js").read_text(encoding="utf-8")

    # 1. Every <tb-icon>, tbIcon(), makeUiIcon(), and setBtnLabel icon in apps/habits/app/static/ is valid
    icon_refs: list[tuple[str, str]] = []
    for path in [*static_dir.rglob("*.html"), *static_dir.rglob("*.js")]:
        text = path.read_text(encoding="utf-8")
        for m in re.finditer(r'<tb-icon\b[^>]*\bname="([^"]+)"', text):
            icon_refs.append((path.name, m.group(1)))
        for m in re.finditer(r'\b(?:tbIcon|makeUiIcon)\(\s*["\']([a-z0-9-]+)["\']', text):
            icon_refs.append((path.name, m.group(1)))
        for m in re.finditer(r'\bicon\s*:\s*["\']([a-z0-9-]+)["\']', text):
            icon_refs.append((path.name, m.group(1)))
    assert icon_refs, "Expected icon usages in Habits static assets"
    for fname, name in icon_refs:
        assert name in allowed_icons, f"Invalid icon {name!r} in {fname}"
        assert name not in forbidden_icons, f"Forbidden icon {name!r} in {fname}"

    # 2. Daily Check-In tag_suggestions strip contract
    assert 'id="daily-checkin-suggestions-wrap"' in html
    assert 'id="daily-checkin-suggestions-row"' in html
    assert 'aria-controls="daily-checkin-tag-picker"' in html
    assert "visibleTagSuggestions" in log_js
    assert "addSuggestedTagFromCheckin" in log_js
    assert "tb-chip checkin-suggestion-chip" in log_js
    assert "sugWrap.hidden = true" in log_js
    assert ".checkin-suggestions-wrap" in css
    assert ".checkin-suggestion-chip" in css

    # 3. Offline session queueing contract
    assert "buildPendingSessionCountMap" in offline_js
    assert '"experiment_session"' in log_js
    assert '"offline-banner"' in offline_js

    # 4. Dead Focus Lab CSS selectors pruned while live classes remain
    for dead_sel in (
        ".med-quick-row",
        ".meds-card",
        ".wizard-steps",
        ".doctor-sheet",
        ".arc-card",
        ".deal-card",
        ".crash-fingerprint",
        ".ba-grid",
        ".sm-svg",
        ".facet-editor-row",
    ):
        assert dead_sel not in css, f"Dead Focus Lab selector {dead_sel} still present in styles.css"
    for live_sel in (
        "@layer app",
        ".fs-switch-label",
        ".today-checkin-summary",
        ".moment-head",
        ".moment-top",
        ".moment-note",
        ".habits-pocket-sheet",
    ):
        assert live_sel in css, f"Expected live CSS selector {live_sel} in styles.css"
