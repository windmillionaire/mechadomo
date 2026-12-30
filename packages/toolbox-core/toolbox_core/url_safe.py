"""Strict HTTP/HTTPS URL sanitization helper for server-side validation boundaries."""

from __future__ import annotations

from collections.abc import Collection
from typing import Any
from urllib.parse import urlsplit


def _is_host_blocked(hostname: str, blocked_hosts: Collection[str]) -> bool:
    for raw_blocked in blocked_hosts:
        clean = str(raw_blocked or "").strip().lower().rstrip(".")
        if not clean:
            continue
        if clean.startswith("*."):
            base = clean[2:]
            if base and (hostname == base or hostname.endswith(f".{base}")):
                return True
        elif clean.startswith("."):
            base = clean[1:]
            if base and (hostname == base or hostname.endswith(f".{base}")):
                return True
        elif hostname == clean:
            return True
    return False


def sanitize_http_url(
    raw: Any,
    *,
    max_len: int = 1000,
    blocked_hosts: Collection[str] = (),
) -> str:
    """Validate and clean an external ``http://`` or ``https://`` URL, returning ``""`` if unsafe.

    Rejects non-strings, empty strings, URLs exceeding ``max_len``, control characters,
    embedded whitespace, backslashes in authority, non-HTTP(S) schemes, missing hostnames,
    invalid ports, and hosts listed in ``blocked_hosts``.
    """
    if not isinstance(raw, str):
        return ""
    cleaned = raw.strip()
    if not cleaned:
        return ""
    if max_len > 0 and len(cleaned) > max_len:
        return ""
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in cleaned):
        return ""

    try:
        parsed = urlsplit(cleaned)
        _ = parsed.port
    except ValueError:
        return ""

    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        return ""
    if not parsed.netloc or "\\" in parsed.netloc:
        return ""

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        return ""
    if blocked_hosts and _is_host_blocked(hostname, blocked_hosts):
        return ""

    return parsed.geturl()


__all__ = ["sanitize_http_url"]
