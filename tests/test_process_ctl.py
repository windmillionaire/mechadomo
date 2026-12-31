"""Tests for unified process lifecycle control and clean app removal (`suite/process_ctl.py`)."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import suite.process_ctl as pc
from suite.envfile import parse_env_file
from suite.process_ctl import (
    logs_app,
    reload_apps,
    remove_apps,
    restart_apps,
    start_apps,
    status_apps,
    stop_apps,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_mini_toolbox(tmp_path: Path) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO_ROOT / "catalog.json", tmp_path / "catalog.json")
    (tmp_path / "host").mkdir()
    (tmp_path / "docker").mkdir()
    (tmp_path / "host" / "setup-firewall.sh").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (tmp_path / "docker" / "agent.Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    for app_dir in (
        "study-studio",
        "travel-planner",
        "portfolio-planner",
        "spending-tracker",
        "health-tracker",
        "habits",
        "language-lab",
        "giving-planner",
    ):
        (tmp_path / "apps" / app_dir).mkdir(parents=True)
    return tmp_path


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _install_fake_local_health_app(root: Path, app_subdir: str, port_env: str, port: int) -> None:
    app_dir = root / "apps" / app_subdir
    (app_dir / ".env").write_text(f"{port_env}={port}\n", encoding="utf-8")
    os.chmod(app_dir / ".env", 0o600)

    # Create a tiny Python module `app/run_server.py` serving /healthz on the configured port
    pkg_dir = app_dir / "app"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "run_server.py").write_text(
        f"""
import json, os, signal, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

