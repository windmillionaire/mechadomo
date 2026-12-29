from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from host.allowlist_sync import flush_feedback_outbox
from portal.auth import AuthError
from portal.config import Settings
from portal.feedback_store import INTERNAL_ADMIN_NOTES_MAX_LEN, FeedbackStore
from portal.main import create_app
from portal.store import AppConfigStore
from suite.feedback import (
    append_feedback_instructions,
    create_turn_feedback_dir,
    ingest_turn_feedback,
    list_feedback,
    resolve_configured_allowlist_dir,
    resolve_feedback,
    resolve_outbox_dir,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
CSRF_HEADERS = {"X-Requested-With": "WakeHub"}


class _FakeVM:
    def get_status(self) -> str:
        return "TERMINATED"

    def start(self) -> str:
        return "STAGING"


def _fake_verifier(credential: str, _client_id: str) -> dict[str, str]:
    if credential.startswith("valid:"):
        email = credential.split(":", 1)[1]
        return {"email": email, "name": email.split("@")[0], "picture": ""}
    raise AuthError("Invalid token")


def _make_portal_client(tmp_path: Path) -> tuple[TestClient, FeedbackStore]:
    cfg_store = AppConfigStore(local_path=tmp_path / "apps.json", cache_ttl_sec=0.0)
    cfg_store.save(
        updated_by="super@example.com",
        apps={
            "spending": {
                "name": "Spending Tracker",
                "description": "CSV ledger",
                "url": "https://spending.example.com",
                "admins": ["super@example.com"],
                "members": ["family@example.com"],
            },
            "tax": {
                "name": "Tax Checkup",
                "description": "1040 workbench",
                "url": "https://tax.example.com",
                "admins": ["super@example.com"],
                "members": [],
            },
        },
    )
    fb_store = FeedbackStore(local_path=tmp_path / "feedback.json", cache_ttl_sec=0.0)
    settings = Settings(
        public_origin="http://127.0.0.1:8080",
        hub_title="Test Hub",
        google_oauth_client_id="client-id.apps.googleusercontent.com",
        app_secret_key="b" * 64,
        super_admin_emails=frozenset({"super@example.com"}),
        sync_token="sync-secret-123",
        gcs_bucket="",
        gcs_object="apps.json",
        local_config_file=tmp_path / "apps.json",
        local_feedback_file=tmp_path / "feedback.json",
        vm_project="p",
        vm_zone="us-central1-a",
        vm_instance="vm",
    )
    app = create_app(
        settings=settings,
        store=cfg_store,
        feedback_store=fb_store,
        vm=_FakeVM(),
        google_verifier=_fake_verifier,
    )
    return TestClient(app), fb_store


def test_sandbox_cli_writes_jsonl_and_validates(tmp_path: Path) -> None:
    cli = REPO_ROOT / "docker" / "toolbox-feedback"
    events_file = tmp_path / "events.jsonl"
    env = {**os.environ, "TOOLBOX_FEEDBACK_FILE": str(events_file)}

    res = subprocess.run(
        [
            sys.executable,
            str(cli),
            "--category",
            "missing_tool",
            "--severity",
            "high",
            "--trigger",
            "user_request",
            "--title",
            "Bulk transfer pairing",
            "--detail",
            "User wanted to mark multiple card payments as transfers at once.",
            "--user-context",
            "User was reconciling monthly statements and wished for a bulk action.",
            "--suggestion",
            "Add bulk_mark_transfers proposal type.",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert json.loads(res.stdout)["ok"] is True

    # Also test --json-stdin
    stdin_payload = json.dumps(
        {
            "category": "feature_idea",
            "title": "CSV preset memory",
            "detail": "Remember last selected account during CSV import.",
        }
    )
    res2 = subprocess.run(
        [sys.executable, str(cli), "--json-stdin"],
        input=stdin_payload,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res2.returncode == 0, res2.stderr

    lines = [json.loads(line) for line in events_file.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2
    assert lines[0]["trigger"] == "user_request"
    assert "reconciling" in lines[0]["user_context"]
    assert lines[1]["trigger"] == "agent_observation"

    # Bad category exits non-zero
    bad = subprocess.run(
        [sys.executable, str(cli), "--category", "bogus", "--title", "abc", "--detail", "abcdef"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad.returncode != 0


def test_host_ingest_scrubs_pii_caps_turns_and_cleans_up(tmp_path: Path) -> None:
    allowlist_file = tmp_path / "wake-hub" / "allowlists" / "spending.json"
    allowlist_file.parent.mkdir(parents=True)
    outbox = resolve_outbox_dir(allowlist_file=allowlist_file)
    assert outbox == tmp_path / "wake-hub" / "feedback-outbox"

    fb_dir = create_turn_feedback_dir()
    events = [
        {
            "category": "bug_or_parser",
            "severity": "high",
            "trigger": "user_request",
            "title": "Parser skipped row for test@example.com",
            "detail": "Failed on SSN 123-45-6789 and account 987654321012.",
            "user_context": "Importing statement with EIN 12-3456789.",
            "suggested_fix": "Handle multiline descriptions.",
        },
        {
            "category": "feature_idea",
            "title": "Second item",
            "detail": "Valid second item detail.",
        },
        {
            "category": "feature_idea",
            "title": "Third item dropped by cap",
            "detail": "Should be capped when max_per_turn=2.",
        },
    ]
    (fb_dir / "events.jsonl").write_text(
        "\n".join(json.dumps(e) for e in events) + "\nnot-json\n",
        encoding="utf-8",
    )

    written = ingest_turn_feedback(
        fb_dir,
        app_key="spending",
        allowlist_file=allowlist_file,
        release="spending@abc1234",
        model="gemini-4-neon-high",
        user_role="admin",
        max_per_turn=2,
    )
    assert written == 2
    assert not fb_dir.exists()

    spooled = sorted(outbox.glob("*.json"))
    assert len(spooled) == 2
    records = [(p, json.loads(p.read_text(encoding="utf-8"))) for p in spooled]
    for p, _rec in records:
        assert (p.stat().st_mode & 0o777) == 0o600
    by_category = {rec["category"]: rec for _p, rec in records}
    assert set(by_category) == {"bug_or_parser", "feature_idea"}
    first = by_category["bug_or_parser"]
    assert "[REDACTED-EMAIL]" in first["title"]
    assert "[REDACTED-SSN]" in first["detail"]
    assert "[REDACTED-NUM]" in first["detail"]
    assert "[REDACTED-EIN]" in first["user_context"]
    assert first["app_key"] == "spending"
    assert first["meta"]["release"] == "spending@abc1234"
    assert by_category["feature_idea"]["title"] == "Second item"

    p1 = append_feedback_instructions("Base prompt", app_key="spending", is_followup=False)
    assert "toolbox-feedback" in p1 and "user_request" in p1
    p2 = append_feedback_instructions("Followup", app_key="spending", is_followup=True)
    assert len(p2) < len(p1) and "toolbox-feedback" in p2


def test_portal_feedback_ingest_dedupe_merge_and_admin_triage(tmp_path: Path) -> None:
    client, _store = _make_portal_client(tmp_path)

    # /feedback HTML served without leaking data
    page = client.get("/feedback")
    assert page.status_code == 200
    assert page.headers["Cache-Control"] == "no-store"

    # Unauthenticated internal ingest blocked
    assert client.post("/internal/feedback", json={"events": []}).status_code == 401
    assert client.get("/internal/feedback").status_code == 401

    auth_h = {"Authorization": "Bearer sync-secret-123"}
    ev1 = {
        "event_id": "ev_first_0001",
        "app_key": "spending",
        "category": "missing_tool",
        "severity": "low",
        "trigger": "agent_observation",
        "title": "Bulk transfer pairing",
        "detail": "Proposal schema only supports one transfer edit at a time.",
        "created_at": "2026-12-25T09:00:00Z",
        "meta": {"model": "gemini-4-neon-high", "release": "spending@111", "user_role": "admin"},
    }
    r1 = client.post("/internal/feedback", json={"events": [ev1]}, headers=auth_h)
    assert r1.status_code == 200
    assert r1.json() == {"ok": True, "accepted": 1, "merged": 0, "deduped": 0, "rejected": 0}

    # Exact retry with same event_id is idempotently deduped
    r_dup = client.post("/internal/feedback", json={"events": [ev1]}, headers=auth_h)
    assert r_dup.json()["deduped"] == 1
    assert r_dup.json()["accepted"] == 0

    # Same fingerprint with new event_id merges, bumps occurrences, upgrades severity & trigger
    ev2 = {
        **ev1,
        "event_id": "ev_second_0002",
        "severity": "high",
        "trigger": "user_request",
        "user_context": "User asked to pair 14 credit card payments at once.",
        "suggested_fix": "Add bulk_mark_transfers proposal.",
        "created_at": "2026-12-25T10:00:00Z",
    }
    r2 = client.post("/internal/feedback", json={"events": [ev2]}, headers=auth_h)
    assert r2.json()["merged"] == 1

    # Non-super-admin cannot see feedback counts or admin feedback endpoints
    fam = TestClient(client.app)
    fam_login = fam.post(
        "/api/auth/google",
        json={"credential": "valid:family@example.com"},
        headers={"X-Requested-With": "WakeHub"},
    )
    assert fam_login.status_code == 200
    assert "feedback_counts" not in fam_login.json()
    assert fam.get("/api/admin/feedback").status_code == 403

    # Super-admin sees feedback counts and full merged item
    sup_login = client.post(
        "/api/auth/google",
        json={"credential": "valid:super@example.com"},
        headers={"X-Requested-With": "WakeHub"},
    )
    assert sup_login.status_code == 200
    assert sup_login.json()["feedback_counts"]["new"] == 1
    assert sup_login.json()["feedback_counts"]["user_requests_open"] == 1

    listed = client.get("/api/admin/feedback")
    assert listed.status_code == 200
    data = listed.json()
    assert len(data["items"]) == 1
    item = data["items"][0]
    assert item["occurrences"] == 2
    assert item["severity"] == "high"
    assert item["trigger"] == "user_request"
    assert "14 credit card payments" in item["user_context"]
    assert data["app_names"]["spending"] == "Spending Tracker"

    # Patch status + admin_notes (requires CSRF)
    assert (
        client.patch(f"/api/admin/feedback/{item['id']}", json={"status": "planned"}).status_code
        == 403
    )
    patched = client.patch(
        f"/api/admin/feedback/{item['id']}",
        json={"status": "planned", "admin_notes": "Ship in next weekend sprint."},
        headers=CSRF_HEADERS,
    )
    assert patched.status_code == 200
    assert patched.json()["item"]["status"] == "planned"
    assert patched.json()["item"]["admin_notes"] == "Ship in next weekend sprint."
    assert patched.json()["counts"]["new"] == 0
    assert patched.json()["counts"]["open"] == 1

    # Internal list endpoint supports filtering for CLI
    internal_open = client.get("/internal/feedback?status=open&app_key=spending", headers=auth_h)
    assert internal_open.status_code == 200
    assert len(internal_open.json()["items"]) == 1

    # Bulk update to done
    bulk = client.post(
        "/api/admin/feedback/bulk",
        json={"ids": [item["id"]], "status": "done"},
        headers=CSRF_HEADERS,
    )
    assert bulk.status_code == 200
    assert bulk.json()["updated"] == 1
    assert bulk.json()["counts"]["open"] == 0

    # Delete item
    deleted = client.delete(f"/api/admin/feedback/{item['id']}", headers=CSRF_HEADERS)
    assert deleted.status_code == 200
    assert deleted.json()["counts"]["total"] == 0

    # Reserved 'feedback' app key rejected on /api/admin/config
    bad_app = client.put(
        "/api/admin/config",
        json={"apps": {"feedback": {"name": "Bad", "url": "https://fb.example.com"}}},
        headers=CSRF_HEADERS,
    )
    assert bad_app.status_code == 400


def test_flush_feedback_outbox_posts_deletes_and_quarantines(tmp_path: Path) -> None:
    received: list[dict[str, Any]] = []
    status_code = {"code": 200}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            if self.headers.get("Authorization") != "Bearer tok-xyz":
                self.send_response(401)
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if status_code["code"] != 200:
                self.send_response(status_code["code"])
                self.end_headers()
                return
            received.extend(body.get("events") or [])
            resp = json.dumps(
                {"ok": True, "accepted": len(body.get("events") or []), "merged": 0, "deduped": 0, "rejected": 0}
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    outbox = tmp_path / "feedback-outbox"
    outbox.mkdir()
    try:
        (outbox / "01-good.json").write_text(
            json.dumps({"event_id": "ev_a", "app_key": "tax", "category": "feature_idea", "title": "Idea", "detail": "Detail text"}),
            encoding="utf-8",
        )
        (outbox / "02-corrupt.json").write_text("{broken json", encoding="utf-8")

        # 404 from older portal preserves valid files and quarantines corrupt ones
        status_code["code"] = 404
        res404 = flush_feedback_outbox(
            hub_url=f"http://127.0.0.1:{port}",
            sync_token="tok-xyz",
            outbox_dir=outbox,
        )
        assert res404["sent"] == 0
        assert res404["quarantined"] == 1
        assert (outbox / "01-good.json").is_file()
        assert (outbox / ".corrupt" / "02-corrupt.json").is_file()

        # 200 flushes and removes valid files
        status_code["code"] = 200
        res200 = flush_feedback_outbox(
            hub_url=f"http://127.0.0.1:{port}",
            sync_token="tok-xyz",
            outbox_dir=outbox,
        )
        assert res200["sent"] == 1
        assert res200["accepted"] == 1
        assert len(received) == 1
        assert not (outbox / "01-good.json").exists()
    finally:
        server.shutdown()
        server.server_close()


def test_portal_static_autofill_hygiene_and_contract() -> None:
    static_dir = REPO_ROOT / "portal" / "static"
    for html_name in ("index.html", "admin.html", "feedback.html"):
        text = (static_dir / html_name).read_text(encoding="utf-8")
        assert "<!-- TOOLBOX_UI_HEAD -->" in text, f"Missing shared UI head placeholder in {html_name}"
        assert 'href="/static/styles.css"' in text, f"Missing unversioned styles.css template link in {html_name}"
        assert "?v=" not in text, f"Manual ?v= cache-bust string left in {html_name}"
        for form_tag in re.findall(r"<form\b[^>]*>", text, re.IGNORECASE):
            assert 'autocomplete="off"' in form_tag, f"Missing autocomplete=off in {html_name}: {form_tag}"
        for inp_tag in re.findall(r"<(?:input|textarea)\b[^>]*>", text, re.IGNORECASE):
            for attr in (
                'autocomplete="off"',
                'data-1p-ignore="true"',
                'data-lpignore="true"',
                'data-bwignore="true"',
                'data-form-type="other"',
            ):
                assert attr in inp_tag, f"Missing {attr} in {html_name}: {inp_tag}"

    for js_name in ("app.js", "admin.js", "feedback.js"):
        js_text = (static_dir / js_name).read_text(encoding="utf-8")
        assert "window.confirm(" not in js_text
        assert "window.prompt(" not in js_text
        assert "window.alert(" not in js_text


def test_internal_patch_feedback_auth_validation_security_and_pii_scrubbing(tmp_path: Path) -> None:
    client, _store = _make_portal_client(tmp_path)
    auth_h = {"Authorization": "Bearer sync-secret-123"}

    # Seed one feedback item via POST /internal/feedback
    ev = {
        "event_id": "ev_patch_001",
        "app_key": "spending",
        "category": "bug_or_parser",
        "severity": "medium",
        "trigger": "user_request",
        "title": "Handle Discover CSV date column",
        "detail": "Discover exports use Trans. Date instead of Date.",
        "created_at": "2026-12-26T10:00:00Z",
    }
    assert client.post("/internal/feedback", json={"events": [ev]}, headers=auth_h).status_code == 200
    items = client.get("/internal/feedback", headers=auth_h).json()["items"]
    assert len(items) == 1
    item_id = items[0]["id"]

    # Missing or invalid SYNC_TOKEN rejected with 401
    assert client.patch(f"/internal/feedback/{item_id}", json={"status": "done"}).status_code == 401
    assert (
        client.patch(
            f"/internal/feedback/{item_id}",
            json={"status": "done"},
            headers={"Authorization": "Bearer wrong-token"},
        ).status_code
        == 401
    )

    # Security invariant: DELETE is NOT available on /internal/feedback and admin endpoints reject SYNC_TOKEN
    assert client.delete(f"/internal/feedback/{item_id}", headers=auth_h).status_code == 405
    assert client.delete(f"/api/admin/feedback/{item_id}", headers=auth_h).status_code == 403
    assert (
        client.delete(
            f"/api/admin/feedback/{item_id}",
            headers={**auth_h, **CSRF_HEADERS},
        ).status_code
        == 401
    )
    assert client.get("/api/admin/config", headers=auth_h).status_code == 401
    assert (
        client.put(
            "/api/admin/config",
            json={"apps": {}},
            headers={**auth_h, **CSRF_HEADERS},
        ).status_code
        == 401
    )

    # Security invariant: disallowed fields (severity, category, title) are rejected
    assert (
        client.patch(
            f"/internal/feedback/{item_id}",
            json={"status": "done", "severity": "high"},
            headers=auth_h,
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"/internal/feedback/{item_id}",
            json={"category": "feature_idea"},
            headers=auth_h,
        ).status_code
        == 422
    )

    # Empty body & invalid status rejected with 400
    assert client.patch(f"/internal/feedback/{item_id}", json={}, headers=auth_h).status_code == 400
    assert (
        client.patch(
            f"/internal/feedback/{item_id}",
            json={"status": "archived-invalid"},
            headers=auth_h,
        ).status_code
        == 400
    )

    # Unknown item_id returns 404
    assert (
        client.patch(
            "/internal/feedback/fb_does_not_exist",
            json={"status": "done"},
            headers=auth_h,
        ).status_code
        == 404
    )

    # Valid PATCH scrubs PII in admin_notes and caps length at <= INTERNAL_ADMIN_NOTES_MAX_LEN (1000)
    raw_notes = (
        "Fixed for user@example.com with SSN 123-45-6789 and acct 123456789012. " + ("x" * 1500)
    )
    resp = client.patch(
        f"/internal/feedback/{item_id}",
        json={"status": "done", "admin_notes": raw_notes},
        headers=auth_h,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["item"]["status"] == "done"
    assert body["item"]["severity"] == "medium"  # untouched
    notes = body["item"]["admin_notes"]
    assert "[REDACTED-EMAIL]" in notes
    assert "[REDACTED-SSN]" in notes
    assert "[REDACTED-NUM]" in notes
    assert "user@example.com" not in notes
    assert "123-45-6789" not in notes
    assert len(notes) <= INTERNAL_ADMIN_NOTES_MAX_LEN
    assert body["counts"]["open"] == 0
    assert body["counts"]["by_status"]["done"] == 1


def test_local_feedback_store_allowlist_resolution_ingest_dedupe_filter_and_resolve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.delenv("WAKE_HUB_URL", raising=False)
    monkeypatch.delenv("SYNC_TOKEN", raising=False)
    monkeypatch.delenv("ALLOWLIST_DIR", raising=False)
    monkeypatch.delenv("FEEDBACK_OUTBOX_DIR", raising=False)
    monkeypatch.delenv("FEEDBACK_STORE_FILE", raising=False)

    root = tmp_path / "toolbox"
    (root / ".setup").mkdir(parents=True)
    custom_al_dir = tmp_path / "custom-toolbox-state" / "allowlists"
    custom_al_dir.mkdir(parents=True)
    (root / ".setup" / "answers.json").write_text(
        json.dumps({"wake_mode": "none", "allowlist_dir": str(custom_al_dir)}),
        encoding="utf-8",
    )

    # Configured allowlist_dir resolved from answers.json (not hardcoded /var/lib/wake-hub)
    assert resolve_configured_allowlist_dir(root) == custom_al_dir
    outbox = resolve_outbox_dir(root_dir=root)
    assert outbox == tmp_path / "custom-toolbox-state" / "feedback-outbox"
    outbox.mkdir(parents=True)

    # Spool events: 2 events with same fingerprint (should merge), 1 duplicate event_id, 1 distinct app event, 1 corrupt file
    ev1 = {
        "event_id": "ev_local_001",
        "app_key": "spending",
        "category": "missing_tool",
        "severity": "low",
        "trigger": "agent_observation",
        "title": "Bulk category edit",
        "detail": "Need bulk category assignment tool.",
        "created_at": "2026-12-26T08:00:00Z",
    }
    ev1_dup = dict(ev1)
    ev2_merge = {
        "event_id": "ev_local_002",
        "app_key": "spending",
        "category": "missing_tool",
        "severity": "high",
        "trigger": "user_request",
        "title": "Bulk category edit!",
        "detail": "User asked to recategorize 20 rows at once.",
        "user_context": "Monthly review",
        "suggested_fix": "Add bulk_update_category proposal.",
        "created_at": "2026-12-26T09:00:00Z",
    }
    ev3_other = {
        "event_id": "ev_local_003",
        "app_key": "tax",
        "category": "feature_idea",
        "severity": "medium",
        "trigger": "agent_observation",
        "title": "State credit comparison",
        "detail": "Compare CA vs NY state tax credits side by side.",
        "created_at": "2026-12-26T10:00:00Z",
    }
    (outbox / "01.json").write_text(json.dumps(ev1), encoding="utf-8")
    (outbox / "02.json").write_text(json.dumps(ev1_dup), encoding="utf-8")
    (outbox / "03.json").write_text(json.dumps(ev2_merge), encoding="utf-8")
    (outbox / "04.json").write_text(json.dumps(ev3_other), encoding="utf-8")
    (outbox / "05-corrupt.json").write_text("{not valid json", encoding="utf-8")

    listed = list_feedback(root, status="open")
    assert listed["ok"] is True
    assert listed["source"] == "local"
    assert listed["ingested"] == {"accepted": 2, "merged": 1, "deduped": 1, "rejected": 0, "quarantined": 1}
    assert (outbox / ".corrupt" / "05-corrupt.json").is_file()
    assert len(listed["items"]) == 2
    assert listed["counts"]["open"] == 2
    assert listed["counts"]["user_requests_open"] == 1

    # Filter by app, category, trigger
    sp_only = list_feedback(root, app_key="spending", category="missing_tool", trigger="user_request")
    assert len(sp_only["items"]) == 1
    sp_item = sp_only["items"][0]
    assert sp_item["occurrences"] == 2
    assert sp_item["severity"] == "high"
    assert sp_item["trigger"] == "user_request"
    assert sp_item["suggested_fix"] == "Add bulk_update_category proposal."

    # Resolve item locally with PII in notes -> scrubbed and status updated to done
    resolved = resolve_feedback(
        root,
        sp_item["id"],
        status="done",
        notes="Shipped fix requested by test@example.com (SSN 123-45-6789).",
    )
    assert resolved["ok"] is True
    assert resolved["source"] == "local"
    assert resolved["item"]["status"] == "done"
    assert "[REDACTED-EMAIL]" in resolved["item"]["admin_notes"]
    assert "[REDACTED-SSN]" in resolved["item"]["admin_notes"]
    assert resolved["counts"]["open"] == 1
    assert resolved["counts"]["by_status"]["done"] == 1

    # Filtering by status=open now returns only the tax item; status=done returns the spending item
    assert [it["app_key"] for it in list_feedback(root, status="open")["items"]] == ["tax"]
    assert [it["app_key"] for it in list_feedback(root, status="done")["items"]] == ["spending"]

    # Invalid status raises ValueError; unknown item_id raises KeyError
    with pytest.raises(ValueError, match="Invalid feedback status"):
        resolve_feedback(root, sp_item["id"], status="invalid-state")
    with pytest.raises(KeyError):
        resolve_feedback(root, "fb_missing_999", status="done")

    # Verify fallback to app .env ALLOWLIST_FILE parent when answers.json has no allowlist_dir
    (root / ".setup" / "answers.json").write_text(json.dumps({"wake_mode": "none"}), encoding="utf-8")
    env_al_dir = tmp_path / "env-al"
    env_al_dir.mkdir()
    (root / "apps" / "spending-tracker").mkdir(parents=True)
    (root / "apps" / "spending-tracker" / ".env").write_text(
        f"ALLOWLIST_FILE={env_al_dir / 'spending.json'}\n",
        encoding="utf-8",
    )
    assert resolve_configured_allowlist_dir(root) == env_al_dir

    # And fallback to ~/.config/toolbox/allowlists when neither answers.json nor .env sets it
    (root / "apps" / "spending-tracker" / ".env").unlink()
    assert resolve_configured_allowlist_dir(root) == fake_home / ".config" / "toolbox" / "allowlists"


def test_resolve_and_list_feedback_remote_wake_hub_mode(tmp_path: Path) -> None:
    received_patches: list[tuple[str, dict[str, Any]]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.headers.get("Authorization") != "Bearer tok-remote":
                self.send_response(401)
                self.end_headers()
                return
            payload = {
                "items": [
                    {
                        "id": "fb_remote_1",
                        "app_key": "portfolio",
                        "category": "feature_idea",
                        "severity": "medium",
                        "trigger": "user_request",
                        "status": "new",
                        "title": "Bond ladder view",
                        "detail": "Show maturity dates by year.",
                        "occurrences": 1,
                    }
                ],
                "counts": {"new": 1, "open": 1, "user_requests_open": 1, "total": 1},
            }
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_PATCH(self) -> None:
            if self.headers.get("Authorization") != "Bearer tok-remote":
                self.send_response(401)
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            received_patches.append((self.path, body))
            resp = {
                "ok": True,
                "item": {
                    "id": "fb_remote_1",
                    "status": body.get("status", "done"),
                    "admin_notes": body.get("admin_notes", ""),
                },
                "counts": {"new": 0, "open": 0, "user_requests_open": 0, "total": 1},
            }
            raw = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        hub_url = f"http://127.0.0.1:{port}"
        outbox = tmp_path / "outbox"
        outbox.mkdir()

        listed = list_feedback(
            tmp_path,
            hub_url=hub_url,
            sync_token="tok-remote",
            outbox_dir=outbox,
        )
        assert listed["ok"] is True
        assert listed["source"] == "wake_hub"
        assert len(listed["items"]) == 1
        assert listed["items"][0]["id"] == "fb_remote_1"

        resolved = resolve_feedback(
            tmp_path,
            "fb_remote_1",
            status="done",
            notes="Implemented for dev@example.com in PR #42",
            hub_url=hub_url,
            sync_token="tok-remote",
        )
        assert resolved["ok"] is True
        assert resolved["source"] == "wake_hub"
        assert resolved["item"]["status"] == "done"
        assert len(received_patches) == 1
        path, sent_body = received_patches[0]
        assert path == "/internal/feedback/fb_remote_1"
        assert sent_body["status"] == "done"
        assert "[REDACTED-EMAIL]" in sent_body["admin_notes"]
        assert "dev@example.com" not in sent_body["admin_notes"]

        # Calling resolve_feedback without notes sends only status (does not clobber existing admin_notes)
        resolve_feedback(
            tmp_path,
            "fb_remote_1",
            status="planned",
            hub_url=hub_url,
            sync_token="tok-remote",
        )
        assert len(received_patches) == 2
        assert received_patches[1][1] == {"status": "planned"}
    finally:
        server.shutdown()
        server.server_close()


def test_ingest_turn_feedback_rejects_symlinks_and_caps_oversized_files(tmp_path: Path) -> None:
    outbox = tmp_path / "outbox"
    outbox.mkdir()

    # Symlink to an external file must be rejected via O_NOFOLLOW / is_symlink().
    secret_file = tmp_path / "host_secret.jsonl"
    secret_file.write_text(
        json.dumps(
            {
                "category": "bug_or_parser",
                "severity": "high",
                "trigger": "agent_observation",
                "title": "Leaked host file",
                "detail": "Should never be ingested",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    fb_dir = tmp_path / "fb-symlink"
    fb_dir.mkdir()
    (fb_dir / "events.jsonl").symlink_to(secret_file)
    assert ingest_turn_feedback(fb_dir, app_key="spending", outbox_dir=outbox) == 0
    assert list(outbox.glob("*.json")) == []

    # Oversized events file is capped cleanly without OOM or crash.
    fb_big = tmp_path / "fb-big"
    fb_big.mkdir()
    valid_line = (
        json.dumps(
            {
                "category": "missing_tool",
                "severity": "low",
                "trigger": "agent_observation",
                "title": "First valid line",
                "detail": "Still parsed safely.",
            }
        )
        + "\n"
    )
    (fb_big / "events.jsonl").write_text(valid_line + ("x" * (200 * 1024)), encoding="utf-8")
    assert ingest_turn_feedback(fb_big, app_key="spending", outbox_dir=outbox) == 1


def test_partial_feedback_rejection_quarantines_only_rejected_event(tmp_path: Path, monkeypatch: Any) -> None:
    import io

    client, _ = _make_portal_client(tmp_path)
    outbox = tmp_path / "outbox"
    outbox.mkdir()
    accepted = {"app_key": "study", "category": "missing_tool", "title": "File issue", "detail": "Testing"}
    rejected = {**accepted, "detail": ""}
    (outbox / "first.json").write_text(json.dumps(accepted))
    (outbox / "second.json").write_text(json.dumps(rejected))

    def send(req: Any, **kwargs: Any) -> io.BytesIO:
        response = client.post(
            "/internal/feedback", json=json.loads(req.data), headers={"Authorization": req.get_header("Authorization")}
        )
        assert response.status_code == 200
        return io.BytesIO(response.content)

    monkeypatch.setattr("host.allowlist_sync.urllib.request.urlopen", send)
    counts = flush_feedback_outbox(hub_url="https://example.com", sync_token="sync-secret-123", outbox_dir=outbox)
    assert counts["accepted"] == counts["rejected"] == counts["quarantined"] == 1
    assert not list(outbox.glob("*.json"))
    quarantine = outbox / ".rejected"
    assert not (quarantine / "first.json").exists()
    assert json.loads((quarantine / "second.json").read_text()) == rejected
    assert "detail" in (quarantine / "second.json.reason.txt").read_text()
