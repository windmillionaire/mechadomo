"""Opt-in revisit-due Web Push reminders for Decisions (backed by ``toolbox_core.push``)."""

from __future__ import annotations

import logging
import re
import threading
import weakref
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from app.analytics import build_calibration_summary
from app.db import DecisionsDB
from toolbox_core.preferences import SuitePrefsDB, default_suite_prefs, effective_suite_tz
from toolbox_core.push import (
    PushBackgroundDispatcher,
    PushClientError,
    PushReminderSlot,
    format_push_preferences,
)
from toolbox_core.tz import normalize_tz, today_iso_in_tz

logger = logging.getLogger("decisions.push_reminders")

_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


class _UserDispatchLock:
    """Weak-referenceable lock wrapper serializing revisit push dispatch per (db, user)."""

    __slots__ = ("_lock", "__weakref__")

    def __init__(self) -> None:
        self._lock = threading.Lock()

    def __enter__(self) -> _UserDispatchLock:
        self._lock.acquire()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._lock.release()


_DISPATCH_LOCKS_GUARD = threading.Lock()
_DISPATCH_LOCKS: weakref.WeakValueDictionary[tuple[str, str], _UserDispatchLock] = weakref.WeakValueDictionary()


def _get_user_dispatch_lock(db: DecisionsDB, user_id: str) -> _UserDispatchLock:
    raw_path = getattr(db, "db_path", None)
    db_key = str(Path(raw_path).resolve()) if raw_path else str(id(db))
    key = (db_key, user_id)
    with _DISPATCH_LOCKS_GUARD:
        holder = _DISPATCH_LOCKS.get(key)
        if holder is None:
            holder = _UserDispatchLock()
            _DISPATCH_LOCKS[key] = holder
        return holder

DECISIONS_PUSH_SLOTS: tuple[PushReminderSlot, ...] = (
    PushReminderSlot(
        id="revisit",
        label="Revisit Check-In Reminder",
        description="One calm ping when a decided choice reaches its revisit date",
        default_enabled=False,
        default_time="@suite.morning",
        title="Revisit Check-In Ready",
        body="A past decision has reached its revisit date.",
        url="/#tab=journal",
        tag="decisions-revisit",
        icon="/_toolbox/ui/push-icons/decisions-revisit.png",
        supports_skip_if_done=False,
    ),
)


