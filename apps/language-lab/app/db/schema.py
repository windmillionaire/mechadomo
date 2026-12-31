"""SQLite schema, pricing constants, and small serialization helpers for Language Lab."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

# Rough Gemini API pricing (USD per 1M tokens) for admin usage estimates
MODEL_PRICING_USD_PER_M: dict[str, tuple[float, float]] = {
    "gemini-4-neon": (3.00, 15.00),
    "gemini-helium": (0.30, 1.50),
    "gemini-3.8-flash-tts": (0.50, 10.00),
    "gemini-3.8-flash-lite-tts": (0.25, 5.00),
}


def utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def current_month_prefix() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int, cached_tokens: int = 0) -> float:
    low = (model or "").lower()
    in_rate, out_rate = (3.0, 15.0)
    for prefix, rates in MODEL_PRICING_USD_PER_M.items():
        if low.startswith(prefix):
            in_rate, out_rate = rates
            break
    billable_in = max(0, int(input_tokens) - int(cached_tokens))
    cache_rate = in_rate * 0.1
    cost = (billable_in * in_rate + int(cached_tokens) * cache_rate + int(output_tokens) * out_rate) / 1_000_000.0
    return round(cost, 6)


def _new_id(prefix: str = "") -> str:
    tok = uuid.uuid4().hex[:12]
    return f"{prefix}_{tok}" if prefix else tok


def _json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return default


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    picture TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'member',
    active_profile_id TEXT NOT NULL DEFAULT '',
    accent_mode TEXT NOT NULL DEFAULT 'neon',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS language_profiles (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    preset_key TEXT NOT NULL DEFAULT 'custom',
    target_lang TEXT NOT NULL DEFAULT 'es',
    spoken_dialect TEXT NOT NULL DEFAULT 'es-MX',
    listening_dialect TEXT NOT NULL DEFAULT 'es-MX',
    secondary_lang TEXT NOT NULL DEFAULT '',
    cefr_level TEXT NOT NULL DEFAULT 'A2',
    goal_title TEXT NOT NULL DEFAULT '',
    goal_date TEXT NOT NULL DEFAULT '',
    interests_json TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    daily_new_limit INTEGER NOT NULL DEFAULT 12,
    placement_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cards (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL REFERENCES language_profiles(id) ON DELETE CASCADE,
    deck TEXT NOT NULL DEFAULT 'General',
    card_type TEXT NOT NULL DEFAULT 'recall',
    front TEXT NOT NULL,
    back TEXT NOT NULL,
    example TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    voice_dialect TEXT NOT NULL DEFAULT 'es-MX',
    source TEXT NOT NULL DEFAULT 'manual',
    video_id TEXT NOT NULL DEFAULT '',
    clip_start_sec INTEGER NOT NULL DEFAULT 0,
    clip_end_sec INTEGER NOT NULL DEFAULT 0,
    suspended INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cards_profile ON cards(user_id, profile_id, suspended);

CREATE TABLE IF NOT EXISTS card_reviews (
    card_id TEXT PRIMARY KEY REFERENCES cards(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL REFERENCES language_profiles(id) ON DELETE CASCADE,
    state TEXT NOT NULL DEFAULT 'new',
    stability REAL NOT NULL DEFAULT 0.0,
    difficulty REAL NOT NULL DEFAULT 0.0,
    reps INTEGER NOT NULL DEFAULT 0,
    lapses INTEGER NOT NULL DEFAULT 0,
    interval_days REAL NOT NULL DEFAULT 0.0,
    due_at TEXT NOT NULL,
    last_reviewed_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_card_reviews_due ON card_reviews(user_id, profile_id, due_at);

CREATE TABLE IF NOT EXISTS review_logs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL REFERENCES language_profiles(id) ON DELETE CASCADE,
    card_id TEXT NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    grade INTEGER NOT NULL,
    elapsed_ms INTEGER NOT NULL DEFAULT 0,
    speaking_attempt_id TEXT NOT NULL DEFAULT '',
    client_review_id TEXT NOT NULL DEFAULT '',
    prev_state_json TEXT NOT NULL DEFAULT '{}',
    reviewed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_review_logs_user ON review_logs(user_id, profile_id, reviewed_at);

CREATE TABLE IF NOT EXISTS videos (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL REFERENCES language_profiles(id) ON DELETE CASCADE,
    youtube_id TEXT NOT NULL,
    title TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT '',
    duration_sec INTEGER NOT NULL DEFAULT 0,
    thumbnail_url TEXT NOT NULL DEFAULT '',
    topic_tag TEXT NOT NULL DEFAULT '',
    dialect_tag TEXT NOT NULL DEFAULT '',
    cefr_estimate TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'queued',
    breakdown_json TEXT NOT NULL DEFAULT '{}',
    analyzed_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, profile_id, youtube_id)
);
CREATE INDEX IF NOT EXISTS idx_videos_profile ON videos(user_id, profile_id, status);

CREATE TABLE IF NOT EXISTS speak_drills (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL REFERENCES language_profiles(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'scenario',
    difficulty TEXT NOT NULL DEFAULT 'A2',
    prompt TEXT NOT NULL,
    target_phrase TEXT NOT NULL DEFAULT '',
    focus_sounds_json TEXT NOT NULL DEFAULT '[]',
    source TEXT NOT NULL DEFAULT 'starter',
    completed_count INTEGER NOT NULL DEFAULT 0,
    last_intelligibility TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_drills_profile ON speak_drills(user_id, profile_id);

CREATE TABLE IF NOT EXISTS speaking_attempts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL REFERENCES language_profiles(id) ON DELETE CASCADE,
    card_id TEXT NOT NULL DEFAULT '',
    video_id TEXT NOT NULL DEFAULT '',
    drill_id TEXT NOT NULL DEFAULT '',
    prompt_text TEXT NOT NULL DEFAULT '',
    target_text TEXT NOT NULL DEFAULT '',
    audio_filename TEXT NOT NULL DEFAULT '',
    audio_mime TEXT NOT NULL DEFAULT '',
    duration_sec REAL NOT NULL DEFAULT 0.0,
    blind_heard TEXT NOT NULL DEFAULT '',
    intelligibility TEXT NOT NULL DEFAULT 'understood_with_accent',
    headline TEXT NOT NULL DEFAULT '',
    fixes_json TEXT NOT NULL DEFAULT '[]',
    natural_alt TEXT NOT NULL DEFAULT '',
    trouble_tags_json TEXT NOT NULL DEFAULT '[]',
    ambiguous_spans_json TEXT NOT NULL DEFAULT '[]',
    first_listen_clarity TEXT NOT NULL DEFAULT '',
    model_used TEXT NOT NULL DEFAULT '',
    eval_mode TEXT NOT NULL DEFAULT 'neon',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_speaking_profile ON speaking_attempts(user_id, profile_id, created_at);

CREATE TABLE IF NOT EXISTS trouble_spots (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL REFERENCES language_profiles(id) ON DELETE CASCADE,
    tag TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'accent',
    label TEXT NOT NULL,
    hit_count INTEGER NOT NULL DEFAULT 1,
    recent_example TEXT NOT NULL DEFAULT '',
    last_tip TEXT NOT NULL DEFAULT '',
    resolved INTEGER NOT NULL DEFAULT 0,
    last_seen_at TEXT NOT NULL,
    UNIQUE(user_id, profile_id, tag)
);

CREATE TABLE IF NOT EXISTS advisor_threads (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    profile_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT 'Language Tutor',
    conversation_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS advisor_messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES advisor_threads(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    proposals_json TEXT NOT NULL DEFAULT '[]',
    steps_json TEXT NOT NULL DEFAULT '[]',
    model TEXT NOT NULL DEFAULT '',
    duration_seconds REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS usage_logs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workflow TEXT NOT NULL,
    model TEXT NOT NULL,
    auth_mode TEXT NOT NULL DEFAULT 'api_key',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    estimated_usd REAL NOT NULL DEFAULT 0.0,
    month_key TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_month ON usage_logs(month_key, user_id);
"""
