"""Unified process lifecycle control and clean app removal for Personal Toolbox.

Supports three runtime scopes transparently:
- ``local``: detached processes tracked via ``.setup/pids/<app>.pid`` and ``.setup/logs/<app>.log``
- ``user``: rootless ``systemd --user`` units under ``~/.config/systemd/user/``
- ``system``: host ``systemd`` units under ``/etc/systemd/system/``
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from suite.catalog import (
    AppSpec,
    Catalog,
    discover_configured_apps,
    load_catalog,
    probe_local_healthz,
)
from suite.customize import validate_custom_hooks
from suite.envfile import parse_env_file
from suite.ops_render import (
    consumed_bridges,
    default_system_systemd_dir,
    default_user_systemd_dir,
    render_ops_files,
    resolve_effective_all_ports,
)

_HOOK_SUPPORTED_APPS = frozenset({"spending", "portfolio", "giving"})


def _pids_dir(root: Path) -> Path:
    return root / ".setup" / "pids"


def _logs_dir(root: Path) -> Path:
    return root / ".setup" / "logs"


def _pid_file(root: Path, app_key: str) -> Path:
    return _pids_dir(root) / f"{app_key}.pid"


def _log_file(root: Path, app_key: str) -> Path:
    return _logs_dir(root) / f"{app_key}.log"


def _run_cmd(cmd: list[str], *, timeout: float = 15.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, "", str(exc)


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    # Check Linux zombie state so exited un-reaped children are not misreported as running
    stat_path = Path(f"/proc/{pid}/stat")
    if stat_path.is_file():
        with contextlib.suppress(OSError):
            stat_text = stat_path.read_text(encoding="utf-8", errors="replace")
            rparen = stat_text.rfind(")")
            if rparen != -1:
                fields = stat_text[rparen + 2 :].split()
                if fields and fields[0] == "Z":
                    return False
    return True


def _read_live_pid(pid_path: Path) -> int | None:
    if not pid_path.is_file():
        return None
    try:
        raw = pid_path.read_text(encoding="utf-8").strip()
        pid = int(raw)
    except (OSError, ValueError):
        pid_path.unlink(missing_ok=True)
        return None
    if not _pid_is_alive(pid):
        pid_path.unlink(missing_ok=True)
        return None
    return pid


def detect_app_scope(
    spec: AppSpec,
    *,
    user_systemd_dir: Path | None = None,
    system_systemd_dir: Path | None = None,
) -> str:
    """Detect whether an app is managed by systemd 'user', 'system', or 'local' PID files."""
    if sys.platform.startswith("linux"):
        u_dir = user_systemd_dir if user_systemd_dir is not None else default_user_systemd_dir()
        s_dir = system_systemd_dir if system_systemd_dir is not None else default_system_systemd_dir()
        svc_name = f"{spec.service_name}.service"
        if (u_dir / svc_name).is_file():
            return "user"
        if (s_dir / svc_name).is_file():
            return "system"
    return "local"


def _resolve_target_keys(
    root: Path,
    cat: Catalog,
    app_keys: Sequence[str] | None,
) -> tuple[list[str], str | None]:
    if app_keys is None:
        discovered = discover_configured_apps(root, cat)
        active = [k for k in discovered if cat.get(k).env_path(root).is_file()]
        if not active:
            return [], "No configured apps found."
        return active, None

    normalized: list[str] = []
    for raw in app_keys:
        for part in str(raw).split(","):
            key = part.strip().lower()
            if not key:
                continue
            if key not in cat.apps:
                valid = ", ".join(cat.apps.keys())
                return [], f"Unknown app key {key!r}. Valid keys: {valid}"
            if key not in normalized:
                normalized.append(key)
    if not normalized:
        return [], "Specify at least one valid app key."
    return normalized, None


def _start_local_app(root: Path, spec: AppSpec, env_map: dict[str, str]) -> dict[str, Any]:
    pid_path = _pid_file(root, spec.key)
    log_path = _log_file(root, spec.key)
    ports = resolve_effective_all_ports(spec, env_map)

    existing_pid = _read_live_pid(pid_path)
    if existing_pid is not None:
        return {
            "ok": True,
            "scope": "local",
            "status": "already_running",
            "pid": existing_pid,
            "ports": ports,
            "log_file": str(log_path),
        }

    app_dir = spec.app_dir(root)
    venv_py = app_dir / ".venv" / "bin" / "python"
    if not venv_py.is_file():
        return {
            "ok": False,
            "scope": "local",
            "status": "error",
            "detail": f"Virtualenv Python missing: {venv_py}",
            "ports": ports,
        }

    pid_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(root / ".setup", 0o700)
        os.chmod(pid_path.parent, 0o700)
        os.chmod(log_path.parent, 0o700)

    with log_path.open("ab") as log_fh:
        proc = subprocess.Popen(
            [str(venv_py), "-m", spec.run_module],
            cwd=str(app_dir),
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
        )
    pid_path.write_text(f"{proc.pid}\n", encoding="utf-8")
    return {
        "ok": True,
        "scope": "local",
        "status": "started",
        "pid": proc.pid,
        "ports": ports,
        "log_file": str(log_path),
    }


def _stop_local_app(root: Path, spec: AppSpec, *, stop_timeout: float = 3.0) -> dict[str, Any]:
    pid_path = _pid_file(root, spec.key)
    pid = _read_live_pid(pid_path)
    if pid is None:
        pid_path.unlink(missing_ok=True)
        return {"ok": True, "scope": "local", "status": "not_running", "pid": None}

    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pid_path.unlink(missing_ok=True)
        return {"ok": True, "scope": "local", "status": "stopped", "pid": pid}
    except PermissionError as exc:
        return {"ok": False, "scope": "local", "status": "error", "pid": pid, "detail": str(exc)}

    deadline = time.monotonic() + stop_timeout
    while time.monotonic() < deadline:
        if not _pid_is_alive(pid):
            break
        time.sleep(0.05)

    forced = False
    if _pid_is_alive(pid):
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGKILL)
            forced = True
        kill_deadline = time.monotonic() + 1.0
        while time.monotonic() < kill_deadline and _pid_is_alive(pid):
            time.sleep(0.05)

    pid_path.unlink(missing_ok=True)
    return {
        "ok": True,
        "scope": "local",
        "status": "stopped",
        "pid": pid,
        "forced_kill": forced,
    }


def _systemd_action(scope: str, action: str, spec: AppSpec) -> dict[str, Any]:
    svc = f"{spec.service_name}.service"
    if scope == "user":
        rc, out, err = _run_cmd(["systemctl", "--user", action, svc])
        if rc == 0:
            return {"ok": True, "scope": "user", "service": svc, "status": f"{action}_ok"}
        return {
            "ok": False,
            "scope": "user",
            "service": svc,
            "status": "error",
            "detail": err or out or f"systemctl --user {action} {svc} failed (rc={rc})",
        }

    # System unit: try non-interactive sudo first
    rc, out, err = _run_cmd(["sudo", "-n", "systemctl", action, svc])
    if rc == 0:
        return {"ok": True, "scope": "system", "service": svc, "status": f"{action}_ok"}
    cmd_hint = f"sudo systemctl {action} {svc}"
    return {
        "ok": False,
        "scope": "system",
        "service": svc,
        "status": "needs_action",
        "command": cmd_hint,
        "detail": err or out or f"Privilege required; run: {cmd_hint}",
    }


def _start_single(
    root: Path,
    spec: AppSpec,
    *,
    user_systemd_dir: Path | None = None,
    system_systemd_dir: Path | None = None,
) -> dict[str, Any]:
    scope = detect_app_scope(
        spec,
        user_systemd_dir=user_systemd_dir,
        system_systemd_dir=system_systemd_dir,
    )
    env_map = parse_env_file(spec.env_path(root))
    if scope == "local":
        return _start_local_app(root, spec, env_map)
    res = _systemd_action(scope, "start", spec)
    res["ports"] = resolve_effective_all_ports(spec, env_map)
    return res


def _stop_single(
    root: Path,
    spec: AppSpec,
    *,
    user_systemd_dir: Path | None = None,
    system_systemd_dir: Path | None = None,
) -> dict[str, Any]:
    scope = detect_app_scope(
        spec,
        user_systemd_dir=user_systemd_dir,
        system_systemd_dir=system_systemd_dir,
    )
    if scope == "local":
        return _stop_local_app(root, spec)
    return _systemd_action(scope, "stop", spec)


def _restart_single(
    root: Path,
    spec: AppSpec,
    *,
    user_systemd_dir: Path | None = None,
    system_systemd_dir: Path | None = None,
) -> dict[str, Any]:
    scope = detect_app_scope(
        spec,
        user_systemd_dir=user_systemd_dir,
        system_systemd_dir=system_systemd_dir,
    )
    env_map = parse_env_file(spec.env_path(root))
    if scope == "local":
        stop_res = _stop_local_app(root, spec)
        if not stop_res.get("ok"):
            return stop_res
        start_res = _start_local_app(root, spec, env_map)
        start_res["previous_pid"] = stop_res.get("pid")
        return start_res
    res = _systemd_action(scope, "restart", spec)
    res["ports"] = resolve_effective_all_ports(spec, env_map)
    return res


def start_apps(
    root_dir: Path,
    app_keys: Sequence[str] | None = None,
    *,
    user_systemd_dir: Path | None = None,
    system_systemd_dir: Path | None = None,
) -> dict[str, Any]:
    """Start selected (or all configured) Toolbox apps in their detected scope."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    keys, err = _resolve_target_keys(root, cat, app_keys)
    if err:
        return {"ok": False, "status": "error", "message": err, "apps": {}}

    results: dict[str, Any] = {}
    for key in keys:
        results[key] = _start_single(
            root,
            cat.get(key),
            user_systemd_dir=user_systemd_dir,
            system_systemd_dir=system_systemd_dir,
        )
    all_ok = all(r.get("ok") for r in results.values())
    has_needs_action = any(r.get("status") == "needs_action" for r in results.values())
    status = "ok" if all_ok else ("needs_action" if has_needs_action else "issues")
    return {"ok": all_ok, "status": status, "action": "start", "apps": results}


