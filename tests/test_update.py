"""Unit tests for `suite/update.py` (`./setup.sh update`)."""

from __future__ import annotations

import contextlib
import json
import shutil
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

import pytest

from suite.update import _compute_docker_tree_hash, run_update

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_update_fixture(tmp_path: Path, *, with_core_pkg: bool = False) -> Path:
    root = tmp_path / "toolbox"
    root.mkdir()
    shutil.copy2(REPO_ROOT / "catalog.json", root / "catalog.json")
    (root / ".git").mkdir()
    (root / "pyproject.toml").write_text("[project]\nname='toolbox'\nversion='0.2.0'\n", encoding="utf-8")
    (root / ".venv" / "bin").mkdir(parents=True)
    (root / ".venv" / "bin" / "python").write_text("#!/bin/sh\n", encoding="utf-8")

    # Docker dir for drift testing
    (root / "docker").mkdir()
    (root / "docker" / "agent.Dockerfile").write_text("FROM python:3.12\n", encoding="utf-8")
    (root / "docker" / "toolbox-feedback").write_text("#!/usr/bin/env python3\n", encoding="utf-8")

    # Configure spending-tracker with DB, .env, and .venv
    sp_dir = root / "apps" / "spending-tracker"
    (sp_dir / "data").mkdir(parents=True)
    (sp_dir / ".venv" / "bin").mkdir(parents=True)
    (sp_dir / ".venv" / "bin" / "python").write_text("#!/bin/sh\n", encoding="utf-8")
    (sp_dir / ".venv" / "bin" / "pytest").write_text("#!/bin/sh\n", encoding="utf-8")
    (sp_dir / ".env").write_text("SPENDING_PORT=9111\nAPP_SECRET_KEY=test-secret\n", encoding="utf-8")

    db_path = sp_dir / "data" / "spending.db"
    with contextlib.closing(sqlite3.connect(db_path)) as conn:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("CREATE TABLE tx (id INTEGER PRIMARY KEY, note TEXT);")
        conn.execute("INSERT INTO tx (note) VALUES ('row1');")
        conn.commit()

    if with_core_pkg:
        core_dir = root / "packages" / "toolbox-core"
        core_dir.mkdir(parents=True)
        (core_dir / "pyproject.toml").write_text("[project]\nname='personal-toolbox-core'\n", encoding="utf-8")

    return root


