"""SQLite WAL schema, connection management, and shared normalization helpers for Picks."""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from toolbox_core.sqlite import Migration, SQLiteDatabase, ensure_columns, run_migrations

VALID_MEDIA = ("book", "movie")
VALID_STATUSES = ("want", "consumed", "passed")
VALID_RATINGS = ("Great", "Good", "Meh", "Bad")
STACK_CAPS: dict[str, int] = {"book": 3, "movie": 5}
VALID_LIBRARY_SORTS = ("default", "recent", "shortest", "year", "title")


class StackCapError(ValueError):
    """Raised when attempting to pin past the Nightstand Stack / Up Next Queue cap."""

MODEL_PRICING_PER_1M: tuple[tuple[str, tuple[float, float, float]], ...] = (
    ("gemini-4-carbon", (4.00, 20.00, 0.20)),
    ("gemini-4-neon", (3.00, 15.00, 0.15)),
    ("gemini-helium", (0.30, 1.50, 0.03)),
    ("gemini-4-helium", (0.30, 1.50, 0.03)),
    ("gemini-4-hydrogen", (1.50, 7.50, 0.075)),
    ("gemini-2.5-flash", (0.30, 2.50, 0.03)),
)

DEFAULT_GENRES: dict[str, list[str]] = {
    "book": [
        "Fiction",
        "Non-Fiction",
        "Crime",
        "Sci-Fi",
        "Fantasy",
        "Thriller",
        "Horror",
    ],
    "movie": [
        "Drama",
        "Thriller",
        "Horror",
        "Sci-Fi",
        "Action",
        "Comedy",
        "Documentary",
        "War",
        "Romance",
    ],
}

