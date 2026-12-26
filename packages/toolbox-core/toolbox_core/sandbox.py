"""Shared Docker sandbox args, OAuth isolation, feedback loader, and proposal stream sanitizer."""

from __future__ import annotations

import importlib
import importlib.util
import json
import logging
import os
import re
import shutil
import sys
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from toolbox_core.config import find_monorepo_root

logger = logging.getLogger("toolbox_core.sandbox")

DEFAULT_SANDBOX_MEMORY = "2g"
DEFAULT_SANDBOX_CPUS = "1.5"
DEFAULT_SANDBOX_PIDS_LIMIT = "256"
KEEP_AWAKE_LABEL = "wake-hub.keep-awake=true"
SANDBOX_BIN_CONTAINER_PATH = "/usr/local/toolbox-bin"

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


def prepare_isolated_oauth_dir(
    admin_gemini_dir: Path | str,
    dest_dir: Path | str,
) -> Path:
    """Copy only OAuth credential and config files into ``dest_dir``.

    Avoids SQLite/log lock contention (e.g. ``conversation_summaries.db`` and
    ``cli.log``) when concurrent admin containers run simultaneously.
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
) -> list[str]:
    """Build hardened ``docker run`` arguments for Personal Toolbox agent sandboxes.

    - Always adds ``--label wake-hub.keep-awake=true``.
    - Honors ``TOOLBOX_SANDBOX_MEMORY``, ``TOOLBOX_SANDBOX_CPUS``, and
      ``TOOLBOX_SANDBOX_PIDS_LIMIT`` environment overrides.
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

    cmd.extend(["--network", network])
    for server in dns:
        clean_dns = str(server).strip()
        if clean_dns:
            cmd.extend(["--dns", clean_dns])

    cmd.extend(
        [
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges",
            f"--memory={eff_memory}",
            f"--cpus={eff_cpus}",
            f"--pids-limit={eff_pids}",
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

    if env:
        for key, val in env.items():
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

    def __init__(self, fence_tag: str) -> None:
        self.fence_tag = fence_tag.strip().lower()
        self._marker = f"```{self.fence_tag}"
        escaped = re.escape(self.fence_tag)
        self._complete_re = re.compile(
            rf"```{escaped}(?:[ \t]*(?:\r?\n|\{{|\[))[\s\S]*?```",
            re.IGNORECASE,
        )
        self._open_re = re.compile(
            rf"```{escaped}(?:[ \t]*(?:\r?\n|\{{|\[|$))",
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
        elif not is_final:
            lower = cleaned.lower()
            max_len = min(len(self._marker), len(cleaned))
            for k in range(max_len, 0, -1):
                if self._marker.startswith(lower[-k:]):
                    cleaned = cleaned[: len(cleaned) - k]
                    if k >= min(6, len(self._marker)):
                        building = True
                    break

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