def stop_apps(
    root_dir: Path,
    app_keys: Sequence[str] | None = None,
    *,
    user_systemd_dir: Path | None = None,
    system_systemd_dir: Path | None = None,
) -> dict[str, Any]:
    """Stop selected (or all configured) Toolbox apps in their detected scope."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    keys, err = _resolve_target_keys(root, cat, app_keys)
    if err:
        return {"ok": False, "status": "error", "message": err, "apps": {}}

    results: dict[str, Any] = {}
    for key in keys:
        results[key] = _stop_single(
            root,
            cat.get(key),
            user_systemd_dir=user_systemd_dir,
            system_systemd_dir=system_systemd_dir,
        )
    all_ok = all(r.get("ok") for r in results.values())
    has_needs_action = any(r.get("status") == "needs_action" for r in results.values())
    status = "ok" if all_ok else ("needs_action" if has_needs_action else "issues")
    return {"ok": all_ok, "status": status, "action": "stop", "apps": results}


def restart_apps(
    root_dir: Path,
    app_keys: Sequence[str] | None = None,
    *,
    user_systemd_dir: Path | None = None,
    system_systemd_dir: Path | None = None,
) -> dict[str, Any]:
    """Restart selected (or all configured) Toolbox apps in their detected scope."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    keys, err = _resolve_target_keys(root, cat, app_keys)
    if err:
        return {"ok": False, "status": "error", "message": err, "apps": {}}

    results: dict[str, Any] = {}
    for key in keys:
        results[key] = _restart_single(
            root,
            cat.get(key),
            user_systemd_dir=user_systemd_dir,
            system_systemd_dir=system_systemd_dir,
        )
    all_ok = all(r.get("ok") for r in results.values())
    has_needs_action = any(r.get("status") == "needs_action" for r in results.values())
    status = "ok" if all_ok else ("needs_action" if has_needs_action else "issues")
    return {"ok": all_ok, "status": status, "action": "restart", "apps": results}


