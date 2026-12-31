"""Tests for `./setup.sh share-setup` and `share_host` / `share_kv_id` in `.setup/deploy.json`."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from suite.deploy_config import (
    DeployConfigError,
    build_deploy_commands,
    save_deploy_config,
)
from suite.dev_tools import run_share_setup

REPO_ROOT = Path(__file__).resolve().parents[1]


def _seed_minimal_repo(root: Path) -> None:
    shutil.copy2(REPO_ROOT / "catalog.json", root / "catalog.json")
    (root / "apps" / "decisions").mkdir(parents=True)
    (root / "apps" / "picks").mkdir(parents=True)
    (root / "apps" / "radar").mkdir(parents=True)
    (root / "apps" / "decisions" / ".env").write_text("DECISIONS_ORIGIN=https://decisions.example.com\n", encoding="utf-8")
    (root / "apps" / "picks" / ".env").write_text("PICKS_ORIGIN=https://picks.example.com\n", encoding="utf-8")
    (root / "apps" / "radar" / ".env").write_text("RADAR_ORIGIN=https://radar.example.com\n", encoding="utf-8")


def test_deploy_config_accepts_share_host_and_share_kv_id(tmp_path: Path) -> None:
    _seed_minimal_repo(tmp_path)
    saved = save_deploy_config(
        tmp_path,
        {
            "cloudflare_worker_name": "demo-worker",
            "cloudflare_zone": "example.com",
            "wake_url": "https://wake.example.com",
            "push_kv_id": "a" * 32,
            "share_host": "PUBLIC.EXAMPLE.COM.",
            "share_kv_id": "b" * 32,
        },
    )
    assert saved["share_host"] == "public.example.com"
    assert saved["share_kv_id"] == "b" * 32

    cmd_info = build_deploy_commands(tmp_path, probe_gce_metadata=False)
    assert cmd_info["worker_deploy_ready"] is True
    assert "SHARE_HOST=public.example.com" in cmd_info["worker_deploy"]
    assert f"SHARE_KV_ID={'b' * 32}" in cmd_info["worker_deploy"]

    with pytest.raises(DeployConfigError, match="bare hostname"):
        save_deploy_config(tmp_path, {"share_host": "https://public.example.com"})


def test_run_share_setup_generates_0600_secret_and_applies_to_apps(tmp_path: Path) -> None:
    _seed_minimal_repo(tmp_path)
    save_deploy_config(
        tmp_path,
        {
            "cloudflare_worker_name": "demo-worker",
            "cloudflare_zone": "example.com",
            "wake_url": "https://wake.example.com",
            "push_kv_id": "a" * 32,
        },
    )

    dry = run_share_setup(tmp_path, all_apps=True, dry_run=True)
    assert dry["ok"] is True
    assert dry["share_apps"] == ["decisions", "picks", "radar"]
    assert dry["share_host"] == "public.example.com"
    assert dry["secrets_written"] is False
    assert not (tmp_path / ".setup" / "share-secrets.env").exists()

    res = run_share_setup(tmp_path, all_apps=True, apply_apps=True, dry_run=False)
    assert res["ok"] is True
    assert res["secrets_written"] is True
    assert res["applied_apps"] == ["decisions", "picks", "radar"]
    secret_file = tmp_path / ".setup" / "share-secrets.env"
    assert secret_file.is_file()
    assert (secret_file.stat().st_mode & 0o777) == 0o600

    # Token is never echoed in JSON payload
    token_line = [
        line for line in secret_file.read_text(encoding="utf-8").splitlines()
        if line.startswith("SHARE_API_TOKEN=")
    ][0]
    token_val = token_line.split("=", 1)[1].strip()
    assert len(token_val) == 64
    assert token_val not in json.dumps(res)

    # All three app .env files received SHARE_API_TOKEN
    assert f"SHARE_API_TOKEN={token_val}" in (tmp_path / "apps" / "decisions" / ".env").read_text(encoding="utf-8")
    assert f"SHARE_API_TOKEN={token_val}" in (tmp_path / "apps" / "picks" / ".env").read_text(encoding="utf-8")
    assert f"SHARE_API_TOKEN={token_val}" in (tmp_path / "apps" / "radar" / ".env").read_text(encoding="utf-8")

    # Idempotent re-run reuses the same token
    res2 = run_share_setup(tmp_path, all_apps=True, dry_run=False)
    assert res2["secrets_reused"] is True
    assert token_val in secret_file.read_text(encoding="utf-8")
