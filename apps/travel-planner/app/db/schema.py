"""SQLite schema, stage constants, model pricing, and value helpers for Travel Planner."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

STAGES: tuple[str, ...] = ("destinations", "flights", "accommodations", "schedule")


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def current_month_prefix() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


# Paid Gemini API rates per 1M tokens: (input, output_incl_thinking, cache_read)
MODEL_PRICING_PER_1M: tuple[tuple[str, tuple[float, float, float]], ...] = (
    ("gemini-4-carbon", (4.00, 20.00, 0.20)),
    ("gemini-4-neon", (3.00, 15.00, 0.15)),
    ("gemini-helium", (1.50, 7.50, 0.075)),
    ("gemini-4-helium", (1.50, 7.50, 0.075)),
    ("gemini-4-hydrogen", (1.50, 7.50, 0.075)),
    ("gemini-3.8-flash", (1.50, 7.50, 0.15)),
)
DEFAULT_PRICING_PER_1M: tuple[float, float, float] = (3.00, 15.00, 0.15)


def estimate_turn_cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int,
) -> float:
    m = (model or "").lower()
    in_rate, out_rate, cache_rate = DEFAULT_PRICING_PER_1M
    for prefix, rates in MODEL_PRICING_PER_1M:
        if prefix in m:
            in_rate, out_rate, cache_rate = rates
            break
    return (
        (input_tokens / 1_000_000) * in_rate
        + (output_tokens / 1_000_000) * out_rate
        + (cache_read_tokens / 1_000_000) * cache_rate
    )


SCHEMA = """
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL,
    picture TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trips (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    home_origin TEXT NOT NULL DEFAULT '',
    budget_notes TEXT NOT NULL DEFAULT '',
    current_stage TEXT NOT NULL DEFAULT 'destinations',
    model TEXT NOT NULL DEFAULT '',
    effort TEXT NOT NULL DEFAULT 'high',
    created_by_email TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trip_members (
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    email TEXT NOT NULL,
    added_by_email TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (trip_id, email)
);

CREATE TABLE IF NOT EXISTS trip_legs (
    id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL,
    region TEXT NOT NULL DEFAULT '',
    country TEXT NOT NULL DEFAULT '',
    start_date TEXT NOT NULL DEFAULT '',
    end_date TEXT NOT NULL DEFAULT '',
    nights INTEGER NOT NULL DEFAULT 0,
    lat REAL,
    lng REAL,
    timezone TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    slug TEXT NOT NULL,
    stage TEXT NOT NULL,
    template_type TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    leg_id TEXT NOT NULL DEFAULT '',
    data_json TEXT NOT NULL DEFAULT '{}',
    version INTEGER NOT NULL DEFAULT 1,
    created_by_email TEXT NOT NULL DEFAULT '',
    created_by_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (trip_id, slug)
);

CREATE TABLE IF NOT EXISTS artifact_comments (
    id TEXT PRIMARY KEY,
    artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    option_id TEXT NOT NULL DEFAULT '',
    user_email TEXT NOT NULL,
    user_name TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS artifact_approvals (
    artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    option_id TEXT NOT NULL DEFAULT '',
    user_email TEXT NOT NULL,
    user_name TEXT NOT NULL DEFAULT '',
    vote TEXT NOT NULL DEFAULT 'yes',
    approved_at TEXT NOT NULL,
    PRIMARY KEY (artifact_id, option_id, user_email)
);

CREATE TABLE IF NOT EXISTS trip_decisions (
    id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    stage TEXT NOT NULL,
    leg_id TEXT NOT NULL DEFAULT '',
    artifact_id TEXT NOT NULL DEFAULT '',
    option_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    details_json TEXT NOT NULL DEFAULT '{}',
    booking_status TEXT NOT NULL DEFAULT 'decided',
    booking_url TEXT NOT NULL DEFAULT '',
    confirmation_code TEXT NOT NULL DEFAULT '',
    estimated_cost REAL,
    currency TEXT NOT NULL DEFAULT 'USD',
    attachment_filename TEXT NOT NULL DEFAULT '',
    locked_by_email TEXT NOT NULL DEFAULT '',
    locked_by_name TEXT NOT NULL DEFAULT '',
    locked_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS schedule_items (
    id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    leg_id TEXT NOT NULL DEFAULT '',
    day_date TEXT NOT NULL DEFAULT '',
    day_index INTEGER,
    time_slot TEXT NOT NULL DEFAULT 'anytime',
    start_time TEXT NOT NULL DEFAULT '',
    end_time TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'sight',
    location_name TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    local_address TEXT NOT NULL DEFAULT '',
    lat REAL,
    lng REAL,
    notes TEXT NOT NULL DEFAULT '',
    booking_status TEXT NOT NULL DEFAULT 'idea',
    booking_url TEXT NOT NULL DEFAULT '',
    confirmation_code TEXT NOT NULL DEFAULT '',
    estimated_cost REAL,
    currency TEXT NOT NULL DEFAULT 'USD',
    attachment_filename TEXT NOT NULL DEFAULT '',
    source_artifact_id TEXT NOT NULL DEFAULT '',
    source_option_id TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL DEFAULT 0,
    created_by_email TEXT NOT NULL DEFAULT '',
    created_by_name TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS schedule_item_comments (
    id TEXT PRIMARY KEY,
    item_id TEXT NOT NULL REFERENCES schedule_items(id) ON DELETE CASCADE,
    user_email TEXT NOT NULL,
    user_name TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS schedule_item_approvals (
    item_id TEXT NOT NULL REFERENCES schedule_items(id) ON DELETE CASCADE,
    user_email TEXT NOT NULL,
    user_name TEXT NOT NULL DEFAULT '',
    vote TEXT NOT NULL DEFAULT 'yes',
    approved_at TEXT NOT NULL,
    PRIMARY KEY (item_id, user_email)
);

CREATE TABLE IF NOT EXISTS turns (
    id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    user_email TEXT NOT NULL,
    user_name TEXT NOT NULL DEFAULT '',
    auth_mode TEXT NOT NULL DEFAULT 'api_key',
    stage_context TEXT NOT NULL DEFAULT 'destinations',
    user_prompt TEXT NOT NULL,
    attachments_json TEXT NOT NULL DEFAULT '[]',
    response_md TEXT NOT NULL DEFAULT '',
    steps_json TEXT NOT NULL DEFAULT '[]',
    proposals_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'RUNNING',
    error TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    effort TEXT NOT NULL DEFAULT '',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    thinking_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    duration_seconds REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS trip_agent_sessions (
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    agy_conversation_id TEXT NOT NULL DEFAULT '',
    last_synced_seq INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (trip_id, user_id)
);

CREATE TABLE IF NOT EXISTS uploads (
    id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    uploaded_by_email TEXT NOT NULL DEFAULT '',
    uploaded_by_name TEXT NOT NULL DEFAULT '',
    filename TEXT NOT NULL,
    original_name TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    offline_include INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pending_plan_updates (
    id TEXT PRIMARY KEY,
    trip_id TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    turn_id TEXT NOT NULL DEFAULT '',
    proposed_by_email TEXT NOT NULL,
    proposed_by_name TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    resolved_at TEXT NOT NULL DEFAULT '',
    resolved_by_email TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS api_usage (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workflow TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_trip_members_email ON trip_members(email);
CREATE INDEX IF NOT EXISTS idx_trip_legs_trip ON trip_legs(trip_id, position ASC);
CREATE INDEX IF NOT EXISTS idx_artifacts_trip ON artifacts(trip_id, stage, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_artifact_comments_art ON artifact_comments(artifact_id, created_at ASC);
CREATE INDEX IF NOT EXISTS idx_artifact_approvals_art ON artifact_approvals(artifact_id);
CREATE INDEX IF NOT EXISTS idx_decisions_trip ON trip_decisions(trip_id, stage, locked_at ASC);
CREATE INDEX IF NOT EXISTS idx_schedule_trip ON schedule_items(trip_id, day_date ASC, day_index ASC, position ASC);
CREATE INDEX IF NOT EXISTS idx_turns_trip ON turns(trip_id, seq ASC);
CREATE INDEX IF NOT EXISTS idx_turns_user_date ON turns(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_uploads_trip ON uploads(trip_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_pending_updates_trip ON pending_plan_updates(trip_id, status, created_at ASC);
CREATE INDEX IF NOT EXISTS idx_api_usage_user_date ON api_usage(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_api_usage_date ON api_usage(created_at);
"""

API_USAGE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS api_usage (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workflow TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_api_usage_user_date ON api_usage(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_api_usage_date ON api_usage(created_at);
"""


def _norm_email(email: str) -> str:
    return (email or "").strip().lower()


def _safe_float_or_none(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None
