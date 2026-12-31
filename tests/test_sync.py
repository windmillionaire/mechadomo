from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from host.allowlist_sync import sync_allowlists
from toolbox_core.config import AllowlistPolicyCache, get_suite_apps_for_user


class _MockHubState:
    def __init__(self) -> None:
        self.token = "secret-sync-token"
        self.etag = '"etag-v1"'
        self.payload: dict[str, Any] = {
            "version": 1,
            "updated_at": "2026-12-23T14:00:00Z",
            "apps": {
                "study": {"admins": ["admin@example.com"], "members": ["kid@example.com"]},
                "notes": {"name": "  My   Notes ", "admins": ["admin@example.com"], "members": []},
            },
        }
        self.status_override: int | None = None
        self.requests_seen: list[dict[str, str]] = []


def _start_mock_server(state: _MockHubState) -> tuple[HTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            state.requests_seen.append(
                {
                    "path": self.path,
                    "auth": self.headers.get("Authorization") or "",
                    "if_none_match": self.headers.get("If-None-Match") or "",
                }
            )
            if state.status_override is not None:
                self.send_response(state.status_override)
                self.end_headers()
                return
            if self.headers.get("Authorization") != f"Bearer {state.token}":
                self.send_response(401)
                self.end_headers()
                return
            if self.headers.get("If-None-Match") == state.etag:
                self.send_response(304)
                self.send_header("ETag", state.etag)
                self.end_headers()
                return
            body = json.dumps(state.payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("ETag", state.etag)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


def test_sync_writes_caches_etag_updates_only_changed_and_prunes(tmp_path: Path) -> None:
    state = _MockHubState()
    server, url = _start_mock_server(state)
    out_dir = tmp_path / "allowlists"
    try:
        # 1. Initial sync writes both files
        res1 = sync_allowlists(hub_url=url, sync_token=state.token, output_dir=out_dir)
        assert res1["status"] == "updated"
        assert set(res1["written"]) == {"study", "notes"}
        study_file = out_dir / "study.json"
        notes_file = out_dir / "notes.json"
        assert json.loads(study_file.read_text(encoding="utf-8")) == {
            "admins": ["admin@example.com"],
            "members": ["kid@example.com"],
            "updated_at": "2026-12-23T14:00:00Z",
        }
        assert json.loads(notes_file.read_text(encoding="utf-8"))["name"] == "My Notes"
        assert (study_file.stat().st_mode & 0o777) == 0o600
        study_mtime = study_file.stat().st_mtime_ns

        # 2. Second sync gets 304 and does not touch files
        res2 = sync_allowlists(hub_url=url, sync_token=state.token, output_dir=out_dir)
        assert res2 == {"status": "unchanged", "written": [], "pruned": []}
        assert state.requests_seen[-1]["if_none_match"] == '"etag-v1"'
        assert study_file.stat().st_mtime_ns == study_mtime

        # 3. Update removes notes and adds a member to study
        time.sleep(0.02)
        state.etag = '"etag-v2"'
        state.payload = {
            "version": 1,
            "updated_at": "2026-12-23T14:05:00Z",
            "apps": {
                "study": {
                    "admins": ["admin@example.com"],
                    "members": ["kid@example.com", "kid2@example.com"],
                },
            },
        }
        res3 = sync_allowlists(hub_url=url, sync_token=state.token, output_dir=out_dir)
        assert res3 == {"status": "updated", "written": ["study"], "pruned": ["notes"]}
        assert not notes_file.exists()
        assert json.loads(study_file.read_text(encoding="utf-8"))["members"] == [
            "kid2@example.com",
            "kid@example.com",
        ]

        # 4. Upstream error leaves existing files intact
        state.status_override = 500
        with pytest.raises(RuntimeError, match="HTTP 500"):
            sync_allowlists(hub_url=url, sync_token=state.token, output_dir=out_dir)
        assert study_file.is_file()
    finally:
        server.shutdown()
        server.server_close()


def test_sync_preserves_limits_and_model_defaults(tmp_path: Path) -> None:
    state = _MockHubState()
    state.payload = {
        "version": 1,
        "updated_at": "2026-12-23T16:40:00Z",
        "apps": {
            "travel": {
                "admins": ["admin@example.com"],
                "members": ["guest@example.com"],
                "limits": {"member_monthly_usd_limit": 8.0, "app_monthly_usd_limit": 25.0},
                "model_defaults": {"member_chat": "gemini-helium-high"},
            },
        },
    }
    server, url = _start_mock_server(state)
    out_dir = tmp_path / "allowlists"
    try:
        res = sync_allowlists(hub_url=url, sync_token=state.token, output_dir=out_dir)
        assert res["status"] == "updated"
        doc = json.loads((out_dir / "travel.json").read_text(encoding="utf-8"))
        assert doc["limits"] == {"member_monthly_usd_limit": 8.0, "app_monthly_usd_limit": 25.0}
        assert doc["model_defaults"] == {"member_chat": "gemini-helium-high"}
    finally:
        server.shutdown()
        server.server_close()


def test_pruned_portal_roles_stay_revoked_after_restart(tmp_path: Path) -> None:
    state = _MockHubState()
    server, url = _start_mock_server(state)
    directory = tmp_path / "allowlists"
    user = "kid@example.com"
    policy_path = directory / "study.json"
    cache = AllowlistPolicyCache(policy_path, fallback_members=[user])

    def sync() -> None:
        sync_allowlists(hub_url=url, sync_token=state.token, output_dir=directory)

    try:
        sync()
        assert cache.role_for_email(user) == "member"
        state.etag = '"revoked"'
        state.payload["apps"]["study"]["members"] = []
        sync()
        assert cache.role_for_email(user) is None
        state.etag = '"pruned"'
        state.payload["apps"] = {}
        sync()
        assert not policy_path.exists()
        assert cache.role_for_email(user) is None
        (directory / ".etag").unlink()
        restarted = AllowlistPolicyCache(policy_path, fallback_admins=[user])
        assert restarted.role_for_email(user) is None
        assert AllowlistPolicyCache(tmp_path / "local.json", fallback_members=[user]).role_for_email(user) == "member"
        app = tmp_path / "apps" / "study-studio"
        app.mkdir(parents=True)
        (app / ".env").write_text(f"MEMBER_EMAILS={user}\n")
        assert get_suite_apps_for_user(user, "study", allowlist_dir=directory, root_dir=tmp_path) == []
        state.payload["apps"]["study"] = {"admins": [user]}
        sync()
        assert restarted.role_for_email(user) == "admin"
    finally:
        server.shutdown()
        server.server_close()


def test_overlay_restore_preserves_authoritative_policy_and_etag(tmp_path: Path) -> None:
    from suite.backup import _restore_toolbox_overlay
    from suite.catalog import load_catalog

    directory = tmp_path / "allowlists"
    directory.mkdir()
    root = tmp_path / "toolbox"
    (root / ".setup").mkdir(parents=True)
    (root / "catalog.json").write_bytes((Path(__file__).resolve().parents[1] / "catalog.json").read_bytes())
    (root / ".setup" / "answers.json").write_text(json.dumps({"allowlist_dir": str(directory)}))
    backup = tmp_path / "backup"
    source = backup / "toolbox-git-overlay" / "local-allowlists"
    source.mkdir(parents=True)
    user = "revoked@example.com"
    (source / "study.json").write_text(json.dumps({"members": [user]}))
    (source / "removed.json").write_text(json.dumps({"members": [user]}))
    (directory / ".etag").write_text('"current"')
    (directory / "study.json").write_text(json.dumps({"admins": [], "members": []}))

    result = _restore_toolbox_overlay(root, backup, ts_slug="test", catalog=load_catalog(root))
    assert result["allowlists_skipped"] == "managed_by_wake_portal"
    assert not result["allowlists"]
    assert (directory / ".etag").read_text() == '"current"'
    assert not (directory / "removed.json").exists()
    assert AllowlistPolicyCache(directory / "study.json", fallback_members=[user]).role_for_email(user) is None


@pytest.mark.parametrize("marker", [".wake-hub", ".etag"])
def test_portal_overlay_never_imports_old_roles_on_a_fresh_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, marker: str
) -> None:
    from suite.backup import run_backup, run_restore

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    source, fresh = tmp_path / "source", tmp_path / "fresh"
    directory = tmp_path / "custom-sync"
    directory.mkdir()
    (directory / marker).write_text("managed\n")
    (directory / "study.json").write_text(json.dumps({"members": ["revoked@example.com"]}))
    for root in (source, fresh):
        (root / "apps/study-studio").mkdir(parents=True)
        (root / "catalog.json").write_bytes((Path(__file__).resolve().parents[1] / "catalog.json").read_bytes())
    (source / "apps/study-studio/.env").write_text(f"ALLOWLIST_FILE={directory / 'study.json'}\n")
    backup = tmp_path / "backup"
    run_backup(source, backend="local", target=str(backup), apps=["study"])
    (directory / marker).unlink()
    destination = tmp_path / "fresh-policies/study.json"
    (fresh / "apps/study-studio/.env").write_text(f"ALLOWLIST_FILE={destination}\n")

    result = run_restore(fresh, source=str(backup), restore_overlay=True, manage_systemd=False)
    assert result["ok"]
    assert result["restored_overlay"]["allowlists_skipped"] == "managed_by_wake_portal"
    assert not destination.exists()


def test_sync_writes_sample_launch_key_and_super_admins_and_backup_excludes_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import urllib.request

    from host.allowlist_sync import (
        SAMPLE_LAUNCH_KEY_FILENAME,
        SUPER_ADMINS_FILENAME,
        derive_sample_launch_key,
        sync_allowlists,
    )
    from suite.backup import run_backup
    from toolbox_core.sample_workspace import derive_sample_launch_key as core_derive

    class _FakeResp:
        def __init__(self, status: int, body: bytes, etag: str = '"e1"') -> None:
            self.status = status
            self._body = body
            self.headers = {"ETag": etag}

        def read(self) -> bytes:
            return self._body

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    payload = {
        "updated_at": "2026-12-31T00:00:00Z",
        "super_admins": ["Super@Example.com"],
        "apps": {
            "decisions": {"admins": ["admin@example.com"], "members": ["kid@example.com"]},
        },
    }
    calls = {"n": 0}

    def _fake_urlopen(req: Any, timeout: float = 10.0) -> _FakeResp:
        calls["n"] += 1
        if calls["n"] == 1:
            return _FakeResp(200, json.dumps(payload).encode("utf-8"), etag='"e1"')
        return _FakeResp(304, b"", etag='"e1"')

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)

    out_dir = tmp_path / "allowlists"
    res1 = sync_allowlists(
        hub_url="https://wake.example.com",
        sync_token="sync-secret-xyz",
        output_dir=out_dir,
    )
    assert res1["status"] == "updated"

    key_file = out_dir / SAMPLE_LAUNCH_KEY_FILENAME
    super_file = out_dir / SUPER_ADMINS_FILENAME
    assert key_file.is_file()
    assert super_file.is_file()
    expected_key = derive_sample_launch_key("sync-secret-xyz")
    assert expected_key == core_derive("sync-secret-xyz")
    assert key_file.read_text(encoding="utf-8").strip() == expected_key
    assert json.loads(super_file.read_text(encoding="utf-8"))["super_admins"] == ["super@example.com"]

    # Deleting .sample-launch.key and syncing a 304 still recreates the derived key
    key_file.unlink()
    res2 = sync_allowlists(
        hub_url="https://wake.example.com",
        sync_token="sync-secret-xyz",
        output_dir=out_dir,
    )
    assert res2["status"] == "unchanged"
    assert key_file.read_text(encoding="utf-8").strip() == expected_key

    # Backup overlay MUST NEVER copy .sample-launch.key or .super-admins.json
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    repo = tmp_path / "repo"
    (repo / "apps/decisions").mkdir(parents=True)
    (repo / "catalog.json").write_bytes((Path(__file__).resolve().parents[1] / "catalog.json").read_bytes())
    (repo / "apps/decisions/.env").write_text(f"ALLOWLIST_FILE={out_dir / 'decisions.json'}\n")
    backup_dir = tmp_path / "backup"
    run_backup(repo, backend="local", target=str(backup_dir), apps=["decisions"])

    copied_files = [p.name for p in backup_dir.rglob("*") if p.is_file()]
    assert SAMPLE_LAUNCH_KEY_FILENAME not in copied_files
    assert SUPER_ADMINS_FILENAME not in copied_files

