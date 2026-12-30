"""Schema definition, validation constants, and row helpers for ScheduleDB."""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
from datetime import UTC, datetime
from typing import Any

from toolbox_core.sqlite import Migration, SQLiteDatabase, ensure_columns, run_migrations

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

VALID_TIERS = frozenset({"must", "should", "want"})
VALID_EFFORTS = frozenset({"light", "medium", "deep"})
VALID_SLOTS = frozenset({"anytime", "morning", "afternoon", "evening"})
VALID_TASK_STATUSES = frozenset({"todo", "done", "dropped"})
VALID_ENERGIES = frozenset({"light", "normal", "high"})
VALID_PRESET_KINDS = frozenset({"break", "school", "work", "custom"})
VALID_PLAN_STATUSES = frozenset({"draft", "applied", "discarded"})

DEFAULT_TAGS: tuple[str, ...] = ("School", "Work", "Project", "Errand", "Fun", "Rest")

STARTER_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "name": "Break / Open Days",
        "kind": "break",
        "weekday_mins": {"0": 240, "1": 240, "2": 240, "3": 240, "4": 240, "5": 240, "6": 240},
        "anchors": [],
        "buffer_pct": 20,
        "is_default": True,
    },
    {
        "name": "School / Work Week",
        "kind": "school",
        "weekday_mins": {"0": 150, "1": 150, "2": 150, "3": 150, "4": 180, "5": 240, "6": 240},
        "anchors": [
            {
                "title": "School / Work",
                "days": [0, 1, 2, 3, 4],
                "start_time": "08:30",
                "end_time": "15:30",
                "note": "Weekday core hours",
            }
        ],
        "buffer_pct": 20,
        "is_default": False,
    },
)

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
    buffer_pct INTEGER NOT NULL DEFAULT 20,
    default_daily_mins INTEGER NOT NULL DEFAULT 240,
    active_preset_id TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS routine_presets (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'custom',
    weekday_mins_json TEXT NOT NULL DEFAULT '{}',
    anchors_json TEXT NOT NULL DEFAULT '[]',
    buffer_pct INTEGER NOT NULL DEFAULT 20,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_presets_user
    ON routine_presets(user_id, created_at ASC);

CREATE TABLE IF NOT EXISTS day_settings (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    available_mins INTEGER,
    energy TEXT NOT NULL DEFAULT 'normal',
    anchors_json TEXT NOT NULL DEFAULT '[]',
    note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, date)
);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    client_id TEXT NOT NULL DEFAULT '',
    parent_id TEXT REFERENCES tasks(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    tier TEXT NOT NULL DEFAULT 'should',
    tag TEXT NOT NULL DEFAULT '',
    effort TEXT NOT NULL DEFAULT 'medium',
    est_minutes INTEGER NOT NULL DEFAULT 30,
    due_date TEXT NOT NULL DEFAULT '',
    scheduled_date TEXT NOT NULL DEFAULT '',
    time_slot TEXT NOT NULL DEFAULT 'anytime',
    status TEXT NOT NULL DEFAULT 'todo',
    sort_order INTEGER NOT NULL DEFAULT 0,
    rollover_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_tasks_user_date
    ON tasks(user_id, scheduled_date, status, sort_order ASC, created_at ASC);

CREATE INDEX IF NOT EXISTS idx_tasks_user_status
    ON tasks(user_id, status, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_tasks_client_id
    ON tasks(user_id, client_id);

CREATE TABLE IF NOT EXISTS planning_sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    horizon_start TEXT NOT NULL,
    horizon_days INTEGER NOT NULL DEFAULT 3,
    current_step INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'draft',
    brain_dump TEXT NOT NULL DEFAULT '',
    state_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_planning_user_status
    ON planning_sessions(user_id, status, updated_at DESC);

CREATE TABLE IF NOT EXISTS advisor_threads (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT 'New planning chat',
    conversation_id TEXT NOT NULL DEFAULT '',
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
    steps_json TEXT NOT NULL DEFAULT '[]',
    model TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_advisor_messages_thread
    ON advisor_messages(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS advisor_proposals (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES advisor_threads(id) ON DELETE CASCADE,
    message_id TEXT NOT NULL REFERENCES advisor_messages(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    action_type TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    applied_result_json TEXT NOT NULL DEFAULT '{}',
    envelope_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_advisor_proposals_thread
    ON advisor_proposals(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS usage_events (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workflow TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    auth_mode TEXT NOT NULL DEFAULT 'api_key',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    estimated_usd REAL NOT NULL DEFAULT 0.0,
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
    if isinstance(raw, type(fallback)):
        return raw
    try:
        parsed = json.loads(str(raw))
        return parsed if isinstance(parsed, type(fallback)) else fallback
    except (ValueError, TypeError):
        return fallback


def _clamp_int(value: Any, lo: int, hi: int, default: int) -> int:
    try:
        num = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, num))


def _clean_date(raw: Any) -> str:
    txt = str(raw or "").strip()
    return txt if DATE_RE.match(txt) else ""


def _clean_choice(raw: Any, valid: frozenset[str], default: str) -> str:
    val = str(raw or "").strip().lower()
    return val if val in valid else default


def _clean_tags(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return list(DEFAULT_TAGS)
    seen: set[str] = set()
    out: list[str] = []
    for item in raw:
        txt = str(item or "").strip()[:32]
        key = txt.lower()
        if txt and key not in seen:
            seen.add(key)
            out.append(txt)
        if len(out) >= 16:
            break
    return out or list(DEFAULT_TAGS)


def _clean_weekday_mins(raw: Any, default_mins: int = 240) -> dict[str, int]:
    src = raw if isinstance(raw, dict) else {}
    out: dict[str, int] = {}
    for d in range(7):
        key = str(d)
        val = src.get(key, src.get(d, default_mins))
        out[key] = _clamp_int(val, 0, 720, default_mins)
    return out


def _clean_anchors(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, str):
            txt = item.strip()[:120]
            if txt:
                out.append({"title": txt, "days": [0, 1, 2, 3, 4, 5, 6], "start_time": "", "end_time": "", "note": ""})
        elif isinstance(item, dict):
            title = str(item.get("title") or "").strip()[:120]
            if not title:
                continue
            raw_days = item.get("days")
            days: list[int] = []
            if isinstance(raw_days, list):
                for d in raw_days:
                    di = _clamp_int(d, 0, 6, -1)
                    if 0 <= di <= 6 and di not in days:
                        days.append(di)
            days.sort()
            out.append(
                {
                    "title": title,
                    "days": days or [0, 1, 2, 3, 4],
                    "start_time": str(item.get("start_time") or "").strip()[:16],
                    "end_time": str(item.get("end_time") or "").strip()[:16],
                    "note": str(item.get("note") or "").strip()[:160],
                }
            )
        if len(out) >= 20:
            break
    return out


def _clean_day_anchors(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        txt = str(item or "").strip()[:140]
        if txt:
            out.append(txt)
        if len(out) >= 10:
            break
    return out


def _migrate_v1_legacy_columns(conn: sqlite3.Connection) -> None:
    ensure_columns(
        conn,
        "advisor_proposals",
        (("envelope_json", "TEXT NOT NULL DEFAULT '{}'"),),
    )


MIGRATIONS: tuple[Migration, ...] = (
    Migration(1, "legacy_column_catchup", _migrate_v1_legacy_columns),
)


class BaseScheduleDB(SQLiteDatabase):
    def _init_schema(self) -> None:
        run_migrations(self, MIGRATIONS, baseline_sql=SCHEMA_SQL)
