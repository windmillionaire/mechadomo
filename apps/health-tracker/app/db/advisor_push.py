"""Advisor threads, messages, proposals, weekly reviews, usage metering, and Web Push persistence."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from typing import Any

from app.db.schema import (
    BaseDatabase,
    new_id,
    utc_now,
)
from toolbox_core.advisor_store import AdvisorStoreConfig, AdvisorStoreMixin


class AdvisorPushMixin(AdvisorStoreMixin, BaseDatabase):
    ADVISOR_STORE_CONFIG = AdvisorStoreConfig(
        owner_col="user_id",
        threads_table="advisor_threads",
        messages_table="advisor_messages",
        proposals_mode="table",
        proposals_table="advisor_proposals",
        usage_table="usage_events",
        conversation_id_col="conversation_id",
        steps_col="steps_json",
        model_col="model",
        message_has_owner_col=True,
        proposal_action_col="action",
        proposal_has_undo_col=True,
        proposal_has_meta_col=True,
        proposal_has_applied_result_col=False,
        proposal_has_applied_at_col=True,
        proposal_has_updated_at_col=False,
        proposal_has_envelope_col=False,
        default_thread_title="Health Advisor",
        thread_extra_cols=("kind", "checkin_date", "checkin_completed_at"),
        usage_usd_col="est_usd",
        usage_has_workflow_col=True,
        usage_has_auth_mode_col=True,
        usage_has_cached_tokens_col=True,
        usage_has_total_tokens_col=False,
        usage_has_month_key_col=False,
        usage_filter_api_key_only=True,
    )

    def _hydrate_proposal_row(self, row: sqlite3.Row) -> dict[str, Any]:
        out = super()._hydrate_proposal_row(row)
        out["user_id"] = str(row["user_id"])
        out["meta"].setdefault("v", 1)
        return out

    # ── Advisor Threads, Messages, Proposals & Weekly Reviews ─────────────────

    def create_thread(
        self,
        owner: str,
        title: str | None = None,
        *,
        kind: str = "general",
        checkin_date: str = "",
        thread_id: str | None = None,
        conversation_id: str = "",
        extra: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        merged_extra = dict(extra or {})
        merged_extra.setdefault("kind", kind[:32])
        merged_extra.setdefault("checkin_date", checkin_date[:10])
        merged_extra.setdefault("checkin_completed_at", "")
        return super().create_thread(
            owner,
            title=title[:120] if title is not None else None,
            thread_id=thread_id,
            conversation_id=conversation_id,
            extra=merged_extra,
        )

    def get_checkin_thread(self, user_id: str, local_date: str) -> dict[str, Any] | None:
        ld = local_date[:10]
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM advisor_threads WHERE user_id = ? AND kind = 'daily_checkin' AND checkin_date = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (user_id, ld),
            ).fetchone()
            return self._hydrate_thread_row(row) if row else None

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
        self.update_thread(user_id, thread_id, extra={"checkin_completed_at": utc_now()})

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
        return self.append_message(
            user_id,
            thread_id,
            role=role,
            content=content,
            steps=steps,
            model=model,
            auto_title=False,
        )

    def create_proposals(
        self, user_id: str, thread_id: str, message_id: str, proposals: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        now = utc_now()
        norm_owner = self._norm_owner(user_id)
        created: list[dict[str, Any]] = []
        with self.transaction() as conn:
            for p in proposals:
                raw_id = str(p.get("id") or "").strip()
                pid = (
                    raw_id
                    if raw_id
                    and not conn.execute("SELECT 1 FROM advisor_proposals WHERE id = ?", (raw_id,)).fetchone()
                    else new_id("prop")
                )
                meta = dict(p.get("meta") or {}) if isinstance(p.get("meta"), dict) else {}
                meta.setdefault("v", 1)
                undo_payload = p.get("undo_payload") if isinstance(p.get("undo_payload"), dict) else None
                prop_dict = {
                    **p,
                    "id": pid,
                    "action": str(p.get("action") or "log_entry"),
                    "title": str(p.get("title") or "Suggested change")[:160],
                    "summary": str(p.get("summary") or "")[:400],
                    "payload": p.get("payload") if isinstance(p.get("payload"), dict) else {},
                    "undo_payload": undo_payload,
                    "meta": meta,
                    "status": "pending",
                }
                created.append(
                    self._insert_table_proposal(
                        conn,
                        norm_owner=norm_owner,
                        thread_id=thread_id,
                        message_id=message_id,
                        proposal=prop_dict,
                        now=now,
                    )
                )
        return created

    def get_proposal(self, user_id: str, proposal_id: str) -> dict[str, Any] | None:
        found = self.find_advisor_proposal(user_id, proposal_id)
        return found[1] if found is not None else None

    def set_proposal_status(self, user_id: str, proposal_id: str, status: str) -> dict[str, Any] | None:
        with self.transaction():
            found = self.find_advisor_proposal(user_id, proposal_id)
            if found is None:
                return None
            updated = dict(found[1])
            updated["status"] = status
            updated["applied_at"] = utc_now() if status == "applied" else None
            self.replace_advisor_proposal(user_id, proposal_id, updated)
            return self.get_proposal(user_id, proposal_id)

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
        with self.transaction():
            found = self.find_advisor_proposal(user_id, proposal_id)
            if found is None:
                return None
            updated = dict(found[1])
            updated["status"] = status
            updated["applied_at"] = str(applied_at or "") or None
            updated["undo_payload"] = undo_payload if isinstance(undo_payload, dict) else None
            meta_obj = dict(meta or {}) if isinstance(meta, dict) else {}
            meta_obj.setdefault("v", 1)
            updated["meta"] = meta_obj
            self.replace_advisor_proposal(user_id, proposal_id, updated)
            return self.get_proposal(user_id, proposal_id)

    def monthly_usage(self, user_id: str | None = None, *, month_key: str | None = None) -> dict[str, Any]:
        if user_id is not None:
            return self.get_monthly_usage(user_id, month_key=month_key)
        from datetime import UTC, datetime

        month = (month_key or datetime.now(UTC).strftime("%Y-%m")).strip()
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT COALESCE(SUM(e.input_tokens), 0) AS input_tokens,
                       COALESCE(SUM(e.output_tokens), 0) AS output_tokens,
                       COALESCE(SUM(e.cached_tokens), 0) AS cached_tokens,
                       COALESCE(SUM(e.input_tokens + e.output_tokens), 0) AS total_tokens,
                       COALESCE(SUM(e.est_usd), 0.0) AS total_usd,
                       COUNT(*) AS calls
                FROM usage_events e
                JOIN users u ON u.id = e.user_id
                WHERE e.created_at LIKE ? AND e.auth_mode = 'api_key'
                  AND LOWER(u.email) NOT LIKE '%+sample@%'
                  AND LOWER(u.email) NOT LIKE '%-sample@%'
                """,
                (f"{month}%",),
            ).fetchone()
        assert row is not None
        total_usd = round(float(row["total_usd"] or 0.0), 6)
        return {
            "month": month,
            "input_tokens": int(row["input_tokens"] or 0),
            "output_tokens": int(row["output_tokens"] or 0),
            "cached_tokens": int(row["cached_tokens"] or 0),
            "total_tokens": int(row["total_tokens"] or 0),
            "total_usd": total_usd,
            "cost_usd": total_usd,
            "estimated_usd": total_usd,
            "total_cost_usd": total_usd,
            "events": int(row["calls"] or 0),
            "calls": int(row["calls"] or 0),
        }

    def monthly_usage_by_user(self, month_key: str | None = None) -> list[dict[str, Any]]:
        from datetime import UTC, datetime

        month = (month_key or datetime.now(UTC).strftime("%Y-%m")).strip()
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT u.email AS email,
                       COALESCE(SUM(e.input_tokens + e.output_tokens), 0) AS total_tokens,
                       COALESCE(SUM(e.est_usd), 0.0) AS cost_usd,
                       COUNT(*) AS calls
                FROM usage_events e
                JOIN users u ON u.id = e.user_id
                WHERE e.created_at LIKE ? AND e.auth_mode = 'api_key'
                  AND LOWER(u.email) NOT LIKE '%+sample@%'
                  AND LOWER(u.email) NOT LIKE '%-sample@%'
                GROUP BY u.email
                ORDER BY cost_usd DESC, total_tokens DESC
                """,
                (f"{month}%",),
            ).fetchall()
        return [
            {
                "email": str(r["email"] or ""),
                "total_tokens": int(r["total_tokens"] or 0),
                "cost_usd": round(float(r["cost_usd"] or 0.0), 6),
                "calls": int(r["calls"] or 0),
            }
            for r in rows
        ]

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
