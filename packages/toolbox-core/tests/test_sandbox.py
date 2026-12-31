from __future__ import annotations

import os
import stat
from pathlib import Path
from typing import Any

import pytest

import toolbox_core
from toolbox_core.config import find_monorepo_root
from toolbox_core.sandbox import (
    KEEP_AWAKE_LABEL,
    RESTRICTED_DEFAULT_APPS,
    StreamingProposalSanitizer,
    build_docker_sandbox_args,
    load_suite_feedback,
    normalize_usage,
    prepare_isolated_oauth_dir,
    resolve_egress_mode,
    summarize_tool_step,
    write_private_env_file,
)


def test_prepare_isolated_oauth_dir_copies_creds_not_db(tmp_path: Path) -> None:
    src = tmp_path / "src-gemini"
    (src / "antigravity-cli").mkdir(parents=True)
    (src / "config").mkdir(parents=True)

    # Top-level Gemini OAuth & settings files.
    (src / "oauth_creds.json").write_text('{"token":"fake"}', encoding="utf-8")
    (src / "google_accounts.json").write_text('{"active":"a@example.com"}', encoding="utf-8")
    (src / "settings.json").write_text('{"theme":"dark"}', encoding="utf-8")

    # Antigravity CLI creds & config files.
    (src / "antigravity-cli" / "antigravity-oauth-token-unified").write_text("tok", encoding="utf-8")
    (src / "config" / "config.json").write_text("{}", encoding="utf-8")

    # Files that MUST NOT be copied (contention sources).
    (src / "conversation_summaries.db").write_text("sqlite", encoding="utf-8")
    (src / "antigravity-cli" / "conversation_summaries.db").write_text("sqlite", encoding="utf-8")
    (src / "antigravity-cli" / "cli.log").write_text("log", encoding="utf-8")

    dst = tmp_path / "isolated"
    out = prepare_isolated_oauth_dir(src, dst)
    assert out == dst

    assert (dst / "oauth_creds.json").is_file()
    assert stat.S_IMODE((dst / "oauth_creds.json").stat().st_mode) == 0o600
    assert (dst / "google_accounts.json").is_file()
    assert (dst / "settings.json").is_file()
    assert (dst / "antigravity-cli" / "antigravity-oauth-token-unified").is_file()
    assert (
        stat.S_IMODE((dst / "antigravity-cli" / "antigravity-oauth-token-unified").stat().st_mode)
        == 0o600
    )
    assert (dst / "config" / "config.json").is_file()

    assert not (dst / "conversation_summaries.db").exists()
    assert not (dst / "antigravity-cli" / "conversation_summaries.db").exists()
    assert not (dst / "antigravity-cli" / "cli.log").exists()


def test_load_suite_feedback(tmp_path: Path) -> None:
    root = find_monorepo_root(Path(__file__))
    assert root is not None
    mod = load_suite_feedback(root)
    assert mod is not None
    assert callable(getattr(mod, "ingest_turn_feedback", None))

    # Graceful fallback when suite/feedback.py does not exist.
    assert load_suite_feedback(tmp_path) is None


def test_build_docker_sandbox_args_labels_overrides_and_sandbox_bin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TOOLBOX_SANDBOX_MEMORY", raising=False)
    monkeypatch.delenv("TOOLBOX_SANDBOX_CPUS", raising=False)
    monkeypatch.delenv("TOOLBOX_SANDBOX_PIDS_LIMIT", raising=False)

    missing_bin = tmp_path / "no-sandbox-bin"
    cmd = build_docker_sandbox_args(
        container_name="app-run-demo-1",
        image="study-agent:latest",
        network="study_sandbox_net",
        memory="1g",
        cpus="1.0",
        pids_limit=128,
        extra_labels={"toolbox.app": "demo", "wake-hub.keep-awake": "false"},
        mounts=[(tmp_path / "ws", "/workspace"), (tmp_path / "ro", "/data", "ro")],
        env={"FOO": "bar"},
        sandbox_bin_dir=missing_bin,
    )
    assert cmd[:6] == ["docker", "run", "--rm", "--init", "--name", "app-run-demo-1"]
    assert KEEP_AWAKE_LABEL in cmd
    assert "wake-hub.keep-awake=false" not in cmd
    assert "toolbox.app=demo" in cmd
    assert "--memory=1g" in cmd
    assert "--cpus=1.0" in cmd
    assert "--pids-limit=128" in cmd
    assert "--cap-drop=ALL" in cmd
    assert "--security-opt=no-new-privileges" in cmd
    assert f"{tmp_path / 'ws'}:/workspace" in cmd
    assert f"{tmp_path / 'ro'}:/data:ro" in cmd
    assert "FOO=bar" in cmd
    assert cmd[-1] == "study-agent:latest"
    assert not any("/usr/local/toolbox-bin" in arg for arg in cmd)

    # Env overrides win over explicit args, and existing sandbox-bin dir is mounted :ro!
    existing_bin = tmp_path / "sandbox-bin"
    existing_bin.mkdir()
    monkeypatch.setenv("TOOLBOX_SANDBOX_MEMORY", "4g")
    monkeypatch.setenv("TOOLBOX_SANDBOX_CPUS", "2.5")
    monkeypatch.setenv("TOOLBOX_SANDBOX_PIDS_LIMIT", "512")

    cmd2 = build_docker_sandbox_args(
        container_name="app-run-demo-2",
        image="study-agent:latest",
        network="study_sandbox_net",
        memory="1g",
        cpus="1.0",
        pids_limit=128,
        sandbox_bin_dir=existing_bin,
    )
    assert "--memory=4g" in cmd2
    assert "--cpus=2.5" in cmd2
    assert "--pids-limit=512" in cmd2
    assert f"{existing_bin}:/usr/local/toolbox-bin:ro" in cmd2


