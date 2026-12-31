from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from toolbox_core.config import (
    WEAK_APP_SECRETS,
    AllowlistPolicyCache,
    build_suite_switcher_payload,
    default_activity_file,
    derive_suite_app_url,
    find_monorepo_root,
    get_suite_apps_for_user,
    load_base_settings,
    load_catalog_suite_apps,
    touch_activity,
    validate_https_runtime,
)


def _write_json(path: Path, doc: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")


def _make_sample_catalog(root: Path) -> None:
    _write_json(
        root / "catalog.json",
        {
            "schema_version": 1,
            "suite_name": "Test Toolbox",
            "apps": {
                "study": {
                    "name": "Study Studio",
                    "tagline": "AI tutor",
                    "path": "apps/study-studio",
                    "accent": {"light": "#1e4e79", "dark": "#6cb2eb"},
                    "ports": {"main": 8080},
                    "subdomains": {"main": "study"},
                    "env_prefix": "STUDY",
                    "port_env": "STUDIO_PORT",
                    "service_name": "study-studio",
                    "runtime_dir": "study-studio",
                    "dev_bypass_env": "STUDY_DEV_BYPASS_EMAIL",
                },
                "notes": {
                    "name": "Field Notes",
                    "tagline": "Custom notes",
                    "path": "apps/field-notes",
                    "accent": {"light": "#225566", "dark": "#77bbcc"},
                    "ports": {"main": 8170},
                    "subdomains": {"main": "my-notes"},
                    "env_prefix": "NOTES",
                    "port_env": "NOTES_PORT",
                    "service_name": "field-notes",
                    "runtime_dir": "field-notes",
                    "dev_bypass_env": "NOTES_DEV_BYPASS_EMAIL",
                },
            },
        },
    )


def test_weak_app_secrets_covers_all_defaults() -> None:
    expected = {
        "",
        "dev-insecure-change-me",
        "dev-only-giving-secret",
        "dev-only-tax-secret",
        "dev-only-spending-secret",
        "dev-only-portfolio-secret",
        "dev-only-health-secret",
        "dev-only-focus-secret",
        "dev-only-language-secret",
        "dev-only-travel-secret",
        "dev-only-secret",
        "change-me",
        "changeme",
        "replace-me",
    }
    assert expected.issubset(WEAK_APP_SECRETS)


def test_find_monorepo_root(tmp_path: Path) -> None:
    repo_root = find_monorepo_root(Path(__file__))
    assert repo_root is not None
    assert (repo_root / "catalog.json").is_file()

    nested = tmp_path / "a" / "b" / "c"
    nested.mkdir(parents=True)
    assert find_monorepo_root(nested) is None

    (tmp_path / "catalog.json").write_text("{}", encoding="utf-8")
    assert find_monorepo_root(nested) == tmp_path.resolve()


def test_load_catalog_suite_apps_and_local_overlay(tmp_path: Path) -> None:
    # Missing catalog.json falls back gracefully.
    assert load_catalog_suite_apps(tmp_path) == []

    _make_sample_catalog(tmp_path)
    apps = load_catalog_suite_apps(tmp_path)
    assert [a["key"] for a in apps] == ["study", "notes"]
    assert apps[0]["port"] == 8080
    assert apps[0]["port_env"] == "STUDIO_PORT"
    assert apps[1]["subdomain"] == "my-notes"
    assert apps[1]["accent_light"] == "#225566"

    # Mutating returned dict must not corrupt cache.
    apps[0]["name"] = "MUTATED"
    assert load_catalog_suite_apps(tmp_path)[0]["name"] == "Study Studio"

    # Overlay catalog.local.json overrides subdomain & adds a local app.
    _write_json(
        tmp_path / "catalog.local.json",
        {
            "apps": {
                "study": {"subdomains": {"main": "tutor"}, "ports": {"main": 9080}},
                "journal": {
                    "name": "Journal",
                    "tagline": "Private journal",
                    "path": "apps/journal",
                    "accent": {"light": "#333333", "dark": "#cccccc"},
                    "ports": {"main": 8180},
                    "subdomains": {"main": "diary"},
                    "env_prefix": "JOURNAL",
                    "service_name": "journal",
                },
            }
        },
    )
    overlaid = load_catalog_suite_apps(tmp_path)
    by_key = {a["key"]: a for a in overlaid}
    assert by_key["study"]["subdomain"] == "tutor"
    assert by_key["study"]["port"] == 9080
    assert by_key["study"]["accent_light"] == "#1e4e79"  # preserved from base
    assert by_key["journal"]["subdomain"] == "diary"
    assert by_key["journal"]["port_env"] == "JOURNAL_PORT"


def test_load_catalog_suite_apps_real_repo() -> None:
    root = find_monorepo_root(Path(__file__))
    assert root is not None
    apps = load_catalog_suite_apps(root)
    keys = [a["key"] for a in apps]
    for required in (
        "study",
        "travel",
        "portfolio",
        "spending",
        "health",
        "habits",
        "language",
        "giving",
        "decisions",
        "schedule",
        "learn",
        "picks",
    ):
        assert required in keys


def test_derive_suite_app_url_domain_wake_and_local_modes(tmp_path: Path) -> None:
    _make_sample_catalog(tmp_path)
    apps = {a["key"]: a for a in load_catalog_suite_apps(tmp_path)}
    notes = apps["notes"]

    # Explicit base_domain uses actual subdomain ("my-notes"), NOT key ("notes").
    assert derive_suite_app_url(notes, base_domain="example.org") == "https://my-notes.example.org"
    assert (
        derive_suite_app_url(notes, base_domain="https://wake.example.org/")
        == "https://my-notes.example.org"
    )

    # Derives domain from wake_origin, preserving scheme and custom port.
    assert (
        derive_suite_app_url(notes, wake_origin="https://wake.example.com")
        == "https://my-notes.example.com"
    )
    assert (
        derive_suite_app_url(notes, wake_origin="http://wake.example.com:8443/")
        == "http://my-notes.example.com:8443"
    )

    # Local mode falls back to catalog default port.
    assert derive_suite_app_url(notes, root_dir=tmp_path) == "http://127.0.0.1:8170"

    # Local mode honors target app's .env port override!
    env_file = tmp_path / "apps" / "field-notes" / ".env"
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text("NOTES_PORT=9170\n", encoding="utf-8")
    assert derive_suite_app_url(notes, root_dir=tmp_path) == "http://127.0.0.1:9170"


def test_get_suite_apps_for_user_allowlist_mode(tmp_path: Path) -> None:
    _make_sample_catalog(tmp_path)
    al_dir = tmp_path / "allowlists"
    _write_json(al_dir / "study.json", {"admins": ["alice@example.com"], "members": ["bob@example.com"]})
    _write_json(al_dir / "notes.json", {"name": "Notebook", "admins": ["alice@example.com"], "members": []})
    _write_json(al_dir / ".hidden.json", {"admins": ["alice@example.com"]})

    alice = get_suite_apps_for_user(
        "Alice@Example.com",
        "study",
        allowlist_dir=al_dir,
        wake_origin="https://wake.example.com",
        root_dir=tmp_path,
    )
    assert [a["key"] for a in alice] == ["study", "notes"]
    assert [a["url"] for a in alice] == [
        "https://study.example.com",
        "https://my-notes.example.com",
    ]
    assert [a["current"] for a in alice] == [True, False]
    # Wake Hub display name from the synced allowlist overrides the catalog name; catalog is the fallback.
    assert alice[1]["name"] == "Notebook"
    assert alice[0]["name"] != "study"
    assert alice[0]["accent"] == "#1e4e79"
    assert alice[0]["accent_dark"] == "#6cb2eb"
    assert alice[0]["color_light"] == "#1e4e79"

    bob = get_suite_apps_for_user(
        "bob@example.com",
        "study",
        allowlist_dir=al_dir / "study.json",  # also accepts file path cleanly
        wake_origin="https://wake.example.com",
        root_dir=tmp_path,
    )
    assert [a["key"] for a in bob] == ["study"]
    assert bob[0]["role"] == "member"

    payload = build_suite_switcher_payload(
        "bob@example.com",
        "study",
        allowlist_dir=al_dir,
        wake_origin="https://wake.example.com",
        root_dir=tmp_path,
    )
    assert payload["is_admin"] is False
    assert payload["wake_origin"] == "https://wake.example.com"
    assert len(payload["suite_apps"]) == 1


def test_get_suite_apps_for_user_local_env_fallback(tmp_path: Path) -> None:
    _make_sample_catalog(tmp_path)
    study_env = tmp_path / "apps" / "study-studio" / ".env"
    study_env.parent.mkdir(parents=True, exist_ok=True)
    study_env.write_text(
        "STUDIO_PORT=8880\nADMIN_EMAILS=alice@example.com\nMEMBER_EMAILS=bob@example.com\n",
        encoding="utf-8",
    )
    notes_env = tmp_path / "apps" / "field-notes" / ".env"
    notes_env.parent.mkdir(parents=True, exist_ok=True)
    notes_env.write_text(
        "NOTES_DEV_BYPASS_EMAIL=alice@example.com\n",
        encoding="utf-8",
    )

    alice = get_suite_apps_for_user(
        "alice@example.com",
        "study",
        allowlist_dir=tmp_path / "nonexistent-allowlists",
        root_dir=tmp_path,
    )
    assert [a["key"] for a in alice] == ["study", "notes"]
    assert [a["url"] for a in alice] == ["http://127.0.0.1:8880", "http://127.0.0.1:8170"]
    assert [a["current"] for a in alice] == [True, False]

    bob = get_suite_apps_for_user(
        "bob@example.com",
        "study",
        allowlist_dir=None,
        root_dir=tmp_path,
    )
    assert [a["key"] for a in bob] == ["study"]
    assert bob[0]["url"] == "http://127.0.0.1:8880"
    assert bob[0]["role"] == "member"


def test_allowlist_policy_cache_reload_and_models(tmp_path: Path) -> None:
    al_path = tmp_path / "spending.json"
    _write_json(
        al_path,
        {
            "admins": ["Admin@Example.com"],
            "members": ["admin@example.com", "Member@Example.com"],
            "limits": {
                "member_monthly_token_limit": 500000,
                "app_monthly_usd_limit": 25.5,
            },
            "models": {
                "admin_default_model": "gemini-legacy-admin",
                "member_default_model": "gemini-legacy-member",
            },
        },
    )

    cache = AllowlistPolicyCache(
        al_path,
        fallback_admins=["fallback@example.com"],
        fallback_limits={"app_monthly_token_limit": 1000000},
        admin_auth_mode="antigravity",
    )

    admins, members = cache.effective_allowlists()
    assert admins == frozenset({"admin@example.com"})
    assert members == frozenset({"member@example.com"})
    assert cache.role_for_email("admin@example.com") == "admin"
    assert cache.role_for_email("member@example.com") == "member"
    assert cache.role_for_email("nobody@example.com") is None

    limits = cache.effective_limits()
    assert limits["member_monthly_token_limit"] == 500000
    assert limits["app_monthly_token_limit"] == 1000000
    assert limits["app_monthly_usd_limit"] == 25.5

    # Legacy models block used as fallback when model_defaults is absent.
    defaults = cache.effective_model_defaults()
    assert defaults["admin_chat"] == "gemini-legacy-admin"
    assert defaults["member_chat"] == "gemini-legacy-member"

    # Update allowlist with canonical model_defaults; verify mtime reload.
    _write_json(
        al_path,
        {
            "admins": ["admin@example.com"],
            "members": ["member@example.com", "new@example.com"],
            "model_defaults": {
                "admin_chat": "gemini-4-neon-medium",
                "admin_heavy": "gemini-4-neon-xhigh",
                "member_chat": "gemini-helium-medium",
                "member_heavy": "gemini-4-neon-high",
            },
            "models": {"admin_default_model": "gemini-legacy-admin"},
        },
    )
    st = al_path.stat()
    os.utime(al_path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000))

    assert cache.role_for_email("new@example.com") == "member"
    assert cache.resolve_auto_model("admin", "", heavy=False) == "gemini-4-neon-medium"
    assert cache.resolve_auto_model("admin", "auto", heavy=True) == "gemini-4-neon-xhigh"
    assert cache.resolve_auto_model("member", "auto", heavy=False) == "gemini-helium-medium"
    assert cache.resolve_auto_model("member", "", heavy=True) == "gemini-4-neon-high"
    assert cache.resolve_auto_model("admin", "custom-explicit-model") == "custom-explicit-model"
    assert (
        cache.resolve_auto_model("admin", "auto", heavy=False, admin_auth_mode="api_key")
        == "gemini-helium-medium"
    )

    # Corrupt file falls back to last known good cached policy instead of crashing.
    al_path.write_text("{corrupt json", encoding="utf-8")
    st2 = al_path.stat()
    os.utime(al_path, ns=(st2.st_atime_ns, st2.st_mtime_ns + 4_000_000))
    assert cache.role_for_email("new@example.com") == "member"


