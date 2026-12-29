"""SQLite WAL schema, connection lifecycle, pricing helpers, and row serializers for Learn."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.fsrs import preview_intervals

MODEL_PRICING_PER_1M: tuple[tuple[str, tuple[float, float, float]], ...] = (
    ("gemini-4-carbon", (4.00, 20.00, 0.20)),
    ("gemini-4-neon", (3.00, 15.00, 0.15)),
    ("gemini-helium", (0.30, 1.50, 0.03)),
    ("gemini-4-helium", (0.30, 1.50, 0.03)),
    ("gemini-4-hydrogen", (1.50, 7.50, 0.075)),
    ("gemini-nano-banana-3", (2.00, 120.00, 0.20)),
    ("gemini-nano-banana-2", (0.50, 40.00, 0.05)),
    ("gemini-3-pro-image", (2.00, 120.00, 0.20)),
    ("gemini-3.1-flash-image", (0.50, 40.00, 0.05)),
    ("gemini-2.5-flash-image", (0.30, 30.00, 0.03)),
    ("gemini-2.5-flash", (0.30, 2.50, 0.03)),
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL DEFAULT '',
    picture TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'member',
    created_at TEXT NOT NULL,
    last_login_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_preferences (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    fast_mode INTEGER NOT NULL DEFAULT 0,
    pinned_domains_json TEXT NOT NULL DEFAULT '[]',
    hidden_domains_json TEXT NOT NULL DEFAULT '[]',
    custom_domains_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lessons (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    domain_key TEXT NOT NULL DEFAULT 'general',
    domain_name TEXT NOT NULL DEFAULT 'General',
    title TEXT NOT NULL,
    subtitle TEXT NOT NULL DEFAULT '',
    hook TEXT NOT NULL DEFAULT '',
    connections TEXT NOT NULL DEFAULT '',
    key_takeaways_json TEXT NOT NULL DEFAULT '[]',
    threads_json TEXT NOT NULL DEFAULT '[]',
    parent_lesson_id TEXT DEFAULT NULL REFERENCES lessons(id) ON DELETE SET NULL,
    parent_section_id TEXT NOT NULL DEFAULT '',
    root_lesson_id TEXT NOT NULL DEFAULT '',
    depth_level INTEGER NOT NULL DEFAULT 0,
    depth_mode TEXT NOT NULL DEFAULT 'standard',
    status TEXT NOT NULL DEFAULT 'reading',
    model_used TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_opened_at TEXT NOT NULL,
    completed_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_lessons_user_updated
    ON lessons(user_id, last_opened_at DESC);
CREATE INDEX IF NOT EXISTS idx_lessons_parent
    ON lessons(user_id, parent_lesson_id);

CREATE TABLE IF NOT EXISTS lesson_sections (
    id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    heading TEXT NOT NULL,
    body_md TEXT NOT NULL,
    svg_markup TEXT NOT NULL DEFAULT '',
    svg_caption TEXT NOT NULL DEFAULT '',
    threads_json TEXT NOT NULL DEFAULT '[]',
    is_deep_addition INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sections_lesson_pos
    ON lesson_sections(lesson_id, position ASC);

CREATE TABLE IF NOT EXISTS section_expansions (
    id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
    section_id TEXT NOT NULL REFERENCES lesson_sections(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    prompt_focus TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    body_md TEXT NOT NULL,
    threads_json TEXT NOT NULL DEFAULT '[]',
    model_used TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_expansions_section
    ON section_expansions(section_id, created_at ASC);

CREATE TABLE IF NOT EXISTS lesson_media (
    id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
    section_id TEXT NOT NULL DEFAULT '',
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    source TEXT NOT NULL DEFAULT 'wikimedia',
    title TEXT NOT NULL DEFAULT '',
    caption TEXT NOT NULL DEFAULT '',
    attribution TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    filename TEXT NOT NULL,
    mime_type TEXT NOT NULL DEFAULT 'image/jpeg',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_media_lesson
    ON lesson_media(lesson_id, created_at ASC);

CREATE TABLE IF NOT EXISTS lesson_quizzes (
    id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    questions_json TEXT NOT NULL DEFAULT '[]',
    answers_json TEXT NOT NULL DEFAULT '{}',
    score INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'in_progress',
    model_used TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    completed_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_quizzes_lesson
    ON lesson_quizzes(lesson_id, created_at DESC);

CREATE TABLE IF NOT EXISTS flashcards (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    lesson_id TEXT DEFAULT NULL REFERENCES lessons(id) ON DELETE SET NULL,
    section_id TEXT NOT NULL DEFAULT '',
    domain_key TEXT NOT NULL DEFAULT 'general',
    domain_name TEXT NOT NULL DEFAULT 'General',
    lesson_title TEXT NOT NULL DEFAULT '',
    front TEXT NOT NULL,
    back TEXT NOT NULL,
    hint TEXT NOT NULL DEFAULT '',
    media_id TEXT NOT NULL DEFAULT '',
    svg_markup TEXT NOT NULL DEFAULT '',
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
CREATE INDEX IF NOT EXISTS idx_cards_user_due
    ON flashcards(user_id, suspended, due_at ASC);
CREATE INDEX IF NOT EXISTS idx_cards_lesson
    ON flashcards(user_id, lesson_id);

CREATE TABLE IF NOT EXISTS review_logs (
    id TEXT PRIMARY KEY,
    client_review_id TEXT NOT NULL DEFAULT '',
    card_id TEXT NOT NULL REFERENCES flashcards(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    grade INTEGER NOT NULL,
    elapsed_ms INTEGER NOT NULL DEFAULT 0,
    interval_days REAL NOT NULL DEFAULT 0.0,
    reviewed_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_review_logs_user_time
    ON review_logs(user_id, reviewed_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_review_logs_client_id
    ON review_logs(user_id, client_review_id)
    WHERE client_review_id != '';

CREATE TABLE IF NOT EXISTS recommendation_batches (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    scope_type TEXT NOT NULL,
    scope_key TEXT NOT NULL,
    scope_label TEXT NOT NULL DEFAULT '',
    books_json TEXT NOT NULL DEFAULT '[]',
    videos_json TEXT NOT NULL DEFAULT '[]',
    model_used TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recs_user_scope
    ON recommendation_batches(user_id, scope_type, scope_key, created_at DESC);

CREATE TABLE IF NOT EXISTS shelf_items (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL DEFAULT 'book',
    title TEXT NOT NULL,
    creator TEXT NOT NULL DEFAULT '',
    why TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    thumbnail_url TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
    domain_key TEXT NOT NULL DEFAULT 'general',
    domain_name TEXT NOT NULL DEFAULT 'General',
    lesson_id TEXT DEFAULT NULL REFERENCES lessons(id) ON DELETE SET NULL,
    lesson_title TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'saved',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_shelf_user_status
    ON shelf_items(user_id, status, updated_at DESC);

CREATE TABLE IF NOT EXISTS advisor_threads (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    lesson_id TEXT DEFAULT NULL REFERENCES lessons(id) ON DELETE SET NULL,
    title TEXT NOT NULL DEFAULT 'Curiosity Guide',
    conversation_id TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_advisor_threads_user
    ON advisor_threads(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS advisor_messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES advisor_threads(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    proposals_json TEXT NOT NULL DEFAULT '[]',
    steps_json TEXT NOT NULL DEFAULT '[]',
    model TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_advisor_msgs_thread
    ON advisor_messages(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS usage_events (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workflow TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    auth_mode TEXT NOT NULL DEFAULT 'api_key',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    est_usd REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_user_time
    ON usage_events(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS lesson_shares (
    id TEXT PRIMARY KEY,
    owner_user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    owner_name TEXT NOT NULL DEFAULT '',
    owner_email TEXT NOT NULL DEFAULT '',
    lesson_id TEXT NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
    lesson_title TEXT NOT NULL DEFAULT '',
    domain_key TEXT NOT NULL DEFAULT 'general',
    domain_name TEXT NOT NULL DEFAULT 'General',
    note TEXT NOT NULL DEFAULT '',
    include_trail INTEGER NOT NULL DEFAULT 1,
    trail_count INTEGER NOT NULL DEFAULT 1,
    target_artifact_slug TEXT NOT NULL DEFAULT '',
    target_artifact_title TEXT NOT NULL DEFAULT '',
    target_section_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lesson_shares_owner
    ON lesson_shares(owner_user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_lesson_shares_lesson
    ON lesson_shares(lesson_id, created_at DESC);

CREATE TABLE IF NOT EXISTS lesson_share_recipients (
    share_id TEXT NOT NULL REFERENCES lesson_shares(id) ON DELETE CASCADE,
    recipient_email TEXT NOT NULL,
    dismissed_at TEXT NOT NULL DEFAULT '',
    opened_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (share_id, recipient_email)
);
CREATE INDEX IF NOT EXISTS idx_share_recipients_email
    ON lesson_share_recipients(recipient_email, dismissed_at, opened_at, created_at DESC);

CREATE TABLE IF NOT EXISTS lesson_share_accepts (
    share_id TEXT NOT NULL REFERENCES lesson_shares(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    cloned_lesson_id TEXT DEFAULT NULL REFERENCES lessons(id) ON DELETE SET NULL,
    target_section_id TEXT NOT NULL DEFAULT '',
    accepted_at TEXT NOT NULL,
    PRIMARY KEY (share_id, user_id)
);
"""


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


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


