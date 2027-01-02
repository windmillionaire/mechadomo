"""Schema, row deserializers, shared constants, and base SQLite class for Health Tracker."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import UTC, datetime
from typing import Any

from toolbox_core.sqlite import SQLiteDatabase


def utc_now() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex[:14]
    return f"{prefix}_{raw}" if prefix else raw


def _json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        val = json.loads(raw)
        return val if isinstance(val, type(default)) else default
    except (ValueError, TypeError):
        return default


def _json_dumps(val: Any) -> str:
    return json.dumps(val, ensure_ascii=False, separators=(",", ":"))


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL DEFAULT '',
    picture TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'member',
    created_at TEXT NOT NULL,
    last_login_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS omni_receipts (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    client_id TEXT NOT NULL,
    result_json TEXT NOT NULL,
    PRIMARY KEY (user_id, client_id)
);

CREATE TABLE IF NOT EXISTS sample_profile_changes (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    changes_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_profile (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    age INTEGER,
    sex TEXT NOT NULL DEFAULT '',
    height_in REAL,
    units TEXT NOT NULL DEFAULT 'us',
    timezone TEXT NOT NULL DEFAULT '',
    target_weight_lb REAL,
    target_bp_sys INTEGER DEFAULT 120,
    target_bp_dia INTEGER DEFAULT 80,
    target_sleep_hours REAL DEFAULT 7.5,
    goals_text TEXT NOT NULL DEFAULT '',
    health_notes TEXT NOT NULL DEFAULT '',
    doctor_questions_json TEXT NOT NULL DEFAULT '[]',
    nudge_notes_json TEXT NOT NULL DEFAULT '[]',
    sample_seeded INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS health_entries (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    entry_type TEXT NOT NULL,
    local_date TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    title TEXT NOT NULL,
    raw_input TEXT NOT NULL DEFAULT '',
    meal_slot TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    metrics_json TEXT NOT NULL DEFAULT '{}',
    confidence TEXT NOT NULL DEFAULT 'high',
    needs_review INTEGER NOT NULL DEFAULT 0,
    source TEXT NOT NULL DEFAULT 'manual',
    parse_status TEXT NOT NULL DEFAULT 'ready',
    batch_id TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_entries_user_date ON health_entries(user_id, local_date DESC, occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_entries_user_type ON health_entries(user_id, entry_type, local_date DESC);

CREATE TABLE IF NOT EXISTS vitals (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    vital_type TEXT NOT NULL,
    local_date TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    time_of_day TEXT NOT NULL DEFAULT '',
    weight_lb REAL,
    body_fat_pct REAL,
    systolic INTEGER,
    diastolic INTEGER,
    pulse INTEGER,
    sleep_hours REAL,
    sleep_quality INTEGER,
    bedtime TEXT NOT NULL DEFAULT '',
    wake_time TEXT NOT NULL DEFAULT '',
    awakenings INTEGER,
    hrv_ms REAL,
    resting_hr INTEGER,
    energy INTEGER,
    mood INTEGER,
    stress INTEGER,
    source TEXT NOT NULL DEFAULT 'manual',
    needs_review INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_vitals_user_date ON vitals(user_id, local_date DESC, recorded_at DESC);
CREATE INDEX IF NOT EXISTS idx_vitals_user_type ON vitals(user_id, vital_type, local_date DESC);

CREATE TABLE IF NOT EXISTS med_regimen (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'medication',
    dose TEXT NOT NULL DEFAULT '',
    schedule_slot TEXT NOT NULL DEFAULT 'morning',
    schedule_day TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    started_on TEXT NOT NULL DEFAULT '',
    ended_on TEXT NOT NULL DEFAULT '',
    intended_effect TEXT NOT NULL DEFAULT '',
    change_note TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_med_regimen_user ON med_regimen(user_id, active DESC, schedule_slot, name);

CREATE TABLE IF NOT EXISTS med_dose_history (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    regimen_id TEXT NOT NULL REFERENCES med_regimen(id) ON DELETE CASCADE,
    dose TEXT NOT NULL DEFAULT '',
    effective_on TEXT NOT NULL,
    change_reason TEXT NOT NULL DEFAULT '',
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_med_dose_history_regimen ON med_dose_history(user_id, regimen_id, effective_on ASC, created_at ASC);

CREATE TABLE IF NOT EXISTS med_events (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    regimen_id TEXT REFERENCES med_regimen(id) ON DELETE SET NULL,
    med_name TEXT NOT NULL,
    dose TEXT NOT NULL DEFAULT '',
    schedule_slot TEXT NOT NULL DEFAULT 'prn',
    local_date TEXT NOT NULL,
    taken_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'taken',
    notes TEXT NOT NULL DEFAULT '',
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_med_events_user_date ON med_events(user_id, local_date DESC, taken_at DESC);

CREATE TABLE IF NOT EXISTS lab_results (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    test_date TEXT NOT NULL,
    panel_name TEXT NOT NULL DEFAULT 'General',
    biomarker TEXT NOT NULL,
    value_num REAL,
    value_text TEXT NOT NULL DEFAULT '',
    unit TEXT NOT NULL DEFAULT '',
    ref_low REAL,
    ref_high REAL,
    flag TEXT NOT NULL DEFAULT 'normal',
    attachment_name TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_labs_user_date ON lab_results(user_id, test_date DESC, biomarker);

CREATE TABLE IF NOT EXISTS interventions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    rule_text TEXT NOT NULL,
    hypothesis TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'testing',
    target_metric TEXT NOT NULL DEFAULT 'sleep_hours',
    target_direction TEXT NOT NULL DEFAULT 'higher',
    auto_detect_rule TEXT NOT NULL DEFAULT '',
    outcome_lag_days INTEGER NOT NULL DEFAULT 0,
    start_date TEXT NOT NULL,
    planned_end_date TEXT NOT NULL DEFAULT '',
    graduated_at TEXT NOT NULL DEFAULT '',
    archived_at TEXT NOT NULL DEFAULT '',
    baseline_days INTEGER NOT NULL DEFAULT 14,
    proven_effect_summary TEXT NOT NULL DEFAULT '',
    outcome_notes TEXT NOT NULL DEFAULT '',
    regimen_id TEXT REFERENCES med_regimen(id) ON DELETE SET NULL,
    target_biomarker TEXT NOT NULL DEFAULT '',
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_interventions_user_status ON interventions(user_id, status, updated_at DESC);

CREATE TABLE IF NOT EXISTS protocols (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    when_to_use TEXT NOT NULL DEFAULT '',
    body_md TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    source TEXT NOT NULL DEFAULT 'manual',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_protocols_user ON protocols(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS intervention_checkins (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    intervention_id TEXT NOT NULL REFERENCES interventions(id) ON DELETE CASCADE,
    local_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'done',
    source TEXT NOT NULL DEFAULT 'manual',
    notes TEXT NOT NULL DEFAULT '',
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE(intervention_id, local_date)
);
CREATE INDEX IF NOT EXISTS idx_int_checkins_user_date ON intervention_checkins(user_id, local_date DESC);

CREATE TABLE IF NOT EXISTS advisor_threads (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL DEFAULT 'Health Advisor',
    kind TEXT NOT NULL DEFAULT 'general',
    checkin_date TEXT NOT NULL DEFAULT '',
    checkin_completed_at TEXT NOT NULL DEFAULT '',
    conversation_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_threads_user ON advisor_threads(user_id, updated_at DESC);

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
CREATE INDEX IF NOT EXISTS idx_messages_thread ON advisor_messages(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS advisor_proposals (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES advisor_threads(id) ON DELETE CASCADE,
    message_id TEXT NOT NULL DEFAULT '',
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    action TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    undo_payload_json TEXT NOT NULL DEFAULT '',
    meta_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    applied_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_proposals_user ON advisor_proposals(user_id, thread_id, created_at DESC);

CREATE TABLE IF NOT EXISTS weekly_reviews (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    week_end_date TEXT NOT NULL,
    content TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reviews_user ON weekly_reviews(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS usage_events (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workflow TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    auth_mode TEXT NOT NULL DEFAULT 'subscription',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cached_tokens INTEGER NOT NULL DEFAULT 0,
    est_usd REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_user_created ON usage_events(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS push_preferences (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    enabled INTEGER NOT NULL DEFAULT 1,
    evening_enabled INTEGER NOT NULL DEFAULT 1,
    evening_time TEXT NOT NULL DEFAULT '20:30',
    morning_enabled INTEGER NOT NULL DEFAULT 0,
    morning_time TEXT NOT NULL DEFAULT '08:30',
    skip_if_done INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS push_subscriptions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    sub_id TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    p256dh TEXT NOT NULL,
    auth TEXT NOT NULL,
    device_label TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, endpoint)
);
CREATE INDEX IF NOT EXISTS idx_push_subs_user ON push_subscriptions(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS custom_trackers (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    label TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    input_type TEXT NOT NULL DEFAULT 'scale',
    scale_min INTEGER NOT NULL DEFAULT 1,
    scale_max INTEGER NOT NULL DEFAULT 5,
    scale_labels_json TEXT NOT NULL DEFAULT '{}',
    unit TEXT NOT NULL DEFAULT '',
    cadence TEXT NOT NULL DEFAULT 'daily',
    aggregation TEXT NOT NULL DEFAULT 'avg',
    good_dir TEXT NOT NULL DEFAULT 'higher',
    prompt_in_checkin INTEGER NOT NULL DEFAULT 1,
    active INTEGER NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 100,
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(user_id, key)
);
CREATE INDEX IF NOT EXISTS idx_custom_trackers_user
    ON custom_trackers(user_id, active DESC, sort_order ASC, created_at ASC);

CREATE TABLE IF NOT EXISTS custom_tracker_logs (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    tracker_id TEXT NOT NULL REFERENCES custom_trackers(id) ON DELETE CASCADE,
    local_date TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    value_num REAL NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual',
    is_sample INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tracker_logs_user_date
    ON custom_tracker_logs(user_id, local_date DESC, occurred_at DESC);
CREATE INDEX IF NOT EXISTS idx_tracker_logs_tracker_date
    ON custom_tracker_logs(user_id, tracker_id, local_date DESC, occurred_at DESC);

CREATE TABLE IF NOT EXISTS daily_checkins (
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    local_date TEXT NOT NULL,
    completed_at TEXT NOT NULL DEFAULT '',
    skipped_keys_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, local_date)
);
"""


