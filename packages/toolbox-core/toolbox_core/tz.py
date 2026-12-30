"""Unified stdlib IANA timezone helpers for Personal Toolbox apps."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TZ = "UTC"
TZ_HEADER = "x-timezone"
TZ_COOKIE = "toolbox_tz"


def validate_tz(raw: str | None) -> str | None:
    """Return a validated IANA timezone name, or ``None`` if empty or invalid."""
    s = (raw or "").strip()
    if not s or len(s) > 64 or s.startswith("/") or ".." in s:
        return None
    try:
        ZoneInfo(s)
        return s
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        return None


def normalize_tz(raw: str | None, *, default: str = DEFAULT_TZ) -> str:
    """Return a valid IANA timezone name, falling back to ``default`` (or ``UTC``)."""
    valid = validate_tz(raw)
    if valid:
        return valid
    fallback = validate_tz(default)
    return fallback or DEFAULT_TZ


def zoneinfo_or_default(tz_name: str | None, *, default: str = DEFAULT_TZ) -> ZoneInfo:
    """Return ``ZoneInfo`` for ``tz_name``, safely falling back to ``default`` (or ``UTC``)."""
    return ZoneInfo(normalize_tz(tz_name, default=default))


def resolve_request_tz(
    request: Any = None,
    *,
    explicit_tz: str | None = None,
    pinned_tz: str | None = None,
    suite_tz: str | None = None,
    fallback_tz: str | None = None,
    default_tz: str = DEFAULT_TZ,
) -> str:
    """Resolve effective IANA timezone for an incoming request.

    Priority: ``explicit_tz`` -> ``pinned_tz`` -> ``suite_tz`` -> ``X-Timezone``
    header -> ``toolbox_tz`` cookie -> ``fallback_tz`` -> ``default_tz`` -> ``UTC``.
    """
    candidates = (
        explicit_tz,
        pinned_tz,
        suite_tz,
        request.headers.get(TZ_HEADER) if request is not None else None,
        request.cookies.get(TZ_COOKIE) if request is not None else None,
        fallback_tz,
        default_tz,
    )
    for cand in candidates:
        valid = validate_tz(cand)
        if valid:
            return valid
    return DEFAULT_TZ


def now_in_tz(tz_name: str | None = None) -> datetime:
    """Return current timezone-aware ``datetime`` in ``tz_name`` (default ``UTC``)."""
    return datetime.now(zoneinfo_or_default(tz_name))


def today_in_tz(tz_name: str | None = None) -> date:
    """Return current calendar ``date`` in ``tz_name`` (default ``UTC``)."""
    return now_in_tz(tz_name).date()


def today_iso_in_tz(tz_name: str | None = None) -> str:
    """Return current ``YYYY-MM-DD`` ISO date string in ``tz_name`` (default ``UTC``)."""
    return today_in_tz(tz_name).isoformat()


def local_day_bounds_utc(day: date | str, tz_name: str | None = None) -> tuple[datetime, datetime]:
    """Return DST-safe ``[start_utc, next_day_start_utc)`` bounds for a local calendar day."""
    target = date.fromisoformat(day) if isinstance(day, str) else day
    tz = zoneinfo_or_default(tz_name)
    start_local = datetime(target.year, target.month, target.day, 0, 0, 0, tzinfo=tz)
    next_day = target + timedelta(days=1)
    end_local = datetime(next_day.year, next_day.month, next_day.day, 0, 0, 0, tzinfo=tz)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)


def parse_iso_to_local(iso_ts: str | None, tz_name: str | None = None) -> datetime | None:
    """Parse an ISO-8601 timestamp string and project it into ``tz_name``."""
    raw = (iso_ts or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(zoneinfo_or_default(tz_name))


def utc_iso_to_local_date(iso_ts: str, tz_name: str | None = None) -> str:
    """Project an ISO-8601 UTC timestamp string into ``YYYY-MM-DD`` in ``tz_name``."""
    raw = (iso_ts or "").strip()
    if not raw:
        return ""
    local_dt = parse_iso_to_local(raw, tz_name)
    if local_dt is None:
        return raw[:10]
    return local_dt.date().isoformat()


def format_local_date(
    value: datetime | date | str | None,
    tz_name: str | None = None,
    *,
    fmt: str = "%Y-%m-%d",
) -> str:
    """Format a ``datetime``, ``date``, or ISO string as a local date string in ``tz_name``."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return dt.astimezone(zoneinfo_or_default(tz_name)).strftime(fmt)
    if isinstance(value, date):
        return value.strftime(fmt)
    raw = str(value).strip()
    if not raw:
        return ""
    local_dt = parse_iso_to_local(raw, tz_name)
    if local_dt is not None:
        return local_dt.strftime(fmt)
    try:
        return date.fromisoformat(raw[:10]).strftime(fmt)
    except ValueError:
        return raw[:10]
