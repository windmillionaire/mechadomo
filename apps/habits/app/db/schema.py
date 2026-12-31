from __future__ import annotations

import json
import re
import secrets
from datetime import UTC, datetime
from typing import Any

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    picture TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'member',
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_profile (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    timezone TEXT NOT NULL DEFAULT '',
    med_name TEXT NOT NULL DEFAULT '',
    med_typical_dose TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    facet_config_json TEXT NOT NULL DEFAULT '',
    facet_history_json TEXT NOT NULL DEFAULT '[]',
    goal_preset TEXT NOT NULL DEFAULT 'focus',
    goal_statement TEXT NOT NULL DEFAULT '',
    metrics_config_json TEXT NOT NULL DEFAULT '',
    health_fields_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_logs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    local_date TEXT NOT NULL,
    focus INTEGER,
    mood INTEGER,
    energy INTEGER,
    med_status TEXT NOT NULL DEFAULT '',
    med_time_slot TEXT NOT NULL DEFAULT '',
    med_feel_tags_json TEXT NOT NULL DEFAULT '[]',
    context_tags_json TEXT NOT NULL DEFAULT '[]',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, local_date)
);
CREATE INDEX IF NOT EXISTS idx_daily_logs_user_date ON daily_logs(user_id, local_date DESC);

