from __future__ import annotations

import json
import re
import secrets
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from toolbox_core.proposals import ProposalError, normalize_proposal
from toolbox_core.sqlite import SQLiteDatabase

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


class ScheduleDB(SQLiteDatabase):
    def __init__(self, db_path: Path) -> None:
        super().__init__(db_path)
        self._init_schema()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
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
            )
            prop_cols = {row["name"] for row in conn.execute("PRAGMA table_info(advisor_proposals)").fetchall()}
            if "envelope_json" not in prop_cols:
                conn.execute("ALTER TABLE advisor_proposals ADD COLUMN envelope_json TEXT NOT NULL DEFAULT '{}'")

    # ── Users & Profiles ─────────────────────────────────────────────────────

    def upsert_user(self, email: str, name: str, picture: str, role: str) -> dict[str, Any]:
        clean_email = email.strip().lower()
        now = utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute("SELECT * FROM users WHERE email = ?", (clean_email,)).fetchone()
            if existing:
                uid = existing["id"]
                conn.execute(
                    "UPDATE users SET name = ?, picture = ?, role = ?, last_seen_at = ? WHERE id = ?",
                    (name or existing["name"], picture or existing["picture"], role, now, uid),
                )
            else:
                uid = new_id("usr")
                conn.execute(
                    """
                    INSERT INTO users (id, email, name, picture, role, created_at, last_seen_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (uid, clean_email, name or "", picture or "", role, now, now),
                )
            self._ensure_profile_and_presets(conn, uid, now)
            row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        return dict(row) if row else {}

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def _ensure_profile_and_presets(self, conn: sqlite3.Connection, user_id: str, now: str) -> None:
        existing_presets = conn.execute(
            "SELECT id FROM routine_presets WHERE user_id = ? ORDER BY created_at ASC",
            (user_id,),
        ).fetchall()
        default_preset_id = existing_presets[0]["id"] if existing_presets else ""
        if not existing_presets:
            for item in STARTER_PRESETS:
                pid = new_id("pre")
                conn.execute(
                    """
                    INSERT INTO routine_presets (
                        id, user_id, name, kind, weekday_mins_json, anchors_json,
                        buffer_pct, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        user_id,
                        item["name"],
                        item["kind"],
                        json.dumps(item["weekday_mins"]),
                        json.dumps(item["anchors"]),
                        int(item["buffer_pct"]),
                        now,
                        now,
                    ),
                )
                if item.get("is_default") and not default_preset_id:
                    default_preset_id = pid

        prof = conn.execute("SELECT user_id, active_preset_id FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
        if not prof:
            conn.execute(
                """
                INSERT INTO user_profiles (
                    user_id, timezone, buffer_pct, default_daily_mins, active_preset_id,
                    tags_json, notes, updated_at
                ) VALUES (?, '', 20, 240, ?, ?, '', ?)
                """,
                (user_id, default_preset_id, json.dumps(list(DEFAULT_TAGS)), now),
            )
        elif not prof["active_preset_id"] and default_preset_id:
            conn.execute(
                "UPDATE user_profiles SET active_preset_id = ?, updated_at = ? WHERE user_id = ?",
                (default_preset_id, now, user_id),
            )

    def _profile_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "user_id": row["user_id"],
            "timezone": row["timezone"],
            "buffer_pct": int(row["buffer_pct"]),
            "default_daily_mins": int(row["default_daily_mins"]),
            "active_preset_id": row["active_preset_id"],
            "tags": _clean_tags(_loads_json(row["tags_json"], list(DEFAULT_TAGS))),
            "notes": row["notes"],
            "updated_at": row["updated_at"],
        }

    def get_profile(self, user_id: str) -> dict[str, Any]:
        now = utc_now_iso()
        with self._connect() as conn:
            self._ensure_profile_and_presets(conn, user_id, now)
            row = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
        assert row is not None
        return self._profile_dict(row)

    def update_profile(self, user_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_profile(user_id)
        now = utc_now_iso()
        tz_val = str(updates["timezone"]).strip()[:80] if updates.get("timezone") is not None else cur["timezone"]
        buffer_pct = (
            _clamp_int(updates["buffer_pct"], 0, 50, cur["buffer_pct"])
            if updates.get("buffer_pct") is not None
            else cur["buffer_pct"]
        )
        default_daily = (
            _clamp_int(updates["default_daily_mins"], 30, 720, cur["default_daily_mins"])
            if updates.get("default_daily_mins") is not None
            else cur["default_daily_mins"]
        )
        active_preset_id = (
            str(updates["active_preset_id"]).strip()
            if updates.get("active_preset_id") is not None
            else cur["active_preset_id"]
        )
        tags = _clean_tags(updates["tags"]) if updates.get("tags") is not None else cur["tags"]
        notes = str(updates["notes"]).strip()[:2000] if updates.get("notes") is not None else cur["notes"]

        with self._connect() as conn:
            if active_preset_id:
                exists = conn.execute(
                    "SELECT id FROM routine_presets WHERE id = ? AND user_id = ?",
                    (active_preset_id, user_id),
                ).fetchone()
                if not exists:
                    active_preset_id = cur["active_preset_id"]
            conn.execute(
                """
                UPDATE user_profiles
                SET timezone = ?, buffer_pct = ?, default_daily_mins = ?,
                    active_preset_id = ?, tags_json = ?, notes = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (
                    tz_val,
                    buffer_pct,
                    default_daily,
                    active_preset_id,
                    json.dumps(tags),
                    notes,
                    now,
                    user_id,
                ),
            )
            row = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
        assert row is not None
        return self._profile_dict(row)

    # ── Routine Presets ──────────────────────────────────────────────────────

    def _preset_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "name": row["name"],
            "kind": row["kind"],
            "weekday_mins": _clean_weekday_mins(_loads_json(row["weekday_mins_json"], {})),
            "anchors": _clean_anchors(_loads_json(row["anchors_json"], [])),
            "buffer_pct": int(row["buffer_pct"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_presets(self, user_id: str) -> list[dict[str, Any]]:
        now = utc_now_iso()
        with self._connect() as conn:
            self._ensure_profile_and_presets(conn, user_id, now)
            rows = conn.execute(
                "SELECT * FROM routine_presets WHERE user_id = ? ORDER BY created_at ASC",
                (user_id,),
            ).fetchall()
        return [self._preset_dict(r) for r in rows]

    def get_preset(self, user_id: str, preset_id: str) -> dict[str, Any] | None:
        if not preset_id:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM routine_presets WHERE id = ? AND user_id = ?",
                (preset_id, user_id),
            ).fetchone()
        return self._preset_dict(row) if row else None

    def create_preset(
        self,
        user_id: str,
        *,
        name: str,
        kind: str = "custom",
        weekday_mins: dict[str, Any] | None = None,
        anchors: list[dict[str, Any]] | None = None,
        buffer_pct: int = 20,
        activate: bool = False,
    ) -> dict[str, Any]:
        clean_name = name.strip()[:80] or "Custom Routine"
        clean_kind = _clean_choice(kind, VALID_PRESET_KINDS, "custom")
        clean_wmins = _clean_weekday_mins(weekday_mins, 240)
        clean_anc = _clean_anchors(anchors or [])
        clean_buf = _clamp_int(buffer_pct, 0, 50, 20)
        now = utc_now_iso()
        pid = new_id("pre")
        with self._connect() as conn:
            self._ensure_profile_and_presets(conn, user_id, now)
            conn.execute(
                """
                INSERT INTO routine_presets (
                    id, user_id, name, kind, weekday_mins_json, anchors_json,
                    buffer_pct, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    user_id,
                    clean_name,
                    clean_kind,
                    json.dumps(clean_wmins),
                    json.dumps(clean_anc),
                    clean_buf,
                    now,
                    now,
                ),
            )
            if activate:
                conn.execute(
                    "UPDATE user_profiles SET active_preset_id = ?, buffer_pct = ?, updated_at = ? WHERE user_id = ?",
                    (pid, clean_buf, now, user_id),
                )
            row = conn.execute("SELECT * FROM routine_presets WHERE id = ?", (pid,)).fetchone()
        assert row is not None
        return self._preset_dict(row)

    def update_preset(self, user_id: str, preset_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        cur = self.get_preset(user_id, preset_id)
        if not cur:
            return None
        now = utc_now_iso()
        name = str(updates["name"]).strip()[:80] if updates.get("name") is not None else cur["name"]
        name = name or cur["name"]
        kind = _clean_choice(updates["kind"], VALID_PRESET_KINDS, cur["kind"]) if updates.get("kind") is not None else cur["kind"]
        wmins = (
            _clean_weekday_mins(updates["weekday_mins"], 240)
            if updates.get("weekday_mins") is not None
            else cur["weekday_mins"]
        )
        anc = _clean_anchors(updates["anchors"]) if updates.get("anchors") is not None else cur["anchors"]
        buf = _clamp_int(updates["buffer_pct"], 0, 50, cur["buffer_pct"]) if updates.get("buffer_pct") is not None else cur["buffer_pct"]

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE routine_presets
                SET name = ?, kind = ?, weekday_mins_json = ?, anchors_json = ?, buffer_pct = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (name, kind, json.dumps(wmins), json.dumps(anc), buf, now, preset_id, user_id),
            )
            row = conn.execute("SELECT * FROM routine_presets WHERE id = ?", (preset_id,)).fetchone()
        return self._preset_dict(row) if row else None

    def delete_preset(self, user_id: str, preset_id: str) -> bool:
        presets = self.list_presets(user_id)
        if len(presets) <= 1:
            return False
        now = utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM routine_presets WHERE id = ? AND user_id = ?",
                (preset_id, user_id),
            )
            if cur.rowcount == 0:
                return False
            prof = conn.execute("SELECT active_preset_id FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
            if prof and prof["active_preset_id"] == preset_id:
                nxt = conn.execute(
                    "SELECT id FROM routine_presets WHERE user_id = ? ORDER BY created_at ASC LIMIT 1",
                    (user_id,),
                ).fetchone()
                conn.execute(
                    "UPDATE user_profiles SET active_preset_id = ?, updated_at = ? WHERE user_id = ?",
                    (nxt["id"] if nxt else "", now, user_id),
                )
        return True

    def activate_preset(self, user_id: str, preset_id: str) -> dict[str, Any] | None:
        preset = self.get_preset(user_id, preset_id)
        if not preset:
            return None
        self.update_profile(user_id, {"active_preset_id": preset_id, "buffer_pct": preset["buffer_pct"]})
        return preset

    # ── Day Settings ─────────────────────────────────────────────────────────

    def _day_setting_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "date": row["date"],
            "available_mins": int(row["available_mins"]) if row["available_mins"] is not None else None,
            "energy": row["energy"],
            "anchors": _clean_day_anchors(_loads_json(row["anchors_json"], [])),
            "note": row["note"],
            "updated_at": row["updated_at"],
        }

    def get_day_setting(self, user_id: str, date_iso: str) -> dict[str, Any] | None:
        clean_date = _clean_date(date_iso)
        if not clean_date:
            return None
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM day_settings WHERE user_id = ? AND date = ?",
                (user_id, clean_date),
            ).fetchone()
        return self._day_setting_dict(row) if row else None

    def delete_day_setting(self, user_id: str, date_iso: str) -> bool:
        clean_date = _clean_date(date_iso)
        if not clean_date:
            return False
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM day_settings WHERE user_id = ? AND date = ?",
                (user_id, clean_date),
            )
        return cur.rowcount > 0

    def list_day_settings(self, user_id: str, *, start_date: str = "", end_date: str = "") -> dict[str, dict[str, Any]]:
        query = "SELECT * FROM day_settings WHERE user_id = ?"
        params: list[Any] = [user_id]
        if start_date:
            query += " AND date >= ?"
            params.append(start_date)
        if end_date:
            query += " AND date <= ?"
            params.append(end_date)
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return {r["date"]: self._day_setting_dict(r) for r in rows}

    def upsert_day_setting(
        self,
        user_id: str,
        date_iso: str,
        *,
        available_mins: int | None = None,
        clear_available_mins: bool = False,
        energy: str | None = None,
        anchors: list[str] | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        clean_date = _clean_date(date_iso)
        if not clean_date:
            raise ValueError("Invalid date format; expected YYYY-MM-DD.")
        now = utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM day_settings WHERE user_id = ? AND date = ?",
                (user_id, clean_date),
            ).fetchone()
            cur = self._day_setting_dict(existing) if existing else {
                "date": clean_date,
                "available_mins": None,
                "energy": "normal",
                "anchors": [],
                "note": "",
            }
            if clear_available_mins:
                new_mins: int | None = None
            elif available_mins is not None:
                new_mins = _clamp_int(available_mins, 0, 720, 240)
            else:
                new_mins = cur["available_mins"]

            new_energy = _clean_choice(energy, VALID_ENERGIES, cur["energy"]) if energy is not None else cur["energy"]
            new_anchors = _clean_day_anchors(anchors) if anchors is not None else cur["anchors"]
            new_note = str(note).strip()[:300] if note is not None else cur["note"]

            conn.execute(
                """
                INSERT INTO day_settings (user_id, date, available_mins, energy, anchors_json, note, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, date) DO UPDATE SET
                    available_mins = excluded.available_mins,
                    energy = excluded.energy,
                    anchors_json = excluded.anchors_json,
                    note = excluded.note,
                    updated_at = excluded.updated_at
                """,
                (user_id, clean_date, new_mins, new_energy, json.dumps(new_anchors), new_note, now),
            )
            row = conn.execute(
                "SELECT * FROM day_settings WHERE user_id = ? AND date = ?",
                (user_id, clean_date),
            ).fetchone()
        assert row is not None
        return self._day_setting_dict(row)

    # ── Tasks ────────────────────────────────────────────────────────────────

    def _task_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "client_id": row["client_id"],
            "parent_id": row["parent_id"],
            "title": row["title"],
            "notes": row["notes"],
            "tier": row["tier"],
            "tag": row["tag"],
            "effort": row["effort"],
            "est_minutes": int(row["est_minutes"]),
            "due_date": row["due_date"],
            "scheduled_date": row["scheduled_date"],
            "time_slot": row["time_slot"],
            "status": row["status"],
            "sort_order": int(row["sort_order"]),
            "rollover_count": int(row["rollover_count"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "completed_at": row["completed_at"],
        }

    def get_task(self, user_id: str, task_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE id = ? AND user_id = ?",
                (task_id, user_id),
            ).fetchone()
        return self._task_dict(row) if row else None

    def list_tasks(
        self,
        user_id: str,
        *,
        statuses: tuple[str, ...] | None = None,
        scheduled_date: str | None = None,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM tasks WHERE user_id = ?"
        params: list[Any] = [user_id]
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            query += f" AND status IN ({placeholders})"
            params.extend(statuses)
        if scheduled_date is not None:
            query += " AND scheduled_date = ?"
            params.append(scheduled_date)
        query += " ORDER BY sort_order ASC, created_at ASC"
        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return [self._task_dict(r) for r in rows]

    def create_task(
        self,
        user_id: str,
        *,
        title: str,
        notes: str = "",
        tier: str = "should",
        tag: str = "",
        effort: str = "medium",
        est_minutes: int = 30,
        due_date: str = "",
        scheduled_date: str = "",
        time_slot: str = "anytime",
        status: str = "todo",
        parent_id: str | None = None,
        sort_order: int | None = None,
        client_id: str = "",
    ) -> dict[str, Any]:
        clean_title = str(title or "").strip()[:240]
        if not clean_title:
            raise ValueError("Task title is required.")
        clean_client_id = str(client_id or "").strip()[:80]
        clean_sched = _clean_date(scheduled_date)
        clean_due = _clean_date(due_date)
        clean_tier = _clean_choice(tier, VALID_TIERS, "should")
        clean_effort = _clean_choice(effort, VALID_EFFORTS, "medium")
        clean_slot = _clean_choice(time_slot, VALID_SLOTS, "anytime")
        clean_status = _clean_choice(status, VALID_TASK_STATUSES, "todo")
        clean_mins = _clamp_int(est_minutes, 5, 480, 30)
        clean_tag = str(tag or "").strip()[:32]
        clean_notes = str(notes or "").strip()[:2000]
        now = utc_now_iso()
        completed_at = now if clean_status == "done" else ""

        with self.transaction() as conn:
            if clean_client_id:
                existing = conn.execute(
                    "SELECT * FROM tasks WHERE user_id = ? AND client_id = ?",
                    (user_id, clean_client_id),
                ).fetchone()
                if existing:
                    return self._task_dict(existing)

            valid_parent: str | None = None
            if parent_id:
                p_row = conn.execute(
                    "SELECT id FROM tasks WHERE id = ? AND user_id = ?",
                    (parent_id, user_id),
                ).fetchone()
                if p_row:
                    valid_parent = p_row["id"]

            if sort_order is None:
                mx = conn.execute(
                    "SELECT COALESCE(MAX(sort_order), 0) AS mx FROM tasks WHERE user_id = ? AND scheduled_date = ?",
                    (user_id, clean_sched),
                ).fetchone()
                order_val = int(mx["mx"]) + 10 if mx else 10
            else:
                order_val = int(sort_order)

            tid = new_id("tsk")
            conn.execute(
                """
                INSERT INTO tasks (
                    id, user_id, client_id, parent_id, title, notes, tier, tag, effort,
                    est_minutes, due_date, scheduled_date, time_slot, status, sort_order,
                    rollover_count, created_at, updated_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (
                    tid,
                    user_id,
                    clean_client_id,
                    valid_parent,
                    clean_title,
                    clean_notes,
                    clean_tier,
                    clean_tag,
                    clean_effort,
                    clean_mins,
                    clean_due,
                    clean_sched,
                    clean_slot,
                    clean_status,
                    order_val,
                    now,
                    now,
                    completed_at,
                ),
            )
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
        assert row is not None
        return self._task_dict(row)

    def update_task(
        self,
        user_id: str,
        task_id: str,
        updates: dict[str, Any],
        *,
        today_iso: str = "",
        count_rollover: bool = True,
    ) -> dict[str, Any] | None:
        # Edits queued before a quick-add synced still refer to its temporary ID.
        if task_id.startswith("qa_"):
            with self._connect() as conn:
                matched = conn.execute(
                    "SELECT id FROM tasks WHERE user_id = ? AND client_id = ?", (user_id, task_id)
                ).fetchone()
            if not matched:
                return None
            task_id = matched["id"]
        cur = self.get_task(user_id, task_id)
        if not cur:
            return None
        now = utc_now_iso()

        title = str(updates["title"]).strip()[:240] if updates.get("title") is not None else cur["title"]
        title = title or cur["title"]
        notes = str(updates["notes"]).strip()[:2000] if updates.get("notes") is not None else cur["notes"]
        tier = _clean_choice(updates["tier"], VALID_TIERS, cur["tier"]) if updates.get("tier") is not None else cur["tier"]
        tag = str(updates["tag"]).strip()[:32] if updates.get("tag") is not None else cur["tag"]
        effort = _clean_choice(updates["effort"], VALID_EFFORTS, cur["effort"]) if updates.get("effort") is not None else cur["effort"]
        est_minutes = (
            _clamp_int(updates["est_minutes"], 5, 480, cur["est_minutes"])
            if updates.get("est_minutes") is not None
            else cur["est_minutes"]
        )
        due_date = _clean_date(updates["due_date"]) if updates.get("due_date") is not None else cur["due_date"]
        scheduled_date = (
            _clean_date(updates["scheduled_date"])
            if updates.get("scheduled_date") is not None
            else cur["scheduled_date"]
        )
        time_slot = (
            _clean_choice(updates["time_slot"], VALID_SLOTS, cur["time_slot"])
            if updates.get("time_slot") is not None
            else cur["time_slot"]
        )
        status = (
            _clean_choice(updates["status"], VALID_TASK_STATUSES, cur["status"])
            if updates.get("status") is not None
            else cur["status"]
        )
        sort_order = int(updates["sort_order"]) if updates.get("sort_order") is not None else cur["sort_order"]

        completed_at = cur["completed_at"]
        if status == "done" and cur["status"] != "done":
            completed_at = now
        elif status != "done":
            completed_at = ""

        rollover_count = int(cur["rollover_count"])
        if (
            count_rollover
            and cur["status"] == "todo"
            and status == "todo"
            and cur["scheduled_date"]
            and scheduled_date
            and scheduled_date > cur["scheduled_date"]
            and (not today_iso or cur["scheduled_date"] <= today_iso)
        ):
            rollover_count += 1

        with self._connect() as conn:
            if updates.get("scheduled_date") is not None and scheduled_date != cur["scheduled_date"] and updates.get("sort_order") is None:
                mx = conn.execute(
                    "SELECT COALESCE(MAX(sort_order), 0) AS mx FROM tasks WHERE user_id = ? AND scheduled_date = ?",
                    (user_id, scheduled_date),
                ).fetchone()
                sort_order = int(mx["mx"]) + 10 if mx else 10

            conn.execute(
                """
                UPDATE tasks
                SET title = ?, notes = ?, tier = ?, tag = ?, effort = ?, est_minutes = ?,
                    due_date = ?, scheduled_date = ?, time_slot = ?, status = ?,
                    sort_order = ?, rollover_count = ?, updated_at = ?, completed_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    title,
                    notes,
                    tier,
                    tag,
                    effort,
                    est_minutes,
                    due_date,
                    scheduled_date,
                    time_slot,
                    status,
                    sort_order,
                    rollover_count,
                    now,
                    completed_at,
                    task_id,
                    user_id,
                ),
            )
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._task_dict(row) if row else None

    def delete_task(self, user_id: str, task_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM tasks WHERE id = ? AND user_id = ?", (task_id, user_id))
        return cur.rowcount > 0

    def restore_task_snapshot(
        self,
        user_id: str,
        task_id: str,
        snapshot: dict[str, Any],
    ) -> dict[str, Any] | None:
        cur = self.get_task(user_id, task_id)
        if not cur:
            return None
        now = utc_now_iso()
        sdate = _clean_date(snapshot.get("scheduled_date")) if snapshot.get("scheduled_date") is not None else cur["scheduled_date"]
        slot = _clean_choice(snapshot.get("time_slot"), VALID_SLOTS, cur["time_slot"]) if snapshot.get("time_slot") is not None else cur["time_slot"]
        est_minutes = _clamp_int(snapshot.get("est_minutes"), 5, 480, cur["est_minutes"]) if snapshot.get("est_minutes") is not None else cur["est_minutes"]
        tier = _clean_choice(snapshot.get("tier"), VALID_TIERS, cur["tier"]) if snapshot.get("tier") is not None else cur["tier"]
        status = _clean_choice(snapshot.get("status"), VALID_TASK_STATUSES, cur["status"]) if snapshot.get("status") is not None else cur["status"]
        sort_order = int(snapshot["sort_order"]) if snapshot.get("sort_order") is not None else cur["sort_order"]
        rollover_count = max(0, int(snapshot["rollover_count"])) if snapshot.get("rollover_count") is not None else cur["rollover_count"]
        completed_at = str(snapshot.get("completed_at") or "") if snapshot.get("completed_at") is not None else cur["completed_at"]

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE tasks
                SET scheduled_date = ?, time_slot = ?, est_minutes = ?, tier = ?, status = ?,
                    sort_order = ?, rollover_count = ?, completed_at = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (sdate, slot, est_minutes, tier, status, sort_order, rollover_count, completed_at, now, task_id, user_id),
            )
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return self._task_dict(row) if row else None

    def reorder_tasks(
        self,
        user_id: str,
        *,
        scheduled_date: str,
        ordered_ids: list[str],
        time_slot: str | None = None,
        today_iso: str = "",
    ) -> list[dict[str, Any]]:
        clean_sched = _clean_date(scheduled_date)
        clean_slot = _clean_choice(time_slot, VALID_SLOTS, "") if time_slot else None
        now = utc_now_iso()
        updated: list[dict[str, Any]] = []
        with self._connect() as conn:
            for idx, tid in enumerate(ordered_ids):
                row = conn.execute(
                    "SELECT * FROM tasks WHERE id = ? AND user_id = ?",
                    (tid, user_id),
                ).fetchone()
                if not row:
                    continue
                old_date = row["scheduled_date"]
                rollover = int(row["rollover_count"])
                if (
                    row["status"] == "todo"
                    and old_date
                    and clean_sched
                    and clean_sched > old_date
                    and (not today_iso or old_date <= today_iso)
                ):
                    rollover += 1
                next_slot = clean_slot if clean_slot is not None else row["time_slot"]
                conn.execute(
                    """
                    UPDATE tasks
                    SET scheduled_date = ?, time_slot = ?, sort_order = ?, rollover_count = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (clean_sched, next_slot, (idx + 1) * 10, rollover, now, tid, user_id),
                )
                refreshed = conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone()
                if refreshed:
                    updated.append(self._task_dict(refreshed))
        return updated

    def rollover_tasks(
        self,
        user_id: str,
        *,
        task_ids: list[str],
        action: str,
        target_date: str = "",
        today_iso: str = "",
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for tid in task_ids:
            if action == "backlog":
                res = self.update_task(
                    user_id, tid, {"scheduled_date": "", "time_slot": "anytime"}, today_iso=today_iso, count_rollover=False
                )
            elif action == "drop":
                res = self.update_task(user_id, tid, {"status": "dropped"}, today_iso=today_iso, count_rollover=False)
            elif action == "done":
                res = self.update_task(user_id, tid, {"status": "done"}, today_iso=today_iso, count_rollover=False)
            elif target_date:
                res = self.update_task(user_id, tid, {"scheduled_date": target_date}, today_iso=today_iso, count_rollover=True)
            else:
                res = None
            if res:
                out.append(res)
        return out

    def split_task(
        self,
        user_id: str,
        task_id: str,
        chunks: list[dict[str, Any]],
        *,
        replace_original: bool = True,
    ) -> list[dict[str, Any]]:
        orig = self.get_task(user_id, task_id)
        if not orig:
            return []
        created: list[dict[str, Any]] = []
        for chunk in chunks:
            ctitle = str(chunk.get("title") or "").strip()
            if not ctitle:
                continue
            created.append(
                self.create_task(
                    user_id,
                    title=ctitle,
                    notes=str(chunk.get("notes") or f"Part of: {orig['title']}"),
                    tier=str(chunk.get("tier") or orig["tier"]),
                    tag=str(chunk.get("tag") or orig["tag"]),
                    effort=str(chunk.get("effort") or orig["effort"]),
                    est_minutes=_clamp_int(chunk.get("est_minutes"), 5, 240, 30),
                    due_date=_clean_date(chunk.get("due_date") or orig["due_date"]),
                    scheduled_date=_clean_date(chunk.get("scheduled_date") if chunk.get("scheduled_date") is not None else orig["scheduled_date"]),
                    time_slot=str(chunk.get("time_slot") or orig["time_slot"] or "anytime"),
                    parent_id=None if replace_original else orig["id"],
                )
            )
        if created and replace_original:
            self.update_task(user_id, task_id, {"status": "dropped"}, count_rollover=False)
        return created

    # ── Guided Planning Sessions ─────────────────────────────────────────────

    def _plan_session_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "horizon_start": row["horizon_start"],
            "horizon_days": int(row["horizon_days"]),
            "current_step": int(row["current_step"]),
            "status": row["status"],
            "brain_dump": row["brain_dump"],
            "state": _loads_json(row["state_json"], {}),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def get_active_planning_session(self, user_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM planning_sessions
                WHERE user_id = ? AND status = 'draft'
                ORDER BY updated_at DESC LIMIT 1
                """,
                (user_id,),
            ).fetchone()
        return self._plan_session_dict(row) if row else None

    def get_planning_session(self, user_id: str, session_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM planning_sessions WHERE id = ? AND user_id = ?",
                (session_id, user_id),
            ).fetchone()
        return self._plan_session_dict(row) if row else None

    def create_planning_session(
        self,
        user_id: str,
        *,
        horizon_start: str,
        horizon_days: int = 3,
        brain_dump: str = "",
        state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_start = _clean_date(horizon_start)
        if not clean_start:
            raise ValueError("Invalid horizon_start date.")
        days = _clamp_int(horizon_days, 1, 7, 3)
        now = utc_now_iso()
        sid = new_id("pln")
        with self._connect() as conn:
            conn.execute(
                "UPDATE planning_sessions SET status = 'discarded', updated_at = ? WHERE user_id = ? AND status = 'draft'",
                (now, user_id),
            )
            conn.execute(
                """
                INSERT INTO planning_sessions (
                    id, user_id, horizon_start, horizon_days, current_step,
                    status, brain_dump, state_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 1, 'draft', ?, ?, ?, ?)
                """,
                (
                    sid,
                    user_id,
                    clean_start,
                    days,
                    str(brain_dump or "")[:6000],
                    json.dumps(state or {}),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM planning_sessions WHERE id = ?", (sid,)).fetchone()
        assert row is not None
        return self._plan_session_dict(row)

    def update_planning_session(self, user_id: str, session_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        cur = self.get_planning_session(user_id, session_id)
        if not cur:
            return None
        now = utc_now_iso()
        h_start = _clean_date(updates["horizon_start"]) if updates.get("horizon_start") else cur["horizon_start"]
        h_days = _clamp_int(updates["horizon_days"], 1, 7, cur["horizon_days"]) if updates.get("horizon_days") is not None else cur["horizon_days"]
        step = _clamp_int(updates["current_step"], 1, 4, cur["current_step"]) if updates.get("current_step") is not None else cur["current_step"]
        status = _clean_choice(updates["status"], VALID_PLAN_STATUSES, cur["status"]) if updates.get("status") is not None else cur["status"]
        dump = str(updates["brain_dump"])[:6000] if updates.get("brain_dump") is not None else cur["brain_dump"]
        if isinstance(updates.get("state"), dict):
            merged_state = {**cur["state"], **updates["state"]}
        else:
            merged_state = cur["state"]

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE planning_sessions
                SET horizon_start = ?, horizon_days = ?, current_step = ?, status = ?,
                    brain_dump = ?, state_json = ?, updated_at = ?
                WHERE id = ? AND user_id = ? AND status = 'draft'
                """,
                (h_start, h_days, step, status, dump, json.dumps(merged_state), now, session_id, user_id),
            )
            row = conn.execute("SELECT * FROM planning_sessions WHERE id = ?", (session_id,)).fetchone()
        return self._plan_session_dict(row) if row else None

    # ── AI Advisor Threads, Messages, Proposals & Usage ──────────────────────

    def list_threads(self, user_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM advisor_threads WHERE user_id = ? ORDER BY updated_at DESC LIMIT 40",
                (user_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def create_thread(self, user_id: str, *, title: str = "New planning chat") -> dict[str, Any]:
        tid = new_id("thr")
        now = utc_now_iso()
        clean_title = (title or "New planning chat").strip()[:120] or "New planning chat"
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO advisor_threads (id, user_id, title, conversation_id, created_at, updated_at)
                VALUES (?, ?, ?, '', ?, ?)
                """,
                (tid, user_id, clean_title, now, now),
            )
            row = conn.execute("SELECT * FROM advisor_threads WHERE id = ?", (tid,)).fetchone()
        assert row is not None
        return dict(row)

    def get_thread(self, user_id: str, thread_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_threads WHERE id = ? AND user_id = ?",
                (thread_id, user_id),
            ).fetchone()
            if not row:
                return None
            msgs = conn.execute(
                "SELECT * FROM advisor_messages WHERE thread_id = ? AND user_id = ? ORDER BY created_at ASC",
                (thread_id, user_id),
            ).fetchall()
            props = conn.execute(
                "SELECT * FROM advisor_proposals WHERE thread_id = ? AND user_id = ? ORDER BY created_at ASC",
                (thread_id, user_id),
            ).fetchall()
        thread = dict(row)
        thread["messages"] = [
            {
                "id": m["id"],
                "thread_id": m["thread_id"],
                "role": m["role"],
                "content": m["content"],
                "steps": _loads_json(m["steps_json"], []),
                "model": m["model"],
                "created_at": m["created_at"],
            }
            for m in msgs
        ]
        thread["proposals"] = [self._proposal_dict(p) for p in props]
        return thread

    def update_thread(
        self,
        user_id: str,
        thread_id: str,
        *,
        title: str | None = None,
        conversation_id: str | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_threads WHERE id = ? AND user_id = ?",
                (thread_id, user_id),
            ).fetchone()
            if not row:
                return None
            new_title = title.strip()[:120] if title is not None and title.strip() else row["title"]
            new_conv = conversation_id if conversation_id is not None else row["conversation_id"]
            conn.execute(
                "UPDATE advisor_threads SET title = ?, conversation_id = ?, updated_at = ? WHERE id = ?",
                (new_title, new_conv, now, thread_id),
            )
            updated = conn.execute("SELECT * FROM advisor_threads WHERE id = ?", (thread_id,)).fetchone()
        return dict(updated) if updated else None

    def delete_thread(self, user_id: str, thread_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM advisor_threads WHERE id = ? AND user_id = ?",
                (thread_id, user_id),
            )
        return cur.rowcount > 0

    def add_message(
        self,
        user_id: str,
        thread_id: str,
        *,
        role: str,
        content: str,
        steps: list[dict[str, Any]] | None = None,
        model: str = "",
    ) -> dict[str, Any]:
        mid = new_id("msg")
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO advisor_messages (id, thread_id, user_id, role, content, steps_json, model, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mid, thread_id, user_id, role, content, json.dumps(steps or []), model, now),
            )
            conn.execute("UPDATE advisor_threads SET updated_at = ? WHERE id = ?", (now, thread_id))
        return {
            "id": mid,
            "thread_id": thread_id,
            "role": role,
            "content": content,
            "steps": steps or [],
            "model": model,
            "created_at": now,
        }

    def _proposal_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        keys = set(row.keys())
        raw_env = _loads_json(row["envelope_json"], {}) if "envelope_json" in keys else {}
        payload = _loads_json(row["payload_json"], {})
        applied_result = _loads_json(row["applied_result_json"], {})
        action = str(raw_env.get("action") or row["action_type"] or "")
        meta = raw_env.get("meta") if isinstance(raw_env.get("meta"), dict) else {}
        undo_payload = raw_env.get("undo_payload") if isinstance(raw_env.get("undo_payload"), dict) else {}
        return {
            "id": row["id"],
            "thread_id": row["thread_id"],
            "message_id": row["message_id"],
            "action": action,
            "action_type": row["action_type"] or action,
            "title": str(raw_env.get("title") or row["title"] or action or "Schedule update"),
            "summary": str(raw_env.get("summary") or row["summary"] or ""),
            "payload": payload if isinstance(payload, dict) else {},
            "undo_payload": undo_payload,
            "status": row["status"],
            "applied_at": raw_env.get("applied_at"),
            "meta": dict(meta),
            "applied_result": applied_result,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def create_proposals(
        self,
        user_id: str,
        thread_id: str,
        message_id: str,
        proposals: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        now = utc_now_iso()
        saved: list[dict[str, Any]] = []
        with self._connect() as conn:
            for item in proposals:
                if not isinstance(item, dict):
                    continue
                raw = dict(item)
                if not raw.get("action") and raw.get("action_type"):
                    raw["action"] = raw["action_type"]
                try:
                    env = normalize_proposal(raw)
                except ProposalError:
                    action_fallback = str(raw.get("action") or raw.get("action_type") or "").strip()
                    if not action_fallback:
                        continue
                    env = {
                        "id": str(raw.get("id") or new_id("prp")),
                        "title": str(raw.get("title") or action_fallback or "Schedule update").strip()[:200],
                        "action": action_fallback,
                        "summary": str(raw.get("summary") or "").strip()[:500],
                        "payload": raw.get("payload") if isinstance(raw.get("payload"), dict) else {},
                        "undo_payload": {},
                        "status": "pending",
                        "applied_at": None,
                        "meta": dict(raw.get("meta")) if isinstance(raw.get("meta"), dict) else {},
                    }

                candidate_id = str(env.get("id") or "").strip()
                if not candidate_id or conn.execute(
                    "SELECT 1 FROM advisor_proposals WHERE id = ?",
                    (candidate_id,),
                ).fetchone():
                    candidate_id = new_id("prp")
                env["id"] = candidate_id
                action = str(env.get("action") or "").strip()
                title = str(env.get("title") or action or "Schedule update").strip()[:200]
                summary = str(env.get("summary") or "").strip()[:500]
                payload = env.get("payload") if isinstance(env.get("payload"), dict) else {}
                conn.execute(
                    """
                    INSERT INTO advisor_proposals (
                        id, thread_id, message_id, user_id, action_type, title, summary,
                        payload_json, status, applied_result_json, envelope_json, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?, ?)
                    """,
                    (
                        candidate_id,
                        thread_id,
                        message_id,
                        user_id,
                        action,
                        title,
                        summary,
                        json.dumps(payload),
                        str(env.get("status") or "pending"),
                        json.dumps(env),
                        now,
                        now,
                    ),
                )
                row = conn.execute("SELECT * FROM advisor_proposals WHERE id = ?", (candidate_id,)).fetchone()
                if row:
                    saved.append(self._proposal_dict(row))
        return saved

    def get_proposal(self, user_id: str, proposal_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_proposals WHERE id = ? AND user_id = ?",
                (proposal_id, user_id),
            ).fetchone()
        return self._proposal_dict(row) if row else None

    def save_proposal_envelope(
        self,
        user_id: str,
        proposal_id: str,
        envelope: dict[str, Any],
        applied_result: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM advisor_proposals WHERE id = ? AND user_id = ?",
                (proposal_id, user_id),
            ).fetchone()
            if not existing:
                return None
            clean_env = dict(envelope)
            clean_env["id"] = proposal_id
            status = str(clean_env.get("status") or existing["status"])
            result_json = (
                json.dumps(applied_result)
                if applied_result is not None
                else existing["applied_result_json"]
            )
            conn.execute(
                """
                UPDATE advisor_proposals
                SET status = ?, applied_result_json = ?, envelope_json = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (status, result_json, json.dumps(clean_env), now, proposal_id, user_id),
            )
            row = conn.execute("SELECT * FROM advisor_proposals WHERE id = ?", (proposal_id,)).fetchone()
        return self._proposal_dict(row) if row else None

    def mark_proposal(
        self,
        user_id: str,
        proposal_id: str,
        status: str,
        result: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM advisor_proposals WHERE id = ? AND user_id = ?",
                (proposal_id, user_id),
            ).fetchone()
            if not existing:
                return None
            env = _loads_json(existing["envelope_json"], {}) if "envelope_json" in set(existing.keys()) else {}
            if not isinstance(env, dict):
                env = {}
            env["id"] = proposal_id
            env["status"] = status
            env.setdefault("action", existing["action_type"])
            env.setdefault("title", existing["title"])
            env.setdefault("summary", existing["summary"])
            env.setdefault("payload", _loads_json(existing["payload_json"], {}))
            conn.execute(
                """
                UPDATE advisor_proposals
                SET status = ?, applied_result_json = ?, envelope_json = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (status, json.dumps(result or {}), json.dumps(env), now, proposal_id, user_id),
            )
            row = conn.execute("SELECT * FROM advisor_proposals WHERE id = ?", (proposal_id,)).fetchone()
        return self._proposal_dict(row) if row else None

    def record_usage(
        self,
        user_id: str,
        *,
        workflow: str,
        model: str = "",
        auth_mode: str = "api_key",
        usage: dict[str, Any] | None = None,
    ) -> None:
        u = usage or {}
        in_tok = int(u.get("input_tokens") or 0)
        out_tok = int(u.get("output_tokens") or 0)
        tot_tok = int(u.get("total_tokens") or (in_tok + out_tok))
        raw_usd = u.get("estimated_usd") if u.get("estimated_usd") is not None else u.get("est_usd")
        est_usd = (
            round(float(raw_usd), 5)
            if raw_usd is not None
            else round(((in_tok * 1.25 + out_tok * 5.0) / 1_000_000), 5)
        )
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO usage_events (
                    id, user_id, workflow, model, auth_mode,
                    input_tokens, output_tokens, total_tokens, estimated_usd, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (new_id("usg"), user_id, workflow, model, auth_mode, in_tok, out_tok, tot_tok, est_usd, utc_now_iso()),
            )

    def monthly_usage(self, user_id: str | None = None) -> dict[str, Any]:
        month_prefix = datetime.now(UTC).strftime("%Y-%m-")
        with self._connect() as conn:
            if user_id:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(total_tokens), 0) AS tokens, COALESCE(SUM(estimated_usd), 0.0) AS usd
                    FROM usage_events WHERE user_id = ? AND created_at LIKE ?
                    """,
                    (user_id, f"{month_prefix}%"),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(total_tokens), 0) AS tokens, COALESCE(SUM(estimated_usd), 0.0) AS usd
                    FROM usage_events WHERE created_at LIKE ?
                    """,
                    (f"{month_prefix}%",),
                ).fetchone()
        return {
            "total_tokens": int(row["tokens"]) if row else 0,
            "estimated_usd": float(row["usd"]) if row else 0.0,
        }

    def export_user_data(self, user_id: str) -> dict[str, Any]:
        return {
            "exported_at": utc_now_iso(),
            "app": "schedule",
            "profile": self.get_profile(user_id),
            "presets": self.list_presets(user_id),
            "day_settings": list(self.list_day_settings(user_id).values()),
            "tasks": self.list_tasks(user_id),
        }
