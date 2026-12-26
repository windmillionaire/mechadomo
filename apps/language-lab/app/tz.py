"""Thin wrapper re-exporting unified IANA timezone helpers from ``toolbox_core.tz``."""

from __future__ import annotations

from datetime import date

from toolbox_core.tz import (
    DEFAULT_TZ,
    TZ_COOKIE,
    TZ_HEADER,
    format_local_date,
    local_day_bounds_utc,
    normalize_tz,
    now_in_tz,
    parse_iso_to_local,
    resolve_request_tz,
    utc_iso_to_local_date,
    validate_tz,
    zoneinfo_or_default,
)

__all__ = [
    "DEFAULT_TZ",
    "TZ_COOKIE",
    "TZ_HEADER",
    "format_local_date",
    "local_day_bounds_utc",
    "normalize_tz",
    "now_in_tz",
    "parse_iso_to_local",
    "resolve_request_tz",
    "today_in_tz",
    "today_iso_in_tz",
    "utc_iso_to_local_date",
    "validate_tz",
    "zoneinfo_or_default",
]


def today_in_tz(tz_name: str | None = None) -> date:
    """Return current calendar date in ``tz_name`` (default UTC)."""
    return now_in_tz(tz_name).date()


def today_iso_in_tz(tz_name: str | None = None) -> str:
    """Return current ``YYYY-MM-DD`` date string in ``tz_name`` (default UTC)."""
    return today_in_tz(tz_name).isoformat()
