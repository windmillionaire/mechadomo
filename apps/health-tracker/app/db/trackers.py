"""Custom trackers, timestamped tracker logs, and daily check-in state persistence."""

from __future__ import annotations

from datetime import date
from typing import Any

from app.db.schema import (
    VALID_TRACKER_AGGREGATIONS,
    VALID_TRACKER_CADENCES,
    VALID_TRACKER_GOOD_DIRS,
    VALID_TRACKER_INPUT_TYPES,
    BaseDatabase,
    _json_dumps,
    _row_to_daily_checkin,
    _row_to_tracker,
    _row_to_tracker_log,
    new_id,
    normalize_scale_labels,
    slugify_tracker_key,
    utc_now,
)


def _default_aggregation_for(input_type: str, cadence: str) -> str:
    if input_type == "boolean":
        return "any"
    if input_type == "number":
        return "sum" if cadence == "multi_daily" else "latest"
    return "avg"


class TrackersMixin(BaseDatabase):
    # ── Custom Trackers ───────────────────────────────────────────────────────

    def create_tracker(self, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        tid = str(data.get("id") or "").strip() or new_id("trk")
        label = str(data.get("label") or "").strip()[:64]
        if not label:
            raise ValueError("Tracker label is required.")

        raw_key = str(data.get("key") or "").strip() or label
        base_key = slugify_tracker_key(raw_key) or "metric"

        input_type = str(data.get("input_type") or "scale").strip().lower()
        if input_type not in VALID_TRACKER_INPUT_TYPES:
            input_type = "scale"

        cadence = str(data.get("cadence") or "daily").strip().lower()
        if cadence not in VALID_TRACKER_CADENCES:
            cadence = "daily"

        raw_agg = str(data.get("aggregation") or "").strip().lower()
        aggregation = (
            raw_agg
            if raw_agg in VALID_TRACKER_AGGREGATIONS
            else _default_aggregation_for(input_type, cadence)
        )
        if input_type == "boolean":
            aggregation = "any"

        good_dir = str(data.get("good_dir") or "higher").strip().lower()
        if good_dir not in VALID_TRACKER_GOOD_DIRS:
            good_dir = "higher"

        scale_min = 1
        scale_max = 5
        if input_type == "scale":
            try:
                raw_max = int(data.get("scale_max") or 5)
            except (TypeError, ValueError):
                raw_max = 5
            scale_max = 3 if raw_max <= 3 else 5
            scale_labels = normalize_scale_labels(data.get("scale_labels"), scale_min, scale_max)
            unit = str(data.get("unit") or "").strip()[:20] or f"/{scale_max}"
        elif input_type == "boolean":
            scale_min = 0
            scale_max = 1
            scale_labels = {}
            unit = ""
        else:
            scale_min = 0
            scale_max = 0
            scale_labels = {}
            unit = str(data.get("unit") or "").strip()[:20]

        description = str(data.get("description") or "").strip()[:240]
        prompt_in_checkin = 1 if data.get("prompt_in_checkin", cadence != "as_needed") else 0
        active = 1 if data.get("active", True) else 0
        try:
            raw_sort = data.get("sort_order")
            sort_order = 100 if raw_sort is None else int(raw_sort)
        except (TypeError, ValueError):
            sort_order = 100
        is_sample = 1 if data.get("is_sample") else 0

        with self.connect() as conn:
            key = base_key
            suffix = 2
            while conn.execute(
                "SELECT 1 FROM custom_trackers WHERE user_id = ? AND key = ?",
                (user_id, key),
            ).fetchone():
                key = f"{base_key[:32]}_{suffix}"
                suffix += 1

            conn.execute(
                """
                INSERT INTO custom_trackers (
                    id, user_id, key, label, description, input_type,
                    scale_min, scale_max, scale_labels_json, unit,
                    cadence, aggregation, good_dir, prompt_in_checkin,
                    active, sort_order, is_sample, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tid,
                    user_id,
                    key,
                    label,
                    description,
                    input_type,
                    scale_min,
                    scale_max,
                    _json_dumps(scale_labels),
                    unit,
                    cadence,
                    aggregation,
                    good_dir,
                    prompt_in_checkin,
                    active,
                    sort_order,
                    is_sample,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM custom_trackers WHERE id = ? AND user_id = ?",
                (tid, user_id),
            ).fetchone()
            return _row_to_tracker(row)

    def get_tracker(self, user_id: str, tracker_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM custom_trackers WHERE id = ? AND user_id = ?",
                (tracker_id, user_id),
            ).fetchone()
            return _row_to_tracker(row) if row else None

    def get_tracker_by_key(self, user_id: str, key: str) -> dict[str, Any] | None:
        clean_key = slugify_tracker_key(key)
        if not clean_key:
            return None
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM custom_trackers WHERE user_id = ? AND key = ?",
                (user_id, clean_key),
            ).fetchone()
            return _row_to_tracker(row) if row else None

    def list_trackers(self, user_id: str, *, active_only: bool = False) -> list[dict[str, Any]]:
        clause = "user_id = ? AND active = 1" if active_only else "user_id = ?"
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM custom_trackers WHERE {clause} "
                "ORDER BY active DESC, sort_order ASC, created_at ASC",
                (user_id,),
            ).fetchall()
            return [_row_to_tracker(r) for r in rows]

    def update_tracker(self, user_id: str, tracker_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_tracker(user_id, tracker_id)
        if not existing:
            return None

        next_input_type = str(updates.get("input_type") or existing["input_type"]).strip().lower()
        if next_input_type not in VALID_TRACKER_INPUT_TYPES:
            next_input_type = existing["input_type"]

        cols: list[str] = []
        vals: list[Any] = []

        if "label" in updates and updates["label"] is not None:
            clean_lbl = str(updates["label"]).strip()[:64]
            if clean_lbl:
                cols.append("label = ?")
                vals.append(clean_lbl)
        if "description" in updates and updates["description"] is not None:
            cols.append("description = ?")
            vals.append(str(updates["description"]).strip()[:240])
        if "input_type" in updates and updates["input_type"] is not None:
            cols.append("input_type = ?")
            vals.append(next_input_type)

        scale_changed = (
            "scale_max" in updates
            or "scale_labels" in updates
            or next_input_type != existing["input_type"]
        )
        if scale_changed:
            if next_input_type == "scale":
                raw_max = updates.get("scale_max", existing.get("scale_max") or 5)
                try:
                    smax = 3 if int(raw_max) <= 3 else 5
                except (TypeError, ValueError):
                    smax = 5
                smin = 1
                raw_lbls = (
                    updates["scale_labels"]
                    if "scale_labels" in updates and updates["scale_labels"] is not None
                    else existing.get("scale_labels")
                )
                norm_lbls = normalize_scale_labels(raw_lbls, smin, smax)
                cols.extend(["scale_min = ?", "scale_max = ?", "scale_labels_json = ?"])
                vals.extend([smin, smax, _json_dumps(norm_lbls)])
                if "unit" not in updates:
                    cols.append("unit = ?")
                    vals.append(f"/{smax}")
            elif next_input_type == "boolean":
                cols.extend(["scale_min = ?", "scale_max = ?", "scale_labels_json = ?"])
                vals.extend([0, 1, "{}"])
                if "unit" not in updates:
                    cols.append("unit = ?")
                    vals.append("")
            else:
                cols.extend(["scale_min = ?", "scale_max = ?", "scale_labels_json = ?"])
                vals.extend([0, 0, "{}"])

        if "unit" in updates and updates["unit"] is not None:
            cols.append("unit = ?")
            vals.append(str(updates["unit"]).strip()[:20])
        if "cadence" in updates and updates["cadence"] is not None:
            cad = str(updates["cadence"]).strip().lower()
            if cad in VALID_TRACKER_CADENCES:
                cols.append("cadence = ?")
                vals.append(cad)
        if "aggregation" in updates and updates["aggregation"] is not None:
            agg = str(updates["aggregation"]).strip().lower()
            if agg in VALID_TRACKER_AGGREGATIONS:
                cols.append("aggregation = ?")
                vals.append("any" if next_input_type == "boolean" else agg)
        elif next_input_type == "boolean" and existing["input_type"] != "boolean":
            cols.append("aggregation = ?")
            vals.append("any")
        if "good_dir" in updates and updates["good_dir"] is not None:
            gd = str(updates["good_dir"]).strip().lower()
            if gd in VALID_TRACKER_GOOD_DIRS:
                cols.append("good_dir = ?")
                vals.append(gd)
        if "prompt_in_checkin" in updates and updates["prompt_in_checkin"] is not None:
            cols.append("prompt_in_checkin = ?")
            vals.append(1 if updates["prompt_in_checkin"] else 0)
        if "active" in updates and updates["active"] is not None:
            cols.append("active = ?")
            vals.append(1 if updates["active"] else 0)
        if "sort_order" in updates and updates["sort_order"] is not None:
            try:
                cols.append("sort_order = ?")
                vals.append(int(updates["sort_order"]))
            except (TypeError, ValueError):
                pass

        if not cols:
            return existing

        cols.append("updated_at = ?")
        vals.append(utc_now())
        vals.extend([tracker_id, user_id])
        with self.connect() as conn:
            cur = conn.execute(
                f"UPDATE custom_trackers SET {', '.join(cols)} WHERE id = ? AND user_id = ?",
                vals,
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM custom_trackers WHERE id = ? AND user_id = ?",
                (tracker_id, user_id),
            ).fetchone()
            return _row_to_tracker(row) if row else None

    def delete_tracker(self, user_id: str, tracker_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM custom_trackers WHERE id = ? AND user_id = ?",
                (tracker_id, user_id),
            )
            return cur.rowcount > 0

    # ── Custom Tracker Logs ───────────────────────────────────────────────────

    def create_tracker_log(
        self,
        user_id: str,
        tracker_id: str,
        data: dict[str, Any],
        *,
        replace_daily: bool = False,
    ) -> dict[str, Any]:
        tracker = self.get_tracker(user_id, tracker_id)
        if not tracker:
            raise ValueError("Tracker not found.")

        now = utc_now()
        local_date = str(data.get("local_date") or date.today().isoformat())[:10]
        occurred_at = str(data.get("occurred_at") or f"{local_date}T12:00")[:32]
        if len(occurred_at) == 5 and ":" in occurred_at:
            occurred_at = f"{local_date}T{occurred_at}"

        raw_val = data.get("value_num")
        if raw_val is None or raw_val == "":
            raise ValueError("value_num is required.")
        val = float(raw_val)
        if tracker["input_type"] == "scale":
            val = float(max(tracker["scale_min"], min(tracker["scale_max"], int(round(val)))))
        elif tracker["input_type"] == "boolean":
            val = 1.0 if val > 0 else 0.0
        else:
            val = round(val, 2)

        note = str(data.get("note") or "").strip()[:500]
        source = str(data.get("source") or "manual").strip()[:32]
        is_sample = 1 if data.get("is_sample") else 0

        with self.connect() as conn:
            if replace_daily:
                existing = conn.execute(
                    """
                    SELECT id FROM custom_tracker_logs
                    WHERE user_id = ? AND tracker_id = ? AND local_date = ?
                    ORDER BY occurred_at DESC, created_at DESC LIMIT 1
                    """,
                    (user_id, tracker_id, local_date),
                ).fetchone()
                if existing:
                    lid = str(existing["id"])
                    conn.execute(
                        """
                        UPDATE custom_tracker_logs
                        SET occurred_at = ?, value_num = ?, note = ?, source = ?, updated_at = ?
                        WHERE id = ? AND user_id = ?
                        """,
                        (occurred_at, val, note, source, now, lid, user_id),
                    )
                    row = conn.execute(
                        "SELECT * FROM custom_tracker_logs WHERE id = ? AND user_id = ?",
                        (lid, user_id),
                    ).fetchone()
                    return _row_to_tracker_log(row)

            lid = str(data.get("id") or "").strip() or new_id("tlg")
            conn.execute(
                """
                INSERT INTO custom_tracker_logs (
                    id, user_id, tracker_id, local_date, occurred_at,
                    value_num, note, source, is_sample, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    lid,
                    user_id,
                    tracker_id,
                    local_date,
                    occurred_at,
                    val,
                    note,
                    source,
                    is_sample,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM custom_tracker_logs WHERE id = ? AND user_id = ?",
                (lid, user_id),
            ).fetchone()
            return _row_to_tracker_log(row)

    def get_tracker_log(self, user_id: str, log_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM custom_tracker_logs WHERE id = ? AND user_id = ?",
                (log_id, user_id),
            ).fetchone()
            return _row_to_tracker_log(row) if row else None

    def list_tracker_logs(
        self,
        user_id: str,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
        tracker_id: str | None = None,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if start_date:
            clauses.append("local_date >= ?")
            params.append(start_date[:10])
        if end_date:
            clauses.append("local_date <= ?")
            params.append(end_date[:10])
        if tracker_id:
            clauses.append("tracker_id = ?")
            params.append(tracker_id)
        params.append(max(1, min(limit, 3000)))
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM custom_tracker_logs WHERE {' AND '.join(clauses)} "
                "ORDER BY local_date DESC, occurred_at DESC, created_at DESC LIMIT ?",
                params,
            ).fetchall()
            return [_row_to_tracker_log(r) for r in rows]

    def update_tracker_log(self, user_id: str, log_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_tracker_log(user_id, log_id)
        if not existing:
            return None
        tracker = self.get_tracker(user_id, existing["tracker_id"])
        cols: list[str] = []
        vals: list[Any] = []

        if "local_date" in updates and updates["local_date"]:
            cols.append("local_date = ?")
            vals.append(str(updates["local_date"])[:10])
        if "occurred_at" in updates and updates["occurred_at"]:
            occ = str(updates["occurred_at"])[:32]
            cols.append("occurred_at = ?")
            vals.append(occ)
            if "local_date" not in updates and len(occ) >= 10:
                cols.append("local_date = ?")
                vals.append(occ[:10])
        if "value_num" in updates and updates["value_num"] is not None:
            val = float(updates["value_num"])
            if tracker and tracker["input_type"] == "scale":
                val = float(max(tracker["scale_min"], min(tracker["scale_max"], int(round(val)))))
            elif tracker and tracker["input_type"] == "boolean":
                val = 1.0 if val > 0 else 0.0
            else:
                val = round(val, 2)
            cols.append("value_num = ?")
            vals.append(val)
        if "note" in updates and updates["note"] is not None:
            cols.append("note = ?")
            vals.append(str(updates["note"]).strip()[:500])

        if not cols:
            return existing
        cols.append("updated_at = ?")
        vals.append(utc_now())
        vals.extend([log_id, user_id])
        with self.connect() as conn:
            cur = conn.execute(
                f"UPDATE custom_tracker_logs SET {', '.join(cols)} WHERE id = ? AND user_id = ?",
                vals,
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM custom_tracker_logs WHERE id = ? AND user_id = ?",
                (log_id, user_id),
            ).fetchone()
            return _row_to_tracker_log(row) if row else None

    def delete_tracker_log(self, user_id: str, log_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM custom_tracker_logs WHERE id = ? AND user_id = ?",
                (log_id, user_id),
            )
            return cur.rowcount > 0

    # ── Daily Check-In State ──────────────────────────────────────────────────

    def get_daily_checkin(self, user_id: str, local_date: str) -> dict[str, Any]:
        ld = str(local_date or date.today().isoformat())[:10]
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM daily_checkins WHERE user_id = ? AND local_date = ?",
                (user_id, ld),
            ).fetchone()
            if row:
                return _row_to_daily_checkin(row)
        return {"user_id": user_id, "local_date": ld, "completed_at": "", "skipped_keys": [], "updated_at": ""}

    def mark_daily_checkin_completed(self, user_id: str, local_date: str) -> dict[str, Any]:
        ld = str(local_date or date.today().isoformat())[:10]
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO daily_checkins (user_id, local_date, completed_at, skipped_keys_json, updated_at)
                VALUES (?, ?, ?, '[]', ?)
                ON CONFLICT(user_id, local_date) DO UPDATE SET
                    completed_at = excluded.completed_at,
                    updated_at = excluded.updated_at
                """,
                (user_id, ld, now, now),
            )
            row = conn.execute(
                "SELECT * FROM daily_checkins WHERE user_id = ? AND local_date = ?",
                (user_id, ld),
            ).fetchone()
            return _row_to_daily_checkin(row)

    def set_daily_checkin_skipped(
        self,
        user_id: str,
        local_date: str,
        key: str,
        *,
        skipped: bool = True,
    ) -> dict[str, Any]:
        ld = str(local_date or date.today().isoformat())[:10]
        clean_key = str(key or "").strip()[:64]
        if not clean_key:
            return self.get_daily_checkin(user_id, ld)
        now = utc_now()
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM daily_checkins WHERE user_id = ? AND local_date = ?",
                (user_id, ld),
            ).fetchone()
            cur_skips: list[str] = []
            completed_at = ""
            if existing:
                parsed = _row_to_daily_checkin(existing)
                cur_skips = list(parsed["skipped_keys"])
                completed_at = str(parsed.get("completed_at") or "")
            if skipped and clean_key not in cur_skips:
                cur_skips.append(clean_key)
            elif not skipped and clean_key in cur_skips:
                cur_skips = [k for k in cur_skips if k != clean_key]
            cur_skips = cur_skips[:40]
            conn.execute(
                """
                INSERT INTO daily_checkins (user_id, local_date, completed_at, skipped_keys_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id, local_date) DO UPDATE SET
                    skipped_keys_json = excluded.skipped_keys_json,
                    updated_at = excluded.updated_at
                """,
                (user_id, ld, completed_at, _json_dumps(cur_skips), now),
            )
            row = conn.execute(
                "SELECT * FROM daily_checkins WHERE user_id = ? AND local_date = ?",
                (user_id, ld),
            ).fetchone()
            return _row_to_daily_checkin(row)
