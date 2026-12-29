"""Safe monorepo update flow (`./setup.sh update`)."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from suite.agent_mode import compute_agent_image_hash
from suite.backup import _wal_safe_sqlite_snapshot, load_backup_config, run_backup
from suite.catalog import (
    AppSpec,
    Catalog,
    discover_configured_apps,
    load_catalog,
    probe_local_healthz,
)
from suite.customize import validate_custom_hooks
from suite.envfile import parse_env_file
from suite.process_ctl import (
    _pid_file,
    _read_live_pid,
    _start_local_app,
    _stop_local_app,
)

_HOOK_CAPABLE_APPS = frozenset({"spending", "portfolio", "giving"})
_PRE_UPDATE_SNAPSHOT_RETENTION = 3


def _run(cmd: list[str], *, cwd: Path) -> tuple[int, str]:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    out = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, out.strip()


def _utc_now_slug() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _compute_docker_tree_hash(root: Path) -> str:
    """Compute the canonical sandbox image SHA-256 matching `build-image`."""
    return compute_agent_image_hash(root)


def _read_recorded_agent_image_sha(root: Path) -> str:
    sha_file = root / ".setup" / "agent-image.sha"
    if not sha_file.is_file():
        return ""
    with contextlib.suppress(OSError):
        return sha_file.read_text(encoding="utf-8").strip()
    return ""


def _create_local_pre_update_snapshot(
    root: Path,
    cat: Catalog,
    app_keys: Sequence[str],
    *,
    pre_update_sha: str = "",
    retain: int = _PRE_UPDATE_SNAPSHOT_RETENTION,
) -> dict[str, Any]:
    """Take a lightweight WAL-safe SQLite snapshot under `.setup/pre-update-snapshots/<ts>/`."""
    dbs_to_copy: list[tuple[str, Path]] = []
    for key in app_keys:
        if key not in cat.apps:
            continue
        src_db = cat.get(key).db_path(root)
        if src_db.is_file():
            dbs_to_copy.append((key, src_db))

    if not dbs_to_copy:
        return {"step": "pre_update_snapshot", "status": "skipped", "detail": "No SQLite databases found."}

    snaps_root = root / ".setup" / "pre-update-snapshots"
    snaps_root.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(snaps_root, 0o700)

    slug = _utc_now_slug()
    snap_dir = snaps_root / slug
    suffix = 1
    while snap_dir.exists():
        snap_dir = snaps_root / f"{slug}-{suffix}"
        suffix += 1
    snap_dir.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(snap_dir, 0o700)

    snapshotted: dict[str, Any] = {}
    for key, src_db in dbs_to_copy:
        dst_db = snap_dir / key / src_db.name
        info = _wal_safe_sqlite_snapshot(src_db, dst_db)
        snapshotted[key] = {"filename": src_db.name, **info}

    meta = {
        "timestamp": _utc_now_iso(),
        "pre_update_sha": pre_update_sha,
        "apps": snapshotted,
    }
    meta_path = snap_dir / "snapshot-meta.json"
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    with contextlib.suppress(OSError):
        os.chmod(meta_path, 0o600)

    # Retain only the last `retain` snapshot directories (newest by name)
    existing_dirs = sorted(
        (p for p in snaps_root.iterdir() if p.is_dir() and not p.name.startswith(".")),
        key=lambda p: p.name,
        reverse=True,
    )
    pruned: list[str] = []
    for old_dir in existing_dirs[max(1, retain) :]:
        shutil.rmtree(old_dir, ignore_errors=True)
        pruned.append(old_dir.name)

    return {
        "step": "pre_update_snapshot",
        "status": "ok",
        "path": str(snap_dir),
        "apps": sorted(snapshotted.keys()),
        "pruned": pruned,
    }


def _effective_ports_for_app(root: Path, spec: AppSpec) -> list[int]:
    """Read effective ports from app `.env` with catalog defaults fallback."""
    env_map = parse_env_file(spec.env_path(root))

    def _parse_port(raw: str | None, default: int) -> int:
        if raw:
            try:
                val = int(raw.strip())
                if 1 <= val <= 65535:
                    return val
            except ValueError:
                pass
        return default

    ports = [_parse_port(env_map.get(spec.port_env), spec.main_port)]
    extra_port_envs: dict[str, str] = dict(getattr(spec, "extra_port_envs", {}) or {})
    if "artifacts" in spec.extra_ports and "artifacts" not in extra_port_envs:
        extra_port_envs["artifacts"] = "ARTIFACT_PORT"
    for extra_key, default_port in spec.extra_ports.items():
        env_var = extra_port_envs.get(extra_key, "")
        ports.append(_parse_port(env_map.get(env_var) if env_var else None, default_port))
    return ports


def _wait_for_healthz(
    ports: Sequence[int],
    *,
    timeout_sec: float = 5.0,
    interval_sec: float = 0.5,
) -> bool:
    """Poll `/healthz` across all app ports with a short retry window."""
    if not ports:
        return True
    deadline = time.monotonic() + max(0.0, timeout_sec)
    while True:
        if all(probe_local_healthz(p) for p in ports):
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(max(0.01, interval_sec), remaining))


def _detect_active_systemd_scope(svc: str) -> str | None:
    """Return 'user' if active under systemd --user, 'system' if active under system systemd, else None."""
    if not shutil.which("systemctl"):
        return None
    if subprocess.run(["systemctl", "--user", "is-active", svc], capture_output=True, check=False).returncode == 0:
        return "user"
    if subprocess.run(["systemctl", "is-active", svc], capture_output=True, check=False).returncode == 0:
        return "system"
    return None


def _pip_install_cmd(venv_py: Path, *, has_uv: bool, specs: Sequence[str]) -> list[str]:
    if has_uv:
        return ["uv", "pip", "install", "--quiet", "--python", str(venv_py), *specs]
    return [str(venv_py), "-m", "pip", "install", "--quiet", *specs]


def run_update(
    root_dir: Path,
    *,
    apps: Sequence[str] | None = None,
    skip_backup: bool = False,
    skip_pull: bool = False,
    restart_services: bool = True,
    healthz_timeout: float = 5.0,
    healthz_interval: float = 0.5,
) -> dict[str, Any]:
    """Take a pre-update backup/snapshot, fast-forward pull if clean, refresh deps, test, validate hooks, and restart active services."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    initial_keys = list(apps) if apps else discover_configured_apps(root, cat)
    steps: list[dict[str, Any]] = []

    has_git = (root / ".git").exists()
    pre_update_sha = ""
    if has_git:
        rc_sha, sha_out = _run(["git", "rev-parse", "HEAD"], cwd=root)
        if rc_sha == 0:
            pre_update_sha = sha_out.strip()

    pre_docker_hash = _compute_docker_tree_hash(root)
    recorded_image_sha = _read_recorded_agent_image_sha(root)

    # 1. Pre-update backup if configured & enabled, else lightweight local SQLite snapshot
    if not skip_backup:
        bcfg = load_backup_config(root)
        if bcfg.get("target") and bcfg.get("enabled", True):
            bkp = run_backup(root, if_changed=True)
            steps.append({"step": "pre_update_backup", "status": bkp.get("status", "ok")})
        else:
            snap_step = _create_local_pre_update_snapshot(
                root,
                cat,
                initial_keys,
                pre_update_sha=pre_update_sha,
            )
            steps.append(snap_step)

    # 2. Git fast-forward pull (only when tracked working tree is clean)
    if not skip_pull and has_git:
        _, dirty = _run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=root)
        if dirty:
            return {
                "ok": False,
                "status": "dirty_worktree",
                "message": "Working tree has uncommitted changes; commit/stash them or rerun with --skip-pull.",
                "pre_update_sha": pre_update_sha,
                "post_update_sha": pre_update_sha,
                "docker_rebuild_recommended": False,
                "restart_commands": [],
                "steps": steps,
            }
        rc, out = _run(["git", "pull", "--ff-only"], cwd=root)
        if rc != 0:
            return {
                "ok": False,
                "status": "git_pull_failed",
                "message": out[:300],
                "pre_update_sha": pre_update_sha,
                "post_update_sha": pre_update_sha,
                "docker_rebuild_recommended": False,
                "restart_commands": [],
                "steps": steps,
            }
        steps.append({"step": "git_pull", "status": "ok", "detail": out[:160]})

    post_update_sha = pre_update_sha
    if has_git:
        rc_sha, sha_out = _run(["git", "rev-parse", "HEAD"], cwd=root)
        if rc_sha == 0:
            post_update_sha = sha_out.strip()

    # Reload catalog.json AFTER git pull so newly added upstream apps/metadata take effect
    cat = load_catalog(root)
    target_keys = list(apps) if apps else discover_configured_apps(root, cat)

    # Check docker/ hash drift
    post_docker_hash = _compute_docker_tree_hash(root)
    docker_rebuild_recommended = bool(
        (pre_docker_hash and post_docker_hash and pre_docker_hash != post_docker_hash)
        or (recorded_image_sha and post_docker_hash and recorded_image_sha != post_docker_hash)
    )
    if docker_rebuild_recommended:
        steps.append(
            {
                "step": "docker_drift_check",
                "status": "rebuild_recommended",
                "detail": "docker/ files changed; run `./setup.sh build-image` to refresh the sandbox image.",
            }
        )

    # 3. Refresh root .venv
    has_uv = shutil.which("uv") is not None
    all_ok = True
    root_venv_ok = True
    root_venv_py = root / ".venv" / "bin" / "python"
    if root_venv_py.is_file() and (root / "pyproject.toml").is_file():
        rc_root, out_root = _run(
            _pip_install_cmd(root_venv_py, has_uv=has_uv, specs=["-e", "."]),
            cwd=root,
        )
        if rc_root != 0:
            all_ok = False
            root_venv_ok = False
            steps.append({"step": "root_venv", "status": "error", "detail": out_root[:240]})
        else:
            steps.append({"step": "root_venv", "status": "ok"})
    else:
        steps.append({"step": "root_venv", "status": "skipped", "detail": "No root .venv found"})

    # 4. Refresh installed app .venvs (and editable-install packages/toolbox-core if present) + run tests
    core_pkg = root / "packages" / "toolbox-core"
    has_core_pkg = (core_pkg / "pyproject.toml").is_file()

    app_results: dict[str, Any] = {}
    restart_commands: list[str] = []

    for key in target_keys:
        spec = cat.get(key)
        app_dir = spec.app_dir(root)
        venv_py = app_dir / ".venv" / "bin" / "python"
        if not venv_py.is_file():
            app_results[key] = {"status": "skipped", "detail": "No .venv found"}
            continue

        install_specs = ["-e", str(core_pkg), "-e", ".[dev]"] if has_core_pkg else ["-e", ".[dev]"]
        install_cmd = _pip_install_cmd(venv_py, has_uv=has_uv, specs=install_specs)
        rc_i, out_i = _run(install_cmd, cwd=app_dir)
        if rc_i != 0:
            all_ok = False
            app_results[key] = {"status": "error", "stage": "install", "detail": out_i[:240]}
            continue

        rc_t, out_t = _run([str(app_dir / ".venv" / "bin" / "pytest"), "-q"], cwd=app_dir)
        if rc_t != 0:
            all_ok = False
            app_results[key] = {"status": "error", "stage": "pytest", "detail": out_t[-240:]}
            continue

        app_results[key] = {"status": "ok", "restarted": False, "healthy": None}

    # 5. Validate custom hooks across installed hook-capable apps
    hook_targets = [k for k in target_keys if k in _HOOK_CAPABLE_APPS]
    custom_hooks_report: dict[str, Any] = {"ok": True, "status": "ok", "hooks": {}}
    if hook_targets:
        custom_hooks_report = validate_custom_hooks(root, apps=hook_targets)
        steps.append(
            {
                "step": "validate_custom_hooks",
                "status": custom_hooks_report.get("status", "ok"),
                "hooks": custom_hooks_report.get("hooks", {}),
            }
        )
        if not custom_hooks_report.get("ok", True):
            all_ok = False
            for hkey, hinfo in (custom_hooks_report.get("hooks") or {}).items():
                if isinstance(hinfo, dict) and hinfo.get("status") == "error":
                    entry = app_results.setdefault(hkey, {})
                    entry["hook_error"] = hinfo.get("error", "Custom hook validation failed.")
                    if entry.get("status") == "ok":
                        entry["status"] = "error"
                        entry["stage"] = "custom_hooks"

    # 6. Restart active systemd services (user or system via sudo -n) or local PID-tracked apps and poll /healthz
    if restart_services and root_venv_ok:
        has_systemctl = bool(shutil.which("systemctl"))
        for key in target_keys:
            entry = app_results.get(key)
            if not entry or entry.get("status") != "ok":
                continue
            spec = cat.get(key)
            app_dir = spec.app_dir(root)
            svc = f"{spec.service_name}.service"
            scope = _detect_active_systemd_scope(svc) if has_systemctl else None

            if scope is None:
                if _read_live_pid(_pid_file(root, key)) is None:
                    continue
                entry["service_scope"] = "local"
                stop_res = _stop_local_app(root, spec)
                if not stop_res.get("ok"):
                    all_ok = False
                    entry["restarted"] = False
                    entry["status"] = "error"
                    entry["detail"] = str(stop_res.get("detail") or "Failed stopping local app.")
                    continue
                start_res = _start_local_app(root, spec, parse_env_file(spec.env_path(root)))
                if not start_res.get("ok"):
                    all_ok = False
                    entry["restarted"] = False
                    entry["status"] = "error"
                    entry["detail"] = str(start_res.get("detail") or "Failed starting local app.")
                    continue
                entry["restarted"] = True
                ports = _effective_ports_for_app(root, spec)
                healthy = _wait_for_healthz(
                    ports,
                    timeout_sec=healthz_timeout,
                    interval_sec=healthz_interval,
                )
                entry["healthy"] = healthy
                if not healthy:
                    all_ok = False
                    entry["status"] = "unhealthy"
                    entry["detail"] = f"Health check failed on port(s) {ports} after restart."
                continue

            entry["service_scope"] = scope
            if scope == "user":
                rc_r, out_r = _run(["systemctl", "--user", "restart", svc], cwd=app_dir)
                manual_cmd = f"systemctl --user restart {svc}"
            else:
                rc_r, out_r = _run(["sudo", "-n", "systemctl", "restart", svc], cwd=app_dir)
                manual_cmd = f"sudo systemctl restart {svc}"

            if rc_r != 0:
                entry["restarted"] = False
                entry["status"] = "needs_restart"
                entry["restart_command"] = manual_cmd
                if out_r:
                    entry["detail"] = out_r[:240]
                restart_commands.append(manual_cmd)
                continue

            entry["restarted"] = True
            ports = _effective_ports_for_app(root, spec)
            healthy = _wait_for_healthz(
                ports,
                timeout_sec=healthz_timeout,
                interval_sec=healthz_interval,
            )
            entry["healthy"] = healthy
            if not healthy:
                all_ok = False
                entry["status"] = "unhealthy"
                entry["detail"] = f"Health check failed on port(s) {ports} after restart."

    if not all_ok:
        final_ok = False
        final_status = "issues"
    elif restart_commands:
        final_ok = False
        final_status = "needs_restart"
    else:
        final_ok = True
        final_status = "ok"

    return {
        "ok": final_ok,
        "status": final_status,
        "pre_update_sha": pre_update_sha,
        "post_update_sha": post_update_sha,
        "docker_rebuild_recommended": docker_rebuild_recommended,
        "restart_commands": restart_commands,
        "custom_hooks": custom_hooks_report,
        "steps": steps,
        "apps": app_results,
    }
