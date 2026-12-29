"""SQLite WAL persistence layer for Picks: library, exploration trails, taste profiles & AI Curator."""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
from collections import Counter
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

VALID_MEDIA = ("book", "movie")
VALID_STATUSES = ("want", "consumed", "passed")
VALID_RATINGS = ("Great", "Good", "Meh", "Bad")

MODEL_PRICING_PER_1M: tuple[tuple[str, tuple[float, float, float]], ...] = (
    ("gemini-4-carbon", (4.00, 20.00, 0.20)),
    ("gemini-4-neon", (3.00, 15.00, 0.15)),
    ("gemini-helium", (0.30, 1.50, 0.03)),
    ("gemini-4-helium", (0.30, 1.50, 0.03)),
    ("gemini-4-hydrogen", (1.50, 7.50, 0.075)),
    ("gemini-2.5-flash", (0.30, 2.50, 0.03)),
)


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
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_library_user_medium
    ON library_items(user_email, medium, status, updated_at DESC);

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


def _row_to_item(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["genres"] = _json_loads(d.pop("genres_json", "[]"), [])
    return d


def _row_to_step(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["picks"] = _json_loads(d.pop("picks_json", "[]"), [])
    d["pivot_chips"] = _json_loads(d.pop("pivot_chips_json", "[]"), [])
    d["excluded_titles"] = _json_loads(d.pop("excluded_titles_json", "[]"), [])
    return d


class PicksDB:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)

    # ── Library CRUD ──────────────────────────────────────────────────────────

    def find_matching_item(
        self,
        user_email: str,
        medium: str,
        *,
        title: str = "",
        creator: str = "",
        external_id: str = "",
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            if external_id.strip():
                row = conn.execute(
                    "SELECT * FROM library_items WHERE user_email = ? AND external_id = ? LIMIT 1",
                    (user_email, external_id.strip()),
                ).fetchone()
                if row:
                    return _row_to_item(row)

            t_norm = normalize_key(title, strip_article=True)
            if not t_norm:
                return None
            c_norm = normalize_key(creator)
            if c_norm:
                row = conn.execute(
                    """
                    SELECT * FROM library_items
                    WHERE user_email = ? AND medium = ? AND title_norm = ? AND creator_norm = ?
                    LIMIT 1
                    """,
                    (user_email, medium, t_norm, c_norm),
                ).fetchone()
                if row:
                    return _row_to_item(row)

            rows = conn.execute(
                """
                SELECT * FROM library_items
                WHERE user_email = ? AND medium = ? AND title_norm = ?
                """,
                (user_email, medium, t_norm),
            ).fetchall()
            if not rows:
                return None
            if not c_norm:
                return _row_to_item(rows[0])
            # Partial creator match (e.g. "Min Jin Lee" vs "Lee, Min Jin" or first/last token overlap)
            c_tokens = {tok for tok in c_norm.split() if len(tok) > 1}
            for row in rows:
                rc = str(row["creator_norm"] or "")
                if not rc:
                    return _row_to_item(row)
                r_tokens = {tok for tok in rc.split() if len(tok) > 1}
                if c_tokens and r_tokens and (c_tokens & r_tokens):
                    return _row_to_item(row)
            return None

    def get_item(self, user_email: str, item_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM library_items WHERE user_email = ? AND id = ?",
                (user_email, item_id),
            ).fetchone()
            return _row_to_item(row) if row else None

    def upsert_item(
        self,
        user_email: str,
        *,
        medium: str,
        title: str,
        creator: str = "",
        translator: str = "",
        release_year: Any = None,
        genres: Any = None,
        subgenre: str = "",
        description: str = "",
        cover_url: str = "",
        trailer_url: str = "",
        runtime_or_pages: str = "",
        status: str = "want",
        rating: str = "",
        pass_reason: str = "",
        notes: str = "",
        source: str = "manual",
        external_id: str = "",
        external_url: str = "",
        external_sync_status: str | None = None,
        mark_consumed_sync_pending: bool = False,
        mark_sync_pending: bool = False,
        item_id: str | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Insert or update a library item. Returns (item_dict, created)."""
        if medium not in VALID_MEDIA:
            raise ValueError(f"Unsupported medium: {medium}")
        clean_title = " ".join(str(title or "").split())[:240]
        if not clean_title:
            raise ValueError("Title is required.")
        clean_status = status if status in VALID_STATUSES else "want"
        clean_rating = _clean_rating(rating)
        clean_creator = " ".join(str(creator or "").split())[:180]
        clean_genres = _clean_genres(genres)
        clean_year = _clean_year(release_year)
        t_norm = normalize_key(clean_title, strip_article=True)
        c_norm = normalize_key(clean_creator)
        now = utc_now()

        existing: dict[str, Any] | None = None
        if item_id:
            existing = self.get_item(user_email, item_id)
        if existing is None:
            existing = self.find_matching_item(
                user_email,
                medium,
                title=clean_title,
                creator=clean_creator,
                external_id=external_id,
            )

        clean_cover = sanitize_http_url(cover_url)
        clean_trailer = sanitize_http_url(trailer_url)
        clean_ext_url = sanitize_http_url(external_url)

        if existing is not None:
            merged_creator = clean_creator or existing["creator"]
            merged_translator = translator.strip() or existing["translator"]
            merged_year = clean_year if clean_year is not None else existing["release_year"]
            merged_genres = clean_genres if clean_genres else existing["genres"]
            merged_subgenre = subgenre.strip() or existing["subgenre"]
            merged_desc = description.strip() or existing["description"]
            merged_cover = clean_cover or sanitize_http_url(existing["cover_url"])
            merged_trailer = clean_trailer or sanitize_http_url(existing["trailer_url"])
            merged_runtime = runtime_or_pages.strip() or existing["runtime_or_pages"]
            merged_rating = clean_rating if (rating != "" or clean_status != "consumed") else existing["rating"]
            if clean_status != "consumed" and rating == "":
                merged_rating = existing["rating"]
            merged_pass_reason = pass_reason.strip() if clean_status == "passed" else ""
            merged_notes = notes if notes != "" else existing["notes"]
            merged_ext_id = external_id.strip() or existing["external_id"]
            merged_ext_url = clean_ext_url or sanitize_http_url(existing["external_url"])
            consumed_at = existing["consumed_at"]
            if clean_status == "consumed" and not consumed_at:
                consumed_at = now

            sync_status = existing["external_sync_status"]
            sync_error = existing["external_sync_error"]
            synced_at = existing["external_synced_at"]
            if external_sync_status is not None:
                sync_status = external_sync_status
                if external_sync_status == "synced":
                    sync_error = ""
                    synced_at = now
            elif mark_sync_pending or (mark_consumed_sync_pending and clean_status == "consumed"):
                sync_status = "pending"
                sync_error = ""

            with self.connect() as conn:
                conn.execute(
                    """
                    UPDATE library_items
                    SET title = ?, title_norm = ?, creator = ?, creator_norm = ?,
                        translator = ?, release_year = ?, genres_json = ?, subgenre = ?,
                        description = ?, cover_url = ?, trailer_url = ?, runtime_or_pages = ?,
                        status = ?, rating = ?, pass_reason = ?, notes = ?,
                        external_id = ?, external_url = ?,
                        external_sync_status = ?, external_sync_error = ?, external_synced_at = ?,
                        consumed_at = ?, updated_at = ?
                    WHERE id = ? AND user_email = ?
                    """,
                    (
                        clean_title,
                        t_norm,
                        merged_creator,
                        normalize_key(merged_creator),
                        merged_translator[:160],
                        merged_year,
                        json.dumps(merged_genres, ensure_ascii=False),
                        merged_subgenre[:140],
                        merged_desc[:2000],
                        merged_cover[:800],
                        merged_trailer[:800],
                        merged_runtime[:80],
                        clean_status,
                        merged_rating,
                        merged_pass_reason[:120],
                        merged_notes[:2000],
                        merged_ext_id[:120],
                        merged_ext_url[:800],
                        sync_status,
                        sync_error[:500],
                        synced_at,
                        consumed_at,
                        now,
                        existing["id"],
                        user_email,
                    ),
                )
            updated = self.get_item(user_email, existing["id"])
            assert updated is not None
            return updated, False

        new_item_id = new_id("itm")
        consumed_at = now if clean_status == "consumed" else ""
        sync_status = external_sync_status or (
            "pending"
            if (mark_sync_pending or (mark_consumed_sync_pending and clean_status == "consumed"))
            else ""
        )
        synced_at = now if sync_status == "synced" else ""
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO library_items (
                    id, user_email, medium, title, title_norm, creator, creator_norm,
                    translator, release_year, genres_json, subgenre, description,
                    cover_url, trailer_url, runtime_or_pages, status, rating,
                    pass_reason, notes, source, external_id, external_url,
                    external_sync_status, external_sync_error, external_synced_at,
                    consumed_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_item_id,
                    user_email,
                    medium,
                    clean_title,
                    t_norm,
                    clean_creator,
                    c_norm,
                    translator.strip()[:160],
                    clean_year,
                    json.dumps(clean_genres, ensure_ascii=False),
                    subgenre.strip()[:140],
                    description.strip()[:2000],
                    clean_cover,
                    clean_trailer,
                    runtime_or_pages.strip()[:80],
                    clean_status,
                    clean_rating,
                    pass_reason.strip()[:120] if clean_status == "passed" else "",
                    notes.strip()[:2000],
                    source[:40],
                    external_id.strip()[:120],
                    clean_ext_url,
                    sync_status,
                    "",
                    synced_at,
                    consumed_at,
                    now,
                    now,
                ),
            )
        created_item = self.get_item(user_email, new_item_id)
        assert created_item is not None
        return created_item, True

    def patch_item(
        self,
        user_email: str,
        item_id: str,
        updates: dict[str, Any],
        *,
        mark_consumed_sync_pending: bool = False,
    ) -> dict[str, Any] | None:
        existing = self.get_item(user_email, item_id)
        if not existing:
            return None
        now = utc_now()
        title = " ".join(str(updates.get("title", existing["title"]) or "").split())[:240] or existing["title"]
        creator = " ".join(str(updates.get("creator", existing["creator"]) or "").split())[:180]
        translator = str(updates.get("translator", existing["translator"]) or "").strip()[:160]
        release_year = (
            _clean_year(updates["release_year"])
            if "release_year" in updates
            else existing["release_year"]
        )
        genres = _clean_genres(updates["genres"]) if "genres" in updates else existing["genres"]
        subgenre = str(updates.get("subgenre", existing["subgenre"]) or "").strip()[:140]
        description = str(updates.get("description", existing["description"]) or "").strip()[:2000]
        cover_url = (
            sanitize_http_url(updates["cover_url"])
            if "cover_url" in updates
            else sanitize_http_url(existing["cover_url"])
        )
        trailer_url = (
            sanitize_http_url(updates["trailer_url"])
            if "trailer_url" in updates
            else sanitize_http_url(existing["trailer_url"])
        )
        runtime_or_pages = str(
            updates.get("runtime_or_pages", existing["runtime_or_pages"]) or ""
        ).strip()[:80]
        status = updates.get("status", existing["status"])
        if status not in VALID_STATUSES:
            status = existing["status"]
        rating = (
            _clean_rating(updates["rating"]) if "rating" in updates else existing["rating"]
        )
        pass_reason = (
            str(updates.get("pass_reason", existing["pass_reason"]) or "").strip()[:120]
            if status == "passed"
            else ""
        )
        notes = str(updates.get("notes", existing["notes"]) or "").strip()[:2000]
        consumed_at = existing["consumed_at"]
        if status == "consumed" and not consumed_at:
            consumed_at = now

        sync_status = existing["external_sync_status"]
        sync_error = existing["external_sync_error"]
        if mark_consumed_sync_pending and status == "consumed":
            sync_status = "pending"
            sync_error = ""

        with self.connect() as conn:
            conn.execute(
                """
                UPDATE library_items
                SET title = ?, title_norm = ?, creator = ?, creator_norm = ?,
                    translator = ?, release_year = ?, genres_json = ?, subgenre = ?,
                    description = ?, cover_url = ?, trailer_url = ?, runtime_or_pages = ?,
                    status = ?, rating = ?, pass_reason = ?, notes = ?,
                    external_sync_status = ?, external_sync_error = ?,
                    consumed_at = ?, updated_at = ?
                WHERE id = ? AND user_email = ?
                """,
                (
                    title,
                    normalize_key(title, strip_article=True),
                    creator,
                    normalize_key(creator),
                    translator,
                    release_year,
                    json.dumps(genres, ensure_ascii=False),
                    subgenre,
                    description,
                    cover_url,
                    trailer_url,
                    runtime_or_pages,
                    status,
                    rating,
                    pass_reason,
                    notes,
                    sync_status,
                    sync_error,
                    consumed_at,
                    now,
                    item_id,
                    user_email,
                ),
            )
        return self.get_item(user_email, item_id)

    def delete_item(self, user_email: str, item_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM library_items WHERE id = ? AND user_email = ?",
                (item_id, user_email),
            )
            return cur.rowcount > 0

    def restore_item_snapshot(
        self,
        user_email: str,
        item_id: str,
        snapshot: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Restore a library item to an exact prior snapshot (used for 10s compensating proposal Undo)."""
        existing = self.get_item(user_email, item_id)
        if not existing:
            return None
        title = " ".join(str(snapshot.get("title") or existing["title"]).split())[:240] or existing["title"]
        creator = " ".join(str(snapshot.get("creator") or "").split())[:180]
        translator = str(snapshot.get("translator") or "").strip()[:160]
        release_year = _clean_year(snapshot.get("release_year"))
        genres = _clean_genres(snapshot.get("genres"))
        subgenre = str(snapshot.get("subgenre") or "").strip()[:140]
        description = str(snapshot.get("description") or "").strip()[:2000]
        cover_url = sanitize_http_url(snapshot.get("cover_url"))
        trailer_url = sanitize_http_url(snapshot.get("trailer_url"))
        runtime_or_pages = str(snapshot.get("runtime_or_pages") or "").strip()[:80]
        status = str(snapshot.get("status") or existing["status"])
        if status not in VALID_STATUSES:
            status = existing["status"]
        rating = _clean_rating(snapshot.get("rating"))
        pass_reason = str(snapshot.get("pass_reason") or "").strip()[:120] if status == "passed" else ""
        notes = str(snapshot.get("notes") or "").strip()[:2000]
        ext_status = str(snapshot.get("external_sync_status") or "")
        ext_error = str(snapshot.get("external_sync_error") or "")[:500]
        consumed_at = str(snapshot.get("consumed_at") or "")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE library_items
                SET title = ?, title_norm = ?, creator = ?, creator_norm = ?,
                    translator = ?, release_year = ?, genres_json = ?, subgenre = ?,
                    description = ?, cover_url = ?, trailer_url = ?, runtime_or_pages = ?,
                    status = ?, rating = ?, pass_reason = ?, notes = ?,
                    external_sync_status = ?, external_sync_error = ?,
                    consumed_at = ?, updated_at = ?
                WHERE id = ? AND user_email = ?
                """,
                (
                    title,
                    normalize_key(title, strip_article=True),
                    creator,
                    normalize_key(creator),
                    translator,
                    release_year,
                    json.dumps(genres, ensure_ascii=False),
                    subgenre,
                    description,
                    cover_url,
                    trailer_url,
                    runtime_or_pages,
                    status,
                    rating,
                    pass_reason,
                    notes,
                    ext_status,
                    ext_error,
                    consumed_at,
                    now,
                    item_id,
                    user_email,
                ),
            )
        return self.get_item(user_email, item_id)

    def list_items(
        self,
        user_email: str,
        *,
        medium: str | None = None,
        status: str | None = None,
        rating: str | None = None,
        genre: str | None = None,
        search: str = "",
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        where = ["user_email = ?"]
        params: list[Any] = [user_email]
        if medium in VALID_MEDIA:
            where.append("medium = ?")
            params.append(medium)
        if status in VALID_STATUSES:
            where.append("status = ?")
            params.append(status)
        if rating and rating in VALID_RATINGS:
            where.append("rating = ?")
            params.append(rating)
        if genre and genre.strip():
            where.append("LOWER(genres_json) LIKE ?")
            params.append(f'%"{genre.strip().casefold()}"%')
        if search.strip():
            q = f"%{search.strip().casefold()}%"
            where.append(
                "(LOWER(title) LIKE ? OR LOWER(creator) LIKE ? OR LOWER(subgenre) LIKE ? OR LOWER(notes) LIKE ?)"
            )
            params.extend([q, q, q, q])

        clause = " AND ".join(where)
        with self.connect() as conn:
            total = int(
                conn.execute(f"SELECT COUNT(*) FROM library_items WHERE {clause}", params).fetchone()[0]
            )
            rows = conn.execute(
                f"""
                SELECT * FROM library_items
                WHERE {clause}
                ORDER BY
                    CASE status WHEN 'want' THEN 0 WHEN 'consumed' THEN 1 ELSE 2 END,
                    CASE rating WHEN 'Great' THEN 0 WHEN 'Good' THEN 1 WHEN 'Meh' THEN 2 WHEN 'Bad' THEN 3 ELSE 4 END,
                    updated_at DESC
                LIMIT ? OFFSET ?
                """,
                [*params, max(1, min(limit, 2000)), max(0, offset)],
            ).fetchall()
        return [_row_to_item(r) for r in rows], total

    def count_genres(
        self,
        user_email: str,
        *,
        medium: str | None = None,
        status: str | None = None,
        rating: str | None = None,
        search: str = "",
    ) -> list[dict[str, Any]]:
        where = ["user_email = ?"]
        params: list[Any] = [user_email]
        if medium in VALID_MEDIA:
            where.append("medium = ?")
            params.append(medium)
        if status in VALID_STATUSES:
            where.append("status = ?")
            params.append(status)
        if rating and rating in VALID_RATINGS:
            where.append("rating = ?")
            params.append(rating)
        if search.strip():
            q = f"%{search.strip().casefold()}%"
            where.append(
                "(LOWER(title) LIKE ? OR LOWER(creator) LIKE ? OR LOWER(subgenre) LIKE ? OR LOWER(notes) LIKE ?)"
            )
            params.extend([q, q, q, q])
        clause = " AND ".join(where)
        counts: Counter[str] = Counter()
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT genres_json FROM library_items WHERE {clause}",
                params,
            ).fetchall()
        for row in rows:
            for g in _json_loads(row["genres_json"], []):
                name = str(g or "").strip()
                if name:
                    counts[name] += 1
        return [
            {"name": name, "count": cnt}
            for name, cnt in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]

    def list_pending_sync_items(self, user_email: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM library_items
                WHERE user_email = ?
                  AND status IN ('want', 'consumed')
                  AND external_sync_status IN ('pending', 'error')
                ORDER BY updated_at ASC
                """,
                (user_email,),
            ).fetchall()
        return [_row_to_item(r) for r in rows]

    def update_item_sync_state(
        self,
        user_email: str,
        item_id: str,
        *,
        status: str,
        external_id: str = "",
        external_url: str = "",
        error: str = "",
    ) -> None:
        now = utc_now()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT external_id, external_url, external_synced_at FROM library_items WHERE id = ? AND user_email = ?",
                (item_id, user_email),
            ).fetchone()
            if not row:
                return
            ext_id = external_id.strip() or row["external_id"]
            ext_url = sanitize_http_url(external_url) or sanitize_http_url(row["external_url"])
            synced_at = now if status == "synced" else row["external_synced_at"]
            conn.execute(
                """
                UPDATE library_items
                SET external_id = ?, external_url = ?,
                    external_sync_status = ?, external_sync_error = ?,
                    external_synced_at = ?
                WHERE id = ? AND user_email = ?
                """,
                (ext_id, ext_url, status, error[:500], synced_at, item_id, user_email),
            )

    def build_dedupe_index(self, user_email: str, medium: str) -> dict[str, list[dict[str, Any]]]:
        """Fast lookup map keyed by normalized title -> items for deterministic deduplication."""
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM library_items WHERE user_email = ? AND medium = ?",
                (user_email, medium),
            ).fetchall()
        idx: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            item = _row_to_item(r)
            idx.setdefault(item["title_norm"], []).append(item)
        return idx

    # ── Taste Profile & Stats ─────────────────────────────────────────────────

    def get_taste_notes(self, user_email: str, medium: str) -> str:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT notes FROM taste_profiles WHERE user_email = ? AND medium = ?",
                (user_email, medium),
            ).fetchone()
            return str(row["notes"]) if row else ""

    def set_taste_notes(self, user_email: str, medium: str, notes: str) -> str:
        clean = str(notes or "").strip()[:4000]
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO taste_profiles (user_email, medium, notes, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_email, medium) DO UPDATE SET notes = excluded.notes, updated_at = excluded.updated_at
                """,
                (user_email, medium, clean, now),
            )
        return clean

    def compute_taste_summary(self, user_email: str, medium: str) -> dict[str, Any]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM library_items WHERE user_email = ? AND medium = ?",
                (user_email, medium),
            ).fetchall()
        items = [_row_to_item(r) for r in rows]
        status_counts = Counter(it["status"] for it in items)
        rating_counts = Counter(it["rating"] for it in items if it["status"] == "consumed" and it["rating"])
        genre_counts: Counter[str] = Counter()
        status_genre_counts: dict[str, Counter[str]] = {
            "all": Counter(),
            "want": Counter(),
            "consumed": Counter(),
            "passed": Counter(),
        }
        genre_greats: dict[str, list[str]] = {}
        subgenre_counts: Counter[str] = Counter()
        creator_scores: Counter[str] = Counter()
        creator_counts: Counter[str] = Counter()
        decade_counts: Counter[str] = Counter()
        great_items: list[dict[str, Any]] = []
        anti_items: list[dict[str, Any]] = []
        want_items: list[dict[str, Any]] = []

        score_map = {"Great": 3, "Good": 1, "Meh": -1, "Bad": -2}
        for it in items:
            st = it["status"]
            for g in it["genres"]:
                status_genre_counts["all"][g] += 1
                if st in status_genre_counts:
                    status_genre_counts[st][g] += 1
            if st == "want":
                want_items.append(it)
            if st != "consumed":
                continue
            rating = it["rating"]
            weight = score_map.get(rating, 0)
            for g in it["genres"]:
                genre_counts[g] += 1
                if rating == "Great":
                    genre_greats.setdefault(g, []).append(it["title"])
            if it["subgenre"]:
                subgenre_counts[it["subgenre"]] += 1
            if it["creator"]:
                creator_counts[it["creator"]] += 1
                creator_scores[it["creator"]] += max(1, weight) if weight >= 0 else weight
            if it["release_year"]:
                dec = f"{(int(it['release_year']) // 10) * 10}s"
                decade_counts[dec] += 1
            if rating == "Great":
                great_items.append(it)
            elif rating in ("Meh", "Bad"):
                anti_items.append(it)

        # Build genre cards (default genres + any user genres)
        all_genre_names = list(DEFAULT_GENRES.get(medium, []))
        for g, _ in genre_counts.most_common():
            if g not in all_genre_names:
                all_genre_names.append(g)

        genre_cards = []
        for g in all_genre_names:
            greats = genre_greats.get(g, [])[:3]
            genre_cards.append(
                {
                    "name": g,
                    "count": genre_counts.get(g, 0),
                    "great_count": len(genre_greats.get(g, [])),
                    "sample_greats": greats,
                }
            )
        genre_cards.sort(key=lambda c: (-c["count"], c["name"]))

        top_creators = [
            {"name": name, "count": creator_counts[name], "score": score}
            for name, score in creator_scores.most_common(12)
            if score > 0
        ]

        return {
            "medium": medium,
            "total": len(items),
            "counts": {
                "want": status_counts.get("want", 0),
                "consumed": status_counts.get("consumed", 0),
                "passed": status_counts.get("passed", 0),
            },
            "ratings": {r: rating_counts.get(r, 0) for r in VALID_RATINGS},
            "genres": genre_cards,
            "genres_by_status": {
                key: [
                    {"name": name, "count": cnt}
                    for name, cnt in sorted(ctr.items(), key=lambda kv: (-kv[1], kv[0]))
                ]
                for key, ctr in status_genre_counts.items()
            },
            "top_subgenres": [
                {"name": name, "count": cnt} for name, cnt in subgenre_counts.most_common(12)
            ],
            "top_creators": top_creators,
            "decades": [{"decade": d, "count": c} for d, c in sorted(decade_counts.items())],
            "sample_greats": [
                {
                    "id": it["id"],
                    "title": it["title"],
                    "creator": it["creator"],
                    "release_year": it["release_year"],
                    "genres": it["genres"],
                }
                for it in great_items[:16]
            ],
            "anti_count": len(anti_items),
            "want_count": len(want_items),
            "notes": self.get_taste_notes(user_email, medium),
        }

    # ── Exploration Trails ────────────────────────────────────────────────────

    def create_trail(
        self,
        user_email: str,
        *,
        medium: str,
        title: str,
        seed_query: str = "",
        seed_genre: str = "",
        refiners: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        trail_id = new_id("trl")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO trails (id, user_email, medium, title, seed_query, seed_genre, refiners_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trail_id,
                    user_email,
                    medium,
                    title[:160],
                    seed_query[:500],
                    seed_genre[:80],
                    json.dumps(refiners or {}, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        trail = self.get_trail(user_email, trail_id)
        assert trail is not None
        return trail

    def add_trail_step(
        self,
        user_email: str,
        trail_id: str,
        *,
        parent_step_id: str = "",
        depth: int = 0,
        label: str,
        steer_prompt: str = "",
        anchor_title: str = "",
        anchor_creator: str = "",
        picks: list[dict[str, Any]],
        pivot_chips: list[str],
        excluded_titles: list[str],
        model_used: str = "",
    ) -> dict[str, Any]:
        step_id = new_id("stp")
        now = utc_now()
        with self.connect() as conn:
            owner = conn.execute(
                "SELECT id FROM trails WHERE id = ? AND user_email = ?",
                (trail_id, user_email),
            ).fetchone()
            if not owner:
                raise ValueError("Trail not found.")
            conn.execute(
                """
                INSERT INTO trail_steps (
                    id, trail_id, parent_step_id, depth, label, steer_prompt,
                    anchor_title, anchor_creator, picks_json, pivot_chips_json,
                    excluded_titles_json, model_used, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    step_id,
                    trail_id,
                    parent_step_id,
                    depth,
                    label[:120],
                    steer_prompt[:600],
                    anchor_title[:240],
                    anchor_creator[:180],
                    json.dumps(picks, ensure_ascii=False),
                    json.dumps(pivot_chips, ensure_ascii=False),
                    json.dumps(excluded_titles[:120], ensure_ascii=False),
                    model_used[:80],
                    now,
                ),
            )
            conn.execute(
                "UPDATE trails SET updated_at = ? WHERE id = ?",
                (now, trail_id),
            )
            row = conn.execute("SELECT * FROM trail_steps WHERE id = ?", (step_id,)).fetchone()
            assert row is not None
            return _row_to_step(row)

    def get_trail(self, user_email: str, trail_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM trails WHERE id = ? AND user_email = ?",
                (trail_id, user_email),
            ).fetchone()
            if not row:
                return None
            steps = conn.execute(
                "SELECT * FROM trail_steps WHERE trail_id = ? ORDER BY created_at ASC",
                (trail_id,),
            ).fetchall()
        d = dict(row)
        d["refiners"] = _json_loads(d.pop("refiners_json", "{}"), {})
        d["steps"] = [_row_to_step(s) for s in steps]
        return d

    def list_trails(
        self,
        user_email: str,
        *,
        medium: str | None = None,
        limit: int = 12,
    ) -> list[dict[str, Any]]:
        where = ["t.user_email = ?"]
        params: list[Any] = [user_email]
        if medium in VALID_MEDIA:
            where.append("t.medium = ?")
            params.append(medium)
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT t.*,
                       (SELECT COUNT(*) FROM trail_steps s WHERE s.trail_id = t.id) AS step_count
                FROM trails t
                WHERE {' AND '.join(where)}
                ORDER BY t.updated_at DESC
                LIMIT ?
                """,
                [*params, max(1, min(limit, 50))],
            ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["refiners"] = _json_loads(d.pop("refiners_json", "{}"), {})
            out.append(d)
        return out

    def delete_trail(self, user_email: str, trail_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM trails WHERE id = ? AND user_email = ?",
                (trail_id, user_email),
            )
            return cur.rowcount > 0

    # ── Advisor Threads ───────────────────────────────────────────────────────

    def list_advisor_threads(self, user_email: str, limit: int = 30) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM advisor_threads
                WHERE user_email = ?
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (user_email, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def create_advisor_thread(
        self,
        user_email: str,
        *,
        medium: str = "book",
        title: str = "Curator Chat",
    ) -> dict[str, Any]:
        tid = new_id("thr")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO advisor_threads (id, user_email, medium, title, conversation_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, '', ?, ?)
                """,
                (tid, user_email, medium if medium in VALID_MEDIA else "book", title[:120], now, now),
            )
            row = conn.execute("SELECT * FROM advisor_threads WHERE id = ?", (tid,)).fetchone()
            assert row is not None
            return dict(row)

    def get_advisor_thread(self, user_email: str, thread_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_threads WHERE id = ? AND user_email = ?",
                (thread_id, user_email),
            ).fetchone()
            if not row:
                return None
            msgs = conn.execute(
                "SELECT * FROM advisor_messages WHERE thread_id = ? ORDER BY created_at ASC",
                (thread_id,),
            ).fetchall()
        d = dict(row)
        d["messages"] = [
            {
                **dict(m),
                "proposals": _json_loads(m["proposals_json"], []),
                "steps": _json_loads(m["steps_json"], []),
            }
            for m in msgs
        ]
        return d

    def update_advisor_thread(
        self,
        user_email: str,
        thread_id: str,
        *,
        title: str | None = None,
        conversation_id: str | None = None,
    ) -> None:
        now = utc_now()
        with self.connect() as conn:
            if title is not None:
                conn.execute(
                    "UPDATE advisor_threads SET title = ?, updated_at = ? WHERE id = ? AND user_email = ?",
                    (title[:120], now, thread_id, user_email),
                )
            if conversation_id is not None:
                conn.execute(
                    "UPDATE advisor_threads SET conversation_id = ?, updated_at = ? WHERE id = ? AND user_email = ?",
                    (conversation_id[:200], now, thread_id, user_email),
                )

    def append_advisor_message(
        self,
        thread_id: str,
        *,
        role: str,
        content: str,
        proposals: list[dict[str, Any]] | None = None,
        steps: list[dict[str, Any]] | None = None,
        model_used: str = "",
    ) -> dict[str, Any]:
        mid = new_id("msg")
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO advisor_messages (id, thread_id, role, content, proposals_json, steps_json, model_used, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    thread_id,
                    role,
                    content,
                    json.dumps(proposals or [], ensure_ascii=False),
                    json.dumps(steps or [], ensure_ascii=False),
                    model_used[:80],
                    now,
                ),
            )
            conn.execute("UPDATE advisor_threads SET updated_at = ? WHERE id = ?", (now, thread_id))
            row = conn.execute("SELECT * FROM advisor_messages WHERE id = ?", (mid,)).fetchone()
            assert row is not None
            d = dict(row)
            d["proposals"] = _json_loads(d.pop("proposals_json", "[]"), [])
            d["steps"] = _json_loads(d.pop("steps_json", "[]"), [])
            return d

    def delete_advisor_thread(self, user_email: str, thread_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM advisor_threads WHERE id = ? AND user_email = ?",
                (thread_id, user_email),
            )
            return cur.rowcount > 0

    def find_advisor_proposal(
        self,
        user_email: str,
        proposal_id: str,
    ) -> tuple[str, dict[str, Any]] | None:
        """Locate a persisted advisor proposal by ID for ``user_email``."""
        pid = (proposal_id or "").strip()
        if not pid:
            return None
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT m.id, m.proposals_json
                FROM advisor_messages m
                JOIN advisor_threads t ON t.id = m.thread_id
                WHERE t.user_email = ? AND m.proposals_json LIKE ?
                ORDER BY m.created_at DESC
                LIMIT 20
                """,
                (user_email, f"%{pid}%"),
            ).fetchall()
        for row in rows:
            proposals = _json_loads(row["proposals_json"], [])
            for item in proposals:
                if isinstance(item, dict) and str(item.get("id") or "") == pid:
                    return str(row["id"]), item
        return None

    def replace_advisor_proposal(
        self,
        user_email: str,
        proposal_id: str,
        updated: dict[str, Any],
    ) -> bool:
        """Persist updated proposal envelope state (applied/dismissed/undone/failed) on its message."""
        pid = (proposal_id or "").strip()
        if not pid:
            return False
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT m.id, m.proposals_json
                FROM advisor_messages m
                JOIN advisor_threads t ON t.id = m.thread_id
                WHERE t.user_email = ? AND m.proposals_json LIKE ?
                ORDER BY m.created_at DESC
                LIMIT 20
                """,
                (user_email, f"%{pid}%"),
            ).fetchall()
            for row in rows:
                proposals = _json_loads(row["proposals_json"], [])
                changed = False
                for idx, item in enumerate(proposals):
                    if isinstance(item, dict) and str(item.get("id") or "") == pid:
                        proposals[idx] = dict(updated)
                        changed = True
                        break
                if changed:
                    conn.execute(
                        "UPDATE advisor_messages SET proposals_json = ? WHERE id = ?",
                        (json.dumps(proposals, ensure_ascii=False), row["id"]),
                    )
                    return True
        return False

    # ── Usage Tracking ────────────────────────────────────────────────────────

    def record_usage(
        self,
        user_email: str,
        *,
        workflow: str,
        model: str = "",
        usage: dict[str, Any] | None = None,
        auth_mode: str = "api_key",
    ) -> None:
        u = usage or {}
        in_tok = int(u.get("input_tokens") or u.get("promptTokenCount") or 0)
        out_tok = int(u.get("output_tokens") or u.get("candidatesTokenCount") or 0)
        cached_tok = int(
            u.get("cached_tokens")
            or u.get("cache_read_tokens")
            or u.get("cachedContentTokenCount")
            or 0
        )
        tot_tok = int(u.get("total_tokens") or u.get("totalTokenCount") or (in_tok + out_tok))
        clean_mode = (auth_mode or "api_key").strip().lower()[:32]
        est_usd = (
            0.0
            if clean_mode in {"subscription", "oauth"}
            else estimate_cost_usd(model, in_tok, out_tok, cached_tok)
        )
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO usage_log (
                    id, user_email, workflow, model, auth_mode,
                    input_tokens, output_tokens, cached_tokens, total_tokens, est_usd, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id("usg"),
                    user_email,
                    (workflow or "")[:60],
                    (model or "")[:80],
                    clean_mode,
                    in_tok,
                    out_tok,
                    cached_tok,
                    tot_tok,
                    est_usd,
                    utc_now(),
                ),
            )

    def monthly_usage(
        self,
        user_email: str | None = None,
        *,
        month: str = "",
    ) -> dict[str, Any]:
        month_prefix = (month or utc_now()[:7]).strip()[:7]
        with self.connect() as conn:
            if user_email:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(input_tokens), 0) AS input_tokens,
                           COALESCE(SUM(output_tokens), 0) AS output_tokens,
                           COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                           COALESCE(SUM(total_tokens), 0) AS total_tokens,
                           COALESCE(SUM(est_usd), 0.0) AS est_usd,
                           COUNT(*) AS calls
                    FROM usage_log
                    WHERE user_email = ? AND created_at LIKE ?
                    """,
                    (user_email, f"{month_prefix}%"),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(input_tokens), 0) AS input_tokens,
                           COALESCE(SUM(output_tokens), 0) AS output_tokens,
                           COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                           COALESCE(SUM(total_tokens), 0) AS total_tokens,
                           COALESCE(SUM(est_usd), 0.0) AS est_usd,
                           COUNT(*) AS calls
                    FROM usage_log
                    WHERE created_at LIKE ?
                    """,
                    (f"{month_prefix}%",),
                ).fetchone()
        return {
            "month": month_prefix,
            "input_tokens": int(row["input_tokens"] or 0),
            "output_tokens": int(row["output_tokens"] or 0),
            "cached_tokens": int(row["cached_tokens"] or 0),
            "total_tokens": int(row["total_tokens"] or 0),
            "est_usd": round(float(row["est_usd"] or 0.0), 4),
            "calls": int(row["calls"] or 0),
        }

    def monthly_usage_by_user(self, *, month: str = "") -> list[dict[str, Any]]:
        month_prefix = (month or utc_now()[:7]).strip()[:7]
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT user_email,
                       COALESCE(SUM(input_tokens), 0) AS input_tokens,
                       COALESCE(SUM(output_tokens), 0) AS output_tokens,
                       COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                       COALESCE(SUM(total_tokens), 0) AS total_tokens,
                       COALESCE(SUM(est_usd), 0.0) AS est_usd,
                       COUNT(*) AS calls
                FROM usage_log
                WHERE created_at LIKE ?
                GROUP BY user_email
                ORDER BY total_tokens DESC, user_email ASC
                """,
                (f"{month_prefix}%",),
            ).fetchall()
        return [
            {
                "user_email": str(r["user_email"]),
                "input_tokens": int(r["input_tokens"] or 0),
                "output_tokens": int(r["output_tokens"] or 0),
                "cached_tokens": int(r["cached_tokens"] or 0),
                "total_tokens": int(r["total_tokens"] or 0),
                "est_usd": round(float(r["est_usd"] or 0.0), 4),
                "calls": int(r["calls"] or 0),
            }
            for r in rows
        ]

    # ── Sync Meta ─────────────────────────────────────────────────────────────

    def get_sync_meta(self, user_email: str) -> dict[str, str]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT key, value FROM sync_meta WHERE user_email = ?",
                (user_email,),
            ).fetchall()
        return {str(r["key"]): str(r["value"]) for r in rows}

    def set_sync_meta(self, user_email: str, key: str, value: str) -> None:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO sync_meta (user_email, key, value, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_email, key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (user_email, key, str(value), now),
            )

    @staticmethod
    def _all_items(conn: sqlite3.Connection, user_email: str, medium: str) -> list[dict[str, Any]]:
        rows = conn.execute(
            "SELECT * FROM library_items WHERE user_email = ? AND medium = ? ORDER BY updated_at DESC, id",
            (user_email, medium),
        )
        return [_row_to_item(row) for row in rows]

    def export_items(self, user_email: str, medium: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            return self._all_items(conn, user_email, medium)

    def export_user_data(self, user_email: str) -> dict[str, Any]:
        with self.connect() as conn:
            # Keep all parts of the export on the same SQLite snapshot.
            conn.execute("BEGIN")
            books = self._all_items(conn, user_email, "book")
            movies = self._all_items(conn, user_email, "movie")
            notes = dict(conn.execute("SELECT medium, notes FROM taste_profiles WHERE user_email = ?", (user_email,)))
            trails = {}
            for row in conn.execute("SELECT * FROM trails WHERE user_email = ? ORDER BY updated_at DESC, id", (user_email,)):
                trail = dict(row)
                trail["refiners"] = _json_loads(trail.pop("refiners_json"), {})
                trail["steps"] = []
                trail["step_count"] = 0
                trails[trail["id"]] = trail
            for row in conn.execute(
                """SELECT s.* FROM trail_steps s JOIN trails t ON t.id = s.trail_id
                   WHERE t.user_email = ? ORDER BY s.created_at, s.id""",
                (user_email,),
            ):
                trail = trails[row["trail_id"]]
                trail["steps"].append(_row_to_step(row))
                trail["step_count"] += 1
        return {
            "exported_at": utc_now(),
            "user_email": user_email,
            "taste_notes": {medium: notes.get(medium, "") for medium in VALID_MEDIA},
            "books": books,
            "movies": movies,
            "trails": list(trails.values()),
        }
