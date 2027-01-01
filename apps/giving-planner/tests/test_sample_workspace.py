"""End-to-end tests for Giving Planner virtual +sample workspace and scenarios."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_giving_app
from tests.conftest import make_settings
from toolbox_core.sample_workspace import (
    SAMPLE_LAUNCH_KEY_FILENAME,
    clear_sample_caches,
    derive_sample_launch_key,
    sign_sample_launch_ticket,
)


def test_giving_sample_workspace_launch_scenarios_role_switch_and_isolation(tmp_path: Path) -> None:
    clear_sample_caches()
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / ".wake-hub").write_text("managed\n", encoding="utf-8")
    al_file = al_dir / "giving.json"
    al_file.write_text(
        json.dumps(
            {
                "admins": ["alice@example.com"],
                "members": ["bob@example.com"],
                "limits": {"member_monthly_usd_limit": 10.0},
            }
        ),
        encoding="utf-8",
    )
    launch_key = derive_sample_launch_key("test-giving-sync-token")
    (al_dir / SAMPLE_LAUNCH_KEY_FILENAME).write_text(launch_key + "\n", encoding="utf-8")

    cfg = make_settings(tmp_path, allowlist_file=al_file)
    app = create_giving_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8150", follow_redirects=False)

    # Create a real organization in alice's own workspace first
    assert client.post("/api/auth/dev", json={"email": "alice@example.com"}).status_code == 200
    real_org = client.post(
        "/api/orgs",
        json={"name": "Real Personal Charity", "ein": "123456789"},
    )
    assert real_org.status_code in (200, 201)

    # Launch sample workspace via signed Wake Hub ticket (1-click flow)
    ticket = sign_sample_launch_ticket(
        launch_key,
        app_key="giving",
        actor_email="alice@example.com",
        actor_name="Alice",
        role="member",
        scenario="rich",
    )
    launch = client.get(f"/api/auth/sample-launch?ticket={ticket}")
    assert launch.status_code == 303
    assert launch.headers["location"] == "/"

    boot = client.get("/api/bootstrap").json()
    assert boot["user"]["email"] == "alice+sample@example.com"
    assert boot["user"]["is_sample_workspace"] is True
    assert boot["user"]["role"] == "member"
    assert boot["sample_workspace"]["scenario"] == "rich"

    # Settings hides redundant in-place sample toggle inside Sample Workspace
    settings_payload = client.get("/api/suite/settings").json()
    assert settings_payload["data_actions"]["sample"] is None

    # Rich scenario populates full DAF portfolio (6 orgs, grants, contributions, slate) without real org
    orgs = client.get("/api/orgs").json()
    assert len(orgs) == 6
    assert all(o["name"] != "Real Personal Charity" for o in orgs)
    ov = client.get("/api/overview").json()
    assert ov["kpis"]["daf_balance_usd"] > 0
    assert len(ov["slates"]) >= 1

    # Apply the pre-seeded AI Giving Advisor proposal cleanly
    threads = client.get("/api/advisor/threads").json()
    assert len(threads) == 1
    thread_detail = client.get(f"/api/advisor/threads/{threads[0]['id']}").json()
    proposals = [
        p
        for msg in thread_detail["messages"]
        for p in (msg.get("proposals") or [])
    ]
    assert len(proposals) == 1
    assert proposals[0]["status"] == "pending"
    applied = client.post("/api/advisor/proposals/apply", json={"proposal_id": proposals[0]["id"]})
    assert applied.status_code == 200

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
    assert client.get("/api/orgs").json() == []
    assert client.get("/api/grants").json() == []

    # Exit -> restores real admin session with real org untouched and clean admin usage rollup
    ex = client.post("/api/sample-workspace/exit")
    assert ex.status_code == 200
    assert ex.json()["restored"] is True
    real_orgs = client.get("/api/orgs").json()
    assert [o["name"] for o in real_orgs] == ["Real Personal Charity"]
    real_usage = client.get("/api/suite/settings").json()["usage"]
    assert real_usage["app"]["cost_usd"] == 0.0
    assert real_usage["app"]["by_user"] == []

    # Existing in-place /api/sample/seed & /api/sample/clear still work on an empty real workspace
    client.delete(f"/api/orgs/{real_orgs[0]['id']}")
    assert client.post("/api/sample/seed").status_code == 200
    assert len(client.get("/api/orgs").json()) == 6
    assert client.post("/api/sample/clear", json={"force": False}).status_code == 200
    assert client.get("/api/orgs").json() == []
