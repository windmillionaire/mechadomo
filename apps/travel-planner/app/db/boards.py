"""Structured boards (artifacts), comments, approvals, and canonical decisions persistence."""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from app.db.base import DatabaseBase
from app.db.schema import STAGES, _norm_email, _safe_float_or_none, utc_now


class BoardsMixin(DatabaseBase):
    # ── Artifacts, Comments & Approvals ──────────────────────────────────

    def _hydrate_artifact(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        art = dict(row)
        art["data"] = json.loads(art.pop("data_json") or "{}")
        comments = conn.execute(
            "SELECT * FROM artifact_comments WHERE artifact_id = ? ORDER BY created_at ASC, rowid ASC",
            (art["id"],),
        ).fetchall()
        approvals = conn.execute(
            "SELECT * FROM artifact_approvals WHERE artifact_id = ? ORDER BY approved_at ASC",
            (art["id"],),
        ).fetchall()
        art["comments"] = [dict(c) for c in comments]
        art["approvals"] = [dict(a) for a in approvals]
        return art

    def list_artifacts(self, trip_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM artifacts WHERE trip_id = ? ORDER BY updated_at DESC, created_at DESC",
                (trip_id,),
            ).fetchall()
            return [self._hydrate_artifact(conn, r) for r in rows]

    def get_artifact(self, trip_id: str, artifact_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM artifacts WHERE id = ? AND trip_id = ?",
                (artifact_id, trip_id),
            ).fetchone()
            return self._hydrate_artifact(conn, row) if row else None

    def get_artifact_by_slug(self, trip_id: str, slug: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM artifacts WHERE slug = ? AND trip_id = ?",
                (slug, trip_id),
            ).fetchone()
            return self._hydrate_artifact(conn, row) if row else None

    def upsert_artifact(
        self,
        *,
        trip_id: str,
        slug: str,
        stage: str,
        template_type: str,
        title: str,
        summary: str,
        data: dict[str, Any],
        leg_id: str = "",
        created_by_email: str = "",
        created_by_name: str = "",
    ) -> dict[str, Any]:
        now = utc_now()
        stage_clean = stage if stage in STAGES else "destinations"
        data_json = json.dumps(data, ensure_ascii=False)
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM artifacts WHERE trip_id = ? AND slug = ?",
                (trip_id, slug),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE artifacts
                    SET stage = ?, template_type = ?, title = ?, summary = ?,
                        leg_id = ?, data_json = ?, version = version + 1, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        stage_clean,
                        template_type,
                        title.strip() or existing["title"],
                        summary.strip(),
                        leg_id if leg_id is not None else existing["leg_id"],
                        data_json,
                        now,
                        existing["id"],
                    ),
                )
                art_id = existing["id"]
            else:
                art_id = uuid.uuid4().hex[:12]
                conn.execute(
                    """
                    INSERT INTO artifacts (
                        id, trip_id, slug, stage, template_type, title, summary, leg_id,
                        data_json, version, created_by_email, created_by_name, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
                    """,
                    (
                        art_id,
                        trip_id,
                        slug,
                        stage_clean,
                        template_type,
                        title.strip() or slug,
                        summary.strip(),
                        leg_id or "",
                        data_json,
                        _norm_email(created_by_email),
                        created_by_name.strip(),
                        now,
                        now,
                    ),
                )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute("SELECT * FROM artifacts WHERE id = ?", (art_id,)).fetchone()
            return self._hydrate_artifact(conn, row)

    def update_artifact_data(
        self,
        trip_id: str,
        artifact_id: str,
        *,
        title: str | None = None,
        summary: str | None = None,
        leg_id: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now()
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM artifacts WHERE id = ? AND trip_id = ?",
                (artifact_id, trip_id),
            ).fetchone()
            if not existing:
                return None
            new_title = title.strip() if title is not None and title.strip() else existing["title"]
            new_summary = summary.strip() if summary is not None else existing["summary"]
            new_leg = leg_id if leg_id is not None else existing["leg_id"]
            new_json = json.dumps(data, ensure_ascii=False) if data is not None else existing["data_json"]
            conn.execute(
                """
                UPDATE artifacts
                SET title = ?, summary = ?, leg_id = ?, data_json = ?,
                    version = version + 1, updated_at = ?
                WHERE id = ?
                """,
                (new_title, new_summary, new_leg, new_json, now, artifact_id),
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute("SELECT * FROM artifacts WHERE id = ?", (artifact_id,)).fetchone()
            return self._hydrate_artifact(conn, row)

    def delete_artifact(self, trip_id: str, artifact_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM artifacts WHERE id = ? AND trip_id = ?",
                (artifact_id, trip_id),
            ).fetchone()
            if not row:
                return None
            conn.execute("DELETE FROM artifacts WHERE id = ?", (artifact_id,))
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (utc_now(), trip_id))
            return dict(row)

    def add_artifact_comment(
        self,
        *,
        artifact_id: str,
        option_id: str,
        user_email: str,
        user_name: str,
        body: str,
    ) -> dict[str, Any]:
        cid = uuid.uuid4().hex[:12]
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO artifact_comments (id, artifact_id, option_id, user_email, user_name, body, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (cid, artifact_id, (option_id or "").strip(), _norm_email(user_email), user_name.strip(), body.strip(), now),
            )
            row = conn.execute("SELECT * FROM artifact_comments WHERE id = ?", (cid,)).fetchone()
            return dict(row)

    def delete_artifact_comment(
        self,
        *,
        artifact_id: str,
        comment_id: str,
        requester_email: str,
        requester_role: str,
    ) -> bool:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM artifact_comments WHERE id = ? AND artifact_id = ?",
                (comment_id, artifact_id),
            ).fetchone()
            if not row:
                return False
            if requester_role != "admin" and row["user_email"] != _norm_email(requester_email):
                return False
            conn.execute("DELETE FROM artifact_comments WHERE id = ?", (comment_id,))
            return True

    def toggle_artifact_approval(
        self,
        *,
        artifact_id: str,
        option_id: str,
        user_email: str,
        user_name: str,
        vote: str = "yes",
    ) -> tuple[str, list[dict[str, Any]]]:
        email = _norm_email(user_email)
        opt = (option_id or "").strip()
        clean_vote = vote if vote in {"yes", "maybe", "no"} else "yes"
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT vote FROM artifact_approvals WHERE artifact_id = ? AND option_id = ? AND user_email = ?",
                (artifact_id, opt, email),
            ).fetchone()
            if existing and existing["vote"] == clean_vote:
                conn.execute(
                    "DELETE FROM artifact_approvals WHERE artifact_id = ? AND option_id = ? AND user_email = ?",
                    (artifact_id, opt, email),
                )
                active_vote = ""
            elif existing:
                conn.execute(
                    """
                    UPDATE artifact_approvals
                    SET vote = ?, user_name = ?, approved_at = ?
                    WHERE artifact_id = ? AND option_id = ? AND user_email = ?
                    """,
                    (clean_vote, user_name.strip(), utc_now(), artifact_id, opt, email),
                )
                active_vote = clean_vote
            else:
                conn.execute(
                    """
                    INSERT INTO artifact_approvals (artifact_id, option_id, user_email, user_name, vote, approved_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (artifact_id, opt, email, user_name.strip(), clean_vote, utc_now()),
                )
                active_vote = clean_vote
            rows = conn.execute(
                "SELECT * FROM artifact_approvals WHERE artifact_id = ? ORDER BY approved_at ASC",
                (artifact_id,),
            ).fetchall()
            return active_vote, [dict(r) for r in rows]

    # ── Canonical Decisions ──────────────────────────────────────────────

    def list_decisions(self, trip_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM trip_decisions WHERE trip_id = ? ORDER BY stage ASC, locked_at ASC",
                (trip_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["details"] = json.loads(d.pop("details_json") or "{}")
                out.append(d)
            return out

    def create_decision(
        self,
        *,
        trip_id: str,
        stage: str,
        title: str,
        summary: str = "",
        leg_id: str = "",
        artifact_id: str = "",
        option_id: str = "",
        details: dict[str, Any] | None = None,
        booking_status: str = "decided",
        booking_url: str = "",
        confirmation_code: str = "",
        estimated_cost: float | None = None,
        currency: str = "USD",
        attachment_filename: str = "",
        locked_by_email: str = "",
        locked_by_name: str = "",
        replace_same_leg_stage: bool = False,
    ) -> dict[str, Any]:
        dec_id = uuid.uuid4().hex[:12]
        now = utc_now()
        stage_clean = stage if stage in STAGES else "destinations"
        with self.connect() as conn:
            if replace_same_leg_stage:
                if stage_clean == "destinations":
                    conn.execute(
                        "DELETE FROM trip_decisions WHERE trip_id = ? AND stage = 'destinations'",
                        (trip_id,),
                    )
                elif stage_clean == "accommodations" and leg_id:
                    conn.execute(
                        "DELETE FROM trip_decisions WHERE trip_id = ? AND stage = 'accommodations' AND leg_id = ?",
                        (trip_id, leg_id),
                    )
            conn.execute(
                """
                INSERT INTO trip_decisions (
                    id, trip_id, stage, leg_id, artifact_id, option_id, title, summary,
                    details_json, booking_status, booking_url, confirmation_code,
                    estimated_cost, currency, attachment_filename,
                    locked_by_email, locked_by_name, locked_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dec_id,
                    trip_id,
                    stage_clean,
                    (leg_id or "").strip(),
                    (artifact_id or "").strip(),
                    (option_id or "").strip(),
                    title.strip() or "Decision",
                    summary.strip(),
                    json.dumps(details or {}, ensure_ascii=False),
                    booking_status if booking_status in {"decided", "to_book", "booked"} else "decided",
                    booking_url.strip(),
                    confirmation_code.strip(),
                    _safe_float_or_none(estimated_cost),
                    (currency or "USD").strip().upper()[:8] or "USD",
                    attachment_filename.strip(),
                    _norm_email(locked_by_email),
                    locked_by_name.strip(),
                    now,
                    now,
                ),
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute("SELECT * FROM trip_decisions WHERE id = ?", (dec_id,)).fetchone()
            d = dict(row)
            d["details"] = json.loads(d.pop("details_json") or "{}")
            return d

    def update_decision(self, trip_id: str, decision_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "leg_id",
            "title",
            "summary",
            "details",
            "booking_status",
            "booking_url",
            "confirmation_code",
            "estimated_cost",
            "currency",
            "attachment_filename",
        }
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if k not in allowed or v is None:
                continue
            if k == "details":
                updates["details_json"] = json.dumps(v, ensure_ascii=False)
            elif k == "estimated_cost":
                updates["estimated_cost"] = _safe_float_or_none(v)
            elif k == "booking_status":
                if v in {"decided", "to_book", "booked"}:
                    updates["booking_status"] = v
            elif k == "currency":
                updates["currency"] = str(v).strip().upper()[:8] or "USD"
            else:
                updates[k] = str(v).strip()
        if not updates:
            with self.connect() as conn:
                row = conn.execute(
                    "SELECT * FROM trip_decisions WHERE id = ? AND trip_id = ?",
                    (decision_id, trip_id),
                ).fetchone()
                if not row:
                    return None
                d = dict(row)
                d["details"] = json.loads(d.pop("details_json") or "{}")
                return d
        now = utc_now()
        updates["updated_at"] = now
        cols = ", ".join(f"{k} = ?" for k in updates)
        with self.transaction() as conn:
            conn.execute(
                f"UPDATE trip_decisions SET {cols} WHERE id = ? AND trip_id = ?",
                [*updates.values(), decision_id, trip_id],
            )
            conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (now, trip_id))
            row = conn.execute(
                "SELECT * FROM trip_decisions WHERE id = ? AND trip_id = ?",
                (decision_id, trip_id),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["details"] = json.loads(d.pop("details_json") or "{}")
            return d

    def delete_decision(self, trip_id: str, decision_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM trip_decisions WHERE id = ? AND trip_id = ?",
                (decision_id, trip_id),
            )
            if cur.rowcount > 0:
                conn.execute("UPDATE trips SET updated_at = ? WHERE id = ?", (utc_now(), trip_id))
                return True
            return False
