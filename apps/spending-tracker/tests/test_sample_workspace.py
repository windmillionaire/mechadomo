"""End-to-end tests for Spending Tracker virtual +sample workspace and scenarios."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_spending_app
from toolbox_core.sample_workspace import (
    SAMPLE_LAUNCH_KEY_FILENAME,
    clear_sample_caches,
    derive_sample_launch_key,
    sign_sample_launch_ticket,
)


def _make_settings(tmp_path: Path, allowlist_file: Path) -> Settings:
    return Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        spending_origin="http://127.0.0.1:8110",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-spending-1234567890",
        admin_emails=frozenset({"alice@example.com"}),
        member_emails=frozenset({"bob@example.com"}),
        gemini_api_key="",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-high",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email="alice@example.com",
        allowlist_file=allowlist_file,
    )


def test_spending_sample_workspace_launch_scenarios_role_switch_and_isolation(tmp_path: Path) -> None:
    clear_sample_caches()
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / ".wake-hub").write_text("managed\n", encoding="utf-8")
    al_file = al_dir / "spending.json"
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
    launch_key = derive_sample_launch_key("test-spending-sync-token")
    (al_dir / SAMPLE_LAUNCH_KEY_FILENAME).write_text(launch_key + "\n", encoding="utf-8")

    cfg = _make_settings(tmp_path, allowlist_file=al_file)
    app = create_spending_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8110", follow_redirects=False)

    # Create a real account in alice's own workspace first
    assert client.post("/api/auth/dev", json={"email": "alice@example.com"}).status_code == 200
    real_acct = client.post(
        "/api/accounts",
        json={
            "name": "Real Personal Checking",
            "institution": "Chase",
            "account_type": "checking",
            "entity_scope": "personal",
        },
    )
    assert real_acct.status_code in (200, 201)

    # Launch sample workspace via signed Wake Hub ticket (1-click flow)
    ticket = sign_sample_launch_ticket(
        launch_key,
        app_key="spending",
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

    # Rich scenario populates 4 accounts + 6 months of transactions without real account
    accts = client.get("/api/accounts").json()["accounts"]
    assert len(accts) == 4
    assert all(a["name"] != "Real Personal Checking" for a in accts)
    txs = client.get("/api/transactions?limit=500").json()["transactions"]
    assert len(txs) >= 80

    # Apply the pre-seeded AI Advisor rule proposal cleanly
    threads = client.get("/api/advisor/threads").json()["threads"]
    assert len(threads) == 1
    thread_detail = client.get(f"/api/advisor/threads/{threads[0]['id']}").json()
    asst_msgs = [m for m in thread_detail["messages"] if m["role"] == "assistant"]
    assert len(asst_msgs) == 1
    assert asst_msgs[0]["model"] == "gemini-4-neon-medium"
    proposals = thread_detail["proposals"]
    assert len(proposals) == 1
    assert proposals[0]["status"] == "pending"
    applied = client.post("/api/advisor/proposals/apply", json={"proposal_id": proposals[0]["id"]})
    assert applied.status_code == 200
    rules = client.get("/api/rules").json()["rules"]
    assert any(r["pattern"] == "NORTHSTAR LABS" for r in rules)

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
    assert client.get("/api/accounts").json()["accounts"] == []
    assert client.get("/api/transactions").json()["transactions"] == []

    # Exit -> restores real admin session with real account untouched and clean admin usage rollup
    ex = client.post("/api/sample-workspace/exit")
    assert ex.status_code == 200
    assert ex.json()["restored"] is True
    real_accts = client.get("/api/accounts").json()["accounts"]
    assert [a["name"] for a in real_accts] == ["Real Personal Checking"]
    real_usage = client.get("/api/suite/settings").json()["usage"]
    assert real_usage["app"]["cost_usd"] == 0.0
    assert real_usage["app"]["by_user"] == []

    # Existing in-place /api/demo/seed & /api/data/clear still work cleanly on empty workspace
    assert client.post("/api/data/clear", json={"scope": "all"}).status_code == 200
    assert client.post("/api/demo/seed").status_code == 200
    assert len(client.get("/api/accounts").json()["accounts"]) == 4
    assert client.post("/api/data/clear", json={"scope": "sample"}).status_code == 200
    assert client.get("/api/accounts").json()["accounts"] == []
