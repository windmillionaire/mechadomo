"""Advisor threads, messages, structured proposals, and AI usage persistence."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from app.db.schema import BaseDecisionsDB, _loads_json, new_id, utc_now_iso


class AdvisorMixin(BaseDecisionsDB):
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
                raw_payload = item.get("payload")
                payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
                raw_meta = item.get("meta")
                meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {"v": 1}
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
