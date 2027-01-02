"""End-to-end tests for Study Studio virtual +sample workspace, scenarios, and isolation."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from conftest import FakeAgentRunner, auth_cookie, make_settings
from fastapi.testclient import TestClient

from app.artifact_server import create_artifact_app
from app.db import Database
from app.main import ADMIN_MODELS, MEMBER_MODELS, create_studio_app
from toolbox_core.sample_workspace import (
    SAMPLE_LAUNCH_KEY_FILENAME,
    clear_sample_caches,
    derive_sample_launch_key,
    sign_sample_launch_ticket,
)


def _setup_allowlist_and_key(tmp_path: Path) -> tuple[Path, str]:
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir(exist_ok=True)
    (al_dir / ".wake-hub").write_text("managed\n", encoding="utf-8")
    al_file = al_dir / "study.json"
    al_file.write_text(
        json.dumps(
            {
                "admins": ["admin@example.com"],
                "members": ["student@example.com"],
                "limits": {
                    "member_monthly_token_limit": 200_000,
                    "member_monthly_usd_limit": 5.0,
                },
            }
        ),
        encoding="utf-8",
    )
    launch_key = derive_sample_launch_key("study-test-sync-token")
    (al_dir / SAMPLE_LAUNCH_KEY_FILENAME).write_text(launch_key + "\n", encoding="utf-8")
    return al_file, launch_key


def test_study_sample_workspace_launch_scenarios_roles_reset_and_isolation(tmp_path: Path) -> None:
    clear_sample_caches()
    al_file, launch_key = _setup_allowlist_and_key(tmp_path)
    cfg = replace(
        make_settings(tmp_path, study_origin="http://127.0.0.1:8080"),
        allowlist_file=al_file,
    )
    app = create_studio_app(cfg, runner=FakeAgentRunner())
    artifact_client = TestClient(create_artifact_app(cfg))
    db = Database(cfg.db_path)

    # Seed a real topic in admin's own workspace first
    real_admin = db.upsert_user(email="admin@example.com", name="Admin", role="admin")
    client = TestClient(app, base_url="http://127.0.0.1:8080", follow_redirects=False)
    for k, v in auth_cookie(cfg, real_admin).items():
        client.cookies.set(k, v)

    real_topic = client.post("/api/topics", json={"title": "Real Personal Thesis"}).json()["topic"]
    assert real_topic["title"] == "Real Personal Thesis"

    # 1. Launch Sample Workspace via signed Wake Hub 1-click ticket
    ticket = sign_sample_launch_ticket(
        launch_key,
        app_key="study",
        actor_email="admin@example.com",
        actor_name="Admin",
        role="member",
        scenario="rich",
    )
    launch = client.get(f"/api/auth/sample-launch?ticket={ticket}")
    assert launch.status_code == 303
    assert launch.headers["location"] == "/"

    # Ticket is single-use
    replay = client.get(f"/api/auth/sample-launch?ticket={ticket}")
    assert replay.status_code == 403

    boot = client.get("/api/bootstrap").json()
    assert boot["user"]["email"] == "admin+sample@example.com"
    assert boot["user"]["is_sample_workspace"] is True
    assert boot["user"]["role"] == "member"
    assert boot["default_level"] == "high_school"
    assert boot["is_admin"] is False
    assert boot["sample_workspace"]["active"] is True
    assert boot["sample_workspace"]["scenario"] == "rich"
    assert [m["id"] for m in boot["available_models"]] == [mid for mid, _ in MEMBER_MODELS]

    # 2. Verify rich scenario topics, turns, pinned turn, practice tests, Error Log, and artifact server
    topics = client.get("/api/topics").json()["topics"]
    assert len(topics) == 3
    titles = [t["title"] for t in topics]
    assert "AP Calculus — Derivatives & Optimization" in titles
    assert "Physics — Projectile Motion & Energy" in titles
    assert "World History — Industrial Revolution Essay" in titles
    assert "Real Personal Thesis" not in titles

    # Strict isolation: sample user cannot fetch real topic by ID
    assert client.get(f"/api/topics/{real_topic['id']}").status_code == 404

    calc_topic = next(t for t in topics if "AP Calculus" in t["title"])
    detail = client.get(f"/api/topics/{calc_topic['id']}").json()
    assert len(detail["turns"]) == 2
    assert any(t["is_pinned"] for t in detail["turns"])
    assert detail["has_user_notes"] is True
    assert detail["mistakes_summary"]["open_count"] >= 1

    slugs = {a["slug"] for a in detail["artifacts"]}
    assert {"practice-test-1", "practice-test-2", "optimization-visualizer"}.issubset(slugs)
    pt1 = next(a for a in detail["artifacts"] if a["slug"] == "practice-test-1")
    assert pt1["kind"] == "practice-test"
    assert pt1["test_meta"]["status"] == "graded"
    assert pt1["test_meta"]["missed_count"] == 2
    pt2 = next(a for a in detail["artifacts"] if a["slug"] == "practice-test-2")
    assert pt2["test_meta"]["status"] == "ready"

    # Dual-port artifact server renders both practice tests & visualizer cleanly and blocks test.json
    art_tok = detail["artifact_token"]
    assert artifact_client.get(f"/p/{art_tok}/artifacts/practice-test-1/index.html").status_code == 200
    assert artifact_client.get(f"/p/{art_tok}/artifacts/practice-test-2/index.html").status_code == 200
    assert artifact_client.get(f"/p/{art_tok}/artifacts/optimization-visualizer/index.html").status_code == 200
    assert artifact_client.get(f"/p/{art_tok}/artifacts/practice-test-1/test.json").status_code == 403

    mistakes = client.get(f"/api/topics/{calc_topic['id']}/mistakes").json()
    assert mistakes["summary"]["open_count"] == 2
    assert any(m["cause"] == "slip" for m in mistakes["mistakes"])

    sample_uid = boot["user"]["id"]
    assert (cfg.users_dir / sample_uid / "topics" / calc_topic["id"] / "artifacts" / "practice-test-1").is_dir()

    # 3. Role toggle: member <-> admin
    sw_admin = client.post("/api/sample-workspace/switch", json={"role": "admin"})
    assert sw_admin.status_code == 200
    boot_admin = client.get("/api/bootstrap").json()
    assert boot_admin["user"]["role"] == "admin"
    assert boot_admin["is_admin"] is True
    assert [m["id"] for m in boot_admin["available_models"]] == [mid for mid, _ in ADMIN_MODELS]
    # Still isolated from real topics even as sample admin
    assert client.get(f"/api/topics/{real_topic['id']}").status_code == 404

    sw_member = client.post("/api/sample-workspace/switch", json={"role": "member"})
    assert sw_member.status_code == 200
    assert client.get("/api/bootstrap").json()["user"]["role"] == "member"

    # 4. Switch to near_cap -> sample user gets ~85% of member cap
    sw_cap = client.post("/api/sample-workspace/switch", json={"scenario": "near_cap"})
    assert sw_cap.status_code == 200
    cap_boot = client.get("/api/bootstrap").json()
    used_tokens = int(cap_boot["usage"]["input_tokens"]) + int(cap_boot["usage"]["output_tokens"])
    assert 150_000 <= used_tokens < 200_000
    assert 3.8 <= float(cap_boot["usage"]["estimated_cost_usd"]) < 5.0
    sample_usage = client.get("/api/usage").json()
    assert sample_usage["me"]["total_tokens"] == used_tokens
    assert sample_usage["me"]["cost_usd"] >= 3.8

    # 5. Reset wipes user edits + re-seeds clean scenario
    extra = client.post("/api/topics", json={"title": "Scratchpad Topic"})
    assert extra.status_code == 200
    assert len(client.get("/api/topics").json()["topics"]) == 4
    reset_res = client.post("/api/sample-workspace/reset", json={"scenario": "rich"})
    assert reset_res.status_code == 200
    reset_topics = client.get("/api/topics").json()["topics"]
    assert len(reset_topics) == 3
    assert all(t["title"] != "Scratchpad Topic" for t in reset_topics)

    # 6. Switch to empty -> zero topics and disk workspace removed
    sw_empty = client.post("/api/sample-workspace/switch", json={"scenario": "empty"})
    assert sw_empty.status_code == 200
    assert client.get("/api/topics").json()["topics"] == []
    assert not (cfg.users_dir / sample_uid).exists()

    # Re-seed near_cap before exiting so we can prove real-admin usage rollup ignores sample rows!
    assert client.post("/api/sample-workspace/switch", json={"scenario": "near_cap"}).status_code == 200

    # 7. Exit -> restores real admin session with real topic untouched and zero sample usage pollution
    ex = client.post("/api/sample-workspace/exit")
    assert ex.status_code == 200
    assert ex.json()["restored"] is True

    real_boot = client.get("/api/bootstrap").json()
    assert real_boot["user"]["email"] == "admin@example.com"
    assert not real_boot["user"].get("is_sample_workspace")
    real_topics = client.get("/api/topics").json()["topics"]
    assert [t["title"] for t in real_topics] == ["Real Personal Thesis"]

    real_usage = client.get("/api/usage").json()
    assert real_usage["app"]["total_tokens"] == 0
    assert real_usage["app"]["cost_usd"] == 0.0
    assert all("+sample@" not in u["email"] and "-sample@" not in u["email"] for u in real_usage["app"]["by_user"])

    csv_export = client.get("/api/usage?format=csv")
    assert csv_export.status_code == 200
    assert "admin+sample@example.com" not in csv_export.text


def test_study_near_cap_bootstrap_exposes_synthetic_limits_when_host_caps_unset(tmp_path: Path) -> None:
    """Finding #22: near_cap /api/bootstrap matches /api/usage synthetic cap when host caps are 0."""
    clear_sample_caches()
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir(exist_ok=True)
    (al_dir / ".wake-hub").write_text("managed\n", encoding="utf-8")
    al_file = al_dir / "study.json"
    # Intentionally omit member limits (0 / unset on host)
    al_file.write_text(
        json.dumps({"admins": ["admin@example.com"], "members": ["student@example.com"]}),
        encoding="utf-8",
    )
    launch_key = derive_sample_launch_key("study-near-cap-no-host-limit")
    (al_dir / SAMPLE_LAUNCH_KEY_FILENAME).write_text(launch_key + "\n", encoding="utf-8")

    cfg = replace(
        make_settings(tmp_path, study_origin="http://127.0.0.1:8080", member_limit=0),
        allowlist_file=al_file,
    )
    app = create_studio_app(cfg, runner=FakeAgentRunner())
    client = TestClient(app, base_url="http://127.0.0.1:8080", follow_redirects=False)

    ticket = sign_sample_launch_ticket(
        launch_key,
        app_key="study",
        actor_email="admin@example.com",
        actor_name="Admin",
        role="member",
        scenario="near_cap",
    )
    assert client.get(f"/api/auth/sample-launch?ticket={ticket}").status_code == 303

    boot = client.get("/api/bootstrap").json()
    usage_api = client.get("/api/usage").json()
    assert boot["sample_workspace"]["scenario"] == "near_cap"
    assert boot["limits"]["member_monthly_usd_limit"] == 5.0
    assert boot["limits"]["member_monthly_token_limit"] == 2_000_000
    assert boot["monthly_limit"] == 2_000_000
    assert 4.0 <= float(boot["usage"]["estimated_cost_usd"]) <= 4.5
    # Matches Settings -> Data & AI (/api/usage) synthetic cap exactly
    assert boot["limits"]["member_monthly_usd_limit"] == usage_api["me"]["usd_limit"]
    assert boot["limits"]["member_monthly_token_limit"] == usage_api["me"]["token_limit"]

    # Rich scenario must NOT fabricate a synthetic cap when host caps are unset
    assert client.post("/api/sample-workspace/switch", json={"scenario": "rich"}).status_code == 200
    rich_boot = client.get("/api/bootstrap").json()
    assert float(rich_boot["limits"]["member_monthly_usd_limit"]) == 0.0
    assert int(rich_boot["limits"]["member_monthly_token_limit"]) == 0
    assert int(rich_boot["monthly_limit"]) == 0

    # Topics Hub payload on rich scenario includes mastery, open mistakes, and pinned counts
    topics = client.get("/api/topics").json()["topics"]
    calc = next(t for t in topics if "AP Calculus" in t["title"])
    assert calc["pinned_count"] == 1
    assert calc["practice_test_count"] == 2
    assert calc["graded_test_count"] == 1
    assert calc["practice_test_avg"] == 80
    assert calc["open_mistakes_count"] == 2

