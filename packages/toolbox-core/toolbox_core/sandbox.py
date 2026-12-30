"""Shared Docker sandbox args, OAuth isolation, feedback loader, and proposal stream sanitizer."""

from __future__ import annotations

import importlib
import importlib.util
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from toolbox_core.config import find_monorepo_root
from toolbox_core.egress_proxy import DEFAULT_RESTRICTED_NETWORK, proxy_environment

logger = logging.getLogger("toolbox_core.sandbox")

DEFAULT_SANDBOX_MEMORY = "2g"
DEFAULT_SANDBOX_CPUS = "1.5"
DEFAULT_SANDBOX_PIDS_LIMIT = "256"
DEFAULT_SANDBOX_TMPFS_SIZE = "256m"
DEFAULT_SANDBOX_VAR_TMP_SIZE = "64m"
DEFAULT_SANDBOX_EGRESS = "open"
RESTRICTED_DEFAULT_APPS: frozenset[str] = frozenset({"spending", "portfolio", "health", "giving"})
KEEP_AWAKE_LABEL = "wake-hub.keep-awake=true"
SANDBOX_BIN_CONTAINER_PATH = "/usr/local/toolbox-bin"

_READ_ONLY_CONTAINER_ENV: Mapping[str, str] = {
    "MPLCONFIGDIR": "/tmp/mpl",
    "XDG_CONFIG_HOME": "/tmp/xdg-config",
    "XDG_CACHE_HOME": "/tmp/xdg-cache",
    "XDG_DATA_HOME": "/tmp/xdg-data",
    "XDG_STATE_HOME": "/tmp/xdg-state",
    "npm_config_cache": "/tmp/npm-cache",
    "PYTHONDONTWRITEBYTECODE": "1",
}

_NON_LINUX_EGRESS_WARNED_LOCK = threading.Lock()
_NON_LINUX_EGRESS_WARNED: set[str] = set()

_TOP_LEVEL_CRED_FILES = (
    "oauth_creds.json",
    "google_accounts.json",
    "installation_id",
)
_TOP_LEVEL_CONFIG_FILES = (
    "settings.json",
    "state.json",
)
_CLI_CRED_FILES = (
    "antigravity-oauth-token-unified",
    "antigravity-oauth-token-unified-session",
    "installation_id",
    "jetski_state.pbtxt",
)
_SUB_CONFIG_FILES = (
    "config.json",
    ".migrated",
    "mcp_config.json",
)

_FEEDBACK_LOCK = threading.Lock()
_FEEDBACK_CACHE: dict[Path | None, Any] = {}
_SAFE_CONVERSATION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{3,127}$")
_SQLITE_HEADER = b"SQLite format 3\x00"


