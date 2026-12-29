"""SQLite WAL persistence layer for Radar: places, visit logs, events, preferences & AI Scout."""

from __future__ import annotations

import json
import math
import re
import secrets
import sqlite3
from collections import Counter
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

PLACE_CATEGORIES: tuple[str, ...] = (
    "Restaurant",
    "Cafe & Bakery",
    "Bar & Nightlife",
    "Museum & Art",
    "Park & Outdoors",
    "Shop & Market",
    "Venue & Theater",
    "Other",
)

EVENT_CATEGORIES: tuple[str, ...] = (
    "Concert & Music",
    "Exhibit & Art",
    "Film & Theater",
    "Food & Pop-up",
    "Talk & Class",
    "Festival & Market",
    "Sports & Outdoors",
    "Other",
)

PLACE_STATUSES: tuple[str, ...] = ("want", "visited", "passed")
EVENT_STATUSES: tuple[str, ...] = ("want", "ticketed", "attended", "missed", "passed")
VALID_RATINGS: tuple[str, ...] = ("Great", "Good", "Meh", "Bad")
VALID_PRICE_LEVELS: tuple[str, ...] = ("$", "$$", "$$$", "$$$$")
VALID_BUSINESS_STATUSES: tuple[str, ...] = (
    "open",
    "temporarily_closed",
    "permanently_closed",
    "unknown",
)

MODEL_PRICING_PER_1M: tuple[tuple[str, tuple[float, float, float]], ...] = (
    ("gemini-4-carbon", (4.00, 20.00, 0.20)),
    ("gemini-4-neon", (3.00, 15.00, 0.15)),
    ("gemini-helium", (0.30, 1.50, 0.03)),
    ("gemini-4-helium", (0.30, 1.50, 0.03)),
    ("gemini-4-hydrogen", (1.50, 7.50, 0.075)),
    ("gemini-2.5-flash", (0.30, 2.50, 0.03)),
)

_NORM_RE = re.compile(r"[^a-z0-9]+")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME_RE = re.compile(r"^\d{2}:\d{2}$")


def estimate_cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int = 0,
) -> float:
    low = (model or "").lower()
    in_rate, out_rate, cache_rate = (1.50, 7.50, 0.075)
    for prefix, rates in MODEL_PRICING_PER_1M:
        if low.startswith(prefix):
            in_rate, out_rate, cache_rate = rates
            break
    billable_in = max(0, int(input_tokens or 0) - int(cached_tokens or 0))
    return round(
        (billable_in / 1_000_000.0) * in_rate
        + (max(0, int(cached_tokens or 0)) / 1_000_000.0) * cache_rate
        + (max(0, int(output_tokens or 0)) / 1_000_000.0) * out_rate,
        6,
    )


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def today_iso_utc() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


def normalize_key(text: str) -> str:
    return _NORM_RE.sub(" ", str(text or "").strip().casefold()).strip()


def sanitize_http_url(
    raw: Any,
    *,
    strict: bool = False,
    field_name: str = "URL",
) -> str:
    cleaned = str(raw or "").strip()
    if not cleaned:
        return ""
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() in {"http", "https"} and bool(parsed.netloc):
        return cleaned[:1000]
    if strict:
        raise ValueError(f"{field_name} must use an http:// or https:// URL.")
    return ""


def clean_tags(raw: Any, *, max_items: int = 12) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        items = [part.strip() for part in re.split(r"[,;/|]", raw) if part.strip()]
    elif isinstance(raw, (list, tuple, set)):
        items = [str(x).strip() for x in raw if str(x).strip()]
    else:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        key = item.casefold()
        if key not in seen:
            seen.add(key)
            out.append(item[:50])
    return out[:max_items]


def clean_rating(raw: Any) -> str:
    val = str(raw or "").strip()
    if not val:
        return ""
    lookup = {r.casefold(): r for r in VALID_RATINGS}
    return lookup.get(val.casefold(), "")


def clean_price_level(raw: Any) -> str:
    val = str(raw or "").strip()
    if val in VALID_PRICE_LEVELS:
        return val
    mapping = {
        "1": "$",
        "2": "$$",
        "3": "$$$",
        "4": "$$$$",
        "price_level_inexpensive": "$",
        "price_level_moderate": "$$",
        "price_level_expensive": "$$$",
        "price_level_very_expensive": "$$$$",
        "free": "$",
    }
    return mapping.get(val.lower(), "")


