"""Render host-specific systemd units, unified cloudflared config, Worker routes, and apply-host.sh."""

from __future__ import annotations

import grp
import json
import os
import pwd
import re
import shlex
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from suite.catalog import AppSpec, Catalog, discover_configured_apps
from suite.deploy_config import load_deploy_config
from suite.envfile import parse_env_file

_TUNNEL_PLACEHOLDER = "REPLACE_WITH_TUNNEL_UUID"
_TUNNEL_LINE_RE = re.compile(r'^\s*tunnel\s*:\s*(?:"([^"]+)"|\'([^\']+)\'|([^\s#]+))')
_CREDS_LINE_RE = re.compile(r'^\s*credentials-file\s*:\s*(?:"([^"]+)"|\'([^\']+)\'|([^\s#]+))')
_WORKER_PRESERVE_KEYS = (
    "CLOUDFLARE_ACCOUNT_ID",
    "WORKER_NAME",
    "PUSH_KV_ID",
    "PUSH_CRON",
    "DISABLE_PUSH",
    "SHARE_HOST",
    "SHARE_KV_ID",
)
_WORKER_ASSIGN_RE = re.compile(
    r"(?:^|\s)(?:export\s+)?"
    r"(CLOUDFLARE_ACCOUNT_ID|WORKER_NAME|PUSH_KV_ID|PUSH_CRON|DISABLE_PUSH|SHARE_HOST|SHARE_KV_ID)="
    r"(?:'([^']*)'|\"([^\"]*)\"|([^\s\\]+))",
    re.MULTILINE,
)


def resolve_host_user_group() -> tuple[str, str, int, int]:
    uid = os.getuid() if hasattr(os, "getuid") else 1000
    gid = os.getgid() if hasattr(os, "getgid") else 1000
    try:
        user_name = pwd.getpwuid(uid).pw_name
    except KeyError:
        user_name = os.environ.get("USER", "toolbox")
    try:
        group_name = grp.getgrgid(gid).gr_name
    except KeyError:
        group_name = user_name
    return user_name, group_name, uid, gid


def default_user_systemd_dir() -> Path:
    return Path.home() / ".config" / "systemd" / "user"


def default_system_systemd_dir() -> Path:
    return Path("/etc/systemd/system")


def is_portal_allowlist_dir(directory: Path) -> bool:
    """Recognize standard and custom Wake Hub sync directories, including legacy ones."""
    return (
        directory.is_relative_to("/var/lib/wake-hub")
        or (directory / ".wake-hub").is_file()
        or (directory / ".etag").is_file()
    )


def consumed_bridges(spec: AppSpec) -> tuple[Any, ...]:
    """Return consumed bridges compatibly across unified and legacy AppSpec layouts."""
    if hasattr(spec, "all_consumed_bridges"):
        return tuple(spec.all_consumed_bridges())
    seen: set[str] = set()
    out: list[Any] = []
    single = getattr(spec, "consumes_bridge", None)
    if single is not None:
        seen.add(single.from_app)
        out.append(single)
    for bridge in getattr(spec, "consumes_bridges", ()) or ():
        if bridge.from_app not in seen:
            seen.add(bridge.from_app)
            out.append(bridge)
    return tuple(out)


def _default_main_port(spec: AppSpec) -> int:
    if hasattr(spec, "main_port"):
        return int(spec.main_port)
    ports = getattr(spec, "ports", None)
    if isinstance(ports, Mapping) and "main" in ports:
        return int(ports["main"])
    raise AttributeError(f"AppSpec {spec.key!r} has neither main_port nor ports['main']")


def resolve_effective_main_port(spec: AppSpec, env_map: Mapping[str, str] | None = None) -> int:
    """Read effective main port from an app's .env mapping with catalog default fallback."""
    default_port = _default_main_port(spec)
    if not env_map:
        return default_port
    raw = str(env_map.get(spec.port_env, "") or "").strip()
    if raw.isdigit():
        parsed = int(raw)
        if 1 <= parsed <= 65535:
            return parsed
    return default_port