def _copy_file_wal_safe(src_path: Path, dst_path: Path, *, mode: int = 0o600) -> None:
    """Copy a file into ``dst_path`` atomically, using SQLite backup API if it is a SQLite DB."""
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dst_path.with_name(f".{dst_path.name}.{os.getpid()}.tmp")
    is_sqlite = False
    try:
        with src_path.open("rb") as fh:
            is_sqlite = fh.read(16) == _SQLITE_HEADER
    except OSError:
        is_sqlite = False

    try:
        if is_sqlite:
            src_uri = f"file:{src_path}?mode=ro"
            src_conn = sqlite3.connect(src_uri, uri=True, timeout=5.0)
            try:
                dst_conn = sqlite3.connect(str(tmp_path), timeout=5.0)
                try:
                    src_conn.backup(dst_conn)
                finally:
                    dst_conn.close()
            finally:
                src_conn.close()
        else:
            shutil.copy2(src_path, tmp_path)
        os.chmod(tmp_path, mode)
        os.replace(tmp_path, dst_path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def _copy_tree_no_symlinks(src_dir: Path, dst_dir: Path) -> None:
    """Copy regular files recursively from ``src_dir`` to ``dst_dir`` without following symlinks."""
    dst_dir.mkdir(parents=True, exist_ok=True)
    for item in src_dir.iterdir():
        if item.is_symlink():
            continue
        target = dst_dir / item.name
        if item.is_dir():
            _copy_tree_no_symlinks(item, target)
        elif item.is_file():
            shutil.copy2(item, target)


def _migrate_summary_row(src_db: Path, dst_db: Path, conversation_id: str) -> None:
    """Copy one conversation summary row from ``src_db`` (read-only) into ``dst_db``."""
    if not src_db.is_file() or src_db.is_symlink():
        return
    src_conn = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True, timeout=5.0)
    try:
        ddl_row = src_conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'conversation_summaries'"
        ).fetchone()
        if not ddl_row or not ddl_row[0]:
            return
        cur = src_conn.execute(
            "SELECT * FROM conversation_summaries WHERE conversation_id = ?",
            (conversation_id,),
        )
        row = cur.fetchone()
        if row is None:
            return
        cols = [desc[0] for desc in (cur.description or ())]
        if not cols:
            return
    finally:
        src_conn.close()

    dst_db.parent.mkdir(parents=True, exist_ok=True)
    dst_conn = sqlite3.connect(str(dst_db), timeout=5.0)
    try:
        has_table = dst_conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'conversation_summaries'"
        ).fetchone()
        if not has_table:
            dst_conn.execute(str(ddl_row[0]))
        dst_cols = {
            r[1] for r in dst_conn.execute("PRAGMA table_info(conversation_summaries)").fetchall()
        }
        shared_pairs = [(c, v) for c, v in zip(cols, row, strict=False) if c in dst_cols]
        if not shared_pairs:
            return
        col_sql = ", ".join(f'"{c.replace(chr(34), chr(34) * 2)}"' for c, _ in shared_pairs)
        placeholders = ", ".join("?" for _ in shared_pairs)
        dst_conn.execute(
            f"INSERT OR IGNORE INTO conversation_summaries ({col_sql}) VALUES ({placeholders})",
            [v for _, v in shared_pairs],
        )
        dst_conn.commit()
    finally:
        dst_conn.close()


def _migrate_legacy_conversation(src_cli: Path, dst_cli: Path, conversation_id: str) -> bool:
    """Copy one pre-isolation ``agy`` conversation from ``src_cli`` into ``dst_cli`` if present."""
    clean_id = (conversation_id or "").strip()
    if not clean_id or not _SAFE_CONVERSATION_ID_RE.match(clean_id):
        return False

    dst_conv = dst_cli / "conversations" / f"{clean_id}.db"
    if dst_conv.exists():
        return False

    src_conv = src_cli / "conversations" / f"{clean_id}.db"
    if not src_conv.is_file() or src_conv.is_symlink():
        return False

    try:
        _copy_file_wal_safe(src_conv, dst_conv, mode=0o600)

        src_brain = src_cli / "brain" / clean_id
        dst_brain = dst_cli / "brain" / clean_id
        if src_brain.is_dir() and not src_brain.is_symlink() and not dst_brain.exists():
            _copy_tree_no_symlinks(src_brain, dst_brain)

        src_ann = src_cli / "annotations"
        if src_ann.is_dir() and not src_ann.is_symlink():
            dst_ann = dst_cli / "annotations"
            for entry in src_ann.iterdir():
                if (
                    entry.is_file()
                    and not entry.is_symlink()
                    and (entry.name == clean_id or entry.name.startswith(f"{clean_id}."))
                ):
                    dst_ann.mkdir(parents=True, exist_ok=True)
                    target = dst_ann / entry.name
                    if not target.exists():
                        shutil.copy2(entry, target)

        _migrate_summary_row(
            src_cli / "conversation_summaries.db",
            dst_cli / "conversation_summaries.db",
            clean_id,
        )
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed migrating legacy conversation %s into %s: %s", clean_id, dst_cli, exc)
        return False


