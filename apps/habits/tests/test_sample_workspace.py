"""End-to-end tests for Habits virtual +sample workspace and scenarios."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_focus_app
from tests.conftest import make_settings
from toolbox_core.sample_workspace import (
    SAMPLE_LAUNCH_KEY_FILENAME,
    clear_sample_caches,
    derive_sample_launch_key,
    sign_sample_launch_ticket,
)


def test_focus_sample_workspace_launch_scenarios_push_guard_and_isolation(tmp_path: Path) -> None:
    clear_sample_caches()
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / ".wake-hub").write_text("managed\n", encoding="utf-8")
    al_file = al_dir / "habits.json"
    al_file.write_text(
        json.dumps(
            {
                "admins": ["admin@example.com"],
                "members": ["son@example.com"],
                "limits": {"member_monthly_usd_limit": 8.0},
            }
        ),
        encoding="utf-8",
    )
    launch_key = derive_sample_launch_key("test-focus-sync-token")
    (al_dir / SAMPLE_LAUNCH_KEY_FILENAME).write_text(launch_key + "\n", encoding="utf-8")

    cfg = make_settings(tmp_path, allowlist_file=al_file)
    app = create_focus_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8130", follow_redirects=False)

    # Seed a real entry in admin's personal Habits account first
    assert client.post("/api/auth/dev").status_code == 200
    real_pulse = client.post("/api/pulses", json={"focus": 3, "mood": 3, "note": "Real user pulse"})
    assert real_pulse.status_code == 200

    # Launch sample workspace via signed Wake Hub ticket
    ticket = sign_sample_launch_ticket(
        launch_key,
        app_key="habits",
        actor_email="admin@example.com",
        actor_name="Admin",
        role="member",
        scenario="rich",
    )
    launch = client.get(f"/api/auth/sample-launch?ticket={ticket}")
    assert launch.status_code == 303
    assert launch.headers["location"] == "/"

    boot = client.get("/api/bootstrap").json()
    assert boot["user"]["email"] == "admin+sample@example.com"
    assert boot["user"]["is_sample_workspace"] is True
    assert boot["user"]["role"] == "member"
    assert boot["sample_workspace"]["scenario"] == "rich"

    # Rich scenario populates Health daily cache, Health-rule & Health-time scatter trials, per-session trial, queued trial, graduated habits & Advisor designer thread
    dash = client.get("/api/dashboard?window_days=28").json()
    assert len(dash["today_pulses"]) >= 1
    assert len(dash["today_metric_values"]) >= 1
    assert len(dash["metrics_config"]) >= 3
    assert len(dash["health_fields_catalog"]) >= 10
    assert len(dash["reminders"]) >= 1
    pulses_resp = client.get("/api/export?format=json").json()["data"]
    assert len(pulses_resp["pulses"]) >= 28
    assert all(p.get("note") != "Real user pulse" for p in pulses_resp["pulses"])
    exps_by_title = {e["title"]: e for e in dash["analytics"]["experiments"]}
    exp_statuses = {e["status"] for e in exps_by_title.values()}
    assert {"active", "queued", "playbook"}.issubset(exp_statuses)
    # Health-rule & Health-time trials on sleep_hours detect same-outcome confounding & scatter timing split
    caff = exps_by_title["No caffeine after 1 PM"]
    mag = exps_by_title["Evening magnesium timing"]
    noise = exps_by_title["Brown noise while working"]
    queued = exps_by_title["Cool bedroom (66°F) before bed"]
    assert caff["variable_config"]["source"] == "health"
    assert caff["overlaps"] and caff["overlaps"][0]["id"] == mag["id"]
    assert mag["impact"]["chart_mode"] == "scatter"
    assert len(mag["impact"]["scatter_points"]) >= 6
    assert mag["impact"]["timing_insight"] is not None
    # Per-session Focus trial has real With-vs-Without stats and ZERO confounding with Sleep trials!
    assert noise["cadence"] == "session"
    assert noise["impact"]["chart_mode"] == "session_compare"
    assert noise["impact"]["session_stats"]["total"] >= 10
    assert noise["overlaps"] == []
    assert noise["confounding_note"] == ""
    # Queued trial waits behind caffeine cutoff; graduated habit carries proven evidence badge
    assert queued["status"] == "queued"
    assert queued["waiting_on_experiment_id"] == caff["id"]
    assert exps_by_title["2 minutes of daylight"]["evidence_badge"]

    # Apply the pre-seeded AI Coach proposal cleanly
    threads = client.get("/api/advisor/threads").json()["threads"]
    assert len(threads) == 1
    thread_detail = client.get(f"/api/advisor/threads/{threads[0]['id']}").json()
    proposals = thread_detail["proposals"]
    assert len(proposals) == 1
    assert proposals[0]["status"] == "pending"
    applied = client.post("/api/advisor/proposals/apply", json={"proposal_id": proposals[0]["id"]})
    assert applied.status_code == 200

    # Push is disabled in sample workspace
    push_cfg = client.get("/api/push/settings").json()
    assert push_cfg["sample_disabled"] is True
    assert (
        client.post(
            "/api/push/subscribe",
            json={"endpoint": "https://push.example/x", "p256dh": "k", "auth": "a"},
        ).status_code
        == 403
    )

    # Switch to student_nomed -> custom facets, usage recorded for sample user
    sw_stu = client.post("/api/sample-workspace/switch", json={"scenario": "student_nomed"})
    assert sw_stu.status_code == 200
    dash_stu = client.get("/api/dashboard?window_days=14").json()
    assert dash_stu["facet_config"]["facets"]["mood"]["label"] == "Calm"
    assert client.get("/api/usage").json()["me"]["cost_usd"] > 0

    # Switch to empty -> blank slate
    sw_empty = client.post("/api/sample-workspace/switch", json={"scenario": "empty"})
    assert sw_empty.status_code == 200
    assert client.get("/api/export?format=json").json()["data"]["pulses"] == []
    assert client.get("/api/experiments").json()["experiments"] == []

    # Exit restores real admin session with original pulse intact and clean admin usage rollup
    ex = client.post("/api/sample-workspace/exit")
    assert ex.status_code == 200
    assert ex.json()["restored"] is True
    real_pulses = client.get("/api/export?format=json").json()["data"]["pulses"]
    assert [p["note"] for p in real_pulses] == ["Real user pulse"]
    real_usage = client.get("/api/usage").json()
    assert real_usage["app"]["cost_usd"] == 0.0
    assert real_usage["app"]["by_user"] == []
