"""Unit tests for the agent-first Personal Toolbox CLI (`suite/__main__.py`)."""

from __future__ import annotations

import builtins
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

import suite.__main__ as suite_cli
from suite.agent_mode import EXIT_INVALID_ANSWERS, EXIT_OK
from suite.backup import run_backup

REPO_ROOT = Path(__file__).resolve().parents[1]

ALL_APP_DIRS = (
    "study-studio",
    "travel-planner",
    "portfolio-planner",
    "spending-tracker",
    "health-tracker",
    "habits",
    "language-lab",
    "giving-planner",
)


def _make_mini_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO_ROOT / "catalog.json", root / "catalog.json")
    (root / "host").mkdir()
    (root / "docker").mkdir()
    (root / "host" / "setup-firewall.sh").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (root / "docker" / "agent.Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    for app_dir in ALL_APP_DIRS:
        (root / "apps" / app_dir / "data").mkdir(parents=True)
    return root


def _parse_json_stdout(capsys: pytest.CaptureFixture[str]) -> tuple[dict[str, Any], str]:
    captured = capsys.readouterr()
    assert captured.out.strip(), f"Expected JSON on stdout, got empty output (stderr={captured.err!r})"
    return json.loads(captured.out), captured.err


def test_schema_and_catalog_json_before_or_after_subcommand(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_mini_repo(tmp_path)

    # schema --json
    rc = suite_cli.main(["schema", "--json"], root_dir=root)
    assert rc == EXIT_OK
    payload, err = _parse_json_stdout(capsys)
    assert err == ""
    assert payload["ok"] is True
    assert payload["status"] == "ok"
    assert "apps" in payload["properties"]
    assert "hosting_mode" in payload["properties"]
    assert "admin_emails" in payload["required"]

    # --json before subcommand
    rc2 = suite_cli.main(["--json", "schema"], root_dir=root)
    assert rc2 == EXIT_OK
    payload2, _ = _parse_json_stdout(capsys)
    assert payload2["ok"] is True
    assert payload2["schema_version"] == payload["schema_version"]

    # catalog --json and --json catalog
    rc3 = suite_cli.main(["catalog", "--json"], root_dir=root)
    assert rc3 == EXIT_OK
    cat_payload, _ = _parse_json_stdout(capsys)
    assert cat_payload["ok"] is True
    assert cat_payload["status"] == "ok"
    assert len(cat_payload["apps"]) == 13
    assert any(a["key"] == "spending" for a in cat_payload["apps"])

    captured_rt: list[bool] = []
    real_report = suite_cli.build_catalog_report

    def _spy_catalog(root_dir: Path, *, check_runtime: bool = False) -> dict[str, Any]:
        captured_rt.append(check_runtime)
        return real_report(root_dir, check_runtime=False)

    monkeypatch.setattr(suite_cli, "build_catalog_report", _spy_catalog)
    rc4 = suite_cli.main(["--json", "catalog", "--check-runtime"], root_dir=root)
    assert rc4 == EXIT_OK
    cat_payload2, _ = _parse_json_stdout(capsys)
    assert cat_payload2["ok"] is True
    assert captured_rt == [True]


def test_install_dry_run_json_and_legacy_agent_routing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_mini_repo(tmp_path)
    al_dir = tmp_path / "allowlists"
    answers_path = tmp_path / "answers.json"
    answers_path.write_text(
        json.dumps(
            {
                "apps": ["habits"],
                "hosting_mode": "local",
                "allowlist_dir": str(al_dir),
                "admin_emails": ["admin@example.com"],
                "install_systemd": False,
                "setup_firewall": False,
            }
        ),
        encoding="utf-8",
    )

    # Explicit `install --answers ... --dry-run --json` (no disk mutations)
    rc = suite_cli.main(
        ["install", "--answers", str(answers_path), "--dry-run", "--skip-image-build", "--json"],
        root_dir=root,
    )
    assert rc == EXIT_OK
    plan, _ = _parse_json_stdout(capsys)
    assert plan["ok"] is True
    assert plan["status"] == "dry_run"
    assert plan["dry_run"] is True
    assert plan["apps"] == ["habits"]
    assert plan["service_actions"]["image_build_needed"] is False
    assert not (root / "apps" / "habits" / ".env").exists()

    # Legacy invocation without `install` subcommand: `--agent --answers ... --dry-run --json`
    rc_legacy = suite_cli.main(
        ["--agent", "--answers", str(answers_path), "--dry-run", "--json"],
        root_dir=root,
    )
    assert rc_legacy == EXIT_OK
    plan2, _ = _parse_json_stdout(capsys)
    assert plan2["ok"] is True
    assert plan2["status"] == "dry_run"
    assert plan2["apps"] == ["habits"]

    # Legacy `--agent --dry-run --json` auto-discovers `.setup/answers.json`
    setup_answers = root / ".setup" / "answers.json"
    setup_answers.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(answers_path, setup_answers)
    rc_auto = suite_cli.main(["--agent", "--dry-run", "--json"], root_dir=root)
    assert rc_auto == EXIT_OK
    plan3, _ = _parse_json_stdout(capsys)
    assert plan3["ok"] is True
    assert plan3["status"] == "dry_run"
    assert plan3["apps"] == ["habits"]

    # Verify `--port` binds vault_runner and `--no-browser` sets open_browser=False
    seen_calls: list[dict[str, Any]] = []

    def _fake_install(root_dir: Path, **kwargs: Any) -> tuple[int, dict[str, Any]]:
        loaded = json.loads(Path(kwargs["answers_path"]).read_text(encoding="utf-8"))
        seen_calls.append({"kwargs": kwargs, "loaded": loaded})
        return EXIT_OK, {"status": "ok", "message": "Installed"}

    monkeypatch.setattr(suite_cli, "run_agent_install", _fake_install)
    rc_opts = suite_cli.main(
        [
            "install",
            "--agent",
            "--answers",
            str(answers_path),
            "--port",
            "8975",
            "--no-browser",
            "--skip-image-build",
            "--json",
        ],
        root_dir=root,
    )
    assert rc_opts == EXIT_OK
    res_opts, _ = _parse_json_stdout(capsys)
    assert res_opts["ok"] is True
    assert res_opts["status"] == "ok"
    assert seen_calls[0]["loaded"]["open_browser"] is False
    assert seen_calls[0]["loaded"]["skip_image_build"] is True
    assert seen_calls[0]["kwargs"]["vault_runner"].keywords == {"port": 8975}

    # Legacy `--agent <subcommand> --json` routing works for doctor and secrets status
    rc_sec = suite_cli.main(["--agent", "secrets", "status", "--json"], root_dir=root)
    assert rc_sec == EXIT_OK
    sec_payload, _ = _parse_json_stdout(capsys)
    assert sec_payload["ok"] is True
    assert sec_payload["status"] == "idle"


def test_install_never_hangs_on_input_when_json_or_non_tty(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_mini_repo(tmp_path)

    def _forbid_input(*_args: Any, **_kwargs: Any) -> str:
        raise AssertionError("input() must NEVER be called when --json or non-TTY!")

    def _forbid_prompt(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise AssertionError("_prompt_interactive_answers() must NEVER be called!")

    monkeypatch.setattr(builtins, "input", _forbid_input)
    monkeypatch.setattr(suite_cli, "_prompt_interactive_answers", _forbid_prompt)

    # Case 1: `--json` even if stdin claims to be a TTY
    monkeypatch.setattr(suite_cli, "_stdin_is_tty", lambda: True)
    for argv in (["--json"], ["install", "--json"], ["install", "--dry-run", "--json"]):
        rc = suite_cli.main(argv, root_dir=root)
        assert rc == EXIT_INVALID_ANSWERS
        data, _ = _parse_json_stdout(capsys)
        assert data["ok"] is False
        assert data["status"] == "needs_answers"
        assert data["error_code"] == "interactive_tty_required"
        assert data["next_actions"] == ["Pass --answers <path> or --agent with .setup/answers.json"]

    # Case 2: Non-TTY stdin even WITHOUT `--json`
    monkeypatch.setattr(suite_cli, "_stdin_is_tty", lambda: False)
    for argv in ([], ["install"]):
        rc = suite_cli.main(argv, root_dir=root)
        assert rc == EXIT_INVALID_ANSWERS
        data, _ = _parse_json_stdout(capsys)
        assert data["ok"] is False
        assert data["status"] == "needs_answers"
        assert data["error_code"] == "interactive_tty_required"
        assert data["next_actions"] == ["Pass --answers <path> or --agent with .setup/answers.json"]


def test_json_error_envelopes_for_bad_commands_args_unknown_app_and_exceptions(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_mini_repo(tmp_path)

    # 1. Bad subcommand (with --json before or after)
    for argv in (
        ["not-a-command", "--json"],
        ["--json", "not-a-command"],
        ["--unknown-flag", "--json"],
        ["remove", "--json"],
        ["logs", "--json"],
        ["restore", "--json"],
        ["secrets", "bogus", "--json"],
        ["feedback", "bogus", "--json"],
        ["users", "--json"],
        ["install", "--port", "abc", "--json"],
    ):
        rc = suite_cli.main(argv, root_dir=root)
        assert rc != 0, f"Expected non-zero exit for {argv}"
        payload, err = _parse_json_stdout(capsys)
        assert err == "", f"Unexpected stderr for {argv}: {err!r}"
        assert payload["ok"] is False
        assert payload["status"] == "error"
        assert payload["error_code"] == "invalid_arguments"
        assert isinstance(payload["message"], str) and payload["message"]
        assert isinstance(payload["next_actions"], list) and payload["next_actions"]

    # 2. Unknown --app across subcommands
    for argv in (
        ["doctor", "--app", "nonexistent", "--no-runtime", "--json"],
        ["status", "--app", "nonexistent", "--json"],
        ["customize", "test-hooks", "--app", "nonexistent", "--json"],
        ["users", "list", "--app", "nonexistent", "--json"],
        ["logs", "nonexistent", "--json"],
        ["backup", "--app", "nonexistent", "--dry-run", "--json"],
    ):
        rc = suite_cli.main(argv, root_dir=root)
        assert rc != 0, f"Expected non-zero exit for {argv}"
        payload, err = _parse_json_stdout(capsys)
        assert err == ""
        assert payload["ok"] is False
        assert payload["status"] == "error"
        assert payload["error_code"] == "unknown_app"
        assert "nonexistent" in payload["message"]
        assert isinstance(payload["next_actions"], list) and payload["next_actions"]

    # 3. FileNotFoundError -> JSON envelope
    rc_fnf = suite_cli.main(
        ["customize", "inspect-csv", str(tmp_path / "missing.csv"), "--json"],
        root_dir=root,
    )
    assert rc_fnf != 0
    fnf_payload, _ = _parse_json_stdout(capsys)
    assert fnf_payload["ok"] is False
    assert fnf_payload["status"] == "error"
    assert fnf_payload["error_code"] == "file_not_found"

    # 4. subprocess.CalledProcessError -> JSON envelope
    def _boom_subproc(_root: Path) -> None:
        raise subprocess.CalledProcessError(7, ["docker", "build"], stderr="daemon stopped")

    monkeypatch.setattr(suite_cli, "build_agent_image", _boom_subproc)
    rc_sp = suite_cli.main(["build-image", "--json"], root_dir=root)
    assert rc_sp == 7
    sp_payload, _ = _parse_json_stdout(capsys)
    assert sp_payload["ok"] is False
    assert sp_payload["status"] == "error"
    assert sp_payload["error_code"] == "subprocess_error"
    assert "daemon stopped" in sp_payload["message"]

    # 5. Unexpected exception -> JSON envelope (never raw traceback!)
    def _boom_unexpected(_root: Path, **_kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("boom-internal")

    monkeypatch.setattr(suite_cli, "build_catalog_report", _boom_unexpected)
    rc_unexp = suite_cli.main(["catalog", "--json"], root_dir=root)
    assert rc_unexp != 0
    unexp_payload, err = _parse_json_stdout(capsys)
    assert err == ""
    assert unexp_payload["ok"] is False
    assert unexp_payload["status"] == "error"
    assert unexp_payload["error_code"] == "unexpected_error"
    assert "boom-internal" in unexp_payload["message"]


def test_secrets_status_start_and_default_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_mini_repo(tmp_path)

    # secrets status --json (real get_vault_status)
    rc = suite_cli.main(["secrets", "status", "--json"], root_dir=root)
    assert rc == EXIT_OK
    st, _ = _parse_json_stdout(capsys)
    assert st["ok"] is True
    assert st["status"] == "idle"
    assert st["status_file"].endswith("vault-status.json")

    # secrets start --app focus --port 8765 --no-browser --include-sentry --json
    start_calls: list[dict[str, Any]] = []

    def _fake_start(root_dir: Path, **kwargs: Any) -> dict[str, Any]:
        start_calls.append({"root_dir": root_dir, **kwargs})
        return {
            "status": "running",
            "url": "http://127.0.0.1:8765/vault/tok",
            "port": 8765,
            "pid": 4242,
            "expires_at": "2026-12-26T20:15:00Z",
            "status_file": str(root / ".setup" / "vault-status.json"),
            "apps": ["habits"],
            "headless": False,
        }

    monkeypatch.setattr(suite_cli, "start_detached_vault", _fake_start)
    rc_start = suite_cli.main(
        [
            "secrets",
            "start",
            "--app",
            "habits",
            "--port",
            "8765",
            "--no-browser",
            "--include-tiingo",
            "--include-youtube",
            "--include-tmdb",
            "--include-sentry",
            "--json",
        ],
        root_dir=root,
    )
    assert rc_start == EXIT_OK
    started, _ = _parse_json_stdout(capsys)
    assert started["ok"] is True
    assert started["status"] == "running"
    assert started["port"] == 8765
    assert start_calls[0]["apps"] == ["habits"]
    assert start_calls[0]["port"] == 8765
    assert start_calls[0]["open_browser"] is False
    assert start_calls[0]["include_tiingo"] is True
    assert start_calls[0]["include_youtube"] is True
    assert start_calls[0]["include_tmdb"] is True
    assert start_calls[0]["include_sentry"] is True

    # Default `secrets` without explicit action routes to `run`
    run_calls: list[dict[str, Any]] = []

    def _fake_run_secrets(root_dir: Path, **kwargs: Any) -> tuple[int, dict[str, Any]]:
        run_calls.append({"root_dir": root_dir, **kwargs})
        return EXIT_OK, {"status": "ok", "message": "Saved", "apps": kwargs["apps"]}

    monkeypatch.setattr(suite_cli, "run_agent_secrets", _fake_run_secrets)
    rc_run = suite_cli.main(
        ["secrets", "--app", "habits", "--port", "8766", "--no-browser", "--include-tmdb", "--include-sentry", "--json"],
        root_dir=root,
    )
    assert rc_run == EXIT_OK
    ran, _ = _parse_json_stdout(capsys)
    assert ran["ok"] is True
    assert ran["status"] == "ok"
    assert run_calls[0]["apps"] == ["habits"]
    assert run_calls[0]["open_browser"] is False
    assert run_calls[0]["include_tmdb"] is True
    assert run_calls[0]["include_sentry"] is True
    assert run_calls[0]["vault_runner"].keywords == {"port": 8766}


def test_status_and_process_ctl_subcommands(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_mini_repo(tmp_path)

    # No configured apps -> structured JSON error
    rc_empty = suite_cli.main(["status", "--json"], root_dir=root)
    assert rc_empty != 0
    empty_out, _ = _parse_json_stdout(capsys)
    assert empty_out["ok"] is False
    assert empty_out["status"] == "error"
    assert empty_out["error_code"] == "no_configured_apps"

    # Configure focus app locally -> real status_apps returns ok=True
    (root / "apps" / "habits" / ".env").write_text("HABITS_PORT=19130\n", encoding="utf-8")
    os.chmod(root / "apps" / "habits" / ".env", 0o600)
    monkeypatch.setattr("suite.process_ctl.detect_app_scope", lambda spec, **kw: "local")
    monkeypatch.setattr("suite.process_ctl.probe_local_healthz", lambda port, **kw: False)

    rc_st = suite_cli.main(["status", "--json"], root_dir=root)
    assert rc_st == EXIT_OK
    st_out, _ = _parse_json_stdout(capsys)
    assert st_out["ok"] is True
    assert st_out["status"] == "ok"
    assert st_out["apps"]["habits"]["scope"] == "local"
    assert st_out["apps"]["habits"]["running"] is False

    # logs focus --lines 15 --json (real logs_app on missing log file)
    rc_lg = suite_cli.main(["logs", "habits", "--lines", "15", "--json"], root_dir=root)
    assert rc_lg == EXIT_OK
    lg_out, _ = _parse_json_stdout(capsys)
    assert lg_out["ok"] is True
    assert lg_out["app"] == "habits"
    assert lg_out["lines"] == []

    # Wire start, stop, restart, reload, remove
    recorded: list[tuple[str, Any]] = []
    monkeypatch.setattr(
        suite_cli,
        "start_apps",
        lambda r, apps=None: (recorded.append(("start", apps)) or {"ok": True, "status": "ok", "apps": {}}),
    )
    monkeypatch.setattr(
        suite_cli,
        "stop_apps",
        lambda r, apps=None: (recorded.append(("stop", apps)) or {"ok": True, "status": "ok", "apps": {}}),
    )
    monkeypatch.setattr(
        suite_cli,
        "restart_apps",
        lambda r, apps=None: (recorded.append(("restart", apps)) or {"ok": True, "status": "ok", "apps": {}}),
    )
    monkeypatch.setattr(
        suite_cli,
        "reload_apps",
        lambda r, apps=None, *, health_timeout=5.0: (
            recorded.append(("reload", (apps, health_timeout))) or {"ok": True, "status": "ok", "apps": {}}
        ),
    )
    monkeypatch.setattr(
        suite_cli,
        "remove_apps",
        lambda r, apps, delete_data=False: (
            recorded.append(("remove", (apps, delete_data)))
            or {"ok": True, "status": "ok", "removed_apps": apps}
        ),
    )

    for argv in (
        ["start", "--app", "habits", "--json"],
        ["stop", "--app", "habits", "--json"],
        ["restart", "--app", "habits", "--json"],
        ["reload", "--app", "habits", "--health-timeout", "3.5", "--json"],
        ["remove", "--app", "habits", "--delete-data", "--json"],
    ):
        rc_op = suite_cli.main(argv, root_dir=root)
        assert rc_op == EXIT_OK
        out_op, _ = _parse_json_stdout(capsys)
        assert out_op["ok"] is True
        assert out_op["status"] == "ok"

    assert recorded == [
        ("start", ["habits"]),
        ("stop", ["habits"]),
        ("restart", ["habits"]),
        ("reload", (["habits"], 3.5)),
        ("remove", (["habits"], True)),
    ]


def test_feedback_list_and_resolve_local_mode_end_to_end(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_mini_repo(tmp_path)
    al_dir = tmp_path / "toolbox-state" / "allowlists"
    al_dir.mkdir(parents=True)
    (root / ".setup").mkdir(parents=True, exist_ok=True)
    (root / ".setup" / "answers.json").write_text(
        json.dumps({"hosting_mode": "local", "wake_mode": "none", "allowlist_dir": str(al_dir)}),
        encoding="utf-8",
    )

    # Even if remote env vars are set, `--local` must force local mode!
    monkeypatch.setenv("WAKE_HUB_URL", "https://wake.invalid")
    monkeypatch.setenv("SYNC_TOKEN", "should-not-be-used")
    monkeypatch.delenv("ALLOWLIST_DIR", raising=False)
    monkeypatch.delenv("FEEDBACK_OUTBOX_DIR", raising=False)
    monkeypatch.delenv("FEEDBACK_STORE_FILE", raising=False)

    outbox = al_dir.parent / "feedback-outbox"
    outbox.mkdir(parents=True)
    (outbox / "20261226T120000Z-spending-ev_cli1.json").write_text(
        json.dumps(
            {
                "event_id": "ev_cli1",
                "app_key": "spending",
                "category": "bug_or_parser",
                "severity": "high",
                "trigger": "user_request",
                "title": "Support Amex CSV header",
                "detail": "Amex CSV includes Card Member column.",
                "created_at": "2026-12-26T12:00:00Z",
            }
        ),
        encoding="utf-8",
    )

    # 1. Default `feedback --local --json` routes to `list` and ingests outbox
    rc_list = suite_cli.main(["feedback", "--local", "--json"], root_dir=root)
    assert rc_list == EXIT_OK
    listed, _ = _parse_json_stdout(capsys)
    assert listed["ok"] is True
    assert listed["status"] == "ok"
    assert listed["source"] == "local"
    assert len(listed["items"]) == 1
    item_id = listed["items"][0]["id"]
    assert listed["items"][0]["app_key"] == "spending"

    # 2. Explicit `feedback list` with all filter flags in `--local` mode
    rc_filt = suite_cli.main(
        [
            "feedback",
            "list",
            "--app",
            "spending",
            "--status",
            "open",
            "--category",
            "bug_or_parser",
            "--trigger",
            "user_request",
            "--limit",
            "5",
            "--local",
            "--json",
        ],
        root_dir=root,
    )
    assert rc_filt == EXIT_OK
    filtered, _ = _parse_json_stdout(capsys)
    assert filtered["ok"] is True
    assert [it["id"] for it in filtered["items"]] == [item_id]

    # 3. `feedback resolve <id> --status done --notes "..." --local --json`
    rc_res = suite_cli.main(
        [
            "feedback",
            "resolve",
            item_id,
            "--status",
            "done",
            "--notes",
            "Added Amex dialect",
            "--local",
            "--json",
        ],
        root_dir=root,
    )
    assert rc_res == EXIT_OK
    resolved, _ = _parse_json_stdout(capsys)
    assert resolved["ok"] is True
    assert resolved["status"] == "ok"
    assert resolved["source"] == "local"
    assert resolved["item"]["id"] == item_id
    assert resolved["item"]["status"] == "done"
    assert resolved["item"]["admin_notes"] == "Added Amex dialect"

    # 4. Confirm item is no longer open
    rc_after = suite_cli.main(["feedback", "list", "--status", "open", "--local", "--json"], root_dir=root)
    assert rc_after == EXIT_OK
    after, _ = _parse_json_stdout(capsys)
    assert after["items"] == []
    assert after["counts"]["open"] == 0

    # 5. Missing ID returns structured JSON error
    rc_miss = suite_cli.main(
        ["feedback", "resolve", "fb_does_not_exist", "--status", "done", "--local", "--json"],
        root_dir=root,
    )
    assert rc_miss != 0
    miss_out, _ = _parse_json_stdout(capsys)
    assert miss_out["ok"] is False
    assert miss_out["status"] == "error"
    assert miss_out["error_code"] == "not_found"


def test_customize_test_hooks_multi_app_and_inspect_csv(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _make_mini_repo(tmp_path)
    (root / "apps" / "spending-tracker" / "data" / "custom_parsers.py").write_text(
        "CUSTOM_CSV_DIALECTS = [{'name': 'amex', 'match': lambda c: True, 'parse_row': lambda r: None}]\n",
        encoding="utf-8",
    )
    (root / "apps" / "portfolio-planner" / "data" / "custom_broker_parsers.py").write_text(
        "CUSTOM_BROKER_CSV_PARSERS = [lambda b, f: None]\n",
        encoding="utf-8",
    )

    rc = suite_cli.main(
        ["customize", "test-hooks", "--app", "spending", "--app", "portfolio", "--json"],
        root_dir=root,
    )
    assert rc == EXIT_OK
    hooks_out, _ = _parse_json_stdout(capsys)
    assert hooks_out["ok"] is True
    assert hooks_out["status"] == "ok"
    assert set(hooks_out["hooks"].keys()) == {"spending", "portfolio"}
    assert hooks_out["hooks"]["spending"]["status"] == "ok"
    assert hooks_out["hooks"]["portfolio"]["status"] == "ok"

    csv_file = tmp_path / "sample.csv"
    csv_file.write_text(
        "Date,Description,Amount\n2026-01-02,PRIVATE MERCHANT,-12.34\n",
        encoding="utf-8",
    )
    rc_csv = suite_cli.main(["customize", "inspect-csv", str(csv_file), "--json"], root_dir=root)
    assert rc_csv == EXIT_OK
    csv_out, _ = _parse_json_stdout(capsys)
    assert csv_out["ok"] is True
    assert csv_out["status"] == "ok"
    assert csv_out["headers"] == ["Date", "Description", "Amount"]
    assert "PRIVATE MERCHANT" not in json.dumps(csv_out)


def test_users_backup_restore_update_and_subcommand_help(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_mini_repo(tmp_path)
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / "habits.json").write_text(
        json.dumps({"admins": ["admin@example.com"], "members": []}),
        encoding="utf-8",
    )
    focus_env = root / "apps" / "habits" / ".env"
    focus_env.write_text(
        f"ALLOWLIST_FILE={al_dir / 'habits.json'}\nADMIN_EMAILS=admin@example.com\n",
        encoding="utf-8",
    )
    os.chmod(focus_env, 0o600)

    # users list / add --email / remove --email
    rc_ul = suite_cli.main(["users", "list", "--app", "habits", "--json"], root_dir=root)
    assert rc_ul == EXIT_OK
    ul, _ = _parse_json_stdout(capsys)
    assert ul["ok"] is True
    assert ul["apps"]["habits"]["admins"] == ["admin@example.com"]

    rc_ua = suite_cli.main(
        ["users", "add", "--app", "habits", "--email", "fam@example.com", "--role", "member", "--json"],
        root_dir=root,
    )
    assert rc_ua == EXIT_OK
    ua, _ = _parse_json_stdout(capsys)
    assert ua["ok"] is True
    assert ua["apps"]["habits"]["members"] == ["fam@example.com"]

    rc_ur = suite_cli.main(
        ["users", "remove", "--app", "habits", "--email", "fam@example.com", "--json"],
        root_dir=root,
    )
    assert rc_ur == EXIT_OK
    ur, _ = _parse_json_stdout(capsys)
    assert ur["ok"] is True
    assert ur["apps"]["habits"]["members"] == []

    # backup + backup status + restore positional snapshot --dry-run --restore-overlay
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    bkp_dest = tmp_path / "bkp"
    rc_bkp = suite_cli.main(
        ["backup", "--app", "habits", "--backend", "local", "--target", str(bkp_dest), "--force", "--json"],
        root_dir=root,
    )
    assert rc_bkp == EXIT_OK
    bkp_out, _ = _parse_json_stdout(capsys)
    assert bkp_out["ok"] is True
    assert bkp_out["status"] == "ok"

    rc_bkp_st = suite_cli.main(["backup", "status", "--json"], root_dir=root)
    assert rc_bkp_st == EXIT_OK
    bkp_st, _ = _parse_json_stdout(capsys)
    assert bkp_st["ok"] is True
    assert bkp_st["last_backup"] is not None

    # Restore using positional snapshot argument with --restore-overlay --dry-run
    run_backup(root, backend="local", target=str(bkp_dest), apps=["habits"])
    rc_rst = suite_cli.main(
        [
            "restore",
            str(bkp_dest),
            "--app",
            "habits",
            "--backend",
            "local",
            "--restore-overlay",
            "--dry-run",
            "--json",
        ],
        root_dir=root,
    )
    assert rc_rst == EXIT_OK
    rst_out, _ = _parse_json_stdout(capsys)
    assert rst_out["ok"] is True
    assert rst_out["status"] == "verified_dry_run"
    assert "overlay_available" in rst_out

    # update --skip-pull --skip-backup --json
    update_seen: list[dict[str, Any]] = []
    monkeypatch.setattr(
        suite_cli,
        "run_update",
        lambda r, **kw: (update_seen.append(kw) or {"ok": True, "status": "ok", "steps": [], "apps": {}}),
    )
    rc_upd = suite_cli.main(
        ["update", "--app", "habits", "--skip-pull", "--skip-backup", "--json"],
        root_dir=root,
    )
    assert rc_upd == EXIT_OK
    upd_out, _ = _parse_json_stdout(capsys)
    assert upd_out["ok"] is True
    assert update_seen == [
        {"apps": ["habits"], "skip_backup": True, "skip_pull": True, "restart_services": True}
    ]

    # Every top-level subcommand supports `--help` cleanly
    for cmd in (
        "catalog",
        "schema",
        "install",
        "secrets",
        "doctor",
        "users",
        "start",
        "stop",
        "restart",
        "reload",
        "status",
        "logs",
        "remove",
        "build-image",
        "backup",
        "restore",
        "update",
        "customize",
        "feedback",
        "scaffold",
        "test",
        "dev",
        "wake-setup",
        "push-setup",
        "deploy",
    ):
        rc_h = suite_cli.main([cmd, "--help"], root_dir=root)
        assert rc_h == 0
        help_text = capsys.readouterr().out
        assert f"./setup.sh {cmd}" in help_text


def test_phase2_cli_commands_scaffold_test_dev_wake_push_and_customize_loop(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_mini_repo(tmp_path)

    # 1. scaffold <key> --name "..." --json
    rc_sc = suite_cli.main(
        ["scaffold", "meals", "--name", "Meal Planner", "--tagline", "Weekly menus", "--json"],
        root_dir=root,
    )
    assert rc_sc == EXIT_OK
    sc_out, _ = _parse_json_stdout(capsys)
    assert sc_out["ok"] is True
    assert sc_out["key"] == "meals"
    assert sc_out["port"] == 8220
    assert sc_out["path"] == "apps-local/meals"
    assert (root / "apps-local" / "meals" / "app" / "main.py").is_file()
    assert (root / "catalog.local.json").is_file()

    # 2. dev <app> --dry-run --json
    rc_dev = suite_cli.main(
        ["dev", "meals", "--ephemeral", "--email", "tester@example.com", "--dry-run", "--json"],
        root_dir=root,
    )
    assert rc_dev == EXIT_OK
    dev_out, _ = _parse_json_stdout(capsys)
    assert dev_out["ok"] is True
    assert dev_out["app"] == "meals"
    assert dev_out["ephemeral"] is True
    assert dev_out["email"] == "tester@example.com"

    # 3. wake-setup & push-setup --json (never print secrets!)
    sync_env = tmp_path / "wake-sync.env"
    rc_wk = suite_cli.main(
        ["wake-setup", "--write-sync-env", str(sync_env), "--json"],
        root_dir=root,
    )
    assert rc_wk == EXIT_OK
    wk_out, _ = _parse_json_stdout(capsys)
    assert wk_out["ok"] is True
    assert wk_out["sync_token_written"] is True
    assert sync_env.is_file()
    sync_token = [
        ln.split("=", 1)[1]
        for ln in sync_env.read_text(encoding="utf-8").splitlines()
        if ln.startswith("SYNC_TOKEN=")
    ][0]
    assert sync_token not in json.dumps(wk_out)

    push_env = tmp_path / "push-secrets.env"
    rc_ps = suite_cli.main(
        ["push-setup", "--write-env", str(push_env), "--json"],
        root_dir=root,
    )
    assert rc_ps == EXIT_OK
    ps_out, _ = _parse_json_stdout(capsys)
    assert ps_out["ok"] is True
    assert ps_out["secrets_written"] is True
    assert ps_out["vapid_public_key"]
    raw_push_env = push_env.read_text(encoding="utf-8")
    for line in raw_push_env.splitlines():
        if line.startswith(("VAPID_PRIVATE_KEY=", "PUSH_API_TOKEN=")):
            assert line.split("=", 1)[1] not in json.dumps(ps_out)

    # 4. test --app meals --skip-root --skip-core --json (delegates to run_suite_tests)
    seen_test_args: list[dict[str, Any]] = []

    def _fake_suite_tests(r: Path, **kw: Any) -> dict[str, Any]:
        seen_test_args.append(kw)
        return {"ok": True, "status": "ok", "summary": {"passed": 3, "failed": 0, "skipped": 0}, "targets": {}}

    monkeypatch.setattr(suite_cli, "run_suite_tests", _fake_suite_tests)
    rc_t = suite_cli.main(["test", "--app", "meals", "--skip-root", "--skip-core", "--json"], root_dir=root)
    assert rc_t == EXIT_OK
    t_out, _ = _parse_json_stdout(capsys)
    assert t_out["ok"] is True
    assert seen_test_args == [
        {"app_keys": ["meals"], "include_root": False, "include_core": False, "strict": False}
    ]

    seen_test_args.clear()
    rc_ts = suite_cli.main(["test", "--strict", "--app", "meals", "--skip-root", "--skip-core", "--json"], root_dir=root)
    assert rc_ts == EXIT_OK
    ts_out, _ = _parse_json_stdout(capsys)
    assert ts_out["ok"] is True
    assert seen_test_args == [
        {"app_keys": ["meals"], "include_root": False, "include_core": False, "strict": True}
    ]

    # 5. customize dry-run / scaffold / apply-config CLI dispatch
    csv_file = tmp_path / "sample.csv"
    csv_file.write_text("Date,Description,Amount\n2026-01-01,Test,-10.00\n", encoding="utf-8")
    monkeypatch.setattr(
        suite_cli,
        "dry_run_csv_parser",
        lambda r, k, p: {"ok": True, "status": "ok", "app": k, "dialect": "generic_csv", "row_count": 1},
    )
    rc_dr = suite_cli.main(["customize", "dry-run", "--app", "spending", str(csv_file), "--json"], root_dir=root)
    assert rc_dr == EXIT_OK
    dr_out, _ = _parse_json_stdout(capsys)
    assert dr_out["ok"] is True
    assert dr_out["app"] == "spending"

    rc_cs = suite_cli.main(
        ["customize", "scaffold", "spending", str(csv_file), "--name", "demo_card", "--json"],
        root_dir=root,
    )
    assert rc_cs == EXIT_OK
    cs_out, _ = _parse_json_stdout(capsys)
    assert cs_out["ok"] is True
    assert cs_out["parser_name"] == "demo_card"

    cfg_file = tmp_path / "cfg.json"
    cfg_file.write_text(json.dumps({"settings": {"llc_label": "Consulting"}}), encoding="utf-8")
    rc_ac = suite_cli.main(
        ["customize", "apply-config", "--app", "spending", str(cfg_file), "--dry-run", "--json"],
        root_dir=root,
    )
    assert rc_ac == EXIT_OK
    ac_out, _ = _parse_json_stdout(capsys)
    assert ac_out["ok"] is True
    assert ac_out["status"] == "dry_run"
