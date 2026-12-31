"""Schema, normalization helpers, serialization, and base SQLite WAL store for Radar."""

from __future__ import annotations

import json
import math
import re
import secrets
import sqlite3
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from toolbox_core.preferences import SuitePrefsDB
from toolbox_core.push import build_push_schema_sql
from toolbox_core.sqlite import Migration, SQLiteDatabase, ensure_columns, run_migrations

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
        if any(
            k in low
            for k in (
                "food",
                "dining",
                "bistro",
                "diner",
                "eatery",
                "ramen",
                "pizza",
                "taco",
                "jamaican",
                "caribbean",
                "restaurant",
                "steak",
                "sushi",
                "noodle",
            )
        ):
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


def _migrate_v1_legacy_columns(conn: sqlite3.Connection) -> None:
    for table in ("places", "events"):
        ensure_columns(conn, table, (("description", "TEXT NOT NULL DEFAULT ''"),))


def _migrate_v2_push_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(build_push_schema_sql("user_email"))


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "legacy_column_catchup", _migrate_v1_legacy_columns),
    Migration(2, "push_reminder_tables", _migrate_v2_push_tables),
)


def _normalize_radius_miles(raw: Any, default: float = 5.0) -> float:
    if raw is None or raw == "" or isinstance(raw, bool):
        return default
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(val):
        return default
    return max(0.5, min(50.0, round(val, 2)))


class BaseRadarDB(SQLiteDatabase):
    """Connection management, schema setup, row serialization, and user preferences."""

    def __init__(self, db_path: Path, *, suite_prefs_db: SuitePrefsDB | None = None) -> None:
        self._suite_prefs_db = suite_prefs_db
        super().__init__(db_path, busy_timeout_ms=30_000)
        self.init_db()

    def init_db(self) -> None:
        run_migrations(self, MIGRATIONS, baseline_sql=SCHEMA_SQL)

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
        td_date = _parse_date_safe(row["ticket_deadline"] or "")
        days_until_deadline = (td_date - today).days if td_date else None
        deadline_soon = bool(
            td_date is not None
            and not is_past
            and row["status"] == "want"
            and days_until_deadline is not None
            and 0 <= days_until_deadline <= 7
        )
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
            "deadline_soon": deadline_soon,
            "needs_wrapup": needs_wrapup,
            "days_until_start": days_until_start,
            "days_until_end": days_until_end,
            "days_until_deadline": days_until_deadline,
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

    def _upcoming_event_counts_by_place(
        self,
        conn: sqlite3.Connection,
        email: str,
        today_iso: str,
    ) -> dict[str, int]:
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

    # ── Preferences & Taste Profile ──────────────────────────────────────────

    def get_preferences(self, user_email: str) -> dict[str, Any]:
        email = user_email.strip().lower()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM user_preferences WHERE user_email = ?",
                (email,),
            ).fetchone()
        local_city = str(row["home_city"]) if row is not None else ""
        local_area = str(row["home_area"]) if row is not None else ""
        favs = _json_loads(row["favorite_areas_json"], []) if row is not None else []
        taste_notes = str(row["taste_notes"]) if row is not None else ""
        updated_at = str(row["updated_at"]) if row is not None else ""

        eff_city = local_city
        eff_area = local_area
        default_radius = 5.0
        if self._suite_prefs_db is not None:
            sp = self._suite_prefs_db.get_prefs(email)
            if not eff_city:
                eff_city = str(sp.get("home_city") or "")
            if not eff_area:
                eff_area = str(sp.get("home_area") or "")
            ov = self._suite_prefs_db.get_app_override(email, "radar")
            default_radius = _normalize_radius_miles(
                (ov.get("values") or {}).get("default_radius_miles"),
                default=5.0,
            )

        return {
            "home_city": eff_city,
            "home_area": eff_area,
            "favorite_areas": favs,
            "taste_notes": taste_notes,
            "default_radius_miles": default_radius,
            "updated_at": updated_at,
        }

    def update_preferences(
        self,
        user_email: str,
        *,
        home_city: str | None = None,
        home_area: str | None = None,
        favorite_areas: Sequence[str] | str | None = None,
        taste_notes: str | None = None,
    ) -> dict[str, Any]:
        email = user_email.strip().lower()
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM user_preferences WHERE user_email = ?",
                (email,),
            ).fetchone()
            cur_city = str(row["home_city"]) if row is not None else ""
            cur_area = str(row["home_area"]) if row is not None else ""
            cur_favs = _json_loads(row["favorite_areas_json"], []) if row is not None else []
            cur_notes = str(row["taste_notes"]) if row is not None else ""

            new_city = cur_city if home_city is None else str(home_city).strip()[:80]
            new_area = cur_area if home_area is None else str(home_area).strip()[:80]
            new_favs = (
                cur_favs
                if favorite_areas is None
                else clean_tags(favorite_areas, max_items=20)
            )
            new_notes = cur_notes if taste_notes is None else str(taste_notes).strip()[:2000]
            now = utc_now()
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