def build_decisions_reminder_rules(
    _prefs: Mapping[str, Any],
    _user: Mapping[str, Any] | None = None,
    _suite_prefs: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return no daily Worker cron rules so revisit pings fire only once per due decision."""
    return []


def _parse_hhmm_minutes(raw: str | None) -> int | None:
    text = str(raw or "").strip()
    match = _HHMM_RE.match(text)
    if not match:
        return None
    return int(match.group(1)) * 60 + int(match.group(2))


def is_in_quiet_hours(minutes_of_day: int, quiet_start: str = "", quiet_end: str = "") -> bool:
    """Return True if ``minutes_of_day`` falls within ``[quiet_start, quiet_end)``."""
    start = _parse_hhmm_minutes(quiet_start)
    end = _parse_hhmm_minutes(quiet_end)
    if start is None or end is None or start == end:
        return False
    if start < end:
        return start <= minutes_of_day < end
    return minutes_of_day >= start or minutes_of_day < end


def is_revisit_ready(
    revisit_date: str,
    today_local: str,
    local_minutes: int,
    slot_time: str,
) -> bool:
    """True when ``revisit_date`` is overdue or today's local time has reached ``slot_time``."""
    rev = str(revisit_date or "").strip()[:10]
    today = str(today_local or "").strip()[:10]
    if not rev or not today or rev > today:
        return False
    if rev < today:
        return True
    target_min = _parse_hhmm_minutes(slot_time)
    if target_min is None:
        return True
    return local_minutes >= target_min


def _read_suite_prefs(suite_prefs_db: SuitePrefsDB | None, email: str) -> dict[str, Any]:
    clean = str(email or "").strip().lower()
    if suite_prefs_db is None or not clean:
        return default_suite_prefs()
    try:
        return suite_prefs_db.get_prefs(clean)
    except Exception:  # noqa: BLE001
        return default_suite_prefs()


def resolve_user_push_tz(
    user: Mapping[str, Any],
    suite_prefs: Mapping[str, Any],
    *,
    tz_override: str = "",
) -> str:
    """Resolve the user's effective IANA timezone for revisit push scheduling."""
    for cand in (
        tz_override,
        effective_suite_tz(suite_prefs) or "",
        str(user.get("timezone") or ""),
    ):
        norm = normalize_tz(cand)
        if norm:
            return norm
    return "UTC"


def _local_clock(now_utc: datetime, tz_name: str) -> tuple[str, int]:
    safe_tz = normalize_tz(tz_name) or "UTC"
    local_dt = now_utc.astimezone(ZoneInfo(safe_tz))
    return local_dt.strftime("%Y-%m-%d"), local_dt.hour * 60 + local_dt.minute


def build_decisions_test_payload(
    db: DecisionsDB,
    user: Mapping[str, Any],
    tz_name: str,
) -> dict[str, str]:
    """Build a calm test Web Push payload reflecting any currently due revisit."""
    uid = str(user.get("id") or "")
    today_str = today_iso_in_tz(tz_name)
    due: list[dict[str, Any]] = []
    if uid:
        cal = build_calibration_summary(db.list_decisions(uid), db.list_all_outcomes(uid), today_str)
        due = list(cal.get("revisit_due") or [])

    if due:
        first = due[0]
        title = str(first.get("title") or "your decision").strip()[:120]
        extra = f" (+{len(due) - 1} more)" if len(due) > 1 else ""
        return {
            "title": "Revisit Check-In Ready",
            "body": f'Time to check in on "{title}"{extra}.'[:240],
            "url": f"/#tab=journal&checkin={first['id']}" if len(due) == 1 else "/#tab=journal",
            "icon": "/_toolbox/ui/push-icons/decisions-revisit.png",
        }
    return {
        "title": "Decisions Revisit Reminders",
        "body": "Opt-in revisit reminders are active on this device.",
        "url": "/#tab=journal",
        "icon": "/_toolbox/ui/push-icons/decisions-default.png",
    }


def _format_revisit_notification(
    ready_decisions: list[dict[str, Any]],
    today_local: str,
) -> tuple[str, str, str, str]:
    first = ready_decisions[0]
    first_title = " ".join(str(first.get("title") or "your decision").split())[:140]
    if len(ready_decisions) == 1:
        dec_id = str(first["id"])
        return (
            "Revisit Check-In Ready",
            f'Time to check in on "{first_title}".'[:240],
            f"/#tab=journal&checkin={dec_id}",
            f"decisions-revisit-{dec_id}",
        )
    extra = len(ready_decisions) - 1
    return (
        "Revisit Check-Ins Ready",
        f'Time to check in on "{first_title}" (+{extra} more).'[:240],
        "/#tab=journal",
        f"decisions-revisit-{today_local}",
    )


def dispatch_due_revisit_pushes_for_user(
    db: DecisionsDB,
    push_client: Any,
    suite_prefs_db: SuitePrefsDB | None,
    user: Mapping[str, Any],
    *,
    tz_override: str = "",
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """Send at most one calm ping for unnotified due revisits for ``user`` (idempotent)."""
    if not getattr(push_client, "configured", False):
        return {"sent": 0, "marked": 0, "skipped_reason": "unconfigured"}

    uid = str(user.get("id") or "").strip()
    email = str(user.get("email") or "").strip().lower()
    if not uid or not email:
        return {"sent": 0, "marked": 0, "skipped_reason": "missing_user"}

    with _get_user_dispatch_lock(db, uid):
        return _dispatch_due_revisit_pushes_for_user_locked(
            db,
            push_client,
            suite_prefs_db,
            uid,
            email,
            user,
            tz_override=tz_override,
            now_utc=now_utc,
        )


def _dispatch_due_revisit_pushes_for_user_locked(
    db: DecisionsDB,
    push_client: Any,
    suite_prefs_db: SuitePrefsDB | None,
    uid: str,
    email: str,
    user: Mapping[str, Any],
    *,
    tz_override: str = "",
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    subs = db.list_push_subscriptions(email)
    if not subs:
        return {"sent": 0, "marked": 0, "skipped_reason": "no_subscriptions"}

    raw_prefs = db.get_push_preferences(email)
    suite_prefs = _read_suite_prefs(suite_prefs_db, email)
    formatted_prefs, formatted_slots = format_push_preferences(
        raw_prefs,
        DECISIONS_PUSH_SLOTS,
        suite_prefs=suite_prefs,
    )
    if not formatted_prefs.get("enabled", True):
        return {"sent": 0, "marked": 0, "skipped_reason": "disabled"}

    revisit_slot = next((s for s in formatted_slots if s["id"] == "revisit"), None)
    if not revisit_slot or not revisit_slot.get("enabled"):
        return {"sent": 0, "marked": 0, "skipped_reason": "slot_disabled"}

    tz_name = resolve_user_push_tz(user, suite_prefs, tz_override=tz_override)
    now = now_utc if now_utc is not None else datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    today_local, local_minutes = _local_clock(now, tz_name)

    if is_in_quiet_hours(
        local_minutes,
        str(suite_prefs.get("quiet_hours_start") or ""),
        str(suite_prefs.get("quiet_hours_end") or ""),
    ):
        return {"sent": 0, "marked": 0, "skipped_reason": "quiet_hours"}

    candidates = db.list_unnotified_revisit_due(uid, today_local)
    slot_time = str(revisit_slot.get("time") or "08:30")
    ready = [
        item
        for item in candidates
        if is_revisit_ready(str(item.get("revisit_date") or ""), today_local, local_minutes, slot_time)
    ]
    if not ready:
        return {"sent": 0, "marked": 0, "skipped_reason": "none_due"}

    title, body, url, tag = _format_revisit_notification(ready, today_local)
    try:
        res = push_client.send_test(
            user_key_seed=email,
            title=title,
            body=body,
            url=url,
            tag=tag,
            icon="/_toolbox/ui/push-icons/decisions-revisit.png",
        )
    except PushClientError as exc:
        logger.debug("Revisit push send skipped for %s: %s", uid, exc)
        return {"sent": 0, "marked": 0, "skipped_reason": "send_error"}
    except Exception as exc:  # noqa: BLE001
        logger.debug("Unexpected revisit push send failure for %s: %s", uid, exc)
        return {"sent": 0, "marked": 0, "skipped_reason": "send_error"}

    for item in res.get("results") or []:
        if isinstance(item, Mapping) and item.get("expired") and item.get("sub_id"):
            db.delete_push_subscription(email, sub_id=str(item["sub_id"]))

    delivered = bool(res.get("ok")) or int(res.get("sent") or 0) > 0
    if not delivered:
        return {"sent": 0, "marked": 0, "skipped_reason": "not_delivered"}

    marked = db.mark_revisit_push_sent(
        uid,
        [(str(d["id"]), str(d["revisit_date"])[:10]) for d in ready],
    )
    return {
        "sent": 1,
        "marked": marked,
        "decision_ids": [str(d["id"]) for d in ready],
    }


def dispatch_all_due_revisit_pushes(
    db: DecisionsDB,
    push_client: Any,
    suite_prefs_db: SuitePrefsDB | None,
    *,
    now_utc: datetime | None = None,
) -> dict[str, int]:
    """Scan all users with push subscriptions and dispatch due revisit reminders once."""
    if not getattr(push_client, "configured", False):
        return {"checked_users": 0, "sent": 0, "marked": 0}
    users = db.list_users_with_push_subscriptions()
    sent_total = 0
    marked_total = 0
    for u in users:
        res = dispatch_due_revisit_pushes_for_user(
            db,
            push_client,
            suite_prefs_db,
            u,
            now_utc=now_utc,
        )
        sent_total += int(res.get("sent") or 0)
        marked_total += int(res.get("marked") or 0)
    return {"checked_users": len(users), "sent": sent_total, "marked": marked_total}


def schedule_revisit_push_check(
    db: DecisionsDB,
    push_client: Any,
    dispatcher: PushBackgroundDispatcher | None,
    suite_prefs_db: SuitePrefsDB | None,
    user: Mapping[str, Any],
    *,
    tz_override: str = "",
) -> bool:
    """Coalesce a lightweight background revisit-due check for ``user``."""
    if dispatcher is None or not getattr(push_client, "configured", False):
        return False
    email = str(user.get("email") or "").strip().lower()
    uid = str(user.get("id") or "").strip()
    if not email or not uid or not db.list_push_subscriptions(email):
        return False

    user_snapshot = {
        "id": uid,
        "email": email,
        "timezone": str(user.get("timezone") or ""),
    }

    def _job() -> None:
        dispatch_due_revisit_pushes_for_user(
            db,
            push_client,
            suite_prefs_db,
            user_snapshot,
            tz_override=tz_override,
        )

    return dispatcher.submit_coalesced(("decisions-revisit-check", email), _job)


__all__ = [
    "DECISIONS_PUSH_SLOTS",
    "build_decisions_reminder_rules",
    "build_decisions_test_payload",
    "dispatch_all_due_revisit_pushes",
    "dispatch_due_revisit_pushes_for_user",
    "is_in_quiet_hours",
    "is_revisit_ready",
    "resolve_user_push_tz",
    "schedule_revisit_push_check",
]