def test_streaming_proposal_sanitizer_zero_leak_cumulative_and_incremental() -> None:
    full = (
        "Here is your summary.\n\n"
        "```spending-proposal\n"
        '{"proposal_type": "create_rule", "title": "Rule for Whole Foods", "payload": {"pattern": "WHOLEFDS"}}\n'
        "```\n\n"
        "Let me know if you want another rule."
    )

    # Cumulative snapshot mode never leaks fence or JSON at any byte boundary.
    san = StreamingProposalSanitizer("spending-proposal")
    saw_building = False
    saw_title = False
    for cut in range(1, len(full) + 1):
        safe, ev = san.feed_snapshot(full[:cut])
        assert "spending-proposal" not in safe.lower()
        assert '"proposal_type"' not in safe
        assert '"WHOLEFDS"' not in safe
        assert not safe.endswith("`")
        if ev and ev.get("building"):
            saw_building = True
            if "Rule for Whole Foods" in ev.get("titles", []):
                saw_title = True

    assert saw_building
    assert saw_title
    cleaned = san.finalize(full)
    assert "Here is your summary." in cleaned
    assert "Let me know if you want another rule." in cleaned
    assert "spending-proposal" not in cleaned

    # Incremental chunk mode preserves normal code fences and flushes cleanly.
    inc = StreamingProposalSanitizer("spending-proposal")
    out_parts: list[str] = []
    sample_code = "Run:\n```python\nprint(123)\n```"
    for ch in sample_code:
        delta, ev = inc.feed_chunk(ch)
        assert ev is None
        out_parts.append(delta)
    out_parts.append(inc.flush_chunk())
    assert "".join(out_parts) == sample_code

    # False-alarm prefix transitions building True -> False cleanly.
    fp = StreamingProposalSanitizer("spending-proposal")
    _, ev1 = fp.feed_snapshot("Note:\n```spend")
    assert ev1 == {"building": True, "count": 1, "titles": []}
    safe2, ev2 = fp.feed_snapshot("Note:\n```spend_notes\nhello\n```\nDone.")
    assert ev2 == {"building": False, "count": 0, "titles": []}
    assert "```spend_notes\nhello\n```" in safe2
    assert "Done." in fp.finalize()


def test_summarize_tool_step_and_normalize_usage() -> None:
    step = summarize_tool_step(
        {
            "step_index": 2,
            "state": "DONE",
            "duration_seconds": 1.234,
            "tool_info": {
                "name": "run_command",
                "parameters": {"CommandLine": "python3 query.py"},
            },
        }
    )
    assert step == {
        "index": 2,
        "state": "DONE",
        "tool": "run_command",
        "detail": "python3 query.py",
        "duration": 1.23,
        "has_error": False,
    }
    assert normalize_usage({"input_tokens": 10, "output_tokens": 5, "cache_read_tokens": 3}) == {
        "input_tokens": 10,
        "output_tokens": 5,
        "cached_tokens": 3,
    }