def test_validate_https_runtime() -> None:
    strong = "a" * 32

    # HTTP mode permits weak secret and dev bypass.
    validate_https_runtime("dev-only-tax-secret", False, "dev@example.com")

    # HTTPS rejects weak secrets.
    for weak in ("", "dev-only-giving-secret", "dev-only-tax-secret", "change-me", "changeme"):
        with pytest.raises(RuntimeError, match="APP_SECRET_KEY"):
            validate_https_runtime(weak, True, "")

    # HTTPS rejects short secrets (< 24 chars).
    with pytest.raises(RuntimeError, match="APP_SECRET_KEY"):
        validate_https_runtime("short-23-char-secret-12", True, "")

    # HTTPS rejects dev bypass even with strong secret.
    with pytest.raises(RuntimeError, match="DEV_BYPASS_EMAIL"):
        validate_https_runtime(strong, True, "dev@example.com")

    # HTTPS succeeds with strong secret and empty dev bypass.
    validate_https_runtime(strong, True, "")


def test_touch_activity_and_default_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    act = tmp_path / "run" / "spending" / "last-active"
    data_dir = tmp_path / "data"
    assert touch_activity(act, data_dir=data_dir) is True
    assert act.is_file()
    assert (data_dir / ".last-active").is_file()

    # Unwritable path (parent is a regular file) never raises!
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x", encoding="utf-8")
    assert touch_activity(blocker / "last-active") is False

    # default_activity_file respects XDG_RUNTIME_DIR.
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "xdg"))
    assert default_activity_file("spending-tracker") == tmp_path / "xdg" / "spending-tracker" / "last-active"
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    assert default_activity_file("spending-tracker") == Path("/run/spending-tracker/last-active")


