"""End-to-end tests for Decisions virtual +sample workspace and scenarios."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_decisions_app
from tests.conftest import make_settings
from toolbox_core.sample_workspace import (
    SAMPLE_LAUNCH_KEY_FILENAME,
    clear_sample_caches,
    derive_sample_launch_key,
    sign_sample_launch_ticket,
)


def test_decisions_sample_workspace_launch_scenarios_isolation_and_proposal_apply(tmp_path: Path) -> None:
    clear_sample_caches()
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / ".wake-hub").write_text("managed\n", encoding="utf-8")
    al_file = al_dir / "decisions.json"
    al_file.write_text(
        json.dumps(
            {
                "admins": ["admin@example.com"],
                "members": ["kid@example.com"],
                "limits": {"member_monthly_usd_limit": 10.0},
            }
        ),
        encoding="utf-8",
    )
    launch_key = derive_sample_launch_key("test-sync-token")
    (al_dir / SAMPLE_LAUNCH_KEY_FILENAME).write_text(launch_key + "\n", encoding="utf-8")

    cfg = replace(make_settings(tmp_path), allowlist_file=al_file)
    app = create_decisions_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8170", follow_redirects=False)

    # Create a real decision in admin's own workspace first
    assert client.post("/api/auth/dev", json={"email": "admin@example.com"}).status_code == 200
    real_dec = client.post("/api/decisions", json={"title": "Real personal decision"}).json()["decision"]
    assert real_dec["title"] == "Real personal decision"

    # Launch sample workspace via signed Wake Hub ticket (1-click flow)
    ticket = sign_sample_launch_ticket(
        launch_key,
        app_key="decisions",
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

    # Verify rich workbench seeded decisions, outcomes, and a live pending proposal
    listed = client.get("/api/decisions").json()
    decisions = listed["decisions"]
    assert len(decisions) == 8
    assert all(d["title"] != "Real personal decision" for d in decisions)
    assert all(d["core_question"] == "" for d in decisions)
    assert all(d["template_key"] == "" for d in decisions)
    assert all(
        not d["stress_test"].get("ten_days")
        and not d["stress_test"].get("ten_months")
        and not d["stress_test"].get("ten_years")
        for d in decisions
    )
    assert listed["calibration"]["counts"]["reviewed"] == 3
    assert listed["calibration"]["counts"]["revisit_due"] >= 1

    # Apply the pre-seeded pending proposal card and verify it mutates the sample board cleanly
    threads = client.get("/api/advisor/threads").json()["threads"]
    assert len(threads) == 1
    thread_detail = client.get(f"/api/advisor/threads/{threads[0]['id']}").json()
    proposals = thread_detail["proposals"]
    assert len(proposals) == 1
    assert proposals[0]["action"] == "manage_parked"
    assert proposals[0]["status"] == "pending"
    applied = client.post("/api/advisor/proposals/apply", json={"proposal_id": proposals[0]["id"]})
    assert applied.status_code == 200

    # Switch to near_cap -> sample user gets usage, but real admin app rollup stays clean
    sw_cap = client.post("/api/sample-workspace/switch", json={"scenario": "near_cap"})
    assert sw_cap.status_code == 200
    sample_usage = client.get("/api/usage").json()
    assert sample_usage["me"]["cost_usd"] > 0

    # Switch to empty -> zero decisions
    sw_empty = client.post("/api/sample-workspace/switch", json={"scenario": "empty"})
    assert sw_empty.status_code == 200
    assert client.get("/api/decisions").json()["decisions"] == []

    # Exit -> restores real admin session with real decision untouched and zero sample usage pollution
    ex = client.post("/api/sample-workspace/exit")
    assert ex.status_code == 200
    assert ex.json()["restored"] is True
    real_list = client.get("/api/decisions").json()["decisions"]
    assert [d["title"] for d in real_list] == ["Real personal decision"]
    real_usage = client.get("/api/usage").json()
    assert real_usage["app"]["cost_usd"] == 0.0
    assert real_usage["app"]["by_user"] == []
