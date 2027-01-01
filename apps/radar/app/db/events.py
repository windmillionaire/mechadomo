"""Events CRUD, venue auto-linking, date windows, and snapshots for Radar."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any

from app.db.places import PlacesMixin
from app.db.schema import (
    EVENT_CATEGORIES,
    EVENT_STATUSES,
    _parse_date_safe,
    clean_category,
    clean_coord,
    clean_hhmm_time,
    clean_iso_date,
    clean_rating,
    clean_tags,
    haversine_miles,
    new_id,
    normalize_key,
    sanitize_http_url,
    today_iso_utc,
    utc_now,
)


class EventsMixin(PlacesMixin):
    """Events persistence, place linking, and timeframe filtering."""

    def get_event(self, user_email: str, event_id: str, *, today_iso: str = "") -> dict[str, Any] | None:
        email = user_email.strip().lower()
        today = _parse_date_safe(today_iso) or date.fromisoformat(today_iso_utc())
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM events WHERE user_email = ? AND id = ?",
                (email, event_id),
            ).fetchone()
            if row is None:
                return None
            linked_place = None
            if row["place_id"]:
                prow = conn.execute(
                    "SELECT * FROM places WHERE user_email = ? AND id = ?",
                    (email, row["place_id"]),
                ).fetchone()
                if prow is not None:
                    linked_place = self._row_to_place(prow)
        return self._row_to_event(row, today=today, linked_place=linked_place)

    def find_matching_event(
        self,
        user_email: str,
        *,
        title: str = "",
        start_date: str = "",
        venue_name: str = "",
    ) -> dict[str, Any] | None:
        email = user_email.strip().lower()
        t_norm = normalize_key(title)
        if not t_norm:
            return None
        s_date = clean_iso_date(start_date)
        v_norm = normalize_key(venue_name)
        with self.connect() as conn:
            row = None
            if s_date and v_norm:
                row = conn.execute(
                    "SELECT id FROM events WHERE user_email = ? AND title_norm = ? AND start_date = ? AND venue_norm = ? LIMIT 1",
                    (email, t_norm, s_date, v_norm),
                ).fetchone()
            if row is None and s_date:
                row = conn.execute(
                    "SELECT id FROM events WHERE user_email = ? AND title_norm = ? AND start_date = ? LIMIT 1",
                    (email, t_norm, s_date),
                ).fetchone()
            if row is None and v_norm:
                row = conn.execute(
                    "SELECT id FROM events WHERE user_email = ? AND title_norm = ? AND venue_norm = ? LIMIT 1",
                    (email, t_norm, v_norm),
                ).fetchone()
        if row is None:
            return None
        return self.get_event(email, row["id"])

    def upsert_event(
        self,
        user_email: str,
        *,
        title: str,
        category: str = "Exhibit & Art",
        tags: Sequence[str] | str = (),
        place_id: str | None = None,
        venue_name: str = "",
        city: str = "",
        area: str = "",
        neighborhood: str = "",
        address: str = "",
        lat: float | None = None,
        lng: float | None = None,
        start_date: str = "",
        end_date: str = "",
        start_time: str = "",
        end_time: str = "",
        recurrence_note: str = "",
        ticket_deadline: str = "",
        ticket_url: str = "",
        info_url: str = "",
        cost_note: str = "",
        status: str = "want",
        rating: str = "",
        wrapup_dismissed: bool = False,
        recommended_by: str = "",
        source: str = "manual",
        description: str = "",
        notes: str = "",
        event_id: str | None = None,
        auto_link_place: bool = True,
    ) -> tuple[dict[str, Any], bool]:
        email = user_email.strip().lower()
        clean_title = str(title or "").strip()[:200]
        if not clean_title:
            raise ValueError("Event title is required.")

        clean_status = str(status or "want").strip().lower()
        if clean_status not in EVENT_STATUSES:
            clean_status = "want"

        c_cat = clean_category(category, EVENT_CATEGORIES, "Exhibit & Art")
        c_tags = clean_tags(tags)
        c_venue = str(venue_name or "").strip()[:180]
        c_city = str(city or "").strip()[:80]
        c_area = str(area or "").strip()[:80]
        c_nb = str(neighborhood or "").strip()[:80]
        c_addr = str(address or "").strip()[:260]
        c_lat = clean_coord(lat, min_val=-90.0, max_val=90.0)
        c_lng = clean_coord(lng, min_val=-180.0, max_val=180.0)
        c_start = clean_iso_date(start_date)
        c_end = clean_iso_date(end_date)
        if c_start and c_end and c_end < c_start:
            c_end = c_start
        c_stime = clean_hhmm_time(start_time)
        c_etime = clean_hhmm_time(end_time)
        c_recur = str(recurrence_note or "").strip()[:140]
        c_deadline = clean_iso_date(ticket_deadline)
        c_turl = sanitize_http_url(ticket_url, field_name="Ticket URL")
        c_iurl = sanitize_http_url(info_url, field_name="Info URL")
        c_cost = str(cost_note or "").strip()[:80]
        c_rating = clean_rating(rating)
        c_rec_by = str(recommended_by or "").strip()[:120]
        c_src = str(source or "manual").strip()[:40] or "manual"
        c_desc = str(description or "").strip()[:1000]
        c_notes = str(notes or "").strip()[:2000]

        now = utc_now()
        with self.transaction() as conn:
            resolved_place_id: str | None = None
            if place_id:
                p = self.get_place(email, place_id, include_visits=False)
                if p is not None:
                    resolved_place_id = p["id"]
                    c_venue = c_venue or p["name"]
                    c_city = c_city or p["city"]
                    c_area = c_area or p["area"]
                    c_nb = c_nb or p["neighborhood"]
                    c_addr = c_addr or p["address"]
                    if c_lat is None:
                        c_lat = p["lat"]
                    if c_lng is None:
                        c_lng = p["lng"]
            elif auto_link_place and c_venue:
                matched = self.find_matching_place(email, name=c_venue, city=c_city, area=c_area, neighborhood=c_nb)
                if matched is not None:
                    resolved_place_id = matched["id"]
                    c_city = c_city or matched["city"]
                    c_area = c_area or matched["area"]
                    c_nb = c_nb or matched["neighborhood"]
                    c_addr = c_addr or matched["address"]
                    if c_lat is None:
                        c_lat = matched["lat"]
                    if c_lng is None:
                        c_lng = matched["lng"]

            existing = None
            if event_id:
                existing = self.get_event(email, event_id)
            if existing is None:
                existing = self.find_matching_event(email, title=clean_title, start_date=c_start, venue_name=c_venue)

            if existing is not None:
                eid = existing["id"]
                merged_tags = clean_tags([*existing["tags"], *c_tags]) if c_tags else existing["tags"]
                final_pid = resolved_place_id or (existing["place_id"] or None)
                final_venue = c_venue or existing["venue_name"]
                final_city = c_city or existing["city"]
                final_area = c_area or existing["area"]
                final_nb = c_nb or existing["neighborhood"]
                final_addr = c_addr or existing["address"]
                final_lat = c_lat if c_lat is not None else existing["lat"]
                final_lng = c_lng if c_lng is not None else existing["lng"]
                final_start = c_start or existing["start_date"]
                final_end = c_end or existing["end_date"]
                final_stime = c_stime or existing["start_time"]
                final_etime = c_etime or existing["end_time"]
                final_recur = c_recur or existing["recurrence_note"]
                final_deadline = c_deadline or existing["ticket_deadline"]
                final_turl = c_turl or existing["ticket_url"]
                final_iurl = c_iurl or existing["info_url"]
                final_cost = c_cost or existing["cost_note"]
                final_rating = c_rating or existing["rating"]
                final_rec_by = c_rec_by or existing["recommended_by"]
                final_desc = c_desc or existing["description"]
                final_notes = c_notes or existing["notes"]
                conn.execute(
                    """
                    UPDATE events SET
                        title = ?, title_norm = ?, category = ?, tags_json = ?,
                        place_id = ?, venue_name = ?, venue_norm = ?,
                        city = ?, city_norm = ?, area = ?, area_norm = ?,
                        neighborhood = ?, neighborhood_norm = ?, address = ?,
                        lat = ?, lng = ?, start_date = ?, end_date = ?,
                        start_time = ?, end_time = ?, recurrence_note = ?,
                        ticket_deadline = ?, ticket_url = ?, info_url = ?,
                        cost_note = ?, status = ?, rating = ?, wrapup_dismissed = ?,
                        recommended_by = ?, description = ?, notes = ?, updated_at = ?
                    WHERE id = ? AND user_email = ?
                    """,
                    (
                        clean_title,
                        normalize_key(clean_title),
                        c_cat,
                        json.dumps(merged_tags, ensure_ascii=False),
                        final_pid,
                        final_venue,
                        normalize_key(final_venue),
                        final_city,
                        normalize_key(final_city),
                        final_area,
                        normalize_key(final_area),
                        final_nb,
                        normalize_key(final_nb),
                        final_addr,
                        final_lat,
                        final_lng,
                        final_start,
                        final_end,
                        final_stime,
                        final_etime,
                        final_recur,
                        final_deadline,
                        final_turl,
                        final_iurl,
                        final_cost,
                        clean_status,
                        final_rating,
                        1 if wrapup_dismissed else int(existing["wrapup_dismissed"]),
                        final_rec_by,
                        final_desc,
                        final_notes,
                        now,
                        eid,
                        email,
                    ),
                )
                updated = self.get_event(email, eid)
                assert updated is not None
                return updated, False

            eid = event_id or new_id("evt")
            conn.execute(
                """
                INSERT INTO events (
                    id, user_email, title, title_norm, category, tags_json,
                    place_id, venue_name, venue_norm,
                    city, city_norm, area, area_norm, neighborhood, neighborhood_norm,
                    address, lat, lng, start_date, end_date, start_time, end_time,
                    recurrence_note, ticket_deadline, ticket_url, info_url, cost_note,
                    status, rating, wrapup_dismissed, recommended_by, source, description, notes,
                    created_at, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?,
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?,
                    ?, ?
                )
                """,
                (
                    eid,
                    email,
                    clean_title,
                    normalize_key(clean_title),
                    c_cat,
                    json.dumps(c_tags, ensure_ascii=False),
                    resolved_place_id,
                    c_venue,
                    normalize_key(c_venue),
                    c_city,
                    normalize_key(c_city),
                    c_area,
                    normalize_key(c_area),
                    c_nb,
                    normalize_key(c_nb),
                    c_addr,
                    c_lat,
                    c_lng,
                    c_start,
                    c_end,
                    c_stime,
                    c_etime,
                    c_recur,
                    c_deadline,
                    c_turl,
                    c_iurl,
                    c_cost,
                    clean_status,
                    c_rating,
                    1 if wrapup_dismissed else 0,
                    c_rec_by,
                    c_src,
                    c_desc,
                    c_notes,
                    now,
                    now,
                ),
            )
            created = self.get_event(email, eid)
            assert created is not None
            return created, True

    def update_event(self, user_email: str, event_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        email = user_email.strip().lower()
        with self.transaction() as conn:
            existing = self.get_event(email, event_id)
            if existing is None:
                return None

            title = str(patch["title"]).strip()[:200] if "title" in patch and patch["title"] is not None else existing["title"]
            if not title:
                raise ValueError("Event title cannot be empty.")
            category = (
                clean_category(patch["category"], EVENT_CATEGORIES, existing["category"])
                if "category" in patch and patch["category"] is not None
                else existing["category"]
            )
            tags = clean_tags(patch["tags"]) if "tags" in patch and patch["tags"] is not None else existing["tags"]

            place_id: str | None = existing["place_id"] or None
            if "place_id" in patch:
                raw_pid = str(patch["place_id"] or "").strip()
                if not raw_pid:
                    place_id = None
                else:
                    p = self.get_place(email, raw_pid, include_visits=False)
                    place_id = p["id"] if p is not None else None

            venue_name = (
                str(patch["venue_name"]).strip()[:180]
                if "venue_name" in patch and patch["venue_name"] is not None
                else existing["venue_name"]
            )
            city = str(patch["city"]).strip()[:80] if "city" in patch and patch["city"] is not None else existing["city"]
            area = str(patch["area"]).strip()[:80] if "area" in patch and patch["area"] is not None else existing["area"]
            neighborhood = (
                str(patch["neighborhood"]).strip()[:80]
                if "neighborhood" in patch and patch["neighborhood"] is not None
                else existing["neighborhood"]
            )
            address = (
                str(patch["address"]).strip()[:260]
                if "address" in patch and patch["address"] is not None
                else existing["address"]
            )
            lat = clean_coord(patch["lat"], min_val=-90.0, max_val=90.0) if "lat" in patch else existing["lat"]
            lng = clean_coord(patch["lng"], min_val=-180.0, max_val=180.0) if "lng" in patch else existing["lng"]
            start_date = (
                clean_iso_date(patch["start_date"])
                if "start_date" in patch and patch["start_date"] is not None
                else existing["start_date"]
            )
            end_date = (
                clean_iso_date(patch["end_date"])
                if "end_date" in patch and patch["end_date"] is not None
                else existing["end_date"]
            )
            if start_date and end_date and end_date < start_date:
                end_date = start_date
            start_time = (
                clean_hhmm_time(patch["start_time"])
                if "start_time" in patch and patch["start_time"] is not None
                else existing["start_time"]
            )
            end_time = (
                clean_hhmm_time(patch["end_time"])
                if "end_time" in patch and patch["end_time"] is not None
                else existing["end_time"]
            )
            recurrence_note = (
                str(patch["recurrence_note"]).strip()[:140]
                if "recurrence_note" in patch and patch["recurrence_note"] is not None
                else existing["recurrence_note"]
            )
            ticket_deadline = (
                clean_iso_date(patch["ticket_deadline"])
                if "ticket_deadline" in patch and patch["ticket_deadline"] is not None
                else existing["ticket_deadline"]
            )
            ticket_url = (
                sanitize_http_url(patch["ticket_url"], strict=True, field_name="Ticket URL")
                if "ticket_url" in patch and patch["ticket_url"] is not None
                else existing["ticket_url"]
            )
            info_url = (
                sanitize_http_url(patch["info_url"], strict=True, field_name="Info URL")
                if "info_url" in patch and patch["info_url"] is not None
                else existing["info_url"]
            )
            cost_note = (
                str(patch["cost_note"]).strip()[:80]
                if "cost_note" in patch and patch["cost_note"] is not None
                else existing["cost_note"]
            )
            status = existing["status"]
            if "status" in patch and patch["status"] is not None:
                cand = str(patch["status"]).strip().lower()
                if cand not in EVENT_STATUSES:
                    raise ValueError(f"Invalid event status: {cand!r}")
                status = cand
            rating = (
                clean_rating(patch["rating"])
                if "rating" in patch and patch["rating"] is not None
                else existing["rating"]
            )
            wrapup_dismissed = (
                bool(patch["wrapup_dismissed"])
                if "wrapup_dismissed" in patch and patch["wrapup_dismissed"] is not None
                else bool(existing["wrapup_dismissed"])
            )
            recommended_by = (
                str(patch["recommended_by"]).strip()[:120]
                if "recommended_by" in patch and patch["recommended_by"] is not None
                else existing["recommended_by"]
            )
            description = (
                str(patch["description"]).strip()[:1000]
                if "description" in patch and patch["description"] is not None
                else existing["description"]
            )
            notes = (
                str(patch["notes"]).strip()[:2000]
                if "notes" in patch and patch["notes"] is not None
                else existing["notes"]
            )

            now = utc_now()
            conn.execute(
                """
                UPDATE events SET
                    title = ?, title_norm = ?, category = ?, tags_json = ?,
                    place_id = ?, venue_name = ?, venue_norm = ?,
                    city = ?, city_norm = ?, area = ?, area_norm = ?,
                    neighborhood = ?, neighborhood_norm = ?, address = ?,
                    lat = ?, lng = ?, start_date = ?, end_date = ?,
                    start_time = ?, end_time = ?, recurrence_note = ?,
                    ticket_deadline = ?, ticket_url = ?, info_url = ?,
                    cost_note = ?, status = ?, rating = ?, wrapup_dismissed = ?,
                    recommended_by = ?, description = ?, notes = ?, updated_at = ?
                WHERE id = ? AND user_email = ?
                """,
                (
                    title,
                    normalize_key(title),
                    category,
                    json.dumps(tags, ensure_ascii=False),
                    place_id,
                    venue_name,
                    normalize_key(venue_name),
                    city,
                    normalize_key(city),
                    area,
                    normalize_key(area),
                    neighborhood,
                    normalize_key(neighborhood),
                    address,
                    lat,
                    lng,
                    start_date,
                    end_date,
                    start_time,
                    end_time,
                    recurrence_note,
                    ticket_deadline,
                    ticket_url,
                    info_url,
                    cost_note,
                    status,
                    rating,
                    1 if wrapup_dismissed else 0,
                    recommended_by,
                    description,
                    notes,
                    now,
                    event_id,
                    email,
                ),
            )
            return self.get_event(email, event_id)

    def restore_event_snapshot(self, user_email: str, event_id: str, snapshot: dict[str, Any]) -> dict[str, Any] | None:
        email = user_email.strip().lower()
        with self.transaction():
            existing = self.get_event(email, event_id)
            if existing is None:
                return None
            return self.update_event(
                email,
                event_id,
                {
                    "title": snapshot.get("title", existing["title"]),
                    "category": snapshot.get("category", existing["category"]),
                    "tags": snapshot.get("tags", existing["tags"]),
                    "place_id": snapshot.get("place_id", ""),
                    "venue_name": snapshot.get("venue_name", ""),
                    "city": snapshot.get("city", ""),
                    "area": snapshot.get("area", ""),
                    "neighborhood": snapshot.get("neighborhood", ""),
                    "address": snapshot.get("address", ""),
                    "lat": snapshot.get("lat"),
                    "lng": snapshot.get("lng"),
                    "start_date": snapshot.get("start_date", ""),
                    "end_date": snapshot.get("end_date", ""),
                    "start_time": snapshot.get("start_time", ""),
                    "end_time": snapshot.get("end_time", ""),
                    "recurrence_note": snapshot.get("recurrence_note", ""),
                    "ticket_deadline": snapshot.get("ticket_deadline", ""),
                    "ticket_url": snapshot.get("ticket_url", ""),
                    "info_url": snapshot.get("info_url", ""),
                    "cost_note": snapshot.get("cost_note", ""),
                    "status": snapshot.get("status", "want"),
                    "rating": snapshot.get("rating", ""),
                    "wrapup_dismissed": snapshot.get("wrapup_dismissed", False),
                    "recommended_by": snapshot.get("recommended_by", ""),
                    "description": snapshot.get("description", ""),
                    "notes": snapshot.get("notes", ""),
                },
            )

    def delete_event(self, user_email: str, event_id: str) -> bool:
        email = user_email.strip().lower()
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM events WHERE user_email = ? AND id = ?",
                (email, event_id),
            )
            return cur.rowcount > 0

    def list_events(
        self,
        user_email: str,
        *,
        status: str = "",
        window: str = "all",
        month: str = "",
        city: str = "",
        area: str = "",
        neighborhood: str = "",
        category: str = "",
        tag: str = "",
        rating: str = "",
        recommended_by: str = "",
        place_id: str = "",
        q: str = "",
        lat: float | None = None,
        lng: float | None = None,
        radius_miles: float | None = None,
        today_iso: str = "",
    ) -> list[dict[str, Any]]:
        email = user_email.strip().lower()
        today = _parse_date_safe(today_iso) or date.fromisoformat(today_iso_utc())

        with self.connect() as conn:
            erows = conn.execute(
                "SELECT * FROM events WHERE user_email = ? ORDER BY CASE WHEN start_date = '' THEN '9999-12-31' ELSE start_date END ASC, start_time ASC, updated_at DESC",
                (email,),
            ).fetchall()
            prows = conn.execute("SELECT * FROM places WHERE user_email = ?", (email,)).fetchall()
            places_by_id = {pr["id"]: self._row_to_place(pr) for pr in prows}

        city_norm = normalize_key(city)
        area_norm = normalize_key(area)
        nb_norm = normalize_key(neighborhood)
        cat_norm = category.strip().lower()
        tag_norm = tag.strip().casefold()
        rating_norm = rating.strip().lower()
        rec_norm = normalize_key(recommended_by)
        q_norm = q.strip().casefold()
        c_lat = clean_coord(lat, min_val=-90.0, max_val=90.0)
        c_lng = clean_coord(lng, min_val=-180.0, max_val=180.0)
        win = (window or "all").strip().lower()

        week_end = today + timedelta(days=7)
        month_start = today.replace(day=1)
        next_month_start = (month_start + timedelta(days=32)).replace(day=1)
        next_month_end = (next_month_start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        this_month_end = next_month_start - timedelta(days=1)

        month_filter_start: date | None = None
        month_filter_end: date | None = None
        if month and re.match(r"^\d{4}-\d{2}$", month.strip()):
            try:
                y, m = int(month[:4]), int(month[5:7])
                month_filter_start = date(y, m, 1)
                month_filter_end = (month_filter_start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
            except ValueError:
                pass

        results: list[dict[str, Any]] = []
        for row in erows:
            linked = places_by_id.get(row["place_id"]) if row["place_id"] else None
            ev = self._row_to_event(row, today=today, linked_place=linked)

            if status and status != "all" and ev["status"] != status:
                continue
            if place_id and ev["place_id"] != place_id:
                continue
            if city_norm and normalize_key(ev["city"]) != city_norm:
                continue
            if area_norm and normalize_key(ev["area"]) != area_norm:
                continue
            if nb_norm and normalize_key(ev["neighborhood"]) != nb_norm:
                continue
            if cat_norm and ev["category"].lower() != cat_norm:
                continue
            if rating_norm and ev["rating"].lower() != rating_norm:
                continue
            if rec_norm and normalize_key(ev["recommended_by"]) != rec_norm:
                continue
            if tag_norm and not any(t.casefold() == tag_norm for t in ev["tags"]):
                continue
            if q_norm:
                hay = " ".join(
                    [
                        ev["title"],
                        ev["category"],
                        " ".join(ev["tags"]),
                        ev["venue_name"],
                        ev["city"],
                        ev["area"],
                        ev["neighborhood"],
                        ev["recommended_by"],
                        ev["notes"],
                        ev["recurrence_note"],
                    ]
                ).casefold()
                if q_norm not in hay:
                    continue

            s_d = _parse_date_safe(ev["start_date"])
            e_d = _parse_date_safe(ev["end_date"]) or s_d

            if month_filter_start and month_filter_end:
                if s_d is None or e_d is None:
                    continue
                if e_d < month_filter_start or s_d > month_filter_end:
                    continue

            if win == "active":
                if ev["status"] not in {"want", "ticketed"} or ev["is_past"]:
                    continue
            elif win == "this_week":
                if ev["status"] not in {"want", "ticketed"} or s_d is None or e_d is None:
                    continue
                if e_d < today or s_d > week_end:
                    continue
            elif win == "this_month":
                if ev["status"] not in {"want", "ticketed"} or s_d is None or e_d is None:
                    continue
                if e_d < today or s_d > this_month_end:
                    continue
            elif win == "next_month":
                if ev["status"] not in {"want", "ticketed"} or s_d is None or e_d is None:
                    continue
                if e_d < next_month_start or s_d > next_month_end:
                    continue
            elif win == "closing_soon":
                if not ev["closing_soon"]:
                    continue
            elif win == "needs_wrapup":
                if not ev["needs_wrapup"]:
                    continue
            elif win == "archive":
                if ev["status"] not in {"attended", "missed", "passed"} and not ev["is_past"]:
                    continue

            if c_lat is not None and c_lng is not None and ev["lat"] is not None and ev["lng"] is not None:
                dist = haversine_miles(c_lat, c_lng, float(ev["lat"]), float(ev["lng"]))
                if radius_miles is not None and dist > radius_miles:
                    continue
                ev["distance_miles"] = dist
            elif radius_miles is not None and c_lat is not None and c_lng is not None:
                continue

            results.append(ev)

        if c_lat is not None and c_lng is not None:
            results.sort(key=lambda e: (e.get("distance_miles") is None, e.get("distance_miles") or 999999.0))
        return results
