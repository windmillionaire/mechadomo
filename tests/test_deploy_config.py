"""Tests for `.setup/deploy.json` registry, secret checks, discovery, ops/dev/backup integration, and CLI."""

from __future__ import annotations

import io
import json
import shutil
import stat
import subprocess
import urllib.error
from pathlib import Path
from typing import Any

import pytest

import suite.__main__ as suite_cli
import suite.deploy_config as deploy_config
from suite.agent_mode import EXIT_INVALID_ANSWERS, EXIT_OK
from suite.backup import run_backup, run_restore, stage_backup
from suite.catalog import load_catalog
from suite.deploy_config import (
    DeployConfigError,
    build_deploy_commands,
    deploy_config_path,
    discover_deploy_config,
    init_deploy_config,
    load_deploy_config,
    save_deploy_config,
)
from suite.dev_tools import run_push_setup, run_wake_setup
from suite.ops_render import render_ops_files

REPO_ROOT = Path(__file__).resolve().parents[1]

VALID_KV_ID = "0123456789abcdef0123456789abcdef"
VALID_TUNNEL_UUID = "11111111-2222-3333-4444-555555555555"


def _make_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO_ROOT / "catalog.json", root / "catalog.json")
    (root / "host").mkdir()
    (root / "host" / "setup-firewall.sh").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (root / "host" / "allowlist_sync.py").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
    (root / "host" / "devbox-idle-shutdown").write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    return root