CREATE TABLE IF NOT EXISTS moment_pulses (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    local_date TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    time_label TEXT NOT NULL DEFAULT '',
    tz TEXT NOT NULL DEFAULT '',
    focus INTEGER,
    mood INTEGER,
    energy INTEGER,
    med_event TEXT NOT NULL DEFAULT '',
    med_id TEXT NOT NULL DEFAULT '',
    med_name TEXT NOT NULL DEFAULT '',
    med_events_json TEXT NOT NULL DEFAULT '[]',
    tags_json TEXT NOT NULL DEFAULT '[]',
    activity TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    client_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pulses_user_date ON moment_pulses(user_id, local_date DESC, occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_pulses_user_client ON moment_pulses(user_id, client_id);

CREATE TABLE IF NOT EXISTS experiments (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    catalog_key TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    rule_text TEXT NOT NULL,
    why_it_helps TEXT NOT NULL DEFAULT '',
    goal TEXT NOT NULL DEFAULT 'custom',
    lift TEXT NOT NULL DEFAULT 'micro',
    kind TEXT NOT NULL DEFAULT 'lever',
    cadence TEXT NOT NULL DEFAULT 'daily',
    variable_config_json TEXT NOT NULL DEFAULT '{}',
    outcome_config_json TEXT NOT NULL DEFAULT '{}',
    target_metric TEXT NOT NULL DEFAULT '',
    track_time INTEGER NOT NULL DEFAULT 0,
    waiting_on_experiment_id TEXT NOT NULL DEFAULT '',
    parent_experiment_id TEXT NOT NULL DEFAULT '',
    evidence_summary TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    start_date TEXT NOT NULL,
    target_days INTEGER NOT NULL DEFAULT 7,
    verdict_helped TEXT NOT NULL DEFAULT '',
    verdict_effort TEXT NOT NULL DEFAULT '',
    verdict_note TEXT NOT NULL DEFAULT '',
    rotated_count INTEGER NOT NULL DEFAULT 0,
    rotate_after_date TEXT NOT NULL DEFAULT '',
    graduated_at TEXT NOT NULL DEFAULT '',
    shelved_at TEXT NOT NULL DEFAULT '',
    archived_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_experiments_user_status ON experiments(user_id, status, updated_at DESC);

CREATE TABLE IF NOT EXISTS experiment_checkins (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
    local_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'done',
    helpful TEXT NOT NULL DEFAULT '',
    logged_time TEXT NOT NULL DEFAULT '',
    variable_num REAL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(experiment_id, local_date)
);
CREATE INDEX IF NOT EXISTS idx_exp_checkins_user_date ON experiment_checkins(user_id, local_date DESC);

CREATE TABLE IF NOT EXISTS experiment_sessions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE CASCADE,
    local_date TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    time_label TEXT NOT NULL DEFAULT '',
    exposure TEXT NOT NULL DEFAULT 'with',
    variable_num REAL,
    outcome_num REAL NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_exp_sessions_exp_date
    ON experiment_sessions(user_id, experiment_id, local_date DESC, occurred_at DESC);

CREATE TABLE IF NOT EXISTS health_daily_cache (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    local_date TEXT NOT NULL,
    data_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, local_date)
);
CREATE INDEX IF NOT EXISTS idx_health_daily_cache_user_date
    ON health_daily_cache(user_id, local_date DESC);

CREATE TABLE IF NOT EXISTS coach_threads (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    conversation_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_coach_threads_user ON coach_threads(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS coach_messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES coach_threads(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    steps_json TEXT NOT NULL DEFAULT '[]',
    model TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_coach_messages_thread ON coach_messages(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS coach_proposals (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES coach_threads(id) ON DELETE CASCADE,
    message_id TEXT NOT NULL REFERENCES coach_messages(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    action_type TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    applied_result_json TEXT NOT NULL DEFAULT '{}',
    undo_payload_json TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
    applied_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_coach_proposals_thread ON coach_proposals(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS usage_events (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workflow TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    auth_mode TEXT NOT NULL DEFAULT 'api_key',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    est_usd REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_user_created ON usage_events(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS user_tags (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    slug TEXT NOT NULL,
    label TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'context',
    source TEXT NOT NULL DEFAULT 'user',
    active INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 100,
    created_at TEXT NOT NULL,
    UNIQUE(user_id, slug)
);
CREATE INDEX IF NOT EXISTS idx_user_tags_user ON user_tags(user_id, active, sort_order ASC);

CREATE TABLE IF NOT EXISTS medications (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    dose TEXT NOT NULL DEFAULT '',
    med_type TEXT NOT NULL DEFAULT 'stimulant',
    active INTEGER NOT NULL DEFAULT 1,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_medications_user ON medications(user_id, active DESC, created_at ASC);

CREATE TABLE IF NOT EXISTS medication_changes (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    med_id TEXT NOT NULL DEFAULT '',
    med_name TEXT NOT NULL,
    change_type TEXT NOT NULL DEFAULT 'dose_changed',
    prev_dose TEXT NOT NULL DEFAULT '',
    next_dose TEXT NOT NULL DEFAULT '',
    effective_date TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_med_changes_user_date
    ON medication_changes(user_id, effective_date DESC, created_at DESC);

CREATE TABLE IF NOT EXISTS catalog_ideas (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    title TEXT NOT NULL,
    rule_text TEXT NOT NULL,
    why_it_helps TEXT NOT NULL DEFAULT '',
    goal TEXT NOT NULL DEFAULT 'custom',
    effort TEXT NOT NULL DEFAULT 'low',
    kind TEXT NOT NULL DEFAULT 'lever',
    cadence TEXT NOT NULL DEFAULT 'daily',
    target_metric TEXT NOT NULL DEFAULT '',
    track_time INTEGER NOT NULL DEFAULT 0,
    target_days INTEGER NOT NULL DEFAULT 7,
    source TEXT NOT NULL DEFAULT 'user',
    archived INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE(user_id, key)
);
CREATE INDEX IF NOT EXISTS idx_catalog_ideas_user ON catalog_ideas(user_id, archived, created_at DESC);

CREATE TABLE IF NOT EXISTS dismissed_tag_suggestions (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    slug TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, slug)
);

CREATE TABLE IF NOT EXISTS capture_stamps (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    focus INTEGER,
    mood INTEGER,
    energy INTEGER,
    med_event TEXT NOT NULL DEFAULT '',
    med_id TEXT NOT NULL DEFAULT '',
    med_name TEXT NOT NULL DEFAULT '',
    med_events_json TEXT NOT NULL DEFAULT '[]',
    tags_json TEXT NOT NULL DEFAULT '[]',
    note TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 100,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_capture_stamps_user
    ON capture_stamps(user_id, sort_order ASC, created_at ASC);

CREATE TABLE IF NOT EXISTS reminders (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    target_type TEXT NOT NULL DEFAULT 'custom',
    target_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    time_hhmm TEXT NOT NULL,
    days_of_week_json TEXT NOT NULL DEFAULT '[]',
    enabled INTEGER NOT NULL DEFAULT 1,
    skip_if_done INTEGER NOT NULL DEFAULT 1,
    url TEXT NOT NULL DEFAULT '/#tab=habits',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reminders_user
    ON reminders(user_id, enabled DESC, time_hhmm ASC, created_at ASC);

CREATE TABLE IF NOT EXISTS metric_values (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    local_date TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    metric_key TEXT NOT NULL,
    value_num REAL NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_metric_values_user_date
    ON metric_values(user_id, local_date DESC, metric_key);
CREATE UNIQUE INDEX IF NOT EXISTS idx_metric_values_health_unique
    ON metric_values(user_id, local_date, metric_key, source)
    WHERE source = 'health';
"""

DEFAULT_USER_TAGS: list[tuple[str, str, str]] = [
    ("bad_sleep", "Rough sleep", "context"),
    ("good_sleep", "Good sleep", "context"),
    ("ate_protein", "Ate protein", "context"),
    ("skipped_meal", "Skipped meal", "context"),
    ("caffeine", "Caffeine", "context"),
    ("got_outside", "Outside", "context"),
    ("moved", "Moved", "context"),
    ("phone_spiral", "Screen spiral", "context"),
    ("in_flow", "In flow", "context"),
    ("stuck", "Stuck", "context"),
    ("smooth", "Smooth", "feel"),
    ("flat", "Flat", "feel"),
    ("wired", "Wired", "feel"),
    ("anxious", "Anxious", "feel"),
    ("no_appetite", "No appetite", "feel"),
    ("headache", "Headache", "feel"),
]

FACET_SLOTS: tuple[str, ...] = ("focus", "mood", "energy")

DEFAULT_FACETS: dict[str, dict[str, Any]] = {
    "focus": {
        "label": "Focus",
        "options": {"1": "Low", "2": "Okay", "3": "High"},
        "enabled": True,
        "effective_from": "",
    },
    "mood": {
        "label": "Mood",
        "options": {"1": "Low", "2": "Flat", "3": "Good"},
        "enabled": True,
        "effective_from": "",
    },
    "energy": {
        "label": "Energy",
        "options": {"1": "Low", "2": "Steady", "3": "Wired"},
        "enabled": True,
        "effective_from": "",
    },
}

VALID_MED_TYPES = {
    "stimulant",
    "non_stimulant",
    "antidepressant",
    "mood",
    "mood_anxiety",
    "anxiety_sleep",
    "sleep",
    "supplement",
    "other",
}
MED_TYPE_LABELS: dict[str, str] = {
    "stimulant": "Stimulant",
    "non_stimulant": "Non-stimulant",
    "antidepressant": "Antidepressant",
    "mood": "Antidepressant",
    "mood_anxiety": "Anxiety / Sleep",
    "anxiety_sleep": "Anxiety / Sleep",
    "sleep": "Sleep",
    "supplement": "Supplement",
    "other": "Other",
}
VALID_TAG_CATEGORIES = {"feel", "context"}
_SLUG_RE = re.compile(r"[^a-z0-9]+")

VALID_SCALES = {1, 2, 3}
VALID_MED_STATUS = {"", "none", "taken", "half"}
VALID_MED_SLOTS = {"", "morning", "midday", "afternoon"}
VALID_MED_EVENTS = {"", "no_med", "took_med", "kicking_in", "peaking", "wearing_off", "crash"}
VALID_MED_CHANGE_TYPES = {"started", "dose_changed", "paused", "resumed"}
VALID_GOALS = {"start", "focus", "mood", "meds", "sleep", "custom"}
VALID_LIFTS = {"low", "medium", "high", "micro", "light"}
VALID_EXP_STATUS = {"active", "queued", "playbook", "shelved", "archived"}
VALID_EXP_KINDS = {"tactic", "lever"}
VALID_CADENCES = {"daily", "session"}
VALID_SESSION_EXPOSURES = {"with", "without"}
VALID_CHECKIN_STATUS = {"done", "partial", "skipped"}
VALID_HELPFUL_RATINGS = {"", "helped", "meh", "not_really"}
VALID_HELPED = {"", "helped", "meh", "worse"}
VALID_EFFORT = {"", "easy", "medium", "too_hard"}
VALID_REMINDER_TARGET_TYPES = {"habit", "experiment", "medication", "checkin", "custom"}


def default_facet_config() -> dict[str, Any]:
    return {
        "facets": {
            slot: {
                "label": spec["label"],
                "options": dict(spec["options"]),
                "enabled": bool(spec["enabled"]),
                "effective_from": "",
            }
            for slot, spec in DEFAULT_FACETS.items()
        },
        "show_meds": None,
        "history": [],
    }


def _normalize_options(raw_opts: Any, fallback: dict[str, str]) -> dict[str, str]:
    out = dict(fallback)
    if isinstance(raw_opts, list) and len(raw_opts) == 3:
        for idx, k in enumerate(("1", "2", "3")):
            val = str(raw_opts[idx] or "").strip()[:20]
            if val:
                out[k] = val
    elif isinstance(raw_opts, dict):
        for k in ("1", "2", "3"):
            raw_v = raw_opts.get(k)
            if raw_v is None:
                raw_v = raw_opts.get(int(k))
            if raw_v is not None:
                val = str(raw_v or "").strip()[:20]
                if val:
                    out[k] = val
    return out


def _normalize_facet_config(raw_cfg: Any, raw_history: Any = None) -> dict[str, Any]:
    base = default_facet_config()
    if isinstance(raw_cfg, dict):
        raw_facets = raw_cfg.get("facets") if isinstance(raw_cfg.get("facets"), dict) else raw_cfg
        for slot in FACET_SLOTS:
            item = raw_facets.get(slot) if isinstance(raw_facets, dict) else None
            if not isinstance(item, dict):
                continue
            cur = base["facets"][slot]
            lbl = str(item.get("label") or "").strip()[:24]
            if lbl:
                cur["label"] = lbl
            if "options" in item:
                cur["options"] = _normalize_options(item.get("options"), cur["options"])
            if "enabled" in item:
                cur["enabled"] = bool(item.get("enabled"))
            if "effective_from" in item:
                cur["effective_from"] = str(item.get("effective_from") or "").strip()[:40]
        if "show_meds" in raw_cfg:
            sm = raw_cfg.get("show_meds")
            base["show_meds"] = None if sm is None else bool(sm)
    if isinstance(raw_history, list):
        base["history"] = [h for h in raw_history if isinstance(h, dict)][-50:]
    return base


def _clean_value_map(raw_map: Any) -> dict[int, int] | None:
    if not isinstance(raw_map, dict):
        return None
    out: dict[int, int] = {1: 1, 2: 2, 3: 3}
    changed = False
    for k in (1, 2, 3):
        raw_v = raw_map.get(str(k))
        if raw_v is None:
            raw_v = raw_map.get(k)
        if raw_v is None:
            continue
        try:
            iv = int(raw_v)
        except (TypeError, ValueError):
            continue
        if iv in VALID_SCALES:
            if iv != k:
                changed = True
            out[k] = iv
    return out if changed else None


def slugify_tag(raw: str) -> str:
    return _SLUG_RE.sub("_", str(raw or "").strip().lower()).strip("_")[:40]


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(7)}"


def _loads_json(raw: str | None, fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return fallback


def _clean_scale(val: Any) -> int | None:
    if val is None or val == "":
        return None
    try:
        iv = int(val)
    except (TypeError, ValueError):
        return None
    return iv if iv in VALID_SCALES else None


def _clean_tags(raw: Any, *, max_items: int = 16) -> list[str]:
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        s = str(item or "").strip().lower()[:40]
        if s and s not in seen:
            seen.add(s)
            out.append(s)
            if len(out) >= max_items:
                break
    return out