def _row_to_entry(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["tags"] = _json_loads(d.pop("tags_json", "[]"), [])
    d["metrics"] = _json_loads(d.pop("metrics_json", "{}"), {})
    d["needs_review"] = bool(d.get("needs_review"))
    d["is_sample"] = bool(d.get("is_sample"))
    return d


def _row_to_vital(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["needs_review"] = bool(d.get("needs_review"))
    d["is_sample"] = bool(d.get("is_sample"))
    return d


_SAMPLE_TABLES = (
    "custom_tracker_logs",
    "custom_trackers",
    "med_events",
    "med_dose_history",
    "intervention_checkins",
    "health_entries",
    "vitals",
    "med_regimen",
    "lab_results",
    "interventions",
    "weekly_reviews",
)

_SAMPLE_GOALS_TEXT = (
    "Drop ~8 lbs steadily without strict calorie counting, keep BP under 125/80, and average 7.5h sleep."
)
_SAMPLE_HEALTH_NOTES = (
    "Tend to wake up at 3 AM when having late caffeine or heavy/salty dinners. "
    "Evening walks reliably help me wind down."
)
_SAMPLE_DOCTOR_QUESTIONS = [
    "LDL-C was 128 mg/dL in October — worth rechecking ApoB in 6 months?",
    "Morning BP averages ~124/79 since adding daily walks; keep current Amlodipine 5 mg?",
]


def _row_to_profile(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["doctor_questions"] = _json_loads(d.pop("doctor_questions_json", "[]"), [])
    d["nudge_notes"] = _json_loads(d.pop("nudge_notes_json", "[]"), [])
    d["sample_seeded"] = bool(d.get("sample_seeded"))
    return d


def _row_to_proposal(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["payload"] = _json_loads(d.pop("payload_json", "{}"), {})
    raw_undo = d.pop("undo_payload_json", "")
    if raw_undo:
        try:
            parsed_undo = json.loads(raw_undo)
        except (ValueError, TypeError):
            parsed_undo = None
        d["undo_payload"] = parsed_undo if isinstance(parsed_undo, dict) else None
    else:
        d["undo_payload"] = None
    raw_meta = d.pop("meta_json", "{}")
    parsed_meta = _json_loads(raw_meta, {})
    d["meta"] = parsed_meta if isinstance(parsed_meta, dict) else {}
    d["meta"].setdefault("v", 1)
    return d


def _row_to_protocol(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["tags"] = _json_loads(d.pop("tags_json", "[]"), [])
    return d


VALID_INTERVENTION_STATUSES = frozenset({"playbook", "testing", "idea", "paused", "archived"})
VALID_TRACKER_INPUT_TYPES = frozenset({"scale", "number", "boolean"})
VALID_TRACKER_CADENCES = frozenset({"multi_daily", "daily", "as_needed"})
VALID_TRACKER_AGGREGATIONS = frozenset({"avg", "sum", "max", "latest", "any"})
VALID_TRACKER_GOOD_DIRS = frozenset({"higher", "lower", "neutral"})

DEFAULT_SCALE_LABELS_3: dict[str, str] = {"1": "Low", "2": "Steady", "3": "High"}
DEFAULT_SCALE_LABELS_5: dict[str, str] = {
    "1": "Very low",
    "2": "Low",
    "3": "Steady",
    "4": "Good",
    "5": "High",
}
_TRACKER_KEY_RE = re.compile(r"[^a-z0-9]+")


def slugify_tracker_key(raw: str) -> str:
    return _TRACKER_KEY_RE.sub("_", str(raw or "").strip().lower()).strip("_")[:36]


def normalize_scale_labels(raw: Any, scale_min: int = 1, scale_max: int = 5) -> dict[str, str]:
    defaults = DEFAULT_SCALE_LABELS_3 if scale_max <= 3 else DEFAULT_SCALE_LABELS_5
    out: dict[str, str] = {}
    src_map: dict[str, Any] = {}
    if isinstance(raw, list):
        for idx, item in enumerate(raw):
            src_map[str(scale_min + idx)] = item
    elif isinstance(raw, dict):
        for k, v in raw.items():
            src_map[str(k).strip()] = v
    for step in range(scale_min, scale_max + 1):
        ks = str(step)
        val = str(src_map.get(ks) or "").strip()[:24]
        out[ks] = val or defaults.get(ks, ks)
    return out


def _row_to_tracker(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    scale_min = int(d.get("scale_min") or 1)
    scale_max = int(d.get("scale_max") or 5)
    raw_labels = _json_loads(d.pop("scale_labels_json", "{}"), {})
    d["scale_min"] = scale_min
    d["scale_max"] = scale_max
    d["scale_labels"] = (
        normalize_scale_labels(raw_labels, scale_min, scale_max)
        if d.get("input_type") == "scale"
        else {}
    )
    d["prompt_in_checkin"] = bool(d.get("prompt_in_checkin", 1))
    d["active"] = bool(d.get("active", 1))
    d["is_sample"] = bool(d.get("is_sample"))
    return d


def _row_to_tracker_log(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["value_num"] = float(d["value_num"])
    d["is_sample"] = bool(d.get("is_sample"))
    return d


def _row_to_daily_checkin(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    raw_skips = _json_loads(d.pop("skipped_keys_json", "[]"), [])
    d["skipped_keys"] = [str(k).strip() for k in raw_skips if str(k).strip()]
    return d
_SLEEP_LAG_RULES = frozenset(
    {
        "no_alcohol",
        "no_caffeine_after_13",
        "no_caffeine_after_14",
        "dinner_before_1930",
        "walk_30m",
        "activity_30m",
    }
)
_BP_LAG_RULES = frozenset({"sodium_under_2300", "walk_30m", "activity_30m", "no_alcohol"})
_SLEEP_LAG_TEXT_RE = re.compile(
    r"\b(night|evening|bed|bedtime|pre[- ]?bed|alcohol|caffeine|coffee|dinner|wind[- ]?down|brain\s*dump)\b",
    re.IGNORECASE,
)


def infer_outcome_lag_days(
    *,
    target_metric: str,
    auto_detect_rule: str = "",
    title: str = "",
    rule_text: str = "",
    hypothesis: str = "",
) -> int:
    metric = str(target_metric or "").strip().lower()
    rule = str(auto_detect_rule or "").strip().lower()
    if metric in {"sleep_hours", "sleep_quality", "awakenings", "hrv_ms", "resting_hr"}:
        if rule in _SLEEP_LAG_RULES:
            return 1
        combined = f"{title} {rule_text} {hypothesis}"
        if _SLEEP_LAG_TEXT_RE.search(combined):
            return 1
    if metric in {"bp_systolic", "bp_diastolic"} and rule in _BP_LAG_RULES:
        return 1
    return 0


def _clean_tags(raw_tags: Any) -> list[str]:
    if isinstance(raw_tags, str):
        items = raw_tags.split(",")
    elif isinstance(raw_tags, list):
        items = raw_tags
    else:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        t = str(item or "").strip().lower().replace(" ", "_")[:36]
        if not t or t in seen:
            continue
        seen.add(t)
        out.append(t)
        if len(out) >= 12:
            break
    return out


class BaseDatabase(SQLiteDatabase):
    connect = SQLiteDatabase._connect
