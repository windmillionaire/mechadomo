"""Now dashboard, geographic facets, taste summary, and cross-app bridge context for Radar."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.db.events import EventsMixin
from app.db.schema import (
    EVENT_CATEGORIES,
    PLACE_CATEGORIES,
    _parse_date_safe,
    normalize_key,
    today_iso_utc,
    utc_now,
)


@dataclass
class _SourceBucket:
    source_key: str
    first_label: str
    label_counts: Counter[str] = field(default_factory=Counter)
    total_saved: int = 0
    places_count: int = 0
    events_count: int = 0
    want_count: int = 0
    passed_count: int = 0
    places_want: int = 0
    events_want: int = 0
    places_passed: int = 0
    events_passed: int = 0
    great_count: int = 0
    good_count: int = 0
    meh_count: int = 0
    bad_count: int = 0
    places_great: int = 0
    places_good: int = 0
    places_meh: int = 0
    places_bad: int = 0
    events_great: int = 0
    events_good: int = 0
    events_meh: int = 0
    events_bad: int = 0
    hit_samples: list[tuple[int, str]] = field(default_factory=list)
    places_hit_samples: list[tuple[int, str]] = field(default_factory=list)
    events_hit_samples: list[tuple[int, str]] = field(default_factory=list)


class AnalyticsMixin(EventsMixin):
    """Dashboard aggregations, facets, taste summaries, and bridge payloads."""

    def get_now_dashboard(
        self,
        user_email: str,
        *,
        today_iso: str = "",
        lat: float | None = None,
        lng: float | None = None,
        radius_miles: float = 5.0,
    ) -> dict[str, Any]:
        email = user_email.strip().lower()
        today = _parse_date_safe(today_iso) or date.fromisoformat(today_iso_utc())
        eff_today = today.isoformat()

        all_events = self.list_events(email, window="all", today_iso=eff_today)
        coming_up: list[dict[str, Any]] = []
        closing_soon: list[dict[str, Any]] = []
        ticket_deadlines: list[dict[str, Any]] = []
        needs_wrapup: list[dict[str, Any]] = []

        for ev in all_events:
            if ev["needs_wrapup"]:
                needs_wrapup.append(ev)
                continue
            if ev.get("deadline_soon"):
                ticket_deadlines.append(ev)
            if ev["closing_soon"]:
                closing_soon.append(ev)
            if ev["status"] in {"want", "ticketed"} and not ev["is_past"]:
                coming_up.append(ev)

        coming_up.sort(key=lambda e: (e["start_date"] or "9999-12-31", e["start_time"] or "99:99"))
        closing_soon.sort(key=lambda e: e["days_until_end"] if e["days_until_end"] is not None else 999)
        ticket_deadlines.sort(
            key=lambda e: (
                e["days_until_deadline"] if e.get("days_until_deadline") is not None else 999,
                e["start_date"] or "9999-12-31",
            )
        )
        needs_wrapup.sort(key=lambda e: e["end_date"] or e["start_date"], reverse=True)

        nearby_places: list[dict[str, Any]] = []
        nearby_events: list[dict[str, Any]] = []
        if lat is not None and lng is not None:
            nearby_places = self.list_places(
                email,
                lat=lat,
                lng=lng,
                radius_miles=radius_miles,
            )
            nearby_places = [p for p in nearby_places if p["status"] != "passed"][:12]
            nearby_events = [
                e
                for e in self.list_events(
                    email,
                    window="active",
                    lat=lat,
                    lng=lng,
                    radius_miles=radius_miles,
                    today_iso=eff_today,
                )
            ][:8]

        all_places = self.list_places(email)
        recent_want_places = sorted(
            [p for p in all_places if p["status"] == "want"],
            key=lambda p: p.get("created_at") or "",
            reverse=True,
        )[:10]
        return {
            "today": eff_today,
            "coming_up": coming_up[:12],
            "closing_soon": closing_soon[:8],
            "ticket_deadlines": ticket_deadlines[:8],
            "needs_wrapup": needs_wrapup[:10],
            "nearby_places": nearby_places,
            "nearby_events": nearby_events,
            "recent_want_places": recent_want_places,
            "counts": {
                "places_want": sum(1 for p in all_places if p["status"] == "want"),
                "places_visited": sum(1 for p in all_places if p["status"] == "visited"),
                "places_passed": sum(1 for p in all_places if p["status"] == "passed"),
                "events_active": sum(
                    1 for e in all_events if e["status"] in {"want", "ticketed"} and not e["is_past"]
                ),
                "events_ticketed": sum(1 for e in all_events if e["status"] == "ticketed" and not e["is_past"]),
                "needs_wrapup": len(needs_wrapup),
            },
        }

    def get_facets(self, user_email: str) -> dict[str, Any]:
        email = user_email.strip().lower()
        prefs = self.get_preferences(email)
        places = self.list_places(email)
        events = self.list_events(email)

        cities: dict[str, str] = {}
        areas_by_city: dict[str, dict[str, str]] = {}
        nbs_by_city_area: dict[str, dict[str, str]] = {}
        place_tag_counts: Counter[str] = Counter()
        event_tag_counts: Counter[str] = Counter()

        def _ingest_geo(city: str, area: str, nb: str) -> None:
            c = (city or "").strip()
            a = (area or "").strip()
            n = (nb or "").strip()
            if not c:
                return
            ck = normalize_key(c)
            cities.setdefault(ck, c)
            if a:
                areas_by_city.setdefault(ck, {}).setdefault(normalize_key(a), a)
            if n:
                key = f"{ck}|{normalize_key(a)}"
                nbs_by_city_area.setdefault(key, {}).setdefault(normalize_key(n), n)
                # Also allow flat city lookup when area is omitted
                nbs_by_city_area.setdefault(f"{ck}|", {}).setdefault(normalize_key(n), n)

        if prefs["home_city"]:
            _ingest_geo(prefs["home_city"], prefs["home_area"], "")

        for p in places:
            _ingest_geo(p["city"], p["area"], p["neighborhood"])
            for t in p["tags"]:
                place_tag_counts[t] += 1
        for e in events:
            _ingest_geo(e["city"], e["area"], e["neighborhood"])
            for t in e["tags"]:
                event_tag_counts[t] += 1

        city_list = sorted(cities.values(), key=lambda x: (x.casefold() != prefs["home_city"].casefold(), x.casefold()))
        return {
            "home_city": prefs["home_city"],
            "home_area": prefs["home_area"],
            "cities": city_list,
            "areas_by_city": {
                cities[ck]: sorted(amap.values(), key=str.casefold)
                for ck, amap in areas_by_city.items()
                if ck in cities
            },
            "neighborhoods_by_scope": {
                k: sorted(nmap.values(), key=str.casefold)
                for k, nmap in nbs_by_city_area.items()
            },
            "place_categories": list(PLACE_CATEGORIES),
            "event_categories": list(EVENT_CATEGORIES),
            "place_tags": [t for t, _ in place_tag_counts.most_common(40)],
            "event_tags": [t for t, _ in event_tag_counts.most_common(40)],
        }

    def get_source_hit_rates(
        self,
        user_email: str,
        *,
        places: list[dict[str, Any]] | None = None,
        events: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Aggregate Great/Good/Meh/Bad outcomes by recommended_by source across places and events."""
        email = user_email.strip().lower()
        all_places = places if places is not None else self.list_places(email)
        all_events = events if events is not None else self.list_events(email, window="all")

        buckets: dict[str, _SourceBucket] = {}

        def _ensure_bucket(raw_source: str) -> _SourceBucket | None:
            clean = str(raw_source or "").strip()
            if not clean:
                return None
            key = normalize_key(clean)
            if not key:
                return None
            entry = buckets.get(key)
            if entry is None:
                entry = _SourceBucket(source_key=key, first_label=clean)
                buckets[key] = entry
            entry.label_counts[clean] += 1
            return entry

        for p in all_places:
            b = _ensure_bucket(str(p.get("recommended_by") or ""))
            if b is None:
                continue
            b.total_saved += 1
            b.places_count += 1
            if p.get("status") == "want":
                b.want_count += 1
                b.places_want += 1
            elif p.get("status") == "passed":
                b.passed_count += 1
                b.places_passed += 1
            rating = str(p.get("rating") or "")
            if rating == "Great":
                b.great_count += 1
                b.places_great += 1
                b.hit_samples.append((0, str(p.get("name") or "")))
                b.places_hit_samples.append((0, str(p.get("name") or "")))
            elif rating == "Good":
                b.good_count += 1
                b.places_good += 1
                b.hit_samples.append((1, str(p.get("name") or "")))
                b.places_hit_samples.append((1, str(p.get("name") or "")))
            elif rating == "Meh":
                b.meh_count += 1
                b.places_meh += 1
            elif rating == "Bad":
                b.bad_count += 1
                b.places_bad += 1

        for ev in all_events:
            b = _ensure_bucket(str(ev.get("recommended_by") or ""))
            if b is None:
                continue
            b.total_saved += 1
            b.events_count += 1
            if ev.get("status") in {"want", "ticketed"} and not ev.get("is_past"):
                b.want_count += 1
                b.events_want += 1
            elif ev.get("status") == "passed":
                b.passed_count += 1
                b.events_passed += 1
            rating = str(ev.get("rating") or "")
            if rating == "Great":
                b.great_count += 1
                b.events_great += 1
                b.hit_samples.append((0, str(ev.get("title") or "")))
                b.events_hit_samples.append((0, str(ev.get("title") or "")))
            elif rating == "Good":
                b.good_count += 1
                b.events_good += 1
                b.hit_samples.append((1, str(ev.get("title") or "")))
                b.events_hit_samples.append((1, str(ev.get("title") or "")))
            elif rating == "Meh":
                b.meh_count += 1
                b.events_meh += 1
            elif rating == "Bad":
                b.bad_count += 1
                b.events_bad += 1

        def _top_samples(samples: list[tuple[int, str]], limit: int = 3) -> list[str]:
            seen_samples: set[str] = set()
            out: list[str] = []
            for _rank, title in sorted(samples, key=lambda t: (t[0], t[1].casefold())):
                clean_t = str(title or "").strip()
                t_key = clean_t.casefold()
                if clean_t and t_key not in seen_samples:
                    seen_samples.add(t_key)
                    out.append(clean_t)
                    if len(out) >= limit:
                        break
            return out

        rows: list[dict[str, Any]] = []
        for b in buckets.values():
            top_label = b.first_label
            if b.label_counts:
                top_label = max(
                    b.label_counts.items(),
                    key=lambda kv: (kv[1], kv[0] == b.first_label),
                )[0]
            rated_count = b.great_count + b.good_count + b.meh_count + b.bad_count
            hit_count = b.great_count + b.good_count
            hit_rate_pct = round((hit_count / rated_count) * 100) if rated_count > 0 else None
            great_rate_pct = round((b.great_count / rated_count) * 100) if rated_count > 0 else None

            sample_hits = _top_samples(b.hit_samples)
            places_sample_hits = _top_samples(b.places_hit_samples)
            events_sample_hits = _top_samples(b.events_hit_samples)

            rows.append(
                {
                    "source": top_label,
                    "source_key": b.source_key,
                    "total_saved": b.total_saved,
                    "places_count": b.places_count,
                    "events_count": b.events_count,
                    "want_count": b.want_count,
                    "passed_count": b.passed_count,
                    "places_want": b.places_want,
                    "events_want": b.events_want,
                    "places_passed": b.places_passed,
                    "events_passed": b.events_passed,
                    "rated_count": rated_count,
                    "great_count": b.great_count,
                    "good_count": b.good_count,
                    "meh_count": b.meh_count,
                    "bad_count": b.bad_count,
                    "hit_count": hit_count,
                    "hit_rate_pct": hit_rate_pct,
                    "great_rate_pct": great_rate_pct,
                    "sample_hits": sample_hits,
                    "places_sample_hits": places_sample_hits,
                    "events_sample_hits": events_sample_hits,
                    "places_rated": b.places_great + b.places_good + b.places_meh + b.places_bad,
                    "places_great": b.places_great,
                    "places_good": b.places_good,
                    "places_meh": b.places_meh,
                    "places_bad": b.places_bad,
                    "events_rated": b.events_great + b.events_good + b.events_meh + b.events_bad,
                    "events_great": b.events_great,
                    "events_good": b.events_good,
                    "events_meh": b.events_meh,
                    "events_bad": b.events_bad,
                }
            )

        rows.sort(
            key=lambda r: (
                0 if r["rated_count"] > 0 else 1,
                -(r["hit_rate_pct"] if r["hit_rate_pct"] is not None else -1),
                -(r["great_rate_pct"] if r["great_rate_pct"] is not None else -1),
                -r["great_count"],
                -r["rated_count"],
                -r["total_saved"],
                r["source"].casefold(),
            )
        )
        return rows

    def build_taste_summary(self, user_email: str) -> dict[str, Any]:
        email = user_email.strip().lower()
        prefs = self.get_preferences(email)
        places = self.list_places(email)
        events = self.list_events(email)

        def _brief_place(p: dict[str, Any]) -> dict[str, Any]:
            return {
                "id": p["id"],
                "name": p["name"],
                "category": p["category"],
                "tags": p["tags"],
                "city": p["city"],
                "area": p["area"],
                "neighborhood": p["neighborhood"],
                "rating": p["rating"],
                "status": p["status"],
                "pass_reason": p["pass_reason"],
                "visit_count": p["visit_count"],
                "last_visited_at": p["last_visited_at"],
                "recommended_by": p["recommended_by"],
                "price_level": p["price_level"],
                "notes": p["notes"][:160],
            }

        def _brief_event(e: dict[str, Any]) -> dict[str, Any]:
            return {
                "id": e["id"],
                "title": e["title"],
                "category": e["category"],
                "tags": e["tags"],
                "venue_name": e["venue_name"],
                "city": e["city"],
                "area": e["area"],
                "neighborhood": e["neighborhood"],
                "start_date": e["start_date"],
                "end_date": e["end_date"],
                "status": e["status"],
                "rating": e["rating"],
                "recommended_by": e["recommended_by"],
                "notes": e["notes"][:160],
            }

        great_places = [_brief_place(p) for p in places if p["rating"] == "Great"][:25]
        good_places = [_brief_place(p) for p in places if p["rating"] == "Good"][:20]
        anti_places = [
            _brief_place(p)
            for p in places
            if p["rating"] in {"Meh", "Bad"} or p["status"] == "passed"
        ][:25]
        want_places = [_brief_place(p) for p in places if p["status"] == "want"][:60]

        great_events = [_brief_event(e) for e in events if e["rating"] == "Great"][:20]
        anti_events = [
            _brief_event(e)
            for e in events
            if e["rating"] in {"Meh", "Bad"} or e["status"] == "passed"
        ][:20]
        upcoming_events = [
            _brief_event(e)
            for e in events
            if e["status"] in {"want", "ticketed"} and not e["is_past"]
        ][:40]

        fav_tags = Counter(
            t
            for p in places
            if p["rating"] in {"Great", "Good"}
            for t in p["tags"]
        )
        fav_cats = Counter(p["category"] for p in places if p["rating"] in {"Great", "Good"})

        return {
            "preferences": prefs,
            "great_places": great_places,
            "good_places": good_places,
            "anti_places": anti_places,
            "want_places": want_places,
            "great_events": great_events,
            "anti_events": anti_events,
            "upcoming_events": upcoming_events,
            "favorite_tags": [t for t, _ in fav_tags.most_common(12)],
            "favorite_categories": [c for c, _ in fav_cats.most_common(6)],
            "source_hit_rates": self.get_source_hit_rates(email, places=places, events=events),
            "counts": {
                "total_places": len(places),
                "want_places": sum(1 for p in places if p["status"] == "want"),
                "visited_places": sum(1 for p in places if p["status"] == "visited"),
                "passed_places": sum(1 for p in places if p["status"] == "passed"),
                "total_events": len(events),
                "upcoming_events": len(upcoming_events),
                "attended_events": sum(1 for e in events if e["status"] == "attended"),
            },
        }

    def build_bridge_context(self, user_email: str, *, today_iso: str = "") -> dict[str, Any]:
        email = user_email.strip().lower()
        today = _parse_date_safe(today_iso) or date.fromisoformat(today_iso_utc())
        eff_today = today.isoformat()
        prefs = self.get_preferences(email)
        places = self.list_places(email)
        events = self.list_events(email, window="active", today_iso=eff_today)

        found = bool(places or events or prefs["home_city"])
        ticketed = [e for e in events if e["status"] == "ticketed"]
        closing = [e for e in events if e["closing_soon"]]
        want_places = [p for p in places if p["status"] == "want"]
        great_places = [p for p in places if p["rating"] == "Great"]

        highlights: list[str] = []
        if prefs["home_city"]:
            loc = f"{prefs['home_area']}, {prefs['home_city']}" if prefs["home_area"] else prefs["home_city"]
            highlights.append(f"Home base: {loc}")
        highlights.append(f"{len(want_places)} places on Want-to-Go list; {len(great_places)} rated Great.")
        if ticketed:
            highlights.append(f"{len(ticketed)} upcoming ticketed event(s).")
        if closing:
            highlights.append(f"{len(closing)} saved exhibit/run(s) closing within 14 days.")

        places_by_city: dict[str, list[dict[str, Any]]] = {}
        for p in [*want_places[:40], *great_places[:25]]:
            key = p["city"] or "Other"
            places_by_city.setdefault(key, []).append(
                {
                    "id": p["id"],
                    "name": p["name"],
                    "category": p["category"],
                    "area": p["area"],
                    "neighborhood": p["neighborhood"],
                    "status": p["status"],
                    "rating": p["rating"],
                    "tags": p["tags"],
                    "google_maps_url": p["google_maps_url"],
                }
            )

        return {
            "found": found,
            "highlights": highlights,
            "scope": {"home_city": prefs["home_city"], "as_of_date": eff_today},
            "data": {
                "home_city": prefs["home_city"],
                "home_area": prefs["home_area"],
                "upcoming_events": [
                    {
                        "id": e["id"],
                        "title": e["title"],
                        "category": e["category"],
                        "status": e["status"],
                        "start_date": e["start_date"],
                        "end_date": e["end_date"],
                        "start_time": e["start_time"],
                        "venue_name": e["venue_name"],
                        "city": e["city"],
                        "area": e["area"],
                        "neighborhood": e["neighborhood"],
                        "closing_soon": e["closing_soon"],
                        "ticket_url": e["ticket_url"],
                    }
                    for e in events[:30]
                ],
                "places_by_city": places_by_city,
            },
        }

    def export_user_data(self, user_email: str, *, today_iso: str = "") -> dict[str, Any]:
        """Export the user's places (with visit logs), events, preferences, and taste summary."""
        email = user_email.strip().lower()
        eff_today = today_iso or today_iso_utc()
        return {
            "exported_at": utc_now(),
            "user_email": email,
            "preferences": self.get_preferences(email),
            "taste_summary": self.build_taste_summary(email),
            "places": self.list_places(email, include_visits=True),
            "events": self.list_events(email, window="all", today_iso=eff_today),
        }