def resolve_effective_extra_ports(
    spec: AppSpec, env_map: Mapping[str, str] | None = None
) -> dict[str, int]:
    """Read effective extra ports from an app's .env mapping with catalog default fallbacks."""
    extra = dict(getattr(spec, "extra_ports", {}) or {})
    if not extra:
        ports_attr = getattr(spec, "ports", None)
        if isinstance(ports_attr, Mapping):
            extra = {k: int(v) for k, v in ports_attr.items() if k != "main"}
    result: dict[str, int] = {}
    extra_port_envs = getattr(spec, "extra_port_envs", {}) or {}
    extra_origin_envs = getattr(spec, "extra_origin_envs", {}) or {}
    for extra_key, default_port in extra.items():
        resolved = int(default_port)
        if env_map:
            candidates: list[str] = []
            explicit_port_env = str(extra_port_envs.get(extra_key, "") or "")
            if explicit_port_env:
                candidates.append(explicit_port_env)
            origin_env = str(extra_origin_envs.get(extra_key, "") or "")
            if origin_env.endswith("_ORIGIN"):
                candidates.append(origin_env[: -len("_ORIGIN")] + "_PORT")
            candidates.append(f"{extra_key.upper()}_PORT")
            candidates.append(f"{spec.env_prefix}_{extra_key.upper()}_PORT")
            for env_name in candidates:
                raw = str(env_map.get(env_name, "") or "").strip()
                if raw.isdigit():
                    parsed = int(raw)
                    if 1 <= parsed <= 65535:
                        resolved = parsed
                        break
        result[extra_key] = resolved
    return result


def resolve_effective_all_ports(
    spec: AppSpec, env_map: Mapping[str, str] | None = None
) -> list[int]:
    """Return [effective_main_port, *effective_extra_ports.values()]."""
    main_port = resolve_effective_main_port(spec, env_map)
    extra_ports = resolve_effective_extra_ports(spec, env_map)
    return [main_port, *extra_ports.values()]


def has_installed_system_units(
    catalog: Catalog,
    *,
    system_systemd_dir: Path | None = None,
) -> bool:
    """Return True if any Toolbox app unit already exists in /etc/systemd/system/."""
    s_dir = system_systemd_dir or default_system_systemd_dir()
    return any((s_dir / f"{spec.service_name}.service").is_file() for spec in catalog.apps.values())


def resolve_service_scope(
    requested: str | None,
    *,
    hosting_mode: str,
    catalog: Catalog,
    platform_name: str | None = None,
    system_systemd_dir: Path | None = None,
) -> str:
    """Resolve service_scope ('auto' | 'user' | 'system' | 'local') cleanly."""
    norm = str(requested or "auto").strip().lower()
    if norm in {"user", "system", "local"}:
        return norm
    if norm != "auto":
        raise ValueError(
            f"Invalid service_scope: {requested!r} (expected 'auto', 'user', 'system', or 'local')."
        )
    plat = (platform_name if platform_name is not None else sys.platform).lower()
    if plat == "darwin" or not plat.startswith("linux"):
        return "local"
    if hosting_mode == "local":
        return "local"
    if has_installed_system_units(catalog, system_systemd_dir=system_systemd_dir):
        return "system"
    return "user"


def systemd_exec_quote(arg: str | Path) -> str:
    """Quote a path or argument safely for systemd ExecStart= lines."""
    raw = str(arg).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    return f'"{raw}"'


def systemd_path_escape(path: str | Path) -> str:
    """Escape a path safely for unquoted single-path systemd directives like WorkingDirectory=."""
    return str(path).replace("%", "%%")


def _extract_existing_tunnel_config(
    out_dir: Path,
    *,
    cloudflared_system_config: Path | None = None,
) -> tuple[str, str]:
    """Preserve real Tunnel UUID & credentials-file from existing cloudflared configs."""
    candidates: list[Path] = []
    sys_cfg = (
        cloudflared_system_config
        if cloudflared_system_config is not None
        else Path("/etc/cloudflared/config.yml")
    )
    candidates.append(sys_cfg)
    candidates.append(out_dir / "cloudflared-config.yml")

    for path in candidates:
        try:
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        tunnel_val = ""
        creds_val = ""
        for line in text.splitlines():
            if not tunnel_val:
                m_t = _TUNNEL_LINE_RE.match(line)
                if m_t:
                    tunnel_val = (m_t.group(1) or m_t.group(2) or m_t.group(3) or "").strip()
            if not creds_val:
                m_c = _CREDS_LINE_RE.match(line)
                if m_c:
                    creds_val = (m_c.group(1) or m_c.group(2) or m_c.group(3) or "").strip()
        if tunnel_val and _TUNNEL_PLACEHOLDER not in tunnel_val:
            if creds_val and _TUNNEL_PLACEHOLDER not in creds_val:
                return tunnel_val, creds_val
            return tunnel_val, f"/etc/cloudflared/{tunnel_val}.json"

    return _TUNNEL_PLACEHOLDER, f"/etc/cloudflared/{_TUNNEL_PLACEHOLDER}.json"