def _poll_ports_healthy(
    ports: Sequence[int],
    *,
    timeout: float = 5.0,
    poll_interval: float = 0.2,
    health_prober: Callable[[int], bool] = probe_local_healthz,
) -> tuple[bool, dict[int, bool], int]:
    start = time.monotonic()
    deadline = start + max(0.0, timeout)
    last_status: dict[int, bool] = {p: False for p in ports}
    while True:
        last_status = {p: bool(health_prober(p)) for p in ports}
        if all(last_status.values()):
            elapsed_ms = int((time.monotonic() - start) * 1000)
            return True, last_status, elapsed_ms
        if time.monotonic() >= deadline:
            elapsed_ms = int((time.monotonic() - start) * 1000)
            return False, last_status, elapsed_ms
        time.sleep(min(poll_interval, max(0.01, deadline - time.monotonic())))


def reload_apps(
    root_dir: Path,
    app_keys: Sequence[str] | None = None,
    *,
    health_timeout: float = 5.0,
    poll_interval: float = 0.2,
    health_prober: Callable[[int], bool] = probe_local_healthz,
    user_systemd_dir: Path | None = None,
    system_systemd_dir: Path | None = None,
) -> dict[str, Any]:
    """Validate custom hooks, restart eligible apps, and poll /healthz up to 5s."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    keys, err = _resolve_target_keys(root, cat, app_keys)
    if err:
        return {"ok": False, "status": "error", "message": err, "hooks": {}, "apps": {}}

    hook_targets = [k for k in keys if k in _HOOK_SUPPORTED_APPS]
    hook_results: dict[str, Any] = {}
    if hook_targets:
        hook_report = validate_custom_hooks(root, apps=hook_targets)
        hook_results = dict(hook_report.get("hooks") or {})

    results: dict[str, Any] = {}
    for key in keys:
        spec = cat.get(key)
        env_map = parse_env_file(spec.env_path(root))
        ports = resolve_effective_all_ports(spec, env_map)
        hook_info = hook_results.get(key, {"status": "not_applicable"})

        if isinstance(hook_info, dict) and hook_info.get("status") == "error":
            results[key] = {
                "ok": False,
                "status": "hook_error",
                "scope": detect_app_scope(
                    spec,
                    user_systemd_dir=user_systemd_dir,
                    system_systemd_dir=system_systemd_dir,
                ),
                "hook": hook_info,
                "restarted": False,
                "healthy": False,
                "ports": {p: False for p in ports},
            }
            continue

        restart_res = _restart_single(
            root,
            spec,
            user_systemd_dir=user_systemd_dir,
            system_systemd_dir=system_systemd_dir,
        )
        if not restart_res.get("ok"):
            results[key] = {
                **restart_res,
                "hook": hook_info,
                "restarted": False,
                "healthy": False,
            }
            continue

        healthy, port_status, elapsed_ms = _poll_ports_healthy(
            ports,
            timeout=health_timeout,
            poll_interval=poll_interval,
            health_prober=health_prober,
        )
        results[key] = {
            **restart_res,
            "ok": healthy,
            "status": "ok" if healthy else "unhealthy",
            "hook": hook_info,
            "restarted": True,
            "healthy": healthy,
            "ports": port_status,
            "health_elapsed_ms": elapsed_ms,
        }

    all_ok = all(r.get("ok") for r in results.values())
    has_needs_action = any(r.get("status") == "needs_action" for r in results.values())
    status = "ok" if all_ok else ("needs_action" if has_needs_action else "issues")
    return {
        "ok": all_ok,
        "status": status,
        "action": "reload",
        "hooks": hook_results,
        "apps": results,
    }


def status_apps(
    root_dir: Path,
    app_keys: Sequence[str] | None = None,
    *,
    health_prober: Callable[[int], bool] = probe_local_healthz,
    user_systemd_dir: Path | None = None,
    system_systemd_dir: Path | None = None,
) -> dict[str, Any]:
    """Return runtime status, scope, PID/unit state, and /healthz checks for Toolbox apps."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    keys, err = _resolve_target_keys(root, cat, app_keys)
    if err:
        return {"ok": False, "status": "error", "message": err, "apps": {}}

    results: dict[str, Any] = {}
    for key in keys:
        spec = cat.get(key)
        env_map = parse_env_file(spec.env_path(root))
        ports = resolve_effective_all_ports(spec, env_map)
        port_health = {p: bool(health_prober(p)) for p in ports}
        healthy = bool(ports) and all(port_health.values())
        scope = detect_app_scope(
            spec,
            user_systemd_dir=user_systemd_dir,
            system_systemd_dir=system_systemd_dir,
        )

        if scope == "local":
            pid = _read_live_pid(_pid_file(root, key))
            results[key] = {
                "scope": "local",
                "running": pid is not None,
                "active_state": "active" if pid is not None else "inactive",
                "pid": pid,
                "ports": port_health,
                "healthy": healthy,
                "log_file": str(_log_file(root, key)),
            }
        elif scope == "user":
            svc = f"{spec.service_name}.service"
            rc, out, _ = _run_cmd(["systemctl", "--user", "is-active", svc])
            _, en_out, _ = _run_cmd(["systemctl", "--user", "is-enabled", svc])
            results[key] = {
                "scope": "user",
                "service": svc,
                "running": rc == 0,
                "active_state": out or ("active" if rc == 0 else "inactive"),
                "enabled_state": en_out or "unknown",
                "ports": port_health,
                "healthy": healthy,
            }
        else:
            svc = f"{spec.service_name}.service"
            rc, out, _ = _run_cmd(["systemctl", "is-active", svc])
            _, en_out, _ = _run_cmd(["systemctl", "is-enabled", svc])
            results[key] = {
                "scope": "system",
                "service": svc,
                "running": rc == 0,
                "active_state": out or ("active" if rc == 0 else "inactive"),
                "enabled_state": en_out or "unknown",
                "ports": port_health,
                "healthy": healthy,
            }

    return {"ok": True, "status": "ok", "apps": results}


