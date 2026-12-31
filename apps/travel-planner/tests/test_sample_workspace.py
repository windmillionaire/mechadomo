"""End-to-end tests for Travel Planner virtual +sample workspace, scenarios, and strict isolation."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from conftest import FakeRunner, build_settings, sign_in_test_client
from fastapi.testclient import TestClient

from app.db.sample_data import SAMPLE_COTRAVELER_EMAILS
from app.main import create_travel_app
from toolbox_core.sample_workspace import (
    SAMPLE_LAUNCH_KEY_FILENAME,
    clear_sample_caches,
    derive_sample_launch_key,
    is_sample_email,
    sign_sample_launch_ticket,
)


def _setup_allowlist_and_key(tmp_path: Path) -> tuple[Path, str]:
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir(exist_ok=True)
    (al_dir / ".wake-hub").write_text("managed\n", encoding="utf-8")
    al_file = al_dir / "travel.json"
    al_file.write_text(
        json.dumps(
            {
                "admins": ["admin@example.com"],
                "members": ["alice@example.com", "bob@example.com"],
                "limits": {
                    "member_monthly_token_limit": 200_000,
                    "member_monthly_usd_limit": 6.0,
                },
            }
        ),
        encoding="utf-8",
    )
    launch_key = derive_sample_launch_key("travel-test-sync-token")
    (al_dir / SAMPLE_LAUNCH_KEY_FILENAME).write_text(launch_key + "\n", encoding="utf-8")
    return al_file, launch_key


def test_travel_sample_workspace_launch_scenarios_roles_and_strict_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_sample_caches()
    al_file, launch_key = _setup_allowlist_and_key(tmp_path)
    cfg = build_settings(tmp_path, allowlist_path=al_file)
    app = create_travel_app(cfg, runner=FakeRunner())

    # 1. Create a REAL family trip shared with real member Alice first
    real_admin_client = sign_in_test_client(app, cfg, "admin@example.com", "Admin", "admin")
    real_member_client = sign_in_test_client(app, cfg, "alice@example.com", "Alice", "member")
    real_trip = real_admin_client.post(
        "/api/trips",
        json={
            "title": "Real Family Alps Trip",
            "member_emails": ["alice@example.com"],
        },
    ).json()["trip"]
    real_trip_id = real_trip["id"]

    # 2. Launch Sample Workspace via signed Wake Hub 1-click ticket
    sample_client = TestClient(app, base_url="http://127.0.0.1:8090", follow_redirects=False)
    ticket = sign_sample_launch_ticket(
        launch_key,
        app_key="travel",
        actor_email="admin@example.com",
        actor_name="Admin",
        role="member",
        scenario="rich",
    )
    launch = sample_client.get(f"/api/auth/sample-launch?ticket={ticket}")
    assert launch.status_code == 303
    assert launch.headers["location"] == "/"

    boot = sample_client.get("/api/bootstrap").json()
    assert boot["user"]["email"] == "admin+sample@example.com"
    assert boot["user"]["is_sample_workspace"] is True
    assert boot["user"]["role"] == "member"
    assert boot["sample_workspace"]["active"] is True
    assert boot["sample_workspace"]["scenario"] == "rich"

    # 3. Verify rich seeded collaborative trips & strictly synthetic members
    trips = sample_client.get("/api/trips").json()["trips"]
    assert len(trips) == 2
    titles = [t["title"] for t in trips]
    assert "Kyoto & Tokyo Spring Break" in titles
    assert "Coastal Highway Weekend" in titles
    assert "Real Family Alps Trip" not in titles

    japan_trip = next(t for t in trips if "Kyoto & Tokyo" in t["title"])
    japan_id = japan_trip["id"]
    member_emails = {m["email"] for m in japan_trip["members"]}
    assert member_emails == {"admin+sample@example.com", *SAMPLE_COTRAVELER_EMAILS}
    assert all(is_sample_email(em) for em in member_emails)
    assert "admin@example.com" not in member_emails
    assert "alice@example.com" not in member_emails
    assert "bob@example.com" not in member_emails

    detail = sample_client.get(f"/api/trips/{japan_id}").json()
    assert [leg["name"] for leg in detail["legs"]] == ["Kyoto", "Tokyo"]
    assert len(detail["artifacts"]) >= 4
    stays_art = next(a for a in detail["artifacts"] if a["slug"] == "kyoto-stays")
    assert len(stays_art["approvals"]) >= 4
    assert len(stays_art["comments"]) >= 2
    assert len(detail["decisions"]) >= 2
    assert any(d["booking_status"] == "decided" for d in detail["decisions"])
    assert any(d["booking_status"] == "to_book" for d in detail["decisions"])
    assert len(detail["schedule_items"]) >= 7
    assert any(it["approvals"] for it in detail["schedule_items"])
    assert any(it["comments"] for it in detail["schedule_items"])
    assert len(detail["turns"]) == 2
    assert len(detail["pending_plan_updates"]) == 1
    assert (cfg.trips_dir / japan_id / "trip_state.json").is_file()

    # 4. STRICT ISOLATION — Real admin AND real member CANNOT see or access sample trips
    for real_c in (real_admin_client, real_member_client):
        real_trips = real_c.get("/api/trips").json()["trips"]
        assert [t["id"] for t in real_trips] == [real_trip_id]
        assert real_c.get(f"/api/trips/{japan_id}").status_code == 404
        assert real_c.get(f"/api/trips/{japan_id}/plan").status_code == 404
        plan_idx = real_c.get("/api/plan/index").json()["trips"]
        assert [t["id"] for t in plan_idx] == [real_trip_id]
        exported = real_c.get("/api/export?format=json").json()["trips"]
        assert [t["trip"]["id"] for t in exported] == [real_trip_id]

    # STRICT ISOLATION — Sample user (member) CANNOT see or access real trip
    assert sample_client.get(f"/api/trips/{real_trip_id}").status_code == 404
    assert sample_client.get(f"/api/trips/{real_trip_id}/plan").status_code == 404

    # 5. Role toggle: member -> admin, verify admin capabilities AND continued strict isolation!
    assert sample_client.post("/api/sample-workspace/switch", json={"role": "admin"}).status_code == 200
    boot_admin = sample_client.get("/api/bootstrap").json()
    assert boot_admin["user"]["role"] == "admin"

    # Even as sample ADMIN, real trips MUST remain invisible and inaccessible
    admin_sample_trips = sample_client.get("/api/trips").json()["trips"]
    assert all(t["id"] != real_trip_id for t in admin_sample_trips)
    assert sample_client.get(f"/api/trips/{real_trip_id}").status_code == 404
    assert sample_client.get(f"/api/trips/{real_trip_id}/plan").status_code == 404

    # Sample admin /api/allowlist NEVER leaks real household emails
    allow_entries = sample_client.get("/api/allowlist").json()["entries"]
    allow_emails = {e["email"] for e in allow_entries}
    assert allow_emails == {"admin+sample@example.com", *SAMPLE_COTRAVELER_EMAILS}
    assert "alice@example.com" not in allow_emails
    assert "bob@example.com" not in allow_emails

    # Sample admin creating a trip cannot sneak a real user into trip_members
    created = sample_client.post(
        "/api/trips",
        json={
            "title": "Sample Admin Extra Trip",
            "member_emails": ["alice@example.com", "maya+sample@example.local"],
        },
    )
    assert created.status_code == 200
    created_trip = created.json()["trip"]
    created_members = {m["email"] for m in created_trip["members"]}
    assert "alice@example.com" not in created_members
    assert "maya+sample@example.local" in created_members
    assert "admin+sample@example.com" in created_members
    # Real admin still cannot see this newly created sample trip
    assert real_admin_client.get(f"/api/trips/{created_trip['id']}").status_code == 404

    # Sample admin can approve the pre-seeded pending plan update from Maya
    pending_id = detail["pending_plan_updates"][0]["id"]
    approve = sample_client.post(f"/api/trips/{japan_id}/pending-updates/{pending_id}/approve")
    assert approve.status_code == 200
    assert approve.json()["applied"]["schedule_items_applied"] == 1
    assert approve.json()["pending_plan_updates"] == []

    # 6. SSE events stream keeps sample user connected (trusts verified sample role, not cfg.role_for_email)
    orig_subscribe = app.state.event_hub.subscribe
    orig_can_access = app.state.db.user_can_access_trip
    seen_checks: list[tuple[str, str]] = []

    def _subscribe_with_ping(tid: str) -> asyncio.Queue[tuple[str, dict[str, Any]]]:
        q = orig_subscribe(tid)
        q.put_nowait(("ping_sample", {"ok": True}))
        return q

    def _check_access_twice(tid: str, *, email: str, role: str) -> bool:
        allowed = orig_can_access(tid, email=email, role=role)
        seen_checks.append((email, role))
        # Allow require_trip (1st) and first periodic _still_has_access (2nd) so ping_sample is delivered,
        # then terminate cleanly on the 3rd check so TestClient finishes immediately.
        return allowed if len(seen_checks) <= 2 else False

    monkeypatch.setattr(app.state.event_hub, "subscribe", _subscribe_with_ping)
    monkeypatch.setattr(app.state.db, "user_can_access_trip", _check_access_twice)
    sse_resp = sample_client.get(f"/api/trips/{japan_id}/events")
    assert sse_resp.status_code == 200
    assert "event: connected" in sse_resp.text
    assert "event: ping_sample" in sse_resp.text
    assert seen_checks[:2] == [
        ("admin+sample@example.com", "admin"),
        ("admin+sample@example.com", "admin"),
    ]
    monkeypatch.undo()

    # 7. Switch to near_cap -> sample user gets ~85% of cap, real admin usage stays clean
    assert sample_client.post("/api/sample-workspace/switch", json={"role": "member", "scenario": "near_cap"}).status_code == 200
    cap_boot = sample_client.get("/api/bootstrap").json()
    used_tokens = int(cap_boot["usage"]["input_tokens"]) + int(cap_boot["usage"]["output_tokens"])
    assert 150_000 <= used_tokens < 200_000
    assert 4.5 <= float(cap_boot["usage"]["estimated_cost_usd"]) < 6.0

    # Real admin's app-wide usage excludes sample user and synthetic co-travelers
    real_usage = real_admin_client.get("/api/usage").json()
    assert real_usage["app"]["total_tokens"] == 0
    assert real_usage["app"]["cost_usd"] == 0.0
    assert all(not is_sample_email(u["email"]) for u in real_usage["app"]["by_user"])

    # 8. Reset clears extra trips and re-seeds cleanly
    reset_res = sample_client.post("/api/sample-workspace/reset", json={"scenario": "rich"})
    assert reset_res.status_code == 200
    after_reset = sample_client.get("/api/trips").json()["trips"]
    assert len(after_reset) == 2
    assert all(t["title"] != "Sample Admin Extra Trip" for t in after_reset)
    assert not (cfg.trips_dir / created_trip["id"]).exists()

    # 9. Switch to empty -> zero sample trips, disk dirs deleted, real trip untouched
    old_sample_ids = [t["id"] for t in after_reset]
    assert sample_client.post("/api/sample-workspace/switch", json={"scenario": "empty"}).status_code == 200
    assert sample_client.get("/api/trips").json()["trips"] == []
    for tid in old_sample_ids:
        assert not (cfg.trips_dir / tid).exists()

    # 10. Exit -> restores real admin session with real trip untouched
    ex = sample_client.post("/api/sample-workspace/exit")
    assert ex.status_code == 200
    assert ex.json()["restored"] is True
    restored_boot = sample_client.get("/api/bootstrap").json()
    assert restored_boot["user"]["email"] == "admin@example.com"
    assert not restored_boot["user"].get("is_sample_workspace")
    assert [t["id"] for t in sample_client.get("/api/trips").json()["trips"]] == [real_trip_id]
