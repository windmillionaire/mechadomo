"""End-to-end tests for generalized Habits metrics, +1d lag analytics, Health bridge sync,
two-mode experiments (tactic vs noise-guarded lever + timed levers), AI idea generation,
and Advisor update_metrics proposals with 10s compensating Undo."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.db import FocusDB
from app.extractor import normalize_generated_ideas
from app.main import create_focus_app
from tests.conftest import FakeCoachRunner, login_as, make_settings, make_user_client


class _FakeIdeasExtractor:
    def __init__(self, raw_ideas: list[dict[str, Any]]) -> None:
        self.raw_ideas = raw_ideas
        self.calls: list[dict[str, Any]] = []

    def generate_experiment_ideas(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(kwargs)
        metrics = kwargs.get("metrics") or []
        valid_keys = {str(m["key"]) for m in metrics if m.get("key")}
        default_key = next((str(m["key"]) for m in metrics if m.get("enabled", True)), "focus")
        return {
            "ideas": normalize_generated_ideas(
                {"ideas": self.raw_ideas},
                valid_metric_keys=valid_keys,
                default_metric_key=default_key,
                goal_preset=str(kwargs.get("goal_preset") or "focus"),
            ),
            "model": "fake-helium",
        }


def test_presets_continuous_metrics_health_sync_and_manual_override(
    tmp_path: Path, monkeypatch: Any
) -> None:
    cfg = replace(
        make_settings(tmp_path),
        health_bridge_url="http://127.0.0.1:8120/internal/context",
        health_bridge_token="health-bridge-secret-123",
    )
    app = create_focus_app(cfg, coach_runner=FakeCoachRunner("ok"))
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # Mock Health Tracker /internal/context daily_metrics export
    health_payload = {
        "app_key": "health",
        "configured": True,
        "connected": True,
        "found": True,
        "data": {
            "daily_metrics": [
                {"date": "2026-12-20", "sleep_hours": 6.2, "hrv_ms": 48, "awakenings": 2},
                {"date": "2026-12-21", "sleep_hours": 7.8, "hrv_ms": 62, "awakenings": 0},
                {"date": "2026-12-22", "sleep_hours": 7.5, "hrv_ms": 59, "awakenings": 1},
            ],
            "available_metrics": ["sleep_hours", "hrv_ms", "awakenings"],
        },
    }
    monkeypatch.setattr(app.state.bridge_hub, "fetch_one", lambda *_a, **_kw: health_payload)

    # 1. Switch to Sleep preset (with Health bridge available -> sleep_hours defaults to source='health')
    sw = client.patch(
        "/api/metrics",
        json={
            "goal_preset": "sleep",
            "goal_statement": "Get 7.5+ hrs restorative sleep",
            "apply_preset": True,
        },
    )
    assert sw.status_code == 200, sw.text
    gm = sw.json()
    assert gm["goal_preset"] == "sleep"
    assert gm["goal_statement"] == "Get 7.5+ hrs restorative sleep"
    m_by_key = {m["key"]: m for m in gm["metrics"]}
    assert m_by_key["sleep_hours"]["type"] == "number"
    assert m_by_key["sleep_hours"]["lag_days"] == 1
    assert m_by_key["sleep_hours"]["source"] == "health"
    assert m_by_key["rested"]["lag_days"] == 1

    # Add a second Health-synced continuous metric (awakenings, lower is better)
    add_m = client.patch(
        "/api/metrics",
        json={
            "metrics": [
                *gm["metrics"],
                {
                    "key": "awakenings",
                    "label": "Awakenings",
                    "type": "number",
                    "unit": "count",
                    "direction": "lower",
                    "lag_days": 1,
                    "source": "health",
                    "health_field": "awakenings",
                },
            ]
        },
    )
    assert add_m.status_code == 200, add_m.text
    assert any(m["key"] == "awakenings" and m["direction"] == "lower" for m in add_m.json()["metrics"])

    # 2. Explicit POST /api/health-sync is idempotent and populates metric_values
    sync1 = client.post("/api/health-sync")
    assert sync1.status_code == 200, sync1.text
    assert sync1.json()["synced_points"] >= 6
    sync2 = client.post("/api/health-sync")
    assert sync2.status_code == 200

    # 3. Manual override for 2026-12-21 takes precedence over Health reading in analytics
    ov = client.post(
        "/api/metric-values",
        json={"local_date": "2026-12-21", "metric_key": "sleep_hours", "value_num": 8.2, "note": "Slept in"},
    )
    assert ov.status_code == 200
    mv_id = ov.json()["metric_value"]["id"]

    dash = client.get("/api/dashboard?today=2026-12-22&window_days=14").json()
    sleep_series = next(ms for ms in dash["analytics"]["metric_series"] if ms["key"] == "sleep_hours")
    pts = {p["date"]: p for p in sleep_series["points"]}
    assert pts["2026-12-20"]["value"] == 6.2
    assert pts["2026-12-20"]["source"] == "health"
    assert pts["2026-12-21"]["value"] == 8.2
    assert pts["2026-12-21"]["source"] == "manual"
    assert pts["2026-12-22"]["value"] == 7.5
    assert pts["2026-12-22"]["ma7"] is not None

    # 4. Strict per-user isolation on metric values
    client_b, _ = make_user_client(app, cfg, email="son@example.com", name="Son")
    assert client_b.delete(f"/api/metric-values/{mv_id}").status_code == 404
    assert client.delete(f"/api/metric-values/{mv_id}").status_code == 200


def test_next_morning_lag_tag_signals_and_two_mode_experiments(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg)
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # Configure Sleep preset (sleep_hours has lag_days=1 -> evening action on Day T pairs with Day T+1 sleep!)
    assert (
        client.patch("/api/metrics", json={"goal_preset": "sleep", "apply_preset": True}).status_code
        == 200
    )

    # Seed 10 days (Dec 10..Dec 19):
    # - Days Dec 10..14: tagged 'late_caffeine' -> next morning (Dec 11..15) sleep = 5.5 hrs
    # - Days Dec 15..19: no caffeine tag -> next morning (Dec 16..20) sleep = 8.0 hrs
    base = date(2026, 12, 10)
    for i in range(10):
        action_day = (base + timedelta(days=i)).isoformat()
        next_morning = (base + timedelta(days=i + 1)).isoformat()
        is_caffeine = i < 5
        assert (
            client.put(
                f"/api/daily/{action_day}",
                json={
                    "note": "Late coffee" if is_caffeine else "Herbal tea",
                    "context_tags": ["late_caffeine"] if is_caffeine else ["cool_room"],
                },
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/metric-values",
                json={
                    "local_date": next_morning,
                    "metric_key": "sleep_hours",
                    "value_num": 5.5 if is_caffeine else 8.0,
                },
            ).status_code
            == 200
        )

    # 1) TACTIC experiment: judged honestly by immediate Helped/Meh/Didn't ratings
    tactic = client.post(
        "/api/experiments",
        json={
            "title": "4-7-8 breathing reset",
            "rule_text": "Do 4 cycles when lying awake.",
            "kind": "tactic",
            "start_date": "2026-12-15",
        },
    ).json()["experiment"]
    for d, rating in (
        ("2026-12-15", "helped"),
        ("2026-12-16", "helped"),
        ("2026-12-17", "helped"),
        ("2026-12-18", "meh"),
    ):
        assert (
            client.put(
                f"/api/experiments/{tactic['id']}/checkin",
                json={"local_date": d, "status": "done", "helpful": rating},
            ).status_code
            == 200
        )

    # 2) LEVER experiment with +1d lag & track_time=True (early vs late timing split!)
    #    Done on Dec 15..19 (paired against Dec 16..20 sleep = 8.0 vs pre-trial Dec 10..14 -> 5.5!)
    lever = client.post(
        "/api/experiments",
        json={
            "title": "Evening magnesium",
            "rule_text": "Take magnesium glycinate before bed.",
            "kind": "lever",
            "target_metric": "sleep_hours",
            "track_time": True,
            "start_date": "2026-12-15",
        },
    ).json()["experiment"]
    # Also test timing split: earlier times (20:30, 20:45) on Dec 15-16 vs later times (22:45, 23:00) on Dec 17-19
    # Override Dec 19-20 sleep slightly so early vs late split has distinct averages
    assert (
        client.post(
            "/api/metric-values",
            json={"local_date": "2026-12-16", "metric_key": "sleep_hours", "value_num": 8.4},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/metric-values",
            json={"local_date": "2026-12-17", "metric_key": "sleep_hours", "value_num": 8.2},
        ).status_code
        == 200
    )
    for d, hhmm in (
        ("2026-12-15", "20:30"),
        ("2026-12-16", "20:45"),
        ("2026-12-17", "22:45"),
        ("2026-12-18", "23:00"),
    ):
        assert (
            client.put(
                f"/api/experiments/{lever['id']}/checkin",
                json={"local_date": d, "status": "done", "logged_time": hhmm},
            ).status_code
            == 200
        )

    # 3) Noisy/flat lever: done evenly across low & high sleep days -> honest 'flat' verdict!
    flat_lever = client.post(
        "/api/experiments",
        json={
            "title": "Socks in bed",
            "rule_text": "Wear warm socks.",
            "kind": "lever",
            "target_metric": "sleep_hours",
            "start_date": "2026-12-10",
        },
    ).json()["experiment"]
    for d in ("2026-12-10", "2026-12-11", "2026-12-15", "2026-12-16"):
        assert (
            client.put(
                f"/api/experiments/{flat_lever['id']}/checkin",
                json={"local_date": d, "status": "done"},
            ).status_code
            == 200
        )

    dash = client.get("/api/dashboard?today=2026-12-20&window_days=30").json()
    analytics = dash["analytics"]

    # Verify lag=+1d tag signal caught late_caffeine -> -2.5+ hrs next morning!
    sleep_sigs = analytics["tag_signals_by_metric"]["sleep_hours"]
    caff_sig = next(s for s in sleep_sigs if s["tag"] == "late_caffeine")
    assert caff_sig["lag_days"] == 1
    assert caff_sig["favorable"] is False
    assert caff_sig["delta"] < -2.0

    exps = {e["id"]: e for e in analytics["experiments"]}

    # Tactic verdict
    t_imp = exps[tactic["id"]]["impact"]
    assert t_imp["kind"] == "tactic"
    assert t_imp["status"] == "positive"
    assert "Helped 3 of 4" in t_imp["label"]

    # Lag-aware timed lever verdict + early/late timing split
    l_imp = exps[lever["id"]]["impact"]
    assert l_imp["kind"] == "lever"
    assert l_imp["target_lag_days"] == 1
    assert l_imp["status"] == "positive"
    assert "Early lift" in l_imp["label"]
    assert l_imp["timing_insight"] is not None
    assert l_imp["timing_insight"]["early_avg"] > l_imp["timing_insight"]["late_avg"]

    # Noise-guarded flat lever refuses to claim false lift
    f_imp = exps[flat_lever["id"]]["impact"]
    assert f_imp["status"] == "flat"
    assert "No clear shift" in f_imp["label"]


def test_ai_idea_generation_and_advisor_update_metrics_proposal_undo(tmp_path: Path) -> None:
    fake_ext = _FakeIdeasExtractor(
        [
            {
                "title": "No screens 45m before bed",
                "rule_text": "Plug phone in outside the bedroom 45 min before sleep.",
                "why_it_helps": "Cuts late-night alerting so sleep onset is faster.",
                "kind": "lever",
                "target_metric": "sleep_hours",
                "effort": "medium",
                "target_days": 10,
            },
            {
                "title": "Cognitive shuffle",
                "rule_text": "Picture random neutral words if mind races in bed.",
                "why_it_helps": "Interrupts rumination loops in the moment.",
                "kind": "tactic",
                "effort": "low",
                "target_days": 7,
            },
            {
                "title": "Morning sunlight timing",
                "rule_text": "Get 10 min outside light after waking and log the time.",
                "why_it_helps": "Anchors circadian timing for next-night sleep.",
                "kind": "lever",
                "target_metric": "sleep_hours",
                "track_time": True,
                "effort": "low",
                "target_days": 10,
            },
        ]
    )
    proposal_reply = (
        "Let's switch your setup to Better Sleep.\n\n```focus-proposal\n"
        + json.dumps(
            {
                "title": "Switch to Better Sleep preset",
                "action": "update_metrics",
                "summary": "Track Sleep (hrs, +1d lag), Awakenings, and Morning Energy.",
                "payload": {
                    "goal_preset": "sleep",
                    "goal_statement": "Consistent 7.5+ hrs sleep",
                    "apply_preset": True,
                },
            }
        )
        + "\n```"
    )
    cfg = make_settings(tmp_path)
    app = create_focus_app(
        cfg,
        coach_runner=FakeCoachRunner(proposal_reply),
        extractor=fake_ext,
    )
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # 1. Advisor update_metrics proposal -> apply -> 10s compensating Undo restores prior preset
    assert client.get("/api/metrics").json()["goal_preset"] == "focus"
    th = client.post("/api/advisor/threads", json={"title": "Sleep setup"}).json()["thread"]
    r = client.post(
        f"/api/advisor/threads/{th['id']}/chat",
        json={"message": "Set me up to optimize sleep", "today": "2026-12-24"},
    )
    assert r.status_code == 200
    evs = [json.loads(line[5:].strip()) for line in r.text.splitlines() if line.startswith("data:")]
    prop = next(e for e in evs if e["type"] == "done")["proposals"][0]
    assert prop["action"] == "update_metrics"

    ap = client.post("/api/advisor/proposals/apply", json={"proposal_id": prop["id"]})
    assert ap.status_code == 200, ap.text
    after_apply = client.get("/api/metrics").json()
    assert after_apply["goal_preset"] == "sleep"
    assert after_apply["goal_statement"] == "Consistent 7.5+ hrs sleep"

    # 2. Generate 3 tailored AI ideas for the Sleep goal -> immediately surfaced in /api/catalog/deal
    gen = client.post("/api/ideas/generate", json={"hint": "I wake up at 3am"})
    assert gen.status_code == 200, gen.text
    ideas = gen.json()["ideas"]
    assert len(ideas) == 3
    assert any(i["kind"] == "tactic" for i in ideas)
    assert any(i["track_time"] is True for i in ideas)

    deal = client.get("/api/catalog/deal?count=3").json()["items"]
    dealt_titles = {d["title"] for d in deal}
    assert dealt_titles == {i["title"] for i in ideas}

    # 3. Compensating Undo restores exact pre-apply 'focus' preset & metrics
    undone = client.post("/api/advisor/proposals/undo", json={"proposal_id": prop["id"]})
    assert undone.status_code == 200, undone.text
    after_undo = client.get("/api/metrics").json()
    assert after_undo["goal_preset"] == "focus"
    assert after_undo["goal_statement"] == ""


def test_v5_database_migrates_cleanly_to_v6_metric_values(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_v5.db"
    db_init = FocusDB(db_path)
    uid = db_init.upsert_user(email="u6@example.com", name="U6", picture="", role="admin")["id"]
    exp = db_init.create_experiment(uid, {"title": "Existing trial", "rule_text": "Keep going"})

    with sqlite3.connect(db_path) as conn:
        conn.execute("DROP TABLE metric_values;")
        conn.execute("PRAGMA user_version = 5;")
        conn.commit()

    upgraded = FocusDB(db_path)
    with sqlite3.connect(db_path) as conn:
        assert int(conn.execute("PRAGMA user_version").fetchone()[0]) == 6
        tables = {str(r[0]) for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "metric_values" in tables

    # Existing experiment preserved with default lever kind
    loaded = upgraded.get_experiment(uid, exp["id"])
    assert loaded is not None and loaded["kind"] == "lever"
    mv = upgraded.upsert_metric_value(uid, local_date="2026-12-24", metric_key="sleep_hours", value_num=7.5)
    assert mv["value_num"] == 7.5


def test_guided_experiment_designer_auto_metric_reminder_and_confounding(
    tmp_path: Path, monkeypatch: Any
) -> None:
    from app.extractor import normalize_designed_experiment

    class _FakeDesignExtractor:
        def design_experiment(self, **kwargs: Any) -> dict[str, Any]:
            return normalize_designed_experiment(
                {
                    "summary": "Pair an afternoon caffeine cutoff with Health-synced Sleep (+1d lag).",
                    "confounding_note": "",
                    "options": [
                        {
                            "title": "No caffeine after 1 PM",
                            "rule_text": "Finish coffee and tea before 1:00 PM.",
                            "why_it_helps": "Clears caffeine before deep sleep.",
                            "kind": "lever",
                            "effort": "medium",
                            "target_days": 10,
                            "track_time": False,
                            "suggested_reminder_time": "13:00",
                            "metric_key": "sleep_hours",
                            "metric_label": "Sleep",
                            "metric_type": "number",
                            "metric_unit": "hrs",
                            "metric_direction": "higher",
                            "metric_lag_days": 1,
                            "metric_source": "health",
                            "metric_health_field": "sleep_hours",
                        },
                        {
                            "title": "4-7-8 breathing in bed",
                            "rule_text": "Do 4 cycles if awake past 15 minutes.",
                            "why_it_helps": "Calms racing thoughts immediately.",
                            "kind": "tactic",
                            "effort": "low",
                            "target_days": 7,
                            "track_time": False,
                            "suggested_reminder_time": "",
                            "metric_key": "sleep_hours",
                            "metric_label": "Sleep",
                            "metric_type": "number",
                        },
                    ],
                },
                existing_metrics=kwargs["existing_metrics"],
                health_bridge_configured=kwargs["health_bridge_configured"],
                active_experiments=kwargs["active_experiments"],
            )

    cfg = replace(
        make_settings(tmp_path),
        health_bridge_url="http://127.0.0.1:8120/internal/context",
        health_bridge_token="health-tok-999",
    )
    app = create_focus_app(
        cfg,
        coach_runner=FakeCoachRunner("ok"),
        extractor=_FakeDesignExtractor(),
    )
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
                    {"date": "2026-12-20", "sleep_hours": 6.8},
                    {"date": "2026-12-21", "sleep_hours": 7.6},
                ],
                "available_metrics": ["sleep_hours"],
            },
        },
    )

    # 1. Guided design returns structured options with auto-attached Health metric
    des1 = client.post(
        "/api/experiments/design",
        json={"goal_text": "Stop waking up at 3 AM", "preset_hint": "sleep"},
    )
    assert des1.status_code == 200, des1.text
    d1 = des1.json()
    assert d1["ok"] is True
    assert d1["used_ai"] is True
    assert len(d1["options"]) == 2
    opt0 = d1["options"][0]
    assert opt0["metric"]["key"] == "sleep_hours"
    assert opt0["metric"]["source"] == "health"
    assert opt0["metric"]["lag_days"] == 1

    # 2. Creating the designed experiment atomically registers sleep_hours, preserves existing focus metrics, and creates linked reminder
    cr1 = client.post(
        "/api/experiments",
        json={
            "title": opt0["title"],
            "rule_text": opt0["rule_text"],
            "kind": opt0["kind"],
            "target_metric": opt0["metric"]["key"],
            "metric": opt0["metric"],
            "target_days": opt0["target_days"],
            "reminder_time": opt0["suggested_reminder_time"],
            "start_date": "2026-12-18",
        },
    )
    assert cr1.status_code == 200, cr1.text
    exp1 = cr1.json()["experiment"]
    assert cr1.json()["reminder"]["time_hhmm"] == "13:00"
    metrics_after = {m["key"]: m for m in client.get("/api/metrics").json()["metrics"]}
    assert "sleep_hours" in metrics_after and "focus" in metrics_after

    # 3. Running a second concurrent experiment on sleep_hours surfaces confounding warning in designer & dashboard!
    des2 = client.post(
        "/api/experiments/design",
        json={"goal_text": "Try magnesium for sleep", "preset_hint": "sleep"},
    )
    assert des2.status_code == 200
    assert "No caffeine after 1 PM" in des2.json()["confounding_note"]

    exp2 = client.post(
        "/api/experiments",
        json={
            "title": "Evening magnesium",
            "rule_text": "Take magnesium before bed.",
            "kind": "lever",
            "target_metric": "sleep_hours",
            "track_time": True,
            "target_days": 10,
            "start_date": "2026-12-19",
        },
    ).json()["experiment"]

    for d in ("2026-12-19", "2026-12-20"):
        assert client.put(f"/api/experiments/{exp1['id']}/checkin", json={"local_date": d, "status": "done"}).status_code == 200
        assert client.put(f"/api/experiments/{exp2['id']}/checkin", json={"local_date": d, "status": "done", "logged_time": "21:30"}).status_code == 200

    dash = client.get("/api/dashboard?today=2026-12-21&window_days=14").json()
    exps_by_id = {e["id"]: e for e in dash["analytics"]["experiments"]}
    e1 = exps_by_id[exp1["id"]]
    e2 = exps_by_id[exp2["id"]]
    assert e1["overlaps"][0]["id"] == exp2["id"]
    assert e1["overlaps"][0]["same_metric"] is True
    assert e1["overlap_dates"] == ["2026-12-19", "2026-12-20"]
    assert "Evening magnesium" in e1["confounding_note"]
    assert e2["overlaps"][0]["id"] == exp1["id"]
    assert len(e2["recent_checkins"]) == 2

    # 4. Local fallback works cleanly when GEMINI_API_KEY is absent
    plain_cfg = replace(make_settings(tmp_path / "noai"), gemini_api_key="")
    c_noai = TestClient(create_focus_app(plain_cfg, coach_runner=FakeCoachRunner("ok")))
    login_as(c_noai, plain_cfg, "admin@example.com")
    fb = c_noai.post("/api/experiments/design", json={"goal_text": "Improve sleep quality"})
    assert fb.status_code == 200, fb.text
    assert fb.json()["used_ai"] is False
    assert len(fb.json()["options"]) >= 2


def test_direct_habit_creation_with_custom_reminder_and_tz_headers_contract(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_focus_app(cfg, coach_runner=FakeCoachRunner("ok"))
    client = TestClient(app)
    login_as(client, cfg, "admin@example.com")

    # Arbitrary habit created directly into Habits with optional weekday reminder
    resp = client.post(
        "/api/experiments",
        json={
            "title": "Take vitamin D",
            "rule_text": "Keep bottle beside coffee mug",
            "effort": "low",
            "status": "playbook",
            "reminder_time": "08:15",
            "reminder_days": [1, 2, 3, 4, 5],
            "reminder_skip_if_done": True,
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["experiment"]["status"] == "playbook"
    assert body["experiment"]["title"] == "Take vitamin D"
    rem = body["reminder"]
    assert rem is not None
    assert rem["target_type"] == "habit"
    assert rem["target_id"] == body["experiment"]["id"]
    assert rem["time_hhmm"] == "08:15"
    assert rem["days_of_week"] == [1, 2, 3, 4, 5]
    assert rem["skip_if_done"] is True
    assert rem["url"] == "/#tab=habits"

    # Regression guard: tzHeaders must merge extra headers (never drop Content-Type: application/json)
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    fmt_js = (static_dir / "js" / "format.js").read_text(encoding="utf-8")
    api_js = (static_dir / "js" / "api.js").read_text(encoding="utf-8")
    assert "...getTimezoneHeaders()" in fmt_js
    assert "formatApiErrorDetail" in api_js