def test_write_private_env_file_atomic_0600_and_refuses_overwrite_or_symlink(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_calls: list[tuple[int, int]] = []
    fchmod_calls: list[int] = []
    real_open = os.open
    real_fchmod = os.fchmod

    def _spy_open(path: Any, flags: int, mode: int = 0o777, *args: Any, **kwargs: Any) -> int:
        open_calls.append((flags, mode))
        return real_open(path, flags, mode, *args, **kwargs)

    def _spy_fchmod(fd: int, mode: int) -> None:
        fchmod_calls.append(mode)
        real_fchmod(fd, mode)

    monkeypatch.setattr("toolbox_core.sandbox.os.open", _spy_open)
    monkeypatch.setattr("toolbox_core.sandbox.os.fchmod", _spy_fchmod)

    env_path = tmp_path / "nested" / "proxy.env"
    out = write_private_env_file(env_path, {"HTTPS_PROXY": "http://u:p@127.0.0.1:38101", "FOO": "bar"})
    assert out == env_path
    assert stat.S_IMODE(env_path.stat().st_mode) == 0o600
    assert env_path.read_text(encoding="utf-8") == "HTTPS_PROXY=http://u:p@127.0.0.1:38101\nFOO=bar\n"

    assert len(open_calls) == 1
    flags, mode = open_calls[0]
    assert (flags & (os.O_WRONLY | os.O_CREAT | os.O_EXCL)) == (os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    assert mode == 0o600
    assert fchmod_calls == [0o600]

    # Refuses existing file (O_EXCL)
    with pytest.raises(FileExistsError):
        write_private_env_file(env_path, {"A": "1"})

    # Refuses pre-existing symlink
    target_real = tmp_path / "victim.txt"
    target_real.write_text("keep", encoding="utf-8")
    link_path = tmp_path / "link.env"
    link_path.symlink_to(target_real)
    with pytest.raises(FileExistsError):
        write_private_env_file(link_path, {"A": "1"})
    assert target_real.read_text(encoding="utf-8") == "keep"


def test_resolve_egress_mode_risk_tiered_precedence_and_exports(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert RESTRICTED_DEFAULT_APPS == frozenset({"spending", "portfolio", "health", "giving"})
    assert "RESTRICTED_DEFAULT_APPS" in toolbox_core.__all__
    assert toolbox_core.RESTRICTED_DEFAULT_APPS == RESTRICTED_DEFAULT_APPS

    open_apps = (
        "study",
        "travel",
        "learn",
        "radar",
        "picks",
        "language",
        "decisions",
        "schedule",
        "habits",
    )
    for var in (
        "TOOLBOX_SANDBOX_EGRESS",
        "SPENDING_SANDBOX_EGRESS",
        "PORTFOLIO_SANDBOX_EGRESS",
        "HEALTH_SANDBOX_EGRESS",
        "GIVING_SANDBOX_EGRESS",
        "LEARN_SANDBOX_EGRESS",
        "CUSTOM_APP_SANDBOX_EGRESS",
    ):
        monkeypatch.delenv(var, raising=False)

    # Backward compatibility: no app_key defaults to "open" unless TOOLBOX_SANDBOX_EGRESS is set.
    assert resolve_egress_mode(None, platform="linux") == "open"
    assert resolve_egress_mode(None, platform="darwin") == "open"

    # Option 3B risk-tiered Linux defaults: 4 PII apps -> restricted, 9 other apps -> open.
    for app in RESTRICTED_DEFAULT_APPS:
        assert resolve_egress_mode(None, app_key=app, platform="linux") == "restricted"
        assert resolve_egress_mode(None, app_key=app, platform="darwin") == "open"
        assert resolve_egress_mode(None, app_key=app, platform="win32") == "open"

    for app in open_apps:
        assert resolve_egress_mode(None, app_key=app, platform="linux") == "open"
        assert resolve_egress_mode(None, app_key=app, platform="darwin") == "open"

    # Precedence 3: global TOOLBOX_SANDBOX_EGRESS overrides platform default.
    monkeypatch.setenv("TOOLBOX_SANDBOX_EGRESS", "open")
    assert resolve_egress_mode(None, app_key="spending", platform="linux") == "open"
    monkeypatch.setenv("TOOLBOX_SANDBOX_EGRESS", "restricted")
    assert resolve_egress_mode(None, app_key="learn", platform="linux") == "restricted"
    assert resolve_egress_mode(None, platform="darwin") == "restricted"

    # Precedence 2: per-app <PREFIX>_SANDBOX_EGRESS beats global TOOLBOX_SANDBOX_EGRESS.
    monkeypatch.setenv("SPENDING_SANDBOX_EGRESS", "open")
    assert resolve_egress_mode(None, app_key="spending", platform="linux") == "open"
    monkeypatch.setenv("TOOLBOX_SANDBOX_EGRESS", "open")
    monkeypatch.setenv("LEARN_SANDBOX_EGRESS", "restricted")
    assert resolve_egress_mode(None, app_key="learn", platform="linux") == "restricted"
    monkeypatch.setenv("CUSTOM_APP_SANDBOX_EGRESS", "restricted")
    assert resolve_egress_mode(None, app_key="demo", env_prefix="CUSTOM_APP", platform="linux") == "restricted"

    # Precedence 1: explicit egress_mode argument always wins.
    assert resolve_egress_mode("restricted", app_key="spending", platform="linux") == "restricted"
    assert resolve_egress_mode("open", app_key="learn", platform="linux") == "open"


def test_build_docker_sandbox_args_read_only_rootfs_and_escape_hatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TOOLBOX_SANDBOX_READ_ONLY", raising=False)
    monkeypatch.delenv("TOOLBOX_SANDBOX_EGRESS", raising=False)

    # Open mode defaults to writable rootfs (no --read-only).
    open_cmd = build_docker_sandbox_args(
        container_name="app-run-open-1",
        image="study-agent:latest",
        network="study_sandbox_net",
        egress_mode="open",
        sandbox_bin_dir=tmp_path / "none",
    )
    assert "--read-only" not in open_cmd
    assert not any(arg.startswith("/var/tmp:") for arg in open_cmd)

    # Restricted mode defaults to --read-only + /var/tmp tmpfs + safe temp env vars.
    strict_cmd = build_docker_sandbox_args(
        container_name="app-run-strict-1",
        image="study-agent:latest",
        network="study_sandbox_net",
        egress_mode="restricted",
        env={"MPLCONFIGDIR": "/workspace/.custom-mpl"},
        sandbox_bin_dir=tmp_path / "none",
    )
    assert "--read-only" in strict_cmd
    assert "/var/tmp:rw,noexec,nosuid,size=64m" in strict_cmd
    # Explicit caller env wins via setdefault; remaining safe temp env vars are injected.
    assert "MPLCONFIGDIR=/workspace/.custom-mpl" in strict_cmd
    assert "MPLCONFIGDIR=/tmp/mpl" not in strict_cmd
    for expected_env in (
        "XDG_CONFIG_HOME=/tmp/xdg-config",
        "XDG_CACHE_HOME=/tmp/xdg-cache",
        "XDG_DATA_HOME=/tmp/xdg-data",
        "XDG_STATE_HOME=/tmp/xdg-state",
        "npm_config_cache=/tmp/npm-cache",
        "PYTHONDONTWRITEBYTECODE=1",
    ):
        assert expected_env in strict_cmd

    # Instant escape hatch TOOLBOX_SANDBOX_READ_ONLY=0 disables --read-only even in restricted mode or read_only=True.
    monkeypatch.setenv("TOOLBOX_SANDBOX_READ_ONLY", "0")
    escaped_cmd = build_docker_sandbox_args(
        container_name="app-run-strict-2",
        image="study-agent:latest",
        network="study_sandbox_net",
        egress_mode="restricted",
        read_only=True,
        sandbox_bin_dir=tmp_path / "none",
    )
    assert "--read-only" not in escaped_cmd
    assert not any(arg.startswith("/var/tmp:") for arg in escaped_cmd)
    assert "PYTHONDONTWRITEBYTECODE=1" not in escaped_cmd

    # TOOLBOX_SANDBOX_READ_ONLY=1 enables --read-only even in open mode.
    monkeypatch.setenv("TOOLBOX_SANDBOX_READ_ONLY", "1")
    forced_ro = build_docker_sandbox_args(
        container_name="app-run-open-ro",
        image="study-agent:latest",
        network="study_sandbox_net",
        egress_mode="open",
        sandbox_bin_dir=tmp_path / "none",
    )
    assert "--read-only" in forced_ro
    assert "MPLCONFIGDIR=/tmp/mpl" in forced_ro

    # Explicit read_only=True/False works when env var is unset.
    monkeypatch.delenv("TOOLBOX_SANDBOX_READ_ONLY", raising=False)
    explicit_on = build_docker_sandbox_args(
        container_name="app-run-open-explicit",
        image="study-agent:latest",
        network="study_sandbox_net",
        egress_mode="open",
        read_only=True,
        sandbox_bin_dir=tmp_path / "none",
    )
    assert "--read-only" in explicit_on
    explicit_off = build_docker_sandbox_args(
        container_name="app-run-strict-explicit",
        image="study-agent:latest",
        network="study_sandbox_net",
        egress_mode="restricted",
        read_only=False,
        sandbox_bin_dir=tmp_path / "none",
    )
    assert "--read-only" not in explicit_off
