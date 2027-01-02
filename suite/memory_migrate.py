"""Idempotent migration from legacy Learn & Language Lab FSRS tables into Memory."""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

_SLUG_RE = re.compile(r"[^a-z0-9]+")
_LISTEN_QUOTED_RE = re.compile(r"«([^»]+)»")
_SIGN_PREFIX_RE = re.compile(r"^(?:SIGN|MENU):\s*", re.IGNORECASE)
_SCRIPT_TAG_RE = re.compile(r"<\s*script\b[^>]*>[\s\S]*?<\s*/\s*script\s*>", re.IGNORECASE)
_FOREIGN_OBJ_RE = re.compile(r"<\s*foreignObject\b[^>]*>[\s\S]*?<\s*/\s*foreignObject\s*>", re.IGNORECASE)
_EVENT_ATTR_RE = re.compile(r"""\s+on[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""", re.IGNORECASE)

_MEMORY_MIGRATE_SCHEMA = """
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


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _slugify(name: str) -> str:
    return _SLUG_RE.sub("-", (name or "").strip().lower()).strip("-")[:64] or "general"


def _is_sample_email(email: str) -> bool:
    return "+sample@" in (email or "").strip().lower()


def _sanitize_svg(raw: str) -> str:
    text = (raw or "").strip()
    if not text or "<svg" not in text.lower() or len(text) > 120_000:
        return ""
    cleaned = _SCRIPT_TAG_RE.sub("", text)
    cleaned = _FOREIGN_OBJ_RE.sub("", cleaned)
    cleaned = _EVENT_ATTR_RE.sub("", cleaned)
    s = cleaned.lower().find("<svg")
    e = cleaned.lower().rfind("</svg>")
    if s < 0 or e <= s:
        return ""
    return cleaned[s : e + 6].strip()


def _resolve_origins_from_answers(root_dir: Path) -> tuple[str, str]:
    answers_path = root_dir / ".setup" / "answers.json"
    if not answers_path.is_file():
        return "", ""
    try:
        data = json.loads(answers_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", ""
    base_domain = str(data.get("base_domain") or "").strip().strip("/")
    if not base_domain:
        return "", ""
    return f"https://learn.{base_domain}", f"https://language.{base_domain}"


def _open_readonly(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _open_memory_db(db_path: Path, *, dry_run: bool) -> sqlite3.Connection:
    if dry_run and not db_path.is_file():
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(_MEMORY_MIGRATE_SCHEMA)
        return conn
    if dry_run:
        conn = _open_readonly(db_path)
        return conn
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.executescript(_MEMORY_MIGRATE_SCHEMA)
    return conn


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ? LIMIT 1",
        (table_name,),
    ).fetchone()
    return row is not None


def _ensure_memory_user(
    mem_conn: sqlite3.Connection,
    *,
    email: str,
    name: str,
    picture: str,
    role: str,
    dry_run: bool,
    dry_cache: dict[str, str],
) -> str:
    clean = email.strip().lower()
    if clean in dry_cache:
        return dry_cache[clean]
    if _table_exists(mem_conn, "users"):
        row = mem_conn.execute(
            "SELECT id FROM users WHERE lower(email) = ? LIMIT 1",
            (clean,),
        ).fetchone()
        if row is not None:
            dry_cache[clean] = str(row["id"])
            return dry_cache[clean]
    uid = _new_id("usr")
    now = _utc_now_iso()
    if not dry_run:
        mem_conn.execute(
            """INSERT INTO users (id, email, name, picture, role, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                uid,
                clean,
                name or clean.split("@")[0].title(),
                picture or "",
                "admin" if role == "admin" else "member",
                now,
                now,
            ),
        )
    dry_cache[clean] = uid
    return uid


