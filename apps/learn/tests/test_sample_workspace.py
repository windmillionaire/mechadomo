"""End-to-end tests for Learn virtual +sample workspace, scenarios, and share isolation."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from conftest import attach_fake_memory, make_settings
from fastapi.testclient import TestClient

from app.main import create_learn_app
from toolbox_core.sample_workspace import (
    SAMPLE_LAUNCH_KEY_FILENAME,
    clear_sample_caches,
    derive_sample_launch_key,
    sign_sample_launch_ticket,
)


def test_learn_sample_workspace_launch_scenarios_share_guard_and_isolation(tmp_path: Path) -> None:
    clear_sample_caches()
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir(parents=True, exist_ok=True)
    (al_dir / ".wake-hub").write_text("managed\n", encoding="utf-8")
    al_file = al_dir / "learn.json"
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
    launch_key = derive_sample_launch_key("test-sync-token")
    (al_dir / SAMPLE_LAUNCH_KEY_FILENAME).write_text(launch_key + "\n", encoding="utf-8")

    cfg = replace(make_settings(tmp_path), allowlist_file=al_file)
    app = create_learn_app(cfg)
    fake_mem = attach_fake_memory(app)
    client = TestClient(app, base_url="http://127.0.0.1:8190", follow_redirects=False)

    # Seed a real personal lesson + real household share in admin's own workspace
    assert client.post("/api/auth/dev").status_code == 200
    real_lsn = client.post(
        "/api/lessons",
        json={"topic": "Real Personal Architecture Study", "domain_key": "architecture"},
    ).json()["lesson"]
    real_share = client.post(
        f"/api/lessons/{real_lsn['id']}/share",
        json={"recipient_emails": ["member@example.com"], "note": "Check this out"},
    ).json()["share"]
    assert real_share["id"]

    # Launch sample workspace via signed Wake Hub ticket (1-click flow)
    ticket = sign_sample_launch_ticket(
        launch_key,
        app_key="learn",
        actor_email="admin@example.com",
        actor_name="Admin",
        role="member",
        scenario="rich",
    )
    launch = client.get(f"/api/auth/sample-launch?ticket={ticket}")
    assert launch.status_code == 303
    assert launch.headers["location"] == "/"
    assert client.get(f"/api/auth/sample-launch?ticket={ticket}").status_code == 403

    boot = client.get("/api/bootstrap").json()
    assert boot["user"]["email"] == "admin+sample@example.com"
    assert boot["user"]["is_sample_workspace"] is True
    assert boot["user"]["role"] == "member"
    assert boot["sample_workspace"]["active"] is True
    assert boot["sample_workspace"]["scenario"] == "rich"
    sample_uid = boot["user"]["id"]

    # Verify rich Atlas across 3 domains, branched lessons, quiz, artifact & shelf
    atlas = client.get("/api/atlas").json()
    assert atlas["stats"]["total_lessons"] == 4
    assert atlas["stats"]["completed_lessons"] == 2
    assert atlas["stats"]["domains_explored"] == 3
    assert atlas["stats"]["total_cards"] == 0
    assert atlas["stats"]["shelf_saved"] == 2
    assert atlas["stats"]["shelf_done"] == 2
    assert all(lsn["title"] != "Real Personal Architecture Study" for lsn in atlas["lessons"])

    jwst_lsn = next(lsn for lsn in atlas["lessons"] if "James Webb" in lsn["title"])
    assert jwst_lsn["depth_level"] == 1
    assert jwst_lsn["artifact_count"] == 1
    assert jwst_lsn["artifacts"][0]["slug"] == "l2-orbit-explorer"
    assert jwst_lsn["artifact_token"]
    bundle_arts = client.get(f"/api/lessons/{jwst_lsn['id']}").json()["lesson"]["artifacts"]
    assert len(bundle_arts) == 1
    assert bundle_arts[0]["slug"] == "l2-orbit-explorer"

    # Share isolation guards: sample user cannot list real allowlisted recipients, share, or open real shares
    assert client.get("/api/share/recipients").json()["recipients"] == []
    assert client.get("/api/shares/inbox").json()["shares"] == []
    share_attempt = client.post(
        f"/api/lessons/{jwst_lsn['id']}/share",
        json={"recipient_emails": ["member@example.com"], "note": "Should be blocked"},
    )
    assert share_attempt.status_code == 403
    open_real = client.post(f"/api/shares/{real_share['id']}/open")
    assert open_real.status_code == 403

    # Verify pre-seeded AI Guide thread with live pending proposal -> Apply works!
    threads = client.get("/api/advisor/threads").json()["threads"]
    assert len(threads) == 1
    detail = client.get(f"/api/advisor/threads/{threads[0]['id']}").json()
    asst = next(m for m in detail["messages"] if m["role"] == "assistant")
    assert len(asst["proposals"]) == 1
    prop = asst["proposals"][0]
    assert prop["status"] == "pending"

    applied = client.post("/api/advisor/proposals/apply", json={"proposal_id": prop["id"]})
    assert applied.status_code == 200
    assert client.get("/api/atlas").json()["stats"]["total_cards"] == 1
    # Sample card is isolated to admin+sample@example.com in Memory (never real admin@example.com)
    assert len(fake_mem.list_source_cards("admin+sample@example.com", source_app="learn")) == 1
    assert fake_mem.list_source_cards("admin@example.com", source_app="learn") == []

    # Role toggle (member -> admin -> member)
    assert client.post("/api/sample-workspace/switch", json={"role": "admin"}).status_code == 200
    assert client.get("/api/bootstrap").json()["user"]["role"] == "admin"
    assert client.post("/api/sample-workspace/switch", json={"role": "member"}).status_code == 200
    assert client.get("/api/bootstrap").json()["user"]["role"] == "member"

    # Reset wipes sample artifacts/mutations and cleanly re-seeds rich scenario
    scratch = cfg.users_dir / sample_uid / "ephemeral.txt"
    scratch.parent.mkdir(parents=True, exist_ok=True)
    scratch.write_text("temp", encoding="utf-8")
    assert client.post("/api/sample-workspace/reset", json={"scenario": "rich"}).status_code == 200
    assert not scratch.exists()
    assert client.get("/api/atlas").json()["stats"]["total_lessons"] == 4

    # Switch to near_cap -> sample user gets synthetic usage near member cap
    assert client.post("/api/sample-workspace/switch", json={"scenario": "near_cap"}).status_code == 200
    sample_usage = client.get("/api/usage").json()
    assert sample_usage["me"]["cost_usd"] > 0
    assert sample_usage["me"]["total_tokens"] > 0

    # Switch to empty -> clean blank workspace
    assert client.post("/api/sample-workspace/switch", json={"scenario": "empty"}).status_code == 200
    empty_atlas = client.get("/api/atlas").json()
    assert empty_atlas["stats"]["total_lessons"] == 0
    assert empty_atlas["shelf"] == []
    assert not (cfg.users_dir / sample_uid).exists()

    # Exit -> restores real admin session with personal lesson untouched & zero sample usage pollution
    ex = client.post("/api/sample-workspace/exit")
    assert ex.status_code == 200
    assert ex.json()["restored"] is True
    real_boot = client.get("/api/bootstrap").json()
    assert real_boot["user"]["email"] == "admin@example.com"
    assert real_boot["user"]["role"] == "admin"
    real_atlas = client.get("/api/atlas").json()
    assert [lsn["title"] for lsn in real_atlas["lessons"]] == ["Real Personal Architecture Study"]
    real_usage = client.get("/api/usage").json()
    assert real_usage["app"]["cost_usd"] == 0.0
    assert real_usage["app"]["by_user"] == []