def prepare_isolated_oauth_dir(
    admin_gemini_dir: Path | str,
    dest_dir: Path | str,
    *,
    conversation_id: str = "",
) -> Path:
    """Copy only OAuth credential and config files into ``dest_dir``.

    Avoids SQLite/log lock contention (e.g. ``conversation_summaries.db`` and
    ``cli.log``) when concurrent admin containers run simultaneously. When
    ``conversation_id`` is provided and missing from ``dest_dir``, performs a
    one-time read-only copy of that single conversation from ``admin_gemini_dir``
    if it still exists there (preserving pre-isolation topics seamlessly).
    """
    src = Path(admin_gemini_dir).expanduser()
    dst = Path(dest_dir).expanduser()
    dst.mkdir(parents=True, exist_ok=True)

    for fname in _TOP_LEVEL_CRED_FILES:
        sp = src / fname
        if sp.is_file():
            dp = dst / fname
            shutil.copy2(sp, dp)
            os.chmod(dp, 0o600)

    for fname in _TOP_LEVEL_CONFIG_FILES:
        sp = src / fname
        if sp.is_file():
            shutil.copy2(sp, dst / fname)

    dst_cli = dst / "antigravity-cli"
    dst_cfg = dst / "config"
    dst_cli.mkdir(parents=True, exist_ok=True)
    dst_cfg.mkdir(parents=True, exist_ok=True)

    src_cli = src / "antigravity-cli"
    for fname in _CLI_CRED_FILES:
        sp = src_cli / fname
        if sp.is_file():
            dp = dst_cli / fname
            shutil.copy2(sp, dp)
            os.chmod(dp, 0o600)

    src_cfg = src / "config"
    for fname in _SUB_CONFIG_FILES:
        sp = src_cfg / fname
        if sp.is_file():
            shutil.copy2(sp, dst_cfg / fname)

    if conversation_id:
        _migrate_legacy_conversation(src_cli, dst_cli, conversation_id)

    return dst


def load_suite_feedback(repo_root: Path | str | None = None) -> Any | None:
    """Safely load ``suite.feedback`` from ``repo_root`` or the monorepo root.

    Returns ``None`` gracefully if unavailable; never raises on import errors.
    """
    cache_key = Path(repo_root).expanduser().resolve() if repo_root is not None else None
    with _FEEDBACK_LOCK:
        if cache_key in _FEEDBACK_CACHE:
            return _FEEDBACK_CACHE[cache_key]

    resolved_root = (
        cache_key
        if cache_key is not None
        else (find_monorepo_root(Path.cwd()) or find_monorepo_root(Path(__file__)))
    )

    mod: Any = None
    candidate = (resolved_root / "suite" / "feedback.py") if resolved_root is not None else None

    if candidate is not None and candidate.is_file():
        existing = sys.modules.get("suite.feedback")
        existing_file = getattr(existing, "__file__", None)
        if existing is not None and existing_file and Path(existing_file).resolve() == candidate.resolve():
            mod = existing
        else:
            try:
                spec = importlib.util.spec_from_file_location("_toolbox_suite_feedback", candidate)
                if spec is not None and spec.loader is not None:
                    loaded = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(loaded)
                    mod = loaded
            except Exception as exc:
                logger.warning("Failed loading suite.feedback from %s: %s", candidate, exc)
                mod = None
    elif repo_root is None:
        try:
            mod = importlib.import_module("suite.feedback")
        except Exception:
            mod = None

    with _FEEDBACK_LOCK:
        _FEEDBACK_CACHE[cache_key] = mod
    return mod


def _format_mount_spec(mount: str | tuple[Path | str, str] | tuple[Path | str, str, str]) -> str:
    if isinstance(mount, str):
        return mount
    if len(mount) == 2:
        host, container = mount
        return f"{Path(host).expanduser()}:{container}"
    if len(mount) == 3:
        host, container, mode = mount
        return f"{Path(host).expanduser()}:{container}:{mode}"
    raise ValueError(f"Unsupported mount specification: {mount!r}")


def _mount_target(spec: str) -> str:
    parts = spec.split(":")
    if len(parts) >= 2:
        return parts[1]
    return ""


