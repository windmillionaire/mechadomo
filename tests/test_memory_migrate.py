"""Tests for idempotent Learn & Language Lab -> Memory migration (`./setup.sh memory-migrate`)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from suite.__main__ import main as cli_main
from suite.memory_migrate import run_memory_migrate


def _create_legacy_learn_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE users (
            id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL DEFAULT '',
            picture TEXT NOT NULL DEFAULT '', role TEXT NOT NULL DEFAULT 'member',
            created_at TEXT NOT NULL, last_login_at TEXT NOT NULL
        );
        CREATE TABLE lesson_media (
            id TEXT PRIMARY KEY, lesson_id TEXT NOT NULL, section_id TEXT NOT NULL DEFAULT '',
            user_id TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'wikimedia', title TEXT NOT NULL DEFAULT '',
            caption TEXT NOT NULL DEFAULT '', attribution TEXT NOT NULL DEFAULT '',
            source_url TEXT NOT NULL DEFAULT '', filename TEXT NOT NULL,
            mime_type TEXT NOT NULL DEFAULT 'image/png', created_at TEXT NOT NULL
        );
        CREATE TABLE flashcards (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL, lesson_id TEXT,
            section_id TEXT NOT NULL DEFAULT '', domain_key TEXT NOT NULL DEFAULT 'general',
            domain_name TEXT NOT NULL DEFAULT 'General', lesson_title TEXT NOT NULL DEFAULT '',
            front TEXT NOT NULL, back TEXT NOT NULL, hint TEXT NOT NULL DEFAULT '',
            media_id TEXT NOT NULL DEFAULT '', svg_markup TEXT NOT NULL DEFAULT '',
            state TEXT NOT NULL DEFAULT 'new', stability REAL NOT NULL DEFAULT 0.0,
            difficulty REAL NOT NULL DEFAULT 0.0, reps INTEGER NOT NULL DEFAULT 0,
            lapses INTEGER NOT NULL DEFAULT 0, interval_days REAL NOT NULL DEFAULT 0.0,
            due_at TEXT NOT NULL, last_reviewed_at TEXT NOT NULL DEFAULT '',
            suspended INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE review_logs (
            id TEXT PRIMARY KEY, client_review_id TEXT NOT NULL DEFAULT '',
            card_id TEXT NOT NULL, user_id TEXT NOT NULL, grade INTEGER NOT NULL,
            elapsed_ms INTEGER NOT NULL DEFAULT 0, interval_days REAL NOT NULL DEFAULT 0.0,
            prev_state_json TEXT NOT NULL DEFAULT '', reviewed_at TEXT NOT NULL, created_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO users VALUES ('u_real', 'alice@example.com', 'Alice', '', 'admin', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
    )
    conn.execute(
        "INSERT INTO users VALUES ('u_samp', 'alice+sample@example.com', 'Sample', '', 'member', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
    )
    conn.execute(
        "INSERT INTO lesson_media VALUES ('med_1', 'lsn_1', 'sec_1', 'u_real', 'gemini_image', 'Diagram', '', '', '', 'orbit.png', 'image/png', '2026-01-01T00:00:00Z')"
    )
    media_file = db_path.parent / "users" / "u_real" / "lessons" / "lsn_1" / "media" / "orbit.png"
    media_file.parent.mkdir(parents=True, exist_ok=True)
    media_file.write_bytes(b"\x89PNG\r\n\x1a\nfake-orbit")

    conn.execute(
        """INSERT INTO flashcards VALUES (
            'crd_l1', 'u_real', 'lsn_1', 'sec_1', 'science', 'Physics & Cosmos', 'Lagrange Points',
            'Why does L2 match Earth year?', 'Earth + Sun pull inward together.', 'Gravity sum',
            'med_1', '<svg viewBox="0 0 10 10"><circle cx="5" cy="5" r="4"/><script>bad()</script></svg>',
            'review', 12.5, 4.2, 4, 1, 10.0, '2026-02-01T00:00:00Z', '2026-01-22T00:00:00Z',
            0, '2026-01-02T00:00:00Z', '2026-01-22T00:00:00Z'
        )"""
    )
    conn.execute(
        """INSERT INTO flashcards VALUES (
            'crd_samp', 'u_samp', 'lsn_s', '', 'science', 'Physics', 'Sample Lesson',
            'Sample Q', 'Sample A', '', '', '',
            'new', 0.0, 0.0, 0, 0, 0.0, '2026-01-02T00:00:00Z', '',
            0, '2026-01-02T00:00:00Z', '2026-01-02T00:00:00Z'
        )"""
    )
    conn.execute(
        """INSERT INTO review_logs VALUES (
            'rev_l1', 'cli_1', 'crd_l1', 'u_real', 3, 2100, 10.0, '{}',
            '2026-01-22T00:00:00Z', '2026-01-22T00:00:00Z'
        )"""
    )
    conn.commit()
    conn.close()


def _create_legacy_language_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE users (
            id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL DEFAULT '',
            picture TEXT NOT NULL DEFAULT '', role TEXT NOT NULL DEFAULT 'member',
            active_profile_id TEXT NOT NULL DEFAULT '', accent_mode TEXT NOT NULL DEFAULT 'neon',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE language_profiles (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL, name TEXT NOT NULL,
            preset_key TEXT NOT NULL DEFAULT 'custom', target_lang TEXT NOT NULL DEFAULT 'es',
            spoken_dialect TEXT NOT NULL DEFAULT 'es-MX', listening_dialect TEXT NOT NULL DEFAULT 'es-ES',
            secondary_lang TEXT NOT NULL DEFAULT '', cefr_level TEXT NOT NULL DEFAULT 'B1',
            goal_title TEXT NOT NULL DEFAULT '', goal_date TEXT NOT NULL DEFAULT '',
            interests_json TEXT NOT NULL DEFAULT '[]', notes TEXT NOT NULL DEFAULT '',
            daily_new_limit INTEGER NOT NULL DEFAULT 15, placement_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE cards (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL, profile_id TEXT NOT NULL,
            deck TEXT NOT NULL DEFAULT 'General', card_type TEXT NOT NULL DEFAULT 'recall',
            front TEXT NOT NULL, back TEXT NOT NULL, example TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '', voice_dialect TEXT NOT NULL DEFAULT 'es-MX',
            source TEXT NOT NULL DEFAULT 'manual', video_id TEXT NOT NULL DEFAULT '',
            clip_start_sec INTEGER NOT NULL DEFAULT 0, clip_end_sec INTEGER NOT NULL DEFAULT 0,
            suspended INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE card_reviews (
            card_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, profile_id TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'new', stability REAL NOT NULL DEFAULT 0.0,
            difficulty REAL NOT NULL DEFAULT 0.0, reps INTEGER NOT NULL DEFAULT 0,
            lapses INTEGER NOT NULL DEFAULT 0, interval_days REAL NOT NULL DEFAULT 0.0,
            due_at TEXT NOT NULL, last_reviewed_at TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE review_logs (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL, profile_id TEXT NOT NULL,
            card_id TEXT NOT NULL, grade INTEGER NOT NULL, elapsed_ms INTEGER NOT NULL DEFAULT 0,
            speaking_attempt_id TEXT NOT NULL DEFAULT '', client_review_id TEXT NOT NULL DEFAULT '',
            prev_state_json TEXT NOT NULL DEFAULT '{}', reviewed_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO users VALUES ('lu_1', 'alice@example.com', 'Alice', '', 'admin', 'prof_1', 'deep', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
    )
    conn.execute(
        """INSERT INTO language_profiles VALUES (
            'prof_1', 'lu_1', 'Spanish — Barcelona', 'spanish_travel', 'es', 'es-MX', 'es-ES',
            'ca', 'B1', 'Trip', '', '[]', '', 15, '{}', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z'
        )"""
    )
    # Listen card (should become audio_first=1 with extracted audio_text)
    conn.execute(
        """INSERT INTO cards VALUES (
            'lc_listen', 'lu_1', 'prof_1', 'Listening & Idioms', 'listen',
            'A cashier asks: «¿Queréis bolsa?»', 'Do you all want a bag?', 'No hace falta.',
            'Spain vosotros', 'es-ES', 'starter', '', 0, 0, 0,
            '2026-01-05T00:00:00Z', '2026-01-05T00:00:00Z'
        )"""
    )
    conn.execute(
        """INSERT INTO card_reviews VALUES (
            'lc_listen', 'lu_1', 'prof_1', 'review', 7.5, 5.1, 3, 0, 7.0,
            '2026-02-05T00:00:00Z', '2026-01-29T00:00:00Z'
        )"""
    )
    # YouTube-mined speak card (should link back to Watch clip URL)
    conn.execute(
        """INSERT INTO cards VALUES (
            'lc_yt', 'lu_1', 'prof_1', 'YouTube Immersion', 'speak',
            'Order iced coffee', '¿Me pones un café con hielo?', '', 'From video',
            'es-MX', 'youtube', 'ytDemo12345', 42, 48, 0,
            '2026-01-06T00:00:00Z', '2026-01-06T00:00:00Z'
        )"""
    )
    conn.execute(
        """INSERT INTO card_reviews VALUES (
            'lc_yt', 'lu_1', 'prof_1', 'new', 0.0, 0.0, 0, 0, 0.0,
            '2026-01-06T00:00:00Z', ''
        )"""
    )
    # Cloze card
    conn.execute(
        """INSERT INTO cards VALUES (
            'lc_cloze', 'lu_1', 'prof_1', 'Grammar', 'cloze',
            '¿Qué recomiendas {{c1::para}} picar?', 'purpose', '', '',
            'es-MX', 'manual', '', 0, 0, 0,
            '2026-01-07T00:00:00Z', '2026-01-07T00:00:00Z'
        )"""
    )
    conn.execute(
        """INSERT INTO card_reviews VALUES (
            'lc_cloze', 'lu_1', 'prof_1', 'new', 0.0, 0.0, 0, 0, 0.0,
            '2026-01-07T00:00:00Z', ''
        )"""
    )
    conn.execute(
        """INSERT INTO review_logs VALUES (
            'lrev_1', 'lu_1', 'prof_1', 'lc_listen', 3, 2500, '', 'cli_lang_1', '{}', '2026-01-29T00:00:00Z'
        )"""
    )
    conn.commit()
    conn.close()


def test_memory_migrate_dry_run_execute_and_idempotency(tmp_path: Path) -> None:
    learn_db = tmp_path / "apps" / "learn" / "data" / "learn.db"
    lang_db = tmp_path / "apps" / "language-lab" / "data" / "language.db"
    mem_db = tmp_path / "apps" / "memory" / "data" / "memory.db"
    (tmp_path / ".setup").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".setup" / "answers.json").write_text(
        json.dumps({"base_domain": "example.com"}),
        encoding="utf-8",
    )

    _create_legacy_learn_db(learn_db)
    _create_legacy_language_db(lang_db)

    # 1. Dry-run reports exact counts without creating memory.db
    dry = run_memory_migrate(tmp_path, source="all", dry_run=True)
    assert dry["ok"] is True
    assert dry["dry_run"] is True
    assert dry["totals"]["cards_migrated"] == 4
    assert dry["totals"]["review_logs_migrated"] == 2
    assert dry["sources"]["learn"]["cards_skipped_sample"] == 1
    assert not mem_db.exists()

    # 2. Live migration creates unified user, decks, cards, media copy, FSRS state & logs
    res = run_memory_migrate(tmp_path, source="all", dry_run=False)
    assert res["ok"] is True
    assert res["totals"]["cards_migrated"] == 4
    assert res["totals"]["decks_created"] == 2
    assert res["sources"]["learn"]["media_copied"] == 1
    assert mem_db.is_file()

    conn = sqlite3.connect(str(mem_db))
    conn.row_factory = sqlite3.Row
    users = conn.execute("SELECT * FROM users").fetchall()
    assert len(users) == 1
    assert users[0]["email"] == "alice@example.com"
    uid = users[0]["id"]

    decks = {r["name"]: dict(r) for r in conn.execute("SELECT * FROM decks").fetchall()}
    assert "Physics & Cosmos" in decks
    assert "Spanish — Barcelona" in decks
    assert decks["Spanish — Barcelona"]["daily_new_limit"] == 15
    assert decks["Spanish — Barcelona"]["tts_dialect"] == "es-MX"

    cards_by_dk = {r["dedupe_key"]: dict(r) for r in conn.execute("SELECT * FROM cards").fetchall()}
    assert len(cards_by_dk) == 4

    c_learn = cards_by_dk["migrate:learn:crd_l1"]
    assert c_learn["source_app"] == "learn"
    assert c_learn["source_id"] == "lsn_1"
    assert json.loads(c_learn["source_ref_json"]) == {"section_id": "sec_1"}
    assert c_learn["source_url"] == "https://learn.example.com/#lesson=lsn_1&section=sec_1"
    assert c_learn["stability"] == 12.5
    assert c_learn["reps"] == 4
    assert "<circle" in c_learn["svg_markup"] and "<script" not in c_learn["svg_markup"]
    assert c_learn["front_media_path"]
    assert (tmp_path / "apps" / "memory" / "data" / "users" / uid / "card-media" / c_learn["front_media_path"]).is_file()

    c_listen = cards_by_dk["migrate:language:lc_listen"]
    assert c_listen["audio_first"] == 1
    assert c_listen["audio_text"] == "¿Queréis bolsa?"
    assert c_listen["tts_dialect"] == "es-ES"
    assert c_listen["stability"] == 7.5
    assert "Listening & Idioms" in json.loads(c_listen["tags_json"])

    c_yt = cards_by_dk["migrate:language:lc_yt"]
    assert c_yt["source_url"] == "https://language.example.com/#tab=watch&profile=prof_1&video=ytDemo12345&start=42&end=48"
    assert json.loads(c_yt["source_ref_json"])["video_id"] == "ytDemo12345"

    c_cloze = cards_by_dk["migrate:language:lc_cloze"]
    assert c_cloze["card_type"] == "cloze"

    logs = conn.execute("SELECT * FROM review_logs").fetchall()
    assert len(logs) == 2
    conn.close()

    # 3. Second run is strictly idempotent (0 new cards, 4 skipped)
    again = run_memory_migrate(tmp_path, source="all", dry_run=False)
    assert again["totals"]["cards_migrated"] == 0
    assert again["totals"]["cards_skipped_existing"] == 4
    assert again["totals"]["review_logs_migrated"] == 0

    # 4. CLI subcommand works with --json
    code = cli_main(["memory-migrate", "--source", "all", "--dry-run", "--json"], root_dir=tmp_path)
    assert code == 0
