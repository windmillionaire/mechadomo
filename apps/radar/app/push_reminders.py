"""Web Push reminder slots and daily-summary computation for Radar."""

from __future__ import annotations

from datetime import date
from typing import Any

from toolbox_core.push import PushBackgroundDispatcher, PushReminderSlot
from toolbox_core.sample_workspace import is_sample_email
from toolbox_core.tz import today_iso_in_tz

from app.db import RadarDB, _parse_date_safe

RADAR_PUSH_SLOTS: tuple[PushReminderSlot, ...] = (
    PushReminderSlot(
        id="daily",
        label="Radar Events & Deadlines",
        description="Daily reminder for upcoming ticket deadlines and closing-soon events",
        default_enabled=True,
        default_time="@suite.morning",
        title="Radar Events & Deadlines",
        body="Check upcoming events, ticket deadlines, and closing-soon runs.",
        url="/#tab=now&m=event",
        tag="radar-daily",
        icon="/_toolbox/ui/push-icons/radar-daily.png",
        supports_skip_if_done=False,
    ),
)


def build_radar_daily_summary(
    db: RadarDB,
    user_email: str,
    tz_name: str,
) -> tuple[str, str] | None:
    """Return ``(local_date, summary_body)`` when ticket deadlines or closing-soon events exist."""
    email = user_email.strip().lower()
    local_date = today_iso_in_tz(tz_name)
    today = date.fromisoformat(local_date)
    active = db.list_events(email, window="active", today_iso=local_date)

    deadlines: list[tuple[int, str]] = []
    closing: list[tuple[int, str]] = []
    soon_events: list[tuple[int, str]] = []

    for ev in active:
        title = str(ev.get("title") or "").strip()
        if not title:
            continue
        td_iso = str(ev.get("ticket_deadline") or "").strip()
        td_date = _parse_date_safe(td_iso)
        if td_date is not None and ev.get("status") == "want":
            days_left = (td_date - today).days
            if 0 <= days_left <= 7:
                deadlines.append((days_left, title))
        if ev.get("closing_soon"):
            d_end = ev.get("days_until_end")
            closing.append((int(d_end) if d_end is not None else 14, title))
        d_start = ev.get("days_until_start")
        if d_start in {0, 1}:
            soon_events.append((int(d_start), title))

    deadlines.sort(key=lambda pair: (pair[0], pair[1]))
    closing.sort(key=lambda pair: (pair[0], pair[1]))
    soon_events.sort(key=lambda pair: (pair[0], pair[1]))

    parts: list[str] = []
    if deadlines:
        days, title = deadlines[0]
        when = "today" if days == 0 else ("tomorrow" if days == 1 else f"in {days}d")
        extra = f" (+{len(deadlines) - 1} more)" if len(deadlines) > 1 else ""
        parts.append(f"Ticket deadline {when}: {title}{extra}")
    if closing:
        days, title = closing[0]
        when = "today" if days == 0 else (f"{days}d left")
        extra = f" (+{len(closing) - 1} more)" if len(closing) > 1 else ""
        parts.append(f"Closing soon: {title} ({when}){extra}")
    if not parts and soon_events:
        days, title = soon_events[0]
        when = "today" if days == 0 else "tomorrow"
        extra = f" (+{len(soon_events) - 1} more)" if len(soon_events) > 1 else ""
        parts.append(f"Coming up {when}: {title}{extra}")

    if not parts:
        return None
    return local_date, " · ".join(parts)[:240]


def build_radar_test_payload(
    db: RadarDB,
    user_email: str,
    tz_name: str,
) -> dict[str, str]:
    summary = build_radar_daily_summary(db, user_email, tz_name)
    body = (
        summary[1]
        if summary is not None
        else "Push reminders are active for your Radar events and deadlines."
    )
    return {
        "title": "Radar Events & Deadlines",
        "body": body,
        "url": "/#tab=now&m=event",
        "icon": "/_toolbox/ui/push-icons/radar-daily.png",
    }


def schedule_radar_daily_summary(
    db: RadarDB,
    push_client: Any,
    dispatcher: PushBackgroundDispatcher,
    user_email: str,
    tz_name: str,
) -> bool:
    """Coalesce a background update to Worker KV ``daily-summary`` when notable events exist."""
    if not getattr(push_client, "configured", False):
        return False
    email = user_email.strip().lower()
    if not email or is_sample_email(email) or not db.list_push_subscriptions(email):
        return False

    def _job() -> None:
        summary = build_radar_daily_summary(db, email, tz_name)
        if summary is None:
            return
        local_date, body = summary
        push_client.update_daily_summary_safe(
            user_key_seed=email,
            slot="daily",
            local_date=local_date,
            body=body,
            title="Radar Events & Deadlines",
        )

    return dispatcher.submit_coalesced(("radar-daily-summary", email), _job)
