"""Tests for unified multi-app agent installer, secret vault fan-out, bridge wiring, and doctor."""

from __future__ import annotations

import json
import re
import shutil
import stat
from pathlib import Path
from typing import Any

from suite.agent_mode import (
    EXIT_INVALID_ANSWERS,
    EXIT_NEEDS_INPUT,
    EXIT_OK,
    run_agent_install,
    run_agent_users,
)
from suite.doctor import run_doctor
from suite.envfile import WEAK_APP_SECRETS, is_configured_value, parse_env_file
from suite.secret_vault import VaultSubmitResult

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
        "focus-lab",
        "language-lab",
        "giving-planner",
        "decisions",
        "schedule",
        "learn",
        "picks",
    ):
        (tmp_path / "apps" / app_dir).mkdir(parents=True)
    return tmp_path


def test_answers_rejects_secret_keys_and_raw_api_keys(tmp_path: Path) -> None:
    root = _make_mini_toolbox(tmp_path)

    bad_key_path = tmp_path / "bad_key.json"
    bad_key_path.write_text(
        json.dumps({"apps": ["study"], "hosting_mode": "local", "gemini_api_key": "fake"}),
        encoding="utf-8",
    )
    code, payload = run_agent_install(
        root,
        answers_path=bad_key_path,
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code == EXIT_INVALID_ANSWERS
    assert payload["status"] == "error"

    bad_val_path = tmp_path / "bad_val.json"
    bad_val_path.write_text(
        json.dumps(
            {
                "apps": ["study"],
                "hosting_mode": "domain",
                "base_domain": "AIzaSyD12345678901234567890123456789",
                "admin_emails": ["alice@example.com"],
            }
        ),
        encoding="utf-8",
    )
    code2, _ = run_agent_install(
        root,
        answers_path=bad_val_path,
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code2 == EXIT_INVALID_ANSWERS


def test_missing_fields_returns_needs_input(tmp_path: Path) -> None:
    root = _make_mini_toolbox(tmp_path)
    empty = tmp_path / "answers.json"
    empty.write_text("{}", encoding="utf-8")
    code, payload = run_agent_install(
        root,
        answers_path=empty,
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code == EXIT_NEEDS_INPUT
    assert payload["status"] == "needs_input"
    fields = {f["field"] for f in payload["missing_fields"]}
    assert {"apps", "hosting_mode", "admin_emails"}.issubset(fields)


def test_single_vault_fans_out_secrets_distinct_app_keys_bridge_and_ops(tmp_path: Path) -> None:
    root = _make_mini_toolbox(tmp_path)
    allowlist_dir = tmp_path / "allowlists"
    answers_path = tmp_path / "answers.json"
    answers_path.write_text(
        json.dumps(
            {
                "apps": ["study", "portfolio", "spending"],
                "hosting_mode": "domain",
                "base_domain": "example.com",
                "wake_mode": "none",
                "allowlist_dir": str(allowlist_dir),
                "admin_emails": ["alice@example.com"],
                "member_emails": ["bob@example.com"],
                "app_access": {
                    "study": {"admins": ["alice@example.com"], "members": ["bob@example.com", "kid@example.com"]},
                },
                "admin_auth_mode": "api_key",
                "enable_portfolio_spending_bridge": True,
                "install_systemd": False,
                "setup_firewall": False,
                "build_image": False,
                "backup": {
                    "enabled": True,
                    "backend": "local",
                    "target": str(tmp_path / "backups"),
                },
            }
        ),
        encoding="utf-8",
    )

    vault_calls: list[dict[str, Any]] = []

    def _fake_vault(**kwargs: Any) -> VaultSubmitResult:
        vault_calls.append(kwargs)
        return kwargs["on_submit"](
            {
                "gemini_api_key": "AIzaSyFakeTestKey1234567890abcdef",
                "google_oauth_client_id": "1234567890-abc.apps.googleusercontent.com",
            }
        )

    code, payload = run_agent_install(
        root,
        answers_path=answers_path,
        json_output=True,
        vault_runner=_fake_vault,
        key_prober=lambda k: (True, "Verified mock key"),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code == EXIT_OK
    assert len(vault_calls) == 1
    assert payload["bridges_wired"] == ["portfolio->spending"]

    # Check all three apps received shared creds, chmod 600, and DISTINCT APP_SECRET_KEYs
    envs = {}
    for app_dir in ("study-studio", "portfolio-planner", "spending-tracker"):
        ep = root / "apps" / app_dir / ".env"
        assert ep.is_file()
        assert stat.S_IMODE(ep.stat().st_mode) == 0o600
        envs[app_dir] = parse_env_file(ep)
        assert envs[app_dir]["GEMINI_API_KEY"] == "AIzaSyFakeTestKey1234567890abcdef"
        assert envs[app_dir]["GOOGLE_OAUTH_CLIENT_ID"] == "1234567890-abc.apps.googleusercontent.com"
        assert len(envs[app_dir]["APP_SECRET_KEY"]) == 64

    secret_keys = {e["APP_SECRET_KEY"] for e in envs.values()}
    assert len(secret_keys) == 3

    # Portfolio <-> Spending bridge auto-paired
    assert envs["portfolio-planner"]["INTERNAL_CONTEXT_TOKEN"]
    assert envs["spending-tracker"]["PORTFOLIO_BRIDGE_TOKEN"] == envs["portfolio-planner"]["INTERNAL_CONTEXT_TOKEN"]
    assert envs["spending-tracker"]["PORTFOLIO_BRIDGE_URL"] == "http://127.0.0.1:8100/internal/context"

    # Local allowlist files written for Suite Switcher (zero Cloud Run needed)
    study_al = json.loads((allowlist_dir / "study.json").read_text(encoding="utf-8"))
    assert study_al["admins"] == ["alice@example.com"]
    assert study_al["members"] == ["bob@example.com", "kid@example.com"]

    # Unified cloudflared config covers all 3 apps + artifacts subdomain
    cf = (root / "ops" / "generated" / "cloudflared-config.yml").read_text(encoding="utf-8")
    for host in ("study.example.com", "artifacts.example.com", "portfolio.example.com", "spending.example.com"):
        assert host in cf

    # Doctor must never leak secret values
    doc = run_doctor(root, apps=["study", "portfolio", "spending"], check_runtime=False)
    serialized = json.dumps(doc)
    assert "AIzaSyFakeTestKey" not in serialized
    assert envs["study-studio"]["APP_SECRET_KEY"] not in serialized
    assert envs["portfolio-planner"]["INTERNAL_CONTEXT_TOKEN"] not in serialized

    # Users add/remove updates local allowlists cleanly
    ucode, upayload = run_agent_users(root, action="add", emails=["new@example.com"], apps=["spending"], role="member")
    assert ucode == EXIT_OK
    spending_al = json.loads((allowlist_dir / "spending.json").read_text(encoding="utf-8"))
    assert "new@example.com" in spending_al["members"]
    assert "new@example.com" in upayload["apps"]["spending"]["members"]


def test_language_lab_optional_youtube_api_key_vault_routing(tmp_path: Path) -> None:
    root = _make_mini_toolbox(tmp_path)
    allowlist_dir = tmp_path / "allowlists"
    answers_path = tmp_path / "answers.json"
    answers_path.write_text(
        json.dumps(
            {
                "apps": ["language", "focus"],
                "hosting_mode": "local",
                "allowlist_dir": str(allowlist_dir),
                "admin_emails": ["alice@example.com"],
                "admin_auth_mode": "api_key",
                "local_dev_bypass": True,
                "youtube_enabled": True,
                "install_systemd": False,
                "setup_firewall": False,
                "build_image": False,
            }
        ),
        encoding="utf-8",
    )

    def _fake_vault(**kwargs: Any) -> VaultSubmitResult:
        return kwargs["on_submit"](
            {
                "gemini_api_key": "AIzaSyFakeTestKey1234567890abcdef",
                "youtube_api_key": "AIzaSyFakeYouTubeKey9876543210xyz",
            }
        )

    code, _ = run_agent_install(
        root,
        answers_path=answers_path,
        json_output=True,
        vault_runner=_fake_vault,
        key_prober=lambda k: (True, "Verified mock key"),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code == EXIT_OK
    lang_env = parse_env_file(root / "apps" / "language-lab" / ".env")
    focus_env = parse_env_file(root / "apps" / "focus-lab" / ".env")
    assert lang_env["YOUTUBE_API_KEY"] == "AIzaSyFakeYouTubeKey9876543210xyz"
    assert "YOUTUBE_API_KEY" not in focus_env


def test_multiple_consumers_share_same_portfolio_bridge_token(tmp_path: Path) -> None:
    root = _make_mini_toolbox(tmp_path)
    allowlist_dir = tmp_path / "allowlists"
    answers_path = tmp_path / "answers.json"
    answers_path.write_text(
        json.dumps(
            {
                "apps": ["portfolio", "spending", "giving"],
                "hosting_mode": "local",
                "allowlist_dir": str(allowlist_dir),
                "admin_emails": ["alice@example.com"],
                "admin_auth_mode": "api_key",
                "local_dev_bypass": True,
                "enable_portfolio_spending_bridge": True,
                "install_systemd": False,
                "setup_firewall": False,
                "build_image": False,
            }
        ),
        encoding="utf-8",
    )

    def _fake_vault(**kwargs: Any) -> VaultSubmitResult:
        return kwargs["on_submit"]({"gemini_api_key": "AIzaSyFakeTestKey1234567890abcdef"})

    code, payload = run_agent_install(
        root,
        answers_path=answers_path,
        json_output=True,
        vault_runner=_fake_vault,
        key_prober=lambda k: (True, "Verified mock key"),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code == EXIT_OK
    assert payload["bridges_wired"] == ["portfolio->spending", "portfolio->giving"]
    p_env = parse_env_file(root / "apps" / "portfolio-planner" / ".env")
    s_env = parse_env_file(root / "apps" / "spending-tracker" / ".env")
    g_env = parse_env_file(root / "apps" / "giving-planner" / ".env")
    tok = p_env["INTERNAL_CONTEXT_TOKEN"]
    assert tok
    assert s_env["PORTFOLIO_BRIDGE_TOKEN"] == tok
    assert g_env["PORTFOLIO_BRIDGE_TOKEN"] == tok
    assert g_env["PORTFOLIO_BRIDGE_URL"] == "http://127.0.0.1:8100/internal/context"


def test_local_app_multi_bridge_wiring_and_weak_secret_replacement(tmp_path: Path) -> None:
    assert "dev-only-giving-secret" in WEAK_APP_SECRETS
    assert "dev-only-tax-secret" in WEAK_APP_SECRETS
    assert is_configured_value("dev-only-giving-secret") is False
    assert is_configured_value("dev-only-tax-secret") is False

    root = _make_mini_toolbox(tmp_path)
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
                                "from_app": "giving",
                                "url_env": "GIVING_BRIDGE_URL",
                                "token_env": "GIVING_BRIDGE_TOKEN",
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
    # Seed weak defaults to verify installer rotates them automatically
    (root / "apps" / "giving-planner" / ".env").write_text("APP_SECRET_KEY=dev-only-giving-secret\n", encoding="utf-8")
    (root / "apps-local" / "ledger" / ".env").write_text("APP_SECRET_KEY=dev-only-tax-secret\n", encoding="utf-8")

    allowlist_dir = tmp_path / "allowlists"
    answers_path = tmp_path / "answers.json"
    answers_path.write_text(
        json.dumps(
            {
                "apps": ["portfolio", "spending", "giving", "ledger"],
                "hosting_mode": "domain",
                "base_domain": "example.com",
                "wake_mode": "none",
                "allowlist_dir": str(allowlist_dir),
                "admin_emails": ["alice@example.com"],
                "admin_auth_mode": "api_key",
                "enable_portfolio_spending_bridge": True,
                "install_systemd": False,
                "setup_firewall": False,
                "build_image": False,
            }
        ),
        encoding="utf-8",
    )

    def _fake_vault(**kwargs: Any) -> VaultSubmitResult:
        return kwargs["on_submit"](
            {
                "gemini_api_key": "AIzaSyFakeTestKey1234567890abcdef",
                "google_oauth_client_id": "1234567890-abc.apps.googleusercontent.com",
            }
        )

    code, payload = run_agent_install(
        root,
        answers_path=answers_path,
        json_output=True,
        vault_runner=_fake_vault,
        key_prober=lambda k: (True, "Verified mock key"),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code == EXIT_OK
    assert payload["bridges_wired"] == [
        "portfolio->spending",
        "portfolio->giving",
        "portfolio->ledger",
        "giving->ledger",
        "spending->ledger",
    ]

    p_env = parse_env_file(root / "apps" / "portfolio-planner" / ".env")
    s_env = parse_env_file(root / "apps" / "spending-tracker" / ".env")
    g_env = parse_env_file(root / "apps" / "giving-planner" / ".env")
    l_env = parse_env_file(root / "apps-local" / "ledger" / ".env")

    # Weak defaults replaced with unique 64-hex secrets
    assert len(g_env["APP_SECRET_KEY"]) == 64
    assert len(l_env["APP_SECRET_KEY"]) == 64
    assert g_env["APP_SECRET_KEY"] != l_env["APP_SECRET_KEY"]

    # Local app wired to all three upstream bridges with matching tokens & URLs
    assert l_env["PORTFOLIO_BRIDGE_URL"] == "http://127.0.0.1:8100/internal/context"
    assert l_env["PORTFOLIO_BRIDGE_TOKEN"] == p_env["INTERNAL_CONTEXT_TOKEN"]
    assert l_env["GIVING_BRIDGE_URL"] == "http://127.0.0.1:8150/internal/context"
    assert l_env["GIVING_BRIDGE_TOKEN"] == g_env["INTERNAL_CONTEXT_TOKEN"]
    assert l_env["SPENDING_BRIDGE_URL"] == "http://127.0.0.1:8110/internal/context"
    assert l_env["SPENDING_BRIDGE_TOKEN"] == s_env["INTERNAL_CONTEXT_TOKEN"]


def test_switching_local_to_domain_clears_dev_bypass_even_when_omitted(tmp_path: Path) -> None:
    root = _make_mini_toolbox(tmp_path)
    allowlist_dir = tmp_path / "allowlists"
    answers_local = tmp_path / "answers-local.json"
    answers_local.write_text(
        json.dumps(
            {
                "apps": ["study", "giving"],
                "hosting_mode": "local",
                "allowlist_dir": str(allowlist_dir),
                "admin_emails": ["alice@example.com"],
                "admin_auth_mode": "api_key",
                "local_dev_bypass": True,
                "install_systemd": False,
                "setup_firewall": False,
                "build_image": False,
            }
        ),
        encoding="utf-8",
    )

    def _fake_vault(**kwargs: Any) -> VaultSubmitResult:
        return kwargs["on_submit"](
            {
                "gemini_api_key": "AIzaSyFakeTestKey1234567890abcdef",
                "google_oauth_client_id": "1234567890-abc.apps.googleusercontent.com",
            }
        )

    code1, _ = run_agent_install(
        root,
        answers_path=answers_local,
        json_output=True,
        vault_runner=_fake_vault,
        key_prober=lambda k: (True, "Verified mock key"),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code1 == EXIT_OK
    assert parse_env_file(root / "apps" / "study-studio" / ".env")["STUDY_DEV_BYPASS_EMAIL"] == "alice@example.com"
    assert parse_env_file(root / "apps" / "giving-planner" / ".env")["GIVING_DEV_BYPASS_EMAIL"] == "alice@example.com"

    # Switch to domain mode with local_dev_bypass omitted from answers.json
    answers_domain = tmp_path / "answers-domain.json"
    answers_domain.write_text(
        json.dumps(
            {
                "apps": ["study", "giving"],
                "hosting_mode": "domain",
                "base_domain": "example.com",
                "wake_mode": "none",
                "allowlist_dir": str(allowlist_dir),
                "admin_emails": ["alice@example.com"],
                "admin_auth_mode": "api_key",
                "install_systemd": False,
                "setup_firewall": False,
                "build_image": False,
            }
        ),
        encoding="utf-8",
    )

    code2, _ = run_agent_install(
        root,
        answers_path=answers_domain,
        json_output=True,
        vault_runner=_fake_vault,
        key_prober=lambda k: (True, "Verified mock key"),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code2 == EXIT_OK
    study_env = parse_env_file(root / "apps" / "study-studio" / ".env")
    giving_env = parse_env_file(root / "apps" / "giving-planner" / ".env")
    assert study_env.get("STUDY_DEV_BYPASS_EMAIL", "") == ""
    assert giving_env.get("GIVING_DEV_BYPASS_EMAIL", "") == ""

    doc = run_doctor(root, apps=["study", "giving"], check_runtime=False)
    for app_key in ("study", "giving"):
        bypass_checks = [c for c in doc["apps"][app_key]["checks"] if c["name"] == "dev_bypass"]
        assert bypass_checks == []


def test_answers_schema_matches_allowed_keys_and_choices() -> None:
    from suite.agent_mode import _ALLOWED_NON_SECRET_KEYS, get_answers_schema

    schema = get_answers_schema(REPO_ROOT)
    assert schema["ok"] is True
    assert schema["additionalProperties"] is False
    props = schema["properties"]
    assert set(props.keys()) == set(_ALLOWED_NON_SECRET_KEYS)
    assert props["service_scope"]["choices"] == ["auto", "user", "system", "local"]
    assert props["hosting_mode"]["choices"] == ["local", "domain"]
    assert "study" in props["apps"]["choices"]
    assert "enable_cross_app_bridges" in props
    assert "skip_image_build" in props
    assert "GEMINI_API_KEY" not in props
    assert "API_KEY" in schema["forbidden_secret_markers"]


def test_service_scope_auto_resolution(tmp_path: Path) -> None:
    from suite.catalog import load_catalog
    from suite.ops_render import resolve_service_scope

    cat = load_catalog(REPO_ROOT)
    empty_sys = tmp_path / "sys_empty"
    empty_sys.mkdir()
    existing_sys = tmp_path / "sys_legacy"
    existing_sys.mkdir()
    (existing_sys / "study-studio.service").write_text("[Unit]\n", encoding="utf-8")

    assert resolve_service_scope("auto", hosting_mode="domain", catalog=cat, platform_name="darwin", system_systemd_dir=empty_sys) == "local"
    assert resolve_service_scope("auto", hosting_mode="local", catalog=cat, platform_name="linux", system_systemd_dir=empty_sys) == "local"
    assert resolve_service_scope("auto", hosting_mode="domain", catalog=cat, platform_name="linux", system_systemd_dir=empty_sys) == "user"
    assert resolve_service_scope("auto", hosting_mode="domain", catalog=cat, platform_name="linux", system_systemd_dir=existing_sys) == "system"
    assert resolve_service_scope("user", hosting_mode="local", catalog=cat, platform_name="linux", system_systemd_dir=existing_sys) == "user"

    # Invalid service_scope rejected via answers loader
    root = _make_mini_toolbox(tmp_path / "repo")
    bad = tmp_path / "bad_scope.json"
    bad.write_text(
        json.dumps(
            {
                "apps": ["study"],
                "hosting_mode": "local",
                "service_scope": "invalid-scope",
                "admin_emails": ["alice@example.com"],
            }
        ),
        encoding="utf-8",
    )
    code, payload = run_agent_install(root, answers_path=bad, check_docker=False, bootstrap_venvs=False)
    assert code == EXIT_INVALID_ANSWERS
    assert payload["status"] == "error"


def test_ops_render_user_systemd_spaces_tunnel_uuid_worker_vars_gce_and_apply_host(tmp_path: Path) -> None:
    import subprocess

    from suite.catalog import load_catalog
    from suite.ops_render import render_ops_files

    spaced_root = _make_mini_toolbox(tmp_path / "my toolbox repo")
    (spaced_root / "host" / "allowlist_sync.py").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
    (spaced_root / "host" / "devbox-idle-shutdown").write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    cat = load_catalog(spaced_root)

    # Seed pre-existing study app with custom port + stale travel service in ops/generated/
    (spaced_root / "apps" / "study-studio" / ".env").write_text(
        "STUDIO_PORT=18080\nARTIFACT_PORT=18081\nADMIN_EMAILS=alice@example.com\n",
        encoding="utf-8",
    )
    out_dir = spaced_root / "ops" / "generated"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "travel-planner.service").write_text("stale unit\n", encoding="utf-8")

    # Seed existing cloudflared config with real Tunnel UUID and worker-deploy.sh with PUSH_KV_ID/DISABLE_PUSH
    fake_cf_sys = tmp_path / "etc_cloudflared.yml"
    fake_cf_sys.write_text(
        "tunnel: 11111111-2222-3333-4444-555555555555\n"
        "credentials-file: /etc/cloudflared/11111111-2222-3333-4444-555555555555.json\n",
        encoding="utf-8",
    )
    (out_dir / "worker-deploy.sh").write_text(
        "#!/usr/bin/env bash\n"
        "PUSH_KV_ID=kv-ns-99999 \\\n"
        "DISABLE_PUSH=1 \\\n"
        "npm run deploy\n",
        encoding="utf-8",
    )

    render_ops_files(
        spaced_root,
        cat,
        selected_apps=["spending"],
        hosting_mode="domain",
        base_domain="example.com",
        wake_mode="gce",
        wake_origin="https://wake.example.com",
        app_access={"spending": {"admins": ["alice@example.com"], "members": ["bob@example.com"]}},
        backup_cfg={"enabled": True, "backend": "local", "target": str(tmp_path / "bk")},
        service_scope="user",
        cloudflared_system_config=fake_cf_sys,
    )

    # Stale travel unit pruned; union includes both study (discovered) and spending (selected)
    assert not (out_dir / "travel-planner.service").exists()
    study_unit = (out_dir / "study-studio.service").read_text(encoding="utf-8")
    spending_unit = (out_dir / "spending-tracker.service").read_text(encoding="utf-8")
    for unit_text in (study_unit, spending_unit):
        assert "User=" not in unit_text
        assert "Group=" not in unit_text
        assert "WantedBy=default.target" in unit_text
        assert "Requires=docker.service" not in unit_text
        assert "%t/" in unit_text
        assert f'ExecStart="{spaced_root}/apps/' in unit_text

    # When systemd-analyze is installed, verify the generated user unit with spaces parses cleanly
    if shutil.which("systemd-analyze"):
        py_stub = spaced_root / "apps" / "study-studio" / ".venv" / "bin" / "python"
        py_stub.parent.mkdir(parents=True, exist_ok=True)
        py_stub.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
        py_stub.chmod(0o755)
        verify = subprocess.run(
            ["systemd-analyze", "--user", "verify", str(out_dir / "study-studio.service")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert verify.returncode == 0, f"systemd-analyze failed: {verify.stderr}"

    # Tunnel UUID preserved + unioned apps + effective custom ports for study
    cf_text = (out_dir / "cloudflared-config.yml").read_text(encoding="utf-8")
    assert "tunnel: 11111111-2222-3333-4444-555555555555" in cf_text
    assert "credentials-file: /etc/cloudflared/11111111-2222-3333-4444-555555555555.json" in cf_text
    assert "http://127.0.0.1:18080" in cf_text
    assert "http://127.0.0.1:18081" in cf_text
    assert "spending.example.com" in cf_text

    # worker-deploy.sh preserved PUSH_KV_ID & DISABLE_PUSH and quoted repo path with spaces
    wd_text = (out_dir / "worker-deploy.sh").read_text(encoding="utf-8")
    assert "PUSH_KV_ID=kv-ns-99999" in wd_text
    assert "DISABLE_PUSH=1" in wd_text
    assert "study.example.com" in wd_text
    assert "spending.example.com" in wd_text
    assert subprocess.run(["bash", "-n", str(out_dir / "worker-deploy.sh")], check=False).returncode == 0
    assert subprocess.run(["bash", "-n", str(out_dir / "toolbox-pre-shutdown-backup")], check=False).returncode == 0

    # apps.json covers union and inherited study admins
    apps_json = json.loads((out_dir / "apps.json").read_text(encoding="utf-8"))
    assert set(apps_json["apps"].keys()) == {"study", "spending"}
    assert apps_json["apps"]["study"]["admins"] == ["alice@example.com"]

    # GCE Wake units rendered with real host user (zero YOUR_USER placeholders)
    sync_svc = (out_dir / "wake-hub-sync.service").read_text(encoding="utf-8")
    assert "YOUR_USER" not in sync_svc
    assert (out_dir / "wake-hub-sync.timer").is_file()
    assert (out_dir / "devbox-idle-shutdown.service").is_file()
    assert (out_dir / "devbox-idle-shutdown.timer").is_file()

    # apply-host.sh is chmod 0755, passes bash -n, contains ONLY install/systemctl commands, no Python, no user app units
    apply_sh = out_dir / "apply-host.sh"
    assert stat.S_IMODE(apply_sh.stat().st_mode) == 0o755
    assert subprocess.run(["bash", "-n", str(apply_sh)], check=False).returncode == 0
    apply_text = apply_sh.read_text(encoding="utf-8")
    assert "study-sandbox-firewall.service" in apply_text
    assert "/usr/local/sbin/toolbox-sandbox-firewall" in apply_text
    fw_unit = (out_dir / "study-sandbox-firewall.service").read_text(encoding="utf-8")
    assert "PartOf=docker.service" in fw_unit
    assert "ExecStart=/usr/local/sbin/toolbox-sandbox-firewall" in fw_unit
    assert "/usr/local/bin/toolbox-pre-shutdown-backup" in apply_text
    assert "suite-backup.timer" in apply_text
    assert "wake-hub-sync.timer" in apply_text
    assert "devbox-idle-shutdown.timer" in apply_text
    assert "spending-tracker.service" not in apply_text  # user-scoped, not installed to /etc/systemd/system
    for line in apply_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped == "set -euo pipefail":
            continue
        assert stripped.startswith(("install -m ", "systemctl ")), f"Unexpected command in apply-host.sh: {stripped}"
        assert "python" not in stripped.lower()

    # Re-render in system scope and confirm app units ARE included in apply-host.sh
    render_ops_files(
        spaced_root,
        cat,
        selected_apps=["spending"],
        hosting_mode="domain",
        base_domain="example.com",
        wake_mode="none",
        service_scope="system",
        cloudflared_system_config=fake_cf_sys,
    )
    apply_sys = (out_dir / "apply-host.sh").read_text(encoding="utf-8")
    assert "/etc/systemd/system/spending-tracker.service" in apply_sys
    assert "/etc/systemd/system/study-studio.service" in apply_sys
    assert not (out_dir / "wake-hub-sync.timer").exists()


def test_rootless_user_systemd_install_zero_sudo_and_incremental_add(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import subprocess as sp

    import suite.agent_mode as am

    monkeypatch.setattr(am.sys, "platform", "linux")
    root = _make_mini_toolbox(tmp_path / "repo")
    user_sd = tmp_path / "user_systemd"
    sys_sd = tmp_path / "sys_systemd"
    sys_sd.mkdir()
    allowlist_dir = tmp_path / "allowlists"

    commands_seen: list[list[str]] = []

    def _fake_run(cmd: list[str], *args: Any, **kwargs: Any) -> sp.CompletedProcess[str]:
        commands_seen.append(list(cmd))
        if cmd[:2] == ["loginctl", "enable-linger"]:
            return sp.CompletedProcess(cmd, 1, stdout="", stderr="Access denied")
        return sp.CompletedProcess(cmd, 0, stdout="active\n", stderr="")

    monkeypatch.setattr(am.subprocess, "run", _fake_run)
    monkeypatch.setattr(am.shutil, "which", lambda name: f"/usr/bin/{name}" if name in {"systemctl", "loginctl"} else None)

    ans1 = tmp_path / "a1.json"
    ans1.write_text(
        json.dumps(
            {
                "apps": ["study"],
                "hosting_mode": "domain",
                "base_domain": "example.com",
                "service_scope": "auto",
                "allowlist_dir": str(allowlist_dir),
                "admin_emails": ["alice@example.com"],
                "setup_firewall": False,
                "build_image": False,
                "systemd_installed": True,  # legacy sticky trap must be IGNORED!
            }
        ),
        encoding="utf-8",
    )

    def _fake_vault(**kwargs: Any) -> VaultSubmitResult:
        return kwargs["on_submit"](
            {
                "gemini_api_key": "AIzaSyFakeTestKey1234567890abcdef",
                "google_oauth_client_id": "1234567890-abc.apps.googleusercontent.com",
            }
        )

    code1, payload1 = run_agent_install(
        root,
        answers_path=ans1,
        vault_runner=_fake_vault,
        key_prober=lambda k: (True, "ok"),
        check_docker=False,
        bootstrap_venvs=False,
        user_systemd_dir=user_sd,
        system_systemd_dir=sys_sd,
    )
    assert code1 == EXIT_OK
    assert payload1["service_scope"] == "user"
    assert (user_sd / "study-studio.service").is_file()
    assert not any(cmd[0] == "sudo" for cmd in commands_seen)
    assert ["systemctl", "--user", "daemon-reload"] in commands_seen
    assert ["systemctl", "--user", "enable", "--now", "study-studio.service"] in commands_seen
    assert payload1["linger_enabled"] is False
    assert any("enable-linger" in w for w in payload1["warnings"])

    # Now add a second app (spending) with legacy sticky systemd_installed: true -> MUST still install & enable!
    commands_seen.clear()
    ans2 = tmp_path / "a2.json"
    ans2.write_text(
        json.dumps(
            {
                "apps": ["spending"],
                "hosting_mode": "domain",
                "base_domain": "example.com",
                "service_scope": "auto",
                "allowlist_dir": str(allowlist_dir),
                "admin_emails": ["alice@example.com"],
                "setup_firewall": False,
                "build_image": False,
                "systemd_installed": True,
            }
        ),
        encoding="utf-8",
    )

    def _vault_should_not_run(**kwargs: Any) -> VaultSubmitResult:
        raise AssertionError("Vault should have been skipped via sibling secret reuse!")

    code2, payload2 = run_agent_install(
        root,
        answers_path=ans2,
        vault_runner=_vault_should_not_run,
        check_docker=False,
        bootstrap_venvs=False,
        user_systemd_dir=user_sd,
        system_systemd_dir=sys_sd,
    )
    assert code2 == EXIT_OK
    assert payload2["service_scope"] == "user"
    assert "spending-tracker.service" in payload2["user_services_installed"]
    assert (user_sd / "spending-tracker.service").is_file()
    assert ["systemctl", "--user", "enable", "--now", "spending-tracker.service"] in commands_seen
    assert not any(cmd[0] == "sudo" for cmd in commands_seen)


def test_system_scope_live_check_emits_single_apply_host_action(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import subprocess as sp

    import suite.agent_mode as am

    monkeypatch.setattr(am.sys, "platform", "linux")
    root = _make_mini_toolbox(tmp_path / "repo")
    sys_sd = tmp_path / "sys_systemd"
    sys_sd.mkdir()
    # Pre-seed a legacy system unit so auto resolves to "system"
    (sys_sd / "study-studio.service").write_text("[Unit]\nDescription=old\n", encoding="utf-8")

    def _fake_run(cmd: list[str], *args: Any, **kwargs: Any) -> sp.CompletedProcess[str]:
        if cmd[0] == "sudo":
            return sp.CompletedProcess(cmd, 1, stdout="", stderr="sudo: a password is required")
        return sp.CompletedProcess(cmd, 3, stdout="inactive\n", stderr="")

    monkeypatch.setattr(am.subprocess, "run", _fake_run)

    ans = tmp_path / "sys_ans.json"
    ans.write_text(
        json.dumps(
            {
                "apps": ["study"],
                "hosting_mode": "domain",
                "base_domain": "example.com",
                "allowlist_dir": str(tmp_path / "allowlists"),
                "admin_emails": ["alice@example.com"],
                "build_image": False,
                "setup_firewall": True,
                "firewall_configured": True,  # sticky trap ignored!
                "systemd_installed": True,    # sticky trap ignored!
            }
        ),
        encoding="utf-8",
    )

    def _fake_vault(**kwargs: Any) -> VaultSubmitResult:
        return kwargs["on_submit"](
            {
                "gemini_api_key": "AIzaSyFakeTestKey1234567890abcdef",
                "google_oauth_client_id": "1234567890-abc.apps.googleusercontent.com",
            }
        )

    code, payload = run_agent_install(
        root,
        answers_path=ans,
        vault_runner=_fake_vault,
        key_prober=lambda k: (True, "ok"),
        check_docker=False,
        bootstrap_venvs=False,
        system_systemd_dir=sys_sd,
    )
    assert code == EXIT_NEEDS_INPUT
    assert payload["status"] == "needs_action"
    assert payload["action"] == "apply_host_ops"
    assert any("apply-host.sh" in step for step in payload["instructions"])
    assert payload["resume_answers_hint"] == {}


def test_incremental_sibling_secret_reuse_union_bridges_base_domain_and_empty_wake_origin(
    tmp_path: Path,
) -> None:
    root = _make_mini_toolbox(tmp_path / "repo")
    allowlist_dir = tmp_path / "allowlists"
    ans1 = tmp_path / "ans1.json"
    ans1.write_text(
        json.dumps(
            {
                "apps": ["portfolio"],
                "hosting_mode": "domain",
                "base_domain": "example.com",
                "wake_mode": "none",
                "allowlist_dir": str(allowlist_dir),
                "admin_emails": ["alice@example.com"],
                "install_systemd": False,
                "setup_firewall": False,
                "build_image": False,
            }
        ),
        encoding="utf-8",
    )

    def _fake_vault(**kwargs: Any) -> VaultSubmitResult:
        return kwargs["on_submit"](
            {
                "gemini_api_key": "AIzaSyFakeSharedKey1234567890abcdef",
                "google_oauth_client_id": "9999999999-xyz.apps.googleusercontent.com",
            }
        )

    code1, _ = run_agent_install(
        root,
        answers_path=ans1,
        vault_runner=_fake_vault,
        key_prober=lambda k: (True, "ok"),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code1 == EXIT_OK
    p_env = parse_env_file(root / "apps" / "portfolio-planner" / ".env")
    assert p_env["BASE_DOMAIN"] == "example.com"
    assert p_env["WAKE_ORIGIN"] == ""

    # Second install adds ONLY spending using enable_cross_app_bridges alias, omitting allowlist_dir
    ans2 = tmp_path / "ans2.json"
    ans2.write_text(
        json.dumps(
            {
                "apps": ["spending"],
                "hosting_mode": "domain",
                "base_domain": "example.com",
                "wake_mode": "none",
                "admin_emails": ["alice@example.com"],
                "enable_cross_app_bridges": True,
                "member_monthly_token_limit": 250000,
                "install_systemd": False,
                "setup_firewall": False,
                "build_image": False,
            }
        ),
        encoding="utf-8",
    )

    vault_called = []

    def _fail_if_vault(**kwargs: Any) -> VaultSubmitResult:
        vault_called.append(True)
        return _fake_vault(**kwargs)

    code2, payload2 = run_agent_install(
        root,
        answers_path=ans2,
        vault_runner=_fail_if_vault,
        key_prober=lambda k: (True, "ok"),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code2 == EXIT_OK
    assert vault_called == []
    assert payload2["bridges_wired"] == ["portfolio->spending"]
    assert payload2["secrets_reused"]["GEMINI_API_KEY"]["from_app"] == "portfolio"
    assert payload2["secrets_reused"]["GOOGLE_OAUTH_CLIENT_ID"]["from_app"] == "portfolio"
    assert any("https://spending.example.com" in s for s in payload2["next_steps"])
    assert any("cloudflared tunnel route dns" in s and "spending.example.com" in s for s in payload2["next_steps"])

    s_env = parse_env_file(root / "apps" / "spending-tracker" / ".env")
    p_env2 = parse_env_file(root / "apps" / "portfolio-planner" / ".env")
    assert s_env["GEMINI_API_KEY"] == "AIzaSyFakeSharedKey1234567890abcdef"
    assert s_env["GOOGLE_OAUTH_CLIENT_ID"] == "9999999999-xyz.apps.googleusercontent.com"
    assert len(s_env["APP_SECRET_KEY"]) == 64
    assert s_env["APP_SECRET_KEY"] != p_env2["APP_SECRET_KEY"]
    assert s_env["PORTFOLIO_BRIDGE_TOKEN"] == p_env2["INTERNAL_CONTEXT_TOKEN"]
    assert s_env["BASE_DOMAIN"] == "example.com"
    assert s_env["WAKE_ORIGIN"] == ""
    # Inherited sibling allowlist_dir so Suite Switcher sees both apps!
    assert (allowlist_dir / "spending.json").is_file()

    # rotate_secrets: true MUST open vault instead of reusing
    ans3 = tmp_path / "ans3.json"
    ans3.write_text(
        json.dumps(
            {
                "apps": ["spending"],
                "hosting_mode": "domain",
                "base_domain": "example.com",
                "wake_mode": "none",
                "admin_emails": ["alice@example.com"],
                "rotate_secrets": True,
                "install_systemd": False,
                "setup_firewall": False,
                "build_image": False,
            }
        ),
        encoding="utf-8",
    )
    code3, _ = run_agent_install(
        root,
        answers_path=ans3,
        vault_runner=_fail_if_vault,
        key_prober=lambda k: (True, "ok"),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code3 == EXIT_OK
    assert len(vault_called) == 1


def test_dry_run_plan_computes_exact_changes_without_mutating_disk(tmp_path: Path) -> None:
    root = _make_mini_toolbox(tmp_path / "repo")
    allowlist_dir = tmp_path / "allowlists"
    ans = tmp_path / "plan.json"
    ans.write_text(
        json.dumps(
            {
                "apps": ["portfolio", "spending"],
                "hosting_mode": "domain",
                "base_domain": "example.com",
                "wake_mode": "none",
                "allowlist_dir": str(allowlist_dir),
                "admin_emails": ["alice@example.com"],
                "enable_cross_app_bridges": True,
                "skip_image_build": True,
            }
        ),
        encoding="utf-8",
    )

    code, payload = run_agent_install(
        root,
        answers_path=ans,
        dry_run=True,
        check_docker=False,
        bootstrap_venvs=False,
        system_systemd_dir=tmp_path / "sys_empty",
    )
    assert code == EXIT_OK
    assert payload["dry_run"] is True
    assert payload["status"] == "dry_run"
    assert payload["bridges_wired"] == ["portfolio->spending"]
    assert "GEMINI_API_KEY" in payload["secrets"]["missing"]
    assert "GOOGLE_OAUTH_CLIENT_ID" in payload["secrets"]["missing"]
    assert payload["secrets"]["vault_required"] is True
    assert "BASE_DOMAIN" in payload["env_plan"]["portfolio"]["set_keys"]
    assert "WAKE_ORIGIN" in payload["env_plan"]["portfolio"]["clear_keys"]
    assert "PORTFOLIO_BRIDGE_URL" in payload["env_plan"]["spending"]["set_keys"]
    assert any(p.endswith("apply-host.sh") for p in payload["ops_files"])
    assert any(p.endswith("cloudflared-config.yml") for p in payload["ops_files"])

    # Verify ZERO mutations on disk
    assert not (root / "apps" / "portfolio-planner" / ".env").exists()
    assert not (root / "apps" / "spending-tracker" / ".env").exists()
    assert not allowlist_dir.exists()
    assert not (root / "ops" / "generated").exists()


def test_macos_activity_file_and_firewall_warning(tmp_path: Path, monkeypatch: Any) -> None:
    import suite.agent_mode as am

    monkeypatch.setattr(am.sys, "platform", "darwin")
    root = _make_mini_toolbox(tmp_path / "repo")
    ans = tmp_path / "mac.json"
    ans.write_text(
        json.dumps(
            {
                "apps": ["study"],
                "hosting_mode": "local",
                "allowlist_dir": str(tmp_path / "allowlists"),
                "admin_emails": ["alice@example.com"],
                "local_dev_bypass": True,
                "setup_firewall": False,
                "build_image": False,
            }
        ),
        encoding="utf-8",
    )

    def _fake_vault(**kwargs: Any) -> VaultSubmitResult:
        return kwargs["on_submit"]({"gemini_api_key": "AIzaSyFakeMacKey1234567890abcdef"})

    code, payload = run_agent_install(
        root,
        answers_path=ans,
        vault_runner=_fake_vault,
        key_prober=lambda k: (True, "ok"),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code == EXIT_OK
    assert payload["service_scope"] == "local"
    study_env = parse_env_file(root / "apps" / "study-studio" / ".env")
    assert not study_env["STUDY_ACTIVITY_FILE"].startswith("/run/")
    assert study_env["STUDY_ACTIVITY_FILE"].endswith("data/.last-active")
    assert any("iptables" in w.lower() for w in payload["warnings"])


def test_docker_build_redirects_stdout_to_stderr_and_skip_image_build(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import subprocess as sp
    import sys

    import suite.agent_mode as am

    captured_kwargs: list[dict[str, Any]] = []

    def _fake_run(cmd: list[str], *args: Any, **kwargs: Any) -> sp.CompletedProcess[str]:
        captured_kwargs.append(kwargs)
        return sp.CompletedProcess(cmd, 0)

    monkeypatch.setattr(am.subprocess, "run", _fake_run)
    am.build_agent_image(REPO_ROOT)
    assert captured_kwargs and captured_kwargs[0].get("stdout") is sys.stderr

    # Verify skip_image_build skips docker_runner
    root = _make_mini_toolbox(tmp_path / "repo")
    ans = tmp_path / "skip_build.json"
    ans.write_text(
        json.dumps(
            {
                "apps": ["focus"],
                "hosting_mode": "local",
                "allowlist_dir": str(tmp_path / "allowlists"),
                "admin_emails": ["alice@example.com"],
                "local_dev_bypass": True,
                "skip_image_build": True,
                "setup_firewall": False,
                "install_systemd": False,
            }
        ),
        encoding="utf-8",
    )
    built = []
    code, payload = run_agent_install(
        root,
        answers_path=ans,
        vault_runner=lambda **kw: kw["on_submit"]({"gemini_api_key": "AIzaSyFakeSkipKey1234567890abcdef"}),
        key_prober=lambda k: (True, "ok"),
        docker_runner=lambda r, c: built.append(True),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code == EXIT_OK
    assert built == []
    assert payload["image_built"] is False


def test_local_install_refuses_explicit_portal_allowlist_dir(tmp_path: Path) -> None:
    root = _make_mini_toolbox(tmp_path / "repo")
    directory = tmp_path / "custom-sync"
    directory.mkdir()
    (directory / ".wake-hub").write_text("managed\n")
    policy = directory / "study.json"
    original = json.dumps({"admins": [], "members": []})
    policy.write_text(original)
    answers = tmp_path / "answers.json"
    answers.write_text(json.dumps({
        "apps": ["study"],
        "hosting_mode": "local",
        "wake_mode": "none",
        "allowlist_dir": str(directory),
        "admin_emails": ["new@example.com"],
        "local_dev_bypass": True,
    }))
    code, result = run_agent_install(root, answers_path=answers, check_docker=False, bootstrap_venvs=False)
    assert code == EXIT_INVALID_ANSWERS
    assert "Wake Portal" in result["message"]
    assert policy.read_text() == original
    assert not (root / "apps/study-studio/.env").exists()


def test_users_atomic_validation_demotion_and_install_preserves_members(tmp_path: Path) -> None:
    from suite.agent_mode import EXIT_ERROR

    root = _make_mini_toolbox(tmp_path / "repo")
    allowlist_dir = tmp_path / "allowlists"
    ans = tmp_path / "ans.json"
    ans.write_text(
        json.dumps(
            {
                "apps": ["study", "spending"],
                "hosting_mode": "local",
                "allowlist_dir": str(allowlist_dir),
                "admin_emails": ["alice@example.com"],
                "app_access": {
                    "study": {"admins": ["alice@example.com", "bob@example.com"], "members": []},
                    "spending": {"admins": ["alice@example.com"], "members": []},
                },
                "local_dev_bypass": True,
                "install_systemd": False,
                "setup_firewall": False,
                "build_image": False,
            }
        ),
        encoding="utf-8",
    )

    code, _ = run_agent_install(
        root,
        answers_path=ans,
        vault_runner=lambda **kw: kw["on_submit"]({"gemini_api_key": "AIzaSyFakeUserKey1234567890abcdef"}),
        key_prober=lambda k: (True, "ok"),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code == EXIT_OK

    # 1. Atomic validation: removing alice from BOTH study (2 admins) and spending (1 admin) MUST fail WITHOUT mutating study!
    rc_rm, _ = run_agent_users(root, action="remove", emails=["alice@example.com"], apps=["study", "spending"])
    assert rc_rm == EXIT_ERROR
    study_al = json.loads((allowlist_dir / "study.json").read_text(encoding="utf-8"))
    assert "alice@example.com" in study_al["admins"]

    # 2. Admin -> member demotion works cleanly when another admin remains, and refuses atomically on last admin
    rc_demote_fail, _ = run_agent_users(root, action="add", emails=["alice@example.com"], apps=["study", "spending"], role="member")
    assert rc_demote_fail == EXIT_ERROR
    study_al2 = json.loads((allowlist_dir / "study.json").read_text(encoding="utf-8"))
    assert "alice@example.com" in study_al2["admins"]

    rc_demote_ok, res_demote = run_agent_users(root, action="add", emails=["bob@example.com"], apps=["study"], role="member")
    assert rc_demote_ok == EXIT_OK
    assert res_demote["apps"]["study"]["admins"] == ["alice@example.com"]
    assert res_demote["apps"]["study"]["members"] == ["bob@example.com"]

    # 3. Membership changes and reinstall both preserve unrelated policy fields.
    spending_path = allowlist_dir / "spending.json"
    settings = {
        "name": "Shared Ledger",
        "limits": {"member_monthly_token_limit": 500},
        "models": {"member_default_effort": "low"},
        "model_defaults": {"admin_chat": "test-model"},
    }
    spending_path.write_text(json.dumps({**json.loads(spending_path.read_text()), **settings}))
    for action in ("add", "promote", "demote", "remove"):
        rc, _ = run_agent_users(root, action=action, emails=["carol@example.com"], apps=["spending"])
        assert rc == EXIT_OK
        assert settings.items() <= json.loads(spending_path.read_text()).items()

    rc_add, _ = run_agent_users(root, action="add", emails=["carol@example.com"], apps=["spending"], role="member")
    assert rc_add == EXIT_OK

    code_rerun, _ = run_agent_install(
        root,
        answers_path=ans,
        vault_runner=lambda **kw: (_ for _ in ()).throw(AssertionError("Vault should not reopen")),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code_rerun == EXIT_OK
    spending_al = json.loads((allowlist_dir / "spending.json").read_text(encoding="utf-8"))
    assert "carol@example.com" in spending_al["members"]
    assert settings.items() <= spending_al.items()

    # A malformed policy must survive a failed command for manual repair.
    spending_path.write_text('{"admins": "malformed"}')
    rc, _ = run_agent_users(root, action="add", emails=["carol@example.com"], apps=["spending"])
    assert rc == EXIT_ERROR
    assert spending_path.read_text() == '{"admins": "malformed"}'


def test_doctor_effective_ports_scopes_hooks_cloudflared_backup_and_wake_timers(
    tmp_path: Path, monkeypatch: Any
) -> None:
    import os

    import suite.doctor as doc_mod

    monkeypatch.setattr(doc_mod.sys, "platform", "linux")
    root = _make_mini_toolbox(tmp_path / "repo")
    allowlist_dir = tmp_path / "allowlists"
    allowlist_dir.mkdir()
    (allowlist_dir / "study.json").write_text(json.dumps({"admins": ["alice@example.com"], "members": []}), encoding="utf-8")
    (allowlist_dir / "spending.json").write_text(json.dumps({"admins": ["alice@example.com"], "members": []}), encoding="utf-8")

    # Configure study with custom ports in .env and spending with Wake + custom hook
    study_env = root / "apps" / "study-studio" / ".env"
    study_env.write_text(
        f"STUDY_ORIGIN=https://study.example.com\n"
        f"BASE_DOMAIN=example.com\n"
        f"STUDIO_PORT=19080\n"
        f"ARTIFACT_PORT=19081\n"
        f"WAKE_ORIGIN=https://wake.example.com\n"
        f"ALLOWLIST_FILE={allowlist_dir / 'study.json'}\n"
        f"APP_SECRET_KEY={'a' * 64}\n"
        f"GEMINI_API_KEY=AIzaSyFakeDoctorKey1234567890abcdef\n"
        f"GOOGLE_OAUTH_CLIENT_ID=123456-abc.apps.googleusercontent.com\n",
        encoding="utf-8",
    )
    os.chmod(study_env, 0o600)

    spending_env = root / "apps" / "spending-tracker" / ".env"
    spending_env.write_text(
        f"SPENDING_ORIGIN=https://spending.example.com\n"
        f"BASE_DOMAIN=example.com\n"
        f"SPENDING_PORT=19110\n"
        f"ALLOWLIST_FILE={allowlist_dir / 'spending.json'}\n"
        f"APP_SECRET_KEY={'b' * 64}\n"
        f"GEMINI_API_KEY=AIzaSyFakeDoctorKey1234567890abcdef\n"
        f"GOOGLE_OAUTH_CLIENT_ID=123456-abc.apps.googleusercontent.com\n",
        encoding="utf-8",
    )
    os.chmod(spending_env, 0o600)

    # Set up user unit for study, system unit for spending, backup config + timer + hook, and Wake timers
    user_sd = tmp_path / "user_sd"
    sys_sd = tmp_path / "sys_sd"
    user_sd.mkdir()
    sys_sd.mkdir()
    (user_sd / "study-studio.service").write_text("[Unit]\n", encoding="utf-8")
    (sys_sd / "spending-tracker.service").write_text("[Unit]\n", encoding="utf-8")
    (sys_sd / "suite-backup.timer").write_text("[Timer]\n", encoding="utf-8")
    (sys_sd / "wake-hub-sync.timer").write_text("[Timer]\n", encoding="utf-8")
    (sys_sd / "devbox-idle-shutdown.timer").write_text("[Timer]\n", encoding="utf-8")

    pre_hook = tmp_path / "toolbox-pre-shutdown-backup"
    pre_hook.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    os.chmod(pre_hook, 0o755)
    (root / ".setup").mkdir()
    (root / ".setup" / "backup.json").write_text(json.dumps({"enabled": True, "backend": "local", "target": "/tmp/b"}), encoding="utf-8")

    # Add a BROKEN custom hook to spending -> doctor must flag custom_hooks error
    sp_data = root / "apps" / "spending-tracker" / "data"
    sp_data.mkdir(parents=True, exist_ok=True)
    (sp_data / "custom_parsers.py").write_text("CUSTOM_TRANSFER_PATTERNS = ['[unclosed']\n", encoding="utf-8")

    report = run_doctor(
        root,
        apps=["study", "spending"],
        check_runtime=False,
        user_systemd_dir=user_sd,
        system_systemd_dir=sys_sd,
        pre_shutdown_hook_path=pre_hook,
    )
    assert report["service_scope"] == "mixed"
    assert report["apps"]["study"]["ports"] == [19080, 19081]
    assert report["apps"]["study"]["service_scope"] == "user"
    assert report["apps"]["spending"]["ports"] == [19110]
    assert report["apps"]["spending"]["service_scope"] == "system"

    sp_checks = {c["name"]: c for c in report["apps"]["spending"]["checks"]}
    assert sp_checks["custom_hooks"]["status"] == "error"
    assert report["apps"]["spending"]["ok"] is False

    shared = {c["name"]: c for c in report["shared_checks"]}
    assert "cloudflared" in shared
    assert shared["backup_timer"]["status"] == "ok"
    assert shared["pre_shutdown_backup_hook"]["status"] == "ok"
    assert shared["wake_hub_sync_timer"]["status"] == "ok"
    assert shared["idle_shutdown_timer"]["status"] == "ok"

    # Fix custom hook -> custom_hooks becomes ok
    (sp_data / "custom_parsers.py").write_text("CUSTOM_TRANSFER_PATTERNS = [r'^TRANSFER']\n", encoding="utf-8")
    report2 = run_doctor(
        root,
        apps=["spending"],
        check_runtime=False,
        user_systemd_dir=user_sd,
        system_systemd_dir=sys_sd,
        pre_shutdown_hook_path=pre_hook,
    )
    sp_checks2 = {c["name"]: c for c in report2["apps"]["spending"]["checks"]}
    assert sp_checks2["custom_hooks"]["status"] == "ok"


def test_host_scripts_and_cloudflared_example() -> None:
    idle_text = (REPO_ROOT / "host" / "devbox-idle-shutdown").read_text(encoding="utf-8")
    assert "/run/user/*/*/last-active" in idle_text
    for tool in ("claude", "codex", "gemini", "cursor", "docker", "uv", "npm"):
        assert tool in idle_text
    for folder in ("/.claude", "/.codex", "/.cursor-server"):
        assert folder in idle_text

    fw_text = (REPO_ROOT / "host" / "setup-firewall.sh").read_text(encoding="utf-8")
    assert "SANDBOX_NET:-study_sandbox_net" in fw_text
    assert "SANDBOX_BRIDGE:-br-study-sbx" in fw_text
    assert "SANDBOX_SUBNET:-172.30.0.0/24" in fw_text
    assert "SANDBOX_RESTRICTED_NET:-study_sandbox_restricted_net" in fw_text
    assert "SANDBOX_RESTRICTED_BRIDGE:-br-sbx-strict" in fw_text
    for bridge_match in re.findall(r"SANDBOX(?:_RESTRICTED)?_BRIDGE:-([^}\s]+)", fw_text):
        assert len(bridge_match) <= 15, f"Linux bridge name {bridge_match!r} exceeds 15-char IFNAMSIZ limit"
    for chain_match in re.findall(r"rebuild_input_chain\s+\w+\s+([A-Za-z0-9_-]+)", fw_text):
        assert len(chain_match) <= 29, f"iptables chain name {chain_match!r} exceeds 29-char limit"

    cf_example = (REPO_ROOT / "host" / "cloudflared-config.example.yml").read_text(encoding="utf-8")
    assert "app2" not in cf_example
    for host in ("study.example.com", "artifacts.example.com", "portfolio.example.com", "spending.example.com", "giving.example.com", "picks.example.com"):
        assert host in cf_example


def test_learn_shares_artifacts_subdomain_with_path_precedence_and_youtube_key(tmp_path: Path) -> None:
    root = _make_mini_toolbox(tmp_path)
    allowlist_dir = tmp_path / "allowlists"
    answers_path = tmp_path / "answers.json"
    answers_path.write_text(
        json.dumps(
            {
                "apps": ["study", "learn"],
                "hosting_mode": "domain",
                "base_domain": "example.com",
                "wake_mode": "none",
                "allowlist_dir": str(allowlist_dir),
                "admin_emails": ["alice@example.com"],
                "admin_auth_mode": "api_key",
                "youtube_enabled": True,
                "install_systemd": False,
                "setup_firewall": False,
                "build_image": False,
            }
        ),
        encoding="utf-8",
    )

    def _fake_vault(**kwargs: Any) -> VaultSubmitResult:
        return kwargs["on_submit"](
            {
                "gemini_api_key": "AIzaSyFakeTestKey1234567890abcdef",
                "google_oauth_client_id": "1234567890-abc.apps.googleusercontent.com",
                "youtube_api_key": "AIzaSyFakeYouTubeKey9876543210xyz",
            }
        )

    code, _ = run_agent_install(
        root,
        answers_path=answers_path,
        json_output=True,
        vault_runner=_fake_vault,
        key_prober=lambda k: (True, "Verified mock key"),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code == EXIT_OK

    learn_env = parse_env_file(root / "apps" / "learn" / ".env")
    assert learn_env["LEARN_ORIGIN"] == "https://learn.example.com"
    assert learn_env["LEARN_ARTIFACT_ORIGIN"] == "https://artifacts.example.com"
    assert learn_env["YOUTUBE_API_KEY"] == "AIzaSyFakeYouTubeKey9876543210xyz"

    cf = (root / "ops" / "generated" / "cloudflared-config.yml").read_text(encoding="utf-8")
    learn_rule_idx = cf.index("path: ^/learn(/|$)")
    learn_svc_idx = cf.index("service: http://127.0.0.1:8191")
    study_art_idx = cf.index("service: http://127.0.0.1:8081")
    assert learn_rule_idx < learn_svc_idx < study_art_idx


def test_catalog_driven_tmdb_youtube_routing_secret_scanner_backup_preserve_and_envfile_roundtrip(
    tmp_path: Path,
) -> None:
    from suite.agent_mode import run_agent_secrets
    from suite.envfile import upsert_env_file

    root = _make_mini_toolbox(tmp_path / "repo")
    allowlist_dir = tmp_path / "allowlists"

    # 1. Secret scanner rejects GOCSPX, ya29, client_id, PEM key, 64-hex token, and embedded Sentry DSN
    for bad_val in (
        "GOCSPX-abcdef1234567890",
        "ya29.a0AfH6SMC1234567890abcdef",
        "123456789012-abcdef123456.apps.googleusercontent.com",
        "-----BEGIN PRIVATE KEY-----\nMIIE",
        "a1b2c3d4" * 8,
        "prefix https://deadbeef@o123.ingest.sentry.io/456 suffix",
    ):
        bad_ans = tmp_path / "bad_secret_val.json"
        bad_ans.write_text(
            json.dumps(
                {
                    "apps": ["picks"],
                    "hosting_mode": "local",
                    "admin_emails": ["alice@example.com"],
                    "sentry_environment": bad_val,
                }
            ),
            encoding="utf-8",
        )
        rc_bad, _ = run_agent_install(root, answers_path=bad_ans, check_docker=False, bootstrap_venvs=False)
        assert rc_bad == EXIT_INVALID_ANSWERS, f"Expected rejection for {bad_val!r}"

    # 2. Install picks + learn with tmdb_enabled + youtube_enabled -> routes TMDB to picks & YouTube to both
    ans = tmp_path / "picks_learn.json"
    ans.write_text(
        json.dumps(
            {
                "apps": ["learn", "picks"],
                "hosting_mode": "local",
                "allowlist_dir": str(allowlist_dir),
                "admin_emails": ["alice@example.com"],
                "local_dev_bypass": True,
                "youtube_enabled": True,
                "tmdb_enabled": True,
                "install_systemd": False,
                "setup_firewall": False,
                "build_image": False,
                "backup": {"enabled": True, "backend": "local", "target": str(tmp_path / "bkp")},
            }
        ),
        encoding="utf-8",
    )

    def _fake_vault(**kwargs: Any) -> VaultSubmitResult:
        return kwargs["on_submit"](
            {
                "gemini_api_key": "AIzaSyFakeTestKey1234567890abcdef",
                "youtube_api_key": "AIzaSyFakeYouTubeKey9876543210xyz",
                "tmdb_api_key": "tmdb-key-for-picks-12345",
            }
        )

    code, _ = run_agent_install(
        root,
        answers_path=ans,
        vault_runner=_fake_vault,
        key_prober=lambda k: (True, "ok"),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code == EXIT_OK
    picks_env = parse_env_file(root / "apps" / "picks" / ".env")
    learn_env = parse_env_file(root / "apps" / "learn" / ".env")
    assert picks_env["TMDB_API_KEY"] == "tmdb-key-for-picks-12345"
    assert picks_env["YOUTUBE_API_KEY"] == "AIzaSyFakeYouTubeKey9876543210xyz"
    assert learn_env["YOUTUBE_API_KEY"] == "AIzaSyFakeYouTubeKey9876543210xyz"
    assert "TMDB_API_KEY" not in learn_env

    # 3. run_agent_secrets routes YOUTUBE_API_KEY + TMDB_API_KEY via catalog (even when `language` isn't selected!)
    sec_code, _ = run_agent_secrets(
        root,
        apps=["learn", "picks"],
        include_youtube=True,
        include_tmdb=True,
        vault_runner=lambda **kw: kw["on_submit"](
            {
                "gemini_api_key": "AIzaSyFakeRotatedKey1234567890abcd",
                "google_oauth_client_id": "123456-rot.apps.googleusercontent.com",
                "youtube_api_key": "AIzaSyRotatedYouTubeKey1234567890",
                "tmdb_api_key": "tmdb-rotated-key-99999",
            }
        ),
        key_prober=lambda k: (True, "ok"),
    )
    assert sec_code == EXIT_OK
    assert parse_env_file(root / "apps" / "picks" / ".env")["TMDB_API_KEY"] == "tmdb-rotated-key-99999"
    assert parse_env_file(root / "apps" / "picks" / ".env")["YOUTUBE_API_KEY"] == "AIzaSyRotatedYouTubeKey1234567890"
    assert parse_env_file(root / "apps" / "learn" / ".env")["YOUTUBE_API_KEY"] == "AIzaSyRotatedYouTubeKey1234567890"

    # 4. Re-running install with "backup" omitted preserves existing .setup/backup.json & suite-backup.timer!
    assert (root / ".setup" / "backup.json").is_file()
    assert (root / "ops" / "generated" / "suite-backup.timer").is_file()
    ans_no_bkp = tmp_path / "no_bkp.json"
    ans_no_bkp.write_text(
        json.dumps(
            {
                "apps": ["picks"],
                "hosting_mode": "local",
                "allowlist_dir": str(allowlist_dir),
                "admin_emails": ["alice@example.com"],
                "local_dev_bypass": True,
                "install_systemd": False,
                "setup_firewall": False,
                "build_image": False,
            }
        ),
        encoding="utf-8",
    )
    code_nb, _ = run_agent_install(
        root,
        answers_path=ans_no_bkp,
        vault_runner=lambda **kw: (_ for _ in ()).throw(AssertionError("Vault should not reopen")),
        check_docker=False,
        bootstrap_venvs=False,
    )
    assert code_nb == EXIT_OK
    assert (root / ".setup" / "backup.json").is_file()
    assert (root / "ops" / "generated" / "suite-backup.timer").is_file()

    # 5. Doctor skips "backups" freshness warning when backup.json has enabled: false
    (root / ".setup" / "backup.json").write_text(
        json.dumps({"enabled": False, "backend": "local", "target": str(tmp_path / "bkp")}),
        encoding="utf-8",
    )
    doc = run_doctor(root, apps=["picks"], check_runtime=False)
    assert not any(c["name"] == "backups" for c in doc["shared_checks"])

    # 6. envfile roundtrip unescapes \" and \\ in double-quoted values without backslash growth
    env_p = tmp_path / "roundtrip.env"
    tricky = r'hello "world" \ path\to\file'
    for _ in range(3):
        upsert_env_file(env_p, {"TRICKY_VAL": tricky}, ensure_app_secret=False)
        parsed = parse_env_file(env_p)
        assert parsed["TRICKY_VAL"] == tricky


def test_doctor_restricted_network_bridge_ip_and_firewall_script_hash_checks(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    import os

    import suite.doctor as doc_mod
    from toolbox_core.sandbox import RESTRICTED_DEFAULT_APPS

    assert doc_mod._RESTRICTED_DEFAULT_APPS == RESTRICTED_DEFAULT_APPS

    root = _make_mini_toolbox(tmp_path / "repo")
    fw_repo = root / "host" / "setup-firewall.sh"
    fw_repo.parent.mkdir(parents=True, exist_ok=True)
    fw_repo.write_text("#!/usr/bin/env bash\necho firewall v2\n", encoding="utf-8")

    # Configure spending (restricted default) and study (open default)
    allowlist_dir = tmp_path / "allowlists"
    allowlist_dir.mkdir()
    for app_key, app_dir_name in (("spending", "spending-tracker"), ("study", "study-studio")):
        (allowlist_dir / f"{app_key}.json").write_text(
            json.dumps({"admins": ["alice@example.com"], "members": []}),
            encoding="utf-8",
        )
        env_p = root / "apps" / app_dir_name / ".env"
        env_p.write_text(
            f"ALLOWLIST_FILE={allowlist_dir / f'{app_key}.json'}\n"
            f"APP_SECRET_KEY={'c' * 64}\n"
            f"GEMINI_API_KEY=AIzaSyFakeDoctorKey1234567890abcdef\n"
            f"GOOGLE_OAUTH_CLIENT_ID=123456-abc.apps.googleusercontent.com\n",
            encoding="utf-8",
        )
        os.chmod(env_p, 0o600)

    monkeypatch.delenv("TOOLBOX_SANDBOX_EGRESS", raising=False)
    monkeypatch.delenv("SPENDING_SANDBOX_EGRESS", raising=False)
    monkeypatch.delenv("STUDY_SANDBOX_EGRESS", raising=False)
    monkeypatch.setattr(doc_mod.sys, "platform", "linux")
    monkeypatch.setattr(doc_mod.shutil, "which", lambda name: f"/usr/bin/{name}" if name in {"docker", "ip"} else None)

    installed_fw = tmp_path / "toolbox-sandbox-firewall"
    installed_fw.write_text(fw_repo.read_text(encoding="utf-8"), encoding="utf-8")

    mock_state: dict[str, tuple[int, str]] = {
        "docker_info": (0, "27.0.0"),
        "image": (0, f"{os.getuid()}:{os.getgid()}"),
        "open_net": (0, "[]"),
        "strict_net": (0, "true|br-sbx-strict|false"),
        "ip_addr": (0, "4: br-sbx-strict    inet 172.31.0.1/24 brd 172.31.0.255 scope global br-sbx-strict"),
    }

    def _fake_quiet(cmd: list[str], *, timeout: float = 10.0) -> tuple[int, str]:
        if cmd[:2] == ["docker", "info"]:
            return mock_state["docker_info"]
        if cmd[:3] == ["docker", "image", "inspect"]:
            return mock_state["image"]
        if cmd[:3] == ["docker", "network", "inspect"] and "study_sandbox_restricted_net" in cmd:
            return mock_state["strict_net"]
        if cmd[:3] == ["docker", "network", "inspect"]:
            return mock_state["open_net"]
        if cmd[:4] == ["ip", "-4", "addr", "show"]:
            return mock_state["ip_addr"]
        return 0, ""

    monkeypatch.setattr(doc_mod, "_run_quiet", _fake_quiet)

    # 1. All green: restricted network valid, 172.31.0.1 present, firewall script SHA-256 matches.
    rep_ok = run_doctor(
        root,
        apps=["spending"],
        check_runtime=False,
        installed_firewall_script_path=installed_fw,
    )
    shared_ok = {c["name"]: c for c in rep_ok["shared_checks"]}
    assert shared_ok["sandbox_restricted_network"]["status"] == "ok"
    assert "172.31.0.1" in shared_ok["sandbox_restricted_network"]["detail"]
    assert shared_ok["sandbox_firewall_script_sync"]["status"] == "ok"

    # 2. Stale installed firewall script -> warn with clear remediation.
    installed_fw.write_text("#!/usr/bin/env bash\necho old firewall v1\n", encoding="utf-8")
    rep_stale = run_doctor(
        root,
        apps=["spending"],
        check_runtime=False,
        installed_firewall_script_path=installed_fw,
    )
    shared_stale = {c["name"]: c for c in rep_stale["shared_checks"]}
    assert shared_stale["sandbox_firewall_script_sync"]["status"] == "warn"
    assert "apply-host.sh" in shared_stale["sandbox_firewall_script_sync"]["detail"]
    assert "host/setup-firewall.sh" in shared_stale["sandbox_firewall_script_sync"]["detail"]

    # 3. Missing installed firewall script -> warn (never crashes/errors on dev hosts).
    installed_fw.unlink()
    rep_missing_fw = run_doctor(
        root,
        apps=["spending"],
        check_runtime=False,
        installed_firewall_script_path=installed_fw,
    )
    shared_mfw = {c["name"]: c for c in rep_missing_fw["shared_checks"]}
    assert shared_mfw["sandbox_firewall_script_sync"]["status"] == "warn"
    assert "apply-host.sh" in shared_mfw["sandbox_firewall_script_sync"]["detail"]

    # 4. Missing 172.31.0.1 on br-sbx-strict -> error for restricted app, warn for open-only app.
    mock_state["ip_addr"] = (1, 'Device "br-sbx-strict" does not exist.')
    rep_no_ip = run_doctor(root, apps=["spending"], check_runtime=False, installed_firewall_script_path=installed_fw)
    shared_no_ip = {c["name"]: c for c in rep_no_ip["shared_checks"]}
    assert shared_no_ip["sandbox_restricted_network"]["status"] == "error"
    assert "172.31.0.1" in shared_no_ip["sandbox_restricted_network"]["detail"]
    assert "setup-firewall.sh" in shared_no_ip["sandbox_restricted_network"]["detail"]

    rep_open_only = run_doctor(root, apps=["study"], check_runtime=False, installed_firewall_script_path=installed_fw)
    shared_open = {c["name"]: c for c in rep_open_only["shared_checks"]}
    assert shared_open["sandbox_restricted_network"]["status"] == "warn"

    # 5. Misconfigured restricted network (Internal=false) -> error for spending.
    mock_state["strict_net"] = (0, "false|br-sbx-strict|true")
    rep_bad_opts = run_doctor(root, apps=["spending"], check_runtime=False, installed_firewall_script_path=installed_fw)
    shared_bad = {c["name"]: c for c in rep_bad_opts["shared_checks"]}
    assert shared_bad["sandbox_restricted_network"]["status"] == "error"
    assert "misconfigured" in shared_bad["sandbox_restricted_network"]["detail"]

    # 6. macOS host with missing restricted network -> warn only, no crash or error.
    monkeypatch.setattr(doc_mod.sys, "platform", "darwin")
    mock_state["strict_net"] = (1, "Error: No such network: study_sandbox_restricted_net")
    rep_mac = run_doctor(root, apps=["spending"], check_runtime=False, installed_firewall_script_path=installed_fw)
    shared_mac = {c["name"]: c for c in rep_mac["shared_checks"]}
    assert shared_mac["sandbox_restricted_network"]["status"] == "warn"
    assert "sandbox_firewall_script_sync" not in shared_mac


def test_agent_mode_compute_host_apply_reasons_checks_restricted_net_and_firewall_hash(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    import subprocess as sp

    import suite.agent_mode as am
    from suite.catalog import load_catalog

    root = _make_mini_toolbox(tmp_path / "repo")
    cat = load_catalog(root)
    fw_repo = root / cat.sandbox.firewall_script
    fw_repo.parent.mkdir(parents=True, exist_ok=True)
    fw_repo.write_text("#!/usr/bin/env bash\necho firewall v2\n", encoding="utf-8")

    out_dir = root / "ops" / "generated"
    out_dir.mkdir(parents=True, exist_ok=True)
    fw_gen = out_dir / "study-sandbox-firewall.service"
    fw_gen.write_text("[Unit]\nDescription=fw\n", encoding="utf-8")

    sys_sd = tmp_path / "sys_sd"
    sys_sd.mkdir()
    (sys_sd / "study-sandbox-firewall.service").write_text("[Unit]\nDescription=fw\n", encoding="utf-8")

    installed_fw = tmp_path / "toolbox-sandbox-firewall"
    installed_fw.write_text(fw_repo.read_text(encoding="utf-8"), encoding="utf-8")
    hook_bin = tmp_path / "pre-shutdown-hook"

    state = {
        "open_ok": True,
        "strict_out": "true|br-sbx-strict|false",
        "strict_rc": 0,
        "svc_active": True,
    }

    def _fake_run(cmd: list[str], *args: Any, **kwargs: Any) -> sp.CompletedProcess[str]:
        if cmd[:3] == ["docker", "network", "inspect"] and "study_sandbox_restricted_net" in cmd:
            return sp.CompletedProcess(cmd, state["strict_rc"], stdout=state["strict_out"], stderr="")
        if cmd[:3] == ["docker", "network", "inspect"]:
            return sp.CompletedProcess(cmd, 0 if state["open_ok"] else 1, stdout="[]", stderr="")
        if cmd[:2] == ["systemctl", "is-active"]:
            return sp.CompletedProcess(cmd, 0 if state["svc_active"] else 3, stdout="active\n", stderr="")
        return sp.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(am.subprocess, "run", _fake_run)

    # All healthy & matching -> zero apply reasons.
    reasons_ok = am._compute_host_apply_reasons(
        root,
        cat,
        union_apps=["spending"],
        service_scope="user",
        setup_firewall=True,
        install_systemd=True,
        check_docker=True,
        backup_cfg=None,
        wake_mode="none",
        system_systemd_dir=sys_sd,
        pre_shutdown_hook_path=hook_bin,
        dry_run=False,
        installed_firewall_script_path=installed_fw,
    )
    assert reasons_ok == []

    # Missing restricted network triggers apply-host.sh even though open network exists!
    state["strict_rc"] = 1
    state["strict_out"] = ""
    reasons_no_strict = am._compute_host_apply_reasons(
        root,
        cat,
        union_apps=["spending"],
        service_scope="user",
        setup_firewall=True,
        install_systemd=True,
        check_docker=True,
        backup_cfg=None,
        wake_mode="none",
        system_systemd_dir=sys_sd,
        pre_shutdown_hook_path=hook_bin,
        dry_run=False,
        installed_firewall_script_path=installed_fw,
    )
    assert any("study_sandbox_restricted_net" in r for r in reasons_no_strict)

    # Restore restricted net, make installed firewall script stale -> triggers apply-host.sh!
    state["strict_rc"] = 0
    state["strict_out"] = "true|br-sbx-strict|false"
    installed_fw.write_text("#!/usr/bin/env bash\necho old firewall v1\n", encoding="utf-8")
    reasons_stale_fw = am._compute_host_apply_reasons(
        root,
        cat,
        union_apps=["spending"],
        service_scope="user",
        setup_firewall=True,
        install_systemd=True,
        check_docker=True,
        backup_cfg=None,
        wake_mode="none",
        system_systemd_dir=sys_sd,
        pre_shutdown_hook_path=hook_bin,
        dry_run=False,
        installed_firewall_script_path=installed_fw,
    )
    assert any("stale" in r for r in reasons_stale_fw)
