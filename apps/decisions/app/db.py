from __future__ import annotations

import json
import secrets
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from toolbox_core.sqlite import init_wal_mode, sqlite_connection

VALID_MODES = frozenset({"guided", "quick", "deep"})
DEFAULT_MODE = "guided"
MODE_STEP_COUNTS: dict[str, int] = {"guided": 6, "quick": 3, "deep": 5}


def max_step_for_mode(mode: str) -> int:
    return MODE_STEP_COUNTS.get(str(mode or "").strip().lower(), 3)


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


class DecisionsDB:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._lock = threading.RLock()
        init_wal_mode(self.db_path)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock, sqlite_connection(self.db_path, timeout=30.0) as conn:
            yield conn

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
            )
            # Idempotent migration for existing databases
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(decisions)").fetchall()}
            if "pairwise_completed_at" not in cols:
                conn.execute(
                    "ALTER TABLE decisions ADD COLUMN pairwise_completed_at TEXT NOT NULL DEFAULT ''"
                )
            if "guided_json" not in cols:
                conn.execute("ALTER TABLE decisions ADD COLUMN guided_json TEXT NOT NULL DEFAULT '{}'")
                # One-time switch: Guided becomes the default pace. Profiles still on the old
                # implicit 'quick' default move to 'guided'; explicit 'deep' choices are kept.
                conn.execute("UPDATE user_profiles SET default_mode = 'guided' WHERE default_mode = 'quick'")
            prop_cols = {row["name"] for row in conn.execute("PRAGMA table_info(advisor_proposals)").fetchall()}
            if "undo_payload_json" not in prop_cols:
                conn.execute("ALTER TABLE advisor_proposals ADD COLUMN undo_payload_json TEXT NOT NULL DEFAULT 'null'")
            if "meta_json" not in prop_cols:
                conn.execute("ALTER TABLE advisor_proposals ADD COLUMN meta_json TEXT NOT NULL DEFAULT '{}'")
            if "applied_at" not in prop_cols:
                conn.execute("ALTER TABLE advisor_proposals ADD COLUMN applied_at TEXT NOT NULL DEFAULT ''")
            usage_cols = {row["name"] for row in conn.execute("PRAGMA table_info(usage_events)").fetchall()}
            if "est_usd" not in usage_cols:
                conn.execute("ALTER TABLE usage_events ADD COLUMN est_usd REAL NOT NULL DEFAULT 0.0")

    # ── Users & Profiles ─────────────────────────────────────────────────────

    def upsert_user(self, email: str, name: str, picture: str, role: str) -> dict[str, Any]:
        norm_email = email.strip().lower()
        now = utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE users
                       SET name = ?, picture = ?, role = ?, last_seen_at = ?
                     WHERE id = ?
                    """,
                    (name or existing["name"], picture or existing["picture"], role, now, existing["id"]),
                )
                uid = existing["id"]
            else:
                uid = new_id("usr")
                conn.execute(
                    """
                    INSERT INTO users (id, email, name, picture, role, created_at, last_seen_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (uid, norm_email, name or norm_email.split("@")[0], picture or "", role, now, now),
                )
                conn.execute(
                    """
                    INSERT OR IGNORE INTO user_profiles (user_id, timezone, default_mode, notes, updated_at)
                    VALUES (?, '', 'guided', '', ?)
                    """,
                    (uid, now),
                )
            row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            assert row is not None
            return dict(row)

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def get_profile(self, user_id: str) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
            if row:
                return dict(row)
            now = utc_now_iso()
            conn.execute(
                """
                INSERT OR IGNORE INTO user_profiles (user_id, timezone, default_mode, notes, updated_at)
                VALUES (?, '', 'guided', '', ?)
                """,
                (user_id, now),
            )
            row = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
            return dict(row) if row else {
                "user_id": user_id,
                "timezone": "",
                "default_mode": DEFAULT_MODE,
                "notes": "",
                "updated_at": now,
            }

    def update_profile(
        self,
        user_id: str,
        *,
        timezone: str | None = None,
        default_mode: str | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        cur = self.get_profile(user_id)
        tz_val = cur["timezone"] if timezone is None else timezone.strip()
        mode_val = cur["default_mode"]
        if default_mode is not None and default_mode.strip().lower() in VALID_MODES:
            mode_val = default_mode.strip().lower()
        notes_val = cur["notes"] if notes is None else notes.strip()[:2000]
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO user_profiles (user_id, timezone, default_mode, notes, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    timezone = excluded.timezone,
                    default_mode = excluded.default_mode,
                    notes = excluded.notes,
                    updated_at = excluded.updated_at
                """,
                (user_id, tz_val, mode_val, notes_val, now),
            )
        return self.get_profile(user_id)

    # ── Serialization Helpers ────────────────────────────────────────────────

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

    # ── Decisions CRUD ───────────────────────────────────────────────────────

    def create_decision(
        self,
        user_id: str,
        *,
        title: str,
        mode: str = DEFAULT_MODE,
        template_key: str = "",
        brain_dump: str = "",
        core_question: str = "",
        reversibility: str = "two_way",
        deadline: str = "",
        good_enough_bar: str = "",
        out_of_scope: str = "",
        options: list[dict[str, Any]] | None = None,
        criteria: list[dict[str, Any]] | None = None,
        parked: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        raw_title = (title or "").strip()[:160]
        raw_dump = (brain_dump or "").strip()[:6000]
        raw_question = (core_question or "").strip()[:400]
        if not raw_title:
            first_line = (raw_dump or raw_question or "").splitlines()
            clean_title = (first_line[0][:140] if first_line else "Untitled decision").strip()
            # If the user entered a single short question on Start, keep it as the title
            # without echoing the exact same string into brain_dump and core_question.
            if raw_dump and "\n" not in raw_dump and len(raw_dump) <= 160:
                raw_dump = ""
        else:
            clean_title = raw_title
        clean_mode = mode.strip().lower() if mode and mode.strip().lower() in VALID_MODES else DEFAULT_MODE
        clean_rev = (
            reversibility.strip().lower()
            if reversibility and reversibility.strip().lower() in VALID_REVERSIBILITY
            else ("one_way" if clean_mode == "deep" else "two_way")
        )
        now = utc_now_iso()
        dec_id = new_id("dec")

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO decisions (
                    id, user_id, title, mode, status, current_step, template_key,
                    brain_dump, core_question, reversibility, deadline, good_enough_bar,
                    out_of_scope, stress_test_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 'active', 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dec_id,
                    user_id,
                    clean_title,
                    clean_mode,
                    (template_key or "").strip()[:64],
                    raw_dump,
                    raw_question if raw_question != clean_title else "",
                    clean_rev,
                    (deadline or "").strip()[:80],
                    (good_enough_bar or "").strip()[:400],
                    (out_of_scope or "").strip()[:1000],
                    json.dumps(DEFAULT_STRESS_TEST),
                    now,
                    now,
                ),
            )

            for idx, opt in enumerate(options or []):
                if not isinstance(opt, dict):
                    continue
                o_title = str(opt.get("title") or "").strip()[:2000]
                if not o_title:
                    continue
                conn.execute(
                    """
                    INSERT INTO decision_options (
                        id, decision_id, user_id, title, summary, pros_json, cons_json,
                        status, gut_reaction, gut_note, sort_order, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'active', '', '', ?, ?, ?)
                    """,
                    (
                        new_id("opt"),
                        dec_id,
                        user_id,
                        o_title,
                        str(opt.get("summary") or "").strip()[:2000],
                        json.dumps(_clean_str_list(opt.get("pros"))),
                        json.dumps(_clean_str_list(opt.get("cons"))),
                        idx,
                        now,
                        now,
                    ),
                )

            for idx, crit in enumerate(criteria or []):
                if not isinstance(crit, dict):
                    continue
                c_name = str(crit.get("name") or "").strip()[:400]
                if not c_name:
                    continue
                conn.execute(
                    """
                    INSERT INTO decision_criteria (
                        id, decision_id, user_id, name, description, weight,
                        is_dealbreaker, sort_order, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id("crt"),
                        dec_id,
                        user_id,
                        c_name,
                        str(crit.get("description") or "").strip()[:300],
                        _clamp_int(crit.get("weight"), 1, 5, 3),
                        1 if crit.get("is_dealbreaker") else 0,
                        idx,
                        now,
                        now,
                    ),
                )

            for item in parked or []:
                if isinstance(item, str):
                    p_text, p_kind = item.strip()[:400], "worry"
                elif isinstance(item, dict):
                    p_text = str(item.get("text") or "").strip()[:400]
                    raw_kind = str(item.get("kind") or "worry").strip().lower()
                    p_kind = raw_kind if raw_kind in VALID_PARKED_KINDS else "worry"
                else:
                    continue
                if p_text:
                    conn.execute(
                        """
                        INSERT INTO decision_parked (id, decision_id, user_id, kind, text, resolved, created_at)
                        VALUES (?, ?, ?, ?, ?, 0, ?)
                        """,
                        (new_id("prk"), dec_id, user_id, p_kind, p_text, now),
                    )

        bundle = self.get_decision_bundle(user_id, dec_id)
        assert bundle is not None
        return bundle

    def list_decisions(self, user_id: str, *, status: str = "") -> list[dict[str, Any]]:
        with self._connect() as conn:
            if status and status in VALID_STATUSES:
                rows = conn.execute(
                    """
                    SELECT * FROM decisions
                     WHERE user_id = ? AND status = ?
                     ORDER BY updated_at DESC
                    """,
                    (user_id, status),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM decisions
                     WHERE user_id = ?
                     ORDER BY
                       CASE status WHEN 'active' THEN 0 WHEN 'decided' THEN 1 ELSE 2 END,
                       updated_at DESC
                    """,
                    (user_id,),
                ).fetchall()

            decisions = [self._row_to_decision(r) for r in rows]
            if not decisions:
                return []

            dec_ids = [d["id"] for d in decisions]
            placeholders = ",".join("?" for _ in dec_ids)

            opt_rows = conn.execute(
                f"""
                SELECT decision_id, id, title, status FROM decision_options
                 WHERE user_id = ? AND decision_id IN ({placeholders})
                """,
                [user_id, *dec_ids],
            ).fetchall()
            crit_counts = conn.execute(
                f"""
                SELECT decision_id, COUNT(*) AS cnt FROM decision_criteria
                 WHERE user_id = ? AND decision_id IN ({placeholders})
                 GROUP BY decision_id
                """,
                [user_id, *dec_ids],
            ).fetchall()
            parked_counts = conn.execute(
                f"""
                SELECT decision_id, COUNT(*) AS cnt FROM decision_parked
                 WHERE user_id = ? AND resolved = 0 AND decision_id IN ({placeholders})
                 GROUP BY decision_id
                """,
                [user_id, *dec_ids],
            ).fetchall()
            outcome_rows = conn.execute(
                f"""
                SELECT decision_id, id, outcome_rating, worry_happened, reviewed_at
                  FROM decision_outcomes
                 WHERE user_id = ? AND decision_id IN ({placeholders})
                 ORDER BY reviewed_at DESC
                """,
                [user_id, *dec_ids],
            ).fetchall()

            opts_by_dec: dict[str, list[dict[str, Any]]] = {}
            for r in opt_rows:
                opts_by_dec.setdefault(r["decision_id"], []).append(dict(r))
            crit_by_dec = {r["decision_id"]: int(r["cnt"]) for r in crit_counts}
            parked_by_dec = {r["decision_id"]: int(r["cnt"]) for r in parked_counts}
            latest_outcome: dict[str, dict[str, Any]] = {}
            for r in outcome_rows:
                if r["decision_id"] not in latest_outcome:
                    latest_outcome[r["decision_id"]] = dict(r)

            for d in decisions:
                opts = opts_by_dec.get(d["id"], [])
                active_opts = [o for o in opts if o["status"] == "active"]
                chosen_title = next(
                    (o["title"] for o in opts if o["id"] == d.get("chosen_option_id")),
                    "",
                )
                d["option_count"] = len(active_opts)
                d["criteria_count"] = crit_by_dec.get(d["id"], 0)
                d["open_worries_count"] = parked_by_dec.get(d["id"], 0)
                d["chosen_option_title"] = chosen_title
                d["latest_outcome"] = latest_outcome.get(d["id"])
            return decisions

    def get_decision_bundle(self, user_id: str, decision_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM decisions WHERE id = ? AND user_id = ?",
                (decision_id, user_id),
            ).fetchone()
            if not row:
                return None
            dec = self._row_to_decision(row)
            options = [
                self._row_to_option(r)
                for r in conn.execute(
                    """
                    SELECT * FROM decision_options
                     WHERE decision_id = ? AND user_id = ?
                     ORDER BY sort_order ASC, created_at ASC
                    """,
                    (decision_id, user_id),
                ).fetchall()
            ]
            criteria = [
                self._row_to_criterion(r)
                for r in conn.execute(
                    """
                    SELECT * FROM decision_criteria
                     WHERE decision_id = ? AND user_id = ?
                     ORDER BY sort_order ASC, created_at ASC
                    """,
                    (decision_id, user_id),
                ).fetchall()
            ]
            scores = [
                self._row_to_score(r)
                for r in conn.execute(
                    """
                    SELECT * FROM decision_scores
                     WHERE decision_id = ? AND user_id = ?
                    """,
                    (decision_id, user_id),
                ).fetchall()
            ]
            parked = [
                self._row_to_parked(r)
                for r in conn.execute(
                    """
                    SELECT * FROM decision_parked
                     WHERE decision_id = ? AND user_id = ?
                     ORDER BY resolved ASC, created_at ASC
                    """,
                    (decision_id, user_id),
                ).fetchall()
            ]
            outcomes = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT * FROM decision_outcomes
                     WHERE decision_id = ? AND user_id = ?
                     ORDER BY reviewed_at DESC
                    """,
                    (decision_id, user_id),
                ).fetchall()
            ]
            dec["options"] = options
            dec["criteria"] = criteria
            dec["scores"] = scores
            dec["parked"] = parked
            dec["outcomes"] = outcomes
            return dec

    def update_decision(self, user_id: str, decision_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_decision_bundle(user_id, decision_id)
        if not existing:
            return None

        mode = existing["mode"]
        if "mode" in updates and updates["mode"] is not None:
            cand_mode = str(updates["mode"]).strip().lower()
            if cand_mode in VALID_MODES:
                mode = cand_mode

        max_step = max_step_for_mode(mode)
        current_step = existing["current_step"]
        if "current_step" in updates and updates["current_step"] is not None:
            current_step = _clamp_int(updates["current_step"], 1, max_step, current_step)
        else:
            current_step = max(1, min(max_step, current_step))

        status = existing["status"]
        if "status" in updates and updates["status"] is not None:
            cand_status = str(updates["status"]).strip().lower()
            if cand_status in VALID_STATUSES:
                status = cand_status

        reversibility = existing["reversibility"]
        if "reversibility" in updates and updates["reversibility"] is not None:
            cand_rev = str(updates["reversibility"]).strip().lower()
            if cand_rev in VALID_REVERSIBILITY:
                reversibility = cand_rev

        stress = dict(existing["stress_test"])
        if isinstance(updates.get("stress_test"), dict):
            for key in DEFAULT_STRESS_TEST:
                if key in updates["stress_test"]:
                    val = updates["stress_test"][key]
                    stress[key] = bool(val) if key == "info_check_done" else str(val or "").strip()[:1000]

        def _str_field(field_name: str, limit: int) -> str:
            if field_name not in updates or updates[field_name] is None:
                return str(existing.get(field_name) or "")
            return str(updates[field_name]).strip()[:limit]

        title = _str_field("title", 160) or existing["title"]
        brain_dump = _str_field("brain_dump", 6000)
        core_question = _str_field("core_question", 400)
        deadline = _str_field("deadline", 80)
        good_enough_bar = _str_field("good_enough_bar", 400)
        out_of_scope = _str_field("out_of_scope", 1000)
        chosen_option_id = _str_field("chosen_option_id", 64)
        decision_reason = _str_field("decision_reason", 1000)
        first_step = _str_field("first_step", 400)
        pivot_trigger = _str_field("pivot_trigger", 400)
        revisit_date = _str_field("revisit_date", 20)
        first_step_done = (
            bool(updates["first_step_done"])
            if "first_step_done" in updates and updates["first_step_done"] is not None
            else bool(existing.get("first_step_done"))
        )
        confidence = existing.get("confidence")
        if "confidence" in updates:
            confidence = (
                None
                if updates["confidence"] is None or updates["confidence"] == ""
                else _clamp_int(updates["confidence"], 1, 5, 3)
            )

        decided_at = existing.get("decided_at") or ""
        if status == "decided" and not decided_at:
            decided_at = utc_now_iso()
        elif status == "active":
            decided_at = ""

        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE decisions
                   SET title = ?, mode = ?, status = ?, current_step = ?,
                       brain_dump = ?, core_question = ?, reversibility = ?,
                       deadline = ?, good_enough_bar = ?, out_of_scope = ?,
                       stress_test_json = ?, chosen_option_id = ?, decision_reason = ?,
                       first_step = ?, first_step_done = ?, pivot_trigger = ?,
                       confidence = ?, revisit_date = ?, decided_at = ?, updated_at = ?
                 WHERE id = ? AND user_id = ?
                """,
                (
                    title,
                    mode,
                    status,
                    current_step,
                    brain_dump,
                    core_question,
                    reversibility,
                    deadline,
                    good_enough_bar,
                    out_of_scope,
                    json.dumps(stress),
                    chosen_option_id,
                    decision_reason,
                    first_step,
                    1 if first_step_done else 0,
                    pivot_trigger,
                    confidence,
                    revisit_date,
                    decided_at,
                    now,
                    decision_id,
                    user_id,
                ),
            )
        return self.get_decision_bundle(user_id, decision_id)

    def promote_to_deep(self, user_id: str, decision_id: str) -> dict[str, Any] | None:
        existing = self.get_decision_bundle(user_id, decision_id)
        if not existing:
            return None
        if existing["mode"] in ("deep", "guided"):
            return existing
        step_map = {1: 1, 2: 4, 3: 5}
        next_step = step_map.get(int(existing["current_step"]), 2)
        return self.update_decision(user_id, decision_id, {"mode": "deep", "current_step": next_step})

    def update_guided(self, user_id: str, decision_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        """Shallow-merge guided-flow state (AI notes cache, answers) into decisions.guided_json."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT guided_json FROM decisions WHERE id = ? AND user_id = ?",
                (decision_id, user_id),
            ).fetchone()
            if not row:
                return None
            cur = _loads_json(row["guided_json"], {})
            if not isinstance(cur, dict):
                cur = {}
            for key, val in patch.items():
                if val is None:
                    cur.pop(key, None)
                else:
                    cur[key] = val
            conn.execute(
                "UPDATE decisions SET guided_json = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (json.dumps(cur, ensure_ascii=False), utc_now_iso(), decision_id, user_id),
            )
            return cur

    def set_guided_note(
        self, user_id: str, decision_id: str, step: str, note: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Atomically store one step's cached guide note without clobbering other steps."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT guided_json FROM decisions WHERE id = ? AND user_id = ?",
                (decision_id, user_id),
            ).fetchone()
            if not row:
                return None
            cur = _loads_json(row["guided_json"], {})
            if not isinstance(cur, dict):
                cur = {}
            notes = cur.get("notes")
            notes_dict = dict(notes) if isinstance(notes, dict) else {}
            notes_dict[step] = note
            cur["notes"] = notes_dict
            conn.execute(
                "UPDATE decisions SET guided_json = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (json.dumps(cur, ensure_ascii=False), utc_now_iso(), decision_id, user_id),
            )
            return cur

    def merge_guided_dict(
        self,
        user_id: str,
        decision_id: str,
        section: str,
        updates: dict[str, Any],
        *,
        max_keys: int = 60,
    ) -> dict[str, Any] | None:
        """Atomically merge key/value entries into a nested dict inside guided_json."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT guided_json FROM decisions WHERE id = ? AND user_id = ?",
                (decision_id, user_id),
            ).fetchone()
            if not row:
                return None
            cur = _loads_json(row["guided_json"], {})
            if not isinstance(cur, dict):
                cur = {}
            existing = cur.get(section)
            bucket = dict(existing) if isinstance(existing, dict) else {}
            for k, v in updates.items():
                if v is None or v == "":
                    bucket.pop(k, None)
                else:
                    bucket[k] = v
            if max_keys > 0 and len(bucket) > max_keys:
                keep = list(bucket.keys())[-max_keys:]
                bucket = {k: bucket[k] for k in keep}
            cur[section] = bucket
            conn.execute(
                "UPDATE decisions SET guided_json = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (json.dumps(cur, ensure_ascii=False), utc_now_iso(), decision_id, user_id),
            )
            return cur

    def ensure_guided_rank_base(
        self, user_id: str, decision_id: str, weights_by_id: dict[str, int]
    ) -> dict[str, Any] | None:
        """Atomically record starting weights for criteria not yet snapshotted in rank_base_weights."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT guided_json FROM decisions WHERE id = ? AND user_id = ?",
                (decision_id, user_id),
            ).fetchone()
            if not row:
                return None
            cur = _loads_json(row["guided_json"], {})
            if not isinstance(cur, dict):
                cur = {}
            existing = cur.get("rank_base_weights")
            base = dict(existing) if isinstance(existing, dict) else {}
            changed = False
            for cid, w in weights_by_id.items():
                if cid not in base:
                    base[cid] = int(w)
                    changed = True
            if changed:
                cur["rank_base_weights"] = base
                conn.execute(
                    "UPDATE decisions SET guided_json = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                    (json.dumps(cur, ensure_ascii=False), utc_now_iso(), decision_id, user_id),
                )
            return cur

    def record_guided_check(
        self, user_id: str, decision_id: str, key: str, chosen: str, *, max_items: int = 60
    ) -> dict[str, Any] | None:
        """Atomically record a Check head-to-head choice in check_answered and check_answers."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT guided_json FROM decisions WHERE id = ? AND user_id = ?",
                (decision_id, user_id),
            ).fetchone()
            if not row:
                return None
            cur = _loads_json(row["guided_json"], {})
            if not isinstance(cur, dict):
                cur = {}
            answered = list(cur.get("check_answered") or [])
            if key not in answered:
                answered.append(key)
            answered = answered[-max_items:]
            answers = dict(cur.get("check_answers") or {}) if isinstance(cur.get("check_answers"), dict) else {}
            answers[key] = chosen
            if len(answers) > max_items:
                keep = set(answered)
                answers = {k: v for k, v in answers.items() if k in keep}
            cur["check_answered"] = answered
            cur["check_answers"] = answers
            conn.execute(
                "UPDATE decisions SET guided_json = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (json.dumps(cur, ensure_ascii=False), utc_now_iso(), decision_id, user_id),
            )
            return cur

    def delete_decision(self, user_id: str, decision_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM decisions WHERE id = ? AND user_id = ?",
                (decision_id, user_id),
            )
            return cur.rowcount > 0

    def restore_decision_full_state(
        self,
        user_id: str,
        decision_id: str,
        snapshot: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Atomically restore a decision and its child rows from a pre-mutation bundle snapshot (10s Undo)."""
        now = utc_now_iso()
        stress = dict(DEFAULT_STRESS_TEST)
        raw_st = snapshot.get("stress_test")
        if isinstance(raw_st, dict):
            for key in DEFAULT_STRESS_TEST:
                if key in raw_st:
                    stress[key] = bool(raw_st[key]) if key == "info_check_done" else str(raw_st[key] or "")
        guided = snapshot.get("guided") if isinstance(snapshot.get("guided"), dict) else {}

        with self._connect() as conn:
            if not self._decision_exists(conn, user_id, decision_id):
                return None
            conn.execute(
                """
                UPDATE decisions
                   SET title = ?, mode = ?, status = ?, current_step = ?, template_key = ?,
                       brain_dump = ?, core_question = ?, reversibility = ?, deadline = ?,
                       good_enough_bar = ?, out_of_scope = ?, stress_test_json = ?,
                       chosen_option_id = ?, decision_reason = ?, first_step = ?,
                       first_step_done = ?, pivot_trigger = ?, confidence = ?,
                       revisit_date = ?, decided_at = ?, pairwise_completed_at = ?,
                       guided_json = ?, updated_at = ?
                 WHERE id = ? AND user_id = ?
                """,
                (
                    str(snapshot.get("title") or "Untitled decision")[:160],
                    str(snapshot.get("mode") or DEFAULT_MODE),
                    str(snapshot.get("status") or "active"),
                    int(snapshot.get("current_step") or 1),
                    str(snapshot.get("template_key") or ""),
                    str(snapshot.get("brain_dump") or ""),
                    str(snapshot.get("core_question") or ""),
                    str(snapshot.get("reversibility") or "two_way"),
                    str(snapshot.get("deadline") or ""),
                    str(snapshot.get("good_enough_bar") or ""),
                    str(snapshot.get("out_of_scope") or ""),
                    json.dumps(stress, ensure_ascii=False),
                    str(snapshot.get("chosen_option_id") or ""),
                    str(snapshot.get("decision_reason") or ""),
                    str(snapshot.get("first_step") or ""),
                    1 if snapshot.get("first_step_done") else 0,
                    str(snapshot.get("pivot_trigger") or ""),
                    snapshot.get("confidence"),
                    str(snapshot.get("revisit_date") or ""),
                    str(snapshot.get("decided_at") or ""),
                    str(snapshot.get("pairwise_completed_at") or ""),
                    json.dumps(guided, ensure_ascii=False),
                    now,
                    decision_id,
                    user_id,
                ),
            )
            conn.execute(
                "DELETE FROM decision_scores WHERE decision_id = ? AND user_id = ?",
                (decision_id, user_id),
            )
            conn.execute(
                "DELETE FROM decision_options WHERE decision_id = ? AND user_id = ?",
                (decision_id, user_id),
            )
            conn.execute(
                "DELETE FROM decision_criteria WHERE decision_id = ? AND user_id = ?",
                (decision_id, user_id),
            )
            conn.execute(
                "DELETE FROM decision_parked WHERE decision_id = ? AND user_id = ?",
                (decision_id, user_id),
            )

            for idx, opt in enumerate(snapshot.get("options") or []):
                if not isinstance(opt, dict) or not opt.get("id"):
                    continue
                conn.execute(
                    """
                    INSERT INTO decision_options (
                        id, decision_id, user_id, title, summary, pros_json, cons_json,
                        status, gut_reaction, gut_note, sort_order, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(opt["id"]),
                        decision_id,
                        user_id,
                        str(opt.get("title") or ""),
                        str(opt.get("summary") or ""),
                        json.dumps(_clean_str_list(opt.get("pros") or [])),
                        json.dumps(_clean_str_list(opt.get("cons") or [])),
                        str(opt.get("status") or "active"),
                        str(opt.get("gut_reaction") or ""),
                        str(opt.get("gut_note") or ""),
                        int(opt.get("sort_order", idx)),
                        str(opt.get("created_at") or now),
                        str(opt.get("updated_at") or now),
                    ),
                )

            for idx, crit in enumerate(snapshot.get("criteria") or []):
                if not isinstance(crit, dict) or not crit.get("id"):
                    continue
                conn.execute(
                    """
                    INSERT INTO decision_criteria (
                        id, decision_id, user_id, name, description, weight,
                        is_dealbreaker, sort_order, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(crit["id"]),
                        decision_id,
                        user_id,
                        str(crit.get("name") or ""),
                        str(crit.get("description") or ""),
                        _clamp_int(crit.get("weight"), 1, 5, 3),
                        1 if crit.get("is_dealbreaker") else 0,
                        int(crit.get("sort_order", idx)),
                        str(crit.get("created_at") or now),
                        str(crit.get("updated_at") or now),
                    ),
                )

            for sc in snapshot.get("scores") or []:
                if not isinstance(sc, dict) or not sc.get("option_id") or not sc.get("criterion_id"):
                    continue
                conn.execute(
                    """
                    INSERT OR REPLACE INTO decision_scores (
                        decision_id, user_id, option_id, criterion_id, score,
                        dealbreaker_failed, note, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        decision_id,
                        user_id,
                        str(sc["option_id"]),
                        str(sc["criterion_id"]),
                        _clamp_int(sc.get("score"), 1, 5, 3),
                        1 if sc.get("dealbreaker_failed") else 0,
                        str(sc.get("note") or ""),
                        str(sc.get("updated_at") or now),
                    ),
                )

            for prk in snapshot.get("parked") or []:
                if not isinstance(prk, dict) or not prk.get("id"):
                    continue
                conn.execute(
                    """
                    INSERT INTO decision_parked (
                        id, decision_id, user_id, kind, text, resolved, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(prk["id"]),
                        decision_id,
                        user_id,
                        str(prk.get("kind") or "worry"),
                        str(prk.get("text") or ""),
                        1 if prk.get("resolved") else 0,
                        str(prk.get("created_at") or now),
                    ),
                )

        return self.get_decision_bundle(user_id, decision_id)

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

    # ── Options ──────────────────────────────────────────────────────────────

    def add_option(
        self,
        user_id: str,
        decision_id: str,
        *,
        title: str,
        summary: str = "",
        pros: list[str] | None = None,
        cons: list[str] | None = None,
    ) -> dict[str, Any] | None:
        clean_title = (title or "").strip()[:2000]
        if not clean_title:
            raise ValueError("Option title is required.")
        now = utc_now_iso()
        opt_id = new_id("opt")
        with self._connect() as conn:
            if not self._decision_exists(conn, user_id, decision_id):
                return None
            max_row = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) AS mx FROM decision_options WHERE decision_id = ?",
                (decision_id,),
            ).fetchone()
            sort_order = int(max_row["mx"]) + 1 if max_row else 0
            conn.execute(
                """
                INSERT INTO decision_options (
                    id, decision_id, user_id, title, summary, pros_json, cons_json,
                    status, gut_reaction, gut_note, sort_order, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'active', '', '', ?, ?, ?)
                """,
                (
                    opt_id,
                    decision_id,
                    user_id,
                    clean_title,
                    (summary or "").strip()[:2000],
                    json.dumps(_clean_str_list(pros or [])),
                    json.dumps(_clean_str_list(cons or [])),
                    sort_order,
                    now,
                    now,
                ),
            )
            self._touch_decision(conn, user_id, decision_id)
            row = conn.execute("SELECT * FROM decision_options WHERE id = ?", (opt_id,)).fetchone()
            assert row is not None
            return self._row_to_option(row)

    def update_option(
        self,
        user_id: str,
        decision_id: str,
        option_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM decision_options WHERE id = ? AND decision_id = ? AND user_id = ?",
                (option_id, decision_id, user_id),
            ).fetchone()
            if not row:
                return None
            cur = self._row_to_option(row)
            title = (
                str(updates["title"]).strip()[:2000]
                if "title" in updates and updates["title"] is not None
                else cur["title"]
            ) or cur["title"]
            summary = (
                str(updates["summary"]).strip()[:2000]
                if "summary" in updates and updates["summary"] is not None
                else cur["summary"]
            )
            pros = _clean_str_list(updates["pros"]) if "pros" in updates and updates["pros"] is not None else cur["pros"]
            cons = _clean_str_list(updates["cons"]) if "cons" in updates and updates["cons"] is not None else cur["cons"]
            status = cur["status"]
            if "status" in updates and updates["status"] is not None:
                cand = str(updates["status"]).strip().lower()
                if cand in VALID_OPTION_STATUSES:
                    status = cand
            gut_reaction = cur["gut_reaction"]
            if "gut_reaction" in updates and updates["gut_reaction"] is not None:
                cand_gut = str(updates["gut_reaction"]).strip().lower()
                if cand_gut in VALID_GUT_REACTIONS:
                    gut_reaction = cand_gut
            gut_note = (
                str(updates["gut_note"]).strip()[:300]
                if "gut_note" in updates and updates["gut_note"] is not None
                else cur["gut_note"]
            )
            now = utc_now_iso()
            conn.execute(
                """
                UPDATE decision_options
                   SET title = ?, summary = ?, pros_json = ?, cons_json = ?,
                       status = ?, gut_reaction = ?, gut_note = ?, updated_at = ?
                 WHERE id = ? AND decision_id = ? AND user_id = ?
                """,
                (
                    title,
                    summary,
                    json.dumps(pros),
                    json.dumps(cons),
                    status,
                    gut_reaction,
                    gut_note,
                    now,
                    option_id,
                    decision_id,
                    user_id,
                ),
            )
            self._touch_decision(conn, user_id, decision_id)
            updated = conn.execute("SELECT * FROM decision_options WHERE id = ?", (option_id,)).fetchone()
            assert updated is not None
            return self._row_to_option(updated)

    def delete_option(self, user_id: str, decision_id: str, option_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM decision_options WHERE id = ? AND decision_id = ? AND user_id = ?",
                (option_id, decision_id, user_id),
            )
            if cur.rowcount > 0:
                conn.execute(
                    """
                    UPDATE decisions SET chosen_option_id = ''
                     WHERE id = ? AND user_id = ? AND chosen_option_id = ?
                    """,
                    (decision_id, user_id, option_id),
                )
                self._touch_decision(conn, user_id, decision_id)
                return True
            return False

    # ── Criteria ─────────────────────────────────────────────────────────────

    def add_criterion(
        self,
        user_id: str,
        decision_id: str,
        *,
        name: str,
        description: str = "",
        weight: int = 3,
        is_dealbreaker: bool = False,
    ) -> dict[str, Any] | None:
        clean_name = (name or "").strip()[:400]
        if not clean_name:
            raise ValueError("Criterion name is required.")
        now = utc_now_iso()
        crit_id = new_id("crt")
        with self._connect() as conn:
            if not self._decision_exists(conn, user_id, decision_id):
                return None
            max_row = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) AS mx FROM decision_criteria WHERE decision_id = ?",
                (decision_id,),
            ).fetchone()
            sort_order = int(max_row["mx"]) + 1 if max_row else 0
            conn.execute(
                """
                INSERT INTO decision_criteria (
                    id, decision_id, user_id, name, description, weight,
                    is_dealbreaker, sort_order, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    crit_id,
                    decision_id,
                    user_id,
                    clean_name,
                    (description or "").strip()[:300],
                    _clamp_int(weight, 1, 5, 3),
                    1 if is_dealbreaker else 0,
                    sort_order,
                    now,
                    now,
                ),
            )
            conn.execute(
                "UPDATE decisions SET pairwise_completed_at = '', updated_at = ? WHERE id = ? AND user_id = ?",
                (now, decision_id, user_id),
            )
            row = conn.execute("SELECT * FROM decision_criteria WHERE id = ?", (crit_id,)).fetchone()
            assert row is not None
            return self._row_to_criterion(row)

    def update_criterion(
        self,
        user_id: str,
        decision_id: str,
        criterion_id: str,
        updates: dict[str, Any],
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM decision_criteria WHERE id = ? AND decision_id = ? AND user_id = ?",
                (criterion_id, decision_id, user_id),
            ).fetchone()
            if not row:
                return None
            cur = self._row_to_criterion(row)
            name = (
                str(updates["name"]).strip()[:400]
                if "name" in updates and updates["name"] is not None
                else cur["name"]
            ) or cur["name"]
            description = (
                str(updates["description"]).strip()[:300]
                if "description" in updates and updates["description"] is not None
                else cur["description"]
            )
            weight = (
                _clamp_int(updates["weight"], 1, 5, cur["weight"])
                if "weight" in updates and updates["weight"] is not None
                else cur["weight"]
            )
            is_dealbreaker = (
                bool(updates["is_dealbreaker"])
                if "is_dealbreaker" in updates and updates["is_dealbreaker"] is not None
                else cur["is_dealbreaker"]
            )
            now = utc_now_iso()
            conn.execute(
                """
                UPDATE decision_criteria
                   SET name = ?, description = ?, weight = ?, is_dealbreaker = ?, updated_at = ?
                 WHERE id = ? AND decision_id = ? AND user_id = ?
                """,
                (
                    name,
                    description,
                    weight,
                    1 if is_dealbreaker else 0,
                    now,
                    criterion_id,
                    decision_id,
                    user_id,
                ),
            )
            self._touch_decision(conn, user_id, decision_id)
            updated = conn.execute("SELECT * FROM decision_criteria WHERE id = ?", (criterion_id,)).fetchone()
            assert updated is not None
            return self._row_to_criterion(updated)

    def batch_update_criteria_weights(
        self,
        user_id: str,
        decision_id: str,
        weights_by_id: dict[str, int],
    ) -> list[dict[str, Any]]:
        now = utc_now_iso()
        with self._connect() as conn:
            if not self._decision_exists(conn, user_id, decision_id):
                return []
            for cid, w in weights_by_id.items():
                conn.execute(
                    """
                    UPDATE decision_criteria
                       SET weight = ?, updated_at = ?
                     WHERE id = ? AND decision_id = ? AND user_id = ?
                    """,
                    (_clamp_int(w, 1, 5, 3), now, cid, decision_id, user_id),
                )
            conn.execute(
                "UPDATE decisions SET pairwise_completed_at = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (now, now, decision_id, user_id),
            )
            rows = conn.execute(
                """
                SELECT * FROM decision_criteria
                 WHERE decision_id = ? AND user_id = ?
                 ORDER BY sort_order ASC, created_at ASC
                """,
                (decision_id, user_id),
            ).fetchall()
            return [self._row_to_criterion(r) for r in rows]

    def delete_criterion(self, user_id: str, decision_id: str, criterion_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM decision_criteria WHERE id = ? AND decision_id = ? AND user_id = ?",
                (criterion_id, decision_id, user_id),
            )
            if cur.rowcount > 0:
                conn.execute(
                    "UPDATE decisions SET pairwise_completed_at = '', updated_at = ? WHERE id = ? AND user_id = ?",
                    (utc_now_iso(), decision_id, user_id),
                )
                return True
            return False

    def clear_scores_for_criterion(self, user_id: str, decision_id: str, criterion_id: str) -> int:
        """Delete existing ratings for one criterion so Guided mode can re-rate it after clarification."""
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM decision_scores WHERE decision_id = ? AND criterion_id = ? AND user_id = ?",
                (decision_id, criterion_id, user_id),
            )
            if cur.rowcount > 0:
                self._touch_decision(conn, user_id, decision_id)
            return cur.rowcount

    # ── Scores ───────────────────────────────────────────────────────────────

    def upsert_score(
        self,
        user_id: str,
        decision_id: str,
        *,
        option_id: str,
        criterion_id: str,
        score: int,
        dealbreaker_failed: bool = False,
        note: str = "",
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        clamped = _clamp_int(score, 1, 5, 3)
        with self._connect() as conn:
            opt = conn.execute(
                "SELECT 1 FROM decision_options WHERE id = ? AND decision_id = ? AND user_id = ?",
                (option_id, decision_id, user_id),
            ).fetchone()
            crit = conn.execute(
                "SELECT 1 FROM decision_criteria WHERE id = ? AND decision_id = ? AND user_id = ?",
                (criterion_id, decision_id, user_id),
            ).fetchone()
            if not opt or not crit:
                return None
            conn.execute(
                """
                INSERT INTO decision_scores (
                    decision_id, user_id, option_id, criterion_id, score,
                    dealbreaker_failed, note, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(decision_id, option_id, criterion_id) DO UPDATE SET
                    score = excluded.score,
                    dealbreaker_failed = excluded.dealbreaker_failed,
                    note = excluded.note,
                    updated_at = excluded.updated_at
                """,
                (
                    decision_id,
                    user_id,
                    option_id,
                    criterion_id,
                    clamped,
                    1 if dealbreaker_failed else 0,
                    (note or "").strip()[:300],
                    now,
                ),
            )
            self._touch_decision(conn, user_id, decision_id)
            row = conn.execute(
                """
                SELECT * FROM decision_scores
                 WHERE decision_id = ? AND option_id = ? AND criterion_id = ?
                """,
                (decision_id, option_id, criterion_id),
            ).fetchone()
            assert row is not None
            return self._row_to_score(row)

    # ── Parked Thoughts (Worries Jar) ────────────────────────────────────────

    def add_parked(
        self,
        user_id: str,
        decision_id: str,
        *,
        text: str,
        kind: str = "worry",
    ) -> dict[str, Any] | None:
        clean_text = (text or "").strip()[:400]
        if not clean_text:
            raise ValueError("Parked thought text is required.")
        clean_kind = kind.strip().lower() if kind and kind.strip().lower() in VALID_PARKED_KINDS else "worry"
        now = utc_now_iso()
        pid = new_id("prk")
        with self._connect() as conn:
            if not self._decision_exists(conn, user_id, decision_id):
                return None
            conn.execute(
                """
                INSERT INTO decision_parked (id, decision_id, user_id, kind, text, resolved, created_at)
                VALUES (?, ?, ?, ?, ?, 0, ?)
                """,
                (pid, decision_id, user_id, clean_kind, clean_text, now),
            )
            self._touch_decision(conn, user_id, decision_id)
            row = conn.execute("SELECT * FROM decision_parked WHERE id = ?", (pid,)).fetchone()
            assert row is not None
            return self._row_to_parked(row)

    def update_parked(
        self,
        user_id: str,
        decision_id: str,
        parked_id: str,
        *,
        resolved: bool | None = None,
        text: str | None = None,
        kind: str | None = None,
    ) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM decision_parked WHERE id = ? AND decision_id = ? AND user_id = ?",
                (parked_id, decision_id, user_id),
            ).fetchone()
            if not row:
                return None
            cur = self._row_to_parked(row)
            new_res = cur["resolved"] if resolved is None else bool(resolved)
            new_text = cur["text"] if text is None else (text.strip()[:400] or cur["text"])
            new_kind = cur["kind"]
            if kind is not None and kind.strip().lower() in VALID_PARKED_KINDS:
                new_kind = kind.strip().lower()
            conn.execute(
                """
                UPDATE decision_parked
                   SET resolved = ?, text = ?, kind = ?
                 WHERE id = ? AND decision_id = ? AND user_id = ?
                """,
                (1 if new_res else 0, new_text, new_kind, parked_id, decision_id, user_id),
            )
            self._touch_decision(conn, user_id, decision_id)
            updated = conn.execute("SELECT * FROM decision_parked WHERE id = ?", (parked_id,)).fetchone()
            assert updated is not None
            return self._row_to_parked(updated)

    def delete_parked(self, user_id: str, decision_id: str, parked_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM decision_parked WHERE id = ? AND decision_id = ? AND user_id = ?",
                (parked_id, decision_id, user_id),
            )
            if cur.rowcount > 0:
                conn.execute(
                    "UPDATE decisions SET pairwise_completed_at = '', updated_at = ? WHERE id = ? AND user_id = ?",
                    (utc_now_iso(), decision_id, user_id),
                )
                return True
            return False

    # ── Outcomes & Calibration ───────────────────────────────────────────────

    def add_outcome(
        self,
        user_id: str,
        decision_id: str,
        *,
        outcome_rating: str,
        worry_happened: str,
        takeaway: str = "",
    ) -> dict[str, Any] | None:
        rating = outcome_rating.strip().lower()
        worry = worry_happened.strip().lower()
        if rating not in VALID_OUTCOME_RATINGS:
            raise ValueError("Invalid outcome rating.")
        if worry not in VALID_WORRY_HAPPENED:
            raise ValueError("Invalid worry outcome.")
        now = utc_now_iso()
        oid = new_id("out")
        with self._connect() as conn:
            if not self._decision_exists(conn, user_id, decision_id):
                return None
            conn.execute(
                """
                INSERT INTO decision_outcomes (
                    id, decision_id, user_id, outcome_rating, worry_happened, takeaway, reviewed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (oid, decision_id, user_id, rating, worry, (takeaway or "").strip()[:1000], now),
            )
            self._touch_decision(conn, user_id, decision_id)
            row = conn.execute("SELECT * FROM decision_outcomes WHERE id = ?", (oid,)).fetchone()
            assert row is not None
            return dict(row)

    def list_all_outcomes(self, user_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT o.*, d.title AS decision_title, d.mode AS decision_mode,
                       d.decision_reason, d.decided_at
                  FROM decision_outcomes o
                  JOIN decisions d ON d.id = o.decision_id
                 WHERE o.user_id = ?
                 ORDER BY o.reviewed_at DESC
                """,
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    # ── Advisor Threads, Messages, Proposals & Usage ─────────────────────────

    def list_threads(self, user_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM advisor_threads
                 WHERE user_id = ?
                 ORDER BY updated_at DESC
                 LIMIT 50
                """,
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def create_thread(self, user_id: str, title: str = "AI Adviser", decision_id: str = "") -> dict[str, Any]:
        now = utc_now_iso()
        tid = new_id("thr")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO advisor_threads (id, user_id, decision_id, title, conversation_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, '', ?, ?)
                """,
                (tid, user_id, (decision_id or "").strip(), (title or "AI Adviser").strip()[:80], now, now),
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
            return dict(row) if row else None

    def update_thread(
        self,
        user_id: str,
        thread_id: str,
        *,
        title: str | None = None,
        conversation_id: str | None = None,
        decision_id: str | None = None,
    ) -> dict[str, Any] | None:
        cur = self.get_thread(user_id, thread_id)
        if not cur:
            return None
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE advisor_threads
                   SET title = ?, conversation_id = ?, decision_id = ?, updated_at = ?
                 WHERE id = ? AND user_id = ?
                """,
                (
                    cur["title"] if title is None else (title.strip()[:80] or cur["title"]),
                    cur["conversation_id"] if conversation_id is None else conversation_id.strip(),
                    cur["decision_id"] if decision_id is None else decision_id.strip(),
                    now,
                    thread_id,
                    user_id,
                ),
            )
        return self.get_thread(user_id, thread_id)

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
        now = utc_now_iso()
        mid = new_id("msg")
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO advisor_messages (id, thread_id, user_id, role, content, steps_json, model, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mid, thread_id, user_id, role, content, json.dumps(steps or []), model, now),
            )
            conn.execute(
                "UPDATE advisor_threads SET updated_at = ? WHERE id = ? AND user_id = ?",
                (now, thread_id, user_id),
            )
            row = conn.execute("SELECT * FROM advisor_messages WHERE id = ?", (mid,)).fetchone()
            assert row is not None
            out = dict(row)
            out["steps"] = _loads_json(out.pop("steps_json", "[]"), [])
            return out

    def list_messages(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM advisor_messages
                 WHERE thread_id = ? AND user_id = ?
                 ORDER BY created_at ASC
                """,
                (thread_id, user_id),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["steps"] = _loads_json(d.pop("steps_json", "[]"), [])
                out.append(d)
            return out

    def create_proposals(
        self,
        user_id: str,
        thread_id: str,
        message_id: str,
        raw_proposals: list[dict[str, Any]],
        *,
        decision_id: str = "",
    ) -> list[dict[str, Any]]:
        now = utc_now_iso()
        saved: list[dict[str, Any]] = []
        with self._connect() as conn:
            for item in raw_proposals:
                if not isinstance(item, dict):
                    continue
                action = str(item.get("action") or item.get("action_type") or "").strip()[:64]
                if not action:
                    continue
                pid = str(item.get("id") or "").strip() or new_id("prp")
                title = str(item.get("title") or action.replace("_", " ").title()).strip()[:160]
                summary = str(item.get("summary") or "").strip()[:400]
                payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
                meta = item.get("meta") if isinstance(item.get("meta"), dict) else {"v": 1}
                target_dec = str(payload.get("decision_id") or decision_id or "").strip()
                conn.execute(
                    """
                    INSERT INTO advisor_proposals (
                        id, thread_id, message_id, user_id, decision_id, action_type,
                        title, summary, payload_json, status, applied_result_json,
                        undo_payload_json, meta_json, applied_at, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', '{}', 'null', ?, '', ?, ?)
                    """,
                    (
                        pid,
                        thread_id,
                        message_id,
                        user_id,
                        target_dec,
                        action,
                        title,
                        summary,
                        json.dumps(payload, ensure_ascii=False),
                        json.dumps(meta, ensure_ascii=False),
                        now,
                        now,
                    ),
                )
                row = conn.execute("SELECT * FROM advisor_proposals WHERE id = ?", (pid,)).fetchone()
                if row:
                    saved.append(self._row_to_proposal(row))
        return saved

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

    def list_proposals(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM advisor_proposals
                 WHERE thread_id = ? AND user_id = ?
                 ORDER BY created_at ASC
                """,
                (thread_id, user_id),
            ).fetchall()
            return [self._row_to_proposal(r) for r in rows]

    def get_proposal(self, user_id: str, proposal_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_proposals WHERE id = ? AND user_id = ?",
                (proposal_id, user_id),
            ).fetchone()
            return self._row_to_proposal(row) if row else None

    def mark_proposal(
        self,
        user_id: str,
        proposal_id: str,
        status: str,
        applied_result: dict[str, Any],
        *,
        undo_payload: dict[str, Any] | None = None,
        meta: dict[str, Any] | None = None,
        applied_at: str | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT undo_payload_json, meta_json, applied_at FROM advisor_proposals WHERE id = ? AND user_id = ?",
                (proposal_id, user_id),
            ).fetchone()
            if not existing:
                return None
            next_undo_json = (
                json.dumps(undo_payload, ensure_ascii=False)
                if undo_payload is not None
                else (existing["undo_payload_json"] if status == "applied" else "null")
            )
            next_meta_json = (
                json.dumps(meta, ensure_ascii=False)
                if meta is not None
                else str(existing["meta_json"] or "{}")
            )
            next_applied_at = (
                applied_at
                if applied_at is not None
                else str(existing["applied_at"] or "")
            )
            conn.execute(
                """
                UPDATE advisor_proposals
                   SET status = ?, applied_result_json = ?, undo_payload_json = ?,
                       meta_json = ?, applied_at = ?, updated_at = ?
                 WHERE id = ? AND user_id = ?
                """,
                (
                    status,
                    json.dumps(applied_result or {}, ensure_ascii=False),
                    next_undo_json,
                    next_meta_json,
                    next_applied_at,
                    now,
                    proposal_id,
                    user_id,
                ),
            )
            row = conn.execute("SELECT * FROM advisor_proposals WHERE id = ?", (proposal_id,)).fetchone()
            return self._row_to_proposal(row) if row else None

    def record_usage(
        self,
        user_id: str,
        *,
        workflow: str,
        model: str,
        auth_mode: str,
        usage: dict[str, Any] | None,
    ) -> None:
        u = usage or {}
        in_tok = int(u.get("input_tokens") or 0)
        out_tok = int(u.get("output_tokens") or 0)
        tot_tok = int(u.get("total_tokens") or (in_tok + out_tok))
        raw_usd = u.get("est_usd") if u.get("est_usd") is not None else u.get("estimated_usd")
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
                    input_tokens, output_tokens, total_tokens, est_usd, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (new_id("usg"), user_id, workflow, model, auth_mode, in_tok, out_tok, tot_tok, est_usd, utc_now_iso()),
            )

    def monthly_usage(self, user_id: str | None = None) -> dict[str, Any]:
        month_prefix = datetime.now(UTC).strftime("%Y-%m")
        usd_expr = (
            "COALESCE(SUM("
            "CASE WHEN est_usd > 0 THEN est_usd "
            "ELSE ((input_tokens * 1.25 + output_tokens * 5.0) / 1000000.0) END"
            "), 0.0)"
        )
        with self._connect() as conn:
            if user_id is None:
                row = conn.execute(
                    f"""
                    SELECT COALESCE(SUM(total_tokens), 0) AS s, {usd_expr} AS u
                    FROM usage_events WHERE created_at LIKE ?
                    """,
                    (f"{month_prefix}%",),
                ).fetchone()
            else:
                row = conn.execute(
                    f"""
                    SELECT COALESCE(SUM(total_tokens), 0) AS s, {usd_expr} AS u
                    FROM usage_events WHERE user_id = ? AND created_at LIKE ?
                    """,
                    (user_id, f"{month_prefix}%"),
                ).fetchone()
            return {
                "total_tokens": int(row["s"] or 0) if row else 0,
                "total_usd": round(float(row["u"] or 0.0), 4) if row else 0.0,
            }

    def monthly_token_usage(self, user_id: str | None) -> int:
        return int(self.monthly_usage(user_id)["total_tokens"])
