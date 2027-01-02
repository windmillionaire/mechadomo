"""Trips, per-trip participant access, and multi-stop leg persistence."""

from __future__ import annotations

import sqlite3
import uuid
from typing import Any

from app.db.base import DatabaseBase
from app.db.schema import STAGES, _norm_email, _safe_float_or_none, utc_now
from app.tz import infer_destination_tz, validate_tz
from toolbox_core.sample_workspace import is_sample_email


class TripsMixin(DatabaseBase):
    # ── Trips & Per-Trip Access ──────────────────────────────────────────

    def _hydrate_trip_summary(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        trip = dict(row)
        tid = trip["id"]
        members = conn.execute(
            """
            SELECT tm.email, tm.created_at,
                   COALESCE(u.name, '') AS name,
                   COALESCE(u.picture, '') AS picture,
                   COALESCE(u.role, 'member') AS known_role
            FROM trip_members tm
            LEFT JOIN users u ON u.email = tm.email
            WHERE tm.trip_id = ?
            ORDER BY tm.email ASC
            """,
            (tid,),
        ).fetchall()
        trip["members"] = [dict(m) for m in members]
        legs = conn.execute(
            "SELECT id, name, country, start_date, end_date, nights FROM trip_legs WHERE trip_id = ? ORDER BY position ASC",
            (tid,),
        ).fetchall()
        trip["legs_preview"] = [dict(leg) for leg in legs]
        decisions = conn.execute(
            "SELECT stage, COUNT(*) AS cnt FROM trip_decisions WHERE trip_id = ? GROUP BY stage",
            (tid,),
        ).fetchall()
        trip["decision_counts"] = {r["stage"]: int(r["cnt"]) for r in decisions}
        trip["turn_count"] = int(
            conn.execute("SELECT COUNT(*) FROM turns WHERE trip_id = ?", (tid,)).fetchone()[0]
        )
        trip["artifact_count"] = int(
            conn.execute("SELECT COUNT(*) FROM artifacts WHERE trip_id = ?", (tid,)).fetchone()[0]
        )
        trip["schedule_count"] = int(
            conn.execute(
                "SELECT COUNT(*) FROM schedule_items WHERE trip_id = ? AND (day_date != '' OR day_index IS NOT NULL)",
                (tid,),
            ).fetchone()[0]
        )
        return trip

    def list_trips_for_user(self, *, email: str, role: str) -> list[dict[str, Any]]:
        email = _norm_email(email)
        sample_caller = is_sample_email(email)
        with self.connect() as conn:
            if sample_caller:
                rows = conn.execute(
                    """
                    SELECT DISTINCT t.*
                    FROM trips t
                    LEFT JOIN trip_members tm ON tm.trip_id = t.id
                    WHERE (
                        LOWER(t.created_by_email) LIKE '%+sample@%'
                        OR LOWER(t.created_by_email) LIKE '%-sample@%'
                    )
                      AND (LOWER(t.created_by_email) = ? OR tm.email = ?)
                    ORDER BY t.updated_at DESC
                    """,
                    (email, email),
                ).fetchall()
            elif role == "admin":
                rows = conn.execute(
                    """
                    SELECT * FROM trips
                    WHERE LOWER(created_by_email) NOT LIKE '%+sample@%'
                      AND LOWER(created_by_email) NOT LIKE '%-sample@%'
                    ORDER BY updated_at DESC
                    """
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT t.*
                    FROM trips t
                    JOIN trip_members tm ON tm.trip_id = t.id
                    WHERE tm.email = ?
                      AND LOWER(t.created_by_email) NOT LIKE '%+sample@%'
                      AND LOWER(t.created_by_email) NOT LIKE '%-sample@%'
                    ORDER BY t.updated_at DESC
                    """,
                    (email,),
                ).fetchall()
            return [self._hydrate_trip_summary(conn, r) for r in rows]

    def user_can_access_trip(self, trip_id: str, *, email: str, role: str) -> bool:
        email = _norm_email(email)
        sample_caller = is_sample_email(email)
        with self.connect() as conn:
            trip_row = conn.execute(
                "SELECT created_by_email FROM trips WHERE id = ?",
                (trip_id,),
            ).fetchone()
            if not trip_row:
                return False
            creator_email = _norm_email(str(trip_row["created_by_email"] or ""))
            sample_trip = is_sample_email(creator_email)
            if sample_caller != sample_trip:
                return False
            if sample_caller:
                if creator_email == email:
                    return True
                row = conn.execute(
                    "SELECT 1 FROM trip_members WHERE trip_id = ? AND email = ?",
                    (trip_id, email),
                ).fetchone()
                return row is not None
            if role == "admin":
                return True
            row = conn.execute(
                "SELECT 1 FROM trip_members WHERE trip_id = ? AND email = ?",
                (trip_id, email),
            ).fetchone()
            return row is not None

    def get_trip(self, trip_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
            return self._hydrate_trip_summary(conn, row) if row else None

    def create_trip(
        self,
        *,
        title: str,
        description: str = "",
        home_origin: str = "",
        budget_notes: str = "",
        current_stage: str = "destinations",
        model: str = "",
        effort: str = "high",
        created_by_email: str,
        member_emails: list[str] | None = None,
    ) -> dict[str, Any]:
        trip_id = uuid.uuid4().hex[:12]
        now = utc_now()
        stage = current_stage if current_stage in STAGES else "destinations"
        creator = _norm_email(created_by_email)
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO trips (
                    id, title, description, home_origin, budget_notes,
                    current_stage, model, effort, created_by_email, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trip_id,
                    title.strip() or "Untitled Trip",
                    description.strip(),
                    home_origin.strip(),
                    budget_notes.strip(),
                    stage,
                    model,
                    effort,
                    creator,
                    now,
                    now,
                ),
            )
            cleaned = sorted({_norm_email(e) for e in (member_emails or []) if _norm_email(e)})
            for em in cleaned:
                conn.execute(
                    "INSERT OR IGNORE INTO trip_members (trip_id, email, added_by_email, created_at) VALUES (?, ?, ?, ?)",
                    (trip_id, em, creator, now),
                )
            row = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
            return self._hydrate_trip_summary(conn, row)

    def update_trip(
        self,
        trip_id: str,
        *,
        title: str | None = None,
        description: str | None = None,
        home_origin: str | None = None,
        budget_notes: str | None = None,
        current_stage: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        member_emails: list[str] | None = None,
        updated_by_email: str = "",
    ) -> dict[str, Any] | None:
        now = utc_now()
        updates: dict[str, Any] = {}
        if title is not None:
            updates["title"] = title.strip() or "Untitled Trip"
        if description is not None:
            updates["description"] = description.strip()
        if home_origin is not None:
            updates["home_origin"] = home_origin.strip()
        if budget_notes is not None:
            updates["budget_notes"] = budget_notes.strip()
        if current_stage is not None and current_stage in STAGES:
            updates["current_stage"] = current_stage
        if model is not None:
            updates["model"] = model
        if effort is not None:
            updates["effort"] = effort

        with self.connect() as conn:
            exists = conn.execute("SELECT 1 FROM trips WHERE id = ?", (trip_id,)).fetchone()
            if not exists:
                return None
            updates["updated_at"] = now
            cols = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE trips SET {cols} WHERE id = ?", [*updates.values(), trip_id])
            if member_emails is not None:
                cleaned = sorted({_norm_email(e) for e in member_emails if _norm_email(e)})
                conn.execute("DELETE FROM trip_members WHERE trip_id = ?", (trip_id,))
                adder = _norm_email(updated_by_email)
                for em in cleaned:
                    conn.execute(
                        "INSERT OR IGNORE INTO trip_members (trip_id, email, added_by_email, created_at) VALUES (?, ?, ?, ?)",
                        (trip_id, em, adder, now),
                    )
            row = conn.execute("SELECT * FROM trips WHERE id = ?", (trip_id,)).fetchone()
            return self._hydrate_trip_summary(conn, row) if row else None

    def delete_trip(self, trip_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM trips WHERE id = ?", (trip_id,))
            return cur.rowcount > 0

    def touch_trip(self, trip_id: str) -> None:
        with self.connect() as conn:
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (utc_now(), trip_id))

    # ── Trip Legs (Multi-city / Multi-stop) ──────────────────────────────

    def list_legs(self, trip_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trip_legs WHERE trip_id = ? ORDER BY position ASC, created_at ASC",
                (trip_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def create_leg(
        self,
        trip_id: str,
        *,
        name: str,
        region: str = "",
        country: str = "",
        start_date: str = "",
        end_date: str = "",
        nights: int = 0,
        lat: float | None = None,
        lng: float | None = None,
        timezone: str = "",
        notes: str = "",
        position: int | None = None,
    ) -> dict[str, Any]:
        leg_id = uuid.uuid4().hex[:12]
        now = utc_now()
        eff_tz = validate_tz(timezone) or infer_destination_tz(name, region, country)
        with self.transaction() as conn:
            if position is None:
                max_pos = conn.execute(
                    "SELECT COALESCE(MAX(position), -1) FROM trip_legs WHERE trip_id = ?",
                    (trip_id,),
                ).fetchone()[0]
                position = int(max_pos) + 1
            conn.execute(
                """
                INSERT INTO trip_legs (
                    id, trip_id, position, name, region, country,
                    start_date, end_date, nights, lat, lng, timezone, notes, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    leg_id,
                    trip_id,
                    position,
                    name.strip() or "Stop",
                    region.strip(),
                    country.strip(),
                    start_date.strip(),
                    end_date.strip(),
                    max(0, int(nights or 0)),
                    _safe_float_or_none(lat),
                    _safe_float_or_none(lng),
                    eff_tz,
                    notes.strip(),
                    now,
                    now,
                ),
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute("SELECT * FROM trip_legs WHERE id = ?", (leg_id,)).fetchone()
            return dict(row)

    def replace_legs(self, trip_id: str, legs_specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        now = utc_now()
        created: list[dict[str, Any]] = []
        with self.connect() as conn:
            conn.execute("DELETE FROM trip_legs WHERE trip_id = ?", (trip_id,))
            for idx, spec in enumerate(legs_specs):
                leg_id = uuid.uuid4().hex[:12]
                l_name = str(spec.get("name") or f"Stop {idx + 1}").strip()
                l_region = str(spec.get("region") or "").strip()
                l_country = str(spec.get("country") or "").strip()
                l_tz = validate_tz(str(spec.get("timezone") or "")) or infer_destination_tz(
                    l_name, l_region, l_country
                )
                conn.execute(
                    """
                    INSERT INTO trip_legs (
                        id, trip_id, position, name, region, country,
                        start_date, end_date, nights, lat, lng, timezone, notes, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        leg_id,
                        trip_id,
                        idx,
                        l_name,
                        l_region,
                        l_country,
                        str(spec.get("start_date") or "").strip(),
                        str(spec.get("end_date") or "").strip(),
                        max(0, int(spec.get("nights") or 0)),
                        _safe_float_or_none(spec.get("lat")),
                        _safe_float_or_none(spec.get("lng")),
                        l_tz,
                        str(spec.get("notes") or "").strip(),
                        now,
                        now,
                    ),
                )
                row = conn.execute("SELECT * FROM trip_legs WHERE id = ?", (leg_id,)).fetchone()
                created.append(dict(row))
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
        return created

    def update_leg(self, trip_id: str, leg_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "position",
            "name",
            "region",
            "country",
            "start_date",
            "end_date",
            "nights",
            "lat",
            "lng",
            "timezone",
            "notes",
        }
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if k not in allowed or v is None:
                continue
            if k in {"lat", "lng"}:
                updates[k] = _safe_float_or_none(v)
            elif k in {"position", "nights"}:
                updates[k] = max(0, int(v))
            elif k == "timezone":
                raw_tz = str(v).strip()
                updates[k] = validate_tz(raw_tz) or ""
            else:
                updates[k] = str(v).strip()
        if not updates:
            with self.connect() as conn:
                row = conn.execute(
                    "SELECT * FROM trip_legs WHERE id = ? AND trip_id = ?",
                    (leg_id, trip_id),
                ).fetchone()
                return dict(row) if row else None
        now = utc_now()
        updates["updated_at"] = now
        cols = ", ".join(f"{k} = ?" for k in updates)
        with self.transaction() as conn:
            conn.execute(
                f"UPDATE trip_legs SET {cols} WHERE id = ? AND trip_id = ?",
                [*updates.values(), leg_id, trip_id],
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute(
                "SELECT * FROM trip_legs WHERE id = ? AND trip_id = ?",
                (leg_id, trip_id),
            ).fetchone()
            return dict(row) if row else None

    def delete_leg(self, trip_id: str, leg_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM trip_legs WHERE id = ? AND trip_id = ?", (leg_id, trip_id))
            if cur.rowcount > 0:
                conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (utc_now(), trip_id))
                return True
            return False

    def reorder_legs(self, trip_id: str, leg_ids: list[str]) -> list[dict[str, Any]]:
        now = utc_now()
        with self.connect() as conn:
            existing = [
                str(r["id"])
                for r in conn.execute(
                    "SELECT id FROM trip_legs WHERE trip_id = ? ORDER BY position ASC, created_at ASC",
                    (trip_id,),
                ).fetchall()
            ]
            seen: set[str] = set()
            ordered: list[str] = []
            for lid in leg_ids:
                if lid in existing and lid not in seen:
                    seen.add(lid)
                    ordered.append(lid)
            for lid in existing:
                if lid not in seen:
                    ordered.append(lid)
            for pos, lid in enumerate(ordered):
                conn.execute(
                    "UPDATE trip_legs SET position = ?, updated_at = ? WHERE id = ? AND trip_id = ?",
                    (pos, now, lid, trip_id),
                )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            rows = conn.execute(
                "SELECT * FROM trip_legs WHERE trip_id = ? ORDER BY position ASC, created_at ASC",
                (trip_id,),
            ).fetchall()
            return [dict(r) for r in rows]