def _ensure_memory_deck(
    mem_conn: sqlite3.Connection,
    *,
    user_id: str,
    name: str,
    daily_new_limit: int | None = None,
    tts_dialect: str = "",
    dry_run: bool,
    dry_deck_cache: dict[tuple[str, str], str],
    stats: dict[str, int],
) -> str:
    clean_name = (name or "General").strip()[:80] or "General"
    slug = _slugify(clean_name)
    cache_key = (user_id, slug)
    if cache_key in dry_deck_cache:
        return dry_deck_cache[cache_key]
    if _table_exists(mem_conn, "decks"):
        row = mem_conn.execute(
            "SELECT id, daily_new_limit, tts_dialect FROM decks WHERE user_id = ? AND slug = ? LIMIT 1",
            (user_id, slug),
        ).fetchone()
        if row is not None:
            did = str(row["id"])
            if not dry_run:
                updates: list[str] = []
                params: list[Any] = []
                if daily_new_limit is not None and row["daily_new_limit"] is None:
                    updates.append("daily_new_limit = ?")
                    params.append(int(daily_new_limit))
                if tts_dialect and not str(row["tts_dialect"] or "").strip():
                    updates.append("tts_dialect = ?")
                    params.append(tts_dialect.strip()[:24])
                if updates:
                    updates.append("updated_at = ?")
                    params.extend([_utc_now_iso(), did])
                    mem_conn.execute(f"UPDATE decks SET {', '.join(updates)} WHERE id = ?", params)
            dry_deck_cache[cache_key] = did
            return did
    did = _new_id("dck")
    now = _utc_now_iso()
    if not dry_run:
        mem_conn.execute(
            """INSERT INTO decks (
                id, user_id, name, slug, description, daily_new_limit, tts_dialect, archived, created_at, updated_at
            ) VALUES (?, ?, ?, ?, '', ?, ?, 0, ?, ?)""",
            (did, user_id, clean_name, slug, daily_new_limit, tts_dialect.strip()[:24], now, now),
        )
    stats["decks_created"] += 1
    dry_deck_cache[cache_key] = did
    return did


def _card_already_migrated(
    mem_conn: sqlite3.Connection,
    *,
    user_id: str,
    dedupe_key: str,
    seen_dedupe: set[tuple[str, str]],
) -> bool:
    if (user_id, dedupe_key) in seen_dedupe:
        return True
    if not _table_exists(mem_conn, "cards"):
        return False
    row = mem_conn.execute(
        "SELECT 1 FROM cards WHERE user_id = ? AND dedupe_key = ? LIMIT 1",
        (user_id, dedupe_key),
    ).fetchone()
    if row is not None:
        seen_dedupe.add((user_id, dedupe_key))
        return True
    return False


