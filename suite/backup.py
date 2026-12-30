"""WAL-safe SQLite + persistent files + Toolbox repo overlay backup & restore engine."""

from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import socket
import sqlite3
import subprocess
import tarfile
import tempfile
from collections.abc import Generator, Sequence
from datetime import UTC, datetime
from fnmatch import fnmatch
from pathlib import Path
from typing import Any
from urllib.parse import quote

from suite.catalog import Catalog, discover_configured_apps, load_catalog, probe_local_healthz
from suite.envfile import parse_env_file
from suite.ops_render import is_portal_allowlist_dir, resolve_effective_all_ports
from suite.process_ctl import (
    _pid_file,
    _poll_ports_healthy,
    _read_live_pid,
    _run_cmd,
    _start_local_app,
    _stop_local_app,
)

_SECRET_OPS_PATTERNS = (
    ".env",
    ".env.*",
    "*.env",
    "*.key",
    "*.pem",
    "*.p12",
    "*.pfx",
    "*.age",
    "*api_key*",
    "*api-key*",
    "*apikey*",
    "*secret*",
    "*credential*",
    "*token*",
)
_GLOBAL_DATA_SECRET_PATTERNS = (
    ".env",
    ".env.*",
    "*.env",
    "*.key",
    "*.pem",
    "*.p12",
    "*.pfx",
    "*.age",
    "*api_key*",
    "*api-key*",
    "*apikey*",
)
_CACHE_DIR_PARTS = frozenset({"__pycache__", ".pytest_cache", ".ruff_cache"})
_LOCAL_SOURCE_EXCLUDE_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".setup",
        "dist",
        "build",
    }
)
_LOCAL_SOURCE_EXCLUDE_FILES = (
    "*.pyc",
    "*.pyo",
    "*.db",
    "*.db-wal",
    "*.db-shm",
    "*.sqlite",
    "*.sqlite3",
    ".DS_Store",
)
_REMOTE_COLON_RE = re.compile(r"^[A-Za-z0-9_.-]+(?:@[A-Za-z0-9_.-]+)?:")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _utc_now_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_now_slug() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def load_backup_config(root_dir: Path) -> dict[str, Any]:
    cfg_path = root_dir.resolve() / ".setup" / "backup.json"
    if not cfg_path.is_file():
        return {}
    return json.loads(cfg_path.read_text(encoding="utf-8"))


