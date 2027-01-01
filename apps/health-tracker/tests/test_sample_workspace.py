"""End-to-end tests for Health Tracker virtual +sample workspace and scenarios."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_health_app
from tests.conftest import FakePushClient, make_settings
from toolbox_core.sample_workspace import (
    SAMPLE_LAUNCH_KEY_FILENAME,
    clear_sample_caches,
    derive_sample_launch_key,
    sign_sample_launch_ticket,
)


def test_health_sample_workspace_launch_scenarios_push_guard_role_switch_and_isolation(tmp_path: Path) -> None:
    clear_sample_caches()
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / ".wake-hub").write_text("managed\n", encoding="utf-8")
    al_file = al_dir / "health.json"
    al_file.write_text(
        json.dumps(
            {
                "admins": ["admin@example.com"],
                "members": ["member@example.com"],
                "limits": {"member_monthly_usd_limit": 10.0},
            }
        ),
        encoding="utf-8",
    )
    launch_key = derive_sample_launch_key("test-health-sync-token")
    (al_dir / SAMPLE_LAUNCH_KEY_FILENAME).write_text(launch_key + "\n", encoding="utf-8")

    cfg = make_settings(tmp_path, allowlist_path=al_file)
    push = FakePushClient(configured=True)
    app = create_health_app(cfg, push_client=push)
    client = TestClient(app, base_url="http://127.0.0.1:8120", follow_redirects=False)

    # Create a real entry in admin's own workspace first
    assert client.post("/api/auth/dev", json={"email": "admin@example.com"}).status_code == 200
    real_entry = client.post(
        "/api/entries",
        json={"entry_type": "meal", "title": "Real personal breakfast", "local_date": "2026-04-01"},
    )
    assert real_entry.status_code == 200

    # Launch sample workspace via signed Wake Hub ticket (1-click flow)
    ticket = sign_sample_launch_ticket(
        launch_key,
        app_key="health",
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

    # Settings hides redundant in-place sample toggle inside Sample Workspace
    settings_payload = client.get("/api/suite/settings").json()
    assert settings_payload["data_actions"]["sample"] is None

    # Rich scenario populates 35-day health entries, vitals, meds, labs, interventions, and pending proposal
    entries = client.get("/api/entries?limit=500").json()["entries"]
    assert len(entries) >= 100
    assert all(e["title"] != "Real personal breakfast" for e in entries)
    assert len(client.get("/api/meds").json()["meds"]) >= 3
    assert len(client.get("/api/labs").json()["labs"]) >= 6
    dash_ivs = client.get("/api/dashboard?days=30").json()["interventions"]
    assert len(dash_ivs) >= 1 and all(iv.get("regimen_id") for iv in dash_ivs)

    # Apply the pre-seeded AI Health Advisor proposal cleanly
    threads = client.get("/api/advisor/threads").json()["threads"]
    assert len(threads) == 1
    thread_detail = client.get(f"/api/advisor/threads/{threads[0]['id']}").json()
    proposals = thread_detail["proposals"]
    assert len(proposals) == 1
    assert proposals[0]["status"] == "pending"
    applied = client.post("/api/advisor/proposals/apply", json={"proposal_id": proposals[0]["id"]})
    assert applied.status_code == 200

    # Push is disabled in sample workspace (routes blocked + domain writes don't dispatch push pings)
    push_cfg = client.get("/api/push/settings").json()
    assert push_cfg["sample_disabled"] is True
    assert (
        client.post(
            "/api/push/subscribe",
            json={"endpoint": "https://push.example/x", "p256dh": "k", "auth": "a"},
        ).status_code
        == 403
    )
    push.marked_done.clear()
    bp_res = client.post(
        "/api/vitals",
        json={"vital_type": "bp", "systolic": 122, "diastolic": 78, "time_of_day": "pm"},
    )
    assert bp_res.status_code == 200
    app.state.push_dispatcher.flush()
    assert push.marked_done == []

    # Role switch member -> admin -> member works cleanly
    sw_admin = client.post("/api/sample-workspace/switch", json={"role": "admin"})
    assert sw_admin.status_code == 200
    assert client.get("/api/bootstrap").json()["user"]["role"] == "admin"
    sw_member = client.post("/api/sample-workspace/switch", json={"role": "member"})
    assert sw_member.status_code == 200
    assert client.get("/api/bootstrap").json()["user"]["role"] == "member"

    # Switch to near_cap -> sample user gets usage, real admin rollup stays clean
    sw_cap = client.post("/api/sample-workspace/switch", json={"scenario": "near_cap"})
    assert sw_cap.status_code == 200
    sample_usage = client.get("/api/suite/settings").json()["usage"]
    assert sample_usage["me"]["cost_usd"] > 0

    # Switch to empty -> blank slate
    sw_empty = client.post("/api/sample-workspace/switch", json={"scenario": "empty"})
    assert sw_empty.status_code == 200
    assert client.get("/api/entries").json()["entries"] == []
    assert client.get("/api/meds").json()["meds"] == []
    assert client.get("/api/labs").json()["labs"] == []

    # Exit -> restores real admin session with real entry untouched and clean admin usage rollup
    ex = client.post("/api/sample-workspace/exit")
    assert ex.status_code == 200
    assert ex.json()["restored"] is True
    real_entries = client.get("/api/entries").json()["entries"]
    assert [e["title"] for e in real_entries] == ["Real personal breakfast"]
    real_usage = client.get("/api/suite/settings").json()["usage"]
    assert real_usage["app"]["cost_usd"] == 0.0
    assert real_usage["app"]["by_user"] == []

    # Existing in-place /api/sample/seed & /api/sample/clear still work for real user
    assert client.post("/api/sample/seed").status_code == 200
    assert len(client.get("/api/entries?limit=500").json()["entries"]) > 50
    assert client.post("/api/sample/clear").status_code == 200
    assert [e["title"] for e in client.get("/api/entries").json()["entries"]] == ["Real personal breakfast"]