def _loads_json(raw: Any, fallback: Any) -> Any:
    if raw is None or raw == "":
        return fallback
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(str(raw))
    except (ValueError, TypeError):
        return fallback


class BaseDatabase:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def connect(self) -> Generator[sqlite3.Connection, None, None]:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 10000;")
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
            existing_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(lessons)").fetchall()
            }
            for col_name, col_def in (
                ("shared_by_name", "TEXT NOT NULL DEFAULT ''"),
                ("shared_note", "TEXT NOT NULL DEFAULT ''"),
                ("source_share_id", "TEXT NOT NULL DEFAULT ''"),
                ("cloned_from_lesson_id", "TEXT NOT NULL DEFAULT ''"),
            ):
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE lessons ADD COLUMN {col_name} {col_def}")
            advisor_msg_cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(advisor_messages)").fetchall()
            }
            if "proposals_json" not in advisor_msg_cols:
                conn.execute(
                    "ALTER TABLE advisor_messages ADD COLUMN proposals_json TEXT NOT NULL DEFAULT '[]'"
                )

    @staticmethod
    def _serialize_expansion(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "lesson_id": str(row["lesson_id"]),
            "section_id": str(row["section_id"]),
            "prompt_focus": str(row["prompt_focus"] or ""),
            "title": str(row["title"]),
            "body_md": str(row["body_md"]),
            "threads": _loads_json(row["threads_json"], []),
            "model_used": str(row["model_used"] or ""),
            "created_at": str(row["created_at"]),
        }

    @staticmethod
    def _serialize_media(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "lesson_id": str(row["lesson_id"]),
            "section_id": str(row["section_id"] or ""),
            "source": str(row["source"]),
            "title": str(row["title"]),
            "caption": str(row["caption"]),
            "attribution": str(row["attribution"]),
            "source_url": str(row["source_url"]),
            "filename": str(row["filename"]),
            "mime_type": str(row["mime_type"]),
            "url": f"/api/lessons/{row['lesson_id']}/media/{row['id']}",
            "created_at": str(row["created_at"]),
        }

    @staticmethod
    def _serialize_quiz(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "lesson_id": str(row["lesson_id"]),
            "questions": _loads_json(row["questions_json"], []),
            "answers": _loads_json(row["answers_json"], {}),
            "score": int(row["score"] or 0),
            "total": int(row["total"] or 0),
            "status": str(row["status"] or "in_progress"),
            "model_used": str(row["model_used"] or ""),
            "created_at": str(row["created_at"]),
            "completed_at": str(row["completed_at"] or ""),
        }

    @staticmethod
    def _serialize_card(row: sqlite3.Row, *, include_previews: bool = False) -> dict[str, Any]:
        card: dict[str, Any] = {
            "id": str(row["id"]),
            "lesson_id": row["lesson_id"],
            "section_id": str(row["section_id"] or ""),
            "domain_key": str(row["domain_key"]),
            "domain_name": str(row["domain_name"]),
            "lesson_title": str(row["lesson_title"] or ""),
            "front": str(row["front"]),
            "back": str(row["back"]),
            "hint": str(row["hint"] or ""),
            "media_id": str(row["media_id"] or ""),
            "media_url": (
                f"/api/lessons/{row['lesson_id']}/media/{row['media_id']}"
                if row["lesson_id"] and row["media_id"]
                else ""
            ),
            "svg_markup": str(row["svg_markup"] or ""),
            "state": str(row["state"]),
            "stability": float(row["stability"] or 0.0),
            "difficulty": float(row["difficulty"] or 0.0),
            "reps": int(row["reps"] or 0),
            "lapses": int(row["lapses"] or 0),
            "interval_days": float(row["interval_days"] or 0.0),
            "due_at": str(row["due_at"]),
            "last_reviewed_at": str(row["last_reviewed_at"] or ""),
            "suspended": bool(row["suspended"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }
        if include_previews:
            card["interval_previews"] = preview_intervals(card)
        return card

    @staticmethod
    def _serialize_rec_batch(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "scope_type": str(row["scope_type"]),
            "scope_key": str(row["scope_key"]),
            "scope_label": str(row["scope_label"]),
            "books": _loads_json(row["books_json"], []),
            "videos": _loads_json(row["videos_json"], []),
            "model_used": str(row["model_used"] or ""),
            "created_at": str(row["created_at"]),
        }

    @staticmethod
    def _serialize_shelf_item(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": str(row["id"]),
            "kind": str(row["kind"]),
            "title": str(row["title"]),
            "creator": str(row["creator"]),
            "why": str(row["why"]),
            "url": str(row["url"]),
            "thumbnail_url": str(row["thumbnail_url"]),
            "meta": _loads_json(row["meta_json"], {}),
            "domain_key": str(row["domain_key"]),
            "domain_name": str(row["domain_name"]),
            "lesson_id": row["lesson_id"],
            "lesson_title": str(row["lesson_title"]),
            "status": str(row["status"]),
            "note": str(row["note"]),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
            "completed_at": str(row["completed_at"] or ""),
        }

    @staticmethod
    def _serialize_share(row: sqlite3.Row, *, recipients: list[str] | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": str(row["id"]),
            "owner_name": str(row["owner_name"] or ""),
            "owner_email": str(row["owner_email"] or ""),
            "lesson_id": str(row["lesson_id"]),
            "lesson_title": str(row["lesson_title"] or ""),
            "domain_key": str(row["domain_key"] or "general"),
            "domain_name": str(row["domain_name"] or "General"),
            "note": str(row["note"] or ""),
            "include_trail": bool(row["include_trail"]),
            "trail_count": int(row["trail_count"] or 1),
            "target_artifact_slug": str(row["target_artifact_slug"] or ""),
            "target_artifact_title": str(row["target_artifact_title"] or ""),
            "target_section_id": str(row["target_section_id"] or ""),
            "created_at": str(row["created_at"]),
        }
        if recipients is not None:
            out["recipients"] = recipients
        return out