def _isolate_host_probes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Prevent tests from ever reading real host /etc/cloudflared/config.yml or live GCE metadata."""
    monkeypatch.setattr(
        deploy_config,
        "DEFAULT_CLOUDFLARED_SYSTEM_CONFIG",
        tmp_path / "no-such-cloudflared.yml",
    )
    monkeypatch.setattr(deploy_config, "_probe_gce_metadata", lambda timeout=0.5: {})


def _parse_json_stdout(capsys: pytest.CaptureFixture[str]) -> tuple[dict[str, Any], str]:
    captured = capsys.readouterr()
    assert captured.out.strip(), f"Expected JSON stdout, got empty (stderr={captured.err!r})"
    return json.loads(captured.out), captured.err


def test_secret_rejection_and_explicit_resource_id_allowlist(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_host_probes(monkeypatch, tmp_path)
    root = _make_repo(tmp_path)

    # 1. Valid non-secret resource IDs (32-char hex push_kv_id, UUID cloudflared_tunnel_id, Secret Manager names)
    saved = save_deploy_config(
        root,
        {
            "gcp_project": "demo-toolbox-proj",
            "cloud_run_service": "study-studio-wake",
            "cloud_run_region": "us-central1",
            "gcs_bucket": "demo-toolbox-wake-hub",
            "gce_vm_name": "devbox",
            "gce_zone": "us-central1-a",
            "sync_token_secret_name": "wake-hub-sync-token",
            "app_secret_name": "wake-hub-app-secret",
            "cloudflare_worker_name": "custom-wake-router",
            "cloudflare_zone": "MyBox.Example.COM.",
            "wake_url": "https://wake.mybox.example.com/",
            "push_kv_id": VALID_KV_ID,
            "vapid_subject": "mailto:ops@mybox.example.com",
            "cloudflared_tunnel_id": VALID_TUNNEL_UUID,
            "notes": "Deployed from admin workstation",
        },
    )
    cfg_path = deploy_config_path(root)
    assert cfg_path.is_file()
    assert stat.S_IMODE(cfg_path.stat().st_mode) == 0o600
    assert saved["cloudflare_zone"] == "mybox.example.com"
    assert saved["wake_url"] == "https://wake.mybox.example.com"
    assert saved["push_kv_id"] == VALID_KV_ID
    assert saved["cloudflared_tunnel_id"] == VALID_TUNNEL_UUID
    assert load_deploy_config(root) == saved

    # 2. Reject secret-like unknown keys
    for bad_key in (
        "API_KEY",
        "GEMINI_API_KEY",
        "APP_SECRET_KEY",
        "SYNC_TOKEN",
        "VAPID_PRIVATE_KEY",
        "DB_PASSWORD",
        "GOOGLE_OAUTH_CLIENT_ID",
        "SENTRY_DSN",
        "unknown_random_key",
    ):
        with pytest.raises(DeployConfigError):
            save_deploy_config(root, {bad_key: "some-value"})

    # 3. Reject secret-looking values inside allowed fields
    secret_values = (
        ("notes", "AIzaSyFakeKeyValue1234567890abcdef"),
        ("gcp_project", "AIzaSyAnotherFakeKey9876543210"),
        ("notes", "GOCSPX-fakeOAuthClientSecret12345"),
        ("notes", "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADAN\n-----END PRIVATE KEY-----"),
        ("notes", "-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----"),
        ("notes", "https://abc123@o12345.ingest.sentry.io/67890"),
        ("notes", "123456789012-abc123def.apps.googleusercontent.com"),
        ("sync_token_secret_name", "a" * 64),
        ("app_secret_name", "b" * 64),
        ("push_kv_id", "c" * 64),
        ("cloudflared_tunnel_id", "d" * 64),
        ("notes", "token is " + "e" * 64),
        ("sync_token_secret_name", "f" * 32),
        ("app_secret_name", "0" * 32),
        ("cloudflared_tunnel_id", "REPLACE_WITH_TUNNEL_UUID"),
        ("wake_url", "wake.mybox.example.com"),
        ("vapid_subject", "admin@example.com"),
        ("gcp_project", "line1\nline2"),
    )
    for field_name, bad_val in secret_values:
        with pytest.raises(DeployConfigError):
            save_deploy_config(root, {field_name: bad_val})

    # Original file remains completely intact after failed writes
    assert load_deploy_config(root) == saved

    # 4. Reject non-string value and tainted on-disk deploy.json
    with pytest.raises(DeployConfigError):
        save_deploy_config(root, {"notes": {"nested_secret": "nope"}})

    # Clear key cleanly
    cleared = save_deploy_config(root, {}, clear_keys=["notes"])
    assert "notes" not in cleared
    assert "gcp_project" in cleared

    # Tainted on-disk file is rejected on load
    cfg_path.write_text(json.dumps({"GEMINI_API_KEY": "AIzaSyFakeKey1234567890"}), encoding="utf-8")
    with pytest.raises(DeployConfigError):
        load_deploy_config(root)


def test_auto_discovery_priority_answers_worker_cloudflared_and_gce_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _make_repo(tmp_path)

    # Seed .setup/answers.json
    (root / ".setup").mkdir(parents=True)
    (root / ".setup" / "answers.json").write_text(
        json.dumps(
            {
                "base_domain": "answers.example.com",
                "wake_origin": "https://wake.answers.example.com",
            }
        ),
        encoding="utf-8",
    )

    # Seed ops/generated/worker-deploy.sh (with a commented decoy line that must be ignored)
    ops_dir = root / "ops" / "generated"
    ops_dir.mkdir(parents=True)
    (ops_dir / "worker-deploy.sh").write_text(
        "#!/usr/bin/env bash\n"
        "# WORKER_NAME=commented-decoy\n"
        "CLOUDFLARE_ZONE=worker.example.com \\\n"
        "WAKE_URL='https://wake.worker.example.com/' \\\n"
        "WORKER_NAME=study-wake-worker \\\n"
        f"PUSH_KV_ID={VALID_KV_ID} \\\n"
        "npm run deploy\n",
        encoding="utf-8",
    )

    # Seed ops/generated/cloudflared-config.yml with placeholder -> should fall back to system config
    (ops_dir / "cloudflared-config.yml").write_text(
        "tunnel: REPLACE_WITH_TUNNEL_UUID\n",
        encoding="utf-8",
    )
    fake_sys_cf = tmp_path / "etc_cloudflared.yml"
    fake_sys_cf.write_text(
        f"tunnel: {VALID_TUNNEL_UUID}\ncredentials-file: /etc/cloudflared/{VALID_TUNNEL_UUID}.json\n",
        encoding="utf-8",
    )

    # Mock urllib.request.urlopen for GCE metadata
    seen_headers: list[tuple[str, str | None]] = []

    class _FakeResp(io.BytesIO):
        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *_args: Any) -> None:
            self.close()

    def _fake_urlopen(req: Any, timeout: float = 0.5) -> _FakeResp:
        url = req.full_url if hasattr(req, "full_url") else str(req)
        hdr = req.get_header("Metadata-flavor") if hasattr(req, "get_header") else None
        seen_headers.append((url, hdr))
        assert timeout <= 1.0
        if url.endswith("/project/project-id"):
            return _FakeResp(b"gce-meta-project\n")
        if url.endswith("/instance/name"):
            return _FakeResp(b"toolbox-vm-01\n")
        if url.endswith("/instance/zone"):
            return _FakeResp(b"projects/123456789012/zones/us-west1-b\n")
        raise urllib.error.URLError("unknown")

    monkeypatch.setattr(deploy_config.urllib.request, "urlopen", _fake_urlopen)

    # 1. Offline mode (probe_gce_metadata=False) skips GCE metadata
    offline = discover_deploy_config(
        root, probe_gce_metadata=False, cloudflared_system_config=fake_sys_cf
    )
    assert seen_headers == []
    assert offline["config"]["cloudflare_zone"] == "answers.example.com"
    assert offline["sources"]["cloudflare_zone"] == ".setup/answers.json"
    assert offline["config"]["wake_url"] == "https://wake.answers.example.com"
    assert offline["config"]["cloudflare_worker_name"] == "study-wake-worker"
    assert offline["sources"]["cloudflare_worker_name"] == "ops/generated/worker-deploy.sh"
    assert offline["config"]["push_kv_id"] == VALID_KV_ID
    assert offline["config"]["cloudflared_tunnel_id"] == VALID_TUNNEL_UUID
    assert offline["sources"]["cloudflared_tunnel_id"] == str(fake_sys_cf)
    assert "gcp_project" not in offline["config"]
    assert offline["missing_for_portal_deploy"] == [
        "gcp_project",
        "cloud_run_service",
        "cloud_run_region",
    ]
    assert offline["missing_for_worker_deploy"] == []

    # 2. Online GCE probe populates gcp_project, gce_vm_name, gce_zone
    online = discover_deploy_config(
        root, probe_gce_metadata=True, cloudflared_system_config=fake_sys_cf
    )
    assert len(seen_headers) == 3
    assert all(hdr == "Google" for _, hdr in seen_headers)
    assert online["config"]["gcp_project"] == "gce-meta-project"
    assert online["sources"]["gcp_project"] == "gce_metadata"
    assert online["config"]["gce_vm_name"] == "toolbox-vm-01"
    assert online["config"]["gce_zone"] == "us-west1-b"
    assert online["missing_for_portal_deploy"] == ["cloud_run_service", "cloud_run_region"]

    # 3. ops/generated/cloudflared-config.yml with real UUID takes priority over system config
    gen_uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    (ops_dir / "cloudflared-config.yml").write_text(f"tunnel: {gen_uuid}\n", encoding="utf-8")
    prefer_gen = discover_deploy_config(
        root, probe_gce_metadata=False, cloudflared_system_config=fake_sys_cf
    )
    assert prefer_gen["config"]["cloudflared_tunnel_id"] == gen_uuid
    assert prefer_gen["sources"]["cloudflared_tunnel_id"] == "ops/generated/cloudflared-config.yml"

    # 4. Explicit .setup/deploy.json overrides EVERYTHING
    save_deploy_config(
        root,
        {
            "gcp_project": "explicit-proj",
            "cloudflare_worker_name": "explicit-worker",
            "cloudflare_zone": "explicit.example.com",
            "cloudflared_tunnel_id": "99999999-8888-7777-6666-555555555555",
        },
    )
    override = discover_deploy_config(
        root, probe_gce_metadata=True, cloudflared_system_config=fake_sys_cf
    )
    assert override["config"]["gcp_project"] == "explicit-proj"
    assert override["sources"]["gcp_project"] == ".setup/deploy.json"
    assert override["config"]["cloudflare_worker_name"] == "explicit-worker"
    assert override["config"]["cloudflare_zone"] == "explicit.example.com"
    assert override["config"]["cloudflared_tunnel_id"] == "99999999-8888-7777-6666-555555555555"
    # Non-overridden fields still auto-discovered
    assert override["config"]["gce_vm_name"] == "toolbox-vm-01"
    assert override["config"]["push_kv_id"] == VALID_KV_ID


def test_build_deploy_commands_custom_service_and_missing_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_host_probes(monkeypatch, tmp_path)
    root = _make_repo(tmp_path)

    # Configure health + focus apps
    for app_dir in ("health-tracker", "focus-lab"):
        p = root / "apps" / app_dir / ".env"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("APP_SECRET_KEY=dummy\n", encoding="utf-8")

    # 1. Partial config -> missing fields reported, no placeholder commands emitted
    save_deploy_config(root, {"gcp_project": "my-gcp-proj"})
    partial = build_deploy_commands(root, probe_gce_metadata=False)
    assert partial["portal_deploy_ready"] is False
    assert partial["portal_deploy"] is None
    assert partial["portal_list_services"] == "gcloud run services list --project=my-gcp-proj"
    assert partial["worker_deploy_ready"] is False
    assert partial["worker_deploy"] is None
    assert partial["cloudflared_route_dns_template"] is None
    assert partial["missing_for_portal_deploy"] == ["cloud_run_service", "cloud_run_region"]
    assert partial["missing_for_worker_deploy"] == [
        "cloudflare_worker_name",
        "cloudflare_zone",
        "wake_url",
    ]
    assert set(partial["missing_fields"]) == {
        "cloud_run_service",
        "cloud_run_region",
        "cloudflare_worker_name",
        "cloudflare_zone",
        "wake_url",
        "cloudflared_tunnel_id",
    }

    # 2. Complete config with custom Cloud Run service `study-studio-wake` & custom worker
    save_deploy_config(
        root,
        {
            "cloud_run_service": "study-studio-wake",
            "cloud_run_region": "us-central1",
            "cloudflare_worker_name": "study-studio-router",
            "cloudflare_zone": "family.example.com",
            "wake_url": "https://wake.family.example.com",
            "push_kv_id": VALID_KV_ID,
            "cloudflared_tunnel_id": VALID_TUNNEL_UUID,
        },
    )
    full = build_deploy_commands(root, probe_gce_metadata=False)
    assert full["portal_deploy_ready"] is True
    assert full["worker_deploy_ready"] is True
    assert full["missing_for_portal_deploy"] == []
    assert full["missing_for_worker_deploy"] == []
    assert full["missing_fields"] == []

    portal_cmd = full["portal_deploy"]
    assert portal_cmd is not None
    assert "gcloud run deploy study-studio-wake" in portal_cmd
    assert "--project=my-gcp-proj" in portal_cmd
    assert "--region=us-central1" in portal_cmd
    assert "--source=." in portal_cmd

    worker_cmd = full["worker_deploy"]
    assert worker_cmd is not None
    assert "WORKER_NAME=study-studio-router" in worker_cmd
    assert f"PUSH_KV_ID={VALID_KV_ID}" in worker_cmd
    assert "CLOUDFLARE_ZONE=family.example.com" in worker_cmd
    assert "WAKE_URL=https://wake.family.example.com/" in worker_cmd
    assert '"health.family.example.com":"health"' in worker_cmd
    assert '"focus.family.example.com":"focus"' in worker_cmd
    assert "wake-hub-router" not in worker_cmd
    assert "npm run deploy" in worker_cmd

    # 3. Scaffolded/local app in catalog.local.json is automatically included in APP_ROUTES
    (root / "catalog.local.json").write_text(
        json.dumps(
            {
                "apps": {
                    "meals": {
                        "name": "Meal Planner",
                        "tagline": "Weekly meals",
                        "category": "personal",
                        "path": "apps/meals",
                        "group": "advisor",
                        "accent": {"name": "Teal", "light": "#0f766e", "dark": "#5eead4"},
                        "ports": {"main": 8220},
                        "subdomains": {"main": "meals"},
                        "env_prefix": "MEALS",
                        "origin_env": "MEALS_ORIGIN",
                        "port_env": "MEALS_PORT",
                        "run_module": "app.run_server",
                        "service_name": "meals",
                        "runtime_dir": "meals",
                        "activity_env": "MEALS_ACTIVITY_FILE",
                        "dev_bypass_env": "MEALS_DEV_BYPASS_EMAIL",
                        "agent_image_env": "MEALS_AGENT_IMAGE",
                        "sandbox_network_env": "MEALS_SANDBOX_NETWORK",
                        "secrets_needed": ["GEMINI_API_KEY"],
                        "optional_secrets": [],
                        "backup": {"sqlite_db": "data/meals.db", "include_globs": [], "exclude_globs": []},
                        "customization_hooks": [],
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    meals_env = root / "apps" / "meals" / ".env"
    meals_env.parent.mkdir(parents=True, exist_ok=True)
    meals_env.write_text("APP_SECRET_KEY=dummy\n", encoding="utf-8")
    with_local = build_deploy_commands(root, probe_gce_metadata=False)
    assert '"meals.family.example.com":"meals"' in (with_local["worker_deploy"] or "")

    assert full["cloudflared_route_dns_template"] == (
        f"cloudflared tunnel route dns {VALID_TUNNEL_UUID} <subdomain>.family.example.com"
    )

    # Verify emitted shell commands have valid bash syntax
    for cmd_str in (portal_cmd, worker_cmd, full["portal_list_services"]):
        chk = subprocess.run(["bash", "-n", "-c", cmd_str], capture_output=True, text=True, check=False)
        assert chk.returncode == 0, f"Invalid bash syntax in {cmd_str!r}: {chk.stderr}"


def test_wake_setup_and_push_setup_use_deploy_config_coordinates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_host_probes(monkeypatch, tmp_path)
    root = _make_repo(tmp_path)
    for app_dir in ("health-tracker", "spending-tracker"):
        p = root / "apps" / app_dir / ".env"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("APP_SECRET_KEY=dummy\n", encoding="utf-8")

    save_deploy_config(
        root,
        {
            "gcp_project": "family-cloud-42",
            "cloud_run_service": "study-studio-wake",
            "cloud_run_region": "us-east1",
            "sync_token_secret_name": "custom-sync-token-secret",
            "cloudflare_worker_name": "family-wake-router",
            "cloudflare_zone": "family.example.com",
            "wake_url": "https://hub.family.example.com",
            "push_kv_id": VALID_KV_ID,
            "vapid_subject": "mailto:alerts@family.example.com",
        },
    )

    wk = run_wake_setup(root, write_sync_env=tmp_path / "sync.env")
    assert wk["ok"] is True
    assert wk["base_domain"] == "family.example.com"
    assert wk["wake_url"] == "https://hub.family.example.com/"
    assert "gcloud secrets versions add custom-sync-token-secret --project=family-cloud-42 --data-file=-" in (
        wk["commands"]["gcloud_secret_upload"]
    )
    assert "gcloud run deploy study-studio-wake --project=family-cloud-42 --region=us-east1 --source=." in (
        wk["commands"]["portal_deploy"]
    )
    assert "WORKER_NAME=family-wake-router" in wk["commands"]["worker_deploy"]
    assert f"PUSH_KV_ID={VALID_KV_ID}" in wk["commands"]["worker_deploy"]
    assert "CLOUDFLARE_ZONE=family.example.com" in wk["commands"]["worker_deploy"]
    assert "WAKE_URL=https://hub.family.example.com/" in wk["commands"]["worker_deploy"]
    assert "wake-hub-router" not in json.dumps(wk)

    ps = run_push_setup(root, write_env=tmp_path / "push.env", app_key="health")
    assert ps["ok"] is True
    sec_cmds = ps["commands"]["worker_secrets_update"]
    assert len(sec_cmds) == 4
    assert all("--worker family-wake-router" in c for c in sec_cmds)
    assert any("mailto:alerts@family.example.com" in c for c in sec_cmds)
    assert "wake-hub-router" not in json.dumps(ps)
    assert "mailto:admin@example.com" not in json.dumps(ps)
    assert "WORKER_NAME=family-wake-router" in ps["commands"]["worker_deploy"]
    assert f"PUSH_KV_ID={VALID_KV_ID}" in ps["commands"]["worker_deploy"]


def test_ops_render_uses_deploy_json_worker_kv_and_tunnel_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_host_probes(monkeypatch, tmp_path)
    root = _make_repo(tmp_path)
    cat = load_catalog(root)
    sp_env = root / "apps" / "spending-tracker" / ".env"
    sp_env.parent.mkdir(parents=True, exist_ok=True)
    sp_env.write_text("SPENDING_PORT=8110\nADMIN_EMAILS=admin@example.com\n", encoding="utf-8")

    # Seed .setup/deploy.json with worker name, push_kv_id, and tunnel ID
    save_deploy_config(
        root,
        {
            "cloudflare_worker_name": "custom-ops-router",
            "push_kv_id": VALID_KV_ID,
            "cloudflared_tunnel_id": VALID_TUNNEL_UUID,
        },
    )

    # Also seed an existing worker-deploy.sh with DISABLE_PUSH=1 to confirm non-deploy.json vars are preserved
    out_dir = root / "ops" / "generated"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "worker-deploy.sh").write_text(
        "#!/usr/bin/env bash\nDISABLE_PUSH=1 \\\nnpm run deploy\n",
        encoding="utf-8",
    )

    render_ops_files(
        root,
        cat,
        selected_apps=["spending"],
        hosting_mode="domain",
        base_domain="family.example.com",
        wake_mode="gce",
        wake_origin="https://wake.family.example.com",
        service_scope="user",
        cloudflared_system_config=tmp_path / "missing-sys-cf.yml",
    )

    cf_text = (out_dir / "cloudflared-config.yml").read_text(encoding="utf-8")
    assert f"tunnel: {VALID_TUNNEL_UUID}" in cf_text
    assert f"credentials-file: /etc/cloudflared/{VALID_TUNNEL_UUID}.json" in cf_text

    wd_text = (out_dir / "worker-deploy.sh").read_text(encoding="utf-8")
    assert "WORKER_NAME=custom-ops-router" in wd_text
    assert f"PUSH_KV_ID={VALID_KV_ID}" in wd_text
    assert "DISABLE_PUSH=1" in wd_text
    assert subprocess.run(["bash", "-n", str(out_dir / "worker-deploy.sh")], check=False).returncode == 0


def test_backup_and_restore_overlay_includes_deploy_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_host_probes(monkeypatch, tmp_path)
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))

    root = _make_repo(tmp_path)
    sp_dir = root / "apps" / "spending-tracker"
    (sp_dir / "data").mkdir(parents=True)
    (sp_dir / ".env").write_text("APP_SECRET_KEY=secret\n", encoding="utf-8")

    save_deploy_config(
        root,
        {
            "gcp_project": "backup-proj-99",
            "cloud_run_service": "study-studio-wake",
            "cloud_run_region": "us-central1",
            "cloudflare_worker_name": "backup-router",
            "push_kv_id": VALID_KV_ID,
            "cloudflared_tunnel_id": VALID_TUNNEL_UUID,
        },
    )

    # 1. Staging captures .setup/deploy.json in toolbox-git-overlay
    staging = tmp_path / "staging"
    manifest = stage_backup(root, staging, apps=["spending"])
    assert (staging / "toolbox-git-overlay" / "deploy.json").is_file()
    assert "deploy.json" in manifest["toolbox_overlay"]

    # 2. Full local backup + delete local deploy.json
    dest = tmp_path / "backup_dest"
    bkp = run_backup(root, backend="local", target=str(dest), apps=["spending"])
    assert bkp["ok"] is True
    cfg_path = deploy_config_path(root)
    cfg_path.unlink()
    assert not cfg_path.exists()

    # 3. Dry-run --restore-overlay reports deploy_json available without writing
    dry = run_restore(
        root,
        source=str(dest),
        apps=["spending"],
        dry_run=True,
        manage_systemd=False,
        restore_overlay=True,
    )
    assert dry["ok"] is True
    assert dry["overlay_available"]["deploy_json"] is True
    assert not cfg_path.exists()

    # 4. Default restore (restore_overlay=False) does NOT recreate deploy.json
    res_plain = run_restore(
        root,
        source=str(dest),
        apps=["spending"],
        manage_systemd=False,
        restore_overlay=False,
    )
    assert res_plain["ok"] is True
    assert not cfg_path.exists()

    # 5. Restore with restore_overlay=True restores deploy.json (chmod 0600)
    res_ov = run_restore(
        root,
        source=str(dest),
        apps=["spending"],
        manage_systemd=False,
        restore_overlay=True,
    )
    assert res_ov["ok"] is True
    assert res_ov["restored_overlay"]["deploy_json"] is True
    assert cfg_path.is_file()
    assert stat.S_IMODE(cfg_path.stat().st_mode) == 0o600
    restored_cfg = load_deploy_config(root)
    assert restored_cfg["gcp_project"] == "backup-proj-99"
    assert restored_cfg["cloud_run_service"] == "study-studio-wake"
    assert restored_cfg["push_kv_id"] == VALID_KV_ID


def test_cli_deploy_show_init_set_and_error_handling(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_host_probes(monkeypatch, tmp_path)
    root = _make_repo(tmp_path)
    (root / "apps" / "health-tracker" / ".env").parent.mkdir(parents=True, exist_ok=True)
    (root / "apps" / "health-tracker" / ".env").write_text("APP_SECRET_KEY=dummy\n", encoding="utf-8")

    # Seed answers.json + mocked GCE metadata
    (root / ".setup").mkdir(parents=True)
    (root / ".setup" / "answers.json").write_text(
        json.dumps({"base_domain": "cli.example.com", "wake_origin": "https://wake.cli.example.com"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        deploy_config,
        "_probe_gce_metadata",
        lambda timeout=0.5: {
            "gcp_project": "cli-gce-proj",
            "gce_vm_name": "cli-devbox",
            "gce_zone": "us-central1-a",
        },
    )

    # 1. Default `./setup.sh deploy --json` routes to `show` (and --no-gce-metadata skips GCE probe)
    rc_nometadata = suite_cli.main(["deploy", "--no-gce-metadata", "--json"], root_dir=root)
    assert rc_nometadata == EXIT_OK
    show_no_gce, _ = _parse_json_stdout(capsys)
    assert show_no_gce["ok"] is True
    assert show_no_gce["action"] == "show"
    assert "gcp_project" not in show_no_gce["config"]

    rc_default = suite_cli.main(["deploy", "--json"], root_dir=root)
    assert rc_default == EXIT_OK
    show1, err1 = _parse_json_stdout(capsys)
    assert err1 == ""
    assert show1["ok"] is True
    assert show1["action"] == "show"
    assert show1["deploy_file_exists"] is False
    assert show1["config"]["gcp_project"] == "cli-gce-proj"
    assert show1["config"]["cloudflare_zone"] == "cli.example.com"
    assert show1["portal_deploy_ready"] is False
    assert show1["worker_deploy_ready"] is False

    # 2. Pre-set one key, then run `deploy init --json` -> preserves existing key & writes discovered ones
    rc_pre = suite_cli.main(
        ["deploy", "set", "--gcp-project", "pinned-project", "--json"],
        root_dir=root,
    )
    assert rc_pre == EXIT_OK
    pre_out, _ = _parse_json_stdout(capsys)
    assert pre_out["saved_config"]["gcp_project"] == "pinned-project"

    rc_init = suite_cli.main(["deploy", "init", "--json"], root_dir=root)
    assert rc_init == EXIT_OK
    init_out, _ = _parse_json_stdout(capsys)
    assert init_out["ok"] is True
    assert init_out["action"] == "init"
    assert init_out["saved_config"]["gcp_project"] == "pinned-project"
    assert "gcp_project" in init_out["preserved_keys"]
    assert "gce_vm_name" in init_out["added_keys"]
    assert init_out["saved_config"]["gce_vm_name"] == "cli-devbox"
    assert init_out["saved_config"]["cloudflare_zone"] == "cli.example.com"
    assert init_out["saved_config"]["wake_url"] == "https://wake.cli.example.com"

    # Also verify `init_deploy_config` helper directly preserves existing keys
    direct_init = init_deploy_config(root, probe_gce_metadata=False)
    assert direct_init["added_keys"] == []
    assert "gcp_project" in direct_init["preserved_keys"]

    # 3. `deploy set` with remaining flags produces ready-to-copy-paste commands
    rc_set = suite_cli.main(
        [
            "deploy",
            "set",
            "--cloud-run-service",
            "study-studio-wake",
            "--cloud-run-region",
            "us-central1",
            "--gcs-bucket",
            "cli-wake-hub",
            "--worker-name",
            "cli-wake-router",
            "--push-kv-id",
            VALID_KV_ID,
            "--vapid-subject",
            "mailto:ops@cli.example.com",
            "--tunnel-id",
            VALID_TUNNEL_UUID,
            "--sync-token-secret",
            "wake-hub-sync-token",
            "--app-secret",
            "wake-hub-app-secret",
            "--notes",
            "primary prod box",
            "--json",
        ],
        root_dir=root,
    )
    assert rc_set == EXIT_OK
    set_out, _ = _parse_json_stdout(capsys)
    assert set_out["ok"] is True
    assert set_out["action"] == "set"
    assert set_out["portal_deploy_ready"] is True
    assert set_out["worker_deploy_ready"] is True
    assert "gcloud run deploy study-studio-wake --project=pinned-project --region=us-central1 --source=." in (
        set_out["portal_deploy"]
    )
    assert "WORKER_NAME=cli-wake-router" in set_out["worker_deploy"]
    assert f"PUSH_KV_ID={VALID_KV_ID}" in set_out["worker_deploy"]
    assert set_out["missing_fields"] == []

    # 4. `deploy set --clear notes --json` clears a field cleanly
    rc_clr = suite_cli.main(["deploy", "set", "--clear", "notes", "--json"], root_dir=root)
    assert rc_clr == EXIT_OK
    clr_out, _ = _parse_json_stdout(capsys)
    assert clr_out["ok"] is True
    assert "notes" not in clr_out["saved_config"]

    # 5. Human-readable `./setup.sh deploy show` renders cleanly
    rc_human = suite_cli.main(["deploy", "show"], root_dir=root)
    assert rc_human == EXIT_OK
    human_txt = capsys.readouterr().out
    assert "study-studio-wake" in human_txt
    assert "cli-wake-router" in human_txt

    # 6. Secret value passed to `deploy set` returns exit code 2 JSON error
    rc_sec = suite_cli.main(
        ["deploy", "set", "--notes", "AIzaSySecretLeak1234567890", "--json"],
        root_dir=root,
    )
    assert rc_sec == EXIT_INVALID_ANSWERS
    sec_err, _ = _parse_json_stdout(capsys)
    assert sec_err["ok"] is False
    assert sec_err["error_code"] == "invalid_deploy_config"

    # 7. `deploy set` with no flags and invalid `deploy bogus` return exit code 2 JSON error
    for bad_argv in (["deploy", "set", "--json"], ["deploy", "bogus", "--json"]):
        rc_bad = suite_cli.main(bad_argv, root_dir=root)
        assert rc_bad == EXIT_INVALID_ANSWERS
        bad_err, _ = _parse_json_stdout(capsys)
        assert bad_err["ok"] is False
        assert bad_err["error_code"] == "invalid_arguments"


def test_cli_deploy_run_dry_run_execution_and_error_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_host_probes(monkeypatch, tmp_path)
    root = _make_repo(tmp_path)
    (root / "apps" / "health-tracker" / ".env").parent.mkdir(parents=True, exist_ok=True)
    (root / "apps" / "health-tracker" / ".env").write_text("APP_SECRET_KEY=dummy\n", encoding="utf-8")
    (root / "tests").mkdir(parents=True, exist_ok=True)
    (root / "tests" / "test_portal.py").write_text("def test_ok(): pass\n", encoding="utf-8")
    (root / "worker").mkdir(parents=True, exist_ok=True)

    # 1. Omitting --portal / --worker / --all returns invalid_arguments (exit code 2)
    rc_missing_target = suite_cli.main(["deploy", "run", "--json"], root_dir=root)
    assert rc_missing_target == EXIT_INVALID_ANSWERS
    missing_target_err, _ = _parse_json_stdout(capsys)
    assert missing_target_err["ok"] is False
    assert missing_target_err["error_code"] == "invalid_arguments"

    # 2. Missing deploy.json coordinates fails with deploy_not_ready
    rc_not_ready = suite_cli.main(
        ["deploy", "run", "--all", "--no-gce-metadata", "--json"],
        root_dir=root,
    )
    assert rc_not_ready != EXIT_OK
    not_ready, _ = _parse_json_stdout(capsys)
    assert not_ready["ok"] is False
    assert not_ready["error_code"] == "deploy_not_ready"
    assert "gcp_project" in not_ready["missing_for_portal_deploy"]

    # Populate complete coordinates
    save_deploy_config(
        root,
        {
            "gcp_project": "run-proj-1",
            "cloud_run_service": "run-wake-gate",
            "cloud_run_region": "us-central1",
            "cloudflare_worker_name": "run-wake-worker",
            "cloudflare_zone": "run.example.com",
            "wake_url": "https://wake.run.example.com",
            "push_kv_id": VALID_KV_ID,
        },
    )

    # 3. --dry-run --all returns full planned commands without invoking subprocesses
    called: list[tuple[list[str], Path, dict[str, str] | None]] = []

    def _fail_if_called(cmd, *, cwd, env=None):
        called.append((list(cmd), cwd, dict(env) if env else None))
        return 0, "ok"

    monkeypatch.setattr(deploy_config, "_run_subprocess", _fail_if_called)
    monkeypatch.setattr(deploy_config.shutil, "which", lambda name: f"/usr/bin/{name}")

    rc_dry = suite_cli.main(
        ["deploy", "run", "--all", "--dry-run", "--no-gce-metadata", "--json"],
        root_dir=root,
    )
    assert rc_dry == EXIT_OK
    dry_out, _ = _parse_json_stdout(capsys)
    assert dry_out["ok"] is True
    assert dry_out["status"] == "dry_run"
    assert dry_out["targets"] == ["portal", "worker"]
    assert dry_out["plan"]["portal"]["deploy_cmd"] == [
        "gcloud",
        "run",
        "deploy",
        "run-wake-gate",
        "--project=run-proj-1",
        "--region=us-central1",
        "--source=.",
    ]
    assert dry_out["plan"]["portal"]["health_url"] == "https://wake.run.example.com/api/health"
    assert dry_out["plan"]["worker"]["env"]["WORKER_NAME"] == "run-wake-worker"
    assert dry_out["plan"]["worker"]["env"]["PUSH_KV_ID"] == VALID_KV_ID
    assert "health.run.example.com" in dry_out["plan"]["worker"]["env"]["APP_ROUTES"]
    assert called == []

    # Human dry-run renders cleanly
    rc_dry_human = suite_cli.main(
        ["deploy", "run", "--all", "--dry-run", "--no-gce-metadata"],
        root_dir=root,
    )
    assert rc_dry_human == EXIT_OK
    dry_human_txt = capsys.readouterr().out
    assert "Personal Toolbox Deploy Run (dry-run)" in dry_human_txt
    assert "run-wake-gate" in dry_human_txt

    # 4. Successful full --all run invokes portal test -> gcloud deploy -> health probe -> worker test -> npm run deploy
    probed_urls: list[str] = []

    def _ok_probe(url, **kwargs):
        probed_urls.append(url)
        return {"url": url, "ok": True, "status_code": 200, "attempts": 1}

    monkeypatch.setattr(deploy_config, "_probe_portal_health", _ok_probe)
    rc_all = suite_cli.main(["deploy", "run", "--all", "--no-gce-metadata", "--json"], root_dir=root)
    assert rc_all == EXIT_OK
    all_out, _ = _parse_json_stdout(capsys)
    assert all_out["ok"] is True
    assert all_out["results"]["portal"]["ok"] is True
    assert all_out["results"]["portal"]["health_check"]["status_code"] == 200
    assert all_out["results"]["worker"]["ok"] is True
    assert probed_urls == ["https://wake.run.example.com/api/health"]
    assert len(called) == 4
    # Portal pytest received PYTHONPATH including repo root and packages/toolbox-core
    portal_test_cmd, portal_test_cwd, portal_test_env = called[0]
    assert "tests/test_portal.py" in portal_test_cmd
    assert portal_test_cwd == root.resolve()
    assert portal_test_env is not None
    assert str(root.resolve() / "packages" / "toolbox-core") in portal_test_env["PYTHONPATH"]
    # Worker deploy received merged APP_ROUTES and PUSH_KV_ID
    worker_deploy_cmd, worker_deploy_cwd, worker_deploy_env = called[3]
    assert worker_deploy_cmd == ["npm", "run", "deploy"]
    assert worker_deploy_cwd == root.resolve() / "worker"
    assert worker_deploy_env is not None
    assert worker_deploy_env["WORKER_NAME"] == "run-wake-worker"
    assert worker_deploy_env["PUSH_KV_ID"] == VALID_KV_ID

    # 5. Pre-deploy test failure aborts before calling gcloud or npm run deploy
    called.clear()

    def _fail_tests(cmd, *, cwd, env=None):
        called.append((list(cmd), cwd, None))
        if "pytest" in " ".join(cmd) or cmd == ["npm", "test"]:
            return 1, "1 failed in test suite"
        return 0, "should not deploy"

    monkeypatch.setattr(deploy_config, "_run_subprocess", _fail_tests)
    rc_test_fail = suite_cli.main(
        ["deploy", "run", "--all", "--no-gce-metadata", "--json"],
        root_dir=root,
    )
    assert rc_test_fail != EXIT_OK
    test_fail_out, _ = _parse_json_stdout(capsys)
    assert test_fail_out["ok"] is False
    assert test_fail_out["results"]["portal"]["stage"] == "test"
    assert "deploy" not in test_fail_out["results"]["portal"]
    assert test_fail_out["results"]["worker"]["stage"] == "test"
    assert "deploy" not in test_fail_out["results"]["worker"]
    assert len(called) == 2

    # 6. Auth failure attaches exact reauth_hint for gcloud and cf, and --skip-tests/--skip-health work
    def _auth_fail(cmd, *, cwd, env=None):
        if cmd[0] == "gcloud":
            return 1, "ERROR: (gcloud.run.deploy) Reauthentication failed. Please run `gcloud auth login`."
        return 1, "Authentication error (401): Not authenticated. Run `cf auth login`."

    monkeypatch.setattr(deploy_config, "_run_subprocess", _auth_fail)
    rc_auth = suite_cli.main(
        ["deploy", "run", "--all", "--skip-tests", "--skip-health", "--no-gce-metadata", "--json"],
        root_dir=root,
    )
    assert rc_auth != EXIT_OK
    auth_out, _ = _parse_json_stdout(capsys)
    assert auth_out["ok"] is False
    assert auth_out["results"]["portal"]["tests"]["skipped"] is True
    assert auth_out["results"]["portal"]["reauth_hint"] == "gcloud auth login"
    assert auth_out["results"]["worker"]["reauth_hint"] == "cd worker && npx cf auth login"
    assert "gcloud auth login" in auth_out["hint"]
    assert "cd worker && npx cf auth login" in auth_out["hint"]

    # Human output for failed run shows reauth hints
    rc_auth_human = suite_cli.main(
        ["deploy", "run", "--all", "--skip-tests", "--no-gce-metadata"],
        root_dir=root,
    )
    assert rc_auth_human != EXIT_OK
    auth_human_txt = capsys.readouterr().out
    assert "reauth: gcloud auth login" in auth_human_txt
    assert "reauth: cd worker && npx cf auth login" in auth_human_txt