def write_private_env_file(path: Path | str, env_map: Mapping[str, str]) -> Path:
    """Atomically create a ``0o600`` Docker ``--env-file`` without a ``chmod`` TOCTOU window."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(target, flags, 0o600)
    handle = None
    try:
        os.fchmod(fd, 0o600)
        handle = os.fdopen(fd, "w", encoding="utf-8")
        fd = -1
        for key, value in env_map.items():
            handle.write(f"{key}={value}\n")
    except BaseException:
        if handle is not None:
            handle.close()
        elif fd >= 0:
            os.close(fd)
        target.unlink(missing_ok=True)
        raise
    handle.close()
    return target


def resolve_egress_mode(
    egress_mode: str | None = None,
    *,
    app_key: str = "",
    env_prefix: str = "",
    platform: str | None = None,
) -> str:
    """Resolve effective sandbox egress mode (``"restricted"`` or ``"open"``).

    Precedence:
    1. Explicit non-empty ``egress_mode`` argument.
    2. Per-app ``<ENV_PREFIX>_SANDBOX_EGRESS`` env var (when ``app_key`` or ``env_prefix`` is set).
    3. Global ``TOOLBOX_SANDBOX_EGRESS`` env var.
    4. Risk-tiered Linux default: ``"restricted"`` on Linux when ``app_key`` is in
       :data:`RESTRICTED_DEFAULT_APPS`, else ``"open"``.
    """
    if egress_mode is not None:
        explicit = egress_mode.strip().lower()
        if explicit:
            return explicit

    clean_app_key = (app_key or "").strip().lower()
    clean_prefix = (env_prefix or "").strip().upper()
    if not clean_prefix and clean_app_key:
        clean_prefix = clean_app_key.upper().replace("-", "_")

    if clean_prefix:
        per_app = os.environ.get(f"{clean_prefix}_SANDBOX_EGRESS", "").strip().lower()
        if per_app:
            return per_app

    global_mode = os.environ.get("TOOLBOX_SANDBOX_EGRESS", "").strip().lower()
    if global_mode:
        return global_mode

    eff_platform = (platform if platform is not None else sys.platform).lower()
    if clean_app_key in RESTRICTED_DEFAULT_APPS:
        if eff_platform.startswith("linux"):
            return "restricted"
        with _NON_LINUX_EGRESS_WARNED_LOCK:
            if clean_app_key not in _NON_LINUX_EGRESS_WARNED:
                _NON_LINUX_EGRESS_WARNED.add(clean_app_key)
                logger.warning(
                    "App '%s' defaults to restricted sandbox egress on Linux, but platform '%s' "
                    "lacks host bridge iptables isolation; falling back to 'open' egress.",
                    clean_app_key,
                    eff_platform,
                )

    return DEFAULT_SANDBOX_EGRESS


def _resolve_read_only(read_only: bool | None, *, is_restricted: bool) -> bool:
    raw = os.environ.get("TOOLBOX_SANDBOX_READ_ONLY", "").strip().lower()
    if raw in {"0", "false", "no", "off"}:
        return False
    if raw in {"1", "true", "yes", "on"}:
        return True
    if read_only is not None:
        return bool(read_only)
    return is_restricted


def build_docker_sandbox_args(
    *,
    container_name: str,
    image: str,
    network: str,
    memory: str | None = None,
    cpus: str | None = None,
    pids_limit: int | str | None = None,
    extra_labels: Mapping[str, str] | None = None,
    mounts: Sequence[str | tuple[Path | str, str] | tuple[Path | str, str, str]] | None = None,
    env: Mapping[str, str] | None = None,
    env_file: Path | str | None = None,
    dns: Sequence[str] = ("1.1.1.1", "8.8.8.8"),
    extra_args: Sequence[str] = (),
    sandbox_bin_dir: Path | str | None = None,
    egress_mode: str | None = None,
    restricted_network: str | None = None,
    proxy_url: str | None = None,
    tmpfs_size: str | None = None,
    read_only: bool | None = None,
    app_key: str = "",
    env_prefix: str = "",
) -> list[str]:
    """Build hardened ``docker run`` arguments for Personal Toolbox agent sandboxes.

    - Always adds ``--label wake-hub.keep-awake=true``.
    - Honors ``TOOLBOX_SANDBOX_MEMORY``, ``TOOLBOX_SANDBOX_CPUS``,
      ``TOOLBOX_SANDBOX_PIDS_LIMIT``, ``TOOLBOX_SANDBOX_EGRESS``, and
      ``TOOLBOX_SANDBOX_READ_ONLY`` overrides.
    - Enforces ``--memory-swap=<memory>`` and a bounded ``/tmp`` tmpfs mount.
    - When ``egress_mode == "restricted"``, attaches to the ``--internal`` restricted
      network, defaults to ``--read-only`` rootfs (escape hatch: ``TOOLBOX_SANDBOX_READ_ONLY=0``),
      and routes outbound API requests via ``proxy_url``.
    - Automatically bind-mounts ``~/.config/toolbox/sandbox-bin`` to
      ``/usr/local/toolbox-bin:ro`` whenever that host directory exists.
    """
    eff_memory = (
        os.environ.get("TOOLBOX_SANDBOX_MEMORY", "").strip()
        or (str(memory).strip() if memory else "")
        or DEFAULT_SANDBOX_MEMORY
    )
    eff_cpus = (
        os.environ.get("TOOLBOX_SANDBOX_CPUS", "").strip()
        or (str(cpus).strip() if cpus else "")
        or DEFAULT_SANDBOX_CPUS
    )
    eff_pids = (
        os.environ.get("TOOLBOX_SANDBOX_PIDS_LIMIT", "").strip()
        or (str(pids_limit).strip() if pids_limit is not None else "")
        or DEFAULT_SANDBOX_PIDS_LIMIT
    )
    eff_tmpfs = (
        os.environ.get("TOOLBOX_SANDBOX_TMPFS_SIZE", "").strip()
        or (str(tmpfs_size).strip() if tmpfs_size else "")
        or DEFAULT_SANDBOX_TMPFS_SIZE
    )
    is_restricted = (
        resolve_egress_mode(egress_mode, app_key=app_key, env_prefix=env_prefix) == "restricted"
    )
    eff_read_only = _resolve_read_only(read_only, is_restricted=is_restricted)
    eff_network = (
        (
            (restricted_network or "").strip()
            or os.environ.get("TOOLBOX_SANDBOX_RESTRICTED_NETWORK", "").strip()
            or DEFAULT_RESTRICTED_NETWORK
        )
        if is_restricted
        else network
    )

    cmd: list[str] = [
        "docker",
        "run",
        "--rm",
        "--init",
        "--name",
        container_name,
        "--label",
        KEEP_AWAKE_LABEL,
    ]

    if extra_labels:
        for key, val in extra_labels.items():
            clean_key = str(key).strip()
            if not clean_key or clean_key == "wake-hub.keep-awake":
                continue
            cmd.extend(["--label", f"{clean_key}={val}"])

    cmd.extend(["--network", eff_network])
    if not is_restricted:
        for server in dns:
            clean_dns = str(server).strip()
            if clean_dns:
                cmd.extend(["--dns", clean_dns])

    cmd.extend(
        [
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            f"--memory={eff_memory}",
            f"--memory-swap={eff_memory}",
            f"--cpus={eff_cpus}",
            f"--pids-limit={eff_pids}",
            "--tmpfs",
            f"/tmp:rw,noexec,nosuid,size={eff_tmpfs}",
        ]
    )
    if eff_read_only:
        cmd.extend(
            [
                "--read-only",
                "--tmpfs",
                f"/var/tmp:rw,noexec,nosuid,size={DEFAULT_SANDBOX_VAR_TMP_SIZE}",
            ]
        )

    formatted_mounts: list[str] = []
    mounted_targets: set[str] = set()
    for raw_mount in mounts or ():
        spec = _format_mount_spec(raw_mount)
        formatted_mounts.append(spec)
        target = _mount_target(spec)
        if target:
            mounted_targets.add(target)

    host_bin_dir = (
        Path(sandbox_bin_dir).expanduser()
        if sandbox_bin_dir is not None
        else Path.home() / ".config" / "toolbox" / "sandbox-bin"
    )
    if host_bin_dir.is_dir() and SANDBOX_BIN_CONTAINER_PATH not in mounted_targets:
        formatted_mounts.append(f"{host_bin_dir}:{SANDBOX_BIN_CONTAINER_PATH}:ro")

    for spec in formatted_mounts:
        cmd.extend(["-v", spec])

    merged_env: dict[str, str] = dict(env or {})
    if eff_read_only:
        for key, value in _READ_ONLY_CONTAINER_ENV.items():
            merged_env.setdefault(key, value)
    if is_restricted and proxy_url:
        for key, value in proxy_environment(proxy_url).items():
            merged_env.setdefault(key, value)

    for key, val in merged_env.items():
        cmd.extend(["-e", f"{key}={val}"])

    if env_file is not None and str(env_file).strip():
        cmd.extend(["--env-file", str(Path(env_file).expanduser())])

    if extra_args:
        cmd.extend(str(a) for a in extra_args)

    cmd.append(image)
    return cmd


def summarize_tool_step(step: Mapping[str, Any]) -> dict[str, Any]:
    """Summarize a stream-json tool step event for live UI progress badges."""
    info = step.get("tool_info") or {}
    tool_name = str(step.get("tool_name") or info.get("name") or "tool")
    params = info.get("parameters") or {}
    detail = ""
    for key in ("Path", "path", "CommandLine", "query", "url"):
        val = params.get(key)
        if isinstance(val, str) and val.strip():
            detail = val.strip()
            break
    if len(detail) > 140:
        detail = detail[:137] + "..."
    return {
        "index": step.get("step_index", 0),
        "state": step.get("state", "DONE"),
        "tool": tool_name,
        "detail": detail,
        "duration": round(float(step.get("duration_seconds") or 0.0), 2),
        "has_error": bool(info.get("error")),
    }


def normalize_usage(raw: Mapping[str, Any] | None) -> dict[str, int]:
    """Normalize token usage counters from stream-json result events."""
    usage = raw or {}
    return {
        "input_tokens": int(usage.get("input_tokens") or 0),
        "output_tokens": int(usage.get("output_tokens") or 0),
        "cached_tokens": int(usage.get("cache_read_tokens") or usage.get("cached_tokens") or 0),
    }


class StreamingProposalSanitizer:
    """Zero-leak SSE sanitizer stripping ```<fence_tag> ... ``` blocks and partial prefixes.

    Supports both incremental chunk streaming (``feed_chunk`` / ``flush_chunk``) and
    cumulative snapshot streaming (``feed_snapshot`` / ``finalize``).
    """

    _TITLE_RE = re.compile(r'"title"\s*:\s*"((?:[^"\\]|\\.){1,120})"')

    def __init__(self, fence_tag: str, *, extra_fence_tags: Sequence[str] = ()) -> None:
        self.fence_tag = fence_tag.strip().lower()
        tags: list[str] = []
        for raw_tag in (self.fence_tag, *extra_fence_tags):
            clean = (raw_tag or "").strip().lower()
            if clean and clean not in tags:
                tags.append(clean)
        self._tags: tuple[str, ...] = tuple(tags)
        self._markers: tuple[str, ...] = tuple(f"```{t}" for t in tags)
        self._marker = self._markers[0] if self._markers else "```"
        tag_pattern = "|".join(re.escape(t) for t in tags) if tags else re.escape(self.fence_tag)
        self._complete_re = re.compile(
            rf"```(?:{tag_pattern})(?:[ \t]*(?:\r?\n|\{{|\[))[\s\S]*?(?:\r?\n[ \t]*```[ \t]*(?=\r?\n|$)|(?<=\}}|\])[ \t]*```)",
            re.IGNORECASE,
        )
        self._open_re = re.compile(
            rf"```(?:{tag_pattern})(?:[ \t]*(?:\r?\n|\{{|\[|$))",
            re.IGNORECASE,
        )
        self._raw = ""
        self._emitted_len = 0
        self._last_event: tuple[bool, int, tuple[str, ...]] = (False, 0, ())

    @classmethod
    def _peek_title(cls, block: str) -> str:
        match = cls._TITLE_RE.search(block)
        if not match:
            return ""
        try:
            return str(json.loads(f'"{match.group(1)}"')).strip()
        except json.JSONDecodeError:
            return match.group(1).strip()

    def _sanitize(self, *, is_final: bool = False) -> tuple[str, dict[str, Any] | None]:
        titles: list[str] = []
        pending = 0
        building = False

        def _strip_complete(match: re.Match[str]) -> str:
            nonlocal pending
            pending += 1
            title = self._peek_title(match.group(0))
            if title:
                titles.append(title)
            return ""

        cleaned = self._complete_re.sub(_strip_complete, self._raw)
        open_match = self._open_re.search(cleaned)
        if open_match:
            tail = cleaned[open_match.start() :]
            title = self._peek_title(tail)
            if title:
                titles.append(title)
            cleaned = cleaned[: open_match.start()]
            building = True
            pending += 1
        elif not is_final and self._markers:
            lower = cleaned.lower()
            best_k = 0
            best_marker_len = 0
            for marker in self._markers:
                max_len = min(len(marker), len(cleaned))
                for k in range(max_len, best_k, -1):
                    if marker.startswith(lower[-k:]):
                        best_k = k
                        best_marker_len = len(marker)
                        break
            if best_k > 0:
                cleaned = cleaned[: len(cleaned) - best_k]
                if best_k >= min(6, best_marker_len):
                    building = True

        ev_sig = (building or pending > 0, pending, tuple(titles))
        proposal_event: dict[str, Any] | None = None
        if ev_sig != self._last_event:
            prev_active = self._last_event[0]
            self._last_event = ev_sig
            if ev_sig[0]:
                proposal_event = {
                    "building": True,
                    "count": max(1, pending),
                    "titles": list(titles),
                }
            elif prev_active:
                proposal_event = {
                    "building": False,
                    "count": 0,
                    "titles": [],
                }
        return cleaned, proposal_event

    def feed_chunk(self, chunk: str) -> tuple[str, dict[str, Any] | None]:
        """Incremental mode: return ``(safe_delta_text, proposal_event_or_None)``."""
        if not chunk:
            return "", None
        self._raw += chunk
        safe, event = self._sanitize(is_final=False)
        delta = safe[self._emitted_len :]
        self._emitted_len = len(safe)
        return delta, event

    def flush_chunk(self) -> str:
        """Incremental mode EOF flush for any held-back non-proposal backticks."""
        safe, _ = self._sanitize(is_final=True)
        delta = safe[self._emitted_len :]
        self._emitted_len = len(safe)
        return delta

    def feed_snapshot(self, accumulated: str) -> tuple[str, dict[str, Any] | None]:
        """Cumulative mode: return ``(safe_accumulated_text, proposal_event_or_None)``."""
        self._raw = accumulated or ""
        return self._sanitize(is_final=False)

    def finalize(self, text: str | None = None) -> str:
        """Return final cleaned markdown with all complete/unclosed proposal blocks stripped."""
        if text is not None:
            self._raw = text
        cleaned, _ = self._sanitize(is_final=True)
        return cleaned.strip()


__all__ = [
    "DEFAULT_SANDBOX_CPUS",
    "DEFAULT_SANDBOX_EGRESS",
    "DEFAULT_SANDBOX_MEMORY",
    "DEFAULT_SANDBOX_PIDS_LIMIT",
    "DEFAULT_SANDBOX_TMPFS_SIZE",
    "DEFAULT_SANDBOX_VAR_TMP_SIZE",
    "KEEP_AWAKE_LABEL",
    "RESTRICTED_DEFAULT_APPS",
    "SANDBOX_BIN_CONTAINER_PATH",
    "StreamingProposalSanitizer",
    "build_docker_sandbox_args",
    "load_suite_feedback",
    "normalize_usage",
    "prepare_isolated_oauth_dir",
    "resolve_egress_mode",
    "summarize_tool_step",
    "write_private_env_file",
]
