"""Schema definitions, constants, row mappers, and SQLite base class for Decisions."""

from __future__ import annotations

import json
import secrets
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from toolbox_core.push import build_push_schema_sql
from toolbox_core.shares import build_share_schema_sql
from toolbox_core.sqlite import Migration, SQLiteDatabase, ensure_columns, run_migrations

VALID_MODES = frozenset({"guided", "manual"})
LEGACY_MODE_ALIASES: dict[str, str] = {"quick": "manual", "deep": "manual"}
DEFAULT_MODE = "guided"
MODE_STEP_COUNTS: dict[str, int] = {"guided": 6, "manual": 5}


def parse_mode(raw: Any) -> str | None:
    cand = str(raw or "").strip().lower()
    if cand in VALID_MODES:
        return cand
    if cand in LEGACY_MODE_ALIASES:
        return LEGACY_MODE_ALIASES[cand]
    return None


def normalize_mode(raw: Any, *, default: str = DEFAULT_MODE) -> str:
    return parse_mode(raw) or default


def max_step_for_mode(mode: str) -> int:
    return MODE_STEP_COUNTS.get(normalize_mode(mode), 5)


VALID_STATUSES = frozenset({"active", "decided", "archived"})
VALID_REVERSIBILITY = frozenset({"two_way", "costly", "one_way"})
VALID_OPTION_STATUSES = frozenset({"active", "eliminated"})
VALID_GUT_REACTIONS = frozenset({"", "relief", "neutral", "dread"})
VALID_PARKED_KINDS = frozenset({"worry", "unknown", "constraint"})
VALID_OUTCOME_RATINGS = frozenset({"glad", "mixed", "regret"})
VALID_WORRY_HAPPENED = frozenset({"no", "partly", "yes"})