def test_update_ignores_untracked_files_records_shas_reloads_catalog_and_installs_core_pkg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_update_fixture(tmp_path, with_core_pkg=True)
    # Create an untracked file — must NOT block update because `--untracked-files=no` is used
    (root / "scratch-untracked.txt").write_text("harmless\n", encoding="utf-8")

    # Pre-seed 4 old pre-update snapshots so retention pruning (keep last 3) is exercised
    snaps_root = root / ".setup" / "pre-update-snapshots"
    for old_ts in ("20260101T000000Z", "20260102T000000Z", "20260103T000000Z", "20260104T000000Z"):
        (snaps_root / old_ts).mkdir(parents=True)

    sha_state = {"current": "aaa1111111111111"}
    recorded_cmds: list[list[str]] = []

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        recorded_cmds.append(list(cmd))
        if cmd == ["git", "rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(cmd, 0, sha_state["current"] + "\n", "")
        if cmd == ["git", "status", "--porcelain", "--untracked-files=no"]:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd == ["git", "pull", "--ff-only"]:
            sha_state["current"] = "bbb2222222222222"
            # Simulate upstream pull modifying docker/ AND adding a newly configured app in catalog.json
            (root / "docker" / "agent.Dockerfile").write_text("FROM python:3.12\nRUN echo updated\n", encoding="utf-8")
            cat_doc = json.loads((root / "catalog.json").read_text(encoding="utf-8"))
            cat_doc["apps"]["notes"] = {
                **cat_doc["apps"]["habits"],
                "name": "Notes Lab",
                "path": "apps/notes-lab",
                "ports": {"main": 8230},
                "subdomains": {"main": "notes"},
                "env_prefix": "NOTES",
                "origin_env": "NOTES_ORIGIN",
                "port_env": "NOTES_PORT",
                "service_name": "notes-lab",
                "runtime_dir": "notes-lab",
                "activity_env": "NOTES_ACTIVITY_FILE",
                "dev_bypass_env": "NOTES_DEV_BYPASS_EMAIL",
                "agent_image_env": "NOTES_AGENT_IMAGE",
                "sandbox_network_env": "NOTES_SANDBOX_NETWORK",
                "backup": {"sqlite_db": "data/notes.db", "include_globs": [], "exclude_globs": []},
            }
            (root / "catalog.json").write_text(json.dumps(cat_doc, indent=2), encoding="utf-8")
            notes_dir = root / "apps" / "notes-lab"
            (notes_dir / "data").mkdir(parents=True)
            (notes_dir / ".env").write_text("APP_SECRET_KEY=notes-secret\n", encoding="utf-8")
            return subprocess.CompletedProcess(cmd, 0, "Fast-forward\n", "")
        if cmd[0] == "uv" or "pytest" in cmd[0]:
            return subprocess.CompletedProcess(cmd, 0, "ok\n", "")
        if cmd[0] == "systemctl":
            return subprocess.CompletedProcess(cmd, 3, "", "inactive")
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr("suite.update.subprocess.run", _fake_run)
    monkeypatch.setattr("suite.update.shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "suite.update.validate_custom_hooks",
        lambda root_dir, apps=None: {"ok": True, "status": "ok", "hooks": {k: {"status": "absent"} for k in (apps or [])}},
    )

    res = run_update(root, restart_services=True, healthz_timeout=0.1, healthz_interval=0.01)

    assert res["ok"] is True
    assert res["status"] == "ok"
    assert res["pre_update_sha"] == "aaa1111111111111"
    assert res["post_update_sha"] == "bbb2222222222222"
    assert res["docker_rebuild_recommended"] is True
    assert res["restart_commands"] == []

    # Post-pull catalog reload picked up newly added `notes` app alongside `spending`
    assert "spending" in res["apps"]
    assert "notes" in res["apps"]
    assert res["apps"]["notes"]["status"] == "skipped"  # no .venv for notes

    # Verify root .venv AND app .venv (with editable packages/toolbox-core) were refreshed
    uv_cmds = [c for c in recorded_cmds if c[0] == "uv"]
    assert any(str(root / ".venv" / "bin" / "python") in c and "-e" in c and "." in c for c in uv_cmds)
    core_pkg = str(root / "packages" / "toolbox-core")
    assert any(
        str(root / "apps" / "spending-tracker" / ".venv" / "bin" / "python") in c
        and core_pkg in c
        and ".[dev]" in c
        for c in uv_cmds
    )

    # Verify pre-update local SQLite snapshot was taken and pruned to last 3 snapshots
    remaining_snaps = sorted(p.name for p in snaps_root.iterdir() if p.is_dir())
    assert len(remaining_snaps) == 3
    newest_snap = snaps_root / remaining_snaps[-1]
    assert (newest_snap / "spending" / "spending.db").is_file()
    assert (newest_snap / "snapshot-meta.json").is_file()


def test_update_blocks_on_dirty_tracked_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _make_update_fixture(tmp_path)

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd == ["git", "rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(cmd, 0, "deadbeef\n", "")
        if cmd == ["git", "status", "--porcelain", "--untracked-files=no"]:
            return subprocess.CompletedProcess(cmd, 0, " M suite/update.py\n", "")
        raise AssertionError(f"Unexpected command: {cmd}")

    monkeypatch.setattr("suite.update.subprocess.run", _fake_run)
    res = run_update(root, skip_backup=True)
    assert res["ok"] is False
    assert res["status"] == "dirty_worktree"
    assert res["pre_update_sha"] == "deadbeef"


def test_update_detects_docker_drift_against_agent_image_sha(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_update_fixture(tmp_path)
    (root / ".setup").mkdir(parents=True)
    # Record a stale agent-image.sha different from current docker/ tree hash
    (root / ".setup" / "agent-image.sha").write_text("stale-hash-000\n", encoding="utf-8")

    monkeypatch.setattr("suite.update.shutil.which", lambda name: None if name == "systemctl" else f"/usr/bin/{name}")
    monkeypatch.setattr(
        "suite.update.subprocess.run",
        lambda cmd, **kwargs: subprocess.CompletedProcess(cmd, 0, "abc\n", ""),
    )
    monkeypatch.setattr(
        "suite.update.validate_custom_hooks",
        lambda root_dir, apps=None: {"ok": True, "status": "ok", "hooks": {}},
    )

    res_drift = run_update(root, skip_backup=True, skip_pull=True)
    assert res_drift["ok"] is True
    assert res_drift["docker_rebuild_recommended"] is True

    # Now write exact matching hash -> docker_rebuild_recommended becomes False
    (root / ".setup" / "agent-image.sha").write_text(_compute_docker_tree_hash(root) + "\n", encoding="utf-8")
    res_match = run_update(root, skip_backup=True, skip_pull=True)
    assert res_match["ok"] is True
    assert res_match["docker_rebuild_recommended"] is False


def test_update_reports_custom_hook_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _make_update_fixture(tmp_path)
    monkeypatch.setattr("suite.update.shutil.which", lambda name: None if name == "systemctl" else f"/usr/bin/{name}")
    monkeypatch.setattr(
        "suite.update.subprocess.run",
        lambda cmd, **kwargs: subprocess.CompletedProcess(cmd, 0, "ok\n", ""),
    )
    monkeypatch.setattr(
        "suite.update.validate_custom_hooks",
        lambda root_dir, apps=None: {
            "ok": False,
            "status": "error",
            "hooks": {"spending": {"status": "error", "error": "SyntaxError in custom_parsers.py"}},
        },
    )

    res = run_update(root, skip_backup=True, skip_pull=True)
    assert res["ok"] is False
    assert res["status"] == "issues"
    assert res["apps"]["spending"]["status"] == "error"
    assert "SyntaxError" in res["apps"]["spending"]["hook_error"]


def test_update_service_restart_user_unit_polls_effective_port_and_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_update_fixture(tmp_path)
    cmds: list[list[str]] = []

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        cmds.append(list(cmd))
        if cmd == ["systemctl", "--user", "is-active", "spending-tracker.service"]:
            return subprocess.CompletedProcess(cmd, 0, "active\n", "")
        if cmd == ["systemctl", "--user", "restart", "spending-tracker.service"]:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.CompletedProcess(cmd, 0, "ok\n", "")

    probed_ports: list[int] = []

    def _fake_healthz(port: int, **kwargs: Any) -> bool:
        probed_ports.append(port)
        # Fail first 2 polls, succeed on 3rd
        return len(probed_ports) >= 3

    monkeypatch.setattr("suite.update.subprocess.run", _fake_run)
    monkeypatch.setattr("suite.update.shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr("suite.update.probe_local_healthz", _fake_healthz)
    monkeypatch.setattr("suite.update.time.sleep", lambda _s: None)
    monkeypatch.setattr(
        "suite.update.validate_custom_hooks",
        lambda root_dir, apps=None: {"ok": True, "status": "ok", "hooks": {}},
    )

    res = run_update(root, skip_backup=True, skip_pull=True, restart_services=True)
    assert res["ok"] is True
    assert res["status"] == "ok"
    assert res["apps"]["spending"]["restarted"] is True
    assert res["apps"]["spending"]["healthy"] is True
    assert res["apps"]["spending"]["service_scope"] == "user"
    # Verify custom port 9111 from .env was probed (not default 8110) and retried 3 times
    assert probed_ports == [9111, 9111, 9111]
    assert ["systemctl", "--user", "restart", "spending-tracker.service"] in cmds
    assert not any(c[0] == "sudo" for c in cmds)


def test_update_system_unit_sudo_n_failure_surfaces_needs_restart_never_silent_ok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_update_fixture(tmp_path)

    def _fake_run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd == ["systemctl", "--user", "is-active", "spending-tracker.service"]:
            return subprocess.CompletedProcess(cmd, 3, "", "inactive")
        if cmd == ["systemctl", "is-active", "spending-tracker.service"]:
            return subprocess.CompletedProcess(cmd, 0, "active\n", "")
        if cmd == ["sudo", "-n", "systemctl", "restart", "spending-tracker.service"]:
            return subprocess.CompletedProcess(cmd, 1, "", "sudo: a password is required")
        return subprocess.CompletedProcess(cmd, 0, "ok\n", "")

    monkeypatch.setattr("suite.update.subprocess.run", _fake_run)
    monkeypatch.setattr("suite.update.shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "suite.update.validate_custom_hooks",
        lambda root_dir, apps=None: {"ok": True, "status": "ok", "hooks": {}},
    )

    res = run_update(root, skip_backup=True, skip_pull=True, restart_services=True)
    assert res["ok"] is False
    assert res["status"] == "needs_restart"
    assert res["restart_commands"] == ["sudo systemctl restart spending-tracker.service"]
    assert res["apps"]["spending"]["restarted"] is False
    assert res["apps"]["spending"]["status"] == "needs_restart"


def test_update_calls_configured_remote_backup_when_target_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_update_fixture(tmp_path)
    (root / ".setup").mkdir(parents=True)
    (root / ".setup" / "backup.json").write_text(
        json.dumps({"backend": "local", "target": str(tmp_path / "bkp")}),
        encoding="utf-8",
    )

    backup_calls: list[dict[str, Any]] = []

    def _fake_run_backup(root_dir: Path, **kwargs: Any) -> dict[str, Any]:
        backup_calls.append({"root_dir": root_dir, **kwargs})
        return {"ok": True, "status": "ok"}

    monkeypatch.setattr("suite.update.run_backup", _fake_run_backup)
    monkeypatch.setattr("suite.update.shutil.which", lambda name: None if name == "systemctl" else f"/usr/bin/{name}")
    monkeypatch.setattr(
        "suite.update.subprocess.run",
        lambda cmd, **kwargs: subprocess.CompletedProcess(cmd, 0, "ok\n", ""),
    )
    monkeypatch.setattr(
        "suite.update.validate_custom_hooks",
        lambda root_dir, apps=None: {"ok": True, "status": "ok", "hooks": {}},
    )

    res = run_update(root, skip_pull=True)
    assert res["ok"] is True
    assert len(backup_calls) == 1
    assert backup_calls[0]["if_changed"] is True
    assert not (root / ".setup" / "pre-update-snapshots").exists()


def test_update_unhealthy_after_system_restart_and_git_pull_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_update_fixture(tmp_path)

    # 1. git pull failure surfaces clean status with pre_update_sha
    def _fake_pull_fail(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd == ["git", "rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(cmd, 0, "12345678\n", "")
        if cmd == ["git", "status", "--porcelain", "--untracked-files=no"]:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd == ["git", "pull", "--ff-only"]:
            return subprocess.CompletedProcess(cmd, 1, "", "fatal: Not possible to fast-forward")
        raise AssertionError(f"Unexpected cmd: {cmd}")

    monkeypatch.setattr("suite.update.subprocess.run", _fake_pull_fail)
    res_pull = run_update(root, skip_backup=True)
    assert res_pull["ok"] is False
    assert res_pull["status"] == "git_pull_failed"
    assert res_pull["pre_update_sha"] == "12345678"

    # 2. System service restarts via sudo -n, but /healthz stays unhealthy after retries
    def _fake_sys_unhealthy(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd == ["systemctl", "--user", "is-active", "spending-tracker.service"]:
            return subprocess.CompletedProcess(cmd, 3, "", "inactive")
        if cmd == ["systemctl", "is-active", "spending-tracker.service"]:
            return subprocess.CompletedProcess(cmd, 0, "active\n", "")
        if cmd == ["sudo", "-n", "systemctl", "restart", "spending-tracker.service"]:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.CompletedProcess(cmd, 0, "ok\n", "")

    monkeypatch.setattr("suite.update.subprocess.run", _fake_sys_unhealthy)
    monkeypatch.setattr("suite.update.shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr("suite.update.probe_local_healthz", lambda port, **kw: False)
    monkeypatch.setattr("suite.update.time.sleep", lambda _s: None)
    monkeypatch.setattr(
        "suite.update.validate_custom_hooks",
        lambda root_dir, apps=None: {"ok": True, "status": "ok", "hooks": {}},
    )

    res_unhealthy = run_update(
        root,
        skip_backup=True,
        skip_pull=True,
        restart_services=True,
        healthz_timeout=0.05,
        healthz_interval=0.01,
    )
    assert res_unhealthy["ok"] is False
    assert res_unhealthy["status"] == "issues"
    assert res_unhealthy["apps"]["spending"]["restarted"] is True
    assert res_unhealthy["apps"]["spending"]["healthy"] is False
    assert res_unhealthy["apps"]["spending"]["status"] == "unhealthy"


def test_update_unifies_docker_hash_with_build_image_and_respects_backup_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import suite.agent_mode as am

    root = _make_update_fixture(tmp_path)
    (root / ".setup").mkdir(parents=True, exist_ok=True)
    (root / ".setup" / "sandbox.json").write_text(
        json.dumps({"extra_pip_packages": ["polars>=1.0"]}),
        encoding="utf-8",
    )
    # Add __pycache__ and .DS_Store inside docker/ — both must be ignored consistently
    (root / "docker" / "__pycache__").mkdir()
    (root / "docker" / "__pycache__" / "junk.pyc").write_bytes(b"\x00")
    (root / "docker" / ".DS_Store").write_bytes(b"ds")

    monkeypatch.setattr(am.subprocess, "run", lambda cmd, *a, **kw: subprocess.CompletedProcess(cmd, 0, "", ""))
    am.build_agent_image(root)
    recorded = (root / ".setup" / "agent-image.sha").read_text(encoding="utf-8").strip()
    assert recorded == _compute_docker_tree_hash(root)

    # backup.json explicitly disabled -> must NOT call run_backup, takes local pre-update snapshot instead
    (root / ".setup" / "backup.json").write_text(
        json.dumps({"enabled": False, "backend": "local", "target": str(tmp_path / "bkp")}),
        encoding="utf-8",
    )
    backup_calls: list[Any] = []
    monkeypatch.setattr("suite.update.run_backup", lambda *a, **kw: backup_calls.append(True) or {"ok": True})
    monkeypatch.setattr("suite.update.shutil.which", lambda name: None if name == "systemctl" else f"/usr/bin/{name}")
    monkeypatch.setattr(
        "suite.update.subprocess.run",
        lambda cmd, **kwargs: subprocess.CompletedProcess(cmd, 0, "ok\n", ""),
    )
    monkeypatch.setattr(
        "suite.update.validate_custom_hooks",
        lambda root_dir, apps=None: {"ok": True, "status": "ok", "hooks": {}},
    )

    res = run_update(root, skip_pull=True, restart_services=False)
    assert res["ok"] is True
    assert res["docker_rebuild_recommended"] is False
    assert backup_calls == []
    assert any(s["step"] == "pre_update_snapshot" and s["status"] == "ok" for s in res["steps"])

    # Mutating .setup/sandbox.json triggers docker_rebuild_recommended
    (root / ".setup" / "sandbox.json").write_text(
        json.dumps({"extra_pip_packages": ["polars>=1.0", "duckdb"]}),
        encoding="utf-8",
    )
    res_drift = run_update(root, skip_backup=True, skip_pull=True, restart_services=False)
    assert res_drift["docker_rebuild_recommended"] is True


def test_update_aborts_restarts_when_root_venv_fails_and_restarts_local_pid_apps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_update_fixture(tmp_path)

    # Case 1: root_venv refresh fails -> apps must NOT be restarted
    restart_calls: list[str] = []

    def _fake_root_fail(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "uv" and str(root / ".venv" / "bin" / "python") in cmd:
            return subprocess.CompletedProcess(cmd, 1, "", "uv install failed")
        if cmd[:3] == ["systemctl", "--user", "restart"]:
            restart_calls.append(cmd[3])
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            return subprocess.CompletedProcess(cmd, 0, "active\n", "")
        return subprocess.CompletedProcess(cmd, 0, "ok\n", "")

    monkeypatch.setattr("suite.update.subprocess.run", _fake_root_fail)
    monkeypatch.setattr("suite.update.shutil.which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(
        "suite.update.validate_custom_hooks",
        lambda root_dir, apps=None: {"ok": True, "status": "ok", "hooks": {}},
    )
    res_fail = run_update(root, skip_backup=True, skip_pull=True, restart_services=True)
    assert res_fail["ok"] is False
    assert restart_calls == []
    assert res_fail["apps"]["spending"]["restarted"] is False

    # Case 2: local PID-tracked app restarted when not managed by systemd
    local_events: list[str] = []
    monkeypatch.setattr("suite.update.shutil.which", lambda name: None if name == "systemctl" else f"/usr/bin/{name}")
    monkeypatch.setattr(
        "suite.update.subprocess.run",
        lambda cmd, **kwargs: subprocess.CompletedProcess(cmd, 0, "ok\n", ""),
    )
    monkeypatch.setattr("suite.update._read_live_pid", lambda p: 55555 if p.name == "spending.pid" else None)
    monkeypatch.setattr(
        "suite.update._stop_local_app",
        lambda r, spec: local_events.append(f"stop:{spec.key}") or {"ok": True, "status": "stopped"},
    )
    monkeypatch.setattr(
        "suite.update._start_local_app",
        lambda r, spec, env: local_events.append(f"start:{spec.key}") or {"ok": True, "status": "started"},
    )
    monkeypatch.setattr("suite.update.probe_local_healthz", lambda port, **kw: True)

    res_local = run_update(root, skip_backup=True, skip_pull=True, restart_services=True)
    assert res_local["ok"] is True
    assert local_events == ["stop:spending", "start:spending"]
    assert res_local["apps"]["spending"]["service_scope"] == "local"
    assert res_local["apps"]["spending"]["restarted"] is True
    assert res_local["apps"]["spending"]["healthy"] is True
