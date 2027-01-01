"""End-to-end tests for Picks virtual +sample workspace, scenarios, and isolation guards."""

from __future__ import annotations

import json
from pathlib import Path

from conftest import make_settings
from fastapi.testclient import TestClient
from toolbox_core.sample_workspace import (
    SAMPLE_LAUNCH_KEY_FILENAME,
    clear_sample_caches,
    derive_sample_launch_key,
    sign_sample_launch_ticket,
)

from app.main import create_app


def test_picks_sample_workspace_launch_scenarios_proposal_shares_sync_and_isolation(tmp_path: Path) -> None:
    clear_sample_caches()
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / ".wake-hub").write_text("managed\n", encoding="utf-8")
    al_file = al_dir / "picks.json"
    al_file.write_text(
        json.dumps(
            {
                "admins": ["admin@example.com"],
                "members": ["reader@example.com"],
                "limits": {"member_monthly_usd_limit": 10.0},
            }
        ),
        encoding="utf-8",
    )
    launch_key = derive_sample_launch_key("test-picks-sync-token")
    (al_dir / SAMPLE_LAUNCH_KEY_FILENAME).write_text(launch_key + "\n", encoding="utf-8")

    cfg = make_settings(
        tmp_path,
        allowlist_file=al_file,
        dev_bypass_email="admin@example.com",
    )
    app = create_app(settings=cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8200", follow_redirects=False)

    # 1. Seed a real item in admin's own library first
    assert client.post("/api/auth/dev", json={"email": "admin@example.com"}).status_code == 200
    real_resp = client.post(
        "/api/library",
        json={
            "medium": "book",
            "title": "Real Private Book",
            "creator": "Private Author",
            "status": "want",
        },
    )
    assert real_resp.status_code == 200

    # 2. Launch sample workspace via signed Wake Hub ticket (1-click flow)
    ticket = sign_sample_launch_ticket(
        launch_key,
        app_key="picks",
        actor_email="admin@example.com",
        actor_name="Admin",
        role="member",
        scenario="rich",
    )
    launch = client.get(f"/api/auth/sample-launch?ticket={ticket}")
    assert launch.status_code == 303
    assert launch.headers["location"] == "/"

    # Replay of single-use ticket is rejected
    replay = client.get(f"/api/auth/sample-launch?ticket={ticket}")
    assert replay.status_code == 403

    boot = client.get("/api/bootstrap").json()
    assert boot["user"]["email"] == "admin+sample@example.com"
    assert boot["user"]["is_sample_workspace"] is True
    assert boot["user"]["role"] == "member"
    assert boot["sample_workspace"]["active"] is True
    assert boot["sample_workspace"]["scenario"] == "rich"

    # 3. Verify rich scenario data: books + movies across all statuses, nightstand in_progress, 2 taste trails
    books_resp = client.get("/api/library?medium=book").json()
    movies_resp = client.get("/api/library?medium=movie").json()
    books = books_resp["items"]
    movies = movies_resp["items"]
    assert len(books) == 6
    assert len(movies) == 6
    assert all(it["title"] != "Real Private Book" for it in books)
    assert {it["status"] for it in books} == {"consumed", "want", "passed"}
    assert {it["status"] for it in movies} == {"consumed", "want", "passed"}
    assert any(it["in_progress"] for it in books if it["status"] == "want")
    assert any(it["in_progress"] for it in movies if it["status"] == "want")
    assert any(it["rating"] == "Great" and it["notes"] for it in books if it["status"] == "consumed")
    assert any(it["pass_reason"] for it in books if it["status"] == "passed")

    trails = client.get("/api/trails").json()["trails"]
    assert len(trails) == 2
    assert {t["medium"] for t in trails} == {"book", "movie"}
    for t in trails:
        detail = client.get(f"/api/trails/{t['id']}").json()["trail"]
        assert len(detail["steps"]) == 2
        assert len(detail["steps"][0]["picks"]) == 4

    # 4. Pre-seeded AI Curator thread with live pending proposal -> Apply works!
    threads = client.get("/api/advisor/threads").json()["threads"]
    assert len(threads) == 1
    thread_detail = client.get(f"/api/advisor/threads/{threads[0]['id']}").json()
    proposals = [
        p
        for msg in thread_detail["messages"]
        for p in (msg.get("proposals") or [])
    ]
    assert len(proposals) == 1
    assert proposals[0]["status"] == "pending"
    assert proposals[0]["action"] == "save_want"
    applied = client.post("/api/advisor/proposals/apply", json={"proposal_id": proposals[0]["id"]})
    assert applied.status_code == 200
    updated_books = client.get("/api/library?medium=book").json()["items"]
    assert any(it["title"] == "The Gone World" for it in updated_books)

    # 5. Share & external sync isolation guards in sample workspace
    sample_book_id = books[0]["id"]
    share_settings = client.get("/api/shares/settings").json()
    assert share_settings["sample_disabled"] is True
    item_share = client.get(f"/api/shares/item/book/{sample_book_id}").json()
    assert item_share["sample_disabled"] is True
    assert client.post("/api/shares", json={"item_type": "book", "item_id": sample_book_id}).status_code == 403

    sync_status = client.get("/api/sync/status").json()["sync"]
    assert sync_status["sample_disabled"] is True
    assert client.post("/api/sync/flush").status_code == 403
    assert client.post("/api/sync/pull", json={"full": False}).status_code == 403

    # 6. Role toggle (member -> admin -> member)
    sw_admin = client.post("/api/sample-workspace/switch", json={"role": "admin"})
    assert sw_admin.status_code == 200
    assert sw_admin.json()["user"]["role"] == "admin"
    assert client.get("/api/bootstrap").json()["user"]["role"] == "admin"

    # 7. Switch to near_cap -> sample usage recorded, switch to empty -> blank library
    sw_cap = client.post("/api/sample-workspace/switch", json={"role": "member", "scenario": "near_cap"})
    assert sw_cap.status_code == 200
    sample_usage = client.get("/api/usage").json()
    assert sample_usage["me"]["cost_usd"] > 0

    # Create a dummy workspace file under data/users and confirm reset cleans it
    ws_dir = cfg.user_workspace_dir("admin+sample@example.com")
    marker = ws_dir / "ephemeral.txt"
    marker.write_text("temp", encoding="utf-8")
    assert marker.is_file()

    rst = client.post("/api/sample-workspace/reset", json={"scenario": "rich"})
    assert rst.status_code == 200
    assert not marker.exists()
    assert len(client.get("/api/library?medium=book").json()["items"]) == 6

    sw_empty = client.post("/api/sample-workspace/switch", json={"scenario": "empty"})
    assert sw_empty.status_code == 200
    assert client.get("/api/library?medium=book").json()["items"] == []
    assert client.get("/api/library?medium=movie").json()["items"] == []
    assert client.get("/api/trails").json()["trails"] == []

    # 8. Re-seed near_cap so usage exists right before exit, then exit -> real admin stays clean!
    assert client.post("/api/sample-workspace/switch", json={"scenario": "near_cap"}).status_code == 200
    ex = client.post("/api/sample-workspace/exit")
    assert ex.status_code == 200
    assert ex.json()["restored"] is True

    real_boot = client.get("/api/bootstrap").json()
    assert real_boot["user"]["email"] == "admin@example.com"
    assert not real_boot["user"].get("is_sample_workspace")

    real_books = client.get("/api/library?medium=book").json()["items"]
    assert [b["title"] for b in real_books] == ["Real Private Book"]

    # Real-admin app-wide usage rollup excludes +sample user completely
    real_usage = client.get("/api/usage").json()
    assert real_usage["app"]["cost_usd"] == 0.0
    assert real_usage["app"]["total_tokens"] == 0
    assert real_usage["app"]["by_user"] == []
