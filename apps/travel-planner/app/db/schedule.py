"""Schedule items, ideas pool, comments, and approvals persistence."""

from __future__ import annotations

import sqlite3
import uuid
from datetime import date, timedelta
from typing import Any

from app.db.base import DatabaseBase
from app.db.schema import _norm_email, _safe_float_or_none, utc_now


class ScheduleMixin(DatabaseBase):
    # ── Schedule Items & Ideas Pool ──────────────────────────────────────

    def _hydrate_schedule_item(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        comments = conn.execute(
            "SELECT * FROM schedule_item_comments WHERE item_id = ? ORDER BY created_at ASC, rowid ASC",
            (item["id"],),
        ).fetchall()
        approvals = conn.execute(
            "SELECT * FROM schedule_item_approvals WHERE item_id = ? ORDER BY approved_at ASC",
            (item["id"],),
        ).fetchall()
        item["comments"] = [dict(c) for c in comments]
        item["approvals"] = [dict(a) for a in approvals]
        return item

    @staticmethod
    def _default_schedule_position(time_slot: str, start_time: str) -> int:
        slot_rank = {
            "morning": 1,
            "afternoon": 2,
            "evening": 3,
            "dinner": 4,
            "anytime": 5,
        }.get((time_slot or "anytime").strip().lower(), 5)
        st = (start_time or "").strip()
        minutes = 9999
        if len(st) >= 5 and st[2] == ":" and st[:2].isdigit() and st[3:5].isdigit():
            hh, mm = int(st[:2]), int(st[3:5])
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                minutes = hh * 60 + mm
        return slot_rank * 10000 + minutes

    def list_schedule_items(self, trip_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM schedule_items
                WHERE trip_id = ?
                ORDER BY
                    CASE WHEN day_date = '' AND day_index IS NULL THEN 1 ELSE 0 END ASC,
                    day_date ASC,
                    COALESCE(day_index, 9999) ASC,
                    position ASC,
                    CASE time_slot
                        WHEN 'morning' THEN 1
                        WHEN 'afternoon' THEN 2
                        WHEN 'evening' THEN 3
                        WHEN 'dinner' THEN 4
                        ELSE 5
                    END ASC,
                    start_time ASC,
                    created_at ASC
                """,
                (trip_id,),
            ).fetchall()
            return [self._hydrate_schedule_item(conn, r) for r in rows]

    def get_schedule_item(self, trip_id: str, item_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM schedule_items WHERE id = ? AND trip_id = ?",
                (item_id, trip_id),
            ).fetchone()
            return self._hydrate_schedule_item(conn, row) if row else None

    def find_schedule_item_by_source(
        self,
        trip_id: str,
        *,
        source_artifact_id: str,
        source_option_id: str,
    ) -> dict[str, Any] | None:
        art_id = (source_artifact_id or "").strip()
        opt_id = (source_option_id or "").strip()
        if not art_id or not opt_id:
            return None
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM schedule_items
                WHERE trip_id = ? AND source_artifact_id = ? AND source_option_id = ?
                ORDER BY
                    CASE WHEN booking_status = 'booked' THEN 0 ELSE 1 END ASC,
                    created_at ASC
                LIMIT 1
                """,
                (trip_id, art_id, opt_id),
            ).fetchone()
            return self._hydrate_schedule_item(conn, row) if row else None

    def create_schedule_item(
        self,
        *,
        trip_id: str,
        title: str,
        leg_id: str = "",
        day_date: str = "",
        day_index: int | None = None,
        time_slot: str = "anytime",
        start_time: str = "",
        end_time: str = "",
        category: str = "sight",
        location_name: str = "",
        address: str = "",
        local_address: str = "",
        lat: float | None = None,
        lng: float | None = None,
        notes: str = "",
        booking_status: str = "idea",
        booking_url: str = "",
        confirmation_code: str = "",
        estimated_cost: float | None = None,
        currency: str = "USD",
        attachment_filename: str = "",
        source_artifact_id: str = "",
        source_option_id: str = "",
        created_by_email: str = "",
        created_by_name: str = "",
    ) -> dict[str, Any]:
        item_id = uuid.uuid4().hex[:12]
        now = utc_now()
        slot = time_slot if time_slot in {"morning", "afternoon", "evening", "dinner", "anytime"} else "anytime"
        bstatus = booking_status if booking_status in {"idea", "to_book", "booked"} else "idea"
        with self.connect() as conn:
            default_pos = self._default_schedule_position(slot, start_time)
            conn.execute(
                """
                INSERT INTO schedule_items (
                    id, trip_id, leg_id, day_date, day_index, time_slot, start_time, end_time,
                    title, category, location_name, address, local_address, lat, lng, notes,
                    booking_status, booking_url, confirmation_code, estimated_cost, currency,
                    attachment_filename, source_artifact_id, source_option_id, position,
                    created_by_email, created_by_name, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item_id,
                    trip_id,
                    (leg_id or "").strip(),
                    (day_date or "").strip(),
                    int(day_index) if day_index is not None else None,
                    slot,
                    (start_time or "").strip(),
                    (end_time or "").strip(),
                    title.strip() or "Activity",
                    (category or "sight").strip().lower(),
                    (location_name or "").strip(),
                    (address or "").strip(),
                    (local_address or "").strip()[:260],
                    _safe_float_or_none(lat),
                    _safe_float_or_none(lng),
                    (notes or "").strip(),
                    bstatus,
                    (booking_url or "").strip(),
                    (confirmation_code or "").strip(),
                    _safe_float_or_none(estimated_cost),
                    (currency or "USD").strip().upper()[:8] or "USD",
                    (attachment_filename or "").strip(),
                    (source_artifact_id or "").strip(),
                    (source_option_id or "").strip(),
                    default_pos,
                    _norm_email(created_by_email),
                    created_by_name.strip(),
                    now,
                    now,
                ),
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute("SELECT * FROM schedule_items WHERE id = ?", (item_id,)).fetchone()
            return self._hydrate_schedule_item(conn, row)

    def update_schedule_item(
        self,
        trip_id: str,
        item_id: str,
        **fields: Any,
    ) -> dict[str, Any] | None:
        allowed = {
            "leg_id",
            "day_date",
            "day_index",
            "time_slot",
            "start_time",
            "end_time",
            "title",
            "category",
            "location_name",
            "address",
            "local_address",
            "lat",
            "lng",
            "notes",
            "booking_status",
            "booking_url",
            "confirmation_code",
            "estimated_cost",
            "currency",
            "attachment_filename",
            "position",
        }
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k == "day_index":
                updates[k] = int(v) if v is not None else None
            elif v is None and k not in {"estimated_cost", "lat", "lng"}:
                continue
            elif k in {"lat", "lng", "estimated_cost"}:
                updates[k] = _safe_float_or_none(v)
            elif k == "position":
                updates[k] = max(0, int(v))
            elif k == "time_slot":
                if v in {"morning", "afternoon", "evening", "dinner", "anytime"}:
                    updates[k] = v
            elif k == "booking_status":
                if v in {"idea", "to_book", "booked"}:
                    updates[k] = v
            elif k == "currency":
                updates[k] = str(v).strip().upper()[:8] or "USD"
            elif k == "local_address":
                updates[k] = str(v).strip()[:260]
            else:
                updates[k] = str(v).strip()

        if not updates:
            return self.get_schedule_item(trip_id, item_id)

        now = utc_now()
        updates["updated_at"] = now
        cols = ", ".join(f"{k} = ?" for k in updates)
        with self.transaction() as conn:
            conn.execute(
                f"UPDATE schedule_items SET {cols} WHERE id = ? AND trip_id = ?",
                [*updates.values(), item_id, trip_id],
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute(
                "SELECT * FROM schedule_items WHERE id = ? AND trip_id = ?",
                (item_id, trip_id),
            ).fetchone()
            return self._hydrate_schedule_item(conn, row) if row else None

    def delete_schedule_item(self, trip_id: str, item_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM schedule_items WHERE id = ? AND trip_id = ?",
                (item_id, trip_id),
            )
            if cur.rowcount > 0:
                conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (utc_now(), trip_id))
                return True
            return False

    def reorder_schedule_items(self, trip_id: str, item_ids: list[str]) -> int:
        now = utc_now()
        updated = 0
        with self.connect() as conn:
            for idx, item_id in enumerate(item_ids):
                cur = conn.execute(
                    "UPDATE schedule_items SET position = ?, updated_at = ? WHERE id = ? AND trip_id = ?",
                    ((idx + 1) * 10, now, item_id, trip_id),
                )
                if cur.rowcount > 0:
                    updated += 1
            if updated > 0:
                conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
        return updated

    def shift_schedule_item_dates(self, trip_id: str, delta_days: int) -> int:
        if delta_days == 0:
            return 0
        now = utc_now()
        shifted = 0
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, day_date FROM schedule_items WHERE trip_id = ? AND day_date != ''",
                (trip_id,),
            ).fetchall()
            for r in rows:
                raw_date = str(r["day_date"] or "").strip()
                if len(raw_date) != 10:
                    continue
                try:
                    new_date = (date.fromisoformat(raw_date) + timedelta(days=delta_days)).isoformat()
                except ValueError:
                    continue
                conn.execute(
                    "UPDATE schedule_items SET day_date = ?, updated_at = ? WHERE id = ? AND trip_id = ?",
                    (new_date, now, r["id"], trip_id),
                )
                shifted += 1
            if shifted > 0:
                conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
        return shifted

    def clear_unbooked_day_items(
        self,
        trip_id: str,
        *,
        day_date: str = "",
        day_index: int | None = None,
        created_by_email: str | None = None,
    ) -> int:
        with self.connect() as conn:
            owner_clause = " AND created_by_email = ?" if created_by_email is not None else ""
            if day_date:
                params: tuple[Any, ...] = (
                    (trip_id, day_date, created_by_email) if created_by_email is not None else (trip_id, day_date)
                )
                cur = conn.execute(
                    f"DELETE FROM schedule_items WHERE trip_id = ? AND day_date = ? AND booking_status != 'booked'{owner_clause}",
                    params,
                )
                return cur.rowcount
            if day_index is not None:
                params = (
                    (trip_id, day_index, created_by_email) if created_by_email is not None else (trip_id, day_index)
                )
                cur = conn.execute(
                    f"DELETE FROM schedule_items WHERE trip_id = ? AND day_index = ? AND booking_status != 'booked'{owner_clause}",
                    params,
                )
                return cur.rowcount
            return 0

    def add_schedule_comment(
        self,
        *,
        item_id: str,
        user_email: str,
        user_name: str,
        body: str,
    ) -> dict[str, Any]:
        cid = uuid.uuid4().hex[:12]
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO schedule_item_comments (id, item_id, user_email, user_name, body, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (cid, item_id, _norm_email(user_email), user_name.strip(), body.strip(), now),
            )
            row = conn.execute("SELECT * FROM schedule_item_comments WHERE id = ?", (cid,)).fetchone()
            return dict(row)

    def delete_schedule_comment(
        self,
        *,
        item_id: str,
        comment_id: str,
        requester_email: str,
        requester_role: str,
    ) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM schedule_item_comments WHERE id = ? AND item_id = ?",
                (comment_id, item_id),
            ).fetchone()
            if not row:
                return False
            if requester_role != "admin" and row["user_email"] != _norm_email(requester_email):
                return False
            conn.execute("DELETE FROM schedule_item_comments WHERE id = ?", (comment_id,))
            return True

    def toggle_schedule_approval(
        self,
        *,
        item_id: str,
        user_email: str,
        user_name: str,
        vote: str = "yes",
    ) -> tuple[str, list[dict[str, Any]]]:
        email = _norm_email(user_email)
        clean_vote = vote if vote in {"yes", "maybe", "no"} else "yes"
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT vote FROM schedule_item_approvals WHERE item_id = ? AND user_email = ?",
                (item_id, email),
            ).fetchone()
            if existing and existing["vote"] == clean_vote:
                conn.execute(
                    "DELETE FROM schedule_item_approvals WHERE item_id = ? AND user_email = ?",
                    (item_id, email),
                )
                active_vote = ""
            elif existing:
                conn.execute(
                    """
                    UPDATE schedule_item_approvals
                    SET vote = ?, user_name = ?, approved_at = ?
                    WHERE item_id = ? AND user_email = ?
                    """,
                    (clean_vote, user_name.strip(), utc_now(), item_id, email),
                )
                active_vote = clean_vote
            else:
                conn.execute(
                    """
                    INSERT INTO schedule_item_approvals (item_id, user_email, user_name, vote, approved_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (item_id, email, user_name.strip(), clean_vote, utc_now()),
                )
                active_vote = clean_vote
            rows = conn.execute(
                "SELECT * FROM schedule_item_approvals WHERE item_id = ? ORDER BY approved_at ASC",
                (item_id,),
            ).fetchall()
            return active_vote, [dict(r) for r in rows]
