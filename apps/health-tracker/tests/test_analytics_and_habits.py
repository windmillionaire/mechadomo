"""Dashboard analytics, correlations, guardrails, habits, ideas, and protocols tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from conftest import FakeRunner, _login, make_settings, read_all_static_js
from fastapi.testclient import TestClient

from app.main import create_health_app


def test_sample_data_correlations_regression_watch_and_doctor_summary(tmp_path: Path) -> None:
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    seed = client.post("/api/sample/seed")
    assert seed.status_code == 200

    dash = client.get("/api/dashboard?days=30").json()
    assert dash["kpis"]["playbook_count"] == 1
    assert dash["kpis"]["testing_count"] == 1
    assert len(dash["correlations"]) >= 2
    # Sample data intentionally includes a slipping Playbook habit ("No caffeine after 1:00 PM")
    assert len(dash["regression_alerts"]) >= 1
    assert dash["regression_alerts"][0]["title"] == "No caffeine after 1:00 PM"

    # Graduate the active testing experiment ("30-min brisk walk after dinner") into Playbook
    testing_int = next(i for i in dash["interventions"] if i["status"] == "testing")
    grad = client.post(
        f"/api/interventions/{testing_int['id']}/graduate",
        json={"proven_effect_summary": "-4.8 mmHg next-morning systolic BP"},
    )
    assert grad.status_code == 200
    assert grad.json()["intervention"]["status"] == "playbook"

    # 1-tap check-in on graduated habit
    chk = client.post(
        f"/api/interventions/{testing_int['id']}/checkin",
        json={"status": "done"},
    )
    assert chk.status_code == 200

    # Urgent BP banner test
    client.post(
        "/api/vitals",
        json={"vital_type": "bp", "systolic": 184, "diastolic": 122, "pulse": 88},
    )
    dash2 = client.get("/api/dashboard?days=30").json()
    assert dash2["urgent_bp"] is not None
    assert dash2["urgent_bp"]["systolic"] == 184

    # 90-Day Doctor Summary
    doc = client.get("/api/doctor-summary?days=90").json()
    assert doc["blood_pressure"]["overall"]["count"] > 20
    assert doc["blood_pressure"]["urgent_ge_180_120_count"] == 1
    assert "Amlodipine" in doc["markdown"]
    assert "Questions for My Clinician" in doc["markdown"]


def test_h2_clinical_bp_aha_stage_delta_and_am_pm_series(tmp_path: Path) -> None:
    from datetime import timedelta

    from app.analytics import classify_bp_aha
    from toolbox_core.tz import today_in_tz

    assert classify_bp_aha(None, 78) is None
    assert classify_bp_aha(116, 74) == {"stage": "Normal", "tone": "ok"}
    assert classify_bp_aha(124, 76) == {"stage": "Elevated", "tone": "warn"}
    assert classify_bp_aha(134, 78) == {"stage": "Stage 1", "tone": "warn"}
    assert classify_bp_aha(122, 84) == {"stage": "Stage 1", "tone": "warn"}
    assert classify_bp_aha(144, 86) == {"stage": "Stage 2", "tone": "danger"}
    assert classify_bp_aha(128, 92) == {"stage": "Stage 2", "tone": "danger"}
    assert classify_bp_aha(182, 110) == {"stage": "Crisis", "tone": "danger"}

    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    today = today_in_tz("UTC")
    # Prior weeks (days 10-20 ago): higher BP (~138/88)
    for d_ago in range(10, 20):
        ds = (today - timedelta(days=d_ago)).isoformat()
        client.post(
            "/api/vitals",
            json={"vital_type": "bp", "local_date": ds, "recorded_at": f"{ds}T07:30", "time_of_day": "am", "systolic": 136, "diastolic": 86},
        )
        client.post(
            "/api/vitals",
            json={"vital_type": "bp", "local_date": ds, "recorded_at": f"{ds}T19:30", "time_of_day": "pm", "systolic": 140, "diastolic": 90},
        )
    # Recent 7 days: improved BP (AM 120/76, PM 126/78 -> daily avg 123/77 -> Elevated)
    for d_ago in range(0, 5):
        ds = (today - timedelta(days=d_ago)).isoformat()
        client.post(
            "/api/vitals",
            json={"vital_type": "bp", "local_date": ds, "recorded_at": f"{ds}T07:30", "time_of_day": "am", "systolic": 120, "diastolic": 76},
        )
        client.post(
            "/api/vitals",
            json={"vital_type": "bp", "local_date": ds, "recorded_at": f"{ds}T20:00", "time_of_day": "pm", "systolic": 126, "diastolic": 78},
        )

    dash = client.get("/api/dashboard?days=30").json()
    kpis = dash["kpis"]
    assert kpis["bp_sys_7d"] == 123
    assert kpis["bp_dia_7d"] == 77
    assert kpis["bp_aha_stage"] == "Elevated"
    assert kpis["bp_aha_tone"] == "warn"
    assert kpis["bp_sys_30d"] > kpis["bp_sys_7d"]
    assert kpis["bp_sys_delta_7d_vs_30d"] == kpis["bp_sys_7d"] - kpis["bp_sys_30d"]
    assert kpis["bp_sys_delta_7d_vs_30d"] < 0
    assert kpis["bp_dia_delta_7d_vs_30d"] == kpis["bp_dia_7d"] - kpis["bp_dia_30d"]

    today_pt = dash["series"][-1]
    assert today_pt["bp_sys_am"] == 120.0
    assert today_pt["bp_dia_am"] == 76.0
    assert today_pt["bp_sys_pm"] == 126.0
    assert today_pt["bp_dia_pm"] == 78.0


def test_h4_daily_guardrails_kpi_fields(tmp_path: Path) -> None:
    from toolbox_core.tz import today_in_tz

    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    today = today_in_tz("UTC").isoformat()
    client.post(
        "/api/entries",
        json={
            "entry_type": "meal",
            "title": "Ramen & Gyoza",
            "local_date": today,
            "occurred_at": f"{today}T12:30",
            "tags": ["high_sodium"],
            "metrics": {"kcal": 860, "protein_g": 42, "fiber_g": 14, "sodium_mg": 2450},
        },
    )
    client.post(
        "/api/entries",
        json={
            "entry_type": "caffeine",
            "title": "Afternoon Cold Brew",
            "local_date": today,
            "occurred_at": f"{today}T14:45",
            "metrics": {"caffeine_mg": 180},
        },
    )
    client.post(
        "/api/entries",
        json={
            "entry_type": "alcohol",
            "title": "Pinot Noir",
            "local_date": today,
            "occurred_at": f"{today}T20:00",
            "metrics": {"std_drinks": 1.5, "kcal": 190},
        },
    )

    dash = client.get("/api/dashboard?days=30").json()
    kpis = dash["kpis"]
    assert kpis["today_fiber_g"] == 14.0
    assert kpis["today_std_drinks"] == 1.5
    assert kpis["today_late_caffeine_13"] is True
    assert kpis["today_high_sodium"] is True
    assert kpis["today_sodium_mg"] == 2450
    assert kpis["today_caffeine_mg"] == 180


def test_sodium_guardrail_high_sodium_day_fix(tmp_path: Path) -> None:
    from datetime import date, timedelta

    from app.analytics import build_daily_series

    ref = date(2026, 12, 24)
    d_under = ref.isoformat()
    d_over = (ref - timedelta(days=1)).isoformat()
    d_unquant = (ref - timedelta(days=2)).isoformat()

    entries = [
        # 1,203mg total with one high_sodium-tagged sandwich -> MUST NOT be high_sodium_day!
        {
            "entry_type": "meal",
            "local_date": d_under,
            "occurred_at": f"{d_under}T08:15",
            "title": "Oatmeal & berries",
            "tags": ["whole_foods"],
            "metrics": {"kcal": 320, "sodium_mg": 153},
        },
        {
            "entry_type": "meal",
            "local_date": d_under,
            "occurred_at": f"{d_under}T12:30",
            "title": "Turkey & cheese sandwich",
            "tags": ["high_sodium", "lunch"],
            "metrics": {"kcal": 580, "sodium_mg": 1050},
        },
        # 2,400mg total -> MUST be high_sodium_day
        {
            "entry_type": "meal",
            "local_date": d_over,
            "occurred_at": f"{d_over}T19:00",
            "title": "Ramen bowl",
            "tags": ["high_sodium"],
            "metrics": {"kcal": 900, "sodium_mg": 2400},
        },
        # 0mg logged + high_sodium tag -> MUST still flag high_sodium_day
        {
            "entry_type": "meal",
            "local_date": d_unquant,
            "occurred_at": f"{d_unquant}T13:00",
            "title": "Salty takeout (unquantified)",
            "tags": ["high_sodium"],
            "metrics": {"kcal": 700},
        },
    ]

    series = {r["date"]: r for r in build_daily_series(entries, [], [], days=5, end_date=ref)}
    assert series[d_under]["sodium_mg"] == 1203
    assert series[d_under]["has_high_sodium_meal"] is True
    assert series[d_under]["high_sodium_day"] is False

    assert series[d_over]["sodium_mg"] == 2400
    assert series[d_over]["has_high_sodium_meal"] is True
    assert series[d_over]["high_sodium_day"] is True

    assert series[d_unquant]["sodium_mg"] == 0
    assert series[d_unquant]["has_high_sodium_meal"] is True
    assert series[d_unquant]["high_sodium_day"] is True

    # End-to-end API KPI check
    from toolbox_core.tz import today_in_tz

    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)
    today_s = today_in_tz("UTC").isoformat()
    client.post(
        "/api/entries",
        json={
            "entry_type": "meal",
            "title": "Turkey & cheese sandwich",
            "local_date": today_s,
            "occurred_at": f"{today_s}T12:20",
            "tags": ["high_sodium"],
            "metrics": {"kcal": 540, "protein_g": 34, "sodium_mg": 1203},
        },
    )
    kpis = client.get("/api/dashboard?days=14").json()["kpis"]
    assert kpis["today_sodium_mg"] == 1203
    assert kpis["today_high_sodium"] is False
    assert kpis["today_has_high_sodium_meal"] is True
    assert kpis["today_high_sodium_meal_count"] == 1

    # Second high_sodium-tagged snack still under 1,725mg increments real count without flagging high_sodium_day
    client.post(
        "/api/entries",
        json={
            "entry_type": "meal",
            "title": "Salted pretzels",
            "local_date": today_s,
            "occurred_at": f"{today_s}T15:30",
            "tags": ["high_sodium"],
            "metrics": {"kcal": 180, "sodium_mg": 380},
        },
    )
    kpis2 = client.get("/api/dashboard?days=14").json()["kpis"]
    assert kpis2["today_sodium_mg"] == 1583
    assert kpis2["today_high_sodium"] is False
    assert kpis2["today_high_sodium_meal_count"] == 2

    # Frontend regression guard: never trigger danger/Over limit solely from high_sodium tag when sod < 2300
    app_js = read_all_static_js()
    assert "sod >= 2300 || highSod" not in app_js
    assert "today_has_high_sodium_meal" in app_js
    assert "today_high_sodium_meal_count" in app_js


def test_habits_on_track_pre_start_masking_and_positive_rules() -> None:
    from datetime import date, timedelta

    from app.analytics import build_daily_series, evaluate_interventions

    ref = date(2026, 12, 24)
    today_s = ref.isoformat()
    yest_s = (ref - timedelta(days=1)).isoformat()
    two_ago_s = (ref - timedelta(days=2)).isoformat()

    entries = [
        # Logs on past 2 days + today (no alcohol, walked 30m today)
        {
            "entry_type": "meal",
            "local_date": two_ago_s,
            "occurred_at": f"{two_ago_s}T12:00",
            "title": "Lunch",
            "tags": [],
            "metrics": {"kcal": 500, "sodium_mg": 600},
        },
        {
            "entry_type": "meal",
            "local_date": yest_s,
            "occurred_at": f"{yest_s}T12:00",
            "title": "Lunch",
            "tags": [],
            "metrics": {"kcal": 500, "sodium_mg": 600},
        },
        {
            "entry_type": "meal",
            "local_date": today_s,
            "occurred_at": f"{today_s}T12:00",
            "title": "Turkey sandwich",
            "tags": ["high_sodium"],
            "metrics": {"kcal": 540, "sodium_mg": 1203},
        },
        {
            "entry_type": "activity",
            "local_date": today_s,
            "occurred_at": f"{today_s}T07:30",
            "title": "Morning brisk walk",
            "tags": ["walking"],
            "metrics": {"duration_min": 30},
        },
    ]
    series = build_daily_series(entries, [], [], days=14, end_date=ref)

    # 1. Brand-new Day 1 absence rule (no_alcohol) -> today is on_track, pre-start days are pre_start, 7d is 0/0!
    iv_day1 = {
        "id": "int_day1",
        "title": "No alcohol + 10-min brain dump",
        "rule_text": "Skip alcohol and write 10-min pre-bed brain dump",
        "status": "testing",
        "target_metric": "sleep_hours",
        "target_direction": "higher",
        "auto_detect_rule": "no_alcohol",
        "outcome_lag_days": 1,
        "start_date": today_s,
        "planned_end_date": (ref + timedelta(days=14)).isoformat(),
        "baseline_days": 14,
    }
    # 2. Multi-day absence rule started 2 days ago -> past days finalize as done, today is on_track -> 7d is 2/2
    iv_multi = {
        "id": "int_multi",
        "title": "No alcohol (multi-day)",
        "rule_text": "Alcohol-free evenings",
        "status": "playbook",
        "target_metric": "sleep_hours",
        "target_direction": "higher",
        "auto_detect_rule": "no_alcohol",
        "outcome_lag_days": 1,
        "start_date": two_ago_s,
        "planned_end_date": (ref + timedelta(days=12)).isoformat(),
        "baseline_days": 14,
    }
    # 3. Positive threshold rule (walk_30m) started today -> immediately auto-marks done once 30m walk logged!
    iv_walk = {
        "id": "int_walk",
        "title": "30-min walk",
        "rule_text": "Walk 30 minutes daily",
        "status": "testing",
        "target_metric": "bp_systolic",
        "target_direction": "lower",
        "auto_detect_rule": "walk_30m",
        "outcome_lag_days": 1,
        "start_date": today_s,
        "planned_end_date": (ref + timedelta(days=14)).isoformat(),
        "baseline_days": 14,
    }

    ev_list, _ = evaluate_interventions([iv_day1, iv_multi, iv_walk], [], series, today=ref)
    by_id = {x["id"]: x for x in ev_list}

    d1 = by_id["int_day1"]
    assert d1["today_status"] == "on_track"
    assert d1["today_source"] == "auto"
    assert d1["adherence_7d_done"] == 0
    assert d1["adherence_7d_total"] == 0
    assert [dot["status"] for dot in d1["recent_dots"]] == [
        "pre_start",
        "pre_start",
        "pre_start",
        "pre_start",
        "pre_start",
        "pre_start",
        "on_track",
    ]

    # Manual "done" check-in overrides today's on_track -> 1/1
    ev_override, _ = evaluate_interventions(
        [iv_day1],
        [{"intervention_id": "int_day1", "local_date": today_s, "status": "done", "source": "manual"}],
        series,
        today=ref,
    )
    assert ev_override[0]["today_status"] == "done"
    assert ev_override[0]["today_source"] == "manual"
    assert ev_override[0]["adherence_7d_done"] == 1
    assert ev_override[0]["adherence_7d_total"] == 1

    # Past days finalize as "done" while today stays "on_track" and streak stays intact at 2
    dm = by_id["int_multi"]
    assert dm["today_status"] == "on_track"
    assert dm["adherence_7d_done"] == 2
    assert dm["adherence_7d_total"] == 2
    assert dm["streak_days"] == 2
    assert dm["recent_dots"][-3]["status"] == "done"
    assert dm["recent_dots"][-2]["status"] == "done"
    assert dm["recent_dots"][-1]["status"] == "on_track"

    # Positive rule auto-marks done immediately today
    dw = by_id["int_walk"]
    assert dw["today_status"] == "done"
    assert dw["today_source"] == "auto"
    assert dw["adherence_7d_done"] == 1
    assert dw["adherence_7d_total"] == 1

    # Frontend guard: clicking an auto-missed past dot overrides to 'done' (not no-op 'clear')
    app_js = read_all_static_js()
    dots_fn = app_js[app_js.index("function buildDots7d(") : app_js.index("function buildTodayStatusBadge(")]
    assert 'd.source === "auto"' in dots_fn
    assert '? "done"' in dots_fn


def test_outcome_lag_days_pairing_and_inference(tmp_path: Path) -> None:
    from datetime import date, timedelta

    from app.analytics import build_daily_series, evaluate_interventions
    from app.db import infer_outcome_lag_days

    assert infer_outcome_lag_days(target_metric="sleep_hours", auto_detect_rule="no_alcohol") == 1
    assert infer_outcome_lag_days(target_metric="sleep_quality", title="Pre-bed 10-min brain dump") == 1
    assert infer_outcome_lag_days(target_metric="bp_systolic", auto_detect_rule="sodium_under_2300") == 1
    assert infer_outcome_lag_days(target_metric="energy", title="Morning sunlight walk") == 0

    # Construct 12 days ending 2026-12-24; experiment starts 2026-12-20 (baseline_days=5 -> Dec 15..19).
    # With outcome_lag_days=1:
    # - Baseline habit days Dec 15..19 pair with outcomes on Dec 16..20 (all 6.0h -> baseline_avg = 6.0).
    #   Crucially, Dec 20 morning sleep (6.0h, from night of Dec 19) is in BASELINE, NOT during!
    # - During habit days Dec 20..23 pair with outcomes on Dec 21..24 (all 7.5h -> during_avg = 7.5, delta = +1.5).
    ref = date(2026, 12, 24)
    start_s = "2026-12-20"
    vitals = []
    for offset in range(11, -1, -1):
        ds = (ref - timedelta(days=offset)).isoformat()
        hrs = 6.0 if ds <= start_s else 7.5
        vitals.append({"vital_type": "sleep", "local_date": ds, "recorded_at": f"{ds}T07:00", "sleep_hours": hrs})
    series = build_daily_series([], vitals, [], days=14, end_date=ref)

    iv = {
        "id": "int_lag",
        "title": "No alcohol before bed",
        "rule_text": "No alcohol",
        "status": "testing",
        "target_metric": "sleep_hours",
        "target_direction": "higher",
        "auto_detect_rule": "",
        "outcome_lag_days": 1,
        "start_date": start_s,
        "planned_end_date": "2027-01-03",
        "baseline_days": 5,
    }
    ev_list, _ = evaluate_interventions([iv], [], series, today=ref)
    ev = ev_list[0]
    assert ev["outcome_lag_days"] == 1
    assert ev["baseline_avg"] == 6.0
    assert ev["baseline_n"] == 5
    assert ev["during_avg"] == 7.5
    assert ev["during_n"] == 4
    assert ev["delta"] == 1.5
    assert ev["improving"] is True

    # Same-day (lag=0) would have pulled Dec 20's 6.0h into during_avg (averaging 6.0 + 4*7.5 = 7.2)
    iv_same = {**iv, "id": "int_same", "outcome_lag_days": 0}
    ev_same = evaluate_interventions([iv_same], [], series, today=ref)[0][0]
    assert ev_same["during_avg"] == 7.2

    # API auto-infers outcome_lag_days=1 when omitted on sleep evening habit
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)
    created = client.post(
        "/api/interventions",
        json={
            "title": "No alcohol + brain dump",
            "rule_text": "No alcohol and 10-min pre-bed brain dump",
            "status": "testing",
            "target_metric": "sleep_hours",
            "auto_detect_rule": "no_alcohol",
        },
    ).json()
    assert created["outcome_lag_days"] == 1


def test_ideas_backlog_and_protocols_crud_proposals_and_legacy_migration(tmp_path: Path) -> None:
    import sqlite3

    from app.db import Database
    from app.prompts import build_advisor_prompt

    # 1. Backwards-compatible migration from a legacy DB lacking outcome_lag_days & protocols table
    legacy_db_path = tmp_path / "legacy.db"
    conn = sqlite3.connect(legacy_db_path)
    conn.executescript(
        """
        CREATE TABLE users (
            id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL DEFAULT '',
            picture TEXT NOT NULL DEFAULT '', role TEXT NOT NULL DEFAULT 'member',
            created_at TEXT NOT NULL, last_login_at TEXT NOT NULL
        );
        CREATE TABLE interventions (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL, title TEXT NOT NULL, rule_text TEXT NOT NULL,
            hypothesis TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'testing',
            target_metric TEXT NOT NULL DEFAULT 'sleep_hours', target_direction TEXT NOT NULL DEFAULT 'higher',
            auto_detect_rule TEXT NOT NULL DEFAULT '', start_date TEXT NOT NULL,
            planned_end_date TEXT NOT NULL DEFAULT '', graduated_at TEXT NOT NULL DEFAULT '',
            archived_at TEXT NOT NULL DEFAULT '', baseline_days INTEGER NOT NULL DEFAULT 14,
            proven_effect_summary TEXT NOT NULL DEFAULT '', outcome_notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        INSERT INTO users VALUES ('usr_legacy', 'legacy@example.com', 'Legacy', '', 'admin', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
        INSERT INTO interventions (id, user_id, title, rule_text, status, start_date, created_at, updated_at)
        VALUES ('int_old', 'usr_legacy', 'Old Walk', 'Walk 20m', 'testing', '2026-01-01', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    migrated = Database(legacy_db_path)
    old_iv = migrated.get_intervention("usr_legacy", "int_old")
    assert old_iv is not None and old_iv["outcome_lag_days"] == 0
    assert migrated.list_protocols("usr_legacy") == []
    p_mig = migrated.create_protocol("usr_legacy", {"title": "Migrated Protocol", "body_md": "Step 1"})
    assert p_mig["title"] == "Migrated Protocol"

    # 2. Full API flow: Ideas / Up Next, Start 14-Day Trial, Protocols CRUD, Proposals, Export & Workspace
    advisor_reply = (
        "Here is a 2:30 AM wake-up toolkit and a future experiment idea to queue up.\n\n"
        "```health-proposal\n"
        '{"action":"save_experiment_idea","title":"Queue idea: Morning bright light 15m",'
        '"summary":"Test morning outdoor light once current sleep trial wraps.",'
        '"payload":{"title":"Morning bright light 15 min","rule_text":"Get 15 min outdoor light within 30 min of waking",'
        '"hypothesis":"Anchors circadian rhythm to prevent 2:30 AM wakeups.","target_metric":"sleep_quality",'
        '"target_direction":"higher","outcome_lag_days":1,"duration_days":14}}\n'
        "```\n"
        "```health-proposal\n"
        '{"action":"save_protocol","title":"Save 2:30 AM Circuit Breaker Protocol",'
        '"summary":"CBT-I stimulus control checklist for middle-of-the-night awakenings.",'
        '"payload":{"title":"2:30 AM Circuit Breaker Protocol (CBT-I)",'
        '"when_to_use":"Wide awake >20 min in the middle of the night",'
        '"body_md":"1. **Do not check the clock.**\\n2. Leave bed after ~20 min to a dim chair.\\n3. Read a dull paper book until drowsy.",'
        '"tags":["sleep","cbti","middle_of_night"]}}\n'
        "```"
    )
    runner = FakeRunner(advisor_text=advisor_reply)
    cfg = make_settings(tmp_path)
    app = create_health_app(cfg, runner=runner)
    client = TestClient(app)
    other = TestClient(app)
    _login(client, "admin@example.com")
    _login(other, "member@example.com")

    # Chat creates both save_experiment_idea and save_protocol proposals
    th = client.post("/api/advisor/threads", json={"title": "2:30 AM wakeups"}).json()
    chat_r = client.post(f"/api/advisor/threads/{th['id']}/chat", json={"message": "What do I do when I wake at 2:30 AM?"})
    assert chat_r.status_code == 200
    detail = client.get(f"/api/advisor/threads/{th['id']}").json()
    assert [p["action"] for p in detail["proposals"]] == ["save_experiment_idea", "save_protocol"]

    for pr in detail["proposals"]:
        ap = client.post(f"/api/advisor/proposals/{pr['id']}/apply")
        assert ap.status_code == 200, ap.text
        assert ap.json()["proposal"]["status"] == "applied"

    dash = client.get("/api/dashboard?days=30").json()
    ideas = [i for i in dash["interventions"] if i["status"] == "idea"]
    assert len(ideas) == 1
    idea = ideas[0]
    assert idea["title"] == "Morning bright light 15 min"
    assert idea["days_active"] == 0
    assert idea["recent_dots"] == []
    assert idea["regression_alert"] is None
    assert dash["kpis"]["ideas_count"] == 1

    # Start 14-Day Trial transition on the saved idea
    started = client.patch(
        f"/api/interventions/{idea['id']}",
        json={"status": "testing", "start_date": "2026-12-24", "planned_end_date": "2027-01-07"},
    )
    assert started.status_code == 200
    assert started.json()["status"] == "testing"

    # Promoting an older Idea -> Testing via Edit modal (PATCH status='testing' without start_date) resets start_date to today!
    from datetime import timedelta

    from toolbox_core.tz import today_in_tz

    today_utc = today_in_tz("UTC")
    old_start = (today_utc - timedelta(days=30)).isoformat()
    old_end = (today_utc - timedelta(days=9)).isoformat()  # 21-day planned length
    stale_idea = client.post(
        "/api/interventions",
        json={
            "title": "Stale Backlog Idea",
            "rule_text": "Test fresh start date on promotion",
            "status": "idea",
            "start_date": old_start,
            "planned_end_date": old_end,
        },
    ).json()
    promoted = client.patch(f"/api/interventions/{stale_idea['id']}", json={"status": "testing"}).json()
    today_iso = today_utc.isoformat()
    assert promoted["status"] == "testing"
    assert promoted["start_date"] == today_iso
    assert promoted["planned_end_date"] == (today_utc + timedelta(days=21)).isoformat()
    dash_promoted = client.get("/api/dashboard?days=30").json()
    eval_promoted = next(i for i in dash_promoted["interventions"] if i["id"] == stale_idea["id"])
    assert eval_promoted["days_active"] == 1
    assert eval_promoted["planned_days"] == 21
    # Clean up stale_idea so downstream counts stay exact
    assert client.delete(f"/api/interventions/{stale_idea['id']}").status_code == 200

    # Protocols CRUD + per-user isolation
    protos = client.get("/api/protocols").json()["protocols"]
    assert len(protos) == 1
    proto = protos[0]
    assert proto["title"] == "2:30 AM Circuit Breaker Protocol (CBT-I)"
    assert proto["tags"] == ["sleep", "cbti", "middle_of_night"]
    assert proto["source"] == "advisor"
    assert len(dash["protocols"]) == 1

    # Member cannot read or delete admin's protocol
    assert other.get("/api/protocols").json()["protocols"] == []
    assert other.delete(f"/api/protocols/{proto['id']}").status_code == 404

    # PATCH & manual POST protocol
    upd_p = client.patch(
        f"/api/protocols/{proto['id']}",
        json={"when_to_use": "Awake >20 min at 2–4 AM", "tags": ["sleep", "cbti"]},
    )
    assert upd_p.status_code == 200
    assert upd_p.json()["when_to_use"] == "Awake >20 min at 2–4 AM"
    assert upd_p.json()["tags"] == ["sleep", "cbti"]

    manual_p = client.post(
        "/api/protocols",
        json={"title": "Travel Recovery Checklist", "when_to_use": "Flight days", "body_md": "- Hydrate\n- Walk 20m"},
    )
    assert manual_p.status_code == 200
    assert client.delete(f"/api/protocols/{manual_p.json()['id']}").status_code == 200

    # Export JSON includes protocols
    exp = client.get("/api/export?format=json").json()
    assert len(exp["data"]["protocols"]) == 1
    assert exp["data"]["protocols"][0]["id"] == proto["id"]

    # Create a new idea so Advisor snapshot & workspace export contain BOTH ideas and protocols
    client.post(
        "/api/interventions",
        json={"title": "Magnesium 30m earlier", "rule_text": "Take Mg at 9:30 PM", "status": "idea"},
    )
    chat2 = client.post(f"/api/advisor/threads/{th['id']}/chat", json={"message": "Check my saved ideas & protocols"})
    assert chat2.status_code == 200
    ws_dir = runner.turn_calls[-1]["workspace_dir"]
    proto_ws = json.loads((ws_dir / "protocols.json").read_text(encoding="utf-8"))
    assert len(proto_ws) == 1 and proto_ws[0]["title"] == "2:30 AM Circuit Breaker Protocol (CBT-I)"

    dash_now = client.get("/api/dashboard?days=30").json()
    prompt_txt = build_advisor_prompt(
        user_message="Review my backlog",
        profile=dash_now["profile"],
        dashboard=dash_now,
        is_followup=False,
    )
    assert "### Saved Experiment Ideas (Up Next)" in prompt_txt
    assert "Magnesium 30m earlier" in prompt_txt
    assert "### Saved Protocols & Reference Guides" in prompt_txt
    assert "2:30 AM Circuit Breaker Protocol (CBT-I)" in prompt_txt
    assert "/workspace/protocols.json" in prompt_txt
    assert "save_experiment_idea" in prompt_txt
    assert "save_protocol" in prompt_txt


def test_phase6_sleep_lag1_and_welch_t_significance_guard(tmp_path: Path) -> None:
    from app.analytics import compute_correlations

    # Build 20-day series where day i afternoon caffeine reduces day i+1 morning sleep (lag=1)
    # and does NOT affect day i morning sleep!
    series: list[dict[str, Any]] = []
    for i in range(20):
        prev_caf = (i - 1) >= 0 and ((i - 1) % 2 == 0)
        today_caf = i % 2 == 0
        series.append(
            {
                "date": f"2026-03-{i + 1:02d}",
                "has_any_log": True,
                "late_caffeine_13": today_caf,
                "had_alcohol": False,
                "active_min": 0,
                "high_sodium_day": False,
                "late_dinner": False,
                "sleep_hours": 6.0 if prev_caf else 8.0,
                "bp_systolic": None,
                "energy": None,
            }
        )
    corrs = {c["id"]: c for c in compute_correlations(series)}
    assert "late_caffeine_sleep" in corrs
    c_caf = corrs["late_caffeine_sleep"]
    assert c_caf["lag_days"] == 1
    assert c_caf["delta"] == -2.0
    assert c_caf["confidence"] == "strong"

    # Noisy high-variance groups (n>=8 each, small difference) must NOT be labeled "strong"
    noisy_series: list[dict[str, Any]] = []
    yes_outcomes = [3.0, 11.0, 4.0, 10.0, 3.5, 10.5, 4.5, 9.5, 5.0]
    no_outcomes = [3.5, 11.5, 4.5, 10.5, 4.0, 11.0, 5.0, 10.0, 5.5]
    yi = ni = 0
    for i in range(19):
        prev_caf = (i - 1) >= 0 and ((i - 1) % 2 == 0)
        if i == 0:
            sh = 7.0
        elif prev_caf:
            sh = yes_outcomes[yi]
            yi += 1
        else:
            sh = no_outcomes[ni]
            ni += 1
        noisy_series.append(
            {
                "date": f"2026-04-{i + 1:02d}",
                "has_any_log": True,
                "late_caffeine_13": i % 2 == 0,
                "had_alcohol": False,
                "active_min": 0,
                "high_sodium_day": False,
                "late_dinner": False,
                "sleep_hours": sh,
                "bp_systolic": None,
                "energy": None,
            }
        )
    noisy_corrs = {c["id"]: c for c in compute_correlations(noisy_series)}
    assert "late_caffeine_sleep" in noisy_corrs
    assert noisy_corrs["late_caffeine_sleep"]["confidence"] != "strong"

    # Seeded sample data aligns morning sleep with previous-day behaviors (lag=1)
    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)
    assert client.post("/api/sample/seed").status_code == 200
    dash = client.get("/api/dashboard?days=35").json()
    sample_corrs = {c["id"]: c for c in dash["correlations"]}
    assert sample_corrs["late_caffeine_sleep"]["lag_days"] == 1
    assert sample_corrs["late_caffeine_sleep"]["delta"] < -0.5
    assert sample_corrs["alcohol_sleep"]["lag_days"] == 1
    assert sample_corrs["alcohol_sleep"]["delta"] < -0.3


def test_health1_med_events_auto_detect_recovery_metrics_and_lab_pairing() -> None:
    """HEALTH-1: regimen_id auto-detects from med_events, evaluates awakenings/hrv_ms/resting_hr/symptom_count, and pairs labs."""
    from datetime import date, timedelta

    from app.analytics import build_daily_series, evaluate_interventions

    ref = date(2026, 3, 25)
    start_dt = ref - timedelta(days=9)  # 10-day trial (2026-03-16..2026-03-25)

    vitals: list[dict[str, Any]] = []
    entries: list[dict[str, Any]] = []
    med_events: list[dict[str, Any]] = []

    # 14 baseline days + 10 trial days = 24 days
    for i in range(24):
        d = (ref - timedelta(days=23 - i)).isoformat()
        in_trial = d >= start_dt.isoformat()
        # Taken on 8 of 10 trial nights, missed on 2 nights
        taken_today = in_trial and (i % 5 != 0)
        if taken_today:
            med_events.append({"regimen_id": "med_mag", "local_date": d, "status": "taken"})

        # Outcome aligns on day d+1 (outcome_lag_days=1): baseline 2.2 awakenings, taken nights 0.5, missed nights 2.0
        prev_d = (ref - timedelta(days=24 - i)).isoformat()
        prev_in_trial = prev_d >= start_dt.isoformat()
        prev_taken = prev_in_trial and ((i - 1) % 5 != 0)
        if not prev_in_trial:
            aw = 2
            hrv = 40
            rhr = 64
        elif prev_taken:
            aw = 0
            hrv = 56
            rhr = 57
        else:
            aw = 2
            hrv = 42
            rhr = 63
        vitals.append(
            {
                "vital_type": "sleep",
                "local_date": d,
                "recorded_at": f"{d}T07:00",
                "sleep_hours": 7.5 if prev_taken else 6.4,
                "awakenings": aw,
                "hrv_ms": hrv,
                "resting_hr": rhr,
            }
        )
        if not prev_taken:
            entries.append(
                {
                    "entry_type": "symptom",
                    "local_date": d,
                    "occurred_at": f"{d}T10:00",
                    "title": "Fatigue",
                    "tags": [],
                    "metrics": {},
                }
            )

    series = build_daily_series(entries, vitals, med_events, days=30, end_date=ref)

    ivs = [
        {
            "id": "iv_mag",
            "title": "Magnesium Glycinate 400 mg",
            "rule_text": "Take bedtime",
            "status": "testing",
            "target_metric": "awakenings",
            "target_direction": "lower",
            "auto_detect_rule": "",
            "outcome_lag_days": 1,
            "start_date": start_dt.isoformat(),
            "planned_end_date": (start_dt + timedelta(days=14)).isoformat(),
            "baseline_days": 14,
            "regimen_id": "med_mag",
            "target_biomarker": "",
        },
        {
            "id": "iv_hrv",
            "title": "Mag HRV Check",
            "rule_text": "Take bedtime",
            "status": "testing",
            "target_metric": "hrv_ms",
            "target_direction": "higher",
            "auto_detect_rule": "",
            "outcome_lag_days": 1,
            "start_date": start_dt.isoformat(),
            "planned_end_date": (start_dt + timedelta(days=14)).isoformat(),
            "baseline_days": 14,
            "regimen_id": "med_mag",
            "target_biomarker": "",
        },
        {
            "id": "iv_rhr",
            "title": "Mag RHR Check",
            "rule_text": "Take bedtime",
            "status": "testing",
            "target_metric": "resting_hr",
            "target_direction": "lower",
            "auto_detect_rule": "",
            "outcome_lag_days": 1,
            "start_date": start_dt.isoformat(),
            "planned_end_date": (start_dt + timedelta(days=14)).isoformat(),
            "baseline_days": 14,
            "regimen_id": "med_mag",
            "target_biomarker": "",
        },
        {
            "id": "iv_sym",
            "title": "Symptom Count Check",
            "rule_text": "Take bedtime",
            "status": "testing",
            "target_metric": "symptom_count",
            "target_direction": "lower",
            "auto_detect_rule": "",
            "outcome_lag_days": 1,
            "start_date": start_dt.isoformat(),
            "planned_end_date": (start_dt + timedelta(days=14)).isoformat(),
            "baseline_days": 14,
            "regimen_id": "med_mag",
            "target_biomarker": "",
        },
        {
            "id": "iv_vitd",
            "title": "Vitamin D3 4000 IU",
            "rule_text": "Take daily with breakfast",
            "status": "testing",
            "target_metric": "sleep_hours",
            "target_direction": "higher",
            "auto_detect_rule": "",
            "outcome_lag_days": 0,
            "start_date": "2026-01-15",
            "planned_end_date": "2026-04-15",
            "baseline_days": 14,
            "regimen_id": "med_vitd",
            "target_biomarker": "Vitamin D, 25-OH",
        },
    ]
    labs = [
        {
            "biomarker": "Vitamin D, 25-OH",
            "test_date": "2026-01-05",
            "value_num": 24.0,
            "value_text": "24",
            "unit": "ng/mL",
            "ref_low": 30.0,
            "ref_high": 100.0,
            "flag": "low",
        },
        {
            "biomarker": "Vitamin D, 25-OH",
            "test_date": "2026-03-10",
            "value_num": 46.0,
            "value_text": "46",
            "unit": "ng/mL",
            "ref_low": 30.0,
            "ref_high": 100.0,
            "flag": "normal",
        },
    ]
    meds = [{"id": "med_mag", "name": "Magnesium Glycinate", "schedule_slot": "bedtime"}]

    evaluated_list, _ = evaluate_interventions(
        ivs,
        [],
        series,
        today=ref,
        med_events=med_events,
        labs=labs,
        meds=meds,
    )
    evaluated = {ev["id"]: ev for ev in evaluated_list}

    mag = evaluated["iv_mag"]
    assert mag["today_source"] == "med_log"
    assert mag["baseline_avg"] == 2.0
    assert mag["adherent_avg"] == 0.0
    assert mag["untaken_avg"] == 2.0
    assert mag["adherent_delta"] == -2.0
    assert mag["improving"] is True
    assert mag["trial_verdict"] == "helping"
    assert mag["signal_confidence"] in {"moderate", "strong"}

    assert evaluated["iv_hrv"]["adherent_delta"] > 10
    assert evaluated["iv_rhr"]["adherent_delta"] < -4
    assert evaluated["iv_sym"]["adherent_avg"] == 0.0

    vitd = evaluated["iv_vitd"]
    assert vitd["lab_outcome"] is not None
    assert vitd["lab_outcome"]["pre_draw"]["value_num"] == 24.0
    assert vitd["lab_outcome"]["post_draw"]["value_num"] == 46.0
    assert vitd["lab_outcome"]["delta"] == 22.0
    assert vitd["lab_outcome"]["improving"] is True
    assert vitd["lab_outcome"]["status"] == "target_reached"


def test_health2_timeline_spans_and_dashboard_integration(tmp_path: Path) -> None:
    """HEALTH-2: compute_timeline_spans handles pre-window active regimens, dose-step segments, and dashboard payload."""
    from datetime import timedelta

    from toolbox_core.tz import today_in_tz

    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    today = today_in_tz("UTC")
    pre_window_start = (today - timedelta(days=50)).isoformat()
    step_date = (today - timedelta(days=10)).isoformat()
    stop_date = (today - timedelta(days=5)).isoformat()
    exp_start = (today - timedelta(days=12)).isoformat()

    # 1. Pre-window active supplement with a mid-window dose step
    med1 = client.post(
        "/api/meds",
        json={
            "name": "Magnesium Glycinate",
            "kind": "supplement",
            "dose": "200 mg",
            "schedule_slot": "bedtime",
            "started_on": pre_window_start,
        },
    ).json()
    client.post(
        f"/api/meds/{med1['id']}/dose-change",
        json={"dose": "400 mg", "effective_on": step_date, "change_reason": "Stepped up"},
    )

    # 2. Stopped med inside window
    med2 = client.post(
        "/api/meds",
        json={
            "name": "Old Supplement",
            "kind": "supplement",
            "dose": "100 mg",
            "schedule_slot": "morning",
            "started_on": (today - timedelta(days=20)).isoformat(),
        },
    ).json()
    client.patch(f"/api/meds/{med2['id']}", json={"active": False, "ended_on": stop_date})

    # 3. Active experiment
    client.post(
        "/api/interventions",
        json={
            "title": "Evening Walk",
            "rule_text": "Walk 25 min",
            "status": "testing",
            "target_metric": "sleep_hours",
            "target_direction": "higher",
            "start_date": exp_start,
            "duration_days": 14,
        },
    )

    dash = client.get("/api/dashboard?days=30").json()
    spans = dash["timeline_spans"]
    mag_span = next(s for s in spans if s["name"] == "Magnesium Glycinate")
    assert mag_span["kind"] == "med"
    assert mag_span["started_before_window"] is True
    assert len(mag_span["segments"]) == 2
    assert mag_span["segments"][0]["dose"] == "200 mg"
    assert mag_span["segments"][0]["started_before_window"] is True
    assert mag_span["segments"][0]["is_step_change"] is False
    assert mag_span["segments"][1]["dose"] == "400 mg"
    assert mag_span["segments"][1]["start_date"] == step_date
    assert mag_span["segments"][1]["is_step_change"] is True
    assert mag_span["highlight_start"] == step_date

    stopped_span = next(s for s in spans if s["name"] == "Old Supplement")
    assert stopped_span["segments"][-1]["end_date"] == stop_date

    exp_span = next(s for s in spans if s["name"] == "Evening Walk")
    assert exp_span["kind"] == "exp"
    assert exp_span["started_on"] == exp_start


def test_health3_verdict_splits_editable_dates_and_doctor_recent_changes(tmp_path: Path) -> None:
    """HEALTH-3: PATCH intervention supports start_date/duration_days/baseline_days; Doctor Summary surfaces recent_changes."""
    from datetime import timedelta

    from toolbox_core.tz import today_in_tz

    app = create_health_app(make_settings(tmp_path), runner=FakeRunner())
    client = TestClient(app)
    _login(client)

    today = today_in_tz("UTC")
    start_d = (today - timedelta(days=14)).isoformat()
    step_d = (today - timedelta(days=6)).isoformat()

    # Create med + dose change + stopped med
    m = client.post(
        "/api/meds",
        json={
            "name": "Lisinopril",
            "kind": "medication",
            "dose": "5 mg",
            "schedule_slot": "morning",
            "started_on": start_d,
            "intended_effect": "Keep systolic BP under 125",
        },
    ).json()
    client.post(
        f"/api/meds/{m['id']}/dose-change",
        json={"dose": "10 mg", "effective_on": step_d, "change_reason": "Clinician titration"},
    )

    # Create experiment, then PATCH start_date + duration_days + baseline_days
    iv = client.post(
        "/api/interventions",
        json={
            "title": "No Caffeine After 1 PM",
            "rule_text": "Switch to decaf by 1 PM",
            "hypothesis": "Cuts sleep latency",
            "status": "testing",
            "target_metric": "sleep_hours",
            "target_direction": "higher",
            "start_date": start_d,
            "duration_days": 14,
        },
    ).json()
    new_start = (today - timedelta(days=10)).isoformat()
    r_patch = client.patch(
        f"/api/interventions/{iv['id']}",
        json={"start_date": new_start, "duration_days": 21, "baseline_days": 30},
    )
    assert r_patch.status_code == 200, r_patch.text
    patched = r_patch.json()
    assert patched["start_date"] == new_start
    assert patched["planned_end_date"] == (today + timedelta(days=11)).isoformat()
    assert patched["baseline_days"] == 30

    # Archive with outcome_notes
    r_arch = client.patch(
        f"/api/interventions/{iv['id']}",
        json={"status": "archived", "outcome_notes": "No measurable change in sleep duration."},
    )
    assert r_arch.status_code == 200
    assert r_arch.json()["outcome_notes"] == "No measurable change in sleep duration."

    # Doctor Summary includes recent_changes in both JSON and Markdown
    doc = client.get("/api/doctor-summary?days=90").json()
    changes = doc["recent_changes"]
    assert any(c["kind"] == "med_dose" and c["title"] == "Lisinopril" for c in changes)
    assert any(c["kind"] == "med_start" and c["title"] == "Lisinopril" for c in changes)
    assert any(c["kind"] == "trial_archived" and c["title"] == "No Caffeine After 1 PM" for c in changes)
    assert "## Recent Regimen & Trial Changes" in doc["markdown"]
    assert "Clinician titration" in doc["markdown"]
    assert "Keep systolic BP under 125" in doc["markdown"]


def test_polish_health2_metric_meta_has_no_unpopulated_phantom_metrics() -> None:
    """POLISH-HEALTH-2: every METRIC_META target metric must be populated by build_daily_series (no phantom glucose_mg_dl)."""
    from datetime import date

    from app.analytics.series import METRIC_META, build_daily_series

    assert "glucose_mg_dl" not in METRIC_META
    series = build_daily_series([], [], [], days=3, end_date=date(2026, 3, 25))
    assert series
    series_keys = set(series[0].keys())
    missing = sorted(set(METRIC_META.keys()) - series_keys)
    assert missing == [], f"Unpopulated phantom metrics in METRIC_META: {missing}"
