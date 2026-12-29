from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

from app.db.base import FocusDBBase
from app.db.schema import _loads_json, new_id, utc_now_iso


class AdvisorUsageMixin(FocusDBBase):
    """AI Advisor threads, messages, proposals, and monthly token/USD usage tracking."""

    def create_thread(self, user_id: str, title: str = "Advisor") -> dict[str, Any]:
        now = utc_now_iso()
        tid = new_id("thr")
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO coach_threads (id, user_id, title, conversation_id, created_at, updated_at) VALUES (?, ?, ?, '', ?, ?)",
                (tid, user_id, title.strip()[:80] or "Advisor", now, now),
            )
            row = conn.execute("SELECT * FROM coach_threads WHERE id = ?", (tid,)).fetchone()
            assert row is not None
            return dict(row)

    def list_threads(self, user_id: str, limit: int = 30) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM coach_threads WHERE user_id = ? ORDER BY updated_at DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_thread(self, user_id: str, thread_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM coach_threads WHERE id = ? AND user_id = ?",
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
    ) -> None:
        cols: list[str] = ["updated_at = ?"]
        vals: list[Any] = [utc_now_iso()]
        if title is not None:
            cols.append("title = ?")
            vals.append(title.strip()[:80])
        if conversation_id is not None:
            cols.append("conversation_id = ?")
            vals.append(conversation_id)
        vals.extend([thread_id, user_id])
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE coach_threads SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals)

    def delete_thread(self, user_id: str, thread_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM coach_threads WHERE id = ? AND user_id = ?",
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
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO coach_messages (id, thread_id, user_id, role, content, steps_json, model, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (mid, thread_id, user_id, role, content, json.dumps(steps or []), model, now),
            )
            conn.execute("UPDATE coach_threads SET updated_at = ? WHERE id = ?", (now, thread_id))
            row = conn.execute("SELECT * FROM coach_messages WHERE id = ?", (mid,)).fetchone()
            assert row is not None
            d = dict(row)
            d["steps"] = _loads_json(d.pop("steps_json", "[]"), [])
            return d

    def list_messages(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM coach_messages WHERE user_id = ? AND thread_id = ? ORDER BY created_at ASC",
                (user_id, thread_id),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["steps"] = _loads_json(d.pop("steps_json", "[]"), [])
                out.append(d)
            return out

    @staticmethod
    def _row_to_proposal(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        action = str(d.get("action_type") or "").strip()
        d["action"] = action
        d["action_type"] = action
        d["payload"] = _loads_json(d.pop("payload_json", "{}"), {})
        d["applied_result"] = _loads_json(d.pop("applied_result_json", "{}"), {})
        raw_undo = d.pop("undo_payload_json", "")
        d["undo_payload"] = _loads_json(raw_undo, None) if raw_undo else None
        meta = _loads_json(d.pop("meta_json", "{}"), {})
        d["meta"] = meta if isinstance(meta, dict) else {}
        applied_at = str(d.get("applied_at") or "").strip()
        d["applied_at"] = applied_at or None
        return d

    def create_proposals(
        self,
        user_id: str,
        thread_id: str,
        message_id: str,
        proposals: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        now = utc_now_iso()
        saved: list[dict[str, Any]] = []
        with self._lock, self._connect() as conn:
            for item in proposals:
                raw_pid = str(item.get("id") or "").strip()
                pid = (
                    raw_pid
                    if raw_pid
                    and not conn.execute("SELECT 1 FROM coach_proposals WHERE id = ?", (raw_pid,)).fetchone()
                    else new_id("prp")
                )
                action_type = str(item.get("action") or item.get("action_type") or "start_experiment").strip()
                title = str(item.get("title") or "Suggested experiment").strip()[:140]
                summary = str(item.get("summary") or "").strip()[:360]
                payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
                undo_payload = item.get("undo_payload")
                undo_json = json.dumps(undo_payload) if undo_payload is not None else ""
                meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
                status = str(item.get("status") or "pending").strip() or "pending"
                applied_at = str(item.get("applied_at") or "").strip()
                conn.execute(
                    """
                    INSERT INTO coach_proposals (
                        id, thread_id, message_id, user_id, action_type, title, summary,
                        payload_json, status, applied_result_json,
                        undo_payload_json, meta_json, applied_at, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        thread_id,
                        message_id,
                        user_id,
                        action_type,
                        title,
                        summary,
                        json.dumps(payload),
                        status,
                        undo_json,
                        json.dumps(meta),
                        applied_at,
                        now,
                        now,
                    ),
                )
                row = conn.execute("SELECT * FROM coach_proposals WHERE id = ?", (pid,)).fetchone()
                if row:
                    saved.append(self._row_to_proposal(row))
        return saved

    def list_proposals(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM coach_proposals WHERE user_id = ? AND thread_id = ? ORDER BY created_at ASC",
                (user_id, thread_id),
            ).fetchall()
            return [self._row_to_proposal(r) for r in rows]

    def get_proposal(self, user_id: str, proposal_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM coach_proposals WHERE id = ? AND user_id = ?",
                (proposal_id, user_id),
            ).fetchone()
            if not row:
                return None
            return self._row_to_proposal(row)

    def mark_proposal(
        self,
        user_id: str,
        proposal_id: str,
        status: str,
        applied_result: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE coach_proposals SET status = ?, applied_result_json = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (status, json.dumps(applied_result or {}), now, proposal_id, user_id),
            )
        return self.get_proposal(user_id, proposal_id)

    def update_proposal_envelope(
        self,
        user_id: str,
        proposal_id: str,
        envelope: dict[str, Any],
        *,
        applied_result: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        undo_payload = envelope.get("undo_payload")
        undo_json = json.dumps(undo_payload) if undo_payload is not None else ""
        meta = envelope.get("meta") if isinstance(envelope.get("meta"), dict) else {}
        status = str(envelope.get("status") or "pending").strip() or "pending"
        applied_at = str(envelope.get("applied_at") or "").strip()
        with self._lock, self._connect() as conn:
            if applied_result is not None:
                conn.execute(
                    """
                    UPDATE coach_proposals
                    SET status = ?, applied_result_json = ?, undo_payload_json = ?,
                        meta_json = ?, applied_at = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (
                        status,
                        json.dumps(applied_result),
                        undo_json,
                        json.dumps(meta),
                        applied_at,
                        now,
                        proposal_id,
                        user_id,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE coach_proposals
                    SET status = ?, undo_payload_json = ?,
                        meta_json = ?, applied_at = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (
                        status,
                        undo_json,
                        json.dumps(meta),
                        applied_at,
                        now,
                        proposal_id,
                        user_id,
                    ),
                )
        return self.get_proposal(user_id, proposal_id)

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
        cached = int(u.get("cached_tokens") or 0)
        raw_usd = u.get("est_usd") if u.get("est_usd") is not None else u.get("estimated_usd")
        est_usd = (
            round(float(raw_usd), 5)
            if raw_usd is not None
            else round(((max(0, in_tok - cached) * 1.25 + cached * 0.30 + out_tok * 5.0) / 1_000_000), 5)
        )
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO usage_events (
                    id, user_id, workflow, model, auth_mode,
                    input_tokens, output_tokens, cached_tokens, est_usd, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id("usg"),
                    user_id,
                    workflow,
                    model,
                    auth_mode,
                    in_tok,
                    out_tok,
                    cached,
                    est_usd,
                    utc_now_iso(),
                ),
            )

    def monthly_usage(self, user_id: str | None = None) -> dict[str, Any]:
        month_prefix = datetime.now(UTC).strftime("%Y-%m")
        usd_expr = (
            "COALESCE(SUM("
            "CASE WHEN est_usd > 0 THEN est_usd "
            "ELSE ((MAX(0, input_tokens - cached_tokens) * 1.25 + cached_tokens * 0.30 + output_tokens * 5.0) / 1000000.0) END"
            "), 0.0)"
        )
        with self._lock, self._connect() as conn:
            if user_id:
                row = conn.execute(
                    f"""
                    SELECT COALESCE(SUM(input_tokens + output_tokens), 0) AS total_tokens,
                           {usd_expr} AS total_usd
                    FROM usage_events
                    WHERE user_id = ? AND auth_mode = 'api_key' AND created_at LIKE ?
                    """,
                    (user_id, f"{month_prefix}%"),
                ).fetchone()
            else:
                row = conn.execute(
                    f"""
                    SELECT COALESCE(SUM(input_tokens + output_tokens), 0) AS total_tokens,
                           {usd_expr} AS total_usd
                    FROM usage_events
                    WHERE auth_mode = 'api_key' AND created_at LIKE ?
                    """,
                    (f"{month_prefix}%",),
                ).fetchone()
            return {
                "total_tokens": int(row["total_tokens"] or 0) if row else 0,
                "total_usd": round(float(row["total_usd"] or 0.0), 4) if row else 0.0,
            }

    def monthly_token_usage(self, user_id: str | None = None) -> int:
        return int(self.monthly_usage(user_id)["total_tokens"])
