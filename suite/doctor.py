"""Read-only, secret-free whole-suite diagnostics (`./setup.sh doctor`)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from suite.catalog import Catalog, discover_configured_apps, load_catalog, probe_local_healthz
from suite.customize import validate_custom_hooks
from suite.envfile import WEAK_APP_SECRETS, is_configured_value, parse_env_file
from suite.ops_render import (
    consumed_bridges,
    default_system_systemd_dir,
    default_user_systemd_dir,
    resolve_effective_all_ports,
    resolve_host_user_group,
)

_HOOK_SUPPORTED_APPS = frozenset({"spending", "portfolio", "giving"})
_RESTRICTED_DEFAULT_APPS = frozenset({"spending", "portfolio", "health", "giving"})
RESTRICTED_SANDBOX_NETWORK = "study_sandbox_restricted_net"
RESTRICTED_SANDBOX_BRIDGE = "br-sbx-strict"
RESTRICTED_SANDBOX_PROXY_IP = "172.31.0.1"
INSTALLED_FIREWALL_SCRIPT = Path("/usr/local/sbin/toolbox-sandbox-firewall")


def _file_sha256_hex(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _effective_app_egress(
    app_key: str,
    env_prefix: str,
    env_map: Mapping[str, str],
    *,
    is_linux: bool,
) -> str:
    clean_key = (app_key or "").strip().lower()
    prefix = (env_prefix or clean_key.upper().replace("-", "_")).strip().upper()
    per_app = (
        env_map.get(f"{prefix}_SANDBOX_EGRESS")
        or os.environ.get(f"{prefix}_SANDBOX_EGRESS")
        or ""
    ).strip().lower()
    if per_app:
        return per_app
    global_mode = (
        env_map.get("TOOLBOX_SANDBOX_EGRESS")
        or os.environ.get("TOOLBOX_SANDBOX_EGRESS")
        or ""
    ).strip().lower()
    if global_mode:
        return global_mode
    if is_linux and clean_key in _RESTRICTED_DEFAULT_APPS:
        return "restricted"
    return "open"


def _check_restricted_sandbox_network(
    cat: Catalog,
    *,
    is_linux: bool,
    is_macos: bool,
    uses_restricted: bool,
) -> dict[str, str]:
    remediation = f"Run sudo ops/generated/apply-host.sh or sudo ./{cat.sandbox.firewall_script}."
    fail_status = "error" if (is_linux and uses_restricted) else "warn"
    rnet_rc, rnet_out = _run_quiet(
        [
            "docker",
            "network",
            "inspect",
            RESTRICTED_SANDBOX_NETWORK,
            "--format",
            '{{.Internal}}|{{index .Options "com.docker.network.bridge.name"}}|{{index .Options "com.docker.network.bridge.enable_icc"}}',
        ]
    )
    if rnet_rc != 0:
        if is_macos:
            return _check(
                "sandbox_restricted_network",
                "warn",
                f"Docker network '{RESTRICTED_SANDBOX_NETWORK}' not present (macOS defaults to open egress; Linux hosts require it for restricted apps).",
            )
        return _check(
            "sandbox_restricted_network",
            fail_status,
            f"Docker network '{RESTRICTED_SANDBOX_NETWORK}' missing. {remediation}",
        )

    parts = [p.strip() for p in rnet_out.split("|")]
    valid_opts = (
        len(parts) == 3
        and parts[0].lower() == "true"
        and parts[1] == RESTRICTED_SANDBOX_BRIDGE
        and parts[2].lower() == "false"
    )
    if not valid_opts:
        return _check(
            "sandbox_restricted_network",
            fail_status,
            f"Docker network '{RESTRICTED_SANDBOX_NETWORK}' misconfigured (got '{rnet_out}', "
            f"expected 'true|{RESTRICTED_SANDBOX_BRIDGE}|false'). Recreate network and {remediation}",
        )

    if is_macos:
        return _check(
            "sandbox_restricted_network",
            "warn",
            f"Docker network '{RESTRICTED_SANDBOX_NETWORK}' exists (Internal=true, bridge={RESTRICTED_SANDBOX_BRIDGE}, enable_icc=false), "
            "but macOS Docker Desktop does not expose host bridge IP 172.31.0.1.",
        )

    if is_linux and shutil.which("ip") is not None:
        ip_rc, ip_out = _run_quiet(["ip", "-4", "addr", "show", "dev", RESTRICTED_SANDBOX_BRIDGE])
        has_proxy_ip = ip_rc == 0 and bool(
            re.search(rf"\binet\s+{re.escape(RESTRICTED_SANDBOX_PROXY_IP)}(?:/|\s|$)", ip_out)
        )
        if not has_proxy_ip:
            return _check(
                "sandbox_restricted_network",
                fail_status,
                f"Docker network '{RESTRICTED_SANDBOX_NETWORK}' exists, but interface "
                f"'{RESTRICTED_SANDBOX_BRIDGE}' is missing {RESTRICTED_SANDBOX_PROXY_IP}. {remediation}",
            )
        return _check(
            "sandbox_restricted_network",
            "ok",
            f"Docker network '{RESTRICTED_SANDBOX_NETWORK}' ready "
            f"(Internal=true, bridge={RESTRICTED_SANDBOX_BRIDGE} @ {RESTRICTED_SANDBOX_PROXY_IP}, enable_icc=false)",
        )

    return _check(
        "sandbox_restricted_network",
        "ok",
        f"Docker network '{RESTRICTED_SANDBOX_NETWORK}' ready "
        f"(Internal=true, bridge={RESTRICTED_SANDBOX_BRIDGE}, enable_icc=false)",
    )


def _check_firewall_script_sync(
    root: Path,
    cat: Catalog,
    *,
    installed_firewall_script: Path,
    is_linux: bool,
) -> dict[str, str] | None:
    repo_fw = root / cat.sandbox.firewall_script
    if not is_linux or not repo_fw.is_file():
        return None
    remediation = f"Run sudo ops/generated/apply-host.sh or sudo ./{cat.sandbox.firewall_script}."
    repo_sha = _file_sha256_hex(repo_fw)
    if not installed_firewall_script.is_file():
        return _check(
            "sandbox_firewall_script_sync",
            "warn",
            f"{installed_firewall_script} not installed (repo {cat.sandbox.firewall_script} sha256:{(repo_sha or '')[:12]}). {remediation}",
        )
    inst_sha = _file_sha256_hex(installed_firewall_script)
    if repo_sha and inst_sha and repo_sha == inst_sha:
        return _check(
            "sandbox_firewall_script_sync",
            "ok",
            f"{installed_firewall_script} matches {cat.sandbox.firewall_script} (sha256:{repo_sha[:12]})",
        )
    return _check(
        "sandbox_firewall_script_sync",
        "warn",
        f"{installed_firewall_script} is stale vs {cat.sandbox.firewall_script} "
        f"(installed sha256:{(inst_sha or 'unreadable')[:12]} != repo sha256:{(repo_sha or 'unreadable')[:12]}). "
        f"{remediation}",
    )


def _check(name: str, status: str, detail: str) -> dict[str, str]:
    return {"name": name, "status": status, "detail": detail}


def _run_quiet(cmd: list[str], *, timeout: float = 10.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, (proc.stdout or proc.stderr or "").strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, str(exc)


def _check_allowlist_file(raw_path: str, fallback_admins: list[str]) -> dict[str, str]:
    al_path = Path(raw_path).expanduser()
    if not al_path.is_file():
        status = "warn" if fallback_admins else "error"
        return _check("allowlist", status, f"ALLOWLIST_FILE ({al_path}) does not exist yet")
    try:
        parsed = json.loads(al_path.read_text(encoding="utf-8"))
        admins = [str(e).strip().lower() for e in parsed.get("admins", []) if str(e).strip()]
        members = [str(e).strip().lower() for e in parsed.get("members", []) if str(e).strip()]
        if not admins and not members:
            return _check("allowlist", "error", f"ALLOWLIST_FILE ({al_path}) has no emails")
        return _check("allowlist", "ok", f"{len(admins)} admin(s), {len(members)} member(s) from {al_path}")
    except (OSError, ValueError, AttributeError) as exc:
        return _check("allowlist", "error", f"ALLOWLIST_FILE ({al_path}) invalid: {exc}")


def _check_system_unit(
    check_name: str,
    unit_name: str,
    *,
    system_systemd_dir: Path,
    check_runtime: bool,
    has_systemctl: bool,
) -> dict[str, str]:
    unit_path = system_systemd_dir / unit_name
    if not unit_path.is_file():
        return _check(check_name, "warn", f"{unit_name} not installed in {system_systemd_dir}")
    if check_runtime and has_systemctl:
        rc, state = _run_quiet(["systemctl", "is-active", unit_name])
        if rc == 0:
            return _check(check_name, "ok", f"{unit_name} is {state or 'active'}")
        return _check(check_name, "warn", f"{unit_name} is {state or 'inactive'}")
    return _check(check_name, "ok", f"{unit_name} installed ({unit_path})")


def run_doctor(
    root_dir: Path,
    *,
    apps: Sequence[str] | None = None,
    check_runtime: bool = True,
    catalog: Catalog | None = None,
    user_systemd_dir: Path | None = None,
    system_systemd_dir: Path | None = None,
    pre_shutdown_hook_path: Path | None = None,
    installed_firewall_script_path: Path | None = None,
) -> dict[str, Any]:
    """Inspect Personal Toolbox configuration, Docker sandbox, apps, hooks, bridges, and timers without secrets."""
    root = root_dir.resolve()
    cat = catalog or load_catalog(root)
    target_keys = list(apps) if apps is not None else discover_configured_apps(root, cat)
    u_dir = user_systemd_dir if user_systemd_dir is not None else default_user_systemd_dir()
    s_dir = system_systemd_dir if system_systemd_dir is not None else default_system_systemd_dir()
    hook_bin = (
        pre_shutdown_hook_path
        if pre_shutdown_hook_path is not None
        else Path("/usr/local/bin/toolbox-pre-shutdown-backup")
    )
    installed_fw = (
        installed_firewall_script_path
        if installed_firewall_script_path is not None
        else INSTALLED_FIREWALL_SCRIPT
    )

    is_linux = sys.platform.startswith("linux")
    is_macos = sys.platform == "darwin"
    has_systemctl = is_linux and shutil.which("systemctl") is not None

    restricted_apps: list[str] = []
    for key in target_keys:
        spec = cat.get(key)
        env_p = spec.env_path(root)
        env_m = parse_env_file(env_p) if env_p.is_file() else {}
        if _effective_app_egress(key, spec.env_prefix, env_m, is_linux=is_linux) == "restricted":
            restricted_apps.append(key)
    uses_restricted = is_linux and (
        bool(restricted_apps)
        or os.environ.get("TOOLBOX_SANDBOX_EGRESS", "").strip().lower() == "restricted"
    )

    shared_checks: list[dict[str, str]] = []
    warnings: list[str] = []

    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    shared_checks.append(_check("python", "ok", f"Python {py_ver}"))

    if is_macos:
        warnings.append(
            "macOS Docker Desktop bridge lacks Linux iptables egress/metadata firewall isolation."
        )

    # Docker daemon, shared image, UID/GID alignment, sandbox network
    if shutil.which("docker") is None:
        shared_checks.append(_check("docker", "error", "docker CLI not found in PATH"))
    else:
        rc, out = _run_quiet(["docker", "info", "--format", "{{.ServerVersion}}"])
        if rc != 0:
            shared_checks.append(_check("docker", "error", f"Docker daemon unreachable: {out[:160]}"))
        else:
            shared_checks.append(_check("docker", "ok", f"Docker daemon {out}"))
            img_rc, img_user = _run_quiet(
                ["docker", "image", "inspect", cat.sandbox.image, "--format", "{{.Config.User}}"]
            )
            if img_rc != 0:
                shared_checks.append(
                    _check(
                        "agent_image",
                        "error",
                        f"Docker image '{cat.sandbox.image}' not built yet. Run ./setup.sh build-image.",
                    )
                )
            else:
                expected_uid_gid = f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else ""
                if expected_uid_gid and img_user and img_user != expected_uid_gid:
                    warnings.append(
                        f"Image '{cat.sandbox.image}' user is {img_user}, host user is {expected_uid_gid}."
                    )
                    shared_checks.append(
                        _check(
                            "agent_image",
                            "warn",
                            f"Image '{cat.sandbox.image}' built for {img_user} (host {expected_uid_gid})",
                        )
                    )
                else:
                    shared_checks.append(
                        _check(
                            "agent_image",
                            "ok",
                            f"Image '{cat.sandbox.image}' ready (user {img_user or 'default'})",
                        )
                    )

            net_rc, _ = _run_quiet(["docker", "network", "inspect", cat.sandbox.network])
            if net_rc != 0:
                shared_checks.append(
                    _check(
                        "sandbox_network",
                        "error",
                        f"Docker network '{cat.sandbox.network}' missing. Run sudo ./{cat.sandbox.firewall_script}.",
                    )
                )
            else:
                shared_checks.append(
                    _check("sandbox_network", "ok", f"Docker network '{cat.sandbox.network}' exists")
                )

            shared_checks.append(
                _check_restricted_sandbox_network(
                    cat,
                    is_linux=is_linux,
                    is_macos=is_macos,
                    uses_restricted=uses_restricted,
                )
            )

    fw_sync_check = _check_firewall_script_sync(
        root,
        cat,
        installed_firewall_script=installed_fw,
        is_linux=is_linux,
    )
    if fw_sync_check is not None:
        shared_checks.append(fw_sync_check)

    if is_linux and has_systemctl and check_runtime:
        fw_rc, fw_state = _run_quiet(["systemctl", "is-active", "study-sandbox-firewall.service"])
        if fw_rc == 0:
            shared_checks.append(
                _check("sandbox_firewall_service", "ok", f"study-sandbox-firewall.service is {fw_state}")
            )
        else:
            warnings.append("study-sandbox-firewall.service is not active (recommended on Linux cloud VMs).")

    # Custom hook validation across targeted hook-capable apps
    hook_targets = [k for k in target_keys if k in _HOOK_SUPPORTED_APPS]
    hook_results: dict[str, Any] = {}
    if hook_targets:
        try:
            hook_report = validate_custom_hooks(root, apps=hook_targets)
            hook_results = dict(hook_report.get("hooks") or {})
        except (OSError, ValueError, RuntimeError) as exc:
            warnings.append(f"Could not validate custom hooks: {exc}")

    # Per-app checks
    app_reports: dict[str, dict[str, Any]] = {}
    app_envs: dict[str, dict[str, str]] = {}
    observed_scopes: set[str] = set()
    domain_configured = (root / "ops" / "generated" / "cloudflared-config.yml").is_file()
    wake_configured = (root / "ops" / "generated" / "wake-hub-sync.timer").is_file()

    for key in target_keys:
        spec = cat.get(key)
        app_dir = spec.app_dir(root)
        env_path = spec.env_path(root)
        checks: list[dict[str, str]] = []

        if not app_dir.is_dir():
            checks.append(_check("app_dir", "error", f"Directory missing: {app_dir}"))
            app_reports[key] = {"ok": False, "checks": checks}
            continue

        if not env_path.is_file():
            if apps is None and spec.db_path(root).is_file():
                checks.append(
                    _check(
                        "env_file",
                        "warn",
                        f"{spec.path}/.env not found (preserved SQLite data exists on disk)",
                    )
                )
                app_reports[key] = {
                    "ok": True,
                    "origin": "",
                    "ports": resolve_effective_all_ports(spec),
                    "service_scope": "local",
                    "checks": checks,
                }
            else:
                checks.append(_check("env_file", "error", f"{spec.path}/.env not found"))
                app_reports[key] = {"ok": False, "checks": checks}
            continue

        mode = stat.S_IMODE(env_path.stat().st_mode)
        if mode & 0o077:
            warnings.append(f"{spec.path}/.env permissions are {oct(mode)}; tighten to 0600.")
            checks.append(_check("env_permissions", "warn", f".env mode is {oct(mode)} (recommend 0600)"))
        else:
            checks.append(_check("env_permissions", "ok", ".env permissions are 0600"))

        env_map = parse_env_file(env_path)
        app_envs[key] = env_map
        origin = env_map.get(spec.origin_env, "").strip().rstrip("/")
        is_https = origin.startswith("https://")
        if is_https or env_map.get("BASE_DOMAIN", "").strip():
            domain_configured = True
        if env_map.get("WAKE_ORIGIN", "").strip() or env_map.get("ALLOWLIST_FILE", "").strip().startswith(
            "/var/lib/wake-hub/"
        ):
            wake_configured = True

        secret_val = env_map.get("APP_SECRET_KEY", "").strip()
        if secret_val.lower() in WEAK_APP_SECRETS or len(secret_val) < 16:
            checks.append(
                _check(
                    "app_secret_key",
                    "error" if is_https else "warn",
                    "APP_SECRET_KEY is missing or weak",
                )
            )
        else:
            checks.append(_check("app_secret_key", "ok", "APP_SECRET_KEY configured"))

        dev_bypass = env_map.get(spec.dev_bypass_env, "").strip()
        if dev_bypass and is_https:
            checks.append(
                _check("dev_bypass", "error", f"{spec.dev_bypass_env} is set on HTTPS origin")
            )

        has_oauth = is_configured_value(env_map.get("GOOGLE_OAUTH_CLIENT_ID"))
        if has_oauth:
            checks.append(_check("google_oauth", "ok", "GOOGLE_OAUTH_CLIENT_ID configured"))
        elif dev_bypass and not is_https:
            checks.append(_check("google_oauth", "warn", f"Using {spec.dev_bypass_env} for local dev"))
        else:
            checks.append(_check("google_oauth", "error", "GOOGLE_OAUTH_CLIENT_ID missing"))

        admin_emails = [e.strip().lower() for e in env_map.get("ADMIN_EMAILS", "").split(",") if e.strip()]
        member_emails = [e.strip().lower() for e in env_map.get("MEMBER_EMAILS", "").split(",") if e.strip()]
        allowlist_raw = env_map.get("ALLOWLIST_FILE", "").strip()
        if allowlist_raw:
            checks.append(_check_allowlist_file(allowlist_raw, admin_emails))
        elif admin_emails:
            checks.append(
                _check("allowlist", "ok", f"{len(admin_emails)} admin(s), {len(member_emails)} member(s)")
            )
        else:
            checks.append(_check("allowlist", "error", "Neither ALLOWLIST_FILE nor ADMIN_EMAILS configured"))

        admin_auth_raw = env_map.get("ADMIN_AUTH_MODE", "api_key").strip().lower()
        admin_auth_mode = "api_key" if admin_auth_raw in {"api_key", "api-key", "gemini"} else "antigravity"
        has_gemini = is_configured_value(env_map.get("GEMINI_API_KEY"))
        if has_gemini:
            checks.append(_check("gemini_api_key", "ok", "GEMINI_API_KEY configured"))
        elif admin_auth_mode == "api_key" or member_emails:
            checks.append(_check("gemini_api_key", "error", "GEMINI_API_KEY missing"))
        else:
            checks.append(_check("gemini_api_key", "warn", "GEMINI_API_KEY unset (admin antigravity mode)"))

        venv_py = app_dir / ".venv" / "bin" / "python"
        if venv_py.is_file():
            checks.append(_check("venv", "ok", ".venv ready"))
        else:
            checks.append(_check("venv", "warn", ".venv not initialized"))

        # Custom hooks check (only emitted when a hook file is present)
        hinfo = hook_results.get(key)
        if isinstance(hinfo, dict) and hinfo.get("status") != "absent":
            if hinfo.get("status") == "ok":
                exports = ", ".join(hinfo.get("exports") or []) or "loaded"
                checks.append(_check("custom_hooks", "ok", f"Custom hooks valid ({exports})"))
            else:
                checks.append(
                    _check("custom_hooks", "error", f"Custom hook invalid: {hinfo.get('error', 'unknown error')}")
                )

        # Service scope & systemd unit check (supports both systemd --user and system systemd)
        svc_name = f"{spec.service_name}.service"
        app_scope = "local"
        if is_linux:
            user_unit = u_dir / svc_name
            sys_unit = s_dir / svc_name
            has_user = user_unit.is_file()
            has_sys = sys_unit.is_file()
            if has_user and has_sys:
                app_scope = "user+system"
                observed_scopes.update({"user", "system"})
                checks.append(
                    _check(
                        "service",
                        "warn",
                        f"Both user ({user_unit}) and system ({sys_unit}) units exist; remove duplicate",
                    )
                )
            elif has_user:
                app_scope = "user"
                observed_scopes.add("user")
                if check_runtime and has_systemctl:
                    s_rc, s_state = _run_quiet(["systemctl", "--user", "is-active", svc_name])
                    if s_rc == 0:
                        checks.append(_check("service", "ok", f"systemd --user {svc_name} is {s_state or 'active'}"))
                    else:
                        checks.append(_check("service", "warn", f"systemd --user {svc_name} is {s_state or 'inactive'}"))
                else:
                    checks.append(_check("service", "ok", f"systemd --user unit installed ({user_unit})"))
            elif has_sys:
                app_scope = "system"
                observed_scopes.add("system")
                if check_runtime and has_systemctl:
                    s_rc, s_state = _run_quiet(["systemctl", "is-active", svc_name])
                    if s_rc == 0:
                        checks.append(_check("service", "ok", f"systemd system {svc_name} is {s_state or 'active'}"))
                    else:
                        checks.append(_check("service", "warn", f"systemd system {svc_name} is {s_state or 'inactive'}"))
                else:
                    checks.append(_check("service", "ok", f"systemd system unit installed ({sys_unit})"))
            else:
                observed_scopes.add("local")
                if is_https:
                    checks.append(
                        _check("service", "warn", f"No user or system systemd unit installed for {svc_name}")
                    )
        else:
            observed_scopes.add("local")

        effective_ports = resolve_effective_all_ports(spec, env_map)
        if check_runtime:
            port_status = {p: probe_local_healthz(p) for p in effective_ports}
            if all(port_status.values()):
                ports_desc = ", ".join(f":{p}" for p in port_status)
                checks.append(_check("server", "ok", f"Healthy on {ports_desc}"))
            else:
                checks.append(_check("server", "warn", f"Not currently healthy on {port_status}"))

        app_ok = not any(c["status"] == "error" for c in checks)
        app_reports[key] = {
            "ok": app_ok,
            "origin": origin,
            "ports": effective_ports,
            "service_scope": app_scope,
            "checks": checks,
        }

    # Overall detected service scope & linger check for systemd --user
    if not observed_scopes:
        suite_scope = "local"
    elif len(observed_scopes) == 1:
        suite_scope = next(iter(observed_scopes))
    else:
        suite_scope = "mixed"

    if is_linux and "user" in observed_scopes and check_runtime and shutil.which("loginctl"):
        user_name, _, _, _ = resolve_host_user_group()
        l_rc, l_out = _run_quiet(["loginctl", "show-user", user_name, "-p", "Linger"])
        if l_rc == 0 and "linger=yes" in l_out.lower():
            shared_checks.append(_check("user_linger", "ok", f"systemd user linger enabled for {user_name}"))
        else:
            shared_checks.append(
                _check(
                    "user_linger",
                    "warn",
                    f"systemd user linger not enabled for {user_name}; run: sudo loginctl enable-linger {user_name}",
                )
            )

    # Cross-app bridge parity check (portfolio/giving/spending -> sibling apps)
    for key in target_keys:
        spec = cat.get(key)
        for bridge in consumed_bridges(spec):
            if bridge.from_app in app_envs and key in app_envs:
                prov_spec = cat.get(bridge.from_app)
                if prov_spec.provides_bridge:
                    prov_tok = app_envs[prov_spec.key].get(prov_spec.provides_bridge.token_env, "").strip()
                    cons_tok = app_envs[key].get(bridge.token_env, "").strip()
                    if prov_tok and cons_tok and prov_tok == cons_tok:
                        shared_checks.append(
                            _check(
                                f"bridge_{prov_spec.key}_{key}",
                                "ok",
                                f"{prov_spec.key} -> {key} internal bridge token paired",
                            )
                        )
                    elif prov_tok or cons_tok:
                        shared_checks.append(
                            _check(
                                f"bridge_{prov_spec.key}_{key}",
                                "warn",
                                f"{prov_spec.key} -> {key} bridge token mismatch or half-configured",
                            )
                        )

    # Cloudflare Tunnel check when domain hosting is configured
    if domain_configured:
        cf_bin = shutil.which("cloudflared")
        if is_linux and has_systemctl and check_runtime:
            cf_rc, cf_state = _run_quiet(["systemctl", "is-active", "cloudflared"])
            if cf_rc == 0:
                shared_checks.append(_check("cloudflared", "ok", f"cloudflared service is {cf_state or 'active'}"))
            elif cf_bin is None:
                shared_checks.append(_check("cloudflared", "warn", "cloudflared CLI not found in PATH"))
            else:
                shared_checks.append(
                    _check("cloudflared", "warn", f"cloudflared service is {cf_state or 'inactive'}")
                )
        elif cf_bin:
            shared_checks.append(_check("cloudflared", "ok", f"cloudflared binary found ({cf_bin})"))
        else:
            shared_checks.append(_check("cloudflared", "warn", "cloudflared CLI not found in PATH"))

    # Backup status, timer, and pre-shutdown hook checks
    backup_cfg_path = root / ".setup" / "backup.json"
    last_backup_path = root / ".setup" / "last-backup.json"
    if backup_cfg_path.is_file():
        try:
            bcfg = json.loads(backup_cfg_path.read_text(encoding="utf-8"))
            backend = str(bcfg.get("backend") or "local")
            backup_enabled = bool(bcfg.get("enabled", True))
            if backup_enabled:
                if last_backup_path.is_file():
                    last = json.loads(last_backup_path.read_text(encoding="utf-8"))
                    ts = str(last.get("timestamp") or "")
                    age_warn = False
                    if ts:
                        try:
                            dt = datetime.fromisoformat(ts)
                            age_hours = (datetime.now(UTC) - dt).total_seconds() / 3600.0
                            age_warn = age_hours > 72
                        except ValueError:
                            pass
                    status = "warn" if (not last.get("ok") or age_warn) else "ok"
                    detail = f"backend={backend}, last={ts or 'unknown'}, ok={bool(last.get('ok'))}"
                    shared_checks.append(_check("backups", status, detail))
                else:
                    shared_checks.append(
                        _check("backups", "warn", f"Configured (backend={backend}) but no backup run recorded yet")
                    )

            if backup_enabled and is_linux:
                shared_checks.append(
                    _check_system_unit(
                        "backup_timer",
                        "suite-backup.timer",
                        system_systemd_dir=s_dir,
                        check_runtime=check_runtime,
                        has_systemctl=has_systemctl,
                    )
                )
                if hook_bin.is_file() and os.access(hook_bin, os.X_OK):
                    shared_checks.append(
                        _check("pre_shutdown_backup_hook", "ok", f"{hook_bin} installed and executable")
                    )
                else:
                    shared_checks.append(
                        _check(
                            "pre_shutdown_backup_hook",
                            "warn",
                            f"{hook_bin} not installed or not executable",
                        )
                    )
        except (OSError, ValueError) as exc:
            shared_checks.append(_check("backups", "warn", f"Could not parse .setup/backup.json: {exc}"))

    # Wake timers check when GCE Wake mode is configured
    if wake_configured and is_linux:
        shared_checks.append(
            _check_system_unit(
                "wake_hub_sync_timer",
                "wake-hub-sync.timer",
                system_systemd_dir=s_dir,
                check_runtime=check_runtime,
                has_systemctl=has_systemctl,
            )
        )
        shared_checks.append(
            _check_system_unit(
                "idle_shutdown_timer",
                "devbox-idle-shutdown.timer",
                system_systemd_dir=s_dir,
                check_runtime=check_runtime,
                has_systemctl=has_systemctl,
            )
        )

    has_errors = any(c["status"] == "error" for c in shared_checks) or any(
        not rep["ok"] for rep in app_reports.values()
    )
    return {
        "ok": not has_errors,
        "status": "ok" if not has_errors else "issues",
        "service_scope": suite_scope,
        "configured_apps": target_keys,
        "shared_checks": shared_checks,
        "apps": app_reports,
        "warnings": warnings,
    }
