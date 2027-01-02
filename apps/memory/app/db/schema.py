"""SQLite schema, sanitization helpers, and base database class for Memory."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from toolbox_core.advisor_store import AdvisorStoreConfig, build_advisor_schema_sql
from toolbox_core.push import build_push_schema_sql
from toolbox_core.sqlite import SQLiteDatabase

MEMORY_LEECH_THRESHOLD = 3

_SCRIPT_TAG_RE = re.compile(r"<\s*script\b[^>]*>[\s\S]*?<\s*/\s*script\s*>", re.IGNORECASE)
_FOREIGN_OBJ_RE = re.compile(r"<\s*foreignObject\b[^>]*>[\s\S]*?<\s*/\s*foreignObject\s*>", re.IGNORECASE)
_EVENT_ATTR_RE = re.compile(r"""\s+on[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.IGNORECASE)
_JS_URI_RE = re.compile(r"""(?:href|xlink:href)\s*=\s*(?:"\s*javascript:[^"]*"|'\s*javascript:[^']*')""", re.IGNORECASE)
_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def new_id(prefix: str = "") -> str:
    tok = uuid.uuid4().hex[:12]
    return f"{prefix}_{tok}" if prefix else tok


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def slugify_deck(name: str) -> str:
    clean = _SLUG_NON_ALNUM_RE.sub("-", (name or "").strip().lower()).strip("-")
    return clean[:64] or "general"


def sanitize_svg_markup(raw: str | None) -> str:
    text = (raw or "").strip()
    if not text or "<svg" not in text.lower():
        return ""
    if len(text) > 120_000:
        return ""
    cleaned = _SCRIPT_TAG_RE.sub("", text)
    cleaned = _FOREIGN_OBJ_RE.sub("", cleaned)
    cleaned = _EVENT_ATTR_RE.sub("", cleaned)
    cleaned = _JS_URI_RE.sub("", cleaned)
    start = cleaned.lower().find("<svg")
    end = cleaned.lower().rfind("</svg>")
    if start < 0 or end < 0 or end <= start:
        return ""
    return cleaned[start : end + 6].strip()


def json_loads_safe(raw: Any, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(str(raw))
    except (ValueError, TypeError):
        return default


ADVISOR_STORE_CONFIG = AdvisorStoreConfig(
    owner_col="user_id",
    threads_table="advisor_threads",
    messages_table="advisor_messages",
)

CORE_SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    picture TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'member',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decks (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    slug TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    daily_new_limit INTEGER DEFAULT NULL,
    tts_dialect TEXT NOT NULL DEFAULT '',
    archived INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, slug)
);
CREATE INDEX IF NOT EXISTS idx_decks_user ON decks(user_id, archived, name);

