"""End-to-end tests for Radar virtual +sample workspace, scenarios, and isolation guards."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
from toolbox_core.sample_workspace import (
    SAMPLE_LAUNCH_KEY_FILENAME,
    clear_sample_caches,
    derive_sample_launch_key,
    sign_sample_launch_ticket,
)

from app.config import Settings
from app.main import create_app


def _make_settings(tmp_path: Path, **overrides: object) -> Settings:
    cfg: dict[str, object] = {
        "app_key": "radar",
        "app_name": "Radar",
        "tagline": "Test Radar workspace",
        "origin": "http://127.0.0.1:8210",
        "port": 8210,
        "app_secret_key": "a" * 64,
        "google_oauth_client_id": "test-client.apps.googleusercontent.com",
        "admin_emails": frozenset({"admin@example.com"}),
        "member_emails": frozenset({"member@example.com"}),
        "allowlist_file": None,
        "wake_origin": "",
        "base_domain": "",
        "dev_bypass_email": "admin@example.com",
        "data_dir": tmp_path / "data",
        "db_path": tmp_path / "data" / "radar.db",
        "activity_file": tmp_path / "data" / ".last-active",
        "gemini_api_key": "",
        "google_places_api_key": "",
        "internal_context_token": "bridge-secret-token-for-tests",
    }
    cfg.update(overrides)
    return Settings(**cfg)  # type: ignore[arg-type]


def test_radar_sample_workspace_launch_scenarios_proposal_guards_and_isolation(tmp_path: Path) -> None:
    clear_sample_caches()
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / ".wake-hub").write_text("managed\n", encoding="utf-8")
    al_file = al_dir / "radar.json"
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
    launch_key = derive_sample_launch_key("test-radar-sync-token")
    (al_dir / SAMPLE_LAUNCH_KEY_FILENAME).write_text(launch_key + "\n", encoding="utf-8")

    cfg = _make_settings(tmp_path, allowlist_file=al_file)
    app = create_app(settings=cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8210", follow_redirects=False)

    # 1. Seed a real place in admin's personal Radar workspace first
    assert client.post("/api/auth/dev", json={"email": "admin@example.com"}).status_code == 200
    real_place = client.post(
        "/api/places",
        json={
            "name": "Real Private Spot",
            "category": "Restaurant",
            "city": "Chicago",
            "status": "want",
        },
    )
    assert real_place.status_code == 200

    # 2. Launch sample workspace via signed Wake Hub ticket (1-click flow)
    ticket = sign_sample_launch_ticket(
        launch_key,
        app_key="radar",
        actor_email="admin@example.com",
        actor_name="Admin",
        role="member",
        scenario="rich",
    )
    launch = client.get(f"/api/auth/sample-launch?ticket={ticket}")
    assert launch.status_code == 303
    assert launch.headers["location"] == "/"

    # Replay of single-use ticket is rejected
    assert client.get(f"/api/auth/sample-launch?ticket={ticket}").status_code == 403

    boot = client.get("/api/bootstrap").json()
    assert boot["user"]["email"] == "admin+sample@example.com"
    assert boot["user"]["is_sample_workspace"] is True
    assert boot["user"]["role"] == "member"
    assert boot["sample_workspace"]["active"] is True
    assert boot["sample_workspace"]["scenario"] == "rich"

    # 3. Verify rich scenario: places across categories/statuses/coords, source hit rates, relative events
    places = client.get("/api/places?status=all").json()["places"]
    assert len(places) == 12
    assert all(p["name"] != "Real Private Spot" for p in places)
    assert {p["status"] for p in places} == {"want", "visited", "passed"}
    assert all(p["lat"] is not None and p["lng"] is not None for p in places)
    assert any(p["rating"] == "Great" and p["last_visited_at"] and p["notes"] for p in places if p["status"] == "visited")
    assert any(p["pass_reason"] for p in places if p["status"] == "passed")

    taste = client.get("/api/taste").json()
    assert len(taste["source_hit_rates"]) >= 4
    assert any(row["hit_rate_pct"] is not None for row in taste["source_hit_rates"])

    events = client.get("/api/events?window=all").json()["events"]
    assert len(events) == 7
    now_dash = client.get("/api/now").json()
    assert len(now_dash["coming_up"]) >= 4
    assert len(now_dash["closing_soon"]) >= 1
    assert len(now_dash["ticket_deadlines"]) >= 1
    assert len(now_dash["needs_wrapup"]) >= 1

    # 4. Pre-seeded AI Scout thread with live pending proposal -> Apply works!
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
    assert proposals[0]["action"] == "save_place"
    applied = client.post("/api/advisor/proposals/apply", json={"proposal_id": proposals[0]["id"]})
    assert applied.status_code == 200
    updated_places = client.get("/api/places?status=all").json()["places"]
    assert any(p["name"] == "Jinju Patisserie" for p in updated_places)

    # 5. Share, Push, and Internal Bridge isolation guards
    sample_place_id = places[0]["id"]
    assert client.get("/api/shares/settings").json()["sample_disabled"] is True
    assert client.get(f"/api/shares/item/place/{sample_place_id}").json()["sample_disabled"] is True
    assert client.post("/api/shares", json={"item_type": "place", "item_id": sample_place_id}).status_code == 403

    assert client.get("/api/push/settings").json()["sample_disabled"] is True
    assert (
        client.post(
            "/api/push/subscribe",
            json={"endpoint": "https://push.example/x", "p256dh": "k", "auth": "a"},
        ).status_code
        == 403
    )

    bridge_resp = client.get(
        "/internal/context",
        params={"email": "admin+sample@example.com"},
        headers={"X-Internal-Context-Token": cfg.internal_context_token},
    )
    assert bridge_resp.status_code == 200
    assert bridge_resp.json()["found"] is False

    # 6. Role toggle (member -> admin)
    sw_admin = client.post("/api/sample-workspace/switch", json={"role": "admin"})
    assert sw_admin.status_code == 200
    assert sw_admin.json()["user"]["role"] == "admin"

    # 7. Switch to near_cap -> sample usage recorded; reset cleans workspace files; empty clears data
    ws_dir = cfg.user_workspace_dir("admin+sample@example.com")
    marker = ws_dir / "ephemeral.txt"
    marker.write_text("temp", encoding="utf-8")

    rst = client.post("/api/sample-workspace/reset", json={"scenario": "rich"})
    assert rst.status_code == 200
    assert not marker.exists()
    assert len(client.get("/api/places?status=all").json()["places"]) == 12

    sw_empty = client.post("/api/sample-workspace/switch", json={"scenario": "empty"})
    assert sw_empty.status_code == 200
    assert client.get("/api/places?status=all").json()["places"] == []
    assert client.get("/api/events?window=all").json()["events"] == []

    sw_cap = client.post("/api/sample-workspace/switch", json={"role": "member", "scenario": "near_cap"})
    assert sw_cap.status_code == 200
    assert client.get("/api/usage").json()["me"]["cost_usd"] > 0

    # 8. Exit restores real admin session with original place intact and zero sample usage pollution
    ex = client.post("/api/sample-workspace/exit")
    assert ex.status_code == 200
    assert ex.json()["restored"] is True

    real_boot = client.get("/api/bootstrap").json()
    assert real_boot["user"]["email"] == "admin@example.com"
    assert not real_boot["user"].get("is_sample_workspace")

    real_places = client.get("/api/places?status=all").json()["places"]
    assert [p["name"] for p in real_places] == ["Real Private Spot"]

    real_usage = client.get("/api/usage").json()
    assert real_usage["app"]["cost_usd"] == 0.0
    assert real_usage["app"]["total_tokens"] == 0
    assert real_usage["app"]["by_user"] == []