def _migrate_learn(
    root_dir: Path,
    *,
    learn_db_path: Path,
    memory_users_dir: Path,
    mem_conn: sqlite3.Connection,
    learn_origin: str,
    dry_run: bool,
    user_cache: dict[str, str],
    deck_cache: dict[tuple[str, str], str],
    seen_dedupe: set[tuple[str, str]],
) -> dict[str, Any]:
    stats: dict[str, Any] = {
        "source": "learn",
        "db_path": str(learn_db_path),
        "present": learn_db_path.is_file(),
        "decks_created": 0,
        "cards_migrated": 0,
        "cards_skipped_existing": 0,
        "cards_skipped_sample": 0,
        "review_logs_migrated": 0,
        "media_copied": 0,
    }
    if not learn_db_path.is_file():
        return stats

    src = _open_readonly(learn_db_path)
    try:
        if not _table_exists(src, "flashcards") or not _table_exists(src, "users"):
            return stats
        users_by_id = {str(r["id"]): dict(r) for r in src.execute("SELECT * FROM users").fetchall()}
        media_by_id: dict[str, dict[str, Any]] = {}
        if _table_exists(src, "lesson_media"):
            for mr in src.execute("SELECT * FROM lesson_media").fetchall():
                media_by_id[str(mr["id"])] = dict(mr)

        logs_by_card: dict[str, list[dict[str, Any]]] = {}
        if _table_exists(src, "review_logs"):
            for lr in src.execute("SELECT * FROM review_logs ORDER BY reviewed_at ASC").fetchall():
                logs_by_card.setdefault(str(lr["card_id"]), []).append(dict(lr))

        learn_users_dir = learn_db_path.parent / "users"
        clean_origin = learn_origin.rstrip("/")

        for row in src.execute("SELECT * FROM flashcards ORDER BY created_at ASC").fetchall():
            card = dict(row)
            old_uid = str(card.get("user_id") or "")
            u = users_by_id.get(old_uid)
            if not u or not str(u.get("email") or "").strip():
                continue
            email = str(u["email"]).strip().lower()
            if _is_sample_email(email):
                stats["cards_skipped_sample"] += 1
                continue

            mem_uid = _ensure_memory_user(
                mem_conn,
                email=email,
                name=str(u.get("name") or ""),
                picture=str(u.get("picture") or ""),
                role=str(u.get("role") or "member"),
                dry_run=dry_run,
                dry_cache=user_cache,
            )
            dedupe_key = f"migrate:learn:{card['id']}"
            if _card_already_migrated(
                mem_conn,
                user_id=mem_uid,
                dedupe_key=dedupe_key,
                seen_dedupe=seen_dedupe,
            ):
                stats["cards_skipped_existing"] += 1
                continue

            deck_name = str(card.get("domain_name") or "").strip() or "General"
            deck_id = _ensure_memory_deck(
                mem_conn,
                user_id=mem_uid,
                name=deck_name,
                dry_run=dry_run,
                dry_deck_cache=deck_cache,
                stats=stats,
            )

            new_cid = _new_id("crd")
            front_media_path = ""
            old_mid = str(card.get("media_id") or "").strip()
            if old_mid and old_mid in media_by_id:
                med = media_by_id[old_mid]
                lid = str(med.get("lesson_id") or card.get("lesson_id") or "")
                fname = str(med.get("filename") or "")
                if lid and fname:
                    src_file = (learn_users_dir / old_uid / "lessons" / lid / "media" / fname).resolve()
                    if src_file.is_file():
                        ext = src_file.suffix.lower() or ".png"
                        dst_name = f"{new_cid}_front{ext}"
                        if not dry_run:
                            dst_dir = memory_users_dir / mem_uid / "card-media"
                            dst_dir.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(src_file, dst_dir / dst_name)
                        front_media_path = dst_name
                        stats["media_copied"] += 1

            lesson_id = str(card.get("lesson_id") or "").strip()
            section_id = str(card.get("section_id") or "").strip()
            source_ref: dict[str, Any] = {}
            if section_id:
                source_ref["section_id"] = section_id
            source_url = ""
            if clean_origin and lesson_id:
                source_url = f"{clean_origin}/#lesson={quote(lesson_id)}"
                if section_id:
                    source_url += f"&section={quote(section_id)}"

            svg_clean = _sanitize_svg(str(card.get("svg_markup") or ""))
            now_iso = _utc_now_iso()
            created_at = str(card.get("created_at") or now_iso)
            updated_at = str(card.get("updated_at") or created_at)
            due_at = str(card.get("due_at") or created_at)

            if not dry_run:
                mem_conn.execute(
                    """INSERT INTO cards (
                        id, user_id, deck_id, card_type, front, back, hint, notes, tags_json,
                        front_media_path, back_media_path, svg_markup, tts_dialect, audio_first, audio_text,
                        source_app, source_id, source_ref_json, source_label, source_url, dedupe_key,
                        state, stability, difficulty, reps, lapses, interval_days, due_at, last_reviewed_at,
                        suspended, created_at, updated_at
                    ) VALUES (?, ?, ?, 'basic', ?, ?, ?, '', '[]', ?, '', ?, '', 0, '',
                              'learn', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        new_cid,
                        mem_uid,
                        deck_id,
                        str(card.get("front") or "").strip(),
                        str(card.get("back") or "").strip(),
                        str(card.get("hint") or "").strip(),
                        front_media_path,
                        svg_clean,
                        lesson_id,
                        json.dumps(source_ref, ensure_ascii=False),
                        str(card.get("lesson_title") or "").strip()[:180],
                        source_url,
                        dedupe_key,
                        str(card.get("state") or "new"),
                        float(card.get("stability") or 0.0),
                        float(card.get("difficulty") or 0.0),
                        int(card.get("reps") or 0),
                        int(card.get("lapses") or 0),
                        float(card.get("interval_days") or 0.0),
                        due_at,
                        str(card.get("last_reviewed_at") or ""),
                        1 if card.get("suspended") else 0,
                        created_at,
                        updated_at,
                    ),
                )
            seen_dedupe.add((mem_uid, dedupe_key))
            stats["cards_migrated"] += 1

            for idx, lr in enumerate(logs_by_card.get(str(card["id"]), [])):
                if not dry_run:
                    mem_conn.execute(
                        """INSERT INTO review_logs (
                            id, client_review_id, card_id, deck_id, user_id, grade, elapsed_ms,
                            interval_days, was_new, prev_state_json, reviewed_at, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            _new_id("rev"),
                            f"migrate:learn:{lr['id']}",
                            new_cid,
                            deck_id,
                            mem_uid,
                            int(lr.get("grade") or 3),
                            int(lr.get("elapsed_ms") or 0),
                            float(lr.get("interval_days") or 0.0),
                            1 if idx == 0 else 0,
                            str(lr.get("prev_state_json") or "{}"),
                            str(lr.get("reviewed_at") or created_at),
                            str(lr.get("created_at") or lr.get("reviewed_at") or created_at),
                        ),
                    )
                stats["review_logs_migrated"] += 1
    finally:
        src.close()

    return stats