CREATE TABLE IF NOT EXISTS cards (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    deck_id TEXT NOT NULL REFERENCES decks(id) ON DELETE CASCADE,
    card_type TEXT NOT NULL DEFAULT 'basic',
    front TEXT NOT NULL,
    back TEXT NOT NULL DEFAULT '',
    hint TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    front_media_path TEXT NOT NULL DEFAULT '',
    back_media_path TEXT NOT NULL DEFAULT '',
    svg_markup TEXT NOT NULL DEFAULT '',
    tts_dialect TEXT NOT NULL DEFAULT '',
    audio_first INTEGER NOT NULL DEFAULT 0,
    audio_text TEXT NOT NULL DEFAULT '',
    source_app TEXT NOT NULL DEFAULT '',
    source_id TEXT NOT NULL DEFAULT '',
    source_ref_json TEXT NOT NULL DEFAULT '{}',
    source_label TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    dedupe_key TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL DEFAULT 'new',
    stability REAL NOT NULL DEFAULT 0.0,
    difficulty REAL NOT NULL DEFAULT 0.0,
    reps INTEGER NOT NULL DEFAULT 0,
    lapses INTEGER NOT NULL DEFAULT 0,
    interval_days REAL NOT NULL DEFAULT 0.0,
    due_at TEXT NOT NULL,
    last_reviewed_at TEXT NOT NULL DEFAULT '',
    suspended INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cards_user_due ON cards(user_id, suspended, state, due_at);
CREATE INDEX IF NOT EXISTS idx_cards_deck ON cards(user_id, deck_id, suspended);
CREATE INDEX IF NOT EXISTS idx_cards_source ON cards(user_id, source_app, source_id);
CREATE INDEX IF NOT EXISTS idx_cards_dedupe ON cards(user_id, dedupe_key);

CREATE TABLE IF NOT EXISTS review_logs (
    id TEXT PRIMARY KEY,
    client_review_id TEXT NOT NULL DEFAULT '',
    card_id TEXT NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    deck_id TEXT NOT NULL DEFAULT '',
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    grade INTEGER NOT NULL,
    elapsed_ms INTEGER NOT NULL DEFAULT 0,
    interval_days REAL NOT NULL DEFAULT 0.0,
    was_new INTEGER NOT NULL DEFAULT 0,
    prev_state_json TEXT NOT NULL DEFAULT '{}',
    reviewed_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_review_logs_user ON review_logs(user_id, reviewed_at);
CREATE INDEX IF NOT EXISTS idx_review_logs_client ON review_logs(user_id, client_review_id);
CREATE INDEX IF NOT EXISTS idx_review_logs_card ON review_logs(user_id, card_id, reviewed_at);
"""


class MemoryDatabaseBase(SQLiteDatabase):
    """Base SQLite connection and schema manager for Memory."""

    ADVISOR_STORE_CONFIG = ADVISOR_STORE_CONFIG
    advisor_store_config = ADVISOR_STORE_CONFIG

    def __init__(self, db_path: Path | str) -> None:
        super().__init__(db_path)
        self._init_schema()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(CORE_SCHEMA_SQL)
            conn.executescript(build_advisor_schema_sql(ADVISOR_STORE_CONFIG))
            conn.executescript(build_push_schema_sql())

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        clean = (email or "").strip().lower()
        if not clean:
            return None
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE lower(email) = ?", (clean,)).fetchone()
            return dict(row) if row else None

    def upsert_user(
        self,
        *,
        email: str,
        name: str = "",
        picture: str = "",
        role: str = "member",
    ) -> dict[str, Any]:
        clean = (email or "").strip().lower()
        if not clean:
            raise ValueError("User email is required.")
        now = utc_now_iso()
        clean_name = (name or "").strip() or clean.split("@")[0].replace(".", " ").title()
        clean_role = "admin" if str(role or "").strip().lower() == "admin" else "member"
        with self.transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM users WHERE lower(email) = ?",
                (clean,),
            ).fetchone()
            if existing:
                conn.execute(
                    """UPDATE users
                       SET name = CASE WHEN ? != '' THEN ? ELSE name END,
                           picture = CASE WHEN ? != '' THEN ? ELSE picture END,
                           role = ?, updated_at = ?
                       WHERE id = ?""",
                    (clean_name, clean_name, picture, picture, clean_role, now, existing["id"]),
                )
                row = conn.execute("SELECT * FROM users WHERE id = ?", (existing["id"],)).fetchone()
                return dict(row)
            uid = new_id("usr")
            conn.execute(
                """INSERT INTO users (id, email, name, picture, role, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (uid, clean, clean_name, picture, clean_role, now, now),
            )
            row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            return dict(row)

    def ensure_user_for_bridge(self, email: str) -> dict[str, Any]:
        existing = self.get_user_by_email(email)
        if existing:
            return existing
        return self.upsert_user(email=email, role="member")

    @staticmethod
    def _row_to_deck(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["archived"] = bool(d.get("archived"))
        d["daily_new_limit"] = int(d["daily_new_limit"]) if d.get("daily_new_limit") is not None else None
        return d
