"""Chat turns, per-speaker agent sessions, uploads, usage billing, and pending plan updates."""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from app.db.base import DatabaseBase
from app.db.schema import _norm_email, current_month_prefix, estimate_turn_cost_usd, utc_now


class TurnsMixin(DatabaseBase):
    # ── Shared Chat Turns & Per-Speaker Agent Sessions ───────────────────

    def list_turns(self, trip_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM turns WHERE trip_id = ? ORDER BY seq ASC, created_at ASC",
                (trip_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["attachments"] = json.loads(d.pop("attachments_json") or "[]")
                d["steps"] = json.loads(d.pop("steps_json") or "[]")
                out.append(d)
            return out

    def create_turn(
        self,
        *,
        trip_id: str,
        user_id: str,
        user_email: str,
        user_name: str,
        auth_mode: str,
        stage_context: str,
        user_prompt: str,
        attachments: list[str],
        model: str,
        effort: str,
    ) -> dict[str, Any]:
        turn_id = uuid.uuid4().hex[:12]
        now = utc_now()
        with self.transaction() as conn:
            max_seq = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) FROM turns WHERE trip_id = ?",
                (trip_id,),
            ).fetchone()[0]
            seq = int(max_seq) + 1
            conn.execute(
                """
                INSERT INTO turns (
                    id, trip_id, seq, user_id, user_email, user_name, auth_mode, stage_context,
                    user_prompt, attachments_json, model, effort, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'RUNNING', ?)
                """,
                (
                    turn_id,
                    trip_id,
                    seq,
                    user_id,
                    _norm_email(user_email),
                    user_name.strip(),
                    auth_mode,
                    stage_context,
                    user_prompt,
                    json.dumps(attachments),
                    model,
                    effort,
                    now,
                ),
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute("SELECT * FROM turns WHERE id = ?", (turn_id,)).fetchone()
            d = dict(row)
            d["attachments"] = attachments
            d["steps"] = []
            return d

    def finish_turn(
        self,
        turn_id: str,
        *,
        status: str,
        response_md: str,
        steps: list[dict[str, Any]],
        error: str = "",
        input_tokens: int = 0,
        output_tokens: int = 0,
        thinking_tokens: int = 0,
        cache_read_tokens: int = 0,
        duration_seconds: float = 0.0,
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE turns
                SET status = ?, response_md = ?, steps_json = ?, error = ?,
                    input_tokens = ?, output_tokens = ?, thinking_tokens = ?,
                    cache_read_tokens = ?, duration_seconds = ?
                WHERE id = ?
                """,
                (
                    status,
                    response_md,
                    json.dumps(steps),
                    error,
                    input_tokens,
                    output_tokens,
                    thinking_tokens,
                    cache_read_tokens,
                    duration_seconds,
                    turn_id,
                ),
            )

    def get_agent_session(self, trip_id: str, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM trip_agent_sessions WHERE trip_id = ? AND user_id = ?",
                (trip_id, user_id),
            ).fetchone()
            return dict(row) if row else None

    def upsert_agent_session(
        self,
        trip_id: str,
        user_id: str,
        *,
        agy_conversation_id: str,
        last_synced_seq: int,
    ) -> None:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO trip_agent_sessions (trip_id, user_id, agy_conversation_id, last_synced_seq, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(trip_id, user_id) DO UPDATE SET
                    agy_conversation_id = excluded.agy_conversation_id,
                    last_synced_seq = excluded.last_synced_seq,
                    updated_at = excluded.updated_at
                """,
                (trip_id, user_id, agy_conversation_id, last_synced_seq, now),
            )

    def turns_after_seq(self, trip_id: str, after_seq: int, *, exclude_turn_id: str = "") -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT seq, user_name, user_email, stage_context, user_prompt, response_md, status
                FROM turns
                WHERE trip_id = ? AND seq > ? AND id != ?
                ORDER BY seq ASC
                """,
                (trip_id, after_seq, exclude_turn_id),
            ).fetchall()
            return [dict(r) for r in rows]

    def session_token_totals(
        self,
        trip_id: str,
        user_id: str,
        *,
        exclude_turn_id: str = "",
    ) -> dict[str, int]:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(thinking_tokens), 0) AS thinking_tokens,
                    COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens
                FROM turns
                WHERE trip_id = ? AND user_id = ? AND id != ?
                """,
                (trip_id, user_id, exclude_turn_id),
            ).fetchone()
            return {
                "input_tokens": int(row["input_tokens"]),
                "output_tokens": int(row["output_tokens"]),
                "thinking_tokens": int(row["thinking_tokens"]),
                "cache_read_tokens": int(row["cache_read_tokens"]),
            }

    # ── Uploads ──────────────────────────────────────────────────────────

    def add_upload(
        self,
        *,
        trip_id: str,
        uploaded_by_email: str,
        uploaded_by_name: str,
        filename: str,
        original_name: str,
        mime_type: str,
        size_bytes: int,
        offline_include: bool = False,
    ) -> dict[str, Any]:
        upload_id = uuid.uuid4().hex[:12]
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO uploads (
                    id, trip_id, uploaded_by_email, uploaded_by_name,
                    filename, original_name, mime_type, size_bytes, offline_include, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    upload_id,
                    trip_id,
                    _norm_email(uploaded_by_email),
                    uploaded_by_name.strip(),
                    filename,
                    original_name,
                    mime_type,
                    size_bytes,
                    1 if offline_include else 0,
                    now,
                ),
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute("SELECT * FROM uploads WHERE id = ?", (upload_id,)).fetchone()
            d = dict(row)
            d["offline_include"] = bool(d["offline_include"])
            return d

    def list_uploads(self, trip_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM uploads WHERE trip_id = ? ORDER BY created_at DESC",
                (trip_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["offline_include"] = bool(d["offline_include"])
                out.append(d)
            return out

    def set_upload_offline(self, trip_id: str, upload_id: str, offline_include: bool) -> dict[str, Any] | None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE uploads SET offline_include = ? WHERE id = ? AND trip_id = ?",
                (1 if offline_include else 0, upload_id, trip_id),
            )
            row = conn.execute(
                "SELECT * FROM uploads WHERE id = ? AND trip_id = ?",
                (upload_id, trip_id),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["offline_include"] = bool(d["offline_include"])
            return d

    def get_upload(self, trip_id: str, upload_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM uploads WHERE id = ? AND trip_id = ?",
                (upload_id, trip_id),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["offline_include"] = bool(d["offline_include"])
            return d

    def delete_upload(self, upload_id: str, trip_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM uploads WHERE id = ? AND trip_id = ?",
                (upload_id, trip_id),
            ).fetchone()
            if not row:
                return None
            conn.execute("DELETE FROM uploads WHERE id = ?", (upload_id,))
            return dict(row)

    # ── Usage & Billing Summary ──────────────────────────────────────────

    def user_monthly_usage(self, user_id: str, month_prefix: str | None = None) -> dict[str, Any]:
        prefix = (month_prefix or current_month_prefix()) + "%"
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    model,
                    auth_mode,
                    COUNT(id) AS turns,
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(thinking_tokens), 0) AS thinking_tokens,
                    COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens
                FROM turns
                WHERE user_id = ? AND created_at LIKE ?
                GROUP BY model, auth_mode
                """,
                (user_id, prefix),
            ).fetchall()
            out: dict[str, Any] = {
                "turns": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "thinking_tokens": 0,
                "cache_read_tokens": 0,
                "estimated_cost_usd": 0.0,
            }
            for r in rows:
                inp = int(r["input_tokens"])
                out_tok = int(r["output_tokens"])
                th = int(r["thinking_tokens"])
                cache = int(r["cache_read_tokens"])
                out["turns"] += int(r["turns"])
                out["input_tokens"] += inp
                out["output_tokens"] += out_tok
                out["thinking_tokens"] += th
                out["cache_read_tokens"] += cache
                if r["auth_mode"] == "api_key":
                    out["estimated_cost_usd"] += estimate_turn_cost_usd(r["model"], inp, out_tok, cache)
            out["estimated_cost_usd"] = round(out["estimated_cost_usd"], 4)
            return out

    def app_monthly_api_usage(self, month_prefix: str | None = None) -> dict[str, Any]:
        prefix = (month_prefix or current_month_prefix()) + "%"
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    model,
                    COUNT(id) AS turns,
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(thinking_tokens), 0) AS thinking_tokens,
                    COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens
                FROM turns
                WHERE auth_mode = 'api_key' AND created_at LIKE ?
                GROUP BY model
                """,
                (prefix,),
            ).fetchall()
            out: dict[str, Any] = {
                "turns": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "thinking_tokens": 0,
                "cache_read_tokens": 0,
                "estimated_cost_usd": 0.0,
            }
            for r in rows:
                inp = int(r["input_tokens"])
                out_tok = int(r["output_tokens"])
                th = int(r["thinking_tokens"])
                cache = int(r["cache_read_tokens"])
                out["turns"] += int(r["turns"])
                out["input_tokens"] += inp
                out["output_tokens"] += out_tok
                out["thinking_tokens"] += th
                out["cache_read_tokens"] += cache
                out["estimated_cost_usd"] += estimate_turn_cost_usd(r["model"], inp, out_tok, cache)
            out["estimated_cost_usd"] = round(out["estimated_cost_usd"], 4)
            return out

    def all_users_monthly_usage(self, month_prefix: str | None = None) -> list[dict[str, Any]]:
        prefix = (month_prefix or current_month_prefix()) + "%"
        with self.connect() as conn:
            users = conn.execute(
                "SELECT id, email, name, role FROM users ORDER BY role ASC, email ASC"
            ).fetchall()
            by_user: dict[str, dict[str, Any]] = {
                u["id"]: {
                    "id": u["id"],
                    "email": u["email"],
                    "name": u["name"],
                    "role": u["role"],
                    "turns": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "thinking_tokens": 0,
                    "cache_read_tokens": 0,
                    "estimated_cost_usd": 0.0,
                }
                for u in users
            }
            rows = conn.execute(
                """
                SELECT
                    user_id,
                    model,
                    auth_mode,
                    COUNT(id) AS turns,
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(thinking_tokens), 0) AS thinking_tokens,
                    COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens
                FROM turns
                WHERE created_at LIKE ?
                GROUP BY user_id, model, auth_mode
                """,
                (prefix,),
            ).fetchall()
            for r in rows:
                entry = by_user.get(r["user_id"])
                if not entry:
                    continue
                inp = int(r["input_tokens"])
                out = int(r["output_tokens"])
                th = int(r["thinking_tokens"])
                cache = int(r["cache_read_tokens"])
                entry["turns"] += int(r["turns"])
                entry["input_tokens"] += inp
                entry["output_tokens"] += out
                entry["thinking_tokens"] += th
                entry["cache_read_tokens"] += cache
                if r["auth_mode"] == "api_key":
                    entry["estimated_cost_usd"] += estimate_turn_cost_usd(r["model"], inp, out, cache)
            result = list(by_user.values())
            for entry in result:
                entry["estimated_cost_usd"] = round(entry["estimated_cost_usd"], 2)
            return result

    # ── Pending Plan Updates (Member Confirmations Awaiting Admin Approval) ──

    def _hydrate_pending_update(self, row: sqlite3.Row) -> dict[str, Any]:
        rec = dict(row)
        rec["payload"] = json.loads(rec.pop("payload_json") or "{}")
        return rec

    def list_pending_plan_updates(self, trip_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM pending_plan_updates
                WHERE trip_id = ? AND status = 'pending'
                ORDER BY created_at ASC
                """,
                (trip_id,),
            ).fetchall()
            return [self._hydrate_pending_update(r) for r in rows]

    def get_pending_plan_update(self, trip_id: str, update_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM pending_plan_updates WHERE id = ? AND trip_id = ?",
                (update_id, trip_id),
            ).fetchone()
            return self._hydrate_pending_update(row) if row else None

    def create_pending_plan_update(
        self,
        *,
        trip_id: str,
        turn_id: str = "",
        proposed_by_email: str,
        proposed_by_name: str = "",
        summary: str = "",
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        uid = uuid.uuid4().hex[:12]
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO pending_plan_updates (
                    id, trip_id, turn_id, proposed_by_email, proposed_by_name,
                    summary, payload_json, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    uid,
                    trip_id,
                    (turn_id or "").strip(),
                    _norm_email(proposed_by_email),
                    (proposed_by_name or "").strip(),
                    (summary or "").strip()[:240],
                    json.dumps(payload, ensure_ascii=False),
                    now,
                ),
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute("SELECT * FROM pending_plan_updates WHERE id = ?", (uid,)).fetchone()
            return self._hydrate_pending_update(row)

    def resolve_pending_plan_update(
        self,
        trip_id: str,
        update_id: str,
        *,
        status: str,
        resolved_by_email: str,
    ) -> bool:
        clean_status = status if status in {"approved", "dismissed"} else "dismissed"
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                UPDATE pending_plan_updates
                SET status = ?, resolved_at = ?, resolved_by_email = ?
                WHERE id = ? AND trip_id = ? AND status = 'pending'
                """,
                (clean_status, now, _norm_email(resolved_by_email), update_id, trip_id),
            )
            if cur.rowcount > 0:
                conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
                return True
            return False
