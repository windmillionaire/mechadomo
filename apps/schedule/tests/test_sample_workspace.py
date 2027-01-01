"""End-to-end tests for Schedule virtual +sample workspace and scenarios."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date
from pathlib import Path

from conftest import FakeCoachRunner, make_settings
from fastapi.testclient import TestClient

from app.main import create_schedule_app
from toolbox_core.sample_workspace import (
    SAMPLE_LAUNCH_KEY_FILENAME,
    clear_sample_caches,
    derive_sample_launch_key,
    sign_sample_launch_ticket,
)


def test_schedule_sample_workspace_launch_scenarios_role_reset_and_isolation(tmp_path: Path) -> None:
    clear_sample_caches()
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir(parents=True, exist_ok=True)
    (al_dir / ".wake-hub").write_text("managed\n", encoding="utf-8")
    al_file = al_dir / "schedule.json"
    al_file.write_text(
        json.dumps(
            {
                "admins": ["parent@example.com"],
                "members": ["teen@example.com"],
                "limits": {"member_monthly_usd_limit": 10.0},
            }
        ),
        encoding="utf-8",
    )
    launch_key = derive_sample_launch_key("test-sync-token")
    (al_dir / SAMPLE_LAUNCH_KEY_FILENAME).write_text(launch_key + "\n", encoding="utf-8")

    cfg = replace(make_settings(tmp_path), allowlist_file=al_file)
    app = create_schedule_app(cfg, coach_runner=FakeCoachRunner())
    client = TestClient(app, base_url="http://127.0.0.1:8180", follow_redirects=False)

    # Create a real personal task in admin's own workspace first
    assert client.post("/api/auth/dev").status_code == 200
    today_iso = date.today().isoformat()
    real_task = client.post(
        "/api/tasks",
        json={
            "title": "Real personal dentist booking",
            "tier": "must",
            "est_minutes": 25,
            "scheduled_date": today_iso,
        },
    ).json()["task"]
    assert real_task["title"] == "Real personal dentist booking"

    # Launch sample workspace via signed Wake Hub ticket (1-click flow)
    ticket = sign_sample_launch_ticket(
        launch_key,
        app_key="schedule",
        actor_email="parent@example.com",
        actor_name="Parent Admin",
        role="member",
        scenario="rich",
    )
    launch = client.get(f"/api/auth/sample-launch?ticket={ticket}")
    assert launch.status_code == 303
    assert launch.headers["location"] == "/"
    assert client.get(f"/api/auth/sample-launch?ticket={ticket}").status_code == 403

    boot = client.get("/api/bootstrap").json()
    assert boot["user"]["email"] == "parent+sample@example.com"
    assert boot["user"]["is_sample_workspace"] is True
    assert boot["user"]["role"] == "member"
    assert boot["sample_workspace"]["active"] is True
    assert boot["sample_workspace"]["scenario"] == "rich"
    sample_uid = boot["user"]["id"]

    # Verify rich board: Today mix of slots + done/todo, carryover, upcoming days, backlog, presets & draft plan
    board = client.get("/api/board?days=4").json()
    today_day = board["today_day"]
    assert len(today_day["tasks"]) == 5
    assert any(t["status"] == "done" for t in today_day["tasks"])
    assert any(t["status"] == "todo" for t in today_day["tasks"])
    assert {t["time_slot"] for t in today_day["tasks"]} >= {"morning", "afternoon", "evening"}
    assert today_day["summary"]["status"] in {"comfortable", "full"}
    assert len(board["carryover"]) == 2
    assert len(board["backlog"]) >= 4
    assert len(board["presets"]) >= 3
    assert all(
        t["title"] != "Real personal dentist booking"
        for d in board["days"]
        for t in d["tasks"]
    )

    plan_res = client.get("/api/plan/active").json()
    assert plan_res["session"] is not None
    assert plan_res["session"]["status"] == "draft"
    day_hints = plan_res["session"]["state"].get("day_hints") or []
    assert len(day_hints) == 2
    assert all(isinstance(h.get("anchor"), str) and h["anchor"].strip() for h in day_hints)
    assert all("note" not in h for h in day_hints)

    # Verify pre-seeded AI Advisor thread with live pending proposal -> Apply works!
    threads = client.get("/api/advisor/threads").json()["threads"]
    assert len(threads) == 1
    detail = client.get(f"/api/advisor/threads/{threads[0]['id']}").json()
    proposals = detail["proposals"]
    assert len(proposals) == 1
    assert proposals[0]["status"] == "pending"

    applied = client.post("/api/advisor/proposals/apply", json={"proposal_id": proposals[0]["id"]})
    assert applied.status_code == 200
    assert applied.json()["proposal"]["status"] == "applied"
    after_board = client.get("/api/board?days=4").json()
    assert len(after_board["today_day"]["tasks"]) == 4

    # Role toggle (member -> admin -> member) works without allowlist rejection
    assert client.post("/api/sample-workspace/switch", json={"role": "admin"}).status_code == 200
    assert client.get("/api/bootstrap").json()["user"]["role"] == "admin"
    assert client.post("/api/sample-workspace/switch", json={"role": "member"}).status_code == 200
    assert client.get("/api/bootstrap").json()["user"]["role"] == "member"

    # Reset wipes user mutations & ephemeral files and re-seeds rich cleanly
    scratch = cfg.users_dir / sample_uid / "temp.txt"
    scratch.parent.mkdir(parents=True, exist_ok=True)
    scratch.write_text("temp", encoding="utf-8")
    assert client.post("/api/sample-workspace/reset", json={"scenario": "rich"}).status_code == 200
    assert not scratch.exists()
    assert len(client.get("/api/board?days=4").json()["today_day"]["tasks"]) == 5

    # Switch to overbooked -> over-capacity Today, multiple carryovers, triage proposals & near-cap usage
    assert client.post("/api/sample-workspace/switch", json={"scenario": "overbooked"}).status_code == 200
    ov_board = client.get("/api/board?days=4").json()
    assert ov_board["today_day"]["summary"]["status"] == "over"
    assert ov_board["today_day"]["summary"]["over_by_mins"] > 0
    assert len(ov_board["carryover"]) >= 4
    sample_usage = client.get("/api/usage").json()
    assert sample_usage["me"]["cost_usd"] > 0
    assert sample_usage["me"]["total_tokens"] > 0

    # Switch to empty -> clean blank workspace (0 tasks, 0 carryover, 0 backlog)
    assert client.post("/api/sample-workspace/switch", json={"scenario": "empty"}).status_code == 200
    empty_board = client.get("/api/board?days=4").json()
    assert empty_board["today_day"]["tasks"] == []
    assert empty_board["carryover"] == []
    assert empty_board["backlog"] == []
    assert client.get("/api/plan/active").json()["session"] is None

    # Exit -> restores real admin session with personal task untouched & zero sample usage pollution
    ex = client.post("/api/sample-workspace/exit")
    assert ex.status_code == 200
    assert ex.json()["restored"] is True
    real_boot = client.get("/api/bootstrap").json()
    assert real_boot["user"]["email"] == "parent@example.com"
    assert real_boot["user"]["role"] == "admin"
    real_board = client.get("/api/board?days=4").json()
    assert [t["title"] for t in real_board["today_day"]["tasks"]] == ["Real personal dentist booking"]
    real_usage = client.get("/api/usage").json()
    assert real_usage["app"]["cost_usd"] == 0.0
    assert real_usage["app"]["by_user"] == []
