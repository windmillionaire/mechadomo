"""Restore must report persistence and service recovery independently."""

from __future__ import annotations

import contextlib
import shutil
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

import pytest

import suite.backup as backup
from suite.__main__ import _status_to_exit_code


@pytest.mark.parametrize("scope", ["user", "system", "local"])
@pytest.mark.parametrize("failure", ["start", "health"])
def test_restore_reports_failed_restart_and_still_recovers_other_apps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scope: str, failure: str
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "repo"
    root.mkdir()
    shutil.copy2(Path(__file__).resolve().parents[1] / "catalog.json", root / "catalog.json")
    cat = backup.load_catalog(root)
    keys = ["spending", "health"]
    for key, port in zip(keys, [18110, 18120], strict=True):
        spec = cat.get(key)
        (spec.app_dir(root) / "data").mkdir(parents=True)
        spec.env_path(root).write_text(f"{spec.port_env}={port}\n")
        with contextlib.closing(sqlite3.connect(spec.db_path(root))) as db:
            db.execute("CREATE TABLE records(id INTEGER)")
            db.execute("INSERT INTO records VALUES (1)")
            db.commit()
    target = tmp_path / "backup"
    backup.run_backup(root, backend="local", target=str(target), apps=keys)
    spending_db = cat.get("spending").db_path(root)
    with contextlib.closing(sqlite3.connect(spending_db)) as db:
        db.execute("DELETE FROM records")
        db.commit()

    calls: list[list[str]] = []
    monkeypatch.setattr(backup.shutil, "which", lambda _: None if scope == "local" else "/usr/bin/systemctl")
    monkeypatch.setattr(backup, "_detect_active_systemd_scope", lambda _: scope)
    monkeypatch.setattr(backup, "_read_live_pid", lambda _: 100)
    monkeypatch.setattr(backup, "_stop_local_app", lambda *_: {"ok": True})

    def start_local(_root: Path, spec: Any, _env: Any) -> dict[str, Any]:
        return {"ok": failure != "start" or spec.key != "spending", "detail": "not started"}

    def systemd(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(cmd)
        failed = failure == "start" and cmd[-2:] == ["start", "spending-tracker.service"]
        return subprocess.CompletedProcess(cmd, int(failed), "", "not started" if failed else "")

    def poll(ports: list[int], **kwargs: Any) -> tuple[bool, dict[int, bool], int]:
        outcomes = {port: kwargs["health_prober"](port) for port in ports}
        return all(outcomes.values()), outcomes, 0

    monkeypatch.setattr(backup, "_start_local_app", start_local)
    monkeypatch.setattr(backup.subprocess, "run", systemd)
    monkeypatch.setattr(backup, "_poll_ports_healthy", poll)
    monkeypatch.setattr(backup, "probe_local_healthz", lambda port: port == 18120)

    result = backup.run_restore(root, source=str(target), apps=keys)
    assert not result["ok"] and _status_to_exit_code(result) != 0
    assert result["action"] == "recover_services"
    assert set(result["restored_apps"]) == set(keys)
    assert "--app spending" in result["command"]
    recovery = result["service_recovery"]
    assert recovery["health"]["ok"]
    assert recovery["health"]["ports"] == {18120: True}
    assert not recovery["spending"]["ok"]
    assert recovery["spending"]["started"] == (failure == "health")
    assert recovery["spending"]["detail"]
    with contextlib.closing(sqlite3.connect(spending_db)) as db:
        assert db.execute("SELECT id FROM records").fetchall() == [(1,)]
    if scope != "local":
        assert any(cmd[-2:] == ["start", "spending-tracker.service"] for cmd in calls)
        assert all((cmd[:2] == ["sudo", "-n"]) == (scope == "system") for cmd in calls)
