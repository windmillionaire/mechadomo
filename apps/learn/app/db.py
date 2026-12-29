"""SQLite WAL storage for Learn (lessons, rabbit holes, visuals, quizzes, FSRS cards, recs & shelf)."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.fsrs import preview_intervals, schedule_review
from toolbox_core.proposals import extract_proposals_from_text, normalize_proposal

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


class Database:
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
            conn.executescript(
                """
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
            )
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

    # ── Users & Preferences ────────────────────────────────────────────────

    def upsert_user(
        self,
        *,
        email: str,
        name: str = "",
        picture: str = "",
        role: str = "member",
    ) -> dict[str, Any]:
        norm_email = email.strip().lower()
        now = utc_now_iso()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
            if row:
                uid = str(row["id"])
                conn.execute(
                    """UPDATE users
                       SET name = ?, picture = ?, role = ?, last_login_at = ?
                       WHERE id = ?""",
                    (name or row["name"], picture or row["picture"], role, now, uid),
                )
            else:
                uid = new_id("usr")
                conn.execute(
                    """INSERT INTO users (id, email, name, picture, role, created_at, last_login_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (uid, norm_email, name or norm_email.split("@")[0], picture, role, now, now),
                )
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        return dict(updated)

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def list_users(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM users ORDER BY LOWER(name) ASC, LOWER(email) ASC").fetchall()
        return [dict(r) for r in rows]

    def get_preferences(self, user_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM user_preferences WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        if not row:
            return {
                "fast_mode": False,
                "pinned_domains": [],
                "hidden_domains": [],
                "custom_domains": [],
            }
        return {
            "fast_mode": bool(row["fast_mode"]),
            "pinned_domains": _loads_json(row["pinned_domains_json"], []),
            "hidden_domains": _loads_json(row["hidden_domains_json"], []),
            "custom_domains": _loads_json(row["custom_domains_json"], []),
        }

    def update_preferences(
        self,
        user_id: str,
        *,
        fast_mode: bool | None = None,
        pinned_domains: list[str] | None = None,
        hidden_domains: list[str] | None = None,
        custom_domains: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        cur = self.get_preferences(user_id)
        next_fast = cur["fast_mode"] if fast_mode is None else bool(fast_mode)
        next_pinned = cur["pinned_domains"] if pinned_domains is None else [
            str(k).strip().lower() for k in pinned_domains if str(k).strip()
        ][:24]
        next_hidden = cur["hidden_domains"] if hidden_domains is None else [
            str(k).strip().lower() for k in hidden_domains if str(k).strip()
        ][:30]
        next_custom = cur["custom_domains"] if custom_domains is None else custom_domains[:16]
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO user_preferences
                   (user_id, fast_mode, pinned_domains_json, hidden_domains_json, custom_domains_json, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET
                     fast_mode = excluded.fast_mode,
                     pinned_domains_json = excluded.pinned_domains_json,
                     hidden_domains_json = excluded.hidden_domains_json,
                     custom_domains_json = excluded.custom_domains_json,
                     updated_at = excluded.updated_at""",
                (
                    user_id,
                    1 if next_fast else 0,
                    json.dumps(next_pinned),
                    json.dumps(next_hidden),
                    json.dumps(next_custom),
                    now,
                ),
            )
        return self.get_preferences(user_id)

    # ── Lessons, Sections, Expansions & Media ──────────────────────────────

    def create_lesson(
        self,
        user_id: str,
        *,
        domain_key: str,
        domain_name: str,
        title: str,
        subtitle: str = "",
        hook: str = "",
        connections: str = "",
        key_takeaways: list[str] | None = None,
        threads: list[dict[str, Any]] | None = None,
        sections: list[dict[str, Any]] | None = None,
        parent_lesson_id: str | None = None,
        parent_section_id: str = "",
        depth_mode: str = "standard",
        model_used: str = "",
    ) -> dict[str, Any]:
        lid = new_id("lsn")
        now = utc_now_iso()
        root_lesson_id = lid
        depth_level = 0

        with self.connect() as conn:
            if parent_lesson_id:
                parent = conn.execute(
                    "SELECT id, root_lesson_id, depth_level FROM lessons WHERE id = ? AND user_id = ?",
                    (parent_lesson_id, user_id),
                ).fetchone()
                if parent:
                    root_lesson_id = str(parent["root_lesson_id"] or parent["id"])
                    depth_level = int(parent["depth_level"] or 0) + 1
                else:
                    parent_lesson_id = None

            conn.execute(
                """INSERT INTO lessons (
                    id, user_id, domain_key, domain_name, title, subtitle, hook, connections,
                    key_takeaways_json, threads_json, parent_lesson_id, parent_section_id,
                    root_lesson_id, depth_level, depth_mode, status, model_used,
                    created_at, updated_at, last_opened_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'reading', ?, ?, ?, ?, '')""",
                (
                    lid,
                    user_id,
                    domain_key.strip().lower() or "general",
                    domain_name.strip() or "General",
                    title.strip()[:180],
                    subtitle.strip()[:260],
                    hook.strip()[:1200],
                    connections.strip()[:2400],
                    json.dumps(list(key_takeaways or []), ensure_ascii=False),
                    json.dumps(list(threads or []), ensure_ascii=False),
                    parent_lesson_id,
                    parent_section_id or "",
                    root_lesson_id,
                    depth_level,
                    "deep" if depth_mode == "deep" else "standard",
                    model_used[:80],
                    now,
                    now,
                    now,
                ),
            )

            for idx, sec in enumerate(sections or []):
                sid = new_id("sec")
                conn.execute(
                    """INSERT INTO lesson_sections (
                        id, lesson_id, user_id, position, heading, body_md,
                        svg_markup, svg_caption, threads_json, is_deep_addition, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        sid,
                        lid,
                        user_id,
                        idx,
                        str(sec.get("heading") or f"Part {idx + 1}").strip()[:180],
                        str(sec.get("body_md") or "").strip(),
                        str(sec.get("svg_markup") or "").strip(),
                        str(sec.get("svg_caption") or "").strip()[:240],
                        json.dumps(list(sec.get("threads") or []), ensure_ascii=False),
                        1 if sec.get("is_deep_addition") else 0,
                        now,
                    ),
                )

        bundle = self.get_lesson_bundle(user_id, lid)
        assert bundle is not None
        return bundle

    def append_deep_sections(
        self,
        user_id: str,
        lesson_id: str,
        *,
        new_sections: list[dict[str, Any]],
        extra_takeaways: list[str] | None = None,
        extra_threads: list[dict[str, Any]] | None = None,
        model_used: str = "",
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM lessons WHERE id = ? AND user_id = ?",
                (lesson_id, user_id),
            ).fetchone()
            if not row:
                return None
            max_pos_row = conn.execute(
                "SELECT COALESCE(MAX(position), -1) AS mx FROM lesson_sections WHERE lesson_id = ?",
                (lesson_id,),
            ).fetchone()
            pos = int(max_pos_row["mx"]) + 1
            for sec in new_sections:
                sid = new_id("sec")
                conn.execute(
                    """INSERT INTO lesson_sections (
                        id, lesson_id, user_id, position, heading, body_md,
                        svg_markup, svg_caption, threads_json, is_deep_addition, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                    (
                        sid,
                        lesson_id,
                        user_id,
                        pos,
                        str(sec.get("heading") or "Going Deeper").strip()[:180],
                        str(sec.get("body_md") or "").strip(),
                        str(sec.get("svg_markup") or "").strip(),
                        str(sec.get("svg_caption") or "").strip()[:240],
                        json.dumps(list(sec.get("threads") or []), ensure_ascii=False),
                        now,
                    ),
                )
                pos += 1

            takeaways = _loads_json(row["key_takeaways_json"], [])
            for item in extra_takeaways or []:
                txt = str(item or "").strip()
                if txt and txt not in takeaways:
                    takeaways.append(txt)
            threads = _loads_json(row["threads_json"], [])
            seen_titles = {str(t.get("title") or "").lower() for t in threads if isinstance(t, dict)}
            for th in extra_threads or []:
                if isinstance(th, dict):
                    t_title = str(th.get("title") or "").strip()
                    if t_title and t_title.lower() not in seen_titles:
                        threads.append(th)
                        seen_titles.add(t_title.lower())

            conn.execute(
                """UPDATE lessons
                   SET depth_mode = 'deep',
                       key_takeaways_json = ?,
                       threads_json = ?,
                       model_used = COALESCE(NULLIF(?, ''), model_used),
                       updated_at = ?,
                       last_opened_at = ?
                   WHERE id = ? AND user_id = ?""",
                (
                    json.dumps(takeaways[:10], ensure_ascii=False),
                    json.dumps(threads[:10], ensure_ascii=False),
                    model_used[:80],
                    now,
                    now,
                    lesson_id,
                    user_id,
                ),
            )
        return self.get_lesson_bundle(user_id, lesson_id)

    def add_section_expansion(
        self,
        user_id: str,
        lesson_id: str,
        section_id: str,
        *,
        prompt_focus: str = "",
        title: str,
        body_md: str,
        threads: list[dict[str, Any]] | None = None,
        model_used: str = "",
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        eid = new_id("exp")
        with self.connect() as conn:
            sec = conn.execute(
                "SELECT id FROM lesson_sections WHERE id = ? AND lesson_id = ? AND user_id = ?",
                (section_id, lesson_id, user_id),
            ).fetchone()
            if not sec:
                return None
            conn.execute(
                """INSERT INTO section_expansions (
                    id, lesson_id, section_id, user_id, prompt_focus, title, body_md,
                    threads_json, model_used, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    eid,
                    lesson_id,
                    section_id,
                    user_id,
                    prompt_focus.strip()[:200],
                    title.strip()[:180],
                    body_md.strip(),
                    json.dumps(list(threads or []), ensure_ascii=False),
                    model_used[:80],
                    now,
                ),
            )
            conn.execute(
                "UPDATE lessons SET updated_at = ?, last_opened_at = ? WHERE id = ? AND user_id = ?",
                (now, now, lesson_id, user_id),
            )
            row = conn.execute("SELECT * FROM section_expansions WHERE id = ?", (eid,)).fetchone()
        return self._serialize_expansion(row)

    def add_lesson_media(
        self,
        user_id: str,
        lesson_id: str,
        *,
        section_id: str = "",
        source: str,
        title: str,
        caption: str = "",
        attribution: str = "",
        source_url: str = "",
        filename: str,
        mime_type: str = "image/jpeg",
        created_at: str | None = None,
    ) -> dict[str, Any]:
        mid = new_id("med")
        now = (created_at or "").strip() or utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO lesson_media (
                    id, lesson_id, section_id, user_id, source, title, caption,
                    attribution, source_url, filename, mime_type, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    mid,
                    lesson_id,
                    section_id or "",
                    user_id,
                    source,
                    title.strip()[:200],
                    caption.strip()[:400],
                    attribution.strip()[:300],
                    source_url.strip()[:500],
                    filename,
                    mime_type,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM lesson_media WHERE id = ?", (mid,)).fetchone()
        return self._serialize_media(row)

    def list_lesson_media(self, user_id: str, lesson_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM lesson_media
                   WHERE lesson_id = ? AND user_id = ?
                   ORDER BY created_at ASC""",
                (lesson_id, user_id),
            ).fetchall()
        return [self._serialize_media(r) for r in rows]

    def delete_lesson_media(self, user_id: str, lesson_id: str, media_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM lesson_media WHERE id = ? AND lesson_id = ? AND user_id = ?",
                (media_id, lesson_id, user_id),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                "DELETE FROM lesson_media WHERE id = ? AND lesson_id = ? AND user_id = ?",
                (media_id, lesson_id, user_id),
            )
            conn.execute(
                "UPDATE flashcards SET media_id = '' WHERE user_id = ? AND media_id = ?",
                (user_id, media_id),
            )
        return self._serialize_media(row)

    def get_lesson_media_item(self, user_id: str, lesson_id: str, media_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM lesson_media WHERE id = ? AND lesson_id = ? AND user_id = ?",
                (media_id, lesson_id, user_id),
            ).fetchone()
        return self._serialize_media(row) if row else None

    def get_media_by_id(self, user_id: str, media_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM lesson_media WHERE id = ? AND user_id = ?",
                (media_id, user_id),
            ).fetchone()
        return self._serialize_media(row) if row else None

    def touch_lesson_opened(self, user_id: str, lesson_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE lessons SET last_opened_at = ? WHERE id = ? AND user_id = ?",
                (utc_now_iso(), lesson_id, user_id),
            )

    def mark_lesson_status(self, user_id: str, lesson_id: str, status: str) -> dict[str, Any] | None:
        clean = "completed" if status == "completed" else "reading"
        now = utc_now_iso()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT completed_at FROM lessons WHERE id = ? AND user_id = ?",
                (lesson_id, user_id),
            ).fetchone()
            if not row:
                return None
            completed_at = row["completed_at"] or now if clean == "completed" else ""
            conn.execute(
                """UPDATE lessons
                   SET status = ?, completed_at = ?, updated_at = ?, last_opened_at = ?
                   WHERE id = ? AND user_id = ?""",
                (clean, completed_at, now, now, lesson_id, user_id),
            )
        return self.get_lesson_bundle(user_id, lesson_id)

    def delete_lesson(self, user_id: str, lesson_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM lessons WHERE id = ? AND user_id = ?",
                (lesson_id, user_id),
            )
        return cur.rowcount > 0

    def get_lesson_row(self, user_id: str, lesson_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM lessons WHERE id = ? AND user_id = ?",
                (lesson_id, user_id),
            ).fetchone()
        return dict(row) if row else None

    def find_existing_lesson_by_title(
        self,
        user_id: str,
        title: str,
        *,
        parent_lesson_id: str | None = None,
    ) -> str | None:
        """Find an existing lesson for this user matching title (case-insensitive) to avoid duplicate regeneration."""
        clean = " ".join((title or "").split()).strip()
        if not clean:
            return None
        with self.connect() as conn:
            if parent_lesson_id:
                row = conn.execute(
                    """SELECT id FROM lessons
                       WHERE user_id = ? AND parent_lesson_id = ? AND LOWER(TRIM(title)) = LOWER(?)
                       ORDER BY last_opened_at DESC LIMIT 1""",
                    (user_id, parent_lesson_id, clean),
                ).fetchone()
                if row:
                    return str(row["id"])
            row = conn.execute(
                """SELECT id FROM lessons
                   WHERE user_id = ? AND LOWER(TRIM(title)) = LOWER(?)
                   ORDER BY last_opened_at DESC LIMIT 1""",
                (user_id, clean),
            ).fetchone()
        return str(row["id"]) if row else None

    def get_lesson_bundle(self, user_id: str, lesson_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM lessons WHERE id = ? AND user_id = ?",
                (lesson_id, user_id),
            ).fetchone()
            if not row:
                return None

            sec_rows = conn.execute(
                "SELECT * FROM lesson_sections WHERE lesson_id = ? ORDER BY position ASC",
                (lesson_id,),
            ).fetchall()
            exp_rows = conn.execute(
                "SELECT * FROM section_expansions WHERE lesson_id = ? ORDER BY created_at ASC",
                (lesson_id,),
            ).fetchall()
            media_rows = conn.execute(
                "SELECT * FROM lesson_media WHERE lesson_id = ? ORDER BY created_at ASC",
                (lesson_id,),
            ).fetchall()
            quiz_row = conn.execute(
                "SELECT * FROM lesson_quizzes WHERE lesson_id = ? ORDER BY created_at DESC LIMIT 1",
                (lesson_id,),
            ).fetchone()
            card_rows = conn.execute(
                "SELECT * FROM flashcards WHERE user_id = ? AND lesson_id = ? ORDER BY created_at ASC",
                (user_id, lesson_id),
            ).fetchall()
            child_rows = conn.execute(
                """SELECT id, title, domain_key, domain_name, status, parent_section_id, created_at
                   FROM lessons WHERE user_id = ? AND parent_lesson_id = ?
                   ORDER BY created_at ASC""",
                (user_id, lesson_id),
            ).fetchall()
            rec_row = conn.execute(
                """SELECT * FROM recommendation_batches
                   WHERE user_id = ? AND scope_type = 'lesson' AND scope_key = ?
                   ORDER BY created_at DESC LIMIT 1""",
                (user_id, lesson_id),
            ).fetchone()

            # Build breadcrumb ancestor chain safely (guard against cycles)
            breadcrumbs: list[dict[str, str]] = []
            seen_ids = {str(row["id"])}
            cur_parent = row["parent_lesson_id"]
            while cur_parent and cur_parent not in seen_ids and len(breadcrumbs) < 12:
                seen_ids.add(str(cur_parent))
                p = conn.execute(
                    "SELECT id, title, domain_name, parent_lesson_id FROM lessons WHERE id = ? AND user_id = ?",
                    (cur_parent, user_id),
                ).fetchone()
                if not p:
                    break
                breadcrumbs.append(
                    {
                        "id": str(p["id"]),
                        "title": str(p["title"]),
                        "domain_name": str(p["domain_name"]),
                    }
                )
                cur_parent = p["parent_lesson_id"]
            breadcrumbs.reverse()

        exp_by_section: dict[str, list[dict[str, Any]]] = {}
        for er in exp_rows:
            exp_by_section.setdefault(str(er["section_id"]), []).append(self._serialize_expansion(er))

        media_list = [self._serialize_media(mr) for mr in media_rows]
        sections: list[dict[str, Any]] = []
        for sr in sec_rows:
            sid = str(sr["id"])
            sections.append(
                {
                    "id": sid,
                    "position": int(sr["position"]),
                    "heading": str(sr["heading"]),
                    "body_md": str(sr["body_md"]),
                    "svg_markup": str(sr["svg_markup"]),
                    "svg_caption": str(sr["svg_caption"]),
                    "threads": _loads_json(sr["threads_json"], []),
                    "is_deep_addition": bool(sr["is_deep_addition"]),
                    "expansions": exp_by_section.get(sid, []),
                    "created_at": str(sr["created_at"]),
                }
            )

        return {
            "id": str(row["id"]),
            "domain_key": str(row["domain_key"]),
            "domain_name": str(row["domain_name"]),
            "title": str(row["title"]),
            "subtitle": str(row["subtitle"]),
            "hook": str(row["hook"]),
            "connections": str(row["connections"]),
            "key_takeaways": _loads_json(row["key_takeaways_json"], []),
            "threads": _loads_json(row["threads_json"], []),
            "parent_lesson_id": row["parent_lesson_id"],
            "parent_section_id": str(row["parent_section_id"] or ""),
            "root_lesson_id": str(row["root_lesson_id"] or row["id"]),
            "depth_level": int(row["depth_level"] or 0),
            "depth_mode": str(row["depth_mode"] or "standard"),
            "status": str(row["status"] or "reading"),
            "model_used": str(row["model_used"] or ""),
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
            "last_opened_at": str(row["last_opened_at"]),
            "completed_at": str(row["completed_at"] or ""),
            "shared_by_name": str(row["shared_by_name"] or ""),
            "shared_note": str(row["shared_note"] or ""),
            "source_share_id": str(row["source_share_id"] or ""),
            "breadcrumbs": breadcrumbs,
            "children": [dict(c) for c in child_rows],
            "sections": sections,
            "media": media_list,
            "quiz": self._serialize_quiz(quiz_row) if quiz_row else None,
            "cards": [self._serialize_card(c) for c in card_rows],
            "recommendations": self._serialize_rec_batch(rec_row) if rec_row else None,
        }

    def list_lessons(
        self,
        user_id: str,
        *,
        domain_key: str = "",
        query: str = "",
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            clauses = ["l.user_id = ?"]
            params: list[Any] = [user_id]
            if domain_key:
                clauses.append("l.domain_key = ?")
                params.append(domain_key.strip().lower())
            if query:
                q = f"%{query.strip().lower()}%"
                clauses.append("(LOWER(l.title) LIKE ? OR LOWER(l.subtitle) LIKE ? OR LOWER(l.domain_name) LIKE ?)")
                params.extend([q, q, q])
            where_sql = " AND ".join(clauses)
            rows = conn.execute(
                f"""SELECT l.*,
                       (SELECT COUNT(*) FROM flashcards f WHERE f.lesson_id = l.id AND f.user_id = l.user_id) AS card_count,
                       (SELECT COUNT(*) FROM section_expansions e WHERE e.lesson_id = l.id) AS expansion_count,
                       (SELECT COUNT(*) FROM lesson_media m WHERE m.lesson_id = l.id) AS media_count,
                       (SELECT q.score FROM lesson_quizzes q WHERE q.lesson_id = l.id AND q.status = 'completed'
                        ORDER BY q.completed_at DESC LIMIT 1) AS best_quiz_score,
                       (SELECT q.total FROM lesson_quizzes q WHERE q.lesson_id = l.id AND q.status = 'completed'
                        ORDER BY q.completed_at DESC LIMIT 1) AS best_quiz_total
                    FROM lessons l
                    WHERE {where_sql}
                    ORDER BY l.last_opened_at DESC
                    LIMIT ?""",
                (*params, limit),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "id": str(r["id"]),
                    "domain_key": str(r["domain_key"]),
                    "domain_name": str(r["domain_name"]),
                    "title": str(r["title"]),
                    "subtitle": str(r["subtitle"]),
                    "hook": str(r["hook"]),
                    "parent_lesson_id": r["parent_lesson_id"],
                    "root_lesson_id": str(r["root_lesson_id"] or r["id"]),
                    "depth_level": int(r["depth_level"] or 0),
                    "depth_mode": str(r["depth_mode"] or "standard"),
                    "status": str(r["status"] or "reading"),
                    "card_count": int(r["card_count"] or 0),
                    "expansion_count": int(r["expansion_count"] or 0),
                    "media_count": int(r["media_count"] or 0),
                    "quiz_score": r["best_quiz_score"],
                    "quiz_total": r["best_quiz_total"],
                    "created_at": str(r["created_at"]),
                    "updated_at": str(r["updated_at"]),
                    "last_opened_at": str(r["last_opened_at"]),
                    "completed_at": str(r["completed_at"] or ""),
                    "shared_by_name": str(r["shared_by_name"] or ""),
                    "shared_note": str(r["shared_note"] or ""),
                }
            )
        return out

    def get_continue_lesson(self, user_id: str) -> dict[str, Any] | None:
        """Return the most recently opened unfinished lesson (or None)."""
        with self.connect() as conn:
            row = conn.execute(
                """SELECT id, title, subtitle, domain_key, domain_name, depth_level, last_opened_at
                   FROM lessons
                   WHERE user_id = ? AND status = 'reading'
                   ORDER BY last_opened_at DESC
                   LIMIT 1""",
                (user_id,),
            ).fetchone()
        return dict(row) if row else None

    def list_explored_titles(self, user_id: str, *, domain_key: str = "", limit: int = 80) -> list[str]:
        with self.connect() as conn:
            if domain_key:
                rows = conn.execute(
                    """SELECT title FROM lessons
                       WHERE user_id = ? AND domain_key = ?
                       ORDER BY created_at DESC LIMIT ?""",
                    (user_id, domain_key.strip().lower(), limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT title FROM lessons WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                    (user_id, limit),
                ).fetchall()
        return [str(r["title"]) for r in rows]

    # ── Quizzes ────────────────────────────────────────────────────────────

    def create_quiz(
        self,
        user_id: str,
        lesson_id: str,
        *,
        questions: list[dict[str, Any]],
        model_used: str = "",
    ) -> dict[str, Any]:
        qid = new_id("qiz")
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO lesson_quizzes (
                    id, lesson_id, user_id, questions_json, answers_json,
                    score, total, status, model_used, created_at, completed_at
                ) VALUES (?, ?, ?, ?, '{}', 0, ?, 'in_progress', ?, ?, '')""",
                (
                    qid,
                    lesson_id,
                    user_id,
                    json.dumps(questions, ensure_ascii=False),
                    len(questions),
                    model_used[:80],
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM lesson_quizzes WHERE id = ?", (qid,)).fetchone()
        return self._serialize_quiz(row)

    def get_quiz(self, user_id: str, quiz_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM lesson_quizzes WHERE id = ? AND user_id = ?",
                (quiz_id, user_id),
            ).fetchone()
        return self._serialize_quiz(row) if row else None

    def save_quiz_result(
        self,
        user_id: str,
        quiz_id: str,
        *,
        answers: dict[str, Any],
        score: int,
        total: int,
        complete: bool = True,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        status = "completed" if complete else "in_progress"
        completed_at = now if complete else ""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT lesson_id FROM lesson_quizzes WHERE id = ? AND user_id = ?",
                (quiz_id, user_id),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                """UPDATE lesson_quizzes
                   SET answers_json = ?, score = ?, total = ?, status = ?, completed_at = ?
                   WHERE id = ? AND user_id = ?""",
                (
                    json.dumps(answers, ensure_ascii=False),
                    int(score),
                    int(total),
                    status,
                    completed_at,
                    quiz_id,
                    user_id,
                ),
            )
            if complete:
                conn.execute(
                    """UPDATE lessons
                       SET status = 'completed',
                           completed_at = CASE WHEN completed_at = '' THEN ? ELSE completed_at END,
                           updated_at = ?
                       WHERE id = ? AND user_id = ?""",
                    (now, now, row["lesson_id"], user_id),
                )
            updated = conn.execute("SELECT * FROM lesson_quizzes WHERE id = ?", (quiz_id,)).fetchone()
        return self._serialize_quiz(updated)

    # ── Flashcards & FSRS Reviews ──────────────────────────────────────────

    def create_card(
        self,
        user_id: str,
        *,
        front: str,
        back: str,
        hint: str = "",
        lesson_id: str | None = None,
        section_id: str = "",
        domain_key: str = "general",
        domain_name: str = "General",
        lesson_title: str = "",
        media_id: str = "",
        svg_markup: str = "",
    ) -> dict[str, Any]:
        cid = new_id("crd")
        now = utc_now_iso()
        with self.connect() as conn:
            if lesson_id:
                lsn = conn.execute(
                    "SELECT title, domain_key, domain_name FROM lessons WHERE id = ? AND user_id = ?",
                    (lesson_id, user_id),
                ).fetchone()
                if lsn:
                    lesson_title = lesson_title or str(lsn["title"])
                    domain_key = domain_key if domain_key != "general" else str(lsn["domain_key"])
                    domain_name = domain_name if domain_name != "General" else str(lsn["domain_name"])
                else:
                    lesson_id = None
            conn.execute(
                """INSERT INTO flashcards (
                    id, user_id, lesson_id, section_id, domain_key, domain_name, lesson_title,
                    front, back, hint, media_id, svg_markup,
                    state, stability, difficulty, reps, lapses, interval_days,
                    due_at, last_reviewed_at, suspended, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', 0.0, 0.0, 0, 0, 0.0, ?, '', 0, ?, ?)""",
                (
                    cid,
                    user_id,
                    lesson_id,
                    section_id or "",
                    domain_key.strip().lower() or "general",
                    domain_name.strip() or "General",
                    lesson_title.strip()[:180],
                    front.strip()[:800],
                    back.strip()[:1600],
                    hint.strip()[:300],
                    media_id or "",
                    svg_markup.strip(),
                    now,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM flashcards WHERE id = ?", (cid,)).fetchone()
        return self._serialize_card(row)

    def update_card(
        self,
        user_id: str,
        card_id: str,
        *,
        front: str | None = None,
        back: str | None = None,
        hint: str | None = None,
        suspended: bool | None = None,
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM flashcards WHERE id = ? AND user_id = ?",
                (card_id, user_id),
            ).fetchone()
            if not row:
                return None
            n_front = row["front"] if front is None else front.strip()[:800]
            n_back = row["back"] if back is None else back.strip()[:1600]
            n_hint = row["hint"] if hint is None else hint.strip()[:300]
            n_susp = row["suspended"] if suspended is None else (1 if suspended else 0)
            conn.execute(
                """UPDATE flashcards
                   SET front = ?, back = ?, hint = ?, suspended = ?, updated_at = ?
                   WHERE id = ? AND user_id = ?""",
                (n_front, n_back, n_hint, n_susp, utc_now_iso(), card_id, user_id),
            )
            updated = conn.execute("SELECT * FROM flashcards WHERE id = ?", (card_id,)).fetchone()
        return self._serialize_card(updated)

    def delete_card(self, user_id: str, card_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM flashcards WHERE id = ? AND user_id = ?",
                (card_id, user_id),
            )
        return cur.rowcount > 0

    def list_cards(
        self,
        user_id: str,
        *,
        domain_key: str = "",
        lesson_id: str = "",
        query: str = "",
        include_suspended: bool = True,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if domain_key:
            clauses.append("domain_key = ?")
            params.append(domain_key.strip().lower())
        if lesson_id:
            clauses.append("lesson_id = ?")
            params.append(lesson_id)
        if not include_suspended:
            clauses.append("suspended = 0")
        if query:
            q = f"%{query.strip().lower()}%"
            clauses.append("(LOWER(front) LIKE ? OR LOWER(back) LIKE ? OR LOWER(lesson_title) LIKE ?)")
            params.extend([q, q, q])
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM flashcards WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT 500",
                params,
            ).fetchall()
        return [self._serialize_card(r) for r in rows]

    def get_due_queue(
        self,
        user_id: str,
        *,
        domain_key: str = "",
        limit: int = 30,
        include_upcoming: bool = False,
    ) -> dict[str, Any]:
        now_iso = utc_now_iso()
        clauses = ["user_id = ?", "suspended = 0"]
        params: list[Any] = [user_id]
        if domain_key:
            clauses.append("domain_key = ?")
            params.append(domain_key.strip().lower())
        base_where = " AND ".join(clauses)

        with self.connect() as conn:
            due_count = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM flashcards WHERE {base_where} AND due_at <= ?",
                    (*params, now_iso),
                ).fetchone()[0]
            )
            total_active = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM flashcards WHERE {base_where}",
                    params,
                ).fetchone()[0]
            )
            if include_upcoming:
                rows = conn.execute(
                    f"SELECT * FROM flashcards WHERE {base_where} ORDER BY due_at ASC LIMIT ?",
                    (*params, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT * FROM flashcards WHERE {base_where} AND due_at <= ? ORDER BY due_at ASC LIMIT ?",
                    (*params, now_iso, limit),
                ).fetchall()
            reviewed_today = int(
                conn.execute(
                    "SELECT COUNT(*) FROM review_logs WHERE user_id = ? AND reviewed_at >= ?",
                    (user_id, now_iso[:10] + "T00:00:00Z"),
                ).fetchone()[0]
            )
        return {
            "due_count": due_count,
            "total_cards": total_active,
            "reviewed_today": reviewed_today,
            "cards": [self._serialize_card(r, include_previews=True) for r in rows],
        }

    def record_card_review(
        self,
        user_id: str,
        card_id: str,
        *,
        grade: int,
        elapsed_ms: int = 0,
        client_review_id: str = "",
        reviewed_at: str = "",
    ) -> dict[str, Any] | None:
        now_iso = utc_now_iso()
        with self.connect() as conn:
            if client_review_id:
                existing = conn.execute(
                    "SELECT card_id FROM review_logs WHERE user_id = ? AND client_review_id = ?",
                    (user_id, client_review_id),
                ).fetchone()
                if existing:
                    row = conn.execute(
                        "SELECT * FROM flashcards WHERE id = ? AND user_id = ?",
                        (existing["card_id"], user_id),
                    ).fetchone()
                    return {"duplicate": True, "card": self._serialize_card(row) if row else None}

            row = conn.execute(
                "SELECT * FROM flashcards WHERE id = ? AND user_id = ?",
                (card_id, user_id),
            ).fetchone()
            if not row:
                return None

            ts_dt = datetime.now(UTC)
            if reviewed_at:
                try:
                    raw = reviewed_at[:-1] + "+00:00" if reviewed_at.endswith("Z") else reviewed_at
                    parsed = datetime.fromisoformat(raw)
                    ts_dt = (parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed).astimezone(UTC)
                except ValueError:
                    pass

            nxt = schedule_review(dict(row), int(grade), now=ts_dt)
            conn.execute(
                """UPDATE flashcards
                   SET state = ?, stability = ?, difficulty = ?, reps = ?, lapses = ?,
                       interval_days = ?, due_at = ?, last_reviewed_at = ?, updated_at = ?
                   WHERE id = ? AND user_id = ?""",
                (
                    nxt["state"],
                    nxt["stability"],
                    nxt["difficulty"],
                    nxt["reps"],
                    nxt["lapses"],
                    nxt["interval_days"],
                    nxt["due_at"],
                    nxt["last_reviewed_at"],
                    now_iso,
                    card_id,
                    user_id,
                ),
            )
            conn.execute(
                """INSERT INTO review_logs (
                    id, client_review_id, card_id, user_id, grade, elapsed_ms,
                    interval_days, reviewed_at, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    new_id("rev"),
                    client_review_id.strip()[:120],
                    card_id,
                    user_id,
                    int(grade),
                    max(0, int(elapsed_ms or 0)),
                    nxt["interval_days"],
                    nxt["last_reviewed_at"],
                    now_iso,
                ),
            )
            updated = conn.execute("SELECT * FROM flashcards WHERE id = ?", (card_id,)).fetchone()
        return {"duplicate": False, "card": self._serialize_card(updated), "schedule": nxt}

    # ── Recommendations & Reading/Watch Shelf ──────────────────────────────

    def save_recommendation_batch(
        self,
        user_id: str,
        *,
        scope_type: str,
        scope_key: str,
        scope_label: str,
        books: list[dict[str, Any]],
        videos: list[dict[str, Any]],
        model_used: str = "",
    ) -> dict[str, Any]:
        rid = new_id("rec")
        now = utc_now_iso()
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO recommendation_batches (
                    id, user_id, scope_type, scope_key, scope_label,
                    books_json, videos_json, model_used, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    rid,
                    user_id,
                    scope_type,
                    scope_key,
                    scope_label[:180],
                    json.dumps(books, ensure_ascii=False),
                    json.dumps(videos, ensure_ascii=False),
                    model_used[:80],
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM recommendation_batches WHERE id = ?", (rid,)).fetchone()
        return self._serialize_rec_batch(row)

    def get_latest_recommendations(
        self,
        user_id: str,
        *,
        scope_type: str,
        scope_key: str,
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """SELECT * FROM recommendation_batches
                   WHERE user_id = ? AND scope_type = ? AND scope_key = ?
                   ORDER BY created_at DESC LIMIT 1""",
                (user_id, scope_type, scope_key),
            ).fetchone()
        return self._serialize_rec_batch(row) if row else None

    def list_recent_recommendation_batches(self, user_id: str, limit: int = 12) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM recommendation_batches
                   WHERE user_id = ?
                   ORDER BY created_at DESC LIMIT ?""",
                (user_id, limit),
            ).fetchall()
        return [self._serialize_rec_batch(r) for r in rows]

    def add_shelf_item(
        self,
        user_id: str,
        *,
        kind: str,
        title: str,
        creator: str = "",
        why: str = "",
        url: str = "",
        thumbnail_url: str = "",
        meta: dict[str, Any] | None = None,
        domain_key: str = "general",
        domain_name: str = "General",
        lesson_id: str | None = None,
        lesson_title: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        sid = new_id("shf")
        now = utc_now_iso()
        clean_kind = "video" if kind == "video" else "book"
        with self.connect() as conn:
            # Avoid exact duplicate on title + kind
            existing = conn.execute(
                """SELECT * FROM shelf_items
                   WHERE user_id = ? AND kind = ? AND LOWER(title) = LOWER(?)
                   LIMIT 1""",
                (user_id, clean_kind, title.strip()),
            ).fetchone()
            if existing:
                return self._serialize_shelf_item(existing)
            if lesson_id:
                lsn = conn.execute(
                    "SELECT id, title, domain_key, domain_name FROM lessons WHERE id = ? AND user_id = ?",
                    (lesson_id, user_id),
                ).fetchone()
                if lsn:
                    lesson_title = lesson_title or str(lsn["title"])
                    domain_key = domain_key if domain_key != "general" else str(lsn["domain_key"])
                    domain_name = domain_name if domain_name != "General" else str(lsn["domain_name"])
                else:
                    lesson_id = None
            conn.execute(
                """INSERT INTO shelf_items (
                    id, user_id, kind, title, creator, why, url, thumbnail_url, meta_json,
                    domain_key, domain_name, lesson_id, lesson_title, status, note,
                    created_at, updated_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'saved', ?, ?, ?, '')""",
                (
                    sid,
                    user_id,
                    clean_kind,
                    title.strip()[:220],
                    creator.strip()[:160],
                    why.strip()[:500],
                    url.strip()[:500],
                    thumbnail_url.strip()[:500],
                    json.dumps(meta or {}, ensure_ascii=False),
                    domain_key.strip().lower() or "general",
                    domain_name.strip() or "General",
                    lesson_id,
                    lesson_title.strip()[:180],
                    note.strip()[:500],
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM shelf_items WHERE id = ?", (sid,)).fetchone()
        return self._serialize_shelf_item(row)

    def update_shelf_item(
        self,
        user_id: str,
        item_id: str,
        *,
        status: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM shelf_items WHERE id = ? AND user_id = ?",
                (item_id, user_id),
            ).fetchone()
            if not row:
                return None
            next_status = row["status"] if status is None else ("done" if status == "done" else "saved")
            next_note = row["note"] if note is None else note.strip()[:500]
            completed_at = (
                (row["completed_at"] or now) if next_status == "done" else ""
            )
            conn.execute(
                """UPDATE shelf_items
                   SET status = ?, note = ?, completed_at = ?, updated_at = ?
                   WHERE id = ? AND user_id = ?""",
                (next_status, next_note, completed_at, now, item_id, user_id),
            )
            updated = conn.execute("SELECT * FROM shelf_items WHERE id = ?", (item_id,)).fetchone()
        return self._serialize_shelf_item(updated)

    def find_shelf_item_id(
        self,
        user_id: str,
        *,
        kind: str,
        title: str,
        url: str = "",
    ) -> str | None:
        clean_kind = "video" if kind == "video" else "book"
        with self.connect() as conn:
            row = conn.execute(
                """SELECT id FROM shelf_items
                   WHERE user_id = ? AND kind = ? AND (LOWER(title) = LOWER(?) OR (url != '' AND url = ?))
                   LIMIT 1""",
                (user_id, clean_kind, title.strip(), url.strip()),
            ).fetchone()
        return str(row["id"]) if row else None

    def delete_shelf_item(self, user_id: str, item_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM shelf_items WHERE id = ? AND user_id = ?",
                (item_id, user_id),
            )
        return cur.rowcount > 0

    def list_shelf_items(
        self,
        user_id: str,
        *,
        kind: str = "",
        status: str = "",
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if kind in {"book", "video"}:
            clauses.append("kind = ?")
            params.append(kind)
        if status in {"saved", "done"}:
            clauses.append("status = ?")
            params.append(status)
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM shelf_items WHERE {' AND '.join(clauses)} ORDER BY status ASC, updated_at DESC LIMIT 300",
                params,
            ).fetchall()
        return [self._serialize_shelf_item(r) for r in rows]

    # ── Atlas Summary ──────────────────────────────────────────────────────

    def get_atlas_payload(self, user_id: str) -> dict[str, Any]:
        lessons = self.list_lessons(user_id, limit=400)
        by_domain: dict[str, dict[str, Any]] = {}
        for lsn in lessons:
            dk = lsn["domain_key"]
            bucket = by_domain.setdefault(
                dk,
                {
                    "domain_key": dk,
                    "domain_name": lsn["domain_name"],
                    "lesson_count": 0,
                    "completed_count": 0,
                    "card_count": 0,
                    "lessons": [],
                },
            )
            bucket["lesson_count"] += 1
            if lsn["status"] == "completed":
                bucket["completed_count"] += 1
            bucket["card_count"] += int(lsn["card_count"] or 0)
            bucket["lessons"].append(lsn)

        domains_summary = sorted(
            by_domain.values(),
            key=lambda d: (-d["lesson_count"], d["domain_name"]),
        )
        shelf = self.list_shelf_items(user_id)
        rec_batches = self.list_recent_recommendation_batches(user_id, limit=8)
        due_info = self.get_due_queue(user_id, limit=1)

        return {
            "stats": {
                "total_lessons": len(lessons),
                "completed_lessons": sum(1 for item in lessons if item["status"] == "completed"),
                "domains_explored": len(domains_summary),
                "total_cards": due_info["total_cards"],
                "due_cards": due_info["due_count"],
                "shelf_saved": sum(1 for s in shelf if s["status"] == "saved"),
                "shelf_done": sum(1 for s in shelf if s["status"] == "done"),
            },
            "domains": domains_summary,
            "lessons": lessons,
            "shelf": shelf,
            "recent_recommendations": rec_batches,
        }

    # ── AI Guide Drawer Threads ────────────────────────────────────────────

    def list_advisor_threads(self, user_id: str, *, lesson_id: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if lesson_id:
                rows = conn.execute(
                    """SELECT * FROM advisor_threads
                       WHERE user_id = ? AND (lesson_id = ? OR lesson_id IS NULL)
                       ORDER BY updated_at DESC LIMIT 30""",
                    (user_id, lesson_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM advisor_threads WHERE user_id = ? ORDER BY updated_at DESC LIMIT 30",
                    (user_id,),
                ).fetchall()
        return [dict(r) for r in rows]

    def create_advisor_thread(
        self,
        user_id: str,
        *,
        lesson_id: str | None = None,
        title: str = "Curiosity Guide",
        model: str = "",
    ) -> dict[str, Any]:
        tid = new_id("thr")
        now = utc_now_iso()
        with self.connect() as conn:
            if lesson_id:
                ok = conn.execute(
                    "SELECT id FROM lessons WHERE id = ? AND user_id = ?",
                    (lesson_id, user_id),
                ).fetchone()
                if not ok:
                    lesson_id = None
            conn.execute(
                """INSERT INTO advisor_threads
                   (id, user_id, lesson_id, title, conversation_id, model, created_at, updated_at)
                   VALUES (?, ?, ?, ?, '', ?, ?, ?)""",
                (tid, user_id, lesson_id, title.strip()[:120] or "Curiosity Guide", model[:80], now, now),
            )
            row = conn.execute("SELECT * FROM advisor_threads WHERE id = ?", (tid,)).fetchone()
        return dict(row)

    def get_advisor_thread(self, user_id: str, thread_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_threads WHERE id = ? AND user_id = ?",
                (thread_id, user_id),
            ).fetchone()
            if not row:
                return None
            msgs = conn.execute(
                "SELECT * FROM advisor_messages WHERE thread_id = ? ORDER BY created_at ASC",
                (thread_id,),
            ).fetchall()
        out = dict(row)
        messages: list[dict[str, Any]] = []
        for m in msgs:
            content = str(m["content"])
            stored_props = _loads_json(m["proposals_json"], []) if "proposals_json" in m.keys() else []
            proposals: list[dict[str, Any]] = []
            for p in stored_props if isinstance(stored_props, list) else []:
                if isinstance(p, dict):
                    try:
                        proposals.append(normalize_proposal(p))
                    except Exception:
                        continue
            # Cleanly migrate legacy raw learn-proposal markdown fences on read
            if str(m["role"]) == "assistant" and not proposals and "```learn-proposal" in content.lower():
                clean_content, extracted, _malformed = extract_proposals_from_text(content, "learn-proposal")
                content = clean_content
                proposals = extracted
            messages.append(
                {
                    "id": str(m["id"]),
                    "role": str(m["role"]),
                    "content": content,
                    "proposals": proposals,
                    "steps": _loads_json(m["steps_json"], []),
                    "model": str(m["model"] or ""),
                    "created_at": str(m["created_at"]),
                }
            )
        out["messages"] = messages
        return out

    def update_advisor_thread(
        self,
        user_id: str,
        thread_id: str,
        *,
        conversation_id: str | None = None,
        title: str | None = None,
        model: str | None = None,
    ) -> None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_threads WHERE id = ? AND user_id = ?",
                (thread_id, user_id),
            ).fetchone()
            if not row:
                return
            conn.execute(
                """UPDATE advisor_threads
                   SET conversation_id = ?, title = ?, model = ?, updated_at = ?
                   WHERE id = ? AND user_id = ?""",
                (
                    row["conversation_id"] if conversation_id is None else conversation_id,
                    row["title"] if title is None else title[:120],
                    row["model"] if model is None else model[:80],
                    utc_now_iso(),
                    thread_id,
                    user_id,
                ),
            )

    def add_advisor_message(
        self,
        user_id: str,
        thread_id: str,
        *,
        role: str,
        content: str,
        proposals: list[dict[str, Any]] | None = None,
        steps: list[Any] | None = None,
        model: str = "",
    ) -> dict[str, Any]:
        mid = new_id("msg")
        now = utc_now_iso()
        clean_props = list(proposals or [])
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO advisor_messages
                   (id, thread_id, user_id, role, content, proposals_json, steps_json, model, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    mid,
                    thread_id,
                    user_id,
                    role,
                    content,
                    json.dumps(clean_props, ensure_ascii=False),
                    json.dumps(steps or [], ensure_ascii=False),
                    model[:80],
                    now,
                ),
            )
            conn.execute(
                "UPDATE advisor_threads SET updated_at = ? WHERE id = ? AND user_id = ?",
                (now, thread_id, user_id),
            )
        return {
            "id": mid,
            "role": role,
            "content": content,
            "proposals": clean_props,
            "steps": steps or [],
            "model": model,
            "created_at": now,
        }

    def find_advisor_proposal(
        self,
        user_id: str,
        proposal_id: str,
    ) -> tuple[str, dict[str, Any]] | None:
        pid = str(proposal_id or "").strip()
        if not pid:
            return None
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT id, proposals_json FROM advisor_messages
                   WHERE user_id = ? AND role = 'assistant' AND proposals_json != '[]'
                   ORDER BY created_at DESC LIMIT 200""",
                (user_id,),
            ).fetchall()
        for row in rows:
            props = _loads_json(row["proposals_json"], [])
            if not isinstance(props, list):
                continue
            for item in props:
                if isinstance(item, dict) and str(item.get("id") or "") == pid:
                    try:
                        return str(row["id"]), normalize_proposal(item)
                    except Exception:
                        return str(row["id"]), dict(item)
        return None

    def replace_advisor_proposal(
        self,
        user_id: str,
        proposal_id: str,
        updated_proposal: dict[str, Any],
    ) -> bool:
        pid = str(proposal_id or "").strip()
        if not pid:
            return False
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT id, proposals_json FROM advisor_messages
                   WHERE user_id = ? AND role = 'assistant' AND proposals_json != '[]'
                   ORDER BY created_at DESC LIMIT 200""",
                (user_id,),
            ).fetchall()
            for row in rows:
                props = _loads_json(row["proposals_json"], [])
                if not isinstance(props, list):
                    continue
                replaced = False
                for idx, item in enumerate(props):
                    if isinstance(item, dict) and str(item.get("id") or "") == pid:
                        props[idx] = dict(updated_proposal)
                        replaced = True
                        break
                if replaced:
                    conn.execute(
                        "UPDATE advisor_messages SET proposals_json = ? WHERE id = ? AND user_id = ?",
                        (json.dumps(props, ensure_ascii=False), str(row["id"]), user_id),
                    )
                    return True
        return False

    def delete_advisor_thread(self, user_id: str, thread_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM advisor_threads WHERE id = ? AND user_id = ?",
                (thread_id, user_id),
            )
        return cur.rowcount > 0

    # ── Usage & Export ─────────────────────────────────────────────────────

    def record_usage(
        self,
        user_id: str,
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
        est_usd = (
            0.0
            if auth_mode in {"subscription", "oauth"}
            else estimate_cost_usd(model, in_tok, out_tok, cached_tok)
        )
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO usage_events (
                    id, user_id, workflow, model, auth_mode,
                    input_tokens, output_tokens, cached_tokens, total_tokens, est_usd, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    new_id("usg"),
                    user_id,
                    workflow[:60],
                    model[:80],
                    auth_mode[:32],
                    in_tok,
                    out_tok,
                    cached_tok,
                    tot_tok,
                    est_usd,
                    utc_now_iso(),
                ),
            )

    def get_monthly_usage(self, user_id: str | None = None) -> dict[str, Any]:
        month_prefix = utc_now_iso()[:7]  # YYYY-MM
        with self.connect() as conn:
            if user_id:
                row = conn.execute(
                    """SELECT COALESCE(SUM(total_tokens), 0) AS tokens,
                              COALESCE(SUM(est_usd), 0.0) AS usd,
                              COUNT(*) AS calls
                       FROM usage_events WHERE user_id = ? AND created_at LIKE ?""",
                    (user_id, f"{month_prefix}%"),
                ).fetchone()
            else:
                row = conn.execute(
                    """SELECT COALESCE(SUM(total_tokens), 0) AS tokens,
                              COALESCE(SUM(est_usd), 0.0) AS usd,
                              COUNT(*) AS calls
                       FROM usage_events WHERE created_at LIKE ?""",
                    (f"{month_prefix}%",),
                ).fetchone()
        return {
            "month": month_prefix,
            "total_tokens": int(row["tokens"] or 0),
            "est_usd": round(float(row["usd"] or 0.0), 4),
            "calls": int(row["calls"] or 0),
        }

    def export_user_data(self, user_id: str) -> dict[str, Any]:
        lessons = [
            self.get_lesson_bundle(user_id, item["id"])
            for item in self.list_lessons(user_id, limit=1000)
        ]
        return {
            "exported_at": utc_now_iso(),
            "app": "learn",
            "preferences": self.get_preferences(user_id),
            "lessons": [b for b in lessons if b is not None],
            "cards": self.list_cards(user_id, include_suspended=True),
            "shelf": self.list_shelf_items(user_id),
            "recommendations": self.list_recent_recommendation_batches(user_id, limit=100),
        }

    # ── Serializers ────────────────────────────────────────────────────────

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
        card = {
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

    # ── Cross-User Sharing (Copy-on-Open + Trail Cloning) ───────────────────

    def create_lesson_share(
        self,
        *,
        owner_user: dict[str, Any],
        lesson_id: str,
        recipient_emails: list[str] | None = None,
        note: str = "",
        include_trail: bool = True,
        target_artifact_slug: str = "",
        target_artifact_title: str = "",
        target_section_id: str = "",
    ) -> dict[str, Any] | None:
        owner_uid = str(owner_user["id"])
        owner_email = str(owner_user.get("email") or "").strip().lower()
        owner_name = str(owner_user.get("name") or "").strip() or (owner_email.split("@")[0] if owner_email else "Member")
        clean_note = (note or "").strip()[:300]
        clean_slug = (target_artifact_slug or "").strip()[:120]
        clean_art_title = (target_artifact_title or "").strip()[:160]
        clean_sec = (target_section_id or "").strip()[:80]
        now = utc_now_iso()

        with self.connect() as conn:
            lsn = conn.execute(
                "SELECT * FROM lessons WHERE id = ? AND user_id = ?",
                (lesson_id, owner_uid),
            ).fetchone()
            if not lsn:
                return None

            trail_count = 1
            if include_trail:
                seen = {str(lsn["id"])}
                cur_parent = lsn["parent_lesson_id"]
                while cur_parent and str(cur_parent) not in seen and trail_count < 12:
                    seen.add(str(cur_parent))
                    p = conn.execute(
                        "SELECT id, parent_lesson_id FROM lessons WHERE id = ? AND user_id = ?",
                        (cur_parent, owner_uid),
                    ).fetchone()
                    if not p:
                        break
                    trail_count += 1
                    cur_parent = p["parent_lesson_id"]

            share_id = new_id("shr")
            conn.execute(
                """INSERT INTO lesson_shares
                   (id, owner_user_id, owner_name, owner_email, lesson_id, lesson_title,
                    domain_key, domain_name, note, include_trail, trail_count,
                    target_artifact_slug, target_artifact_title, target_section_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    share_id,
                    owner_uid,
                    owner_name,
                    owner_email,
                    lesson_id,
                    str(lsn["title"]),
                    str(lsn["domain_key"]),
                    str(lsn["domain_name"]),
                    clean_note,
                    1 if include_trail else 0,
                    trail_count,
                    clean_slug,
                    clean_art_title,
                    clean_sec,
                    now,
                ),
            )

            clean_recipients: list[str] = []
            seen_recips: set[str] = set()
            for raw in recipient_emails or []:
                em = str(raw or "").strip().lower()
                if not em or em == owner_email or em in seen_recips:
                    continue
                seen_recips.add(em)
                clean_recipients.append(em)
                conn.execute(
                    """INSERT OR IGNORE INTO lesson_share_recipients
                       (share_id, recipient_email, created_at)
                       VALUES (?, ?, ?)""",
                    (share_id, em, now),
                )

            row = conn.execute("SELECT * FROM lesson_shares WHERE id = ?", (share_id,)).fetchone()
        return self._serialize_share(row, recipients=clean_recipients) if row else None

    def list_shared_inbox(self, recipient_email: str, *, limit: int = 12) -> list[dict[str, Any]]:
        norm = (recipient_email or "").strip().lower()
        if not norm:
            return []
        with self.connect() as conn:
            rows = conn.execute(
                """SELECT s.*, r.created_at AS shared_at
                   FROM lesson_share_recipients r
                   JOIN lesson_shares s ON s.id = r.share_id
                   JOIN lessons l ON l.id = s.lesson_id
                   WHERE r.recipient_email = ?
                     AND r.dismissed_at = ''
                     AND r.opened_at = ''
                   ORDER BY r.created_at DESC
                   LIMIT ?""",
                (norm, limit),
            ).fetchall()
        return [self._serialize_share(r) for r in rows]

    def dismiss_shared_inbox_item(self, share_id: str, recipient_email: str) -> bool:
        norm = (recipient_email or "").strip().lower()
        if not norm:
            return False
        with self.connect() as conn:
            cur = conn.execute(
                """UPDATE lesson_share_recipients
                   SET dismissed_at = ?
                   WHERE share_id = ? AND recipient_email = ?""",
                (utc_now_iso(), share_id, norm),
            )
        return cur.rowcount > 0

    def revoke_lesson_share(self, owner_uid: str, lesson_id: str, share_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                """DELETE FROM lesson_shares
                   WHERE id = ? AND lesson_id = ? AND owner_user_id = ?""",
                (share_id, lesson_id, owner_uid),
            )
        return cur.rowcount > 0

    def clone_shared_lesson_for_user(
        self,
        share_id: str,
        recipient_user: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, list[tuple[str, str, str, str]]]:
        """Copy-on-open a shared lesson (plus optional ancestor trail) into recipient_user's account."""
        recip_uid = str(recipient_user["id"])
        recip_email = str(recipient_user.get("email") or "").strip().lower()
        now = utc_now_iso()

        with self.connect() as conn:
            share = conn.execute("SELECT * FROM lesson_shares WHERE id = ?", (share_id,)).fetchone()
            if not share:
                return None, []

            owner_uid = str(share["owner_user_id"])
            src_target_id = str(share["lesson_id"])

            # Verify the source lesson still exists
            target_row = conn.execute(
                "SELECT * FROM lessons WHERE id = ? AND user_id = ?",
                (src_target_id, owner_uid),
            ).fetchone()
            if not target_row:
                return None, []

            # Owner opening their own share link opens their original lesson directly
            if owner_uid == recip_uid:
                conn.execute(
                    "UPDATE lessons SET last_opened_at = ? WHERE id = ? AND user_id = ?",
                    (now, src_target_id, owner_uid),
                )
                return (
                    {
                        "lesson_id": src_target_id,
                        "reused": True,
                        "is_owner": True,
                        "target_artifact_slug": str(share["target_artifact_slug"] or ""),
                        "target_section_id": str(share["target_section_id"] or ""),
                        "shared_by_name": "",
                        "shared_note": "",
                    },
                    [],
                )

            # Enforce explicit recipient allowlist when targeted recipients were selected
            # (empty recipient list remains an open household share link).
            recip_rows = conn.execute(
                "SELECT recipient_email FROM lesson_share_recipients WHERE share_id = ?",
                (share_id,),
            ).fetchall()
            if recip_rows:
                allowed_emails = {
                    str(r["recipient_email"] or "").strip().lower() for r in recip_rows
                }
                if not recip_email or recip_email not in allowed_emails:
                    return None, []

            if recip_email:
                conn.execute(
                    """UPDATE lesson_share_recipients
                       SET opened_at = CASE WHEN opened_at = '' THEN ? ELSE opened_at END
                       WHERE share_id = ? AND recipient_email = ?""",
                    (now, share_id, recip_email),
                )

            # Reuse existing cloned copy if this user already accepted this share
            prev = conn.execute(
                "SELECT * FROM lesson_share_accepts WHERE share_id = ? AND user_id = ?",
                (share_id, recip_uid),
            ).fetchone()
            if prev and prev["cloned_lesson_id"]:
                existing_copy = conn.execute(
                    "SELECT id FROM lessons WHERE id = ? AND user_id = ?",
                    (prev["cloned_lesson_id"], recip_uid),
                ).fetchone()
                if existing_copy:
                    conn.execute(
                        "UPDATE lessons SET last_opened_at = ? WHERE id = ? AND user_id = ?",
                        (now, str(existing_copy["id"]), recip_uid),
                    )
                    return (
                        {
                            "lesson_id": str(existing_copy["id"]),
                            "reused": True,
                            "is_owner": False,
                            "target_artifact_slug": str(share["target_artifact_slug"] or ""),
                            "target_section_id": str(prev["target_section_id"] or ""),
                            "shared_by_name": str(share["owner_name"] or ""),
                            "shared_note": str(share["note"] or ""),
                        },
                        [],
                    )

            # Collect chain from root -> ... -> target (if include_trail) or just [target]
            chain_rows: list[sqlite3.Row] = [target_row]
            if int(share["include_trail"] or 0):
                seen_ids = {src_target_id}
                cur_parent = target_row["parent_lesson_id"]
                while cur_parent and str(cur_parent) not in seen_ids and len(chain_rows) < 12:
                    seen_ids.add(str(cur_parent))
                    p = conn.execute(
                        "SELECT * FROM lessons WHERE id = ? AND user_id = ?",
                        (cur_parent, owner_uid),
                    ).fetchone()
                    if not p:
                        break
                    chain_rows.append(p)
                    cur_parent = p["parent_lesson_id"]
                chain_rows.reverse()

            old_to_new_lesson: dict[str, str] = {}
            old_to_new_meta: dict[str, tuple[str, int]] = {}  # src_id -> (root_id, depth_level)
            old_to_new_section: dict[str, str] = {}
            file_copy_jobs: list[tuple[str, str, str, str]] = []

            for idx, src in enumerate(chain_rows):
                src_id = str(src["id"])
                is_target = idx == len(chain_rows) - 1

                # For ancestor nodes in a trail, reuse an already-cloned copy if the recipient has one
                if not is_target:
                    reused_anc = conn.execute(
                        """SELECT id, root_lesson_id, depth_level
                           FROM lessons
                           WHERE user_id = ? AND cloned_from_lesson_id = ?
                           ORDER BY last_opened_at DESC LIMIT 1""",
                        (recip_uid, src_id),
                    ).fetchone()
                    if reused_anc:
                        anc_id = str(reused_anc["id"])
                        old_to_new_lesson[src_id] = anc_id
                        old_to_new_meta[src_id] = (
                            str(reused_anc["root_lesson_id"] or anc_id),
                            int(reused_anc["depth_level"] or 0),
                        )
                        continue

                new_lsn_id = new_id("lsn")
                src_parent = src["parent_lesson_id"]
                mapped_parent = old_to_new_lesson.get(str(src_parent)) if src_parent else None
                if mapped_parent and str(src_parent) in old_to_new_meta:
                    root_id, parent_depth = old_to_new_meta[str(src_parent)]
                    depth_level = parent_depth + 1
                else:
                    root_id = new_lsn_id
                    depth_level = 0

                mapped_parent_sec = old_to_new_section.get(str(src["parent_section_id"] or ""), "")

                conn.execute(
                    """INSERT INTO lessons
                       (id, user_id, domain_key, domain_name, title, subtitle, hook, connections,
                        key_takeaways_json, threads_json, parent_lesson_id, parent_section_id,
                        root_lesson_id, depth_level, depth_mode, status, model_used,
                        created_at, updated_at, last_opened_at, completed_at,
                        shared_by_name, shared_note, source_share_id, cloned_from_lesson_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'reading', ?, ?, ?, ?, '', ?, ?, ?, ?)""",
                    (
                        new_lsn_id,
                        recip_uid,
                        str(src["domain_key"]),
                        str(src["domain_name"]),
                        str(src["title"]),
                        str(src["subtitle"]),
                        str(src["hook"]),
                        str(src["connections"]),
                        str(src["key_takeaways_json"]),
                        str(src["threads_json"]),
                        mapped_parent,
                        mapped_parent_sec,
                        root_id,
                        depth_level,
                        str(src["depth_mode"] or "standard"),
                        str(src["model_used"] or ""),
                        now,
                        now,
                        now,
                        str(share["owner_name"] or ""),
                        str(share["note"] or "") if is_target else "",
                        share_id,
                        src_id,
                    ),
                )
                old_to_new_lesson[src_id] = new_lsn_id
                old_to_new_meta[src_id] = (root_id, depth_level)

                # Clone sections
                sec_rows = conn.execute(
                    "SELECT * FROM lesson_sections WHERE lesson_id = ? ORDER BY position ASC",
                    (src_id,),
                ).fetchall()
                for sr in sec_rows:
                    old_sid = str(sr["id"])
                    new_sid = new_id("sec")
                    old_to_new_section[old_sid] = new_sid
                    conn.execute(
                        """INSERT INTO lesson_sections
                           (id, lesson_id, user_id, position, heading, body_md, svg_markup,
                            svg_caption, threads_json, is_deep_addition, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            new_sid,
                            new_lsn_id,
                            recip_uid,
                            int(sr["position"]),
                            str(sr["heading"]),
                            str(sr["body_md"]),
                            str(sr["svg_markup"]),
                            str(sr["svg_caption"]),
                            str(sr["threads_json"]),
                            int(sr["is_deep_addition"] or 0),
                            now,
                        ),
                    )

                # Clone inline expansions
                exp_rows = conn.execute(
                    "SELECT * FROM section_expansions WHERE lesson_id = ? ORDER BY created_at ASC",
                    (src_id,),
                ).fetchall()
                for er in exp_rows:
                    mapped_sid = old_to_new_section.get(str(er["section_id"]))
                    if not mapped_sid:
                        continue
                    conn.execute(
                        """INSERT INTO section_expansions
                           (id, lesson_id, section_id, user_id, prompt_focus, title, body_md,
                            threads_json, model_used, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            new_id("exp"),
                            new_lsn_id,
                            mapped_sid,
                            recip_uid,
                            str(er["prompt_focus"] or ""),
                            str(er["title"]),
                            str(er["body_md"]),
                            str(er["threads_json"]),
                            str(er["model_used"] or ""),
                            now,
                        ),
                    )

                # Clone media metadata (files copied on disk after commit)
                media_rows = conn.execute(
                    "SELECT * FROM lesson_media WHERE lesson_id = ? ORDER BY created_at ASC",
                    (src_id,),
                ).fetchall()
                for mr in media_rows:
                    conn.execute(
                        """INSERT INTO lesson_media
                           (id, lesson_id, section_id, user_id, source, title, caption,
                            attribution, source_url, filename, mime_type, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            new_id("med"),
                            new_lsn_id,
                            old_to_new_section.get(str(mr["section_id"] or ""), ""),
                            recip_uid,
                            str(mr["source"]),
                            str(mr["title"]),
                            str(mr["caption"]),
                            str(mr["attribution"]),
                            str(mr["source_url"]),
                            str(mr["filename"]),
                            str(mr["mime_type"]),
                            now,
                        ),
                    )

                # Clone cached lesson-level recommendations if present
                rec_row = conn.execute(
                    """SELECT * FROM recommendation_batches
                       WHERE user_id = ? AND scope_type = 'lesson' AND scope_key = ?
                       ORDER BY created_at DESC LIMIT 1""",
                    (owner_uid, src_id),
                ).fetchone()
                if rec_row:
                    conn.execute(
                        """INSERT INTO recommendation_batches
                           (id, user_id, scope_type, scope_key, scope_label,
                            books_json, videos_json, model_used, created_at)
                           VALUES (?, ?, 'lesson', ?, ?, ?, ?, ?, ?)""",
                        (
                            new_id("rec"),
                            recip_uid,
                            new_lsn_id,
                            str(rec_row["scope_label"]),
                            str(rec_row["books_json"]),
                            str(rec_row["videos_json"]),
                            str(rec_row["model_used"] or ""),
                            now,
                        ),
                    )

                file_copy_jobs.append((owner_uid, src_id, recip_uid, new_lsn_id))

            final_lesson_id = old_to_new_lesson[src_target_id]
            mapped_target_sec = old_to_new_section.get(str(share["target_section_id"] or ""), "")

            conn.execute(
                """INSERT INTO lesson_share_accepts
                   (share_id, user_id, cloned_lesson_id, target_section_id, accepted_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(share_id, user_id) DO UPDATE SET
                     cloned_lesson_id = excluded.cloned_lesson_id,
                     target_section_id = excluded.target_section_id,
                     accepted_at = excluded.accepted_at""",
                (share_id, recip_uid, final_lesson_id, mapped_target_sec, now),
            )

        return (
            {
                "lesson_id": final_lesson_id,
                "reused": False,
                "is_owner": False,
                "target_artifact_slug": str(share["target_artifact_slug"] or ""),
                "target_section_id": mapped_target_sec,
                "shared_by_name": str(share["owner_name"] or ""),
                "shared_note": str(share["note"] or ""),
            },
            file_copy_jobs,
        )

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