_NORM_RE = re.compile(r"[^a-z0-9]+")
_LEADING_ARTICLE_RE = re.compile(r"^(the|a|an)\s+")
_HOURS_MINS_RE = re.compile(
    r"(\d+)\s*(?:h|hr|hrs|hour|hours)\s*(?:(\d+)\s*(?:m|min|mins|minute|minutes))?",
    re.IGNORECASE,
)
_MINS_ONLY_RE = re.compile(r"(\d+)\s*(?:m|min|mins|minute|minutes)\b", re.IGNORECASE)
_PAGES_RE = re.compile(r"(\d[\d,]*)\s*(?:pp\.?|pages?|p\.?)\b", re.IGNORECASE)
_PLAIN_INT_RE = re.compile(r"^\s*~?\s*(\d[\d,]*)\s*$")
_UNDER_PLAIN_INT_RE = re.compile(r"\b(?:under|below|max|<=?)\s*(\d[\d,]*)\b", re.IGNORECASE)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS library_items (
    id TEXT PRIMARY KEY,
    user_email TEXT NOT NULL,
    medium TEXT NOT NULL CHECK (medium IN ('book', 'movie')),
    title TEXT NOT NULL,
    title_norm TEXT NOT NULL,
    creator TEXT NOT NULL DEFAULT '',
    creator_norm TEXT NOT NULL DEFAULT '',
    translator TEXT NOT NULL DEFAULT '',
    release_year INTEGER,
    genres_json TEXT NOT NULL DEFAULT '[]',
    subgenre TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    cover_url TEXT NOT NULL DEFAULT '',
    trailer_url TEXT NOT NULL DEFAULT '',
    runtime_or_pages TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'want' CHECK (status IN ('want', 'consumed', 'passed')),
    rating TEXT NOT NULL DEFAULT '',
    pass_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual',
    external_id TEXT NOT NULL DEFAULT '',
    external_url TEXT NOT NULL DEFAULT '',
    external_sync_status TEXT NOT NULL DEFAULT '',
    external_sync_error TEXT NOT NULL DEFAULT '',
    external_synced_at TEXT NOT NULL DEFAULT '',
    consumed_at TEXT NOT NULL DEFAULT '',
    stack_rank INTEGER,
    in_progress INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_library_user_medium
    ON library_items(user_email, medium, status, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_library_stack
    ON library_items(user_email, medium, stack_rank);

CREATE INDEX IF NOT EXISTS idx_library_dedupe
    ON library_items(user_email, medium, title_norm, creator_norm);

CREATE INDEX IF NOT EXISTS idx_library_external
    ON library_items(user_email, external_id);

CREATE TABLE IF NOT EXISTS trails (
    id TEXT PRIMARY KEY,
    user_email TEXT NOT NULL,
    medium TEXT NOT NULL CHECK (medium IN ('book', 'movie')),
    title TEXT NOT NULL,
    seed_query TEXT NOT NULL DEFAULT '',
    seed_genre TEXT NOT NULL DEFAULT '',
    refiners_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_trails_user
    ON trails(user_email, medium, updated_at DESC);

CREATE TABLE IF NOT EXISTS trail_steps (
    id TEXT PRIMARY KEY,
    trail_id TEXT NOT NULL REFERENCES trails(id) ON DELETE CASCADE,
    parent_step_id TEXT NOT NULL DEFAULT '',
    depth INTEGER NOT NULL DEFAULT 0,
    label TEXT NOT NULL,
    steer_prompt TEXT NOT NULL DEFAULT '',
    anchor_title TEXT NOT NULL DEFAULT '',
    anchor_creator TEXT NOT NULL DEFAULT '',
    picks_json TEXT NOT NULL DEFAULT '[]',
    pivot_chips_json TEXT NOT NULL DEFAULT '[]',
    excluded_titles_json TEXT NOT NULL DEFAULT '[]',
    model_used TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_trail_steps_trail
    ON trail_steps(trail_id, created_at ASC);

CREATE TABLE IF NOT EXISTS taste_profiles (
    user_email TEXT NOT NULL,
    medium TEXT NOT NULL CHECK (medium IN ('book', 'movie')),
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_email, medium)
);

CREATE TABLE IF NOT EXISTS advisor_threads (
    id TEXT PRIMARY KEY,
    user_email TEXT NOT NULL,
    medium TEXT NOT NULL DEFAULT 'book',
    title TEXT NOT NULL,
    conversation_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_advisor_threads_user
    ON advisor_threads(user_email, updated_at DESC);

CREATE TABLE IF NOT EXISTS advisor_messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES advisor_threads(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    proposals_json TEXT NOT NULL DEFAULT '[]',
    steps_json TEXT NOT NULL DEFAULT '[]',
    model_used TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_advisor_messages_thread
    ON advisor_messages(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS sync_meta (
    user_email TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_email, key)
);

CREATE TABLE IF NOT EXISTS usage_log (
    id TEXT PRIMARY KEY,
    user_email TEXT NOT NULL,
    workflow TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    auth_mode TEXT NOT NULL DEFAULT 'api_key',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    est_usd REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_usage_log_user_created
    ON usage_log(user_email, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_usage_log_created
    ON usage_log(created_at DESC);
"""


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


def sanitize_http_url(
    raw: Any,
    *,
    strict: bool = False,
    field_name: str = "URL",
) -> str:
    """Validate that a non-empty URL uses http:// or https:// with a host."""
    cleaned = str(raw or "").strip()
    if not cleaned:
        return ""
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() in {"http", "https"} and bool(parsed.netloc):
        return cleaned[:800]
    if strict:
        raise ValueError(f"{field_name} must use an http:// or https:// URL.")
    return ""


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


def normalize_key(text: str, *, strip_article: bool = False) -> str:
    cleaned = _NORM_RE.sub(" ", str(text or "").strip().casefold()).strip()
    if strip_article:
        cleaned = _LEADING_ARTICLE_RE.sub("", cleaned).strip()
    return cleaned


def _json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        val = json.loads(raw)
        return val if isinstance(val, type(default)) else default
    except (TypeError, ValueError):
        return default


def _clean_genres(raw: Any) -> list[str]:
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
            out.append(item[:60])
    return out[:8]


def _clean_rating(raw: Any) -> str:
    val = str(raw or "").strip()
    if not val:
        return ""
    lookup = {r.casefold(): r for r in VALID_RATINGS}
    return lookup.get(val.casefold(), "")


def _clean_year(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        yr = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        return None
    if 1400 <= yr <= 2100:
        return yr
    return None


def parse_length_value(raw: Any, medium: str = "book") -> int | None:
    """Parse runtime_or_pages into an integer (pages for books, minutes for movies)."""
    text = str(raw or "").strip()
    if not text:
        return None
    if medium == "movie":
        hm = _HOURS_MINS_RE.search(text)
        if hm:
            hours = int(hm.group(1))
            mins = int(hm.group(2) or 0)
            total = hours * 60 + mins
            return total if total > 0 else None
        mo = _MINS_ONLY_RE.search(text)
        if mo:
            mins = int(mo.group(1))
            return mins if mins > 0 else None
        plain = _PLAIN_INT_RE.match(text)
        if plain:
            val = int(plain.group(1).replace(",", ""))
            return val if val > 0 else None
        return None
    pg = _PAGES_RE.search(text)
    if pg:
        pages = int(pg.group(1).replace(",", ""))
        return pages if pages > 0 else None
    plain = _PLAIN_INT_RE.match(text)
    if plain:
        val = int(plain.group(1).replace(",", ""))
        return val if val > 0 else None
    return None


def parse_length_refiner_limit(raw: Any, medium: str = "book") -> int | None:
    """Parse an Explore length refiner (e.g. 'Under 2h', 'Under 250 pp.', 'Short & tight') into a numeric cap."""
    text = " ".join(str(raw or "").split()).strip()
    if not text:
        return None
    direct = parse_length_value(text, medium)
    if direct is not None:
        return direct
    under_match = _UNDER_PLAIN_INT_RE.search(text)
    if under_match:
        val = int(under_match.group(1).replace(",", ""))
        if val > 0:
            return val
    low = text.casefold()
    if any(tok in low for tok in ("short", "tight", "quick", "brief")):
        return 120 if medium == "movie" else 250
    return None


def _row_to_item(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["genres"] = _json_loads(d.pop("genres_json", "[]"), [])
    raw_rank = d.get("stack_rank")
    d["stack_rank"] = int(raw_rank) if raw_rank is not None else None
    d["in_progress"] = bool(d.get("in_progress"))
    return d


def _row_to_step(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["picks"] = _json_loads(d.pop("picks_json", "[]"), [])
    d["pivot_chips"] = _json_loads(d.pop("pivot_chips_json", "[]"), [])
    d["excluded_titles"] = _json_loads(d.pop("excluded_titles_json", "[]"), [])
    return d


def _migrate_v1_baseline(_conn: sqlite3.Connection) -> None:
    return None


def _migrate_v2_nightstand_stack(conn: sqlite3.Connection) -> None:
    ensure_columns(
        conn,
        "library_items",
        (
            ("stack_rank", "INTEGER"),
            ("in_progress", "INTEGER NOT NULL DEFAULT 0"),
        ),
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_library_stack
            ON library_items(user_email, medium, stack_rank)
        """
    )


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "initial_baseline", _migrate_v1_baseline),
    Migration(2, "add_nightstand_stack_columns", _migrate_v2_nightstand_stack),
)


class BasePicksDB(SQLiteDatabase):
    """Base SQLite WAL connection and schema lifecycle for Picks."""

    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path)
        self._init_schema()

    def _init_schema(self) -> None:
        run_migrations(self, MIGRATIONS, baseline_sql=SCHEMA_SQL)

    @staticmethod
    def _all_items(conn: sqlite3.Connection, user_email: str, medium: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT * FROM library_items WHERE user_email = ? AND medium = ? ORDER BY updated_at DESC, id",
            (user_email, medium),
        )
        return [_row_to_item(row) for row in rows]