def test_load_base_settings_risk_tiered_egress_and_allow_hosts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys as sys_mod

    for var in (
        "TOOLBOX_SANDBOX_EGRESS",
        "SPENDING_SANDBOX_EGRESS",
        "RADAR_SANDBOX_EGRESS",
        "TOOLBOX_EGRESS_ALLOW_HOSTS",
        "GIVING_EGRESS_ALLOW_HOSTS",
        "TOOLBOX_SANDBOX_RESTRICTED_NETWORK",
        "GIVING_SANDBOX_RESTRICTED_NETWORK",
    ):
        monkeypatch.delenv(var, raising=False)

    monkeypatch.setattr(sys_mod, "platform", "linux")
    sp_cfg = load_base_settings("spending", "Spending", "Tag", "SPENDING", 8110, app_dir=tmp_path)
    assert sp_cfg.sandbox_egress == "restricted"

    radar_cfg = load_base_settings("radar", "Radar", "Tag", "RADAR", 8210, app_dir=tmp_path)
    assert radar_cfg.sandbox_egress == "open"

    # Per-app <PREFIX>_SANDBOX_EGRESS overrides global TOOLBOX_SANDBOX_EGRESS.
    monkeypatch.setenv("TOOLBOX_SANDBOX_EGRESS", "restricted")
    monkeypatch.setenv("RADAR_SANDBOX_EGRESS", "open")
    radar_override = load_base_settings("radar", "Radar", "Tag", "RADAR", 8210, app_dir=tmp_path)
    assert radar_override.sandbox_egress == "open"

    # Per-app <PREFIX>_EGRESS_ALLOW_HOSTS merges cleanly with TOOLBOX_EGRESS_ALLOW_HOSTS.
    monkeypatch.setenv("TOOLBOX_EGRESS_ALLOW_HOSTS", "api.global.example.com., shared.example.com")
    monkeypatch.setenv("GIVING_EGRESS_ALLOW_HOSTS", "projects.propublica.org, shared.example.com")
    monkeypatch.setenv("GIVING_SANDBOX_RESTRICTED_NETWORK", "custom_strict_net")
    giving_cfg = load_base_settings("giving", "Giving", "Tag", "GIVING", 8150, app_dir=tmp_path)
    assert giving_cfg.egress_allow_hosts == (
        "api.global.example.com",
        "shared.example.com",
        "projects.propublica.org",
    )
    assert giving_cfg.restricted_network == "custom_strict_net"

    # macOS falls back to "open" even for PII apps when no override env var is set.
    monkeypatch.delenv("TOOLBOX_SANDBOX_EGRESS", raising=False)
    monkeypatch.setattr(sys_mod, "platform", "darwin")
    mac_sp = load_base_settings("spending", "Spending", "Tag", "SPENDING", 8110, app_dir=tmp_path)
    assert mac_sp.sandbox_egress == "open"
