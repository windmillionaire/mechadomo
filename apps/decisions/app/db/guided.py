"""Atomic guided-mode state storage (step notes cache, frame answers, rank base, checks)."""

from __future__ import annotations

import json
from typing import Any

from app.db.schema import BaseDecisionsDB, _loads_json, utc_now_iso


class GuidedMixin(BaseDecisionsDB):
    def update_guided(self, user_id: str, decision_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        """Shallow-merge guided-flow state (AI notes cache, answers) into decisions.guided_json."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT guided_json FROM decisions WHERE id = ? AND user_id = ?",
                (decision_id, user_id),
            ).fetchone()
            if not row:
                return None
            cur = _loads_json(row["guided_json"], {})
            if not isinstance(cur, dict):
                cur = {}
            for key, val in patch.items():
                if val is None:
                    cur.pop(key, None)
                else:
                    cur[key] = val
            conn.execute(
                "UPDATE decisions SET guided_json = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (json.dumps(cur, ensure_ascii=False), utc_now_iso(), decision_id, user_id),
            )
            return cur

    def set_guided_note(
        self, user_id: str, decision_id: str, step: str, note: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Atomically store one step's cached guide note without clobbering other steps."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT guided_json FROM decisions WHERE id = ? AND user_id = ?",
                (decision_id, user_id),
            ).fetchone()
            if not row:
                return None
            cur = _loads_json(row["guided_json"], {})
            if not isinstance(cur, dict):
                cur = {}
            notes = cur.get("notes")
            notes_dict = dict(notes) if isinstance(notes, dict) else {}
            notes_dict[step] = note
            cur["notes"] = notes_dict
            step_idx = {"frame": 1, "options": 2, "priorities": 3, "rank": 4, "check": 5, "decide": 6}.get(step, 1)
            prev_max = int(cur.get("max_step_reached") or 1)
            if step_idx > prev_max:
                cur["max_step_reached"] = step_idx
            conn.execute(
                "UPDATE decisions SET guided_json = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (json.dumps(cur, ensure_ascii=False), utc_now_iso(), decision_id, user_id),
            )
            return cur

    def merge_guided_dict(
        self,
        user_id: str,
        decision_id: str,
        section: str,
        updates: dict[str, Any],
        *,
        max_keys: int = 60,
    ) -> dict[str, Any] | None:
        """Atomically merge key/value entries into a nested dict inside guided_json."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT guided_json FROM decisions WHERE id = ? AND user_id = ?",
                (decision_id, user_id),
            ).fetchone()
            if not row:
                return None
            cur = _loads_json(row["guided_json"], {})
            if not isinstance(cur, dict):
                cur = {}
            existing = cur.get(section)
            bucket = dict(existing) if isinstance(existing, dict) else {}
            for k, v in updates.items():
                if v is None or v == "":
                    bucket.pop(k, None)
                else:
                    bucket[k] = v
            if max_keys > 0 and len(bucket) > max_keys:
                keep = list(bucket.keys())[-max_keys:]
                bucket = {k: bucket[k] for k in keep}
            cur[section] = bucket
            conn.execute(
                "UPDATE decisions SET guided_json = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (json.dumps(cur, ensure_ascii=False), utc_now_iso(), decision_id, user_id),
            )
            return cur

    def ensure_guided_rank_base(
        self, user_id: str, decision_id: str, weights_by_id: dict[str, int]
    ) -> dict[str, Any] | None:
        """Atomically record starting weights for criteria not yet snapshotted in rank_base_weights."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT guided_json FROM decisions WHERE id = ? AND user_id = ?",
                (decision_id, user_id),
            ).fetchone()
            if not row:
                return None
            cur = _loads_json(row["guided_json"], {})
            if not isinstance(cur, dict):
                cur = {}
            existing = cur.get("rank_base_weights")
            base = dict(existing) if isinstance(existing, dict) else {}
            changed = False
            for cid, w in weights_by_id.items():
                if cid not in base:
                    base[cid] = int(w)
                    changed = True
            if changed:
                cur["rank_base_weights"] = base
                conn.execute(
                    "UPDATE decisions SET guided_json = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                    (json.dumps(cur, ensure_ascii=False), utc_now_iso(), decision_id, user_id),
                )
            return cur

    def record_guided_check(
        self, user_id: str, decision_id: str, key: str, chosen: str, *, max_items: int = 60
    ) -> dict[str, Any] | None:
        """Atomically record a Check head-to-head choice in check_answered and check_answers."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT guided_json FROM decisions WHERE id = ? AND user_id = ?",
                (decision_id, user_id),
            ).fetchone()
            if not row:
                return None
            cur = _loads_json(row["guided_json"], {})
            if not isinstance(cur, dict):
                cur = {}
            answered = list(cur.get("check_answered") or [])
            if key not in answered:
                answered.append(key)
            answered = answered[-max_items:]
            raw_answers = cur.get("check_answers")
            answers: dict[str, Any] = dict(raw_answers) if isinstance(raw_answers, dict) else {}
            answers[key] = chosen
            if len(answers) > max_items:
                keep = set(answered)
                answers = {k: v for k, v in answers.items() if k in keep}
            cur["check_answered"] = answered
            cur["check_answers"] = answers
            conn.execute(
                "UPDATE decisions SET guided_json = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (json.dumps(cur, ensure_ascii=False), utc_now_iso(), decision_id, user_id),
            )
            return cur
