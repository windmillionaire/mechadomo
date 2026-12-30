from __future__ import annotations

import json
from typing import Any

from app.db.base import FocusDBBase
from app.db.schema import (
    FACET_SLOTS,
    _clean_value_map,
    _loads_json,
    _normalize_facet_config,
    _normalize_options,
    default_facet_config,
    new_id,
    utc_now_iso,
)


class UsersProfileMixin(FocusDBBase):
    """Users, profile metadata, and customizable 1-3 button-bar facets."""

    def upsert_user(self, *, email: str, name: str, picture: str, role: str) -> dict[str, Any]:
        now = utc_now_iso()
        norm_email = email.strip().lower()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
            if row:
                uid = str(row["id"])
                conn.execute(
                    "UPDATE users SET name = ?, picture = ?, role = ?, last_seen_at = ? WHERE id = ?",
                    (name or row["name"], picture or row["picture"], role, now, uid),
                )
            else:
                uid = new_id("usr")
                conn.execute(
                    "INSERT INTO users (id, email, name, picture, role, created_at, last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (uid, norm_email, name or norm_email.split("@")[0], picture or "", role, now, now),
                )
            conn.execute(
                """
                INSERT OR IGNORE INTO user_profile (user_id, timezone, med_name, med_typical_dose, notes, created_at, updated_at)
                VALUES (?, '', '', '', '', ?, ?)
                """,
                (uid, now, now),
            )
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
            assert updated is not None
            return dict(updated)

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def get_profile(self, user_id: str) -> dict[str, Any]:
        now = utc_now_iso()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM user_profile WHERE user_id = ?", (user_id,)).fetchone()
            if not row:
                conn.execute(
                    "INSERT OR IGNORE INTO user_profile (user_id, timezone, med_name, med_typical_dose, notes, created_at, updated_at) VALUES (?, '', '', '', '', ?, ?)",
                    (user_id, now, now),
                )
                row = conn.execute("SELECT * FROM user_profile WHERE user_id = ?", (user_id,)).fetchone()
            assert row is not None
            return dict(row)

    def update_profile(self, user_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        allowed = {"timezone", "med_name", "med_typical_dose", "notes"}
        cols: list[str] = []
        vals: list[Any] = []
        for k, v in updates.items():
            if k not in allowed:
                continue
            limit = 1000 if k == "notes" else 120
            cols.append(f"{k} = ?")
            vals.append(str(v or "").strip()[:limit])
        with self.transaction() as conn:
            self.get_profile(user_id)
            if cols:
                cols.append("updated_at = ?")
                vals.append(utc_now_iso())
                vals.append(user_id)
                conn.execute(f"UPDATE user_profile SET {', '.join(cols)} WHERE user_id = ?", vals)
            return self.get_profile(user_id)

    def get_facet_config(self, user_id: str) -> dict[str, Any]:
        prof = self.get_profile(user_id)
        raw_cfg = _loads_json(prof.get("facet_config_json"), {})
        raw_hist = _loads_json(prof.get("facet_history_json"), [])
        return _normalize_facet_config(raw_cfg, raw_hist)

    def update_facet_config(
        self,
        user_id: str,
        updates: dict[str, Any],
        *,
        continuity: str = "mapped",
        value_maps: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self.transaction() as conn:
            cur = self.get_facet_config(user_id)
            now = utc_now_iso()
            raw_facets = updates.get("facets")
            facets_in: dict[str, Any] = dict(raw_facets) if isinstance(raw_facets, dict) else {}
            # Also allow flat slot keys at top level for resilience with LLM payloads
            for slot in FACET_SLOTS:
                slot_val = updates.get(slot)
                if slot not in facets_in and isinstance(slot_val, dict):
                    facets_in[slot] = slot_val

            def _norm_cont(raw_c: Any) -> str:
                c = str(raw_c or continuity or "mapped").strip().lower()
                if c in {"discontinuous", "fresh", "reset", "new", "new_metric", "break"}:
                    return "discontinuous"
                return "mapped"

            history = list(cur.get("history") or [])
            remaps_to_apply: list[tuple[str, dict[int, int]]] = []
            vmaps_dict = value_maps if isinstance(value_maps, dict) else {}

            for slot in FACET_SLOTS:
                patch = facets_in.get(slot)
                if not isinstance(patch, dict):
                    continue
                prev = cur["facets"][slot]
                next_label = prev["label"]
                if "label" in patch and str(patch.get("label") or "").strip():
                    next_label = str(patch["label"]).strip()[:24]
                next_options = (
                    _normalize_options(patch.get("options"), prev["options"])
                    if "options" in patch
                    else dict(prev["options"])
                )
                next_enabled = bool(patch["enabled"]) if "enabled" in patch else bool(prev["enabled"])
                slot_cont = _norm_cont(patch.get("continuity") or continuity)

                raw_vm = patch.get("value_map") if "value_map" in patch else vmaps_dict.get(slot)
                clean_vm = _clean_value_map(raw_vm) if slot_cont == "mapped" else None

                meaning_changed = next_label != prev["label"] or next_options != prev["options"]
                next_eff = prev.get("effective_from", "")
                if meaning_changed or clean_vm:
                    if slot_cont == "discontinuous":
                        next_eff = now
                    elif clean_vm:
                        remaps_to_apply.append((slot, clean_vm))
                    history.append(
                        {
                            "changed_at": now,
                            "slot": slot,
                            "old_label": prev["label"],
                            "old_options": dict(prev["options"]),
                            "new_label": next_label,
                            "new_options": dict(next_options),
                            "continuity": slot_cont,
                            "value_map": {str(k): v for k, v in clean_vm.items()} if clean_vm else None,
                        }
                    )
                elif slot_cont == "discontinuous" and patch.get("reset_effective_from"):
                    next_eff = now

                cur["facets"][slot] = {
                    "label": next_label,
                    "options": next_options,
                    "enabled": next_enabled,
                    "effective_from": next_eff,
                }

            if "show_meds" in updates:
                sm = updates.get("show_meds")
                cur["show_meds"] = None if sm is None else bool(sm)

            history = history[-50:]
            stored_cfg = {"facets": cur["facets"], "show_meds": cur["show_meds"]}

            for slot, vm in remaps_to_apply:
                if slot not in FACET_SLOTS:
                    continue
                conn.execute(
                    f"""
                    UPDATE moment_pulses
                    SET {slot} = CASE {slot}
                        WHEN 1 THEN ?
                        WHEN 2 THEN ?
                        WHEN 3 THEN ?
                        ELSE {slot}
                    END
                    WHERE user_id = ? AND {slot} IN (1, 2, 3)
                    """,
                    (vm[1], vm[2], vm[3], user_id),
                )
                conn.execute(
                    f"""
                    UPDATE daily_logs
                    SET {slot} = CASE {slot}
                        WHEN 1 THEN ?
                        WHEN 2 THEN ?
                        WHEN 3 THEN ?
                        ELSE {slot}
                    END
                    WHERE user_id = ? AND {slot} IN (1, 2, 3)
                    """,
                    (vm[1], vm[2], vm[3], user_id),
                )
            conn.execute(
                """
                UPDATE user_profile
                SET facet_config_json = ?, facet_history_json = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (json.dumps(stored_cfg), json.dumps(history), now, user_id),
            )
            return self.get_facet_config(user_id)

    def reset_facet_config(self, user_id: str) -> dict[str, Any]:
        with self.transaction() as conn:
            cur = self.get_facet_config(user_id)
            defaults = default_facet_config()
            now = utc_now_iso()
            history = list(cur.get("history") or [])
            for slot in FACET_SLOTS:
                prev = cur["facets"][slot]
                dflt = defaults["facets"][slot]
                if prev["label"] != dflt["label"] or prev["options"] != dflt["options"] or prev.get("effective_from"):
                    history.append(
                        {
                            "changed_at": now,
                            "slot": slot,
                            "old_label": prev["label"],
                            "old_options": dict(prev["options"]),
                            "new_label": dflt["label"],
                            "new_options": dict(dflt["options"]),
                            "continuity": "mapped",
                            "value_map": None,
                        }
                    )
            history = history[-50:]
            stored_cfg = {"facets": defaults["facets"], "show_meds": None}
            conn.execute(
                """
                UPDATE user_profile
                SET facet_config_json = ?, facet_history_json = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (json.dumps(stored_cfg), json.dumps(history), now, user_id),
            )
            return self.get_facet_config(user_id)

    def snapshot_facets_state(self, user_id: str, *, include_entries: bool = False) -> dict[str, Any]:
        prof = self.get_profile(user_id)
        snap: dict[str, Any] = {
            "facet_config_json": str(prof.get("facet_config_json") or ""),
            "facet_history_json": str(prof.get("facet_history_json") or "[]"),
            "include_entries": bool(include_entries),
        }
        if include_entries:
            with self._connect() as conn:
                snap["pulses"] = [
                    {"id": r["id"], "focus": r["focus"], "mood": r["mood"], "energy": r["energy"]}
                    for r in conn.execute(
                        "SELECT id, focus, mood, energy FROM moment_pulses WHERE user_id = ?",
                        (user_id,),
                    ).fetchall()
                ]
                snap["daily_logs"] = [
                    {"id": r["id"], "focus": r["focus"], "mood": r["mood"], "energy": r["energy"]}
                    for r in conn.execute(
                        "SELECT id, focus, mood, energy FROM daily_logs WHERE user_id = ?",
                        (user_id,),
                    ).fetchall()
                ]
        return snap

    def restore_facets_state(self, user_id: str, snapshot: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        with self.transaction() as conn:
            self.get_profile(user_id)
            conn.execute(
                """
                UPDATE user_profile
                SET facet_config_json = ?, facet_history_json = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (
                    str(snapshot.get("facet_config_json") or ""),
                    str(snapshot.get("facet_history_json") or "[]"),
                    now,
                    user_id,
                ),
            )
            if snapshot.get("include_entries"):
                for p in snapshot.get("pulses") or []:
                    conn.execute(
                        "UPDATE moment_pulses SET focus = ?, mood = ?, energy = ? WHERE id = ? AND user_id = ?",
                        (p.get("focus"), p.get("mood"), p.get("energy"), p["id"], user_id),
                    )
                for d in snapshot.get("daily_logs") or []:
                    conn.execute(
                        "UPDATE daily_logs SET focus = ?, mood = ?, energy = ? WHERE id = ? AND user_id = ?",
                        (d.get("focus"), d.get("mood"), d.get("energy"), d["id"], user_id),
                    )
            return self.get_facet_config(user_id)
