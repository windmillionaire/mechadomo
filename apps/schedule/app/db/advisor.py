"""AI Advisor threads, messages, proposals, and usage DB mixin."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

from app.db.schema import BaseScheduleDB, _loads_json, new_id, utc_now_iso
from toolbox_core.proposals import ProposalError, normalize_proposal


class AdvisorMixin(BaseScheduleDB):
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
        raw_meta = raw_env.get("meta")
        meta: dict[str, Any] = dict(raw_meta) if isinstance(raw_meta, dict) else {}
        raw_undo = raw_env.get("undo_payload")
        undo_payload: dict[str, Any] = dict(raw_undo) if isinstance(raw_undo, dict) else {}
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
            "meta": meta,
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
                    raw_meta = raw.get("meta")
                    fallback_meta: dict[str, Any] = dict(raw_meta) if isinstance(raw_meta, dict) else {}
                    env = {
                        "id": str(raw.get("id") or new_id("prp")),
                        "title": str(raw.get("title") or action_fallback or "Schedule update").strip()[:200],
                        "action": action_fallback,
                        "summary": str(raw.get("summary") or "").strip()[:500],
                        "payload": raw.get("payload") if isinstance(raw.get("payload"), dict) else {},
                        "undo_payload": {},
                        "status": "pending",
                        "applied_at": None,
                        "meta": fallback_meta,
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
