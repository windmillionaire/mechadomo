"""Public ShareCard builders for Radar (places & events)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import quote_plus

from toolbox_core.shares import (
    ShareAction,
    ShareCard,
    ShareFact,
    ShareOptions,
    SharePreview,
)

from app.db import RadarDB


def _format_location(obj: Mapping[str, Any]) -> str:
    parts: list[str] = []
    for key in ("neighborhood", "area", "city"):
        val = str(obj.get(key) or "").strip()
        if val and val.casefold() not in {p.casefold() for p in parts}:
            parts.append(val)
    return ", ".join(parts)


def _maps_url_for_place(obj: Mapping[str, Any]) -> str:
    direct = str(obj.get("google_maps_url") or "").strip()
    if direct.startswith("https://"):
        return direct
    place_id = str(obj.get("google_place_id") or "").strip()
    query_bits = [
        str(obj.get("name") or obj.get("venue_name") or "").strip(),
        str(obj.get("address") or "").strip() or _format_location(obj),
    ]
    query = ", ".join(b for b in query_bits if b)
    if place_id and query:
        return (
            f"https://www.google.com/maps/search/?api=1&query={quote_plus(query)}"
            f"&query_place_id={quote_plus(place_id)}"
        )
    if query:
        return f"https://www.google.com/maps/search/?api=1&query={quote_plus(query)}"
    lat, lng = obj.get("lat"), obj.get("lng")
    if lat is not None and lng is not None:
        return f"https://www.google.com/maps/search/?api=1&query={lat},{lng}"
    return ""


def _format_event_schedule(ev: Mapping[str, Any]) -> str:
    start_date = str(ev.get("start_date") or "").strip()
    end_date = str(ev.get("end_date") or "").strip()
    start_time = str(ev.get("start_time") or "").strip()
    end_time = str(ev.get("end_time") or "").strip()
    date_part = ""
    if start_date and end_date and end_date != start_date:
        date_part = f"{start_date} to {end_date}"
    elif start_date:
        date_part = start_date
    elif end_date:
        date_part = f"Through {end_date}"

    time_part = ""
    if start_time and end_time:
        time_part = f"{start_time}–{end_time}"
    elif start_time:
        time_part = start_time

    return " · ".join(p for p in (date_part, time_part) if p)


def build_radar_share_handlers(
    db: RadarDB,
) -> tuple[
    dict[str, Callable[..., ShareCard | None]],
    dict[str, Callable[..., SharePreview | None]],
]:
    """Return ``(card_builders, preview_builders)`` for Radar ``place`` and ``event`` items."""

    def _preview_place(user: Mapping[str, Any], item_id: str) -> SharePreview | None:
        place = db.get_place(str(user["email"]), item_id, include_visits=False)
        if not place:
            return None
        sub = " · ".join(
            p
            for p in (
                _format_location(place),
                str(place.get("price_level") or "").strip(),
            )
            if p
        )
        return SharePreview(
            item_type="place",
            item_id=str(place["id"]),
            title=str(place.get("name") or ""),
            subtitle=sub,
            badge=str(place.get("category") or "Place"),
            rating=str(place.get("rating") or ""),
            notes=str(place.get("notes") or ""),
        )

    def _build_place(
        user: Mapping[str, Any],
        item_id: str,
        options: ShareOptions,
    ) -> ShareCard | None:
        place = db.get_place(str(user["email"]), item_id, include_visits=False)
        if not place:
            return None

        name = str(place.get("name") or "").strip()
        category = str(place.get("category") or "Place").strip()
        location = _format_location(place)
        price = str(place.get("price_level") or "").strip()
        address = str(place.get("address") or "").strip()
        description = str(place.get("description") or "").strip()
        tags = [str(t).strip() for t in (place.get("tags") or []) if str(t).strip()]
        rating = str(place.get("rating") or "").strip() if options.include_rating else ""

        biz_status = str(place.get("business_status") or "").strip().lower()
        pills: list[str] = [*tags[:6]]
        if biz_status == "permanently_closed":
            pills.insert(0, "Reported Permanently Closed")
        elif biz_status == "temporarily_closed":
            pills.insert(0, "Reported Temporarily Closed")

        facts: list[ShareFact] = []
        if address:
            facts.append(ShareFact("Address", address))
        if location:
            facts.append(ShareFact("Area", location))
        if price:
            facts.append(ShareFact("Price", price))

        actions: list[ShareAction] = []
        maps_url = _maps_url_for_place(place)
        if maps_url:
            actions.append(ShareAction("Open in Google Maps", maps_url, primary=True))
        website_url = str(place.get("website_url") or "").strip()
        if website_url.startswith("https://"):
            actions.append(ShareAction("Website", website_url, primary=not actions))

        subtitle = " · ".join(p for p in (location, price) if p)
        return ShareCard(
            kind="place",
            badge=category,
            title=name,
            subtitle=subtitle,
            rating=rating,
            meta_pills=tuple(pills),
            facts=tuple(facts),
            description=description,
            personal_note=options.personal_note,
            shared_by=options.shared_by if options.include_byline else "",
            actions=tuple(actions),
            title_slug=name,
        )

    def _preview_event(user: Mapping[str, Any], item_id: str) -> SharePreview | None:
        ev = db.get_event(str(user["email"]), item_id)
        if not ev:
            return None
        sub = " · ".join(
            p
            for p in (
                _format_event_schedule(ev),
                str(ev.get("venue_name") or "").strip() or _format_location(ev),
            )
            if p
        )
        return SharePreview(
            item_type="event",
            item_id=str(ev["id"]),
            title=str(ev.get("title") or ""),
            subtitle=sub,
            badge=str(ev.get("category") or "Event"),
            rating=str(ev.get("rating") or ""),
            notes=str(ev.get("notes") or ""),
        )

    def _build_event(
        user: Mapping[str, Any],
        item_id: str,
        options: ShareOptions,
    ) -> ShareCard | None:
        ev = db.get_event(str(user["email"]), item_id)
        if not ev:
            return None

        title = str(ev.get("title") or "").strip()
        category = str(ev.get("category") or "Event").strip()
        schedule = _format_event_schedule(ev)
        venue = str(ev.get("venue_name") or "").strip()
        location = _format_location(ev)
        address = str(ev.get("address") or "").strip()
        cost_note = str(ev.get("cost_note") or "").strip()
        recurrence = str(ev.get("recurrence_note") or "").strip()
        description = str(ev.get("description") or "").strip()
        tags = [str(t).strip() for t in (ev.get("tags") or []) if str(t).strip()]
        rating = str(ev.get("rating") or "").strip() if options.include_rating else ""

        pills: list[str] = [*tags[:5]]
        if cost_note:
            pills.append(cost_note)

        facts: list[ShareFact] = []
        if schedule:
            facts.append(ShareFact("When", schedule))
        if recurrence:
            facts.append(ShareFact("Schedule", recurrence))
        if venue:
            facts.append(ShareFact("Venue", venue))
        if address:
            facts.append(ShareFact("Address", address))
        elif location:
            facts.append(ShareFact("Area", location))
        if cost_note:
            facts.append(ShareFact("Cost", cost_note))

        actions: list[ShareAction] = []
        ticket_url = str(ev.get("ticket_url") or "").strip()
        info_url = str(ev.get("info_url") or "").strip()
        if ticket_url.startswith("https://"):
            actions.append(ShareAction("Tickets", ticket_url, primary=True))
        if info_url.startswith("https://") and info_url != ticket_url:
            actions.append(ShareAction("Event Info", info_url, primary=not actions))
        maps_url = _maps_url_for_place(ev)
        if maps_url and len(actions) < 3:
            actions.append(ShareAction("Open in Google Maps", maps_url, primary=not actions))

        subtitle = " · ".join(p for p in (schedule, venue or location) if p)
        return ShareCard(
            kind="event",
            badge=category,
            title=title,
            subtitle=subtitle,
            rating=rating,
            meta_pills=tuple(pills),
            facts=tuple(facts),
            description=description,
            personal_note=options.personal_note,
            shared_by=options.shared_by if options.include_byline else "",
            actions=tuple(actions),
            title_slug=title,
        )

    card_builders = {
        "place": _build_place,
        "event": _build_event,
    }
    preview_builders = {
        "place": _preview_place,
        "event": _preview_event,
    }
    return card_builders, preview_builders