def _extract_preserved_worker_vars(worker_script_path: Path) -> dict[str, str]:
    """Preserve user-configured worker env vars (e.g., PUSH_KV_ID, DISABLE_PUSH) across re-renders."""
    if not worker_script_path.is_file():
        return {}
    try:
        text = worker_script_path.read_text(encoding="utf-8")
    except OSError:
        return {}
    preserved: dict[str, str] = {}
    for match in _WORKER_ASSIGN_RE.finditer(text):
        key = match.group(1)
        val = (
            match.group(2)
            if match.group(2) is not None
            else (match.group(3) if match.group(3) is not None else (match.group(4) or ""))
        )
        val = val.strip()
        if val:
            preserved[key] = val
    return preserved


def _resolve_suite_apps(
    root: Path,
    catalog: Catalog,
    selected_apps: Sequence[str],
    *,
    exclude_apps: Sequence[str] = (),
) -> list[str]:
    """Union configured apps (with .env present) + selected_apps, minus excluded, in catalog order."""
    excluded = {k.strip().lower() for k in exclude_apps}
    discovered = discover_configured_apps(root, catalog)
    active_discovered = {
        k for k in discovered if k not in excluded and catalog.get(k).env_path(root).is_file()
    }
    selected_norm = {k.strip().lower() for k in selected_apps if k.strip()} - excluded
    union_keys = active_discovered | selected_norm
    return [k for k in catalog.apps if k in union_keys]


def _read_existing_app_access(
    spec: AppSpec,
    env_map: Mapping[str, str],
) -> dict[str, list[str]]:
    al_raw = str(env_map.get("ALLOWLIST_FILE", "") or "").strip()
    if al_raw:
        al_path = Path(al_raw).expanduser()
        if al_path.is_file():
            try:
                doc = json.loads(al_path.read_text(encoding="utf-8"))
                admins = [str(e).strip().lower() for e in doc.get("admins", []) if str(e).strip()]
                members = [str(e).strip().lower() for e in doc.get("members", []) if str(e).strip()]
                return {"admins": admins, "members": members}
            except (OSError, ValueError, AttributeError):
                pass
    admins = [e.strip().lower() for e in env_map.get("ADMIN_EMAILS", "").split(",") if e.strip()]
    members = [e.strip().lower() for e in env_map.get("MEMBER_EMAILS", "").split(",") if e.strip()]
    return {"admins": admins, "members": members}