DEFAULT_STRESS_TEST: dict[str, Any] = {
    "premortem": "",
    "mitigation": "",
    "ten_days": "",
    "ten_months": "",
    "ten_years": "",
    "info_check": "",
    "info_check_done": False,
}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL DEFAULT '',
    picture TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'member',
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_profiles (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    timezone TEXT NOT NULL DEFAULT '',
    default_mode TEXT NOT NULL DEFAULT 'guided',
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decisions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'guided',
    status TEXT NOT NULL DEFAULT 'active',
    current_step INTEGER NOT NULL DEFAULT 1,
    template_key TEXT NOT NULL DEFAULT '',
    brain_dump TEXT NOT NULL DEFAULT '',
    core_question TEXT NOT NULL DEFAULT '',
    reversibility TEXT NOT NULL DEFAULT 'two_way',
    deadline TEXT NOT NULL DEFAULT '',
    good_enough_bar TEXT NOT NULL DEFAULT '',
    out_of_scope TEXT NOT NULL DEFAULT '',
    stress_test_json TEXT NOT NULL DEFAULT '{}',
    chosen_option_id TEXT NOT NULL DEFAULT '',
    decision_reason TEXT NOT NULL DEFAULT '',
    first_step TEXT NOT NULL DEFAULT '',
    first_step_done INTEGER NOT NULL DEFAULT 0,
    pivot_trigger TEXT NOT NULL DEFAULT '',
    confidence INTEGER,
    revisit_date TEXT NOT NULL DEFAULT '',
    decided_at TEXT NOT NULL DEFAULT '',
    pairwise_completed_at TEXT NOT NULL DEFAULT '',
    guided_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_decisions_user_status
    ON decisions(user_id, status, updated_at DESC);

CREATE TABLE IF NOT EXISTS decision_options (
    id TEXT PRIMARY KEY,
    decision_id TEXT NOT NULL REFERENCES decisions(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    pros_json TEXT NOT NULL DEFAULT '[]',
    cons_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'active',
    gut_reaction TEXT NOT NULL DEFAULT '',
    gut_note TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_options_decision
    ON decision_options(decision_id, sort_order ASC, created_at ASC);

CREATE TABLE IF NOT EXISTS decision_criteria (
    id TEXT PRIMARY KEY,
    decision_id TEXT NOT NULL REFERENCES decisions(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    weight INTEGER NOT NULL DEFAULT 3,
    is_dealbreaker INTEGER NOT NULL DEFAULT 0,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_criteria_decision
    ON decision_criteria(decision_id, sort_order ASC, created_at ASC);

CREATE TABLE IF NOT EXISTS decision_scores (
    decision_id TEXT NOT NULL REFERENCES decisions(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    option_id TEXT NOT NULL REFERENCES decision_options(id) ON DELETE CASCADE,
    criterion_id TEXT NOT NULL REFERENCES decision_criteria(id) ON DELETE CASCADE,
    score INTEGER NOT NULL DEFAULT 3,
    dealbreaker_failed INTEGER NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (decision_id, option_id, criterion_id)
);

CREATE TABLE IF NOT EXISTS decision_parked (
    id TEXT PRIMARY KEY,
    decision_id TEXT NOT NULL REFERENCES decisions(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL DEFAULT 'worry',
    text TEXT NOT NULL,
    resolved INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_parked_decision
    ON decision_parked(decision_id, resolved ASC, created_at ASC);

CREATE TABLE IF NOT EXISTS decision_outcomes (
    id TEXT PRIMARY KEY,
    decision_id TEXT NOT NULL REFERENCES decisions(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    outcome_rating TEXT NOT NULL DEFAULT 'glad',
    worry_happened TEXT NOT NULL DEFAULT 'no',
    takeaway TEXT NOT NULL DEFAULT '',
    reviewed_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_outcomes_user
    ON decision_outcomes(user_id, reviewed_at DESC);

CREATE TABLE IF NOT EXISTS advisor_threads (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    decision_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT 'AI Adviser',
    conversation_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_threads_user
    ON advisor_threads(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS advisor_messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES advisor_threads(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    steps_json TEXT NOT NULL DEFAULT '[]',
    model TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_thread
    ON advisor_messages(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS advisor_proposals (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES advisor_threads(id) ON DELETE CASCADE,
    message_id TEXT NOT NULL REFERENCES advisor_messages(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    decision_id TEXT NOT NULL DEFAULT '',
    action_type TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    applied_result_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_proposals_thread
    ON advisor_proposals(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS usage_events (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workflow TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    auth_mode TEXT NOT NULL DEFAULT '',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    est_usd REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_usage_user_created
    ON usage_events(user_id, created_at DESC);
"""


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(8)}"


def _loads_json(raw: Any, fallback: Any) -> Any:
    if raw is None:
        return fallback
    if isinstance(raw, (dict, list)):
        return raw
    try:
        parsed = json.loads(str(raw))
        return parsed if isinstance(parsed, type(fallback)) else fallback
    except (ValueError, TypeError):
        return fallback


def _clean_str_list(items: Any, *, max_items: int = 12, max_len: int = 240) -> list[str]:
    if not isinstance(items, list):
        return []
    out: list[str] = []
    for item in items:
        text = str(item or "").strip()
        if text:
            out.append(text[:max_len])
        if len(out) >= max_items:
            break
    return out


def _clamp_int(value: Any, lo: int, hi: int, default: int) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, num))


def _migrate_v1_legacy_columns(conn: sqlite3.Connection) -> None:
    added_decisions = ensure_columns(
        conn,
        "decisions",
        (
            ("pairwise_completed_at", "TEXT NOT NULL DEFAULT ''"),
            ("guided_json", "TEXT NOT NULL DEFAULT '{}'"),
        ),
    )
    if "guided_json" in added_decisions:
        # One-time switch: Guided becomes the default pace. Profiles still on the old
        # implicit 'quick' default move to 'guided'; explicit 'deep' choices are kept.
        conn.execute("UPDATE user_profiles SET default_mode = 'guided' WHERE default_mode = 'quick'")
    ensure_columns(
        conn,
        "advisor_proposals",
        (
            ("undo_payload_json", "TEXT NOT NULL DEFAULT 'null'"),
            ("meta_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("applied_at", "TEXT NOT NULL DEFAULT ''"),
        ),
    )
    ensure_columns(conn, "usage_events", (("est_usd", "REAL NOT NULL DEFAULT 0.0"),))


def _migrate_v2_push_and_share_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(build_push_schema_sql("user_email"))
    conn.executescript(build_share_schema_sql("user_email"))
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS revisit_push_log (
            decision_id TEXT NOT NULL REFERENCES decisions(id) ON DELETE CASCADE,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            revisit_date TEXT NOT NULL,
            notified_at TEXT NOT NULL,
            PRIMARY KEY (decision_id, revisit_date)
        );
        CREATE INDEX IF NOT EXISTS idx_revisit_push_log_user
            ON revisit_push_log(user_id, notified_at DESC);
        """
    )


def _migrate_v3_merge_quick_deep_to_manual(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE user_profiles SET default_mode = 'manual' WHERE default_mode IN ('quick', 'deep')")
    # Remap legacy quick steps (1:Frame, 2:Compare, 3:Commit) into 5-step manual flow:
    # Step 3 -> 5 (Commit); Step 2 -> 4 (Compare) if scores exist else 2 (Options).
    conn.execute(
        """
        UPDATE decisions
           SET current_step = CASE
                 WHEN current_step >= 3 OR status IN ('decided', 'archived') THEN 5
                 WHEN current_step = 2
                      AND EXISTS (SELECT 1 FROM decision_scores s WHERE s.decision_id = decisions.id)
                      THEN 4
                 WHEN current_step = 2 THEN 2
                 ELSE 1
               END,
               mode = 'manual'
         WHERE mode = 'quick'
        """
    )
    conn.execute("UPDATE decisions SET mode = 'manual' WHERE mode = 'deep'")


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "legacy_column_catchup", _migrate_v1_legacy_columns),
    Migration(2, "push_share_and_revisit_log_tables", _migrate_v2_push_and_share_tables),
    Migration(3, "merge_quick_deep_to_manual", _migrate_v3_merge_quick_deep_to_manual),
)


class BaseDecisionsDB(SQLiteDatabase):
    """Shared connection management, schema initialization, and row converters."""

    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path, serialize=True)

    def _init_schema(self) -> None:
        run_migrations(self, MIGRATIONS, baseline_sql=SCHEMA_SQL)

    def _row_to_decision(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        raw_st = _loads_json(d.pop("stress_test_json", "{}"), {})
        stress = dict(DEFAULT_STRESS_TEST)
        for key in DEFAULT_STRESS_TEST:
            if key in raw_st:
                stress[key] = bool(raw_st[key]) if key == "info_check_done" else str(raw_st[key] or "")
        d["stress_test"] = stress
        d["first_step_done"] = bool(d.get("first_step_done"))
        raw_guided = _loads_json(d.pop("guided_json", "{}"), {})
        d["guided"] = raw_guided if isinstance(raw_guided, dict) else {}
        return d

    def _row_to_option(self, row: sqlite3.Row) -> dict[str, Any]:
        o = dict(row)
        o["pros"] = _clean_str_list(_loads_json(o.pop("pros_json", "[]"), []))
        o["cons"] = _clean_str_list(_loads_json(o.pop("cons_json", "[]"), []))
        return o

    def _row_to_criterion(self, row: sqlite3.Row) -> dict[str, Any]:
        c = dict(row)
        c["is_dealbreaker"] = bool(c.get("is_dealbreaker"))
        return c

    def _row_to_score(self, row: sqlite3.Row) -> dict[str, Any]:
        s = dict(row)
        s["dealbreaker_failed"] = bool(s.get("dealbreaker_failed"))
        return s

    def _row_to_parked(self, row: sqlite3.Row) -> dict[str, Any]:
        p = dict(row)
        p["resolved"] = bool(p.get("resolved"))
        return p

    def _row_to_proposal(self, row: sqlite3.Row) -> dict[str, Any]:
        p = dict(row)
        p["action"] = p.get("action_type") or ""
        p["payload"] = _loads_json(p.pop("payload_json", "{}"), {})
        p["applied_result"] = _loads_json(p.pop("applied_result_json", "{}"), {})
        raw_undo = p.pop("undo_payload_json", "null")
        try:
            parsed_undo = json.loads(str(raw_undo)) if raw_undo else None
            p["undo_payload"] = parsed_undo if isinstance(parsed_undo, dict) else None
        except (ValueError, TypeError):
            p["undo_payload"] = None
        p["meta"] = _loads_json(p.pop("meta_json", "{}"), {})
        p["applied_at"] = p.get("applied_at") or None
        return p

    def _touch_decision(self, conn: sqlite3.Connection, user_id: str, decision_id: str) -> None:
        conn.execute(
            "UPDATE decisions SET updated_at = ? WHERE id = ? AND user_id = ?",
            (utc_now_iso(), decision_id, user_id),
        )

    def _decision_exists(self, conn: sqlite3.Connection, user_id: str, decision_id: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM decisions WHERE id = ? AND user_id = ?",
            (decision_id, user_id),
        ).fetchone()
        return row is not None