def _atomic_write_json_0600(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        if path.parent.name == ".setup":
            os.chmod(path.parent, 0o700)
    encoded = (json.dumps(payload, indent=2) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        os.write(fd, encoded)
        os.fchmod(fd, 0o600)
    except Exception:
        os.close(fd)
        Path(tmp_name).unlink(missing_ok=True)
        raise
    else:
        os.close(fd)
    os.replace(tmp_name, path)


def save_backup_config(root_dir: Path, cfg: dict[str, Any]) -> Path:
    cfg_path = root_dir.resolve() / ".setup" / "backup.json"
    _atomic_write_json_0600(cfg_path, cfg)
    return cfg_path


def _load_answers_quiet(root: Path) -> dict[str, Any]:
    ans_path = root / ".setup" / "answers.json"
    if not ans_path.is_file():
        return {}
    try:
        parsed = json.loads(ans_path.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else {}
    except (OSError, ValueError):
        return {}


def resolve_allowlist_dir(root_dir: Path, catalog: Catalog | None = None) -> Path:
    """Resolve the effective allowlist directory from answers.json, app .env files, or default."""
    root = root_dir.resolve()
    answers = _load_answers_quiet(root)

    raw_al = str(answers.get("allowlist_dir") or "").strip()
    if raw_al:
        return Path(raw_al).expanduser().resolve()

    # Check configured app .env files for ALLOWLIST_FILE parent
    cat: Catalog | None = catalog
    if cat is None:
        with contextlib.suppress(OSError, ValueError, TypeError):
            cat = load_catalog(root)
    if cat is not None:
        for spec in cat.apps.values():
            env_path = spec.env_path(root)
            if not env_path.is_file():
                continue
            env_map = parse_env_file(env_path)
            al_file = env_map.get("ALLOWLIST_FILE", "").strip()
            if al_file:
                return Path(al_file).expanduser().parent.resolve()
    else:
        for base_name in ("apps", "apps-local"):
            apps_dir = root / base_name
            if apps_dir.is_dir():
                for env_path in sorted(apps_dir.glob("*/.env")):
                    env_map = parse_env_file(env_path)
                    al_file = env_map.get("ALLOWLIST_FILE", "").strip()
                    if al_file:
                        return Path(al_file).expanduser().parent.resolve()

    if str(answers.get("wake_mode") or "").strip().lower() == "gce":
        wake_al = Path("/var/lib/wake-hub/allowlists")
        if wake_al.is_dir():
            return wake_al

    return (Path.home() / ".config" / "toolbox" / "allowlists").resolve()


def resolve_suite_prefs_db(root_dir: Path) -> Path:
    """Resolve the shared suite_prefs.db path from TOOLBOX_SUITE_PREFS_DB or ~/.config/toolbox/suite_prefs.db."""
    raw = os.environ.get("TOOLBOX_SUITE_PREFS_DB", "").strip()
    if raw:
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            return (root_dir.resolve() / candidate).resolve()
        return candidate.resolve()
    return (Path.home() / ".config" / "toolbox" / "suite_prefs.db").resolve()


@contextlib.contextmanager
def _backup_lock(root_dir: Path, *, blocking: bool = False) -> Generator[Path, None, None]:
    """Acquire an atomic fcntl.flock on a persistent lock file.

    Never unlinks the lock file (avoiding POSIX flock inode races). While the lock
    is held, best-effort maintains `/run/suite-backup/active.lock` if `/run/suite-backup`
    is writable so `devbox-idle-shutdown` detects active backups.
    """
    lock_dir = root_dir.resolve() / ".setup"
    lock_dir.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(lock_dir, 0o700)
    lock_path = lock_dir / "backup.lock"

    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    with contextlib.suppress(OSError):
        os.fchmod(fd, 0o600)

    flags = fcntl.LOCK_EX if blocking else (fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        fcntl.flock(fd, flags)
    except OSError as exc:
        os.close(fd)
        if exc.errno in (errno.EACCES, errno.EAGAIN) or isinstance(exc, BlockingIOError):
            raise RuntimeError(
                f"Another Toolbox backup or restore is already running (lock held on {lock_path})."
            ) from exc
        raise

    active_marker: Path | None = None
    try:
        with contextlib.suppress(OSError):
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, f"{os.getpid()}\n".encode("ascii"))

        run_dir = Path("/run/suite-backup")
        with contextlib.suppress(OSError):
            if run_dir.is_dir() and os.access(run_dir, os.W_OK):
                marker = run_dir / "active.lock"
                marker.write_text(f"{os.getpid()}\n", encoding="utf-8")
                active_marker = marker

        yield lock_path
    finally:
        if active_marker is not None:
            with contextlib.suppress(OSError):
                active_marker.unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _wal_safe_sqlite_snapshot(src_db: Path, dst_db: Path) -> dict[str, Any]:
    """Take an online WAL-consistent SQLite backup and verify PRAGMA integrity_check."""
    dst_db.parent.mkdir(parents=True, exist_ok=True)
    if dst_db.exists():
        dst_db.unlink()
    uri_src = quote(str(src_db), safe="/:")
    with (
        contextlib.closing(sqlite3.connect(f"file:{uri_src}?mode=ro", uri=True, timeout=30.0)) as src_conn,
        contextlib.closing(sqlite3.connect(dst_db)) as dst_conn,
    ):
        src_conn.backup(dst_conn)
    os.chmod(dst_db, 0o600)
    with contextlib.closing(sqlite3.connect(dst_db)) as chk:
        row = chk.execute("PRAGMA integrity_check").fetchone()
        integrity = str(row[0]) if row else "unknown"
    if integrity.lower() != "ok":
        raise RuntimeError(f"SQLite integrity check failed for {src_db.name}: {integrity}")
    return {
        "bytes": dst_db.stat().st_size,
        "sha256": _sha256_file(dst_db),
        "integrity": integrity,
    }


def _matches_any(rel_posix: str, globs: Sequence[str]) -> bool:
    for pat in globs:
        # Support `dir/**` prefix matching cleanly in addition to fnmatch
        if pat.endswith("/**"):
            prefix = pat[:-3]
            if fnmatch(rel_posix, prefix) or rel_posix.startswith(prefix + "/") or fnmatch(rel_posix, pat):
                return True
            # Handle wildcards before /** like data/users/*/topics/**
            parts = prefix.split("/")
            rel_parts = rel_posix.split("/")
            if len(rel_parts) >= len(parts) and all(
                fnmatch(rel_parts[i], parts[i]) for i in range(len(parts))
            ):
                return True
        elif fnmatch(rel_posix, pat):
            return True
    return False


def _is_secret_data_file(rel_posix: str, filename: str) -> bool:
    """Return True if a file under app data/ looks like a secret that must stay out of backups."""
    low_name = filename.lower()
    if any(fnmatch(low_name, pat) for pat in _GLOBAL_DATA_SECRET_PATTERNS):
        return True
    if rel_posix.startswith("data/custom_"):
        return any(fnmatch(low_name, pat) for pat in _SECRET_OPS_PATTERNS)
    return False


def _sqlite_files(db: Path) -> set[Path]:
    return {db, *(Path(f"{db}{suffix}") for suffix in ("-wal", "-shm", "-journal"))}


def _collect_app_files(
    data_dir: Path,
    include_globs: Sequence[str],
    exclude_globs: Sequence[str],
) -> list[Path]:
    if not include_globs:
        return []
    if not data_dir.is_dir():
        return []
    always_exclude = ("*.db-wal", "*.db-shm", "**/.env", ".env")
    matched: list[Path] = []
    for path in sorted(data_dir.rglob("*")):
        if not path.is_file():
            continue
        if path.is_symlink():
            continue
        rel_path = Path("data") / path.relative_to(data_dir)
        if any(part in _CACHE_DIR_PARTS for part in rel_path.parts):
            continue
        rel = rel_path.as_posix()
        if any(fnmatch(path.name, ex) for ex in ("*.db-wal", "*.db-shm", "*.pyc", "*.pyo", ".env")):
            continue
        if _is_secret_data_file(rel, path.name):
            continue
        if _matches_any(rel, [*exclude_globs, *always_exclude]):
            continue
        if _matches_any(rel, include_globs):
            matched.append(path)
    return matched


def _is_safe_ops_file(rel_path: Path) -> bool:
    """Return True if a rendered ops/generated/ file is non-secret and safe to back up."""
    for part in rel_path.parts:
        if part.startswith("."):
            return False
    low_name = rel_path.name.lower()
    return not any(fnmatch(low_name, pat) for pat in _SECRET_OPS_PATTERNS)


def _load_base_catalog_keys(root: Path) -> set[str]:
    """Return app keys declared in tracked root catalog.json (excluding catalog.local.json)."""
    cat_path = root / "catalog.json"
    if not cat_path.is_file():
        return set()
    try:
        raw = json.loads(cat_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    apps = raw.get("apps") if isinstance(raw, dict) else None
    if not isinstance(apps, dict):
        return set()
    return {str(k).strip().lower() for k in apps}


def _is_safe_rel_subpath(rel: str) -> bool:
    if not rel or rel.startswith("/") or "\\" in rel:
        return False
    parts = Path(rel).parts
    return bool(parts) and all(p not in {"", ".", ".."} for p in parts)


def _is_safe_local_source_file(rel_path: Path) -> bool:
    """Return True if a file inside a local-only app tree is non-secret source code safe to back up."""
    parts = rel_path.parts
    if not parts:
        return False
    if parts[0] == "data":
        return False
    for parent_part in parts[:-1]:
        if parent_part in _LOCAL_SOURCE_EXCLUDE_DIRS or parent_part.endswith(".egg-info"):
            return False
    low_name = rel_path.name.lower()
    if low_name == ".env.example":
        return True
    if any(fnmatch(low_name, pat) for pat in _LOCAL_SOURCE_EXCLUDE_FILES):
        return False
    return not any(fnmatch(low_name, pat) for pat in _SECRET_OPS_PATTERNS)


def _collect_local_app_source_files(app_dir: Path) -> list[Path]:
    """Collect sanitized source files from a local-only app tree, pruning venvs, .git, data/, and caches."""
    matched: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(app_dir, followlinks=False):
        cur = Path(dirpath)
        rel_dir = cur.relative_to(app_dir)
        is_app_root = rel_dir == Path(".")
        dirnames[:] = sorted(
            d
            for d in dirnames
            if not (cur / d).is_symlink()
            and d not in _LOCAL_SOURCE_EXCLUDE_DIRS
            and not d.endswith(".egg-info")
            and not (is_app_root and d == "data")
        )
        for fname in sorted(filenames):
            fpath = cur / fname
            if fpath.is_symlink() or not fpath.is_file():
                continue
            rel_path = fpath.relative_to(app_dir)
            if _is_safe_local_source_file(rel_path):
                matched.append(fpath)
    return matched


def _capture_toolbox_overlay(
    root: Path,
    dst_overlay: Path,
    *,
    catalog: Catalog | None = None,
) -> dict[str, Any]:
    """Capture non-secret Toolbox state, ops/generated/, allowlists, catalog.local.json, local app source, and git overlay."""
    dst_overlay.mkdir(parents=True, exist_ok=True)
    meta: dict[str, Any] = {}

    # 1. Non-secret .setup files (answers.json, backup.json, deploy.json — never secrets)
    setup_dir = root / ".setup"
    for fname in ("answers.json", "backup.json", "deploy.json"):
        src = setup_dir / fname
        if src.is_file():
            shutil.copy2(src, dst_overlay / fname)
            meta[fname] = _sha256_file(dst_overlay / fname)

    # 2. Optional gitignored catalog.local.json overlay
    cat_local = root / "catalog.local.json"
    if cat_local.is_file():
        shutil.copy2(cat_local, dst_overlay / "catalog.local.json")
        meta["catalog.local.json"] = _sha256_file(dst_overlay / "catalog.local.json")

    # 3. Non-secret rendered ops/generated/ files
    ops_gen = root / "ops" / "generated"
    if ops_gen.is_dir():
        ops_hashes: dict[str, str] = {}
        ops_dst_root = dst_overlay / "ops-generated"
        for src_file in sorted(ops_gen.rglob("*")):
            if not src_file.is_file():
                continue
            rel = src_file.relative_to(ops_gen)
            if not _is_safe_ops_file(rel):
                continue
            dst_file = ops_dst_root / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
            ops_hashes[rel.as_posix()] = _sha256_file(dst_file)
        if ops_hashes:
            meta["ops_generated"] = ops_hashes

    # 4. Effective allowlist files (answers.json -> app .env ALLOWLIST_FILE -> ~/.config/toolbox/allowlists)
    effective_al = resolve_allowlist_dir(root, catalog)
    if effective_al.is_dir():
        al_hashes: dict[str, str] = {}
        al_dst = dst_overlay / "local-allowlists"
        for jf in sorted(effective_al.glob("*.json")):
            if jf.name.startswith(".") or not jf.is_file():
                continue
            al_dst.mkdir(parents=True, exist_ok=True)
            shutil.copy2(jf, al_dst / jf.name)
            al_hashes[jf.name] = _sha256_file(al_dst / jf.name)
        if al_hashes:
            meta["allowlist_dir"] = str(effective_al)
            meta["allowlists"] = al_hashes
            if is_portal_allowlist_dir(effective_al):
                # Sync markers are host-specific and are never copied into the backup.
                meta["allowlists_managed_by"] = "wake_portal"

    # 4b. Sanitized source code for local-only apps (declared in catalog.local.json, not catalog.json)
    eff_cat: Catalog | None = catalog
    if eff_cat is None:
        with contextlib.suppress(OSError, ValueError, TypeError):
            eff_cat = load_catalog(root)

    apps_local_gi = root / "apps-local" / ".gitignore"
    if apps_local_gi.is_file() and not apps_local_gi.is_symlink():
        shutil.copy2(apps_local_gi, dst_overlay / "apps-local.gitignore")
        meta["apps_local_gitignore"] = _sha256_file(dst_overlay / "apps-local.gitignore")

    if eff_cat is not None:
        base_keys = _load_base_catalog_keys(root)
        local_apps_meta: dict[str, Any] = {}
        local_apps_dst_root = dst_overlay / "local-apps"
        for key, spec in eff_cat.apps.items():
            if key in base_keys:
                continue
            app_dir = spec.app_dir(root)
            if not app_dir.is_dir() or app_dir == root or not app_dir.is_relative_to(root):
                continue
            rel_app_path = app_dir.relative_to(root).as_posix()
            src_files = _collect_local_app_source_files(app_dir)
            data_dir, db = spec.storage_paths(root)
            private = _sqlite_files(db)
            file_hashes: dict[str, str] = {}
            app_dst_root = local_apps_dst_root / key
            for src_file in src_files:
                if src_file.is_relative_to(data_dir) or src_file in private:
                    continue
                rel = src_file.relative_to(app_dir).as_posix()
                dst_file = app_dst_root / rel
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, dst_file)
                file_hashes[rel] = _sha256_file(dst_file)
            if file_hashes:
                local_apps_meta[key] = {
                    "path": rel_app_path,
                    "files": file_hashes,
                }
        if local_apps_meta:
            meta["local_apps"] = local_apps_meta

    # 5. Git overlay (HEAD SHA, branch, diff patch, and bundle of unpushed commits if any)
    git_dir = root / ".git"
    if git_dir.exists():
        def _git(*args: str) -> tuple[int, str]:
            proc = subprocess.run(
                ["git", "-C", str(root), *args],
                capture_output=True,
                text=True,
                check=False,
            )
            return proc.returncode, (proc.stdout or "").strip()

        _, head_sha = _git("rev-parse", "HEAD")
        _, branch = _git("rev-parse", "--abbrev-ref", "HEAD")
        _, status_txt = _git("status", "--porcelain")
        meta["git_head"] = head_sha
        meta["git_branch"] = branch
        meta["git_dirty"] = bool(status_txt)

        if status_txt:
            _, diff_txt = _git("diff", "HEAD")
            if diff_txt:
                patch_path = dst_overlay / "local-uncommitted.patch"
                patch_path.write_text(diff_txt + "\n", encoding="utf-8")
                meta["uncommitted_patch_sha256"] = _sha256_file(patch_path)

        # Bundle unpushed local commits: try @{u}, else fall back to merge-base against origin/main
        bundle_base = ""
        rc_up, upstream = _git("rev-parse", "--abbrev-ref", "@{u}")
        if rc_up == 0 and upstream:
            bundle_base = upstream
        else:
            for base_ref in ("origin/main", "origin/master"):
                rc_mb, merge_base = _git("merge-base", "HEAD", base_ref)
                if rc_mb == 0 and merge_base:
                    bundle_base = merge_base
                    break

        if bundle_base:
            rc_cnt, ahead = _git("rev-list", "--count", f"{bundle_base}..HEAD")
            if rc_cnt == 0 and ahead.isdigit() and int(ahead) > 0:
                bundle_path = dst_overlay / "unpushed-commits.bundle"
                rc_b = subprocess.run(
                    ["git", "-C", str(root), "bundle", "create", str(bundle_path), f"{bundle_base}..HEAD"],
                    capture_output=True,
                    check=False,
                ).returncode
                if rc_b == 0 and bundle_path.is_file():
                    meta["unpushed_commits"] = int(ahead)
                    meta["unpushed_base"] = bundle_base
                    meta["unpushed_bundle_sha256"] = _sha256_file(bundle_path)

    (dst_overlay / "overlay-meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta


def _content_digest(
    apps: dict[str, Any],
    overlay: dict[str, Any],
    suite_prefs: dict[str, Any] | None = None,
) -> str:
    # Include the key set even for empty apps. A new digest format also forces
    # one fresh publication for caches created before subset manifests merged.
    parts = ["apps:" + json.dumps(sorted(apps)), "overlay:" + json.dumps(overlay, sort_keys=True)]
    if suite_prefs:
        parts.append("suite_prefs:" + json.dumps(suite_prefs, sort_keys=True))
    for key, entry in apps.items():
        if entry.get("db"):
            parts.append(f"{key}:db:{entry['db']['sha256']}")
        for rel, info in entry.get("files", {}).items():
            parts.append(f"{key}:file:{rel}:{info['sha256']}")
    return hashlib.sha256("\n".join(sorted(parts)).encode()).hexdigest()


def stage_backup(
    root_dir: Path,
    staging_dir: Path,
    *,
    apps: Sequence[str] | None = None,
    catalog: Catalog | None = None,
) -> dict[str, Any]:
    """Create a clean, verified WAL-safe backup staging tree and manifest.json."""
    root = root_dir.resolve()
    cat = catalog or load_catalog(root)
    target_keys = list(apps) if apps is not None else discover_configured_apps(root, cat)

    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(staging_dir, 0o700)

    apps_manifest: dict[str, Any] = {}

    for key in target_keys:
        spec = cat.get(key)
        data_dir, src_db = spec.storage_paths(root)
        app_stage = staging_dir / "apps" / key
        app_entry: dict[str, Any] = {"name": spec.name, "db": None, "files": {}}

        if src_db.is_file():
            dst_db = app_stage / src_db.name
            db_info = _wal_safe_sqlite_snapshot(src_db, dst_db)
            app_entry["db"] = {"filename": src_db.name, **db_info}

        files = _collect_app_files(data_dir, spec.backup.include_globs, spec.backup.exclude_globs)
        private = _sqlite_files(src_db)
        for src_file in files:
            if src_file in private:
                continue
            rel = (Path("data") / src_file.relative_to(data_dir)).as_posix()
            dst_file = app_stage / "files" / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
            sha = _sha256_file(dst_file)
            app_entry["files"][rel] = {"bytes": dst_file.stat().st_size, "sha256": sha}

        apps_manifest[key] = app_entry

    suite_prefs_meta: dict[str, Any] | None = None
    src_suite_prefs = resolve_suite_prefs_db(root)
    if src_suite_prefs.is_file():
        dst_suite_prefs = staging_dir / "suite-prefs" / "suite_prefs.db"
        sp_info = _wal_safe_sqlite_snapshot(src_suite_prefs, dst_suite_prefs)
        suite_prefs_meta = {"filename": "suite_prefs.db", **sp_info}

    overlay_meta = _capture_toolbox_overlay(root, staging_dir / "toolbox-git-overlay", catalog=cat)
    content_digest = _content_digest(apps_manifest, overlay_meta, suite_prefs_meta)
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "timestamp": _utc_now_iso(),
        "hostname": socket.gethostname(),
        "content_digest": content_digest,
        "apps": apps_manifest,
        "toolbox_overlay": overlay_meta,
    }
    if suite_prefs_meta is not None:
        manifest["suite_prefs"] = suite_prefs_meta
    manifest_path = staging_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def _encrypt_staging_age(staging_dir: Path, age_recipient: str, out_dir: Path) -> Path:
    if shutil.which("age") is None:
        raise RuntimeError("`age` CLI not found in PATH; install age or set encrypt='none'.")
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = _utc_now_slug()
    tar_path = out_dir / f"toolbox-backup-{slug}.tar.gz"
    age_path = out_dir / f"toolbox-backup-{slug}.tar.gz.age"
    try:
        with tarfile.open(tar_path, "w:gz") as tf:
            tf.add(staging_dir, arcname="toolbox-backup")
        proc = subprocess.run(
            ["age", "-r", age_recipient.strip(), "-o", str(age_path), str(tar_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"age encryption failed: {proc.stderr.strip()}")
        os.chmod(age_path, 0o600)
        return age_path
    finally:
        tar_path.unlink(missing_ok=True)


def _link_or_copy(src: str, dst: str) -> None:
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _swap_dir_atomically(
    src_dir: Path, dst_dir: Path, *, preserve_apps: dict[str, Any] | None = None
) -> None:
    """Copy `src_dir` to a sibling temp directory and swap it into `dst_dir` without pre-deleting `dst_dir`."""
    dst_dir.parent.mkdir(parents=True, exist_ok=True)
    suffix = f"{_utc_now_slug()}-{os.getpid()}"
    tmp_dir = dst_dir.parent / f".{dst_dir.name}.tmp-{suffix}"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    prev_dir = dst_dir.parent / f".{dst_dir.name}.prev-{suffix}"
    if prev_dir.exists():
        shutil.rmtree(prev_dir)

    try:
        shutil.copytree(src_dir, tmp_dir)
        # Carry the previously published siblings into the new local tree
        # before swapping. Hard links avoid a second full copy on large sites.
        for key, entry in (preserve_apps or {}).items():
            if not _is_safe_rel_subpath(key) or "/" in key:
                raise ValueError(f"Unsafe sibling app key: {key!r}")
            relative = _slot(Path("."), entry.get("alternate", False)) / "apps" / key
            previous = dst_dir / relative
            if not previous.resolve().is_relative_to(dst_dir.resolve()) or previous.is_symlink():
                raise ValueError(f"Unsafe sibling app path: {key!r}")
            if previous.is_dir() or entry.get("db") or entry.get("files"):
                shutil.copytree(previous, tmp_dir / relative, symlinks=True, copy_function=_link_or_copy)
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise

    moved_prev = False
    try:
        if dst_dir.exists():
            os.replace(dst_dir, prev_dir)
            moved_prev = True
        os.replace(tmp_dir, dst_dir)
    except Exception:
        if moved_prev and prev_dir.exists() and not dst_dir.exists():
            with contextlib.suppress(OSError):
                os.replace(prev_dir, dst_dir)
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    else:
        if moved_prev:
            shutil.rmtree(prev_dir, ignore_errors=True)


def _slot(root: Path, alternate: bool) -> Path:
    return root / "alternate" if alternate else root


def _publish_subset(
    staging: Path, backend: str, target: str, account: str
) -> dict[str, Any]:
    """Upload only selected trees, publishing the merged manifest last.

    Remote stores lack directory swaps. Alternate between two locations per
    changed tree so a failed upload cannot corrupt the published generation.
    """
    latest = target.rstrip("/") + "/latest"
    if backend == "local":
        latest = str(Path(target).expanduser().resolve() / "latest")
    elif backend == "rclone":
        latest = latest.removeprefix("rclone://")
    cli = {"rsync": "rsync", "gcs": "gcloud", "rclone": "rclone"}.get(backend)
    if cli and shutil.which(cli) is None:
        raise RuntimeError(f"{cli} not found in PATH.")
    acct = [f"--account={account.strip()}"] if account.strip() else []

    def transfer(src: str, dst: str, *, tree: bool = False, reading: bool = False) -> None:
        if backend == "gcs":
            action = ["rsync", "-r", "--checksums-only", "--delete-unmatched-destination-objects"] if tree else ["cp"]
            cmd = ["gcloud", *acct, "storage", *action, src, dst]
        elif backend == "rclone":
            cmd = ["rclone", "sync" if tree else "copyto", "--ignore-times", src, dst]
        elif backend == "rsync":
            cmd = ["rsync", "-azc"]
            if tree:
                cmd.extend(["--mkpath", "--delete"])
                src += "/"
                dst += "/"
            cmd.extend([src, dst])
        else:
            raise ValueError(f"Unsupported backup backend: {backend!r}")
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode:
            error = (proc.stderr or proc.stdout).strip()
            # Only an explicitly absent manifest means a first backup. Never
            # replace an unknown generation on a permissions or transport error.
            if reading and (
                (backend == "rsync" and proc.returncode == 23 and ("manifest.json" in error or "/latest\"" in error)
                 and "No such file or directory" in error)
                or (backend == "rclone" and proc.returncode in {3, 4}
                    and any(msg in error.lower() for msg in ("object not found", "directory not found", "file not found")))
                or (backend == "gcs" and any(msg in error.lower() for msg in ("matched no objects", "no urls matched")))
            ):
                Path(dst).unlink(missing_ok=True)
                return
            raise RuntimeError(f"{backend} sync failed: {error[:400]}")
        if reading and not Path(dst).is_file():
            raise RuntimeError("Backup manifest download did not produce a file.")

    previous_path = staging.parent / "previous.json"
    if backend == "local":
        previous_path = Path(latest) / "manifest.json"
    else:
        transfer(f"{latest}/manifest.json", str(previous_path), reading=True)
    existing = json.loads(previous_path.read_text()) if previous_path.is_file() else {"apps": {}}
    if not isinstance(existing, dict) or not isinstance(existing.get("apps"), dict):
        raise ValueError("Invalid previous backup manifest.")
    manifest_path = staging / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    merged = existing["apps"]
    siblings = {key: entry for key, entry in merged.items() if key not in manifest["apps"]}
    for key, entry in manifest["apps"].items():
        alternate = backend != "local" and key in merged and not merged[key].get("alternate")
        if alternate:
            entry["alternate"] = True
        src = staging / "apps" / key
        if backend != "local" and src.is_dir():
            dest = _slot(Path("."), alternate) / "apps" / key
            transfer(str(src), f"{latest}/{dest}", tree=True)
        merged[key] = entry
    alternate = backend != "local" and previous_path.exists() and not existing.get("alternate_overlay")
    if alternate:
        manifest["alternate_overlay"] = True
    dest = _slot(Path("."), alternate) / "toolbox-git-overlay"
    if backend != "local":
        transfer(str(staging / "toolbox-git-overlay"), f"{latest}/{dest}", tree=True)
        suite_prefs_src = staging / "suite-prefs"
        if suite_prefs_src.is_dir():
            sp_dest = _slot(Path("."), alternate) / "suite-prefs"
            transfer(str(suite_prefs_src), f"{latest}/{sp_dest}", tree=True)
    manifest["apps"] = merged
    manifest["content_digest"] = _content_digest(
        merged, manifest["toolbox_overlay"], manifest.get("suite_prefs")
    )
    _atomic_write_json_0600(manifest_path, manifest)
    if backend == "local":
        _swap_dir_atomically(staging, Path(latest), preserve_apps=siblings)
    else:
        transfer(str(manifest_path), f"{latest}/manifest.json")
    return {"backend": backend, "destination": latest, "manifest": manifest}


def _sync_to_backend(
    src_path: Path,
    *,
    backend: str,
    target: str,
    gcloud_account: str = "",
    is_archive: bool = False,
    subset_apps: Sequence[str] | None = None,
) -> dict[str, Any]:
    backend_norm = backend.strip().lower()
    if not target.strip():
        raise ValueError("Backup target is required.")

    if subset_apps is not None and not is_archive:
        return _publish_subset(src_path, backend_norm, target, gcloud_account)

    if backend_norm == "local":
        dst = Path(target).expanduser().resolve()
        dst.mkdir(parents=True, exist_ok=True)
        if is_archive:
            final = dst / src_path.name
            shutil.copy2(src_path, final)
            os.chmod(final, 0o600)
            return {"backend": "local", "destination": str(final)}
        latest = dst / "latest"
        _swap_dir_atomically(src_path, latest)
        return {"backend": "local", "destination": str(latest)}

    if backend_norm == "gcs":
        if shutil.which("gcloud") is None:
            raise RuntimeError("gcloud CLI not found in PATH.")
        acct_args = [f"--account={gcloud_account.strip()}"] if gcloud_account.strip() else []
        bucket_base = target.rstrip("/")
        if is_archive:
            dest_uri = f"{bucket_base}/snapshots/{src_path.name}"
            cmd = ["gcloud", *acct_args, "storage", "cp", str(src_path), dest_uri]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError(f"GCS sync failed: {(proc.stderr or proc.stdout).strip()[:400]}")
            return {"backend": "gcs", "destination": dest_uri}
        dest_uri = f"{bucket_base}/latest"
        cmd = [
            "gcloud",
            *acct_args,
            "storage",
            "rsync",
            "-r",
            "--checksums-only",
            "--delete-unmatched-destination-objects",
            str(src_path),
            dest_uri,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"GCS sync failed: {(proc.stderr or proc.stdout).strip()[:400]}")
        return {"backend": "gcs", "destination": dest_uri}

    if backend_norm == "rsync":
        if shutil.which("rsync") is None:
            raise RuntimeError("rsync not found in PATH.")
        if is_archive:
            cmd = ["rsync", "-az", str(src_path), target.rstrip("/") + "/"]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError(f"rsync failed: {(proc.stderr or proc.stdout).strip()[:400]}")
            return {"backend": "rsync", "destination": target}
        cmd = ["rsync", "-azc", "--delete", str(src_path) + "/", target.rstrip("/") + "/latest/"]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"rsync failed: {(proc.stderr or proc.stdout).strip()[:400]}")
        return {"backend": "rsync", "destination": target}

    if backend_norm == "rclone":
        if shutil.which("rclone") is None:
            raise RuntimeError("rclone not found in PATH.")
        rclone_base = target.strip().removeprefix("rclone://").rstrip("/")
        if is_archive:
            dest_uri = f"{rclone_base}/snapshots"
            cmd = ["rclone", "copy", str(src_path), dest_uri]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError(f"rclone failed: {(proc.stderr or proc.stdout).strip()[:400]}")
            return {"backend": "rclone", "destination": dest_uri}
        dest_uri = f"{rclone_base}/latest"
        cmd = ["rclone", "sync", "--checksum", str(src_path), dest_uri]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"rclone failed: {(proc.stderr or proc.stdout).strip()[:400]}")
        return {"backend": "rclone", "destination": dest_uri}

    raise ValueError(f"Unsupported backup backend: {backend!r} (choose gcs, rsync, rclone, or local)")


def _backup_scope_key(apps: Sequence[str] | None) -> str:
    if apps is None:
        return "all"
    cleaned = sorted({str(a).strip().lower() for a in apps if str(a).strip()})
    return ",".join(cleaned) if cleaned else "all"


def _destination_fingerprint(backend: str, target: str, encrypt: str) -> str:
    norm_backend = (backend or "local").strip().lower()
    raw_target = (target or "").strip()
    if norm_backend == "local" and raw_target:
        norm_target = str(Path(raw_target).expanduser().resolve())
    elif norm_backend == "rclone":
        norm_target = raw_target.removeprefix("rclone://").rstrip("/")
    else:
        norm_target = raw_target.rstrip("/")
    norm_encrypt = (encrypt or "none").strip().lower() or "none"
    return f"{norm_backend}|{norm_target}|{norm_encrypt}"


def _load_digests_by_destination(last_record_path: Path) -> dict[str, dict[str, str]]:
    if not last_record_path.is_file():
        return {}
    try:
        raw = json.loads(last_record_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}

    by_dest: dict[str, dict[str, str]] = {}
    raw_by_dest = raw.get("digests_by_destination")
    if isinstance(raw_by_dest, dict):
        for fp, scope_map in raw_by_dest.items():
            if not isinstance(fp, str) or not fp or not isinstance(scope_map, dict):
                continue
            cleaned_map: dict[str, str] = {}
            for sk, dg in scope_map.items():
                if isinstance(sk, str) and isinstance(dg, str) and sk and dg:
                    cleaned_map[sk] = dg
            if cleaned_map:
                by_dest[fp] = cleaned_map

    # Backward compatibility with pre-destination-aware last-backup.json records
    legacy_digests: dict[str, str] = {}
    raw_map = raw.get("digests_by_scope")
    if isinstance(raw_map, dict):
        for k, v in raw_map.items():
            if isinstance(k, str) and isinstance(v, str) and k and v:
                legacy_digests[k] = v
    legacy_digest = str(raw.get("content_digest") or "").strip()
    if legacy_digest:
        legacy_scope = str(raw.get("scope") or "all").strip() or "all"
        legacy_digests.setdefault(legacy_scope, legacy_digest)

    if legacy_digests:
        raw_backend = str(raw.get("backend") or "local").strip().lower()
        raw_target = str(raw.get("target") or "").strip()
        if not raw_target:
            raw_dest = str(raw.get("destination") or "").strip()
            if raw_backend == "local" and raw_dest:
                dest_p = Path(raw_dest)
                raw_target = str(dest_p.parent if dest_p.name == "latest" else dest_p)
            elif raw_dest.endswith("/latest"):
                raw_target = raw_dest[: -len("/latest")]
            else:
                raw_target = raw_dest
        raw_encrypt = str(raw.get("encrypt") or "none").strip().lower()
        legacy_fp = _destination_fingerprint(raw_backend, raw_target, raw_encrypt)
        bucket = by_dest.setdefault(legacy_fp, {})
        for k, v in legacy_digests.items():
            bucket.setdefault(k, v)

    return by_dest


def run_backup(
    root_dir: Path,
    *,
    backend: str | None = None,
    target: str | None = None,
    apps: Sequence[str] | None = None,
    if_changed: bool = False,
    encrypt: str | None = None,
    age_recipient: str | None = None,
    gcloud_account: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Run a complete WAL-safe Toolbox backup."""
    root = root_dir.resolve()
    cfg = load_backup_config(root)
    eff_backend = (backend or cfg.get("backend") or "local").strip().lower()
    eff_target = (target or cfg.get("target") or "").strip()
    eff_encrypt = (encrypt or cfg.get("encrypt") or "none").strip().lower() or "none"
    eff_recipient = (age_recipient or cfg.get("age_recipient") or "").strip()
    eff_acct = (gcloud_account if gcloud_account is not None else str(cfg.get("gcloud_account") or "")).strip()

    if not eff_target and not dry_run:
        raise ValueError(
            "No backup target configured. Pass --target or configure .setup/backup.json."
        )

    scope_key = _backup_scope_key(apps)
    dest_fp = _destination_fingerprint(eff_backend, eff_target, eff_encrypt)
    last_record_path = root / ".setup" / "last-backup.json"

    with _backup_lock(root), tempfile.TemporaryDirectory(prefix="toolbox-backup-") as tmp:
        digests_by_destination = _load_digests_by_destination(last_record_path)
        digests_by_scope = dict(digests_by_destination.get(dest_fp, {}))
        prev_digest = digests_by_scope.get(scope_key, "")

        tmp_path = Path(tmp)
        staging = tmp_path / "staging"
        manifest = stage_backup(root, staging, apps=apps)

        if if_changed and prev_digest and manifest["content_digest"] == prev_digest:
            return {
                "ok": True,
                "status": "unchanged",
                "scope": scope_key,
                "message": "No database, file, or repo changes since last backup; skipped upload.",
                "content_digest": manifest["content_digest"],
                "apps": sorted(manifest["apps"].keys()),
            }

        subset_apps = list(manifest["apps"].keys()) if apps is not None else None
        sync_info: dict[str, Any] = {"backend": eff_backend, "destination": eff_target, "dry_run": dry_run}
        if not dry_run:
            if eff_encrypt == "age":
                if not eff_recipient:
                    raise ValueError("age_recipient public key is required when encrypt='age'.")
                archive_path = _encrypt_staging_age(staging, eff_recipient, tmp_path / "enc")
                sync_info = _sync_to_backend(
                    archive_path,
                    backend=eff_backend,
                    target=eff_target,
                    gcloud_account=eff_acct,
                    is_archive=True,
                )
            elif eff_encrypt in {"none", ""}:
                sync_info = _sync_to_backend(
                    staging,
                    backend=eff_backend,
                    target=eff_target,
                    gcloud_account=eff_acct,
                    is_archive=False,
                    subset_apps=subset_apps,
                )
            else:
                raise ValueError(f"Unsupported encrypt mode: {eff_encrypt!r} (use 'none' or 'age')")

        if eff_encrypt == "none" and not dry_run:
            published = sync_info.get("manifest", manifest)
            entries = published["apps"]
            pub_suite_prefs = published.get("suite_prefs")
            for scope in list(digests_by_scope):
                keys = entries if scope == "all" else scope.split(",")
                if all(key in entries for key in keys):
                    digests_by_scope[scope] = _content_digest(
                        {key: entries[key] for key in keys},
                        published["toolbox_overlay"],
                        pub_suite_prefs,
                    )
                else:
                    del digests_by_scope[scope]
        digests_by_scope[scope_key] = manifest["content_digest"]
        digests_by_destination[dest_fp] = digests_by_scope
        record: dict[str, Any] = {
            "ok": True,
            "status": "ok",
            "scope": scope_key,
            "timestamp": manifest["timestamp"],
            "content_digest": manifest["content_digest"],
            "digests_by_scope": digests_by_scope,
            "digests_by_destination": digests_by_destination,
            "backend": eff_backend,
            "target": eff_target,
            "destination": sync_info.get("destination", eff_target),
            "destination_key": dest_fp,
            "encrypt": eff_encrypt,
            "dry_run": dry_run,
            "apps": {
                k: {
                    "db_bytes": (v["db"] or {}).get("bytes", 0),
                    "file_count": len(v["files"]),
                    "integrity": (v["db"] or {}).get("integrity", "none"),
                }
                for k, v in manifest["apps"].items()
            },
            "local_apps": sorted(
                ((manifest.get("toolbox_overlay") or {}).get("local_apps") or {}).keys()
            ),
        }
        if manifest.get("suite_prefs"):
            sp = manifest["suite_prefs"]
            record["suite_prefs"] = {
                "db_bytes": sp.get("bytes", 0),
                "integrity": sp.get("integrity", "none"),
            }
        if not dry_run:
            _atomic_write_json_0600(last_record_path, record)
        return record


def get_backup_status(root_dir: Path) -> dict[str, Any]:
    root = root_dir.resolve()
    cfg = load_backup_config(root)
    last_path = root / ".setup" / "last-backup.json"
    last = None
    if last_path.is_file():
        with contextlib.suppress(OSError, ValueError):
            last = json.loads(last_path.read_text(encoding="utf-8"))
    return {
        "ok": True,
        "status": "ok",
        "configured": bool(cfg.get("target")),
        "config": {k: v for k, v in cfg.items() if "SECRET" not in k.upper() and "KEY" not in k.upper()},
        "last_backup": last,
    }


def _verify_overlay(overlay: Path, meta: dict[str, Any]) -> None:
    """Verify the complete installable tree, including files discovered by glob."""
    if overlay.is_symlink() or overlay.parent.is_symlink():
        raise ValueError("Unsafe overlay path")
    expected: dict[str, str] = {}
    for name in ("answers.json", "backup.json", "deploy.json", "catalog.local.json"):
        if name in meta:
            expected[name] = meta[name]
    for field, name in (
        ("apps_local_gitignore", "apps-local.gitignore"),
        ("uncommitted_patch_sha256", "local-uncommitted.patch"),
        ("unpushed_bundle_sha256", "unpushed-commits.bundle"),
    ):
        if field in meta:
            expected[name] = meta[field]
    for field, folder in (("ops_generated", "ops-generated"), ("allowlists", "local-allowlists")):
        for rel, digest in meta.get(field, {}).items():
            if not _is_safe_rel_subpath(rel):
                raise ValueError(f"Unsafe overlay path: {rel!r}")
            expected[f"{folder}/{rel}"] = digest
    for key, info in meta.get("local_apps", {}).items():
        if not _is_safe_rel_subpath(key) or "/" in key or not _is_safe_rel_subpath(info.get("path", "")):
            raise ValueError(f"Unsafe local_apps path for {key!r}")
        for rel, digest in info["files"].items():
            if not _is_safe_rel_subpath(rel):
                raise ValueError(f"Unsafe local_apps file path for {key!r}: {rel!r}")
            expected[f"local-apps/{key}/{rel}"] = digest
    for file in overlay.rglob("*"):
        if file.is_symlink():
            raise ValueError("Unexpected symlink in backup overlay")
        if file.is_dir():
            continue
        rel = file.relative_to(overlay).as_posix()
        if rel == "overlay-meta.json":
            continue
        if rel not in expected:
            raise ValueError(f"Unexpected backup overlay file: {rel}")
        if _sha256_file(file) != expected.pop(rel):
            label = rel.replace("local-apps/", "local app ", 1)
            raise ValueError(f"SHA-256 mismatch for {label}")
    if expected:
        raise ValueError(f"Missing backup overlay file: {next(iter(expected))}")
    metadata = overlay / "overlay-meta.json"
    if not metadata.is_file() or json.loads(metadata.read_text()) != meta:
        raise ValueError("Backup overlay metadata differs from manifest")


def _verify_staged_manifest(source_dir: Path, target_apps: Sequence[str] | None = None) -> dict[str, Any]:
    manifest_path = source_dir / "manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Backup manifest.json not found in {source_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    apps_section = manifest.get("apps") or {}
    keys = list(target_apps) if target_apps else list(apps_section.keys())

    verified: dict[str, Any] = {}
    for key in keys:
        if key not in apps_section:
            raise KeyError(f"App {key!r} is not present in backup manifest.")
        if not _is_safe_rel_subpath(str(key)) or "/" in str(key):
            raise ValueError(f"Unsafe app key in backup manifest: {key!r}")
        entry = apps_section[key]
        app_root = _slot(source_dir, entry.get("alternate", False)) / "apps" / key
        app_stage_root = app_root.resolve()
        if app_root.is_symlink() or not app_stage_root.is_relative_to(source_dir.resolve()):
            raise ValueError(f"Unsafe app root in backup for {key!r}")
        db_meta = entry.get("db")
        if db_meta:
            db_filename = str(db_meta.get("filename") or "")
            if not _is_safe_rel_subpath(db_filename) or "/" in db_filename:
                raise ValueError(f"Unsafe DB filename in backup manifest for {key!r}: {db_filename!r}")
            db_file = app_root / db_filename
            if db_file.is_symlink() or not db_file.resolve().is_relative_to(app_stage_root):
                raise ValueError(f"Refusing symlink or escaped DB path in backup for {key!r}: {db_filename!r}")
            if not db_file.is_file():
                raise FileNotFoundError(f"Missing DB in backup: {db_file}")
            actual_sha = _sha256_file(db_file)
            if actual_sha != db_meta["sha256"]:
                raise ValueError(f"SHA-256 mismatch for {key}/{db_filename}")
            with contextlib.closing(sqlite3.connect(db_file)) as conn:
                res = conn.execute("PRAGMA integrity_check").fetchone()[0]
                if str(res).lower() != "ok":
                    raise ValueError(f"SQLite integrity check failed for {key}: {res}")
        files_root = (app_root / "files").resolve()
        for rel, fmeta in (entry.get("files") or {}).items():
            rel_str = str(rel)
            if not _is_safe_rel_subpath(rel_str) or not rel_str.startswith("data/"):
                raise ValueError(f"Unsafe file path in backup manifest for {key!r}: {rel_str!r}")
            fpath = app_root / "files" / rel_str
            if fpath.is_symlink() or not fpath.resolve().is_relative_to(files_root):
                raise ValueError(f"Refusing symlink or escaped file path in backup for {key!r}: {rel_str!r}")
            if not fpath.is_file():
                raise FileNotFoundError(f"Missing file in backup: {fpath}")
            if _sha256_file(fpath) != fmeta["sha256"]:
                raise ValueError(f"SHA-256 mismatch for {key}/{rel_str}")
        verified[key] = {"db_verified": bool(db_meta), "files_verified": len(entry.get("files") or {})}

    overlay_parent = _slot(source_dir, manifest.get("alternate_overlay", False))
    overlay = overlay_parent / "toolbox-git-overlay"
    if "toolbox_overlay" in manifest or overlay.exists():
        _verify_overlay(overlay, manifest.get("toolbox_overlay", {}))

    suite_prefs_verified = False
    sp_meta = manifest.get("suite_prefs")
    if sp_meta is not None:
        if not isinstance(sp_meta, dict):
            raise ValueError("Invalid suite_prefs metadata in backup manifest.")
        sp_filename = str(sp_meta.get("filename") or "")
        if not _is_safe_rel_subpath(sp_filename) or "/" in sp_filename:
            raise ValueError(f"Unsafe suite_prefs filename in backup manifest: {sp_filename!r}")
        sp_dir = overlay_parent / "suite-prefs"
        if sp_dir.is_symlink() or not sp_dir.resolve().is_relative_to(source_dir.resolve()):
            raise ValueError("Unsafe suite-prefs root in backup.")
        sp_file = sp_dir / sp_filename
        if sp_file.is_symlink() or not sp_file.resolve().is_relative_to(sp_dir.resolve()):
            raise ValueError(
                f"Refusing symlink or escaped suite_prefs path in backup: {sp_filename!r}"
            )
        if not sp_file.is_file():
            raise FileNotFoundError(f"Missing suite_prefs DB in backup: {sp_file}")
        if _sha256_file(sp_file) != sp_meta.get("sha256"):
            raise ValueError(f"SHA-256 mismatch for suite_prefs/{sp_filename}")
        with contextlib.closing(sqlite3.connect(sp_file)) as conn:
            res = conn.execute("PRAGMA integrity_check").fetchone()[0]
            if str(res).lower() != "ok":
                raise ValueError(f"SQLite integrity check failed for suite_prefs: {res}")
        suite_prefs_verified = True

    return {
        "manifest": manifest,
        "verified_apps": verified,
        "verified_suite_prefs": suite_prefs_verified,
    }


def _detect_restore_backend(source: str, root: Path, explicit_backend: str | None) -> str:
    if explicit_backend and explicit_backend.strip():
        norm = explicit_backend.strip().lower()
        if norm not in {"local", "gcs", "rsync", "rclone"}:
            raise ValueError(f"Unsupported restore backend: {explicit_backend!r} (choose gcs, rsync, rclone, or local)")
        return norm

    s = source.strip()
    if s.startswith("gs://"):
        return "gcs"
    if s.startswith("rsync://"):
        return "rsync"
    if s.startswith("rclone://"):
        return "rclone"

    local_cand = Path(s).expanduser()
    if local_cand.exists():
        return "local"

    if _REMOTE_COLON_RE.match(s):
        prefix, rest = s.split(":", 1)
        cfg = load_backup_config(root)
        cfg_backend = str(cfg.get("backend") or "").strip().lower()
        cfg_target = str(cfg.get("target") or "").strip()
        if cfg_backend in {"rsync", "rclone"} and cfg_target and s.startswith(cfg_target.split(":", 1)[0] + ":"):
            return cfg_backend
        if "@" in prefix:
            return "rsync"
        if rest.startswith("/") and "." in prefix:
            return "rsync"
        return "rclone"

    return "local"


def _fetch_restore_source(
    source: str,
    *,
    backend: str,
    tmp_path: Path,
    work_dir: Path,
    gcloud_account: str = "",
) -> Path:
    if backend == "gcs":
        if shutil.which("gcloud") is None:
            raise RuntimeError("gcloud CLI required to restore from gs://")
        acct_args = [f"--account={gcloud_account.strip()}"] if gcloud_account.strip() else []
        src_uri = source.rstrip("/")
        if not src_uri.endswith(".age") and not src_uri.endswith("/latest"):
            src_uri = src_uri + "/latest"
        if src_uri.endswith(".age"):
            local_age = tmp_path / Path(src_uri).name
            cmd = ["gcloud", *acct_args, "storage", "cp", src_uri, str(local_age)]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError(f"GCS download failed: {(proc.stderr or proc.stdout).strip()}")
            return local_age
        cmd = ["gcloud", *acct_args, "storage", "rsync", "-r", src_uri, str(work_dir)]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"GCS rsync download failed: {(proc.stderr or proc.stdout).strip()}")
        return work_dir

    if backend == "rsync":
        if shutil.which("rsync") is None:
            raise RuntimeError("rsync not found in PATH.")
        src_uri = source.rstrip("/")
        if src_uri.endswith(".age"):
            local_age = tmp_path / Path(src_uri.split(":", 1)[-1]).name
            cmd = ["rsync", "-az", src_uri, str(local_age)]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError(f"rsync download failed: {(proc.stderr or proc.stdout).strip()}")
            return local_age
        if not src_uri.endswith("/latest"):
            src_uri = src_uri + "/latest"
        cmd = ["rsync", "-az", src_uri + "/", str(work_dir) + "/"]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"rsync download failed: {(proc.stderr or proc.stdout).strip()}")
        return work_dir

    if backend == "rclone":
        if shutil.which("rclone") is None:
            raise RuntimeError("rclone not found in PATH.")
        src_uri = source.strip().removeprefix("rclone://").rstrip("/")
        if src_uri.endswith(".age"):
            local_age = tmp_path / Path(src_uri.split(":", 1)[-1]).name
            cmd = ["rclone", "copyto", src_uri, str(local_age)]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                raise RuntimeError(f"rclone download failed: {(proc.stderr or proc.stdout).strip()}")
            return local_age
        if not src_uri.endswith("/latest"):
            src_uri = src_uri + "/latest"
        cmd = ["rclone", "copy", src_uri, str(work_dir)]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"rclone download failed: {(proc.stderr or proc.stdout).strip()}")
        return work_dir

    src_path = Path(source).expanduser().resolve()
    if src_path.is_dir() and (src_path / "latest" / "manifest.json").is_file():
        src_path = src_path / "latest"
    return src_path


def _detect_active_systemd_scope(svc: str) -> str | None:
    """Return 'user' if active under systemd --user, 'system' if active under system systemd, else None."""
    if not shutil.which("systemctl"):
        return None
    user_chk = subprocess.run(["systemctl", "--user", "is-active", svc], capture_output=True, check=False)
    if user_chk.returncode == 0:
        return "user"
    sys_chk = subprocess.run(["systemctl", "is-active", svc], capture_output=True, check=False)
    if sys_chk.returncode == 0:
        return "system"
    return None


def _load_overlay_meta_quiet(overlay_dir: Path) -> dict[str, Any]:
    meta_path = overlay_dir / "overlay-meta.json"
    if not meta_path.is_file():
        return {}
    try:
        parsed = json.loads(meta_path.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else {}
    except (OSError, ValueError):
        return {}


def _inspect_overlay_contents(backup_root: Path) -> dict[str, Any]:
    overlay_dir = backup_root / "toolbox-git-overlay"
    if not overlay_dir.is_dir():
        return {
            "present": False,
            "answers_json": False,
            "backup_json": False,
            "deploy_json": False,
            "catalog_local_json": False,
            "allowlists": [],
            "local_apps": {},
        }
    al_dir = overlay_dir / "local-allowlists"
    allowlists = (
        sorted(p.name for p in al_dir.glob("*.json") if p.is_file() and not p.name.startswith("."))
        if al_dir.is_dir()
        else []
    )
    meta = _load_overlay_meta_quiet(overlay_dir)
    maybe_local_apps = meta.get("local_apps")
    raw_local_apps: dict[str, Any] = maybe_local_apps if isinstance(maybe_local_apps, dict) else {}
    local_apps_summary: dict[str, dict[str, Any]] = {}
    for key, info in raw_local_apps.items():
        if isinstance(info, dict):
            maybe_files = info.get("files")
            files_map: dict[str, Any] = maybe_files if isinstance(maybe_files, dict) else {}
            local_apps_summary[str(key)] = {
                "path": str(info.get("path") or ""),
                "file_count": len(files_map),
            }
    return {
        "present": True,
        "answers_json": (overlay_dir / "answers.json").is_file(),
        "backup_json": (overlay_dir / "backup.json").is_file(),
        "deploy_json": (overlay_dir / "deploy.json").is_file(),
        "catalog_local_json": (overlay_dir / "catalog.local.json").is_file(),
        "allowlists": allowlists,
        "local_apps": local_apps_summary,
    }


def _restore_toolbox_overlay(
    root: Path,
    backup_root: Path,
    *,
    ts_slug: str,
    catalog: Catalog,
    target_apps: Sequence[str] | None = None,
) -> dict[str, Any]:
    overlay_dir = backup_root / "toolbox-git-overlay"
    result: dict[str, Any] = {
        "present": overlay_dir.is_dir(),
        "answers_json": False,
        "backup_json": False,
        "deploy_json": False,
        "catalog_local_json": False,
        "allowlists": [],
        "allowlist_dir": "",
        "local_apps": {},
    }
    if not overlay_dir.is_dir():
        return result

    setup_dir = root / ".setup"
    for fname, key in (
        ("answers.json", "answers_json"),
        ("backup.json", "backup_json"),
        ("deploy.json", "deploy_json"),
    ):
        src = overlay_dir / fname
        if src.is_file():
            setup_dir.mkdir(parents=True, exist_ok=True)
            dst = setup_dir / fname
            if dst.is_file():
                shutil.copy2(dst, dst.with_name(f"{dst.name}.pre-restore-{ts_slug}"))
            shutil.copy2(src, dst)
            os.chmod(dst, 0o600)
            result[key] = True

    src_cat_local = overlay_dir / "catalog.local.json"
    if src_cat_local.is_file():
        dst_cat_local = root / "catalog.local.json"
        if dst_cat_local.is_file():
            shutil.copy2(dst_cat_local, dst_cat_local.with_name(f"{dst_cat_local.name}.pre-restore-{ts_slug}"))
        shutil.copy2(src_cat_local, dst_cat_local)
        result["catalog_local_json"] = True

    effective_catalog = catalog
    if result["catalog_local_json"]:
        with contextlib.suppress(OSError, ValueError, TypeError):
            effective_catalog = load_catalog(root)

    meta = _load_overlay_meta_quiet(overlay_dir)
    src_al_dir = overlay_dir / "local-allowlists"
    target_al_dir = resolve_allowlist_dir(root, effective_catalog)
    if src_al_dir.is_dir() and (
        meta.get("allowlists_managed_by") == "wake_portal"
        or Path(str(meta.get("allowlist_dir") or "")).is_relative_to("/var/lib/wake-hub")
        or is_portal_allowlist_dir(target_al_dir)
        or str(_load_answers_quiet(root).get("wake_mode") or "").strip().lower() == "gce"
    ):
        # Only the Wake Portal can issue these policies. Replacing the local
        # copy while retaining the current ETag would bypass future syncs.
        result["allowlists_skipped"] = "managed_by_wake_portal"
    elif src_al_dir.is_dir():
        target_al_dir.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            os.chmod(target_al_dir, 0o700)
        restored_al: list[str] = []
        for jf in sorted(src_al_dir.glob("*.json")):
            if jf.name.startswith(".") or not jf.is_file():
                continue
            dst_jf = target_al_dir / jf.name
            shutil.copy2(jf, dst_jf)
            os.chmod(dst_jf, 0o600)
            restored_al.append(jf.name)
        result["allowlists"] = restored_al
        result["allowlist_dir"] = str(target_al_dir)

    src_apps_local_gi = overlay_dir / "apps-local.gitignore"
    if src_apps_local_gi.is_file():
        dst_gi = root / "apps-local" / ".gitignore"
        dst_gi.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_apps_local_gi, dst_gi)

    raw_local_apps = meta.get("local_apps") if isinstance(meta.get("local_apps"), dict) else {}
    if raw_local_apps:
        target_set = {str(a).strip().lower() for a in target_apps} if target_apps else None
        restored_local_apps: dict[str, dict[str, Any]] = {}
        for key, info in raw_local_apps.items():
            norm_key = str(key).strip().lower()
            if target_set is not None and norm_key not in target_set:
                continue
            if not isinstance(info, dict):
                continue
            rel_app_path = str(info.get("path") or "")
            if not _is_safe_rel_subpath(rel_app_path):
                raise ValueError(f"Refusing unsafe local app restore path for {key!r}: {rel_app_path!r}")
            dst_app_dir = (root / rel_app_path).resolve()
            if dst_app_dir == root or not dst_app_dir.is_relative_to(root):
                raise ValueError(f"Refusing local app restore outside repo root for {key!r}: {rel_app_path!r}")
            files_map = info.get("files") if isinstance(info.get("files"), dict) else {}
            src_app_root = overlay_dir / "local-apps" / str(key)
            restored_count = 0
            for rel in sorted(files_map.keys()):
                rel_str = str(rel)
                rel_path = Path(rel_str)
                if not _is_safe_rel_subpath(rel_str) or not _is_safe_local_source_file(rel_path):
                    continue
                src_f = src_app_root / rel_path
                if not src_f.is_file():
                    continue
                dst_f = dst_app_dir / rel_path
                dst_f.parent.mkdir(parents=True, exist_ok=True)
                if not dst_f.parent.resolve().is_relative_to(dst_app_dir):
                    raise ValueError(f"Refusing symlink-escaped local app restore file: {key}/{rel_str}")
                shutil.copy2(src_f, dst_f)
                restored_count += 1
            restored_local_apps[str(key)] = {
                "path": rel_app_path,
                "files_restored": restored_count,
            }
        result["local_apps"] = restored_local_apps

    return result


def _recover_services(
    root: Path, catalog: Catalog, stopped: dict[str, tuple[str, str]]
) -> dict[str, dict[str, Any]]:
    """Recover every stopped app, including when a previous start or health probe failed."""
    outcomes: dict[str, dict[str, Any]] = {}
    for key, (scope, svc) in reversed(stopped.items()):
        result: dict[str, Any] = {"ok": False, "scope": scope, "started": False, "healthy": False}
        outcomes[key] = result
        try:
            if scope == "local":
                spec = catalog.get(key)
                started = _start_local_app(root, spec, parse_env_file(spec.env_path(root)))
                if not started.get("ok"):
                    result["detail"] = started.get("detail") or "Failed to start local app."
                    continue
            else:
                ctl = ["systemctl", "--user"] if scope == "user" else ["sudo", "-n", "systemctl"]
                rc, out, err = _run_cmd([*ctl, "start", svc])
                if rc:
                    result["detail"] = err or out or f"Failed to start {svc}."
                    continue
            result["started"] = True
            spec = catalog.get(key)
            ports = resolve_effective_all_ports(spec, parse_env_file(spec.env_path(root)))
            healthy, checks, _ = _poll_ports_healthy(ports, health_prober=probe_local_healthz)
            result.update(ok=healthy, healthy=healthy, ports=checks)
            if not healthy:
                result["detail"] = f"Health check failed on port(s) {ports} after restore."
        except (OSError, KeyError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            result["detail"] = str(exc)
    return outcomes


def run_restore(
    root_dir: Path,
    *,
    source: str,
    apps: Sequence[str] | None = None,
    dry_run: bool = False,
    age_identity: str | None = None,
    gcloud_account: str = "",
    manage_systemd: bool = True,
    backend: str | None = None,
    restore_overlay: bool = False,
) -> dict[str, Any]:
    """Verify checksums & SQLite integrity of a backup and optionally restore selected app(s)."""
    root = root_dir.resolve()
    cat = load_catalog(root)
    eff_backend = _detect_restore_backend(source, root, backend)

    with tempfile.TemporaryDirectory(prefix="toolbox-restore-") as tmp:
        tmp_path = Path(tmp)
        work_dir = tmp_path / "source"
        work_dir.mkdir(parents=True, exist_ok=True)

        src_path = _fetch_restore_source(
            source,
            backend=eff_backend,
            tmp_path=tmp_path,
            work_dir=work_dir,
            gcloud_account=gcloud_account,
        )

        if src_path.is_file() and src_path.name.endswith(".age"):
            if not age_identity:
                raise ValueError("--age-identity is required to decrypt .age backup archives.")
            if shutil.which("age") is None:
                raise RuntimeError("age CLI required to decrypt .age archive.")
            tar_out = tmp_path / "decrypted.tar.gz"
            proc = subprocess.run(
                ["age", "-d", "-i", str(Path(age_identity).expanduser()), "-o", str(tar_out), str(src_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"age decryption failed: {proc.stderr.strip()}")
            with tarfile.open(tar_out, "r:gz") as tf:
                tf.extractall(work_dir, filter="data")
            inner = work_dir / "toolbox-backup"
            backup_root = inner if inner.is_dir() else work_dir
        else:
            backup_root = src_path

        with _backup_lock(root):
            checked = _verify_staged_manifest(backup_root, apps)
            overlay_parent = _slot(backup_root, checked["manifest"].get("alternate_overlay", False))
            sp_meta = checked["manifest"].get("suite_prefs")
            should_restore_suite_prefs = bool(sp_meta) and (apps is None or restore_overlay)
            if dry_run:
                dry_result: dict[str, Any] = {
                    "ok": True,
                    "status": "verified_dry_run",
                    "backend": eff_backend,
                    "timestamp": checked["manifest"].get("timestamp"),
                    "verified_apps": checked["verified_apps"],
                    "verified_suite_prefs": checked["verified_suite_prefs"],
                }
                if restore_overlay:
                    dry_result["overlay_available"] = _inspect_overlay_contents(overlay_parent)
                return dry_result

            # Pre-flight: detect and stop all active systemd services BEFORE touching any DB files.
            backup_local_apps_raw: dict[str, Any] = {}
            bkp_cat_local = overlay_parent / "toolbox-git-overlay" / "catalog.local.json"
            if bkp_cat_local.is_file():
                with contextlib.suppress(OSError, ValueError):
                    parsed_bkp_cat = json.loads(bkp_cat_local.read_text(encoding="utf-8"))
                    if isinstance(parsed_bkp_cat, dict) and isinstance(parsed_bkp_cat.get("apps"), dict):
                        backup_local_apps_raw = parsed_bkp_cat["apps"]

            for key in checked["verified_apps"]:
                if key not in cat.apps and not (restore_overlay and key in backup_local_apps_raw):
                    hint = (
                        " Pass --restore-overlay to restore catalog.local.json and local app source first."
                        if key in backup_local_apps_raw
                        else ""
                    )
                    raise KeyError(
                        f"Unknown Toolbox app key during restore: {key!r}.{hint}"
                    )

            service_check_keys: list[str] = list(checked["verified_apps"].keys())
            if should_restore_suite_prefs:
                for cfg_key in discover_configured_apps(root, cat):
                    if cfg_key not in service_check_keys:
                        service_check_keys.append(cfg_key)

            active_user_svcs: list[str] = []
            active_system_svcs: list[str] = []
            active_local_apps: list[str] = []
            service_keys: dict[str, str] = {}
            if manage_systemd:
                has_systemctl = bool(shutil.which("systemctl"))
                for key in service_check_keys:
                    scope: str | None = None
                    if has_systemctl:
                        if key in cat.apps:
                            svc_name = cat.get(key).service_name
                        else:
                            svc_name = str((backup_local_apps_raw.get(key) or {}).get("service_name") or "").strip()
                        if svc_name:
                            svc = f"{svc_name}.service"
                            service_keys[svc] = key
                            scope = _detect_active_systemd_scope(svc)
                            if scope == "user":
                                active_user_svcs.append(svc)
                            elif scope == "system":
                                active_system_svcs.append(svc)
                    if scope is None and key in cat.apps and _read_live_pid(_pid_file(root, key)) is not None:
                        active_local_apps.append(key)

            stopped: dict[str, tuple[str, str]] = {}
            app_flags = "".join(f" --app {shlex.quote(a)}" for a in (apps or ()))
            overlay_flag = " --restore-overlay" if restore_overlay else ""
            restore_cmd = f"./setup.sh restore --from {shlex.quote(source)}{app_flags}{overlay_flag}"

            for svc in active_system_svcs:
                proc = subprocess.run(
                    ["sudo", "-n", "systemctl", "stop", svc],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if proc.returncode != 0:
                    stop_cmd = "sudo systemctl stop " + " ".join(active_system_svcs)
                    start_cmd = "sudo systemctl start " + " ".join(active_system_svcs)
                    return {
                        "ok": False,
                        "status": "needs_action",
                        "action": "stop_system_services",
                        "service_recovery": _recover_services(root, cat, stopped),
                        "message": (
                            f"Cannot stop active system systemd service(s) ({', '.join(active_system_svcs)}) "
                            "non-interactively via `sudo -n`. Aborted restore before modifying any databases."
                        ),
                        "services": active_system_svcs,
                        "command": f"{stop_cmd} && {restore_cmd} && {start_cmd}",
                        "stop_command": stop_cmd,
                        "start_command": start_cmd,
                        "detail": (proc.stderr or proc.stdout).strip()[:300],
                    }
                stopped[service_keys[svc]] = ("system", svc)

            for svc in active_user_svcs:
                proc = subprocess.run(
                    ["systemctl", "--user", "stop", svc],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if proc.returncode != 0:
                    stop_cmd = "systemctl --user stop " + " ".join(active_user_svcs)
                    start_cmd = "systemctl --user start " + " ".join(active_user_svcs)
                    return {
                        "ok": False,
                        "status": "needs_action",
                        "action": "stop_user_services",
                        "service_recovery": _recover_services(root, cat, stopped),
                        "message": (
                            f"Failed stopping active user systemd service(s) ({', '.join(active_user_svcs)}). "
                            "Aborted restore before modifying any databases."
                        ),
                        "services": active_user_svcs,
                        "command": f"{stop_cmd} && {restore_cmd} && {start_cmd}",
                        "stop_command": stop_cmd,
                        "start_command": start_cmd,
                        "detail": (proc.stderr or proc.stdout).strip()[:300],
                    }
                stopped[service_keys[svc]] = ("user", svc)

            for key in active_local_apps:
                stop_res = _stop_local_app(root, cat.get(key))
                if not stop_res.get("ok"):
                    return {
                        "ok": False,
                        "status": "needs_action",
                        "action": "stop_local_apps",
                        "service_recovery": _recover_services(root, cat, stopped),
                        "message": (
                            f"Failed stopping running local app(s) ({key}). "
                            "Aborted restore before modifying any databases."
                        ),
                        "apps": active_local_apps,
                        "command": f"./setup.sh stop --app {shlex.quote(key)} && {restore_cmd} && ./setup.sh start --app {shlex.quote(key)}",
                        "detail": str(stop_res.get("detail") or ""),
                    }
                stopped[key] = ("local", "")

            restored: list[str] = []
            ts_slug = _utc_now_slug()
            overlay_restored: dict[str, Any] | None = None
            suite_prefs_restored: dict[str, Any] | None = None
            try:
                if restore_overlay:
                    overlay_restored = _restore_toolbox_overlay(
                        root,
                        overlay_parent,
                        ts_slug=ts_slug,
                        catalog=cat,
                        target_apps=apps,
                    )
                    if overlay_restored.get("catalog_local_json"):
                        cat = load_catalog(root)

                if should_restore_suite_prefs and isinstance(sp_meta, dict):
                    sp_filename = str(sp_meta.get("filename") or "")
                    if not _is_safe_rel_subpath(sp_filename) or "/" in sp_filename:
                        raise ValueError(
                            f"Unsafe suite_prefs filename in backup manifest: {sp_filename!r}"
                        )
                    sp_dir = overlay_parent / "suite-prefs"
                    src_sp_file = sp_dir / sp_filename
                    if src_sp_file.is_symlink() or not src_sp_file.resolve().is_relative_to(
                        sp_dir.resolve()
                    ):
                        raise ValueError("Refusing symlink or escaped suite_prefs path in backup")
                    live_sp = resolve_suite_prefs_db(root)
                    existed_parent = live_sp.parent.exists()
                    live_sp.parent.mkdir(parents=True, exist_ok=True)
                    if not existed_parent or live_sp.parent.name == "toolbox":
                        with contextlib.suppress(OSError):
                            os.chmod(live_sp.parent, 0o700)
                    pre_restore_sp: Path | None = None
                    if live_sp.is_file():
                        pre_restore_sp = live_sp.with_name(f"{live_sp.name}.pre-restore-{ts_slug}")
                        try:
                            _wal_safe_sqlite_snapshot(live_sp, pre_restore_sp)
                        except (sqlite3.Error, RuntimeError):
                            shutil.copy2(live_sp, pre_restore_sp)
                            os.chmod(pre_restore_sp, 0o600)
                    for suffix in ("-wal", "-shm", "-journal"):
                        live_sp.with_name(live_sp.name + suffix).unlink(missing_ok=True)
                    tmp_sp = live_sp.with_name(f".{live_sp.name}.restore-{ts_slug}.tmp")
                    try:
                        shutil.copy2(src_sp_file, tmp_sp)
                        os.chmod(tmp_sp, 0o600)
                        os.replace(tmp_sp, live_sp)
                    except Exception:
                        tmp_sp.unlink(missing_ok=True)
                        raise
                    suite_prefs_restored = {
                        "path": str(live_sp),
                        "bytes": live_sp.stat().st_size,
                        "pre_restore_backup": str(pre_restore_sp) if pre_restore_sp is not None else "",
                    }

                for key in checked["verified_apps"]:
                    spec = cat.get(key)
                    data_dir, live_db = spec.storage_paths(root)
                    entry = checked["manifest"]["apps"][key]
                    app_root = _slot(backup_root, entry.get("alternate", False)) / "apps" / key
                    db_meta = entry.get("db")
                    if db_meta:
                        db_filename = str(db_meta.get("filename") or "")
                        if not _is_safe_rel_subpath(db_filename) or "/" in db_filename:
                            raise ValueError(f"Unsafe DB filename in backup manifest for {key!r}: {db_filename!r}")
                        src_db_file = app_root / db_filename
                        if src_db_file.is_symlink() or not src_db_file.resolve().is_relative_to(
                            app_root.resolve()
                        ):
                            raise ValueError(f"Refusing symlink or escaped DB path in backup for {key!r}")
                        live_db.parent.mkdir(parents=True, exist_ok=True)
                        if live_db.is_file():
                            pre_restore_db = live_db.with_name(f"{live_db.name}.pre-restore-{ts_slug}")
                            try:
                                _wal_safe_sqlite_snapshot(live_db, pre_restore_db)
                            except (sqlite3.Error, RuntimeError):
                                shutil.copy2(live_db, pre_restore_db)
                                os.chmod(pre_restore_db, 0o600)
                        for suffix in ("-wal", "-shm", "-journal"):
                            wal_file = live_db.with_name(live_db.name + suffix)
                            wal_file.unlink(missing_ok=True)
                        tmp_restore = live_db.with_name(f".{live_db.name}.restore-{ts_slug}.tmp")
                        shutil.copy2(src_db_file, tmp_restore)
                        os.chmod(tmp_restore, 0o600)
                        os.replace(tmp_restore, live_db)

                    files_root = (app_root / "files").resolve()
                    for rel in (entry.get("files") or {}):
                        rel_str = str(rel)
                        if not _is_safe_rel_subpath(rel_str):
                            raise ValueError(f"Unsafe restore file path for {key!r}: {rel_str!r}")
                        src_f = app_root / "files" / rel_str
                        if src_f.is_symlink() or not src_f.resolve().is_relative_to(files_root):
                            raise ValueError(f"Refusing symlink or escaped backup file for {key!r}: {rel_str!r}")
                        dst_f = data_dir / Path(rel_str).relative_to("data")
                        if dst_f.resolve() in _sqlite_files(live_db):
                            continue  # Never reinstall raw database files from legacy uploads.
                        if dst_f.is_symlink():
                            raise ValueError(f"Refusing to overwrite symlink during restore: {key}/{rel_str}")
                        if not dst_f.parent.resolve().is_relative_to(data_dir):
                            raise ValueError(f"Refusing symlink-escaped restore target: {key}/{rel_str}")
                        dst_f.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src_f, dst_f)
                    restored.append(key)
            finally:
                recovery = _recover_services(root, cat, stopped)

            failed = [key for key, result in recovery.items() if not result["ok"]]
            out: dict[str, Any] = {
                "ok": not failed,
                "status": "needs_action" if failed else "restored",
                "backend": eff_backend,
                "timestamp": checked["manifest"].get("timestamp"),
                "restored_apps": restored,
                "service_recovery": recovery,
            }
            if failed:
                out.update(
                    action="recover_services",
                    message=f"Data restored. Failed to restart or verify: {', '.join(failed)}.",
                    command="./setup.sh reload" + "".join(f" --app {shlex.quote(key)}" for key in failed),
                )
            if restore_overlay and overlay_restored is not None:
                out["restored_overlay"] = overlay_restored
            if suite_prefs_restored is not None:
                out["restored_suite_prefs"] = suite_prefs_restored
            return out
