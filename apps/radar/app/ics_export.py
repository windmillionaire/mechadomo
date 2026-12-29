"""RFC 5545 .ics calendar export generator for Radar events."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any


def _escape_ics(value: str) -> str:
    return (
        str(value or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _fold_ics_line(line: str) -> str:
    if len(line) <= 74:
        return line
    parts: list[str] = [line[:74]]
    rest = line[74:]
    while rest:
        parts.append(" " + rest[:73])
        rest = rest[73:]
    return "\r\n".join(parts)


def generate_event_ics(event: dict[str, Any]) -> str:
    """Build a valid RFC 5545 VCALENDAR string for a Radar event."""
    uid = f"{event.get('id') or 'event'}@radar.personal-toolbox"
    dtstamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    title = str(event.get("title") or "Radar Event").strip()

    start_iso = str(event.get("start_date") or "").strip()
    end_iso = str(event.get("end_date") or "").strip()
    start_time = str(event.get("start_time") or "").strip()
    end_time = str(event.get("end_time") or "").strip()

    start_d = date.fromisoformat(start_iso) if start_iso else datetime.now(UTC).date()
    end_d = date.fromisoformat(end_iso) if end_iso else start_d

    if start_time and len(start_time) == 5 and start_d == end_d:
        sh, sm = int(start_time[:2]), int(start_time[3:5])
        dt_start = f"{start_d.strftime('%Y%m%d')}T{sh:02d}{sm:02d}00"
        if end_time and len(end_time) == 5:
            eh, em = int(end_time[:2]), int(end_time[3:5])
            dt_end = f"{end_d.strftime('%Y%m%d')}T{eh:02d}{em:02d}00"
        else:
            start_dt_obj = datetime(start_d.year, start_d.month, start_d.day, sh, sm)
            end_dt_obj = start_dt_obj + timedelta(hours=2)
            dt_end = end_dt_obj.strftime("%Y%m%dT%H%M%S")
        dt_lines = [f"DTSTART:{dt_start}", f"DTEND:{dt_end}"]
    else:
        # All-day or multi-day run: RFC 5545 VALUE=DATE uses exclusive DTEND
        exclusive_end = end_d + timedelta(days=1)
        dt_lines = [
            f"DTSTART;VALUE=DATE:{start_d.strftime('%Y%m%d')}",
            f"DTEND;VALUE=DATE:{exclusive_end.strftime('%Y%m%d')}",
        ]

    loc_parts = [
        str(event.get("venue_name") or "").strip(),
        str(event.get("address") or "").strip()
        or ", ".join(
            p
            for p in (
                str(event.get("neighborhood") or "").strip(),
                str(event.get("area") or "").strip(),
                str(event.get("city") or "").strip(),
            )
            if p
        ),
    ]
    location = " — ".join(p for p in loc_parts if p)

    desc_parts: list[str] = []
    if event.get("category"):
        desc_parts.append(f"Category: {event['category']}")
    if event.get("cost_note"):
        desc_parts.append(f"Cost: {event['cost_note']}")
    if event.get("recurrence_note"):
        desc_parts.append(f"Schedule: {event['recurrence_note']}")
    if event.get("ticket_url"):
        desc_parts.append(f"Tickets: {event['ticket_url']}")
    if event.get("info_url"):
        desc_parts.append(f"Info: {event['info_url']}")
    if event.get("notes"):
        desc_parts.append(str(event["notes"]).strip())
    description = "\n".join(desc_parts)

    raw_lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Personal Toolbox//Radar//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:{_escape_ics(uid)}",
        f"DTSTAMP:{dtstamp}",
        *dt_lines,
        f"SUMMARY:{_escape_ics(title)}",
    ]
    if location:
        raw_lines.append(f"LOCATION:{_escape_ics(location)}")
    if description:
        raw_lines.append(f"DESCRIPTION:{_escape_ics(description)}")
    url = str(event.get("ticket_url") or event.get("info_url") or "").strip()
    if url:
        raw_lines.append(f"URL:{url}")
    raw_lines.extend(["END:VEVENT", "END:VCALENDAR"])

    return "\r\n".join(_fold_ics_line(line) for line in raw_lines) + "\r\n"
