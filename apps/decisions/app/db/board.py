"""Decision board items persistence: options, criteria, scores, parked thoughts, and outcomes."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from app.db.schema import (
    VALID_GUT_REACTIONS,
    VALID_OPTION_STATUSES,
    VALID_OUTCOME_RATINGS,
    VALID_PARKED_KINDS,
    VALID_WORRY_HAPPENED,
    BaseDecisionsDB,
    _clamp_int,
    _clean_str_list,
    new_id,
    utc_now_iso,
)


class BoardMixin(BaseDecisionsDB):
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
                if cand not in VALID_OPTION_STATUSES:
                    raise ValueError("Option status must be 'active' or 'eliminated'.")
                status = cand
            gut_reaction = cur["gut_reaction"]
            if "gut_reaction" in updates and updates["gut_reaction"] is not None:
                cand_gut = str(updates["gut_reaction"]).strip().lower()
                if cand_gut not in VALID_GUT_REACTIONS:
                    raise ValueError("Gut reaction must be 'relief', 'neutral', 'dread', or empty.")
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
            if status == "eliminated":
                conn.execute(
                    """
                    UPDATE decisions SET chosen_option_id = ''
                     WHERE id = ? AND user_id = ? AND chosen_option_id = ? AND status = 'active'
                    """,
                    (decision_id, user_id, option_id),
                )
            self._touch_decision(conn, user_id, decision_id)
            updated = conn.execute("SELECT * FROM decision_options WHERE id = ?", (option_id,)).fetchone()
            assert updated is not None
            return self._row_to_option(updated)

    def eliminate_option(self, user_id: str, decision_id: str, option_id: str) -> dict[str, Any] | None:
        return self.update_option(user_id, decision_id, option_id, {"status": "eliminated"})

    def restore_option(self, user_id: str, decision_id: str, option_id: str) -> dict[str, Any] | None:
        return self.update_option(user_id, decision_id, option_id, {"status": "active"})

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
                self._touch_decision(conn, user_id, decision_id)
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
                 ORDER BY o.reviewed_at DESC, o.rowid DESC
                """,
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    # ── Revisit-Due Web Push Tracking ────────────────────────────────────────

    def list_users_with_push_subscriptions(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT u.id, u.email, COALESCE(p.timezone, '') AS timezone
                  FROM users u
                  JOIN push_subscriptions ps ON LOWER(u.email) = ps.user_email
                  LEFT JOIN user_profiles p ON p.user_id = u.id
                 ORDER BY u.email ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def list_unnotified_revisit_due(self, user_id: str, today_iso: str) -> list[dict[str, Any]]:
        day = str(today_iso or "").strip()[:10]
        if not day:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT d.id, d.title, d.revisit_date, d.decided_at, d.chosen_option_id
                  FROM decisions d
                 WHERE d.user_id = ?
                   AND d.status = 'decided'
                   AND d.revisit_date != ''
                   AND substr(d.revisit_date, 1, 10) <= ?
                   AND NOT EXISTS (
                       SELECT 1 FROM decision_outcomes o
                        WHERE o.decision_id = d.id AND o.user_id = d.user_id
                   )
                   AND NOT EXISTS (
                       SELECT 1 FROM revisit_push_log l
                        WHERE l.decision_id = d.id
                          AND l.revisit_date = substr(d.revisit_date, 1, 10)
                   )
                 ORDER BY substr(d.revisit_date, 1, 10) ASC, d.decided_at ASC
                """,
                (user_id, day),
            ).fetchall()
            return [dict(r) for r in rows]

    def mark_revisit_push_sent(self, user_id: str, items: Sequence[tuple[str, str]]) -> int:
        clean = [
            (str(dec_id).strip(), str(rev_date).strip()[:10])
            for dec_id, rev_date in items
            if str(dec_id).strip() and str(rev_date).strip()[:10]
        ]
        if not clean:
            return 0
        now = utc_now_iso()
        inserted = 0
        with self._connect() as conn:
            for dec_id, rev_date in clean:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO revisit_push_log (decision_id, user_id, revisit_date, notified_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (dec_id, user_id, rev_date, now),
                )
                inserted += int(cur.rowcount or 0)
        return inserted

    def list_revisit_push_log(self, user_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT decision_id, user_id, revisit_date, notified_at
                  FROM revisit_push_log
                 WHERE user_id = ?
                 ORDER BY notified_at DESC
                """,
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]
