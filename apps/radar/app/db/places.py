"""Places CRUD, visit logs, and geo/distance filtering for Radar."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from app.db.schema import (
    PLACE_CATEGORIES,
    PLACE_STATUSES,
    BaseRadarDB,
    _json_loads,
    clean_business_status,
    clean_category,
    clean_coord,
    clean_iso_date,
    clean_price_level,
    clean_rating,
    clean_tags,
    haversine_miles,
    new_id,
    normalize_key,
    sanitize_http_url,
    today_iso_utc,
    utc_now,
)


class PlacesMixin(BaseRadarDB):
    """Places persistence, deduplication, snapshots, and dated visit logs."""

    def list_place_visits(self, user_email: str, place_id: str) -> list[dict[str, Any]]:
        email = user_email.strip().lower()
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM place_visits
                WHERE user_email = ? AND place_id = ?
                ORDER BY visited_on DESC, created_at DESC
                """,
                (email, place_id),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "place_id": r["place_id"],
                "visited_on": r["visited_on"],
                "notes": r["notes"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def get_place(self, user_email: str, place_id: str, *, include_visits: bool = True) -> dict[str, Any] | None:
        email = user_email.strip().lower()
        today_iso = today_iso_utc()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM places WHERE user_email = ? AND id = ?",
                (email, place_id),
            ).fetchone()
            if row is None:
                return None
            counts = self._upcoming_event_counts_by_place(conn, email, today_iso)
            visits = None
            if include_visits:
                vrows = conn.execute(
                    """
                    SELECT * FROM place_visits
                    WHERE user_email = ? AND place_id = ?
                    ORDER BY visited_on DESC, created_at DESC
                    """,
                    (email, place_id),
                ).fetchall()
                visits = [
                    {
                        "id": vr["id"],
                        "place_id": vr["place_id"],
                        "visited_on": vr["visited_on"],
                        "notes": vr["notes"],
                        "created_at": vr["created_at"],
                    }
                    for vr in vrows
                ]
        return self._row_to_place(
            row,
            visits=visits,
            upcoming_events_count=counts.get(place_id, 0),
        )

    def find_matching_place(
        self,
        user_email: str,
        *,
        name: str = "",
        city: str = "",
        area: str = "",
        neighborhood: str = "",
        google_place_id: str = "",
    ) -> dict[str, Any] | None:
        email = user_email.strip().lower()
        gpid = str(google_place_id or "").strip()
        name_norm = normalize_key(name)
        city_norm = normalize_key(city)
        nb_norm = normalize_key(neighborhood)
        area_norm = normalize_key(area)

        with self.connect() as conn:
            row = None
            if gpid:
                row = conn.execute(
                    "SELECT * FROM places WHERE user_email = ? AND google_place_id = ? LIMIT 1",
                    (email, gpid),
                ).fetchone()
            if row is None and name_norm:
                if city_norm and nb_norm:
                    row = conn.execute(
                        """
                        SELECT * FROM places
                        WHERE user_email = ? AND name_norm = ? AND city_norm = ? AND neighborhood_norm = ?
                        LIMIT 1
                        """,
                        (email, name_norm, city_norm, nb_norm),
                    ).fetchone()
                if row is None and city_norm and area_norm:
                    row = conn.execute(
                        """
                        SELECT * FROM places
                        WHERE user_email = ? AND name_norm = ? AND city_norm = ? AND area_norm = ?
                        LIMIT 1
                        """,
                        (email, name_norm, city_norm, area_norm),
                    ).fetchone()
                if row is None and city_norm:
                    row = conn.execute(
                        """
                        SELECT * FROM places
                        WHERE user_email = ? AND name_norm = ? AND city_norm = ?
                        LIMIT 1
                        """,
                        (email, name_norm, city_norm),
                    ).fetchone()
                if row is None:
                    row = conn.execute(
                        "SELECT * FROM places WHERE user_email = ? AND name_norm = ? LIMIT 1",
                        (email, name_norm),
                    ).fetchone()
        if row is None:
            return None
        return self.get_place(email, row["id"], include_visits=True)

    def upsert_place(
        self,
        user_email: str,
        *,
        name: str,
        category: str = "Restaurant",
        tags: Sequence[str] | str = (),
        city: str = "",
        area: str = "",
        neighborhood: str = "",
        address: str = "",
        lat: float | None = None,
        lng: float | None = None,
        google_place_id: str = "",
        google_maps_url: str = "",
        website_url: str = "",
        price_level: str = "",
        business_status: str = "unknown",
        status: str = "want",
        rating: str = "",
        pass_reason: str = "",
        visit_count: int | None = None,
        last_visited_at: str = "",
        recommended_by: str = "",
        source: str = "manual",
        description: str = "",
        notes: str = "",
        place_id: str | None = None,
        log_visit_note: str = "",
        log_visit_date: str = "",
    ) -> tuple[dict[str, Any], bool]:
        email = user_email.strip().lower()
        clean_name = str(name or "").strip()[:180]
        if not clean_name:
            raise ValueError("Place name is required.")

        clean_status = str(status or "want").strip().lower()
        if clean_status not in PLACE_STATUSES:
            clean_status = "want"

        c_cat = clean_category(category, PLACE_CATEGORIES, "Restaurant")
        c_tags = clean_tags(tags)
        c_city = str(city or "").strip()[:80]
        c_area = str(area or "").strip()[:80]
        c_nb = str(neighborhood or "").strip()[:80]
        c_addr = str(address or "").strip()[:260]
        c_lat = clean_coord(lat, min_val=-90.0, max_val=90.0)
        c_lng = clean_coord(lng, min_val=-180.0, max_val=180.0)
        c_gpid = str(google_place_id or "").strip()[:160]
        c_maps = sanitize_http_url(google_maps_url, field_name="Google Maps URL")
        c_web = sanitize_http_url(website_url, field_name="Website URL")
        c_price = clean_price_level(price_level)
        c_bstatus = clean_business_status(business_status)
        c_rating = clean_rating(rating)
        c_pass_reason = str(pass_reason or "").strip()[:240]
        c_rec_by = str(recommended_by or "").strip()[:120]
        c_src = str(source or "manual").strip()[:40] or "manual"
        c_desc = str(description or "").strip()[:1000]
        c_notes = str(notes or "").strip()[:2000]
        c_last_vis = clean_iso_date(last_visited_at)

        now = utc_now()
        today_iso = today_iso_utc()
        with self.transaction() as conn:
            existing = None
            if place_id:
                existing = self.get_place(email, place_id, include_visits=True)
            if existing is None:
                existing = self.find_matching_place(
                    email,
                    name=clean_name,
                    city=c_city,
                    area=c_area,
                    neighborhood=c_nb,
                    google_place_id=c_gpid,
                )

            if existing is not None:
                pid = existing["id"]
                merged_tags = clean_tags([*existing["tags"], *c_tags]) if c_tags else existing["tags"]
                final_city = c_city or existing["city"]
                final_area = c_area or existing["area"]
                final_nb = c_nb or existing["neighborhood"]
                final_addr = c_addr or existing["address"]
                final_lat = c_lat if c_lat is not None else existing["lat"]
                final_lng = c_lng if c_lng is not None else existing["lng"]
                final_gpid = c_gpid or existing["google_place_id"]
                final_maps = c_maps or existing["google_maps_url"]
                final_web = c_web or existing["website_url"]
                final_price = c_price or existing["price_level"]
                final_bstatus = c_bstatus if c_bstatus != "unknown" else existing["business_status"]
                final_rating = c_rating or existing["rating"]
                final_pass_reason = c_pass_reason or existing["pass_reason"]
                final_rec_by = c_rec_by or existing["recommended_by"]
                final_desc = c_desc or existing["description"]
                final_notes = c_notes or existing["notes"]
                final_vcount = int(existing["visit_count"] or 0)
                if visit_count is not None:
                    final_vcount = max(0, int(visit_count))
                final_last_vis = c_last_vis or existing["last_visited_at"]

                conn.execute(
                    """
                    UPDATE places SET
                        name = ?, name_norm = ?, category = ?, tags_json = ?,
                        city = ?, city_norm = ?, area = ?, area_norm = ?,
                        neighborhood = ?, neighborhood_norm = ?, address = ?,
                        lat = ?, lng = ?, google_place_id = ?, google_maps_url = ?,
                        website_url = ?, price_level = ?, business_status = ?,
                        status = ?, rating = ?, pass_reason = ?,
                        visit_count = ?, last_visited_at = ?,
                        recommended_by = ?, description = ?, notes = ?, updated_at = ?
                    WHERE id = ? AND user_email = ?
                    """,
                    (
                        clean_name,
                        normalize_key(clean_name),
                        c_cat,
                        json.dumps(merged_tags, ensure_ascii=False),
                        final_city,
                        normalize_key(final_city),
                        final_area,
                        normalize_key(final_area),
                        final_nb,
                        normalize_key(final_nb),
                        final_addr,
                        final_lat,
                        final_lng,
                        final_gpid,
                        final_maps,
                        final_web,
                        final_price,
                        final_bstatus,
                        clean_status,
                        final_rating,
                        final_pass_reason,
                        final_vcount,
                        final_last_vis,
                        final_rec_by,
                        final_desc,
                        final_notes,
                        now,
                        pid,
                        email,
                    ),
                )
                if log_visit_note or log_visit_date:
                    self.add_place_visit(
                        email,
                        pid,
                        visited_on=log_visit_date or today_iso,
                        notes=log_visit_note,
                    )
                updated = self.get_place(email, pid, include_visits=True)
                assert updated is not None
                return updated, False

            pid = place_id or new_id("plc")
            has_explicit_visit = bool(log_visit_note or log_visit_date)
            init_vcount = int(visit_count) if visit_count is not None else (1 if has_explicit_visit else 0)
            init_last_vis = c_last_vis or (clean_iso_date(log_visit_date) or (today_iso if log_visit_note else ""))
            conn.execute(
                """
                INSERT INTO places (
                    id, user_email, name, name_norm, category, tags_json,
                    city, city_norm, area, area_norm, neighborhood, neighborhood_norm,
                    address, lat, lng, google_place_id, google_maps_url, website_url,
                    price_level, business_status, status, rating, pass_reason,
                    visit_count, last_visited_at, recommended_by, source, description, notes,
                    created_at, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?,
                    ?, ?
                )
                """,
                (
                    pid,
                    email,
                    clean_name,
                    normalize_key(clean_name),
                    c_cat,
                    json.dumps(c_tags, ensure_ascii=False),
                    c_city,
                    normalize_key(c_city),
                    c_area,
                    normalize_key(c_area),
                    c_nb,
                    normalize_key(c_nb),
                    c_addr,
                    c_lat,
                    c_lng,
                    c_gpid,
                    c_maps,
                    c_web,
                    c_price,
                    c_bstatus,
                    clean_status,
                    c_rating,
                    c_pass_reason,
                    init_vcount,
                    init_last_vis,
                    c_rec_by,
                    c_src,
                    c_desc,
                    c_notes,
                    now,
                    now,
                ),
            )
            if log_visit_note or log_visit_date:
                self.add_place_visit(
                    email,
                    pid,
                    visited_on=log_visit_date or today_iso,
                    notes=log_visit_note,
                    increment_count=False,
                )
            created = self.get_place(email, pid, include_visits=True)
            assert created is not None
            return created, True

    def update_place(self, user_email: str, place_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        email = user_email.strip().lower()
        with self.transaction() as conn:
            existing = self.get_place(email, place_id, include_visits=True)
            if existing is None:
                return None

            name = str(patch["name"]).strip()[:180] if "name" in patch and patch["name"] is not None else existing["name"]
            if not name:
                raise ValueError("Place name cannot be empty.")
            category = (
                clean_category(patch["category"], PLACE_CATEGORIES, existing["category"])
                if "category" in patch and patch["category"] is not None
                else existing["category"]
            )
            tags = clean_tags(patch["tags"]) if "tags" in patch and patch["tags"] is not None else existing["tags"]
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
            google_place_id = (
                str(patch["google_place_id"]).strip()[:160]
                if "google_place_id" in patch and patch["google_place_id"] is not None
                else existing["google_place_id"]
            )
            google_maps_url = (
                sanitize_http_url(patch["google_maps_url"], strict=True, field_name="Google Maps URL")
                if "google_maps_url" in patch and patch["google_maps_url"] is not None
                else existing["google_maps_url"]
            )
            website_url = (
                sanitize_http_url(patch["website_url"], strict=True, field_name="Website URL")
                if "website_url" in patch and patch["website_url"] is not None
                else existing["website_url"]
            )
            price_level = (
                clean_price_level(patch["price_level"])
                if "price_level" in patch and patch["price_level"] is not None
                else existing["price_level"]
            )
            business_status = (
                clean_business_status(patch["business_status"])
                if "business_status" in patch and patch["business_status"] is not None
                else existing["business_status"]
            )
            status = existing["status"]
            if "status" in patch and patch["status"] is not None:
                cand = str(patch["status"]).strip().lower()
                if cand not in PLACE_STATUSES:
                    raise ValueError(f"Invalid place status: {cand!r}")
                status = cand
            rating = (
                clean_rating(patch["rating"])
                if "rating" in patch and patch["rating"] is not None
                else existing["rating"]
            )
            pass_reason = (
                str(patch["pass_reason"]).strip()[:240]
                if "pass_reason" in patch and patch["pass_reason"] is not None
                else existing["pass_reason"]
            )
            visit_count = (
                max(0, int(patch["visit_count"]))
                if "visit_count" in patch and patch["visit_count"] is not None
                else int(existing["visit_count"] or 0)
            )
            last_visited_at = (
                clean_iso_date(patch["last_visited_at"])
                if "last_visited_at" in patch and patch["last_visited_at"] is not None
                else existing["last_visited_at"]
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
                UPDATE places SET
                    name = ?, name_norm = ?, category = ?, tags_json = ?,
                    city = ?, city_norm = ?, area = ?, area_norm = ?,
                    neighborhood = ?, neighborhood_norm = ?, address = ?,
                    lat = ?, lng = ?, google_place_id = ?, google_maps_url = ?,
                    website_url = ?, price_level = ?, business_status = ?,
                    status = ?, rating = ?, pass_reason = ?,
                    visit_count = ?, last_visited_at = ?,
                    recommended_by = ?, description = ?, notes = ?, updated_at = ?
                WHERE id = ? AND user_email = ?
                """,
                (
                    name,
                    normalize_key(name),
                    category,
                    json.dumps(tags, ensure_ascii=False),
                    city,
                    normalize_key(city),
                    area,
                    normalize_key(area),
                    neighborhood,
                    normalize_key(neighborhood),
                    address,
                    lat,
                    lng,
                    google_place_id,
                    google_maps_url,
                    website_url,
                    price_level,
                    business_status,
                    status,
                    rating,
                    pass_reason,
                    visit_count,
                    last_visited_at,
                    recommended_by,
                    description,
                    notes,
                    now,
                    place_id,
                    email,
                ),
            )
            return self.get_place(email, place_id, include_visits=True)

    def restore_place_snapshot(self, user_email: str, place_id: str, snapshot: dict[str, Any]) -> dict[str, Any] | None:
        email = user_email.strip().lower()
        with self.transaction():
            existing = self.get_place(email, place_id, include_visits=True)
            if existing is None:
                return None
            return self.update_place(
                email,
                place_id,
                {
                    "name": snapshot.get("name", existing["name"]),
                    "category": snapshot.get("category", existing["category"]),
                    "tags": snapshot.get("tags", existing["tags"]),
                    "city": snapshot.get("city", existing["city"]),
                    "area": snapshot.get("area", existing["area"]),
                    "neighborhood": snapshot.get("neighborhood", existing["neighborhood"]),
                    "address": snapshot.get("address", existing["address"]),
                    "lat": snapshot.get("lat"),
                    "lng": snapshot.get("lng"),
                    "google_place_id": snapshot.get("google_place_id", ""),
                    "google_maps_url": snapshot.get("google_maps_url", ""),
                    "website_url": snapshot.get("website_url", ""),
                    "price_level": snapshot.get("price_level", ""),
                    "business_status": snapshot.get("business_status", "unknown"),
                    "status": snapshot.get("status", "want"),
                    "rating": snapshot.get("rating", ""),
                    "pass_reason": snapshot.get("pass_reason", ""),
                    "visit_count": snapshot.get("visit_count", 0),
                    "last_visited_at": snapshot.get("last_visited_at", ""),
                    "recommended_by": snapshot.get("recommended_by", ""),
                    "description": snapshot.get("description", ""),
                    "notes": snapshot.get("notes", ""),
                },
            )

    def delete_place(self, user_email: str, place_id: str) -> bool:
        email = user_email.strip().lower()
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM places WHERE user_email = ? AND id = ?",
                (email, place_id),
            )
            return cur.rowcount > 0

    def add_place_visit(
        self,
        user_email: str,
        place_id: str,
        *,
        visited_on: str = "",
        notes: str = "",
        rating: str | None = None,
        increment_count: bool = True,
    ) -> tuple[dict[str, Any], dict[str, Any]] | None:
        email = user_email.strip().lower()
        with self.transaction() as conn:
            place = self.get_place(email, place_id, include_visits=True)
            if place is None:
                return None
            v_date = clean_iso_date(visited_on) or today_iso_utc()
            v_notes = str(notes or "").strip()[:1000]
            vid = new_id("vis")
            now = utc_now()

            new_count = int(place["visit_count"] or 0) + (1 if increment_count else 0)
            if new_count < 1:
                new_count = 1
            new_last = max(place["last_visited_at"] or "", v_date)
            new_rating = clean_rating(rating) if rating is not None and str(rating).strip() else place["rating"]

            conn.execute(
                """
                INSERT INTO place_visits (id, place_id, user_email, visited_on, notes, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (vid, place_id, email, v_date, v_notes, now),
            )
            conn.execute(
                """
                UPDATE places
                SET status = 'visited',
                    rating = ?,
                    visit_count = ?,
                    last_visited_at = ?,
                    updated_at = ?
                WHERE id = ? AND user_email = ?
                """,
                (new_rating, new_count, new_last, now, place_id, email),
            )

            updated_place = self.get_place(email, place_id, include_visits=True)
            assert updated_place is not None
            visit_obj = {
                "id": vid,
                "place_id": place_id,
                "visited_on": v_date,
                "notes": v_notes,
                "created_at": now,
            }
            return updated_place, visit_obj

    def delete_place_visit(self, user_email: str, place_id: str, visit_id: str) -> dict[str, Any] | None:
        email = user_email.strip().lower()
        now = utc_now()
        with self.transaction() as conn:
            place = self.get_place(email, place_id, include_visits=True)
            if place is None:
                return None
            cur = conn.execute(
                "DELETE FROM place_visits WHERE id = ? AND place_id = ? AND user_email = ?",
                (visit_id, place_id, email),
            )
            if cur.rowcount == 0:
                return place
            rem = conn.execute(
                "SELECT visited_on FROM place_visits WHERE place_id = ? AND user_email = ? ORDER BY visited_on DESC",
                (place_id, email),
            ).fetchall()
            new_count = max(len(rem), max(0, int(place["visit_count"] or 0) - 1))
            new_last = str(rem[0]["visited_on"]) if rem else place["last_visited_at"]
            conn.execute(
                "UPDATE places SET visit_count = ?, last_visited_at = ?, updated_at = ? WHERE id = ? AND user_email = ?",
                (new_count, new_last, now, place_id, email),
            )
            return self.get_place(email, place_id, include_visits=True)

    def list_places(
        self,
        user_email: str,
        *,
        status: str = "",
        city: str = "",
        area: str = "",
        neighborhood: str = "",
        category: str = "",
        tag: str = "",
        rating: str = "",
        recommended_by: str = "",
        q: str = "",
        lat: float | None = None,
        lng: float | None = None,
        radius_miles: float | None = None,
        include_visits: bool = False,
    ) -> list[dict[str, Any]]:
        email = user_email.strip().lower()
        today_iso = today_iso_utc()
        clauses = ["user_email = ?"]
        params: list[Any] = [email]

        if status and status != "all":
            if status in PLACE_STATUSES:
                clauses.append("status = ?")
                params.append(status)
        if city:
            clauses.append("city_norm = ?")
            params.append(normalize_key(city))
        if area:
            clauses.append("area_norm = ?")
            params.append(normalize_key(area))
        if neighborhood:
            clauses.append("neighborhood_norm = ?")
            params.append(normalize_key(neighborhood))
        if category:
            clauses.append("LOWER(category) = ?")
            params.append(category.strip().lower())
        if rating:
            clauses.append("LOWER(rating) = ?")
            params.append(rating.strip().lower())

        sql = f"SELECT * FROM places WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC"
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            counts = self._upcoming_event_counts_by_place(conn, email, today_iso)
            visits_by_place: dict[str, list[dict[str, Any]]] = {}
            if include_visits and rows:
                vrows = conn.execute(
                    "SELECT * FROM place_visits WHERE user_email = ? ORDER BY visited_on DESC, created_at DESC",
                    (email,),
                ).fetchall()
                for vr in vrows:
                    visits_by_place.setdefault(vr["place_id"], []).append(
                        {
                            "id": vr["id"],
                            "place_id": vr["place_id"],
                            "visited_on": vr["visited_on"],
                            "notes": vr["notes"],
                            "created_at": vr["created_at"],
                        }
                    )

        tag_norm = tag.strip().casefold()
        rec_norm = normalize_key(recommended_by)
        q_norm = q.strip().casefold()
        c_lat = clean_coord(lat, min_val=-90.0, max_val=90.0)
        c_lng = clean_coord(lng, min_val=-180.0, max_val=180.0)

        results: list[dict[str, Any]] = []
        for row in rows:
            tags = _json_loads(row["tags_json"], [])
            if tag_norm and not any(t.casefold() == tag_norm for t in tags):
                continue
            if rec_norm and normalize_key(row["recommended_by"]) != rec_norm:
                continue
            if q_norm:
                haystack = " ".join(
                    [
                        row["name"],
                        row["category"],
                        " ".join(tags),
                        row["city"],
                        row["area"],
                        row["neighborhood"],
                        row["address"],
                        row["recommended_by"],
                        row["pass_reason"],
                        row["notes"],
                    ]
                ).casefold()
                if q_norm not in haystack:
                    continue
            dist: float | None = None
            if c_lat is not None and c_lng is not None and row["lat"] is not None and row["lng"] is not None:
                dist = haversine_miles(c_lat, c_lng, float(row["lat"]), float(row["lng"]))
                if radius_miles is not None and dist > radius_miles:
                    continue
            elif radius_miles is not None and c_lat is not None and c_lng is not None:
                continue

            results.append(
                self._row_to_place(
                    row,
                    visits=visits_by_place.get(row["id"], []) if include_visits else None,
                    upcoming_events_count=counts.get(row["id"], 0),
                    distance_miles=dist,
                )
            )

        if c_lat is not None and c_lng is not None:
            results.sort(key=lambda p: (p.get("distance_miles") is None, p.get("distance_miles") or 999999.0))
        return results
