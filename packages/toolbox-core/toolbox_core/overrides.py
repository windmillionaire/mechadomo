"""Mtime-cached per-app customization overrides and marker-preserving workspace markdown merging."""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

logger = logging.getLogger("toolbox_core.overrides")

DEFAULT_USER_NOTES_MARKER = "<!-- toolbox:user-notes -->"

_LOCK = threading.Lock()
_PROMPT_CACHE: dict[Path, tuple[int, int, str]] = {}
_JSON_CACHE: dict[Path, tuple[int, int, Any]] = {}
_OVERRIDE_ERRORS: dict[Path, dict[str, str]] = {}


def _record_error(data_root: Path, filename: str, message: str) -> None:
    with _LOCK:
        _OVERRIDE_ERRORS.setdefault(data_root, {})[filename] = message


def _clear_error(data_root: Path, filename: str) -> None:
    with _LOCK:
        bucket = _OVERRIDE_ERRORS.get(data_root)
        if bucket and filename in bucket:
            del bucket[filename]
            if not bucket:
                del _OVERRIDE_ERRORS[data_root]


def get_override_errors(data_dir: Path | str) -> dict[str, str]:
    """Return a copy of recorded parse/validation override errors for ``data_dir``."""
    data_root = Path(data_dir).expanduser().resolve()
    with _LOCK:
        return dict(_OVERRIDE_ERRORS.get(data_root, {}))


def clear_override_caches() -> None:
    """Clear all in-memory override caches and error records."""
    with _LOCK:
        _PROMPT_CACHE.clear()
        _JSON_CACHE.clear()
        _OVERRIDE_ERRORS.clear()


def load_custom_prompt(
    data_dir: Path | str,
    *,
    filename: str = "custom_prompt.md",
) -> str:
    """Mtime-cached loader for ``<data_dir>/custom_prompt.md``, returning stripped text or ``""``."""
    data_root = Path(data_dir).expanduser().resolve()
    target = data_root / filename
    try:
        st = target.stat()
    except FileNotFoundError:
        with _LOCK:
            _PROMPT_CACHE.pop(target, None)
        _clear_error(data_root, filename)
        return ""
    except OSError as exc:
        _record_error(data_root, filename, f"Unable to stat {filename}: {exc}")
        return ""

    with _LOCK:
        cached = _PROMPT_CACHE.get(target)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]

    try:
        text = target.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        msg = f"Failed reading {filename}: {exc}"
        logger.warning("%s (%s)", msg, target)
        _record_error(data_root, filename, msg)
        return ""

    with _LOCK:
        _PROMPT_CACHE[target] = (st.st_mtime_ns, st.st_size, text)
    _clear_error(data_root, filename)
    return text


def load_custom_json(
    data_dir: Path | str,
    filename: str,
    *,
    expected_type: type | tuple[type, ...] | None = None,
    validator: Callable[[Any], None] | None = None,
) -> Any | None:
    """Mtime-cached JSON loader recording parse/validation errors in ``get_override_errors``."""
    data_root = Path(data_dir).expanduser().resolve()
    target = data_root / filename
    try:
        st = target.stat()
    except FileNotFoundError:
        with _LOCK:
            _JSON_CACHE.pop(target, None)
        _clear_error(data_root, filename)
        return None
    except OSError as exc:
        _record_error(data_root, filename, f"Unable to stat {filename}: {exc}")
        return None

    cached_val: Any = None
    cache_hit = False
    with _LOCK:
        cached = _JSON_CACHE.get(target)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            cached_val = cached[2]
            cache_hit = True

    if cache_hit:
        parsed = cached_val
    else:
        try:
            parsed = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            msg = f"Invalid JSON in {filename}: {exc}"
            logger.warning("%s (%s)", msg, target)
            _record_error(data_root, filename, msg)
            with _LOCK:
                _JSON_CACHE.pop(target, None)
            return None

    if expected_type is not None and not isinstance(parsed, expected_type):
        msg = f"Validation error in {filename}: expected {expected_type}, got {type(parsed).__name__}"
        logger.warning("%s (%s)", msg, target)
        _record_error(data_root, filename, msg)
        return None

    if validator is not None:
        try:
            validator(parsed)
        except Exception as exc:
            msg = f"Validation error in {filename}: {exc}"
            logger.warning("%s (%s)", msg, target)
            _record_error(data_root, filename, msg)
            return None

    with _LOCK:
        _JSON_CACHE[target] = (st.st_mtime_ns, st.st_size, parsed)
    _clear_error(data_root, filename)
    return parsed


def merge_managed_markdown(
    existing_text: str | None,
    managed_text: str,
    *,
    marker: str = DEFAULT_USER_NOTES_MARKER,
) -> str:
    """Regenerate a managed markdown header while preserving user notes below ``marker``."""
    raw_managed = managed_text or ""
    if marker and marker in raw_managed:
        raw_managed = raw_managed.split(marker, 1)[0]
    header = raw_managed.rstrip()

    preserved_tail = ""
    if existing_text and marker and marker in existing_text:
        preserved_tail = existing_text.split(marker, 1)[1]

    if preserved_tail.strip():
        tail_body = preserved_tail.lstrip("\r\n")
        if not tail_body.endswith("\n"):
            tail_body += "\n"
        return f"{header}\n\n{marker}\n{tail_body}"

    return f"{header}\n\n{marker}\n"