port = {port}
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/healthz":
            body = json.dumps({{"ok": True}}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()
    def log_message(self, fmt, *args):
        print("REQ", fmt % args, flush=True)

print(f"BOOTING_TEST_SERVER pid={{os.getpid()}} port={{port}}", flush=True)
httpd = HTTPServer(("127.0.0.1", port), Handler)
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
httpd.serve_forever()
""",
        encoding="utf-8",
    )

    venv_bin = app_dir / ".venv" / "bin"
    venv_bin.mkdir(parents=True, exist_ok=True)
    (venv_bin / "python").symlink_to(sys.executable)


def test_local_start_status_logs_restart_reload_stop_lifecycle(tmp_path: Path) -> None:
    root = _make_mini_toolbox(tmp_path / "repo")
    empty_sd = tmp_path / "empty_sd"
    empty_sd.mkdir()
    port = _free_port()
    _install_fake_local_health_app(root, "habits", "HABITS_PORT", port)

    try:
        start_res = start_apps(root, ["habits"], user_systemd_dir=empty_sd, system_systemd_dir=empty_sd)
        assert start_res["ok"] is True
        pid1 = start_res["apps"]["habits"]["pid"]
        assert isinstance(pid1, int) and pid1 > 0
        pid_file = root / ".setup" / "pids" / "habits.pid"
        record = json.loads(pid_file.read_text())
        assert record["pid"] == pid1 and record["start"]
        assert record["command"][-2:] == ["-m", "app.run_server"]
        pid_file.write_text(str(pid1))  # Compatibility with a live pre-upgrade PID file.
        assert pc._read_live_pid(pid_file) == pid1
        assert json.loads(pid_file.read_text()) == record

        # Reload verifies healthz polling succeeds on the effective port and swaps PID
        reload_res = reload_apps(
            root,
            ["habits"],
            health_timeout=5.0,
            user_systemd_dir=empty_sd,
            system_systemd_dir=empty_sd,
        )
        assert reload_res["ok"] is True
        assert reload_res["apps"]["habits"]["restarted"] is True
        assert reload_res["apps"]["habits"]["healthy"] is True
        assert reload_res["apps"]["habits"]["ports"] == {port: True}
        pid2 = reload_res["apps"]["habits"]["pid"]
        assert pid2 != pid1

        st = status_apps(root, ["habits"], user_systemd_dir=empty_sd, system_systemd_dir=empty_sd)
        assert st["ok"] is True
        assert st["apps"]["habits"]["scope"] == "local"
        assert st["apps"]["habits"]["running"] is True
        assert st["apps"]["habits"]["healthy"] is True

        lg = logs_app(root, "habits", lines=20, user_systemd_dir=empty_sd, system_systemd_dir=empty_sd)
        assert lg["ok"] is True
        assert lg["scope"] == "local"
        assert "BOOTING_TEST_SERVER" in lg["text"]

        re_res = restart_apps(root, ["habits"], user_systemd_dir=empty_sd, system_systemd_dir=empty_sd)
        assert re_res["ok"] is True
        assert re_res["apps"]["habits"]["pid"] != pid2
    finally:
        stop_res = stop_apps(root, ["habits"], user_systemd_dir=empty_sd, system_systemd_dir=empty_sd)
        assert stop_res["ok"] is True
        assert not (root / ".setup" / "pids" / "habits.pid").exists()


def test_reload_apps_blocks_broken_custom_hook_and_retries_healthz(
    tmp_path: Path, monkeypatch: Any
) -> None:

    monkeypatch.setattr(pc.sys, "platform", "linux")
    root = _make_mini_toolbox(tmp_path / "repo")
    user_sd = tmp_path / "user_sd"
    sys_sd = tmp_path / "sys_sd"
    user_sd.mkdir()
    sys_sd.mkdir()
    (user_sd / "spending-tracker.service").write_text("[Unit]\n", encoding="utf-8")
    (root / "apps" / "spending-tracker" / ".env").write_text("SPENDING_PORT=19111\n", encoding="utf-8")

    # Broken custom hook must block restart
    data_dir = root / "apps" / "spending-tracker" / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "custom_parsers.py").write_text("CUSTOM_TRANSFER_PATTERNS = ['[broken']\n", encoding="utf-8")

    systemctl_calls: list[list[str]] = []

    def _fake_run(cmd: list[str], *, timeout: float = 15.0) -> tuple[int, str, str]:
        systemctl_calls.append(cmd)
        return 0, "active", ""

    monkeypatch.setattr(pc, "_run_cmd", _fake_run)

    bad_reload = reload_apps(
        root,
        ["spending"],
        health_timeout=1.0,
        poll_interval=0.05,
        health_prober=lambda p: True,
        user_systemd_dir=user_sd,
        system_systemd_dir=sys_sd,
    )
    assert bad_reload["ok"] is False
    assert bad_reload["apps"]["spending"]["status"] == "hook_error"
    assert bad_reload["apps"]["spending"]["restarted"] is False
    assert systemctl_calls == []

    # Valid custom hook restarts via systemd --user and retries healthz until healthy
    (data_dir / "custom_parsers.py").write_text("CUSTOM_TRANSFER_PATTERNS = [r'^ACH TRANSFER']\n", encoding="utf-8")
    probes: list[int] = []

    def _flaky_healthz(port: int) -> bool:
        probes.append(port)
        return len(probes) >= 3

    good_reload = reload_apps(
        root,
        ["spending"],
        health_timeout=2.0,
        poll_interval=0.02,
        health_prober=_flaky_healthz,
        user_systemd_dir=user_sd,
        system_systemd_dir=sys_sd,
    )
    assert good_reload["ok"] is True
    assert good_reload["apps"]["spending"]["hook"]["status"] == "ok"
    assert good_reload["apps"]["spending"]["restarted"] is True
    assert good_reload["apps"]["spending"]["healthy"] is True
    assert probes == [19111, 19111, 19111]
    assert ["systemctl", "--user", "restart", "spending-tracker.service"] in systemctl_calls


def test_user_and_system_scope_dispatch(tmp_path: Path, monkeypatch: Any) -> None:

    monkeypatch.setattr(pc.sys, "platform", "linux")
    root = _make_mini_toolbox(tmp_path / "repo")
    user_sd = tmp_path / "user_sd"
    sys_sd = tmp_path / "sys_sd"
    user_sd.mkdir()
    sys_sd.mkdir()
    (user_sd / "study-studio.service").write_text("[Unit]\n", encoding="utf-8")
    (sys_sd / "habits.service").write_text("[Unit]\n", encoding="utf-8")
    (root / "apps" / "study-studio" / ".env").write_text("STUDIO_PORT=8080\n", encoding="utf-8")
    (root / "apps" / "habits" / ".env").write_text("HABITS_PORT=8130\n", encoding="utf-8")

    cmds: list[list[str]] = []

    def _fake_run(cmd: list[str], *, timeout: float = 15.0) -> tuple[int, str, str]:
        cmds.append(cmd)
        if cmd[0] == "sudo":
            return 1, "", "sudo: password required"
        if cmd[0] == "journalctl":
            return 0, "line1\nline2", ""
        return 0, "active", ""

    monkeypatch.setattr(pc, "_run_cmd", _fake_run)

    # User scope runs without sudo
    st_user = start_apps(root, ["study"], user_systemd_dir=user_sd, system_systemd_dir=sys_sd)
    assert st_user["ok"] is True
    assert ["systemctl", "--user", "start", "study-studio.service"] in cmds
    lg_user = logs_app(root, "study", lines=10, user_systemd_dir=user_sd, system_systemd_dir=sys_sd)
    assert lg_user["ok"] is True
    assert lg_user["lines"] == ["line1", "line2"]
    assert ["journalctl", "--user", "-u", "study-studio.service", "-n", "10", "--no-pager"] in cmds

    # System scope returns needs_action when sudo -n fails
    st_sys = start_apps(root, ["habits"], user_systemd_dir=user_sd, system_systemd_dir=sys_sd)
    assert st_sys["ok"] is False
    assert st_sys["status"] == "needs_action"
    assert st_sys["apps"]["habits"]["command"] == "sudo systemctl start habits.service"


def test_remove_apps_user_scope_preserves_db_cleans_bridges_allowlists_and_ops(
    tmp_path: Path, monkeypatch: Any
) -> None:

    monkeypatch.setattr(pc.sys, "platform", "linux")
    root = _make_mini_toolbox(tmp_path / "repo")
    user_sd = tmp_path / "user_sd"
    sys_sd = tmp_path / "sys_sd"
    al_dir = tmp_path / "allowlists"
    user_sd.mkdir()
    sys_sd.mkdir()
    al_dir.mkdir()

    # Register a local multi-bridge consumer app via catalog.local.json (apps-local/ledger)
    (root / "apps-local" / "ledger").mkdir(parents=True)
    (root / "catalog.local.json").write_text(
        json.dumps(
            {
                "apps": {
                    "ledger": {
                        "name": "Ledger Summary",
                        "tagline": "Local multi-bridge summary",
                        "category": "finance",
                        "path": "apps-local/ledger",
                        "group": "advisor",
                        "accent": {"name": "Garnet Crimson", "light": "#96233a", "dark": "#f08da0"},
                        "ports": {"main": 8160},
                        "subdomains": {"main": "ledger"},
                        "env_prefix": "LEDGER",
                        "origin_env": "LEDGER_ORIGIN",
                        "port_env": "LEDGER_PORT",
                        "run_module": "app.run_server",
                        "service_name": "ledger",
                        "runtime_dir": "ledger",
                        "activity_env": "LEDGER_ACTIVITY_FILE",
                        "dev_bypass_env": "LEDGER_DEV_BYPASS_EMAIL",
                        "agent_image_env": "LEDGER_AGENT_IMAGE",
                        "sandbox_network_env": "LEDGER_SANDBOX_NETWORK",
                        "secrets_needed": ["GEMINI_API_KEY", "GOOGLE_OAUTH_CLIENT_ID"],
                        "optional_secrets": [],
                        "consumes_bridges": [
                            {
                                "from_app": "portfolio",
                                "url_env": "PORTFOLIO_BRIDGE_URL",
                                "token_env": "PORTFOLIO_BRIDGE_TOKEN",
                            },
                            {
                                "from_app": "spending",
                                "url_env": "SPENDING_BRIDGE_URL",
                                "token_env": "SPENDING_BRIDGE_TOKEN",
                            },
                        ],
                        "backup": {"sqlite_db": "data/ledger.db", "include_globs": ["data/custom_*"], "exclude_globs": []},
                        "customization_hooks": [],
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    # Seed portfolio, spending, ledger with DBs, allowlists, bridges, user units, and real Tunnel UUID
    for key, rel_app_dir, svc, env_text in (
        (
            "portfolio",
            "apps/portfolio-planner",
            "portfolio-planner.service",
            (
                "PORTFOLIO_ORIGIN=https://portfolio.example.com\nBASE_DOMAIN=example.com\n"
                f"ALLOWLIST_FILE={al_dir / 'portfolio.json'}\nINTERNAL_CONTEXT_TOKEN=ptok123\n"
            ),
        ),
        (
            "spending",
            "apps/spending-tracker",
            "spending-tracker.service",
            (
                "SPENDING_ORIGIN=https://spending.example.com\nBASE_DOMAIN=example.com\n"
                f"ALLOWLIST_FILE={al_dir / 'spending.json'}\nINTERNAL_CONTEXT_TOKEN=stok456\n"
                "PORTFOLIO_BRIDGE_URL=http://127.0.0.1:8100/internal/context\nPORTFOLIO_BRIDGE_TOKEN=ptok123\n"
            ),
        ),
        (
            "ledger",
            "apps-local/ledger",
            "ledger.service",
            (
                "LEDGER_ORIGIN=https://ledger.example.com\nBASE_DOMAIN=example.com\n"
                f"ALLOWLIST_FILE={al_dir / 'ledger.json'}\n"
                "PORTFOLIO_BRIDGE_URL=http://127.0.0.1:8100/internal/context\nPORTFOLIO_BRIDGE_TOKEN=ptok123\n"
                "SPENDING_BRIDGE_URL=http://127.0.0.1:8110/internal/context\nSPENDING_BRIDGE_TOKEN=stok456\n"
            ),
        ),
    ):
        app_dir = root / rel_app_dir
        (app_dir / ".env").write_text(env_text, encoding="utf-8")
        os.chmod(app_dir / ".env", 0o600)
        (app_dir / "data").mkdir(parents=True, exist_ok=True)
        (app_dir / "data" / f"{key}.db").write_bytes(b"sqlite-test-bytes")
        (al_dir / f"{key}.json").write_text(json.dumps({"admins": ["alice@example.com"], "members": []}), encoding="utf-8")
        (user_sd / svc).write_text("[Unit]\n", encoding="utf-8")

    out_dir = root / "ops" / "generated"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "cloudflared-config.yml").write_text(
        "tunnel: aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee\n"
        "credentials-file: /etc/cloudflared/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee.json\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(
        pc, "_run_cmd", lambda cmd, timeout=15.0: (3, "inactive", "") if "is-active" in cmd else (0, "", "")
    )

    # 1. Remove portfolio with delete_data=False (default) -> MUST preserve portfolio.db!
    res = remove_apps(
        root,
        ["portfolio"],
        delete_data=False,
        user_systemd_dir=user_sd,
        system_systemd_dir=sys_sd,
        cloudflared_system_config=tmp_path / "nonexistent_cf.yml",
    )
    assert res["ok"] is True
    assert res["remaining_apps"] == ["spending", "ledger"]
    assert not (user_sd / "portfolio-planner.service").exists()
    assert not (al_dir / "portfolio.json").exists()
    assert (al_dir / "spending.json").is_file()
    assert not (root / "apps" / "portfolio-planner" / ".env").exists()
    assert (root / "apps" / "portfolio-planner" / "data" / "portfolio.db").is_file()
    assert res["apps"]["portfolio"]["data_preserved"] is True

    # Dangling PORTFOLIO_BRIDGE_* stripped from spending & ledger, while SPENDING_BRIDGE_* preserved in ledger!
    s_env = parse_env_file(root / "apps" / "spending-tracker" / ".env")
    l_env = parse_env_file(root / "apps-local" / "ledger" / ".env")
    assert "PORTFOLIO_BRIDGE_URL" not in s_env
    assert "PORTFOLIO_BRIDGE_TOKEN" not in s_env
    assert "PORTFOLIO_BRIDGE_URL" not in l_env
    assert "PORTFOLIO_BRIDGE_TOKEN" not in l_env
    assert l_env["SPENDING_BRIDGE_TOKEN"] == "stok456"
    assert res["bridges_cleaned"]["spending"] == ["PORTFOLIO_BRIDGE_TOKEN", "PORTFOLIO_BRIDGE_URL"]
    assert res["bridges_cleaned"]["ledger"] == ["PORTFOLIO_BRIDGE_TOKEN", "PORTFOLIO_BRIDGE_URL"]

    # ops/generated/ re-rendered across remaining apps, stale unit pruned, Tunnel UUID preserved
    assert not (out_dir / "portfolio-planner.service").exists()
    assert subprocess.run(["bash", "-n", str(out_dir / "apply-host.sh")], check=False).returncode == 0
    cf = (out_dir / "cloudflared-config.yml").read_text(encoding="utf-8")
    assert "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee" in cf
    assert "portfolio.example.com" not in cf
    assert "spending.example.com" in cf
    assert "ledger.example.com" in cf

    # 2. Remove spending with delete_data=True -> deletes SQLite DB + sidecars!
    (root / "apps" / "spending-tracker" / "data" / "spending.db-wal").write_bytes(b"wal")
    res2 = remove_apps(
        root,
        ["spending"],
        delete_data=True,
        user_systemd_dir=user_sd,
        system_systemd_dir=sys_sd,
        cloudflared_system_config=tmp_path / "nonexistent_cf.yml",
    )
    assert res2["ok"] is True
    assert not (root / "apps" / "spending-tracker" / "data" / "spending.db").exists()
    assert not (root / "apps" / "spending-tracker" / "data" / "spending.db-wal").exists()
    assert "SPENDING_BRIDGE_TOKEN" not in parse_env_file(root / "apps-local" / "ledger" / ".env")


def test_remove_apps_system_scope_emits_apply_step_when_sudo_needed(
    tmp_path: Path, monkeypatch: Any
) -> None:

    monkeypatch.setattr(pc.sys, "platform", "linux")
    root = _make_mini_toolbox(tmp_path / "repo")
    user_sd = tmp_path / "user_sd"
    sys_sd = tmp_path / "sys_sd"
    user_sd.mkdir()
    sys_sd.mkdir()
    (sys_sd / "habits.service").write_text("[Unit]\n", encoding="utf-8")
    (root / "apps" / "habits" / ".env").write_text("HABITS_PORT=8130\n", encoding="utf-8")

    monkeypatch.setattr(pc, "_run_cmd", lambda cmd, timeout=15.0: (1, "", "sudo: password required"))

    res = remove_apps(
        root,
        ["habits"],
        delete_data=False,
        user_systemd_dir=user_sd,
        system_systemd_dir=sys_sd,
    )
    assert res["ok"] is False
    assert res["status"] == "needs_action"
    assert len(res["apply_steps"]) == 1
    assert "sudo systemctl disable --now habits.service" in res["apply_steps"][0]
    assert "sudo systemctl daemon-reload" in res["apply_steps"][0]
    assert not res["removed_apps"] and not res["generated_ops"]
    assert (root / "apps" / "habits" / ".env").is_file()


@pytest.mark.parametrize("scope", ["local", "user", "system"])
@pytest.mark.parametrize("delete_data", [False, True])
def test_remove_preserves_app_when_service_stop_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scope: str, delete_data: bool
) -> None:
    root = _make_mini_toolbox(tmp_path / "repo")
    monkeypatch.setattr(pc.sys, "platform", "linux")
    user_sd = tmp_path / "user"
    sys_sd = tmp_path / "system"
    source = root / "apps" / "portfolio-planner"
    consumer = root / "apps" / "spending-tracker"
    records = {
        source / ".env": f"ALLOWLIST_FILE={tmp_path / 'portfolio.json'}\n",
        source / "data" / "portfolio.db": "live",
        source / "data" / "portfolio.db-wal": "uncheckpointed",
        consumer / ".env": "PORTFOLIO_BRIDGE_URL=http://127.0.0.1:8100/internal/context\n",
        tmp_path / "portfolio.json": "{}",
        root / "ops" / "generated" / "portfolio-planner.service": "[Unit]",
    }
    if scope != "local":
        records[tmp_path / scope / "portfolio-planner.service"] = "[Unit]"
    for path, value in records.items():
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(value)
    calls: list[list[str]] = []

    def command(cmd: list[str]) -> tuple[int, str, str]:
        calls.append(cmd)
        return 1, "", "failed"

    monkeypatch.setattr(pc, "_run_cmd", command)
    monkeypatch.setattr(pc, "_stop_local_app", lambda *_: {"ok": False, "detail": "failed"})
    result = remove_apps(
        root, ["portfolio"], delete_data=delete_data, user_systemd_dir=user_sd, system_systemd_dir=sys_sd
    )
    assert not result["ok"]
    assert not result["removed_apps"]
    assert "portfolio" in result["remaining_apps"]
    assert not result["apps"]["portfolio"]["ok"]
    assert not result["bridges_cleaned"]
    assert all("rm" not in cmd for cmd in calls)
    assert all(path.read_text() == value for path, value in records.items())


def test_disable_waits_for_inactive_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "habits.service"
    path.write_text("[Unit]")
    monkeypatch.setattr(pc, "_run_cmd", lambda cmd: (0, "active", ""))
    assert not pc._disable_service("user", path.name, path)["ok"]
    assert path.exists()


@pytest.mark.parametrize("legacy", [False, True])
def test_reused_pid_is_never_signaled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, legacy: bool
) -> None:
    root = _make_mini_toolbox(tmp_path / "repo")
    spec = pc.load_catalog(root).get("habits")
    path = pc._pid_file(root, spec.key)
    path.parent.mkdir(parents=True)
    if legacy:
        path.write_text("1234")
    else:
        pc._record_pid(path, 1234, "previous-launch", pc._local_command(root, spec))
    monkeypatch.setattr(pc, "_pid_is_alive", lambda pid: True)
    monkeypatch.setattr(pc, "_process_start", lambda *_: None if legacy else "other-launch")
    monkeypatch.setattr(pc.os, "kill", lambda *_: pytest.fail("must not signal unrelated process"))
    monkeypatch.setattr(pc.os, "pidfd_open", lambda *_: pytest.fail("unexpected pidfd"), raising=False)
    assert pc._stop_local_app(root, spec)["status"] == "not_running"
    assert not path.exists()


def test_stop_keeps_pid_file_for_surviving_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _make_mini_toolbox(tmp_path / "repo")
    spec = pc.load_catalog(root).get("habits")
    path = pc._pid_file(root, spec.key)
    path.parent.mkdir(parents=True)
    pc._record_pid(path, 1234, "active", pc._local_command(root, spec))
    monkeypatch.setattr(pc, "_pid_is_alive", lambda pid: True)
    monkeypatch.setattr(pc, "_process_start", lambda *_: "active")
    monkeypatch.delattr(pc.os, "pidfd_open", raising=False)
    monkeypatch.setattr(pc.os, "kill", lambda *_: None)
    assert not pc._stop_local_app(root, spec, stop_timeout=0)["ok"]
    assert path.exists()