def render_app_service(
    root: Path,
    spec: AppSpec,
    *,
    user_name: str,
    group_name: str,
    service_scope: str = "system",
) -> str:
    """Render a systemd unit file for an app in either 'user' or 'system' scope."""
    app_dir = spec.app_dir(root)
    py_bin = app_dir / ".venv" / "bin" / "python"
    wd_line = f"WorkingDirectory={systemd_path_escape(app_dir)}"
    exec_line = f"ExecStart={systemd_exec_quote(py_bin)} -m {spec.run_module}"

    if service_scope == "user":
        return (
            "[Unit]\n"
            f"Description=Mechadomo — {spec.name}\n"
            "After=network-online.target\n\n"
            "[Service]\n"
            "Type=simple\n"
            f"{wd_line}\n"
            f"RuntimeDirectory={spec.runtime_dir}\n"
            f"Environment={spec.activity_env}=%t/{spec.runtime_dir}/last-active\n"
            f"{exec_line}\n"
            "Restart=on-failure\n"
            "RestartSec=3\n\n"
            "[Install]\n"
            "WantedBy=default.target\n"
        )

    return (
        "[Unit]\n"
        f"Description=Mechadomo — {spec.name}\n"
        "After=network-online.target docker.service study-sandbox-firewall.service\n"
        "Requires=docker.service study-sandbox-firewall.service\n\n"
        "[Service]\n"
        "Type=simple\n"
        f"User={user_name}\n"
        f"Group={group_name}\n"
        f"{wd_line}\n"
        f"RuntimeDirectory={spec.runtime_dir}\n"
        f"Environment={spec.activity_env}=/run/{spec.runtime_dir}/last-active\n"
        f"{exec_line}\n"
        "Restart=on-failure\n"
        "RestartSec=3\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


def _render_wake_hub_sync_service(user_name: str, group_name: str) -> str:
    return (
        "[Unit]\n"
        "Description=Sync per-app allowlists from Wake Hub\n"
        "After=network-online.target\n"
        "Wants=network-online.target\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"User={user_name}\n"
        f"Group={group_name}\n"
        "EnvironmentFile=/etc/wake-hub/sync.env\n"
        "StateDirectory=wake-hub\n"
        "StateDirectoryMode=0700\n"
        "ExecStart=/usr/bin/python3 /usr/local/bin/wake-hub-sync --output-dir /var/lib/wake-hub/allowlists\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )


def _render_wake_hub_sync_timer() -> str:
    return (
        "[Unit]\n"
        "Description=Periodically sync per-app allowlists from Wake Hub\n\n"
        "[Timer]\n"
        "OnBootSec=5s\n"
        "OnUnitActiveSec=30s\n"
        "AccuracySec=5s\n"
        "Unit=wake-hub-sync.service\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )


def _render_idle_shutdown_service() -> str:
    return (
        "[Unit]\n"
        "Description=Check devbox idle state and shut down when unused\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        "ExecStart=/usr/local/sbin/devbox-idle-shutdown\n"
    )


def _render_idle_shutdown_timer() -> str:
    return (
        "[Unit]\n"
        "Description=Run devbox idle shutdown check every 5 minutes\n\n"
        "[Timer]\n"
        "OnBootSec=15min\n"
        "OnUnitActiveSec=5min\n"
        "Unit=devbox-idle-shutdown.service\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )


def _render_apply_host_script(
    root: Path,
    out_dir: Path,
    catalog: Catalog,
    *,
    all_apps: Sequence[str],
    service_scope: str,
    wake_mode: str,
    backup_enabled: bool,
) -> str:
    """Generate a flat, declarative, user-auditable apply-host.sh (ONLY install + systemctl lines)."""
    lines: list[str] = [
        "#!/usr/bin/env bash",
        "# Mechadomo host-level systemd & firewall apply script (generated by ./setup.sh).",
        "# Audit every line before executing with: sudo ops/generated/apply-host.sh",
        "set -euo pipefail",
        "",
    ]
    enable_units: list[str] = ["study-sandbox-firewall.service"]
    system_app_units: list[str] = []

    fw_script_src = root / catalog.sandbox.firewall_script
    fw_src = out_dir / "study-sandbox-firewall.service"
    lines.append(
        f"install -m 0755 {shlex.quote(str(fw_script_src))} /usr/local/sbin/toolbox-sandbox-firewall"
    )
    lines.append(
        f"install -m 0644 {shlex.quote(str(fw_src))} /etc/systemd/system/study-sandbox-firewall.service"
    )

    if service_scope == "system":
        for key in all_apps:
            spec = catalog.get(key)
            unit_name = f"{spec.service_name}.service"
            src = out_dir / unit_name
            lines.append(
                f"install -m 0644 {shlex.quote(str(src))} /etc/systemd/system/{unit_name}"
            )
            enable_units.append(unit_name)
            system_app_units.append(unit_name)

    if backup_enabled:
        lines.append(
            f"install -m 0644 {shlex.quote(str(out_dir / 'suite-backup.service'))} "
            "/etc/systemd/system/suite-backup.service"
        )
        lines.append(
            f"install -m 0644 {shlex.quote(str(out_dir / 'suite-backup.timer'))} "
            "/etc/systemd/system/suite-backup.timer"
        )
        lines.append(
            f"install -m 0755 {shlex.quote(str(out_dir / 'toolbox-pre-shutdown-backup'))} "
            "/usr/local/bin/toolbox-pre-shutdown-backup"
        )
        enable_units.append("suite-backup.timer")

    if wake_mode == "gce":
        lines.append(
            f"install -m 0755 {shlex.quote(str(root / 'host' / 'allowlist_sync.py'))} "
            "/usr/local/bin/wake-hub-sync"
        )
        lines.append(
            f"install -m 0644 {shlex.quote(str(out_dir / 'wake-hub-sync.service'))} "
            "/etc/systemd/system/wake-hub-sync.service"
        )
        lines.append(
            f"install -m 0644 {shlex.quote(str(out_dir / 'wake-hub-sync.timer'))} "
            "/etc/systemd/system/wake-hub-sync.timer"
        )
        lines.append(
            f"install -m 0755 {shlex.quote(str(root / 'host' / 'devbox-idle-shutdown'))} "
            "/usr/local/sbin/devbox-idle-shutdown"
        )
        lines.append(
            f"install -m 0644 {shlex.quote(str(out_dir / 'devbox-idle-shutdown.service'))} "
            "/etc/systemd/system/devbox-idle-shutdown.service"
        )
        lines.append(
            f"install -m 0644 {shlex.quote(str(out_dir / 'devbox-idle-shutdown.timer'))} "
            "/etc/systemd/system/devbox-idle-shutdown.timer"
        )
        enable_units.extend(["wake-hub-sync.timer", "devbox-idle-shutdown.timer"])

    lines.append("")
    lines.append("systemctl daemon-reload")
    lines.append("systemctl enable --now " + " ".join(enable_units))
    if system_app_units:
        lines.append("systemctl restart " + " ".join(system_app_units))
    lines.append("")
    return "\n".join(lines)


def plan_ops_files(
    root: Path,
    catalog: Catalog,
    *,
    selected_apps: Sequence[str],
    hosting_mode: str,
    base_domain: str = "",
    wake_mode: str = "none",
    backup_cfg: Mapping[str, Any] | None = None,
    service_scope: str = "user",
    exclude_apps: Sequence[str] = (),
) -> dict[str, Any]:
    """Compute exact ops/generated/ outputs and stale files to prune without touching disk."""
    out_dir = root / "ops" / "generated"
    all_apps = _resolve_suite_apps(root, catalog, selected_apps, exclude_apps=exclude_apps)
    backup_enabled = bool(
        backup_cfg
        and (
            backup_cfg.get("enabled") is True
            or (backup_cfg.get("enabled", True) and str(backup_cfg.get("target") or "").strip())
        )
    )
    planned: list[str] = [str(out_dir / "study-sandbox-firewall.service")]

    active_app_services: set[str] = set()
    for key in all_apps:
        spec = catalog.get(key)
        svc_name = f"{spec.service_name}.service"
        active_app_services.add(svc_name)
        planned.append(str(out_dir / svc_name))

    if hosting_mode == "domain" and base_domain and all_apps:
        planned.append(str(out_dir / "cloudflared-config.yml"))
        if wake_mode == "gce":
            planned.extend(
                [
                    str(out_dir / "worker-deploy.sh"),
                    str(out_dir / "apps.json"),
                ]
            )

    if wake_mode == "gce":
        planned.extend(
            [
                str(out_dir / "wake-hub-sync.service"),
                str(out_dir / "wake-hub-sync.timer"),
                str(out_dir / "devbox-idle-shutdown.service"),
                str(out_dir / "devbox-idle-shutdown.timer"),
            ]
        )

    if backup_enabled:
        planned.extend(
            [
                str(out_dir / "suite-backup.service"),
                str(out_dir / "suite-backup.timer"),
                str(out_dir / "toolbox-pre-shutdown-backup"),
            ]
        )

    planned.append(str(out_dir / "apply-host.sh"))

    stale_files: list[str] = []
    if out_dir.is_dir():
        all_catalog_services = {f"{spec.service_name}.service" for spec in catalog.apps.values()}
        for svc_file in sorted(all_catalog_services - active_app_services):
            cand = out_dir / svc_file
            if cand.is_file():
                stale_files.append(str(cand))
        if wake_mode != "gce":
            for wake_file in (
                "wake-hub-sync.service",
                "wake-hub-sync.timer",
                "devbox-idle-shutdown.service",
                "devbox-idle-shutdown.timer",
            ):
                cand = out_dir / wake_file
                if cand.is_file():
                    stale_files.append(str(cand))
        if not backup_enabled:
            for bkp_file in (
                "suite-backup.service",
                "suite-backup.timer",
                "toolbox-pre-shutdown-backup",
            ):
                cand = out_dir / bkp_file
                if cand.is_file():
                    stale_files.append(str(cand))

    return {
        "all_apps": all_apps,
        "service_scope": service_scope,
        "planned_files": planned,
        "stale_files": stale_files,
    }


def render_ops_files(
    root: Path,
    catalog: Catalog,
    *,
    selected_apps: Sequence[str],
    hosting_mode: str,
    base_domain: str = "",
    wake_mode: str = "none",
    wake_origin: str = "",
    app_access: Mapping[str, Mapping[str, list[str]]] | None = None,
    backup_cfg: Mapping[str, Any] | None = None,
    service_scope: str = "user",
    exclude_apps: Sequence[str] = (),
    cloudflared_system_config: Path | None = None,
) -> list[str]:
    """Render ready-to-install host config files under ops/generated/ (gitignored)."""
    out_dir = root / "ops" / "generated"
    out_dir.mkdir(parents=True, exist_ok=True)
    user_name, group_name, _, _ = resolve_host_user_group()
    rendered: list[str] = []

    all_apps = _resolve_suite_apps(root, catalog, selected_apps, exclude_apps=exclude_apps)
    backup_enabled = bool(
        backup_cfg
        and (
            backup_cfg.get("enabled") is True
            or (backup_cfg.get("enabled", True) and str(backup_cfg.get("target") or "").strip())
        )
    )
    unit_scope = "system" if service_scope == "system" else "user"

    # Prune stale app service units and inactive optional units
    active_app_services = {f"{catalog.get(k).service_name}.service" for k in all_apps}
    all_catalog_services = {f"{spec.service_name}.service" for spec in catalog.apps.values()}
    for stale_svc in all_catalog_services - active_app_services:
        (out_dir / stale_svc).unlink(missing_ok=True)
    if wake_mode != "gce":
        for wake_file in (
            "wake-hub-sync.service",
            "wake-hub-sync.timer",
            "devbox-idle-shutdown.service",
            "devbox-idle-shutdown.timer",
        ):
            (out_dir / wake_file).unlink(missing_ok=True)
    if not backup_enabled:
        for bkp_file in (
            "suite-backup.service",
            "suite-backup.timer",
            "toolbox-pre-shutdown-backup",
        ):
            (out_dir / bkp_file).unlink(missing_ok=True)

    # 1. Shared sandbox firewall service (system unit — runs root-owned copy installed by apply-host.sh)
    fw_text = (
        "[Unit]\n"
        "Description=Mechadomo Docker sandbox network and metadata firewall\n"
        "After=docker.service\n"
        "Requires=docker.service\n"
        "PartOf=docker.service\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        "RemainAfterExit=yes\n"
        "ExecStart=/usr/local/sbin/toolbox-sandbox-firewall\n\n"
        "[Install]\n"
        "WantedBy=multi-user.target\n"
    )
    fw_path = out_dir / "study-sandbox-firewall.service"
    fw_path.write_text(fw_text, encoding="utf-8")
    rendered.append(str(fw_path))

    # 2. Per-app systemd services across the full union of configured + selected apps
    app_envs: dict[str, dict[str, str]] = {}
    for key in all_apps:
        spec = catalog.get(key)
        app_envs[key] = parse_env_file(spec.env_path(root))
        svc_path = out_dir / f"{spec.service_name}.service"
        svc_path.write_text(
            render_app_service(
                root,
                spec,
                user_name=user_name,
                group_name=group_name,
                service_scope=unit_scope,
            ),
            encoding="utf-8",
        )
        rendered.append(str(svc_path))

    # 3. Unified Cloudflare Tunnel ingress config + optional Wake Portal artifacts
    if hosting_mode == "domain" and base_domain and all_apps:
        deploy_cfg = load_deploy_config(root)
        existing_tunnel, existing_creds = _extract_existing_tunnel_config(
            out_dir,
            cloudflared_system_config=cloudflared_system_config,
        )
        deploy_tunnel = deploy_cfg.get("cloudflared_tunnel_id", "").strip()
        if deploy_tunnel and _TUNNEL_PLACEHOLDER not in deploy_tunnel:
            tunnel_uuid = deploy_tunnel
            if existing_tunnel == deploy_tunnel and _TUNNEL_PLACEHOLDER not in existing_creds:
                creds_file = existing_creds
            else:
                creds_file = f"/etc/cloudflared/{deploy_tunnel}.json"
        else:
            tunnel_uuid, creds_file = existing_tunnel, existing_creds
        ingress_lines = [
            "# Copy or merge into /etc/cloudflared/config.yml after creating a Cloudflare Tunnel",
            f"tunnel: {tunnel_uuid}",
            f"credentials-file: {creds_file}",
            "",
            "ingress:",
        ]
        worker_routes: dict[str, str] = {}
        wake_apps_seed: dict[str, Any] = {"apps": {}}

        host_rules: dict[str, list[tuple[str, int]]] = {}

        for key in all_apps:
            spec = catalog.get(key)
            env_map = app_envs[key]
            main_port = resolve_effective_main_port(spec, env_map)
            extra_ports = resolve_effective_extra_ports(spec, env_map)

            main_host = f"{spec.main_subdomain}.{base_domain}"
            host_rules.setdefault(main_host, []).append(("", main_port))
            worker_routes[main_host] = key

            extra_paths = getattr(spec, "extra_subdomain_paths", {}) or {}
            for extra_key, extra_port in extra_ports.items():
                sub = spec.extra_subdomains.get(extra_key)
                if sub:
                    extra_host = f"{sub}.{base_domain}"
                    path_prefix = str(extra_paths.get(extra_key, "") or "").strip()
                    host_rules.setdefault(extra_host, []).append((path_prefix, extra_port))

            access = (app_access or {}).get(key) or _read_existing_app_access(spec, env_map)
            wake_apps_seed["apps"][key] = {
                "name": spec.name,
                "description": spec.tagline,
                "url": f"https://{main_host}",
                "health_url": f"https://{main_host}/healthz",
                "admins": list(access.get("admins", [])),
                "members": list(access.get("members", [])),
            }

        for hostname, rules in host_rules.items():
            # Emit path-scoped rules (longest prefix first) before catch-all rules for shared hostnames.
            ordered_rules = sorted(
                rules,
                key=lambda item: (0 if item[0] else 1, -len(item[0])),
            )
            for path_prefix, port in ordered_rules:
                ingress_lines.append(f"  - hostname: {hostname}")
                if path_prefix:
                    clean_prefix = "/" + path_prefix.strip("/")
                    ingress_lines.append(f"    path: ^{re.escape(clean_prefix)}(/|$)")
                ingress_lines.append(f"    service: http://127.0.0.1:{port}")

        ingress_lines.append("  - service: http_status:404")
        cf_path = out_dir / "cloudflared-config.yml"
        cf_path.write_text("\n".join(ingress_lines) + "\n", encoding="utf-8")
        rendered.append(str(cf_path))

        if wake_mode == "gce":
            effective_wake = (wake_origin or f"https://wake.{base_domain}").rstrip("/") + "/"
            ws_path = out_dir / "worker-deploy.sh"
            preserved_vars = _extract_preserved_worker_vars(ws_path)
            if deploy_cfg.get("cloudflare_worker_name"):
                preserved_vars["WORKER_NAME"] = deploy_cfg["cloudflare_worker_name"]
            if deploy_cfg.get("push_kv_id"):
                preserved_vars["PUSH_KV_ID"] = deploy_cfg["push_kv_id"]
            if deploy_cfg.get("share_host"):
                preserved_vars["SHARE_HOST"] = deploy_cfg["share_host"]
            if deploy_cfg.get("share_kv_id"):
                preserved_vars["SHARE_KV_ID"] = deploy_cfg["share_kv_id"]
            ws_lines = [
                "#!/usr/bin/env bash",
                "set -euo pipefail",
                f"cd {shlex.quote(str(root / 'worker'))}",
                f"CLOUDFLARE_ZONE={shlex.quote(base_domain)} \\",
                f"WAKE_URL={shlex.quote(effective_wake)} \\",
                f"APP_ROUTES={shlex.quote(json.dumps(worker_routes, separators=(',', ':')))} \\",
            ]
            for var_key in _WORKER_PRESERVE_KEYS:
                if var_key in preserved_vars:
                    ws_lines.append(f"{var_key}={shlex.quote(preserved_vars[var_key])} \\")
            ws_lines.append("npm run deploy")
            ws_path.write_text("\n".join(ws_lines) + "\n", encoding="utf-8")
            os.chmod(ws_path, 0o755)
            rendered.append(str(ws_path))

            seed_path = out_dir / "apps.json"
            seed_path.write_text(json.dumps(wake_apps_seed, indent=2) + "\n", encoding="utf-8")
            rendered.append(str(seed_path))

    # 4. GCE Wake sync & idle-shutdown systemd units
    if wake_mode == "gce":
        sync_svc_path = out_dir / "wake-hub-sync.service"
        sync_svc_path.write_text(
            _render_wake_hub_sync_service(user_name, group_name),
            encoding="utf-8",
        )
        rendered.append(str(sync_svc_path))

        sync_timer_path = out_dir / "wake-hub-sync.timer"
        sync_timer_path.write_text(_render_wake_hub_sync_timer(), encoding="utf-8")
        rendered.append(str(sync_timer_path))

        idle_svc_path = out_dir / "devbox-idle-shutdown.service"
        idle_svc_path.write_text(_render_idle_shutdown_service(), encoding="utf-8")
        rendered.append(str(idle_svc_path))

        idle_timer_path = out_dir / "devbox-idle-shutdown.timer"
        idle_timer_path.write_text(_render_idle_shutdown_timer(), encoding="utf-8")
        rendered.append(str(idle_timer_path))

    # 5. Backup service, timer, and pre-shutdown hook
    if backup_enabled:
        suite_py = root / ".venv" / "bin" / "python"
        bkp_svc = (
            "[Unit]\n"
            "Description=Mechadomo WAL-Safe Backup\n"
            "After=network-online.target\n"
            "Wants=network-online.target\n\n"
            "[Service]\n"
            "Type=oneshot\n"
            f"User={user_name}\n"
            f"Group={group_name}\n"
            f"WorkingDirectory={systemd_path_escape(root)}\n"
            "RuntimeDirectory=suite-backup\n"
            f"ExecStart={systemd_exec_quote(suite_py)} -m suite backup --if-changed --json\n"
        )
        bkp_svc_path = out_dir / "suite-backup.service"
        bkp_svc_path.write_text(bkp_svc, encoding="utf-8")
        rendered.append(str(bkp_svc_path))

        bkp_timer = (
            "[Unit]\n"
            "Description=Daily Mechadomo WAL-Safe Backup\n\n"
            "[Timer]\n"
            "OnCalendar=daily\n"
            "RandomizedDelaySec=10m\n"
            "Persistent=true\n\n"
            "[Install]\n"
            "WantedBy=timers.target\n"
        )
        bkp_timer_path = out_dir / "suite-backup.timer"
        bkp_timer_path.write_text(bkp_timer, encoding="utf-8")
        rendered.append(str(bkp_timer_path))

        inner_cmd = (
            f"timeout 120 {shlex.quote(str(suite_py))} -m suite backup --if-changed --json"
        )
        hook_script = (
            "#!/usr/bin/env bash\n"
            "set -euo pipefail\n"
            f"exec su -s /bin/bash {shlex.quote(user_name)} -c {shlex.quote(inner_cmd)}\n"
        )
        hook_path = out_dir / "toolbox-pre-shutdown-backup"
        hook_path.write_text(hook_script, encoding="utf-8")
        os.chmod(hook_path, 0o755)
        rendered.append(str(hook_path))

    # 6. Flat, declarative, user-auditable apply-host.sh (NEVER runs repo Python as root)
    apply_path = out_dir / "apply-host.sh"
    apply_text = _render_apply_host_script(
        root,
        out_dir,
        catalog,
        all_apps=all_apps,
        service_scope=service_scope,
        wake_mode=wake_mode,
        backup_enabled=backup_enabled,
    )
    apply_path.write_text(apply_text, encoding="utf-8")
    os.chmod(apply_path, 0o755)
    rendered.append(str(apply_path))

    return rendered