def clean_business_status(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    if val in VALID_BUSINESS_STATUSES:
        return val
    mapping = {
        "operational": "open",
        "closed_temporarily": "temporarily_closed",
        "closed_permanently": "permanently_closed",
    }
    return mapping.get(val, "unknown")


def clean_category(raw: Any, allowed: tuple[str, ...], default: str) -> str:
    val = str(raw or "").strip()
    if not val:
        return default
    lookup = {c.casefold(): c for c in allowed}
    if val.casefold() in lookup:
        return lookup[val.casefold()]
    low = val.casefold()
    # Friendly alias matching for AI/Autofill inputs
    if allowed is PLACE_CATEGORIES:
        if any(k in low for k in ("food", "dining", "bistro", "diner", "eatery", "ramen", "pizza", "taco", "jamaican", "caribbean", "restaurant", "steak", "sushi", "noodle")):
            return "Restaurant"
        if any(k in low for k in ("cafe", "coffee", "bakery", "pastry", "tea", "espresso", "dessert", "ice cream")):
            return "Cafe & Bakery"
        if any(k in low for k in ("bar", "pub", "cocktail", "wine", "brewery", "club", "lounge", "nightlife")):
            return "Bar & Nightlife"
        if any(k in low for k in ("museum", "gallery", "art", "exhibition", "cultural")):
            return "Museum & Art"
        if any(k in low for k in ("park", "garden", "trail", "beach", "outdoor", "botanic", "hike")):
            return "Park & Outdoors"
        if any(k in low for k in ("shop", "store", "book", "market", "record", "boutique", "vintage")):
            return "Shop & Market"
        if any(k in low for k in ("venue", "theater", "theatre", "cinema", "jazz", "hall", "stage", "comedy")):
            return "Venue & Theater"
    else:
        if any(k in low for k in ("concert", "music", "gig", "show", "jazz", "dj", "band", "symphony", "opera")):
            return "Concert & Music"
        if any(k in low for k in ("exhibit", "art", "gallery", "museum", "retrospective", "installation")):
            return "Exhibit & Art"
        if any(k in low for k in ("film", "movie", "screening", "theater", "theatre", "play", "comedy", "dance", "broadway")):
            return "Film & Theater"
        if any(k in low for k in ("food", "pop-up", "popup", "tasting", "supper", "dinner", "wine", "beer")):
            return "Food & Pop-up"
        if any(k in low for k in ("talk", "lecture", "class", "workshop", "reading", "author", "panel")):
            return "Talk & Class"
        if any(k in low for k in ("festival", "fair", "market", "street", "parade", "block party")):
            return "Festival & Market"
        if any(k in low for k in ("sport", "game", "match", "run", "race", "hike", "outdoor")):
            return "Sports & Outdoors"
    return default


def clean_iso_date(raw: Any) -> str:
    val = str(raw or "").strip()[:10]
    if not val or not _DATE_RE.match(val):
        return ""
    try:
        date.fromisoformat(val)
    except ValueError:
        return ""
    return val


def clean_hhmm_time(raw: Any) -> str:
    val = str(raw or "").strip()[:5]
    if not val or not _TIME_RE.match(val):
        return ""
    hh, mm = int(val[:2]), int(val[3:5])
    if 0 <= hh <= 23 and 0 <= mm <= 59:
        return val
    return ""


def clean_coord(raw: Any, *, min_val: float, max_val: float) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        num = float(raw)
    except (TypeError, ValueError):
        return None
    if math.isnan(num) or math.isinf(num) or not (min_val <= num <= max_val):
        return None
    return round(num, 6)


def haversine_miles(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance in statute miles between two WGS84 points."""
    r = 3958.7613
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return round(2.0 * r * math.asin(min(1.0, math.sqrt(a))), 2)


def _json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        val = json.loads(raw)
        return val if isinstance(val, type(default)) else default
    except (TypeError, ValueError):
        return default


def _parse_date_safe(iso: str) -> date | None:
    if not iso:
        return None
    try:
        return date.fromisoformat(iso[:10])
    except ValueError:
        return None


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS places (
    id TEXT PRIMARY KEY,
    user_email TEXT NOT NULL,
    name TEXT NOT NULL,
    name_norm TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'Restaurant',
    tags_json TEXT NOT NULL DEFAULT '[]',
    city TEXT NOT NULL DEFAULT '',
    city_norm TEXT NOT NULL DEFAULT '',
    area TEXT NOT NULL DEFAULT '',
    area_norm TEXT NOT NULL DEFAULT '',
    neighborhood TEXT NOT NULL DEFAULT '',
    neighborhood_norm TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    lat REAL,
    lng REAL,
    google_place_id TEXT NOT NULL DEFAULT '',
    google_maps_url TEXT NOT NULL DEFAULT '',
    website_url TEXT NOT NULL DEFAULT '',
    price_level TEXT NOT NULL DEFAULT '',
    business_status TEXT NOT NULL DEFAULT 'unknown',
    status TEXT NOT NULL DEFAULT 'want' CHECK (status IN ('want', 'visited', 'passed')),
    rating TEXT NOT NULL DEFAULT '',
    pass_reason TEXT NOT NULL DEFAULT '',
    visit_count INTEGER NOT NULL DEFAULT 0,
    last_visited_at TEXT NOT NULL DEFAULT '',
    recommended_by TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual',
    description TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_places_user_status
    ON places(user_email, status, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_places_user_geo
    ON places(user_email, city_norm, area_norm, neighborhood_norm);

CREATE INDEX IF NOT EXISTS idx_places_google_id
    ON places(user_email, google_place_id);

CREATE TABLE IF NOT EXISTS place_visits (
    id TEXT PRIMARY KEY,
    place_id TEXT NOT NULL REFERENCES places(id) ON DELETE CASCADE,
    user_email TEXT NOT NULL,
    visited_on TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_place_visits_place
    ON place_visits(place_id, visited_on DESC, created_at DESC);

CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    user_email TEXT NOT NULL,
    title TEXT NOT NULL,
    title_norm TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'Exhibit & Art',
    tags_json TEXT NOT NULL DEFAULT '[]',
    place_id TEXT DEFAULT NULL REFERENCES places(id) ON DELETE SET NULL,
    venue_name TEXT NOT NULL DEFAULT '',
    venue_norm TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    city_norm TEXT NOT NULL DEFAULT '',
    area TEXT NOT NULL DEFAULT '',
    area_norm TEXT NOT NULL DEFAULT '',
    neighborhood TEXT NOT NULL DEFAULT '',
    neighborhood_norm TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    lat REAL,
    lng REAL,
    start_date TEXT NOT NULL DEFAULT '',
    end_date TEXT NOT NULL DEFAULT '',
    start_time TEXT NOT NULL DEFAULT '',
    end_time TEXT NOT NULL DEFAULT '',
    recurrence_note TEXT NOT NULL DEFAULT '',
    ticket_deadline TEXT NOT NULL DEFAULT '',
    ticket_url TEXT NOT NULL DEFAULT '',
    info_url TEXT NOT NULL DEFAULT '',
    cost_note TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'want' CHECK (status IN ('want', 'ticketed', 'attended', 'missed', 'passed')),
    rating TEXT NOT NULL DEFAULT '',
    wrapup_dismissed INTEGER NOT NULL DEFAULT 0,
    recommended_by TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual',
    description TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_user_status_date
    ON events(user_email, status, start_date, end_date);

CREATE INDEX IF NOT EXISTS idx_events_place
    ON events(user_email, place_id);

CREATE TABLE IF NOT EXISTS user_preferences (
    user_email TEXT PRIMARY KEY,
    home_city TEXT NOT NULL DEFAULT '',
    home_area TEXT NOT NULL DEFAULT '',
    favorite_areas_json TEXT NOT NULL DEFAULT '[]',
    taste_notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS discover_history (
    id TEXT PRIMARY KEY,
    user_email TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('place', 'event')),
    title TEXT NOT NULL DEFAULT '',
    query TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    area TEXT NOT NULL DEFAULT '',
    neighborhood TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    items_json TEXT NOT NULL DEFAULT '[]',
    refinement_chips_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_discover_history_user
    ON discover_history(user_email, kind, created_at DESC);

CREATE TABLE IF NOT EXISTS chat_threads (
    id TEXT PRIMARY KEY,
    user_email TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT 'AI Scout',
    conversation_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chat_threads_user
    ON chat_threads(user_email, updated_at DESC);

CREATE TABLE IF NOT EXISTS chat_messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES chat_threads(id) ON DELETE CASCADE,
    user_email TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    proposals_json TEXT NOT NULL DEFAULT '[]',
    tool_trace_json TEXT NOT NULL DEFAULT '[]',
    model TEXT NOT NULL DEFAULT '',
    usage_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chat_messages_thread
    ON chat_messages(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS usage_events (
    id TEXT PRIMARY KEY,
    user_email TEXT NOT NULL,
    workflow TEXT NOT NULL DEFAULT 'chat',
    model TEXT NOT NULL DEFAULT '',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_usage_user_created
    ON usage_events(user_email, created_at DESC);
"""


class RadarDB:
    """SQLite WAL database backing Radar."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 30000;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)
            for table in ("places", "events"):
                cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
                if "description" not in cols:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN description TEXT NOT NULL DEFAULT ''")

    # ── Serialization Helpers ────────────────────────────────────────────────

    def _row_to_place(
        self,
        row: sqlite3.Row,
        *,
        visits: list[dict[str, Any]] | None = None,
        upcoming_events_count: int = 0,
        distance_miles: float | None = None,
    ) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": row["id"],
            "name": row["name"],
            "category": row["category"],
            "tags": _json_loads(row["tags_json"], []),
            "city": row["city"],
            "area": row["area"],
            "neighborhood": row["neighborhood"],
            "address": row["address"],
            "lat": row["lat"],
            "lng": row["lng"],
            "google_place_id": row["google_place_id"],
            "google_maps_url": row["google_maps_url"],
            "website_url": row["website_url"],
            "price_level": row["price_level"],
            "business_status": row["business_status"],
            "status": row["status"],
            "rating": row["rating"],
            "pass_reason": row["pass_reason"],
            "visit_count": int(row["visit_count"] or 0),
            "last_visited_at": row["last_visited_at"],
            "recommended_by": row["recommended_by"],
            "source": row["source"],
            "description": row["description"],
            "notes": row["notes"],
            "upcoming_events_count": int(upcoming_events_count or 0),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if visits is not None:
            out["visits"] = visits
        if distance_miles is not None:
            out["distance_miles"] = distance_miles
        return out

    def _row_to_event(
        self,
        row: sqlite3.Row,
        *,
        today: date,
        linked_place: dict[str, Any] | None = None,
        distance_miles: float | None = None,
    ) -> dict[str, Any]:
        start_iso = row["start_date"] or ""
        end_iso = row["end_date"] or ""
        start_d = _parse_date_safe(start_iso)
        end_d = _parse_date_safe(end_iso) or start_d

        is_multi_day = bool(start_d and end_d and end_d > start_d)
        is_ongoing = bool(start_d and end_d and start_d <= today <= end_d and is_multi_day)
        days_until_start = (start_d - today).days if start_d else None
        days_until_end = (end_d - today).days if end_d else None
        is_past = bool(end_d and end_d < today)
        closing_soon = bool(
            is_multi_day
            and end_d is not None
            and not is_past
            and days_until_end is not None
            and 0 <= days_until_end <= 14
            and row["status"] in {"want", "ticketed"}
        )
        needs_wrapup = bool(
            is_past
            and row["status"] in {"want", "ticketed"}
            and not int(row["wrapup_dismissed"] or 0)
        )

        # Effective geo inherits from linked place if unset on event
        city = row["city"] or (linked_place["city"] if linked_place else "")
        area = row["area"] or (linked_place["area"] if linked_place else "")
        neighborhood = row["neighborhood"] or (linked_place["neighborhood"] if linked_place else "")
        address = row["address"] or (linked_place["address"] if linked_place else "")
        lat = row["lat"] if row["lat"] is not None else (linked_place["lat"] if linked_place else None)
        lng = row["lng"] if row["lng"] is not None else (linked_place["lng"] if linked_place else None)
        venue_name = row["venue_name"] or (linked_place["name"] if linked_place else "")

        out: dict[str, Any] = {
            "id": row["id"],
            "title": row["title"],
            "category": row["category"],
            "tags": _json_loads(row["tags_json"], []),
            "place_id": row["place_id"] or "",
            "venue_name": venue_name,
            "city": city,
            "area": area,
            "neighborhood": neighborhood,
            "address": address,
            "lat": lat,
            "lng": lng,
            "start_date": start_iso,
            "end_date": end_iso,
            "start_time": row["start_time"],
            "end_time": row["end_time"],
            "recurrence_note": row["recurrence_note"],
            "ticket_deadline": row["ticket_deadline"],
            "ticket_url": row["ticket_url"],
            "info_url": row["info_url"],
            "cost_note": row["cost_note"],
            "status": row["status"],
            "rating": row["rating"],
            "wrapup_dismissed": bool(row["wrapup_dismissed"]),
            "recommended_by": row["recommended_by"],
            "source": row["source"],
            "description": row["description"],
            "notes": row["notes"],
            "is_multi_day": is_multi_day,
            "is_ongoing": is_ongoing,
            "is_past": is_past,
            "closing_soon": closing_soon,
            "needs_wrapup": needs_wrapup,
            "days_until_start": days_until_start,
            "days_until_end": days_until_end,
            "linked_place": (
                {
                    "id": linked_place["id"],
                    "name": linked_place["name"],
                    "status": linked_place["status"],
                    "rating": linked_place["rating"],
                    "google_maps_url": linked_place["google_maps_url"],
                }
                if linked_place
                else None
            ),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        if distance_miles is not None:
            out["distance_miles"] = distance_miles
        return out

    # ── Preferences & Taste Profile ──────────────────────────────────────────

    def get_preferences(self, user_email: str) -> dict[str, Any]:
        email = user_email.strip().lower()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM user_preferences WHERE user_email = ?",
                (email,),
            ).fetchone()
        if row is None:
            return {
                "home_city": "",
                "home_area": "",
                "favorite_areas": [],
                "taste_notes": "",
                "updated_at": "",
            }
        return {
            "home_city": row["home_city"],
            "home_area": row["home_area"],
            "favorite_areas": _json_loads(row["favorite_areas_json"], []),
            "taste_notes": row["taste_notes"],
            "updated_at": row["updated_at"],
        }

    def update_preferences(
        self,
        user_email: str,
        *,
        home_city: str | None = None,
        home_area: str | None = None,
        favorite_areas: list[str] | str | None = None,
        taste_notes: str | None = None,
    ) -> dict[str, Any]:
        email = user_email.strip().lower()
        current = self.get_preferences(email)
        new_city = current["home_city"] if home_city is None else str(home_city).strip()[:80]
        new_area = current["home_area"] if home_area is None else str(home_area).strip()[:80]
        new_favs = (
            current["favorite_areas"]
            if favorite_areas is None
            else clean_tags(favorite_areas, max_items=20)
        )
        new_notes = current["taste_notes"] if taste_notes is None else str(taste_notes).strip()[:2000]
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO user_preferences (user_email, home_city, home_area, favorite_areas_json, taste_notes, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_email) DO UPDATE SET
                    home_city = excluded.home_city,
                    home_area = excluded.home_area,
                    favorite_areas_json = excluded.favorite_areas_json,
                    taste_notes = excluded.taste_notes,
                    updated_at = excluded.updated_at
                """,
                (email, new_city, new_area, json.dumps(new_favs, ensure_ascii=False), new_notes, now),
            )
        return self.get_preferences(email)

    # ── Places CRUD & Visit Logs ─────────────────────────────────────────────

    def _upcoming_event_counts_by_place(self, conn: sqlite3.Connection, email: str, today_iso: str) -> dict[str, int]:
        rows = conn.execute(
            """
            SELECT place_id, COUNT(*) AS cnt
            FROM events
            WHERE user_email = ?
              AND place_id IS NOT NULL
              AND place_id != ''
              AND status IN ('want', 'ticketed')
              AND (
                (end_date != '' AND end_date >= ?)
                OR (end_date = '' AND (start_date = '' OR start_date >= ?))
              )
            GROUP BY place_id
            """,
            (email, today_iso, today_iso),
        ).fetchall()
        return {str(r["place_id"]): int(r["cnt"]) for r in rows}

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
        tags: list[str] | str = (),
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

        now = utc_now()
        today_iso = today_iso_utc()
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

            with self.connect() as conn:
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
        with self.connect() as conn:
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
        with self.connect() as conn:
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
        existing = self.get_place(email, place_id, include_visits=True)
        if existing is None:
            return None
        restored = self.update_place(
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
                "notes": snapshot.get("notes", ""),
            },
        )
        return restored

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

        with self.connect() as conn:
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
        place = self.get_place(email, place_id, include_visits=True)
        if place is None:
            return None
        now = utc_now()
        with self.connect() as conn:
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
        q_norm = q.strip().casefold()
        c_lat = clean_coord(lat, min_val=-90.0, max_val=90.0)
        c_lng = clean_coord(lng, min_val=-180.0, max_val=180.0)

        results: list[dict[str, Any]] = []
        for row in rows:
            tags = _json_loads(row["tags_json"], [])
            if tag_norm and not any(t.casefold() == tag_norm for t in tags):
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

    # ── Events CRUD ──────────────────────────────────────────────────────────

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
        tags: list[str] | str = (),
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

        now = utc_now()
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
            with self.connect() as conn:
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
        with self.connect() as conn:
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
        with self.connect() as conn:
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

    # ── Now Dashboard, Facets, Taste Profile & Bridge Context ────────────────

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
        needs_wrapup: list[dict[str, Any]] = []

        for ev in all_events:
            if ev["needs_wrapup"]:
                needs_wrapup.append(ev)
                continue
            if ev["closing_soon"]:
                closing_soon.append(ev)
            if ev["status"] in {"want", "ticketed"} and not ev["is_past"]:
                coming_up.append(ev)

        coming_up.sort(key=lambda e: (e["start_date"] or "9999-12-31", e["start_time"] or "99:99"))
        closing_soon.sort(key=lambda e: e["days_until_end"] if e["days_until_end"] is not None else 999)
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
            "needs_wrapup": needs_wrapup[:10],
            "nearby_places": nearby_places,
            "nearby_events": nearby_events,
            "recent_want_places": recent_want_places,
            "counts": {
                "places_want": sum(1 for p in all_places if p["status"] == "want"),
                "places_visited": sum(1 for p in all_places if p["status"] == "visited"),
                "places_passed": sum(1 for p in all_places if p["status"] == "passed"),
                "events_active": sum(1 for e in all_events if e["status"] in {"want", "ticketed"} and not e["is_past"]),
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
                "visit_count": p["visit_count"],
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

    # ── Discover History ─────────────────────────────────────────────────────

    def save_discover_run(
        self,
        user_email: str,
        *,
        kind: str,
        title: str,
        query: str = "",
        city: str = "",
        area: str = "",
        neighborhood: str = "",
        category: str = "",
        items: list[dict[str, Any]] = (),
        refinement_chips: list[str] = (),
    ) -> dict[str, Any]:
        email = user_email.strip().lower()
        k = "event" if str(kind).strip().lower() == "event" else "place"
        rid = new_id("dsc")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO discover_history (
                    id, user_email, kind, title, query, city, area, neighborhood, category,
                    items_json, refinement_chips_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rid,
                    email,
                    k,
                    str(title or "")[:140],
                    str(query or "")[:400],
                    str(city or "")[:80],
                    str(area or "")[:80],
                    str(neighborhood or "")[:80],
                    str(category or "")[:60],
                    json.dumps(list(items), ensure_ascii=False),
                    json.dumps(list(refinement_chips), ensure_ascii=False),
                    now,
                ),
            )
            # Keep history lean (latest 15 per kind)
            conn.execute(
                """
                DELETE FROM discover_history
                WHERE user_email = ? AND kind = ? AND id NOT IN (
                    SELECT id FROM discover_history
                    WHERE user_email = ? AND kind = ?
                    ORDER BY created_at DESC LIMIT 15
                )
                """,
                (email, k, email, k),
            )
        return {
            "id": rid,
            "kind": k,
            "title": str(title or "")[:140],
            "query": str(query or "")[:400],
            "city": str(city or "")[:80],
            "area": str(area or "")[:80],
            "neighborhood": str(neighborhood or "")[:80],
            "category": str(category or "")[:60],
            "items": list(items),
            "refinement_chips": list(refinement_chips),
            "created_at": now,
        }

    def list_discover_history(self, user_email: str, *, kind: str = "", limit: int = 12) -> list[dict[str, Any]]:
        email = user_email.strip().lower()
        with self.connect() as conn:
            if kind in {"place", "event"}:
                rows = conn.execute(
                    "SELECT * FROM discover_history WHERE user_email = ? AND kind = ? ORDER BY created_at DESC LIMIT ?",
                    (email, kind, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM discover_history WHERE user_email = ? ORDER BY created_at DESC LIMIT ?",
                    (email, limit),
                ).fetchall()
        return [
            {
                "id": r["id"],
                "kind": r["kind"],
                "title": r["title"],
                "query": r["query"],
                "city": r["city"],
                "area": r["area"],
                "neighborhood": r["neighborhood"],
                "category": r["category"],
                "items": _json_loads(r["items_json"], []),
                "refinement_chips": _json_loads(r["refinement_chips_json"], []),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # ── Chat Threads, Messages & Usage ───────────────────────────────────────

    def list_threads(self, user_email: str, *, limit: int = 25) -> list[dict[str, Any]]:
        email = user_email.strip().lower()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_threads WHERE user_email = ? ORDER BY updated_at DESC LIMIT ?",
                (email, limit),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "title": r["title"],
                "conversation_id": r["conversation_id"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def create_thread(self, user_email: str, *, title: str = "AI Scout") -> dict[str, Any]:
        email = user_email.strip().lower()
        tid = new_id("thr")
        now = utc_now()
        clean_t = str(title or "AI Scout").strip()[:120] or "AI Scout"
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO chat_threads (id, user_email, title, conversation_id, created_at, updated_at) VALUES (?, ?, ?, '', ?, ?)",
                (tid, email, clean_t, now, now),
            )
        return {"id": tid, "title": clean_t, "conversation_id": "", "created_at": now, "updated_at": now}

    def update_thread_conversation_id(self, user_email: str, thread_id: str, conversation_id: str) -> None:
        email = user_email.strip().lower()
        with self.connect() as conn:
            conn.execute(
                "UPDATE chat_threads SET conversation_id = ?, updated_at = ? WHERE id = ? AND user_email = ?",
                (str(conversation_id or "").strip(), utc_now(), thread_id, email),
            )

    def get_or_create_thread(self, user_email: str, thread_id: str | None = None) -> dict[str, Any]:
        email = user_email.strip().lower()
        if thread_id:
            with self.connect() as conn:
                row = conn.execute(
                    "SELECT * FROM chat_threads WHERE user_email = ? AND id = ?",
                    (email, thread_id),
                ).fetchone()
            if row is not None:
                return {
                    "id": row["id"],
                    "title": row["title"],
                    "conversation_id": row["conversation_id"],
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                }
        existing = self.list_threads(email, limit=1)
        if existing:
            return existing[0]
        return self.create_thread(email)

    def find_advisor_proposal(self, user_email: str, proposal_id: str) -> tuple[str, dict[str, Any]] | None:
        email = user_email.strip().lower()
        pid = str(proposal_id or "").strip()
        if not pid:
            return None
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, proposals_json FROM chat_messages WHERE user_email = ? AND proposals_json != '[]' ORDER BY created_at DESC LIMIT 80",
                (email,),
            ).fetchall()
        for r in rows:
            props = _json_loads(r["proposals_json"], [])
            for p in props:
                if isinstance(p, dict) and str(p.get("id") or "").strip() == pid:
                    return str(r["id"]), dict(p)
        return None

    def replace_advisor_proposal(self, user_email: str, proposal_id: str, updated_proposal: dict[str, Any]) -> bool:
        email = user_email.strip().lower()
        pid = str(proposal_id or "").strip()
        if not pid:
            return False
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, proposals_json FROM chat_messages WHERE user_email = ? AND proposals_json != '[]' ORDER BY created_at DESC LIMIT 80",
                (email,),
            ).fetchall()
            for r in rows:
                props = _json_loads(r["proposals_json"], [])
                changed = False
                for idx, p in enumerate(props):
                    if isinstance(p, dict) and str(p.get("id") or "").strip() == pid:
                        props[idx] = dict(updated_proposal)
                        changed = True
                        break
                if changed:
                    conn.execute(
                        "UPDATE chat_messages SET proposals_json = ? WHERE id = ? AND user_email = ?",
                        (json.dumps(props, ensure_ascii=False), r["id"], email),
                    )
                    return True
        return False

    def delete_thread(self, user_email: str, thread_id: str) -> bool:
        email = user_email.strip().lower()
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM chat_threads WHERE user_email = ? AND id = ?",
                (email, thread_id),
            )
            return cur.rowcount > 0

    def list_messages(self, user_email: str, thread_id: str, *, limit: int = 80) -> list[dict[str, Any]]:
        email = user_email.strip().lower()
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM chat_messages
                WHERE user_email = ? AND thread_id = ?
                ORDER BY created_at ASC
                LIMIT ?
                """,
                (email, thread_id, limit),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "thread_id": r["thread_id"],
                "role": r["role"],
                "content": r["content"],
                "proposals": _json_loads(r["proposals_json"], []),
                "tool_trace": _json_loads(r["tool_trace_json"], []),
                "model": r["model"],
                "usage": _json_loads(r["usage_json"], {}),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def append_message(
        self,
        user_email: str,
        thread_id: str,
        *,
        role: str,
        content: str,
        proposals: list[dict[str, Any]] | None = None,
        tool_trace: list[dict[str, Any]] | None = None,
        model: str = "",
        usage: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        email = user_email.strip().lower()
        mid = new_id("msg")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO chat_messages (
                    id, thread_id, user_email, role, content,
                    proposals_json, tool_trace_json, model, usage_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    thread_id,
                    email,
                    role,
                    content,
                    json.dumps(proposals or [], ensure_ascii=False),
                    json.dumps(tool_trace or [], ensure_ascii=False),
                    model,
                    json.dumps(usage or {}, ensure_ascii=False),
                    now,
                ),
            )
            # Auto-title new thread from first user prompt
            if role == "user":
                cnt = conn.execute(
                    "SELECT COUNT(*) AS c FROM chat_messages WHERE thread_id = ? AND role = 'user'",
                    (thread_id,),
                ).fetchone()
                if cnt and int(cnt["c"]) == 1:
                    short_title = " ".join(content.strip().split())[:64] or "AI Scout"
                    conn.execute(
                        "UPDATE chat_threads SET title = ?, updated_at = ? WHERE id = ? AND user_email = ?",
                        (short_title, now, thread_id, email),
                    )
                else:
                    conn.execute(
                        "UPDATE chat_threads SET updated_at = ? WHERE id = ? AND user_email = ?",
                        (now, thread_id, email),
                    )
            else:
                conn.execute(
                    "UPDATE chat_threads SET updated_at = ? WHERE id = ? AND user_email = ?",
                    (now, thread_id, email),
                )
        return {
            "id": mid,
            "thread_id": thread_id,
            "role": role,
            "content": content,
            "proposals": proposals or [],
            "tool_trace": tool_trace or [],
            "model": model,
            "usage": usage or {},
            "created_at": now,
        }

    def record_usage(
        self,
        user_email: str,
        *,
        workflow: str,
        model: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_tokens: int = 0,
    ) -> None:
        email = user_email.strip().lower()
        in_tok = max(0, int(input_tokens or 0))
        out_tok = max(0, int(output_tokens or 0))
        cache_tok = max(0, int(cached_tokens or 0))
        total = in_tok + out_tok
        cost = estimate_cost_usd(model, in_tok, out_tok, cache_tok)
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO usage_events (
                    id, user_email, workflow, model,
                    input_tokens, output_tokens, cached_tokens, total_tokens, cost_usd, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (new_id("usg"), email, workflow, model, in_tok, out_tok, cache_tok, total, cost, utc_now()),
            )

    def get_monthly_usage(self, user_email: str | None = None) -> dict[str, Any]:
        month_prefix = datetime.now(UTC).strftime("%Y-%m") + "%"
        with self.connect() as conn:
            if user_email:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(total_tokens), 0) AS toks, COALESCE(SUM(cost_usd), 0.0) AS usd
                    FROM usage_events
                    WHERE user_email = ? AND created_at LIKE ?
                    """,
                    (user_email.strip().lower(), month_prefix),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(total_tokens), 0) AS toks, COALESCE(SUM(cost_usd), 0.0) AS usd
                    FROM usage_events
                    WHERE created_at LIKE ?
                    """,
                    (month_prefix,),
                ).fetchone()
        return {
            "total_tokens": int(row["toks"] or 0) if row else 0,
            "cost_usd": round(float(row["usd"] or 0.0), 4) if row else 0.0,
        }