def _migrate_language(
    *,
    language_db_path: Path,
    mem_conn: sqlite3.Connection,
    language_origin: str,
    dry_run: bool,
    user_cache: dict[str, str],
    deck_cache: dict[tuple[str, str], str],
    seen_dedupe: set[tuple[str, str]],
) -> dict[str, Any]:
    stats: dict[str, Any] = {
        "source": "language",
        "db_path": str(language_db_path),
        "present": language_db_path.is_file(),
        "decks_created": 0,
        "cards_migrated": 0,
        "cards_skipped_existing": 0,
        "cards_skipped_sample": 0,
        "review_logs_migrated": 0,
    }
    if not language_db_path.is_file():
        return stats

    src = _open_readonly(language_db_path)
    try:
        if not _table_exists(src, "cards") or not _table_exists(src, "users"):
            return stats
        users_by_id = {str(r["id"]): dict(r) for r in src.execute("SELECT * FROM users").fetchall()}
        profiles_by_id: dict[str, dict[str, Any]] = {}
        if _table_exists(src, "language_profiles"):
            for pr in src.execute("SELECT * FROM language_profiles").fetchall():
                profiles_by_id[str(pr["id"])] = dict(pr)

        reviews_by_card: dict[str, dict[str, Any]] = {}
        if _table_exists(src, "card_reviews"):
            for rr in src.execute("SELECT * FROM card_reviews").fetchall():
                reviews_by_card[str(rr["card_id"])] = dict(rr)

        logs_by_card: dict[str, list[dict[str, Any]]] = {}
        if _table_exists(src, "review_logs"):
            for lr in src.execute("SELECT * FROM review_logs ORDER BY reviewed_at ASC").fetchall():
                logs_by_card.setdefault(str(lr["card_id"]), []).append(dict(lr))

        clean_origin = language_origin.rstrip("/")

        for row in src.execute("SELECT * FROM cards ORDER BY created_at ASC").fetchall():
            card = dict(row)
            old_uid = str(card.get("user_id") or "")
            u = users_by_id.get(old_uid)
            if not u or not str(u.get("email") or "").strip():
                continue
            email = str(u["email"]).strip().lower()
            if _is_sample_email(email):
                stats["cards_skipped_sample"] += 1
                continue

            mem_uid = _ensure_memory_user(
                mem_conn,
                email=email,
                name=str(u.get("name") or ""),
                picture=str(u.get("picture") or ""),
                role=str(u.get("role") or "member"),
                dry_run=dry_run,
                dry_cache=user_cache,
            )
            dedupe_key = f"migrate:language:{card['id']}"
            if _card_already_migrated(
                mem_conn,
                user_id=mem_uid,
                dedupe_key=dedupe_key,
                seen_dedupe=seen_dedupe,
            ):
                stats["cards_skipped_existing"] += 1
                continue

            profile_id = str(card.get("profile_id") or "").strip()
            prof = profiles_by_id.get(profile_id, {})
            deck_name = str(prof.get("name") or "Language").strip() or "Language"
            daily_limit = int(prof["daily_new_limit"]) if prof.get("daily_new_limit") else 12
            deck_dialect = str(prof.get("spoken_dialect") or card.get("voice_dialect") or "").strip()
            deck_id = _ensure_memory_deck(
                mem_conn,
                user_id=mem_uid,
                name=deck_name,
                daily_new_limit=daily_limit,
                tts_dialect=deck_dialect,
                dry_run=dry_run,
                dry_deck_cache=deck_cache,
                stats=stats,
            )

            old_type = str(card.get("card_type") or "recall").strip().lower()
            mem_card_type = "cloze" if old_type == "cloze" else "basic"
            front = str(card.get("front") or "").strip()
            back = str(card.get("back") or "").strip()
            example = str(card.get("example") or "").strip()
            raw_notes = str(card.get("notes") or "").strip()
            notes_parts = []
            if example:
                notes_parts.append(f"Example: {example}")
            if raw_notes:
                notes_parts.append(raw_notes)
            notes = "\n\n".join(notes_parts)[:1200]

            sub_deck = str(card.get("deck") or "").strip()
            tags: list[str] = []
            if sub_deck and sub_deck.lower() != deck_name.lower():
                tags.append(sub_deck[:40])
            if old_type in {"speak", "listen", "sign", "cloze"} and old_type not in {t.lower() for t in tags}:
                tags.append(old_type)

            voice_dialect = str(card.get("voice_dialect") or "").strip()
            if not voice_dialect:
                voice_dialect = (
                    str(prof.get("listening_dialect") or deck_dialect)
                    if old_type == "listen"
                    else deck_dialect
                )

            audio_first = 1 if old_type == "listen" else 0
            audio_text = ""
            if old_type == "listen":
                m = _LISTEN_QUOTED_RE.search(front)
                audio_text = (m.group(1).strip() if m else (example or front))[:500]
            elif old_type == "sign":
                audio_text = _SIGN_PREFIX_RE.sub("", front).strip()[:500]

            video_id = str(card.get("video_id") or "").strip()
            clip_start = int(card.get("clip_start_sec") or 0)
            clip_end = int(card.get("clip_end_sec") or 0)
            source_ref: dict[str, Any] = {}
            if profile_id:
                source_ref["profile_id"] = profile_id
            if sub_deck:
                source_ref["sub_deck"] = sub_deck
            source_url = ""
            if video_id:
                source_ref["video_id"] = video_id
                source_ref["clip_start_sec"] = clip_start
                source_ref["clip_end_sec"] = clip_end
                if clean_origin:
                    source_url = (
                        f"{clean_origin}/#tab=watch&profile={quote(profile_id)}"
                        f"&video={quote(video_id)}&start={clip_start}&end={clip_end}"
                    )
            elif old_type == "speak" and back:
                source_ref["card_type"] = "speak"
                source_ref["phrase"] = back[:240]
                if voice_dialect:
                    source_ref["dialect"] = voice_dialect
                if clean_origin:
                    source_url = (
                        f"{clean_origin}/#tab=speak&profile={quote(profile_id)}"
                        f"&phrase={quote(back[:240])}&dialect={quote(voice_dialect)}"
                    )

            rev = reviews_by_card.get(str(card["id"]), {})
            now_iso = _utc_now_iso()
            created_at = str(card.get("created_at") or now_iso)
            updated_at = str(card.get("updated_at") or created_at)
            due_at = str(rev.get("due_at") or created_at)

            new_cid = _new_id("crd")
            if not dry_run:
                mem_conn.execute(
                    """INSERT INTO cards (
                        id, user_id, deck_id, card_type, front, back, hint, notes, tags_json,
                        front_media_path, back_media_path, svg_markup, tts_dialect, audio_first, audio_text,
                        source_app, source_id, source_ref_json, source_label, source_url, dedupe_key,
                        state, stability, difficulty, reps, lapses, interval_days, due_at, last_reviewed_at,
                        suspended, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, '', ?, ?, '', '', '', ?, ?, ?,
                              'language', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        new_cid,
                        mem_uid,
                        deck_id,
                        mem_card_type,
                        front,
                        back,
                        notes,
                        json.dumps(tags[:8], ensure_ascii=False),
                        voice_dialect[:24],
                        audio_first,
                        audio_text,
                        profile_id,
                        json.dumps(source_ref, ensure_ascii=False),
                        deck_name[:180],
                        source_url,
                        dedupe_key,
                        str(rev.get("state") or "new"),
                        float(rev.get("stability") or 0.0),
                        float(rev.get("difficulty") or 0.0),
                        int(rev.get("reps") or 0),
                        int(rev.get("lapses") or 0),
                        float(rev.get("interval_days") or 0.0),
                        due_at,
                        str(rev.get("last_reviewed_at") or ""),
                        1 if card.get("suspended") else 0,
                        created_at,
                        updated_at,
                    ),
                )
            seen_dedupe.add((mem_uid, dedupe_key))
            stats["cards_migrated"] += 1

            for idx, lr in enumerate(logs_by_card.get(str(card["id"]), [])):
                if not dry_run:
                    mem_conn.execute(
                        """INSERT INTO review_logs (
                            id, client_review_id, card_id, deck_id, user_id, grade, elapsed_ms,
                            interval_days, was_new, prev_state_json, reviewed_at, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 0.0, ?, ?, ?, ?)""",
                        (
                            _new_id("rev"),
                            f"migrate:language:{lr['id']}",
                            new_cid,
                            deck_id,
                            mem_uid,
                            int(lr.get("grade") or 3),
                            int(lr.get("elapsed_ms") or 0),
                            1 if idx == 0 else 0,
                            str(lr.get("prev_state_json") or "{}"),
                            str(lr.get("reviewed_at") or created_at),
                            str(lr.get("reviewed_at") or created_at),
                        ),
                    )
                stats["review_logs_migrated"] += 1
    finally:
        src.close()

    return stats


def run_memory_migrate(
    root_dir: Path,
    *,
    source: str = "all",
    dry_run: bool = False,
    learn_db_path: Path | None = None,
    language_db_path: Path | None = None,
    memory_db_path: Path | None = None,
    learn_origin: str = "",
    language_origin: str = "",
) -> dict[str, Any]:
    """Idempotently migrate legacy Learn and/or Language Lab FSRS cards into apps/memory."""
    clean_source = (source or "all").strip().lower()
    if clean_source not in {"all", "learn", "language"}:
        raise ValueError(f"Unsupported --source value {source!r}; expected learn, language, or all.")

    resolved_root = root_dir.resolve()
    mem_db = (memory_db_path or (resolved_root / "apps" / "memory" / "data" / "memory.db")).resolve()
    mem_users_dir = mem_db.parent / "users"
    l_db = (learn_db_path or (resolved_root / "apps" / "learn" / "data" / "learn.db")).resolve()
    lang_db = (
        language_db_path or (resolved_root / "apps" / "language-lab" / "data" / "language.db")
    ).resolve()

    ans_learn_origin, ans_lang_origin = _resolve_origins_from_answers(resolved_root)
    eff_learn_origin = (learn_origin or ans_learn_origin).strip()
    eff_lang_origin = (language_origin or ans_lang_origin).strip()

    mem_conn = _open_memory_db(mem_db, dry_run=dry_run)
    user_cache: dict[str, str] = {}
    deck_cache: dict[tuple[str, str], str] = {}
    seen_dedupe: set[tuple[str, str]] = set()
    sources_report: dict[str, Any] = {}

    try:
        if clean_source in {"all", "learn"}:
            sources_report["learn"] = _migrate_learn(
                resolved_root,
                learn_db_path=l_db,
                memory_users_dir=mem_users_dir,
                mem_conn=mem_conn,
                learn_origin=eff_learn_origin,
                dry_run=dry_run,
                user_cache=user_cache,
                deck_cache=deck_cache,
                seen_dedupe=seen_dedupe,
            )
        if clean_source in {"all", "language"}:
            sources_report["language"] = _migrate_language(
                language_db_path=lang_db,
                mem_conn=mem_conn,
                language_origin=eff_lang_origin,
                dry_run=dry_run,
                user_cache=user_cache,
                deck_cache=deck_cache,
                seen_dedupe=seen_dedupe,
            )
        if not dry_run:
            mem_conn.commit()
    except Exception:
        if not dry_run:
            mem_conn.rollback()
        raise
    finally:
        mem_conn.close()

    total_cards = sum(int(r.get("cards_migrated") or 0) for r in sources_report.values())
    total_skipped = sum(int(r.get("cards_skipped_existing") or 0) for r in sources_report.values())
    total_logs = sum(int(r.get("review_logs_migrated") or 0) for r in sources_report.values())
    total_decks = sum(int(r.get("decks_created") or 0) for r in sources_report.values())

    return {
        "ok": True,
        "status": "ok",
        "dry_run": dry_run,
        "source": clean_source,
        "memory_db_path": str(mem_db),
        "totals": {
            "decks_created": total_decks,
            "cards_migrated": total_cards,
            "cards_skipped_existing": total_skipped,
            "review_logs_migrated": total_logs,
        },
        "sources": sources_report,
    }
