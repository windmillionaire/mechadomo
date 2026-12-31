"""Decisions CRUD, bundle loading, mode promotion, and full-state snapshot restore."""

from __future__ import annotations

import json
from typing import Any

from app.db.schema import (
    DEFAULT_MODE,
    DEFAULT_STRESS_TEST,
    VALID_MODES,
    VALID_PARKED_KINDS,
    VALID_REVERSIBILITY,
    VALID_STATUSES,
    BaseDecisionsDB,
    _clamp_int,
    _clean_str_list,
    max_step_for_mode,
    new_id,
    utc_now_iso,
)


class DecisionsMixin(BaseDecisionsDB):
    def create_decision(
        self,
        user_id: str,
        *,
        title: str,
        mode: str = DEFAULT_MODE,
        template_key: str = "",
        brain_dump: str = "",
        core_question: str = "",
        reversibility: str = "two_way",
        deadline: str = "",
        good_enough_bar: str = "",
        out_of_scope: str = "",
        options: list[dict[str, Any]] | None = None,
        criteria: list[dict[str, Any]] | None = None,
        parked: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        raw_title = (title or "").strip()[:160]
        raw_dump = (brain_dump or "").strip()[:6000]
        raw_question = (core_question or "").strip()[:400]
        if not raw_title:
            first_line = (raw_dump or raw_question or "").splitlines()
            clean_title = (first_line[0][:140] if first_line else "Untitled decision").strip()
            # If the user entered a single short question on Start, keep it as the title
            # without echoing the exact same string into brain_dump and core_question.
            if raw_dump and "\n" not in raw_dump and len(raw_dump) <= 160:
                raw_dump = ""
        else:
            clean_title = raw_title
        clean_mode = mode.strip().lower() if mode and mode.strip().lower() in VALID_MODES else DEFAULT_MODE
        clean_rev = (
            reversibility.strip().lower()
            if reversibility and reversibility.strip().lower() in VALID_REVERSIBILITY
            else ("one_way" if clean_mode == "deep" else "two_way")
        )
        now = utc_now_iso()
        dec_id = new_id("dec")

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO decisions (
                    id, user_id, title, mode, status, current_step, template_key,
                    brain_dump, core_question, reversibility, deadline, good_enough_bar,
                    out_of_scope, stress_test_json, guided_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 'active', 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    dec_id,
                    user_id,
                    clean_title,
                    clean_mode,
                    (template_key or "").strip()[:64],
                    raw_dump,
                    raw_question if raw_question != clean_title else "",
                    clean_rev,
                    (deadline or "").strip()[:80],
                    (good_enough_bar or "").strip()[:400],
                    (out_of_scope or "").strip()[:1000],
                    json.dumps(DEFAULT_STRESS_TEST),
                    json.dumps({"max_step_reached": 1}),
                    now,
                    now,
                ),
            )

            for idx, opt in enumerate(options or []):
                if not isinstance(opt, dict):
                    continue
                o_title = str(opt.get("title") or "").strip()[:2000]
                if not o_title:
                    continue
                conn.execute(
                    """
                    INSERT INTO decision_options (
                        id, decision_id, user_id, title, summary, pros_json, cons_json,
                        status, gut_reaction, gut_note, sort_order, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'active', '', '', ?, ?, ?)
                    """,
                    (
                        new_id("opt"),
                        dec_id,
                        user_id,
                        o_title,
                        str(opt.get("summary") or "").strip()[:2000],
                        json.dumps(_clean_str_list(opt.get("pros"))),
                        json.dumps(_clean_str_list(opt.get("cons"))),
                        idx,
                        now,
                        now,
                    ),
                )

            for idx, crit in enumerate(criteria or []):
                if not isinstance(crit, dict):
                    continue
                c_name = str(crit.get("name") or "").strip()[:400]
                if not c_name:
                    continue
                conn.execute(
                    """
                    INSERT INTO decision_criteria (
                        id, decision_id, user_id, name, description, weight,
                        is_dealbreaker, sort_order, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id("crt"),
                        dec_id,
                        user_id,
                        c_name,
                        str(crit.get("description") or "").strip()[:300],
                        _clamp_int(crit.get("weight"), 1, 5, 3),
                        1 if crit.get("is_dealbreaker") else 0,
                        idx,
                        now,
                        now,
                    ),
                )

            for item in parked or []:
                if isinstance(item, str):
                    p_text, p_kind = item.strip()[:400], "worry"
                elif isinstance(item, dict):
                    p_text = str(item.get("text") or "").strip()[:400]
                    raw_kind = str(item.get("kind") or "worry").strip().lower()
                    p_kind = raw_kind if raw_kind in VALID_PARKED_KINDS else "worry"
                else:
                    continue
                if p_text:
                    conn.execute(
                        """
                        INSERT INTO decision_parked (id, decision_id, user_id, kind, text, resolved, created_at)
                        VALUES (?, ?, ?, ?, ?, 0, ?)
                        """,
                        (new_id("prk"), dec_id, user_id, p_kind, p_text, now),
                    )

        bundle = self.get_decision_bundle(user_id, dec_id)
        assert bundle is not None
        return bundle

    def list_decisions(self, user_id: str, *, status: str = "") -> list[dict[str, Any]]:
        with self._connect() as conn:
            if status and status in VALID_STATUSES:
                rows = conn.execute(
                    """
                    SELECT * FROM decisions
                     WHERE user_id = ? AND status = ?
                     ORDER BY updated_at DESC
                    """,
                    (user_id, status),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM decisions
                     WHERE user_id = ?
                     ORDER BY
                       CASE status WHEN 'active' THEN 0 WHEN 'decided' THEN 1 ELSE 2 END,
                       updated_at DESC
                    """,
                    (user_id,),
                ).fetchall()

            decisions = [self._row_to_decision(r) for r in rows]
            if not decisions:
                return []

            dec_ids = [d["id"] for d in decisions]
            placeholders = ",".join("?" for _ in dec_ids)

            opt_rows = conn.execute(
                f"""
                SELECT decision_id, id, title, status FROM decision_options
                 WHERE user_id = ? AND decision_id IN ({placeholders})
                """,
                [user_id, *dec_ids],
            ).fetchall()
            crit_counts = conn.execute(
                f"""
                SELECT decision_id, COUNT(*) AS cnt FROM decision_criteria
                 WHERE user_id = ? AND decision_id IN ({placeholders})
                 GROUP BY decision_id
                """,
                [user_id, *dec_ids],
            ).fetchall()
            parked_counts = conn.execute(
                f"""
                SELECT decision_id, COUNT(*) AS cnt FROM decision_parked
                 WHERE user_id = ? AND resolved = 0 AND decision_id IN ({placeholders})
                 GROUP BY decision_id
                """,
                [user_id, *dec_ids],
            ).fetchall()
            outcome_rows = conn.execute(
                f"""
                SELECT decision_id, id, outcome_rating, worry_happened, reviewed_at
                  FROM decision_outcomes
                 WHERE user_id = ? AND decision_id IN ({placeholders})
                 ORDER BY reviewed_at DESC, rowid DESC
                """,
                [user_id, *dec_ids],
            ).fetchall()

            opts_by_dec: dict[str, list[dict[str, Any]]] = {}
            for r in opt_rows:
                opts_by_dec.setdefault(r["decision_id"], []).append(dict(r))
            crit_by_dec = {r["decision_id"]: int(r["cnt"]) for r in crit_counts}
            parked_by_dec = {r["decision_id"]: int(r["cnt"]) for r in parked_counts}
            latest_outcome: dict[str, dict[str, Any]] = {}
            for r in outcome_rows:
                if r["decision_id"] not in latest_outcome:
                    latest_outcome[r["decision_id"]] = dict(r)

            for d in decisions:
                opts = opts_by_dec.get(d["id"], [])
                active_opts = [o for o in opts if o["status"] == "active"]
                chosen_title = next(
                    (o["title"] for o in opts if o["id"] == d.get("chosen_option_id")),
                    "",
                )
                d["option_count"] = len(active_opts)
                d["criteria_count"] = crit_by_dec.get(d["id"], 0)
                d["open_worries_count"] = parked_by_dec.get(d["id"], 0)
                d["chosen_option_title"] = chosen_title
                d["latest_outcome"] = latest_outcome.get(d["id"])
            return decisions

    def get_decision_bundle(self, user_id: str, decision_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM decisions WHERE id = ? AND user_id = ?",
                (decision_id, user_id),
            ).fetchone()
            if not row:
                return None
            dec = self._row_to_decision(row)
            options = [
                self._row_to_option(r)
                for r in conn.execute(
                    """
                    SELECT * FROM decision_options
                     WHERE decision_id = ? AND user_id = ?
                     ORDER BY sort_order ASC, created_at ASC
                    """,
                    (decision_id, user_id),
                ).fetchall()
            ]
            criteria = [
                self._row_to_criterion(r)
                for r in conn.execute(
                    """
                    SELECT * FROM decision_criteria
                     WHERE decision_id = ? AND user_id = ?
                     ORDER BY sort_order ASC, created_at ASC
                    """,
                    (decision_id, user_id),
                ).fetchall()
            ]
            scores = [
                self._row_to_score(r)
                for r in conn.execute(
                    """
                    SELECT * FROM decision_scores
                     WHERE decision_id = ? AND user_id = ?
                    """,
                    (decision_id, user_id),
                ).fetchall()
            ]
            parked = [
                self._row_to_parked(r)
                for r in conn.execute(
                    """
                    SELECT * FROM decision_parked
                     WHERE decision_id = ? AND user_id = ?
                     ORDER BY resolved ASC, created_at ASC
                    """,
                    (decision_id, user_id),
                ).fetchall()
            ]
            outcomes = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT * FROM decision_outcomes
                     WHERE decision_id = ? AND user_id = ?
                     ORDER BY reviewed_at DESC, rowid DESC
                    """,
                    (decision_id, user_id),
                ).fetchall()
            ]
            dec["options"] = options
            dec["criteria"] = criteria
            dec["scores"] = scores
            dec["parked"] = parked
            dec["outcomes"] = outcomes
            return dec

    def update_decision(self, user_id: str, decision_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_decision_bundle(user_id, decision_id)
        if not existing:
            return None

        mode = existing["mode"]
        if "mode" in updates and updates["mode"] is not None:
            cand_mode = str(updates["mode"]).strip().lower()
            if cand_mode in VALID_MODES:
                mode = cand_mode

        max_step = max_step_for_mode(mode)
        status = existing["status"]
        if "status" in updates and updates["status"] is not None:
            cand_status = str(updates["status"]).strip().lower()
            if cand_status in VALID_STATUSES:
                status = cand_status

        current_step = existing["current_step"]
        if "current_step" in updates and updates["current_step"] is not None:
            current_step = _clamp_int(updates["current_step"], 1, max_step, current_step)
        elif status in ("decided", "archived") and existing["status"] == "active":
            current_step = max_step
        else:
            current_step = max(1, min(max_step, current_step))

        reversibility = existing["reversibility"]
        if "reversibility" in updates and updates["reversibility"] is not None:
            cand_rev = str(updates["reversibility"]).strip().lower()
            if cand_rev in VALID_REVERSIBILITY:
                reversibility = cand_rev

        stress = dict(existing["stress_test"])
        if isinstance(updates.get("stress_test"), dict):
            for key in DEFAULT_STRESS_TEST:
                if key in updates["stress_test"]:
                    val = updates["stress_test"][key]
                    stress[key] = bool(val) if key == "info_check_done" else str(val or "").strip()[:1000]

        def _str_field(field_name: str, limit: int) -> str:
            if field_name not in updates or updates[field_name] is None:
                return str(existing.get(field_name) or "")
            return str(updates[field_name]).strip()[:limit]

        title = _str_field("title", 160) or existing["title"]
        brain_dump = _str_field("brain_dump", 6000)
        core_question = _str_field("core_question", 400)
        deadline = _str_field("deadline", 80)
        good_enough_bar = _str_field("good_enough_bar", 400)
        out_of_scope = _str_field("out_of_scope", 1000)
        chosen_option_id = _str_field("chosen_option_id", 64)
        decision_reason = _str_field("decision_reason", 1000)
        first_step = _str_field("first_step", 400)
        pivot_trigger = _str_field("pivot_trigger", 400)
        revisit_date = _str_field("revisit_date", 20)
        first_step_done = (
            bool(updates["first_step_done"])
            if "first_step_done" in updates and updates["first_step_done"] is not None
            else bool(existing.get("first_step_done"))
        )
        confidence = existing.get("confidence")
        if "confidence" in updates:
            confidence = (
                None
                if updates["confidence"] is None or updates["confidence"] == ""
                else _clamp_int(updates["confidence"], 1, 5, 3)
            )

        decided_at = existing.get("decided_at") or ""
        if status == "decided" and not decided_at:
            decided_at = utc_now_iso()
        elif status == "active":
            decided_at = ""

        guided = dict(existing.get("guided") or {})
        prev_max = _clamp_int(guided.get("max_step_reached"), 1, max_step, existing["current_step"])
        next_max = max(prev_max, current_step)
        if status in ("decided", "archived"):
            next_max = max_step
        guided["max_step_reached"] = next_max

        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE decisions
                   SET title = ?, mode = ?, status = ?, current_step = ?,
                       brain_dump = ?, core_question = ?, reversibility = ?,
                       deadline = ?, good_enough_bar = ?, out_of_scope = ?,
                       stress_test_json = ?, guided_json = ?, chosen_option_id = ?, decision_reason = ?,
                       first_step = ?, first_step_done = ?, pivot_trigger = ?,
                       confidence = ?, revisit_date = ?, decided_at = ?, updated_at = ?
                 WHERE id = ? AND user_id = ?
                """,
                (
                    title,
                    mode,
                    status,
                    current_step,
                    brain_dump,
                    core_question,
                    reversibility,
                    deadline,
                    good_enough_bar,
                    out_of_scope,
                    json.dumps(stress),
                    json.dumps(guided, ensure_ascii=False),
                    chosen_option_id,
                    decision_reason,
                    first_step,
                    1 if first_step_done else 0,
                    pivot_trigger,
                    confidence,
                    revisit_date,
                    decided_at,
                    now,
                    decision_id,
                    user_id,
                ),
            )
        return self.get_decision_bundle(user_id, decision_id)

    def promote_to_deep(self, user_id: str, decision_id: str) -> dict[str, Any] | None:
        existing = self.get_decision_bundle(user_id, decision_id)
        if not existing:
            return None
        if existing["mode"] in ("deep", "guided"):
            return existing
        step_map = {1: 1, 2: 4, 3: 5}
        next_step = step_map.get(int(existing["current_step"]), 2)
        return self.update_decision(user_id, decision_id, {"mode": "deep", "current_step": next_step})

    def delete_decision(self, user_id: str, decision_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM decisions WHERE id = ? AND user_id = ?",
                (decision_id, user_id),
            )
            return cur.rowcount > 0

    def restore_decision_full_state(
        self,
        user_id: str,
        decision_id: str,
        snapshot: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Atomically restore a decision and its child rows from a pre-mutation bundle snapshot (10s Undo)."""
        now = utc_now_iso()
        stress = dict(DEFAULT_STRESS_TEST)
        raw_st = snapshot.get("stress_test")
        if isinstance(raw_st, dict):
            for key in DEFAULT_STRESS_TEST:
                if key in raw_st:
                    stress[key] = bool(raw_st[key]) if key == "info_check_done" else str(raw_st[key] or "")
        guided = snapshot.get("guided") if isinstance(snapshot.get("guided"), dict) else {}

        with self._connect() as conn:
            if not self._decision_exists(conn, user_id, decision_id):
                return None
            conn.execute(
                """
                UPDATE decisions
                   SET title = ?, mode = ?, status = ?, current_step = ?, template_key = ?,
                       brain_dump = ?, core_question = ?, reversibility = ?, deadline = ?,
                       good_enough_bar = ?, out_of_scope = ?, stress_test_json = ?,
                       chosen_option_id = ?, decision_reason = ?, first_step = ?,
                       first_step_done = ?, pivot_trigger = ?, confidence = ?,
                       revisit_date = ?, decided_at = ?, pairwise_completed_at = ?,
                       guided_json = ?, updated_at = ?
                 WHERE id = ? AND user_id = ?
                """,
                (
                    str(snapshot.get("title") or "Untitled decision")[:160],
                    str(snapshot.get("mode") or DEFAULT_MODE),
                    str(snapshot.get("status") or "active"),
                    int(snapshot.get("current_step") or 1),
                    str(snapshot.get("template_key") or ""),
                    str(snapshot.get("brain_dump") or ""),
                    str(snapshot.get("core_question") or ""),
                    str(snapshot.get("reversibility") or "two_way"),
                    str(snapshot.get("deadline") or ""),
                    str(snapshot.get("good_enough_bar") or ""),
                    str(snapshot.get("out_of_scope") or ""),
                    json.dumps(stress, ensure_ascii=False),
                    str(snapshot.get("chosen_option_id") or ""),
                    str(snapshot.get("decision_reason") or ""),
                    str(snapshot.get("first_step") or ""),
                    1 if snapshot.get("first_step_done") else 0,
                    str(snapshot.get("pivot_trigger") or ""),
                    snapshot.get("confidence"),
                    str(snapshot.get("revisit_date") or ""),
                    str(snapshot.get("decided_at") or ""),
                    str(snapshot.get("pairwise_completed_at") or ""),
                    json.dumps(guided, ensure_ascii=False),
                    now,
                    decision_id,
                    user_id,
                ),
            )
            conn.execute(
                "DELETE FROM decision_scores WHERE decision_id = ? AND user_id = ?",
                (decision_id, user_id),
            )
            conn.execute(
                "DELETE FROM decision_options WHERE decision_id = ? AND user_id = ?",
                (decision_id, user_id),
            )
            conn.execute(
                "DELETE FROM decision_criteria WHERE decision_id = ? AND user_id = ?",
                (decision_id, user_id),
            )
            conn.execute(
                "DELETE FROM decision_parked WHERE decision_id = ? AND user_id = ?",
                (decision_id, user_id),
            )

            for idx, opt in enumerate(snapshot.get("options") or []):
                if not isinstance(opt, dict) or not opt.get("id"):
                    continue
                conn.execute(
                    """
                    INSERT INTO decision_options (
                        id, decision_id, user_id, title, summary, pros_json, cons_json,
                        status, gut_reaction, gut_note, sort_order, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(opt["id"]),
                        decision_id,
                        user_id,
                        str(opt.get("title") or ""),
                        str(opt.get("summary") or ""),
                        json.dumps(_clean_str_list(opt.get("pros") or [])),
                        json.dumps(_clean_str_list(opt.get("cons") or [])),
                        str(opt.get("status") or "active"),
                        str(opt.get("gut_reaction") or ""),
                        str(opt.get("gut_note") or ""),
                        int(opt.get("sort_order", idx)),
                        str(opt.get("created_at") or now),
                        str(opt.get("updated_at") or now),
                    ),
                )

            for idx, crit in enumerate(snapshot.get("criteria") or []):
                if not isinstance(crit, dict) or not crit.get("id"):
                    continue
                conn.execute(
                    """
                    INSERT INTO decision_criteria (
                        id, decision_id, user_id, name, description, weight,
                        is_dealbreaker, sort_order, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(crit["id"]),
                        decision_id,
                        user_id,
                        str(crit.get("name") or ""),
                        str(crit.get("description") or ""),
                        _clamp_int(crit.get("weight"), 1, 5, 3),
                        1 if crit.get("is_dealbreaker") else 0,
                        int(crit.get("sort_order", idx)),
                        str(crit.get("created_at") or now),
                        str(crit.get("updated_at") or now),
                    ),
                )

            for sc in snapshot.get("scores") or []:
                if not isinstance(sc, dict) or not sc.get("option_id") or not sc.get("criterion_id"):
                    continue
                conn.execute(
                    """
                    INSERT OR REPLACE INTO decision_scores (
                        decision_id, user_id, option_id, criterion_id, score,
                        dealbreaker_failed, note, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        decision_id,
                        user_id,
                        str(sc["option_id"]),
                        str(sc["criterion_id"]),
                        _clamp_int(sc.get("score"), 1, 5, 3),
                        1 if sc.get("dealbreaker_failed") else 0,
                        str(sc.get("note") or ""),
                        str(sc.get("updated_at") or now),
                    ),
                )

            for prk in snapshot.get("parked") or []:
                if not isinstance(prk, dict) or not prk.get("id"):
                    continue
                conn.execute(
                    """
                    INSERT INTO decision_parked (
                        id, decision_id, user_id, kind, text, resolved, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(prk["id"]),
                        decision_id,
                        user_id,
                        str(prk.get("kind") or "worry"),
                        str(prk.get("text") or ""),
                        1 if prk.get("resolved") else 0,
                        str(prk.get("created_at") or now),
                    ),
                )

        return self.get_decision_bundle(user_id, decision_id)
