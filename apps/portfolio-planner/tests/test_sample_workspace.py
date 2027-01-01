"""End-to-end tests for Portfolio Planner virtual +sample workspace and scenarios."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_portfolio_app
from tests.conftest import make_settings
from toolbox_core.sample_workspace import (
    SAMPLE_LAUNCH_KEY_FILENAME,
    clear_sample_caches,
    derive_sample_launch_key,
    sign_sample_launch_ticket,
)


def test_portfolio_sample_workspace_launch_scenarios_role_switch_and_isolation(tmp_path: Path) -> None:
    clear_sample_caches()
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / ".wake-hub").write_text("managed\n", encoding="utf-8")
    al_file = al_dir / "portfolio.json"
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
    launch_key = derive_sample_launch_key("test-portfolio-sync-token")
    (al_dir / SAMPLE_LAUNCH_KEY_FILENAME).write_text(launch_key + "\n", encoding="utf-8")

    cfg = make_settings(tmp_path, allowlist_file=al_file, origin="http://127.0.0.1:8100")
    app = create_portfolio_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8100", follow_redirects=False)

    # Create a real account in alice's own workspace first
    assert client.post("/api/auth/dev", json={"email": "alice@example.com"}).status_code == 200
    real_acct = client.post(
        "/api/accounts",
        json={
            "name": "Real Personal Brokerage",
            "institution": "Schwab",
            "account_type": "taxable_brokerage",
            "tax_bucket": "taxable",
        },
    )
    assert real_acct.status_code in (200, 201)

    # Launch sample workspace via signed Wake Hub ticket (1-click flow)
    ticket = sign_sample_launch_ticket(
        launch_key,
        app_key="portfolio",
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
    assert boot["is_admin"] is False
    assert boot["sample_workspace"]["scenario"] == "rich"

    # Settings hides redundant in-place sample toggle inside Sample Workspace
    settings_payload = client.get("/api/suite/settings").json()
    assert settings_payload["data_actions"]["sample"] is None

    # Rich scenario populates 3 sample accounts and drifted snapshots without real account
    ov = client.get("/api/portfolio/overview").json()
    assert len(ov["accounts"]) == 3
    assert all(a["name"] != "Real Personal Brokerage" for a in ov["accounts"])
    assert ov["total_value_usd"] > 300_000

    # Apply the pre-seeded AI Portfolio Advisor proposal cleanly
    threads = client.get("/api/advisor/threads").json()["threads"]
    assert len(threads) == 1
    thread_detail = client.get(f"/api/advisor/threads/{threads[0]['id']}").json()
    proposals = thread_detail["proposals"]
    assert len(proposals) == 1
    assert proposals[0]["status"] == "pending"
    applied = client.post("/api/advisor/proposals/apply", json={"proposal_id": proposals[0]["id"]})
    assert applied.status_code == 200
    plans = client.get("/api/rebalance/plans").json()["plans"]
    assert len(plans) >= 1

    # Role switch member -> admin -> member works cleanly
    sw_admin = client.post("/api/sample-workspace/switch", json={"role": "admin"})
    assert sw_admin.status_code == 200
    boot_admin = client.get("/api/bootstrap").json()
    assert boot_admin["user"]["role"] == "admin"
    assert boot_admin["is_admin"] is True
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
    assert client.get("/api/portfolio/overview").json()["accounts"] == []

    # Exit -> restores real admin session with real account untouched and clean admin usage rollup
    ex = client.post("/api/sample-workspace/exit")
    assert ex.status_code == 200
    assert ex.json()["restored"] is True
    real_accts = client.get("/api/portfolio/overview").json()["accounts"]
    assert [a["name"] for a in real_accts] == ["Real Personal Brokerage"]
    real_usage = client.get("/api/suite/settings").json()["usage"]
    assert real_usage["app"]["cost_usd"] == 0.0
    assert real_usage["app"]["by_user"] == []

    # Existing in-place /api/demo/seed & /api/portfolio/clear still work cleanly on empty workspace
    assert client.post("/api/portfolio/clear", json={"scope": "all"}).status_code == 200
    assert client.post("/api/demo/seed").status_code == 200
    assert len(client.get("/api/portfolio/overview").json()["accounts"]) == 3
    assert client.post("/api/portfolio/clear", json={"scope": "sample"}).status_code == 200
    assert client.get("/api/portfolio/overview").json()["accounts"] == []
