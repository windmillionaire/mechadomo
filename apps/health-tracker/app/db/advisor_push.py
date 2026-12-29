"""Advisor threads, messages, proposals, weekly reviews, and Web Push persistence."""

from __future__ import annotations

from typing import Any

from app.db.schema import (
    BaseDatabase,
    _json_dumps,
    _json_loads,
    _row_to_proposal,
    new_id,
    utc_now,
)


class AdvisorPushMixin(BaseDatabase):
    # ── Advisor Threads, Messages, Proposals & Weekly Reviews ─────────────────

    def create_thread(
        self,
        user_id: str,
        title: str = "Health Advisor",
        *,
        kind: str = "general",
        checkin_date: str = "",
    ) -> dict[str, Any]:
        now = utc_now()
        tid = new_id("thr")
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO advisor_threads "
                "(id, user_id, title, kind, checkin_date, checkin_completed_at, conversation_id, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, '', '', ?, ?)",
                (tid, user_id, title[:120], kind[:32], checkin_date[:10], now, now),
            )
            row = conn.execute("SELECT * FROM advisor_threads WHERE id = ?", (tid,)).fetchone()
            return dict(row)

    def get_checkin_thread(self, user_id: str, local_date: str) -> dict[str, Any] | None:
        ld = local_date[:10]
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_threads WHERE user_id = ? AND kind = 'daily_checkin' AND checkin_date = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (user_id, ld),
            ).fetchone()
            return dict(row) if row else None

    def get_or_create_checkin_thread(self, user_id: str, local_date: str) -> tuple[dict[str, Any], bool]:
        existing = self.get_checkin_thread(user_id, local_date)
        if existing:
            return existing, False
        created = self.create_thread(
            user_id,
            title=f"Evening Check-In ({local_date[:10]})",
            kind="daily_checkin",
            checkin_date=local_date[:10],
        )
        return created, True

    def mark_checkin_thread_completed(self, user_id: str, thread_id: str) -> None:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                "UPDATE advisor_threads SET checkin_completed_at = ?, updated_at = ? "
                "WHERE id = ? AND user_id = ?",
                (now, now, thread_id, user_id),
            )

    def list_threads(self, user_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM advisor_threads WHERE user_id = ? ORDER BY updated_at DESC LIMIT 40",
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_thread(self, user_id: str, thread_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_threads WHERE id = ? AND user_id = ?", (thread_id, user_id)
            ).fetchone()
            return dict(row) if row else None

    def update_thread(
        self, user_id: str, thread_id: str, *, title: str | None = None, conversation_id: str | None = None
    ) -> None:
        cols = ["updated_at = ?"]
        vals: list[Any] = [utc_now()]
        if title is not None:
            cols.append("title = ?")
            vals.append(title[:120])
        if conversation_id is not None:
            cols.append("conversation_id = ?")
            vals.append(conversation_id)
        vals.extend([thread_id, user_id])
        with self.connect() as conn:
            conn.execute(
                f"UPDATE advisor_threads SET {', '.join(cols)} WHERE id = ? AND user_id = ?", vals
            )

    def delete_thread(self, user_id: str, thread_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM advisor_threads WHERE id = ? AND user_id = ?", (thread_id, user_id)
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
        now = utc_now()
        mid = new_id("msg")
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO advisor_messages (id, thread_id, user_id, role, content, steps_json, model, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (mid, thread_id, user_id, role, content, _json_dumps(steps or []), model, now),
            )
            conn.execute("UPDATE advisor_threads SET updated_at = ? WHERE id = ?", (now, thread_id))
            row = conn.execute("SELECT * FROM advisor_messages WHERE id = ?", (mid,)).fetchone()
            d = dict(row)
            d["steps"] = _json_loads(d.pop("steps_json", "[]"), [])
            return d

    def list_messages(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM advisor_messages WHERE user_id = ? AND thread_id = ? ORDER BY created_at ASC",
                (user_id, thread_id),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["steps"] = _json_loads(d.pop("steps_json", "[]"), [])
                out.append(d)
            return out

    def create_proposals(
        self, user_id: str, thread_id: str, message_id: str, proposals: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        now = utc_now()
        created: list[dict[str, Any]] = []
        with self.connect() as conn:
            for p in proposals:
                raw_id = str(p.get("id") or "").strip()
                pid = raw_id if raw_id else new_id("prop")
                exists = conn.execute("SELECT 1 FROM advisor_proposals WHERE id = ?", (pid,)).fetchone()
                if exists:
                    pid = new_id("prop")
                meta = dict(p.get("meta") or {}) if isinstance(p.get("meta"), dict) else {}
                meta.setdefault("v", 1)
                undo_payload = p.get("undo_payload") if isinstance(p.get("undo_payload"), dict) else None
                conn.execute(
                    """
                    INSERT INTO advisor_proposals (
                        id, thread_id, message_id, user_id, action, title, summary,
                        payload_json, undo_payload_json, meta_json, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (
                        pid,
                        thread_id,
                        message_id,
                        user_id,
                        str(p.get("action") or ""),
                        str(p.get("title") or "Suggested change")[:160],
                        str(p.get("summary") or "")[:400],
                        _json_dumps(p.get("payload") or {}),
                        _json_dumps(undo_payload) if undo_payload is not None else "",
                        _json_dumps(meta),
                        now,
                    ),
                )
                row = conn.execute("SELECT * FROM advisor_proposals WHERE id = ?", (pid,)).fetchone()
                created.append(_row_to_proposal(row))
        return created

    def list_proposals(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM advisor_proposals WHERE user_id = ? AND thread_id = ? ORDER BY created_at ASC, rowid ASC",
                (user_id, thread_id),
            ).fetchall()
            return [_row_to_proposal(r) for r in rows]

    def get_proposal(self, user_id: str, proposal_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_proposals WHERE id = ? AND user_id = ?", (proposal_id, user_id)
            ).fetchone()
            return _row_to_proposal(row) if row else None

    def set_proposal_status(self, user_id: str, proposal_id: str, status: str) -> dict[str, Any] | None:
        now = utc_now() if status == "applied" else ""
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE advisor_proposals SET status = ?, applied_at = ? WHERE id = ? AND user_id = ?",
                (status, now, proposal_id, user_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM advisor_proposals WHERE id = ?", (proposal_id,)).fetchone()
            return _row_to_proposal(row)

    def update_proposal_record(
        self,
        user_id: str,
        proposal_id: str,
        *,
        status: str,
        applied_at: str | None = None,
        undo_payload: dict[str, Any] | None = None,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        applied_str = str(applied_at or "") if applied_at is not None else ""
        undo_str = _json_dumps(undo_payload) if isinstance(undo_payload, dict) else ""
        meta_obj = dict(meta or {}) if isinstance(meta, dict) else {}
        meta_obj.setdefault("v", 1)
        with self.connect() as conn:
            cur = conn.execute(
                """
                UPDATE advisor_proposals
                SET status = ?, applied_at = ?, undo_payload_json = ?, meta_json = ?
                WHERE id = ? AND user_id = ?
                """,
                (status, applied_str, undo_str, _json_dumps(meta_obj), proposal_id, user_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM advisor_proposals WHERE id = ?", (proposal_id,)).fetchone()
            return _row_to_proposal(row)

    def create_weekly_review(
        self, user_id: str, *, week_end_date: str, content: str, model: str, is_sample: bool = False
    ) -> dict[str, Any]:
        now = utc_now()
        rid = new_id("rev")
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO weekly_reviews (id, user_id, week_end_date, content, model, is_sample, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (rid, user_id, week_end_date[:10], content, model, 1 if is_sample else 0, now),
            )
            row = conn.execute("SELECT * FROM weekly_reviews WHERE id = ?", (rid,)).fetchone()
            return dict(row)

    def list_weekly_reviews(self, user_id: str, limit: int = 12) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM weekly_reviews WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    # ── Web Push Preferences & Device Subscriptions ───────────────────────────

    def get_push_preferences(self, user_id: str) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM push_preferences WHERE user_id = ?", (user_id,)
            ).fetchone()
            if not row:
                conn.execute(
                    "INSERT INTO push_preferences (user_id, updated_at) VALUES (?, ?)",
                    (user_id, now),
                )
                row = conn.execute(
                    "SELECT * FROM push_preferences WHERE user_id = ?", (user_id,)
                ).fetchone()
            d = dict(row)
            d["enabled"] = bool(d.get("enabled", 1))
            d["evening_enabled"] = bool(d.get("evening_enabled", 1))
            d["morning_enabled"] = bool(d.get("morning_enabled", 0))
            d["skip_if_done"] = bool(d.get("skip_if_done", 1))
            return d

    def update_push_preferences(self, user_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        self.get_push_preferences(user_id)
        allowed = {
            "enabled",
            "evening_enabled",
            "evening_time",
            "morning_enabled",
            "morning_time",
            "skip_if_done",
        }
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed:
                continue
            if k in {"enabled", "evening_enabled", "morning_enabled", "skip_if_done"}:
                cols.append(f"{k} = ?")
                vals.append(1 if v else 0)
            else:
                cols.append(f"{k} = ?")
                vals.append(str(v or "").strip()[:5])
        if cols:
            cols.append("updated_at = ?")
            vals.append(utc_now())
            vals.append(user_id)
            with self.connect() as conn:
                conn.execute(
                    f"UPDATE push_preferences SET {', '.join(cols)} WHERE user_id = ?", vals
                )
        return self.get_push_preferences(user_id)

    def upsert_push_subscription(
        self,
        user_id: str,
        *,
        sub_id: str,
        endpoint: str,
        p256dh: str,
        auth: str,
        device_label: str = "",
    ) -> dict[str, Any]:
        now = utc_now()
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM push_subscriptions WHERE user_id = ? AND endpoint = ?",
                (user_id, endpoint),
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE push_subscriptions SET sub_id = ?, p256dh = ?, auth = ?, device_label = ?, updated_at = ? "
                    "WHERE id = ?",
                    (sub_id, p256dh, auth, device_label[:80], now, existing["id"]),
                )
                row = conn.execute(
                    "SELECT * FROM push_subscriptions WHERE id = ?", (existing["id"],)
                ).fetchone()
                return dict(row)
            pid = new_id("psub")
            conn.execute(
                """
                INSERT INTO push_subscriptions (
                    id, user_id, sub_id, endpoint, p256dh, auth, device_label, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (pid, user_id, sub_id, endpoint, p256dh, auth, device_label[:80], now, now),
            )
            row = conn.execute("SELECT * FROM push_subscriptions WHERE id = ?", (pid,)).fetchone()
            return dict(row)

    def list_push_subscriptions(self, user_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM push_subscriptions WHERE user_id = ? ORDER BY updated_at DESC",
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_push_subscription(
        self, user_id: str, *, endpoint: str = "", sub_id: str = ""
    ) -> list[str]:
        """Delete matching subscription(s) and return deleted sub_id(s) for remote Worker cleanup."""
        with self.connect() as conn:
            if endpoint:
                rows = conn.execute(
                    "SELECT sub_id FROM push_subscriptions WHERE user_id = ? AND endpoint = ?",
                    (user_id, endpoint),
                ).fetchall()
                conn.execute(
                    "DELETE FROM push_subscriptions WHERE user_id = ? AND endpoint = ?",
                    (user_id, endpoint),
                )
            elif sub_id:
                rows = conn.execute(
                    "SELECT sub_id FROM push_subscriptions WHERE user_id = ? AND sub_id = ?",
                    (user_id, sub_id),
                ).fetchall()
                conn.execute(
                    "DELETE FROM push_subscriptions WHERE user_id = ? AND sub_id = ?",
                    (user_id, sub_id),
                )
            else:
                rows = conn.execute(
                    "SELECT sub_id FROM push_subscriptions WHERE user_id = ?",
                    (user_id,),
                ).fetchall()
                conn.execute("DELETE FROM push_subscriptions WHERE user_id = ?", (user_id,))
            return [str(r["sub_id"]) for r in rows]