def logs_app(
    root_dir: Path,
    app_key: str,
    lines: int = 80,
    *,
    user_systemd_dir: Path | None = None,
    system_systemd_dir: Path | None = None,
) -> dict[str, Any]:
    """Return recent log lines for one Toolbox app across local, user, or system scopes."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    norm_key = str(app_key or "").strip().lower()
    if norm_key not in cat.apps:
        return {
            "ok": False,
            "status": "error",
            "message": f"Unknown app key {app_key!r}. Valid keys: {', '.join(cat.apps)}",
        }
    line_count = max(1, int(lines))
    spec = cat.get(norm_key)
    scope = detect_app_scope(
        spec,
        user_systemd_dir=user_systemd_dir,
        system_systemd_dir=system_systemd_dir,
    )

    if scope == "local":
        log_path = _log_file(root, norm_key)
        if not log_path.is_file():
            return {
                "ok": True,
                "status": "ok",
                "app": norm_key,
                "scope": "local",
                "log_file": str(log_path),
                "lines": [],
                "text": "",
                "note": "Log file does not exist yet.",
            }
        raw_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
        tail = raw_lines[-line_count:]
        return {
            "ok": True,
            "status": "ok",
            "app": norm_key,
            "scope": "local",
            "log_file": str(log_path),
            "lines": tail,
            "text": "\n".join(tail),
        }

    svc = f"{spec.service_name}.service"
    cmd = (
        ["journalctl", "--user", "-u", svc, "-n", str(line_count), "--no-pager"]
        if scope == "user"
        else ["journalctl", "-u", svc, "-n", str(line_count), "--no-pager"]
    )
    rc, out, err = _run_cmd(cmd)
    if rc != 0:
        hint = f"sudo journalctl -u {svc} -n {line_count} --no-pager" if scope == "system" else ""
        return {
            "ok": False,
            "status": "error",
            "app": norm_key,
            "scope": scope,
            "service": svc,
            "message": err or out or f"journalctl exited with code {rc}",
            **({"hint": hint} if hint else {}),
        }
    log_lines = out.splitlines() if out else []
    return {
        "ok": True,
        "status": "ok",
        "app": norm_key,
        "scope": scope,
        "service": svc,
        "lines": log_lines,
        "text": out,
    }


def _remove_env_keys(env_path: Path, keys_to_remove: set[str]) -> list[str]:
    """Atomically remove specific KEY=... lines from a .env file while preserving 0600 mode."""
    if not env_path.is_file() or not keys_to_remove:
        return []
    removed: list[str] = []
    kept_lines: list[str] = []
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            kept_lines.append(raw_line)
            continue
        lhs = stripped[7:].strip() if stripped.startswith("export ") else stripped
        key = lhs.split("=", 1)[0].strip()
        if key in keys_to_remove:
            removed.append(key)
        else:
            kept_lines.append(raw_line)
    if not removed:
        return []

    content = "\n".join(kept_lines).rstrip("\n") + "\n"
    tmp_path = env_path.with_name(f".{env_path.name}.tmp.{os.getpid()}.{secrets.token_hex(4)}")
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, env_path)
        os.chmod(env_path, 0o600)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
    return sorted(set(removed))


def _infer_suite_render_settings(
    root: Path,
    cat: Catalog,
    remaining_apps: Sequence[str],
    *,
    user_systemd_dir: Path,
    system_systemd_dir: Path,
) -> dict[str, Any]:
    hosting_mode = "local"
    base_domain = ""
    wake_mode = "none"
    wake_origin = ""
    detected_scopes: set[str] = set()

    for key in remaining_apps:
        spec = cat.get(key)
        env_map = parse_env_file(spec.env_path(root))
        origin = env_map.get(spec.origin_env, "").strip().rstrip("/")
        if origin.startswith("https://"):
            hosting_mode = "domain"
            if not base_domain:
                bd = env_map.get("BASE_DOMAIN", "").strip().lower().strip(".")
                if bd:
                    base_domain = bd
                else:
                    host = (urlparse(origin).hostname or "").lower()
                    prefix = f"{spec.main_subdomain}."
                    if host.startswith(prefix) and len(host) > len(prefix):
                        base_domain = host[len(prefix) :]
        wo = env_map.get("WAKE_ORIGIN", "").strip().rstrip("/")
        al_raw = env_map.get("ALLOWLIST_FILE", "").strip()
        if wo or al_raw.startswith("/var/lib/wake-hub/"):
            wake_mode = "gce"
            if wo and not wake_origin:
                wake_origin = wo
        detected_scopes.add(
            detect_app_scope(
                spec,
                user_systemd_dir=user_systemd_dir,
                system_systemd_dir=system_systemd_dir,
            )
        )

    if "system" in detected_scopes:
        service_scope = "system"
    elif "user" in detected_scopes:
        service_scope = "user"
    else:
        service_scope = "local"

    backup_cfg: dict[str, Any] | None = None
    bkp_path = root / ".setup" / "backup.json"
    if bkp_path.is_file():
        with contextlib.suppress(OSError, ValueError):
            parsed = json.loads(bkp_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                backup_cfg = parsed

    return {
        "hosting_mode": hosting_mode,
        "base_domain": base_domain,
        "wake_mode": wake_mode,
        "wake_origin": wake_origin,
        "service_scope": service_scope,
        "backup_cfg": backup_cfg,
    }


def remove_apps(
    root_dir: Path,
    app_keys: Sequence[str],
    delete_data: bool = False,
    *,
    user_systemd_dir: Path | None = None,
    system_systemd_dir: Path | None = None,
    cloudflared_system_config: Path | None = None,
) -> dict[str, Any]:
    """Cleanly stop, disable, unlink allowlists & dangling bridges, and re-render ops/generated/.

    NEVER deletes SQLite databases unless ``delete_data=True`` is explicitly passed.
    """
    root = root_dir.resolve()
    cat = load_catalog(root)
    u_dir = user_systemd_dir if user_systemd_dir is not None else default_user_systemd_dir()
    s_dir = system_systemd_dir if system_systemd_dir is not None else default_system_systemd_dir()

    keys, err = _resolve_target_keys(root, cat, app_keys)
    if err:
        return {"ok": False, "status": "error", "message": err, "removed_apps": [], "apps": {}}

    target_set = set(keys)
    per_app: dict[str, Any] = {}
    apply_steps: list[str] = []
    allowlists_removed: list[str] = []
    bridges_cleaned: dict[str, list[str]] = {}
    user_daemon_reload_needed = False

    for key in keys:
        spec = cat.get(key)
        env_path = spec.env_path(root)
        env_map = parse_env_file(env_path)
        scope = detect_app_scope(spec, user_systemd_dir=u_dir, system_systemd_dir=s_dir)
        svc = f"{spec.service_name}.service"
        app_info: dict[str, Any] = {"scope": scope}

        # 1. Stop & disable service + remove unit file
        if scope == "local":
            app_info["service_stop"] = _stop_local_app(root, spec)
        elif scope == "user":
            rc_dis, out_dis, err_dis = _run_cmd(["systemctl", "--user", "disable", "--now", svc])
            unit_path = u_dir / svc
            unit_removed = False
            if unit_path.is_file():
                unit_path.unlink(missing_ok=True)
                unit_removed = True
            user_daemon_reload_needed = True
            app_info["service_stop"] = {
                "ok": rc_dis == 0 or not shutil.which("systemctl"),
                "service": svc,
                "unit_removed": unit_removed,
                "detail": err_dis or out_dis or "disabled and removed user unit",
            }
        else:
            unit_path = s_dir / svc
            rc_dis, _, _ = _run_cmd(["sudo", "-n", "systemctl", "disable", "--now", svc])
            rc_rm, _, _ = _run_cmd(["sudo", "-n", "rm", "-f", str(unit_path)])
            rc_rel, _, _ = _run_cmd(["sudo", "-n", "systemctl", "daemon-reload"])
            if rc_dis == 0 and rc_rm == 0 and rc_rel == 0:
                app_info["service_stop"] = {
                    "ok": True,
                    "service": svc,
                    "unit_removed": True,
                    "detail": "disabled and removed system unit",
                }
            else:
                step = (
                    f"sudo systemctl disable --now {svc} && "
                    f"sudo rm -f {shlex.quote(str(unit_path))} && "
                    "sudo systemctl daemon-reload"
                )
                apply_steps.append(step)
                app_info["service_stop"] = {
                    "ok": False,
                    "status": "needs_action",
                    "service": svc,
                    "apply_step": step,
                }

        # 2. Remove <app>.json from allowlist_dir so Suite Switcher has no dead links
        al_raw = env_map.get("ALLOWLIST_FILE", "").strip()
        al_candidates: list[Path] = []
        if al_raw:
            al_candidates.append(Path(al_raw).expanduser())
        default_al = Path.home() / ".config" / "toolbox" / "allowlists" / f"{key}.json"
        if default_al not in al_candidates and not al_raw:
            al_candidates.append(default_al)

        removed_al: list[str] = []
        for al_path in al_candidates:
            if not al_path.is_file():
                continue
            if str(al_path).startswith("/var/lib/wake-hub/"):
                apply_steps.append(
                    f"Remove '{key}' from your Wake Portal /admin page so synced allowlist {al_path} is cleaned up."
                )
                continue
            try:
                al_path.unlink(missing_ok=True)
                removed_al.append(str(al_path))
                allowlists_removed.append(str(al_path))
            except OSError as exc:
                apply_steps.append(f"Remove allowlist file manually: {al_path} ({exc})")
        app_info["allowlists_removed"] = removed_al

        # 3. Remove dangling bridge vars from consumer .env files
        for other_key, other_spec in cat.apps.items():
            if other_key in target_set:
                continue
            other_env_path = other_spec.env_path(root)
            if not other_env_path.is_file():
                continue
            keys_to_strip: set[str] = set()
            for bridge in consumed_bridges(other_spec):
                if bridge.from_app == key:
                    keys_to_strip.add(bridge.url_env)
                    keys_to_strip.add(bridge.token_env)
            if keys_to_strip:
                stripped = _remove_env_keys(other_env_path, keys_to_strip)
                if stripped:
                    bridges_cleaned.setdefault(other_key, []).extend(stripped)

        # 4. Remove app .env configuration
        env_removed = False
        if env_path.is_file():
            env_path.unlink(missing_ok=True)
            env_removed = True
        app_info["env_removed"] = env_removed

        # 5. Preserve SQLite DB by default; delete ONLY when delete_data=True
        db_path = spec.db_path(root)
        deleted_files: list[str] = []
        if delete_data:
            for sidecar in (
                db_path,
                Path(f"{db_path}-wal"),
                Path(f"{db_path}-shm"),
                Path(f"{db_path}-journal"),
            ):
                if sidecar.is_file():
                    sidecar.unlink(missing_ok=True)
                    deleted_files.append(str(sidecar))
            app_info["data_deleted"] = deleted_files
            app_info["data_preserved"] = False
        else:
            app_info["data_deleted"] = []
            app_info["data_preserved"] = db_path.is_file()

        per_app[key] = app_info

    if user_daemon_reload_needed and shutil.which("systemctl"):
        _run_cmd(["systemctl", "--user", "daemon-reload"])

    # 6. Re-render ops/generated/ across remaining configured apps
    remaining_apps = [
        k
        for k in discover_configured_apps(root, cat)
        if k not in target_set and cat.get(k).env_path(root).is_file()
    ]
    render_cfg = _infer_suite_render_settings(
        root,
        cat,
        remaining_apps,
        user_systemd_dir=u_dir,
        system_systemd_dir=s_dir,
    )
    generated_ops = render_ops_files(
        root,
        cat,
        selected_apps=remaining_apps,
        hosting_mode=render_cfg["hosting_mode"],
        base_domain=render_cfg["base_domain"],
        wake_mode=render_cfg["wake_mode"],
        wake_origin=render_cfg["wake_origin"],
        backup_cfg=render_cfg["backup_cfg"],
        service_scope=render_cfg["service_scope"],
        exclude_apps=keys,
        cloudflared_system_config=cloudflared_system_config,
    )
    if not remaining_apps:
        out_dir = root / "ops" / "generated"
        for leftover in ("cloudflared-config.yml", "worker-deploy.sh", "apps.json"):
            (out_dir / leftover).unlink(missing_ok=True)

    return {
        "ok": not apply_steps,
        "status": "needs_action" if apply_steps else "ok",
        "removed_apps": keys,
        "remaining_apps": remaining_apps,
        "allowlists_removed": allowlists_removed,
        "bridges_cleaned": {k: sorted(set(v)) for k, v in bridges_cleaned.items()},
        "delete_data": delete_data,
        "apps": per_app,
        "generated_ops": generated_ops,
        "apply_steps": apply_steps,
    }
