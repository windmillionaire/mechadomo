"""Generalized goal presets, metric configurations, and continuous/Health-synced metric values."""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from typing import TYPE_CHECKING, Any

from app.db.base import FocusDBBase
from app.db.schema import _loads_json, new_id, utc_now_iso
from app.presets import (
    PRESETS,
    metrics_to_legacy_facet_config,
    normalize_metrics_config,
    preset_metrics,
    slugify_metric_key,
)


class MetricsMixin(FocusDBBase):
    """Per-user goal preset, generalized outcome metrics, and numeric metric_values storage."""

    if TYPE_CHECKING:
        def get_profile(self, user_id: str) -> dict[str, Any]: ...
        def get_facet_config(self, user_id: str) -> dict[str, Any]: ...

    def get_goal_and_metrics(self, user_id: str) -> dict[str, Any]:
        prof = self.get_profile(user_id)
        preset_key = str(prof.get("goal_preset") or "focus").strip().lower()
        if preset_key not in PRESETS:
            preset_key = "focus"
        goal_statement = str(prof.get("goal_statement") or "").strip()
        raw_metrics = _loads_json(prof.get("metrics_config_json"), None)
        legacy_fc = self.get_facet_config(user_id)
        metrics = normalize_metrics_config(
            raw_metrics,
            fallback_facet_config=legacy_fc,
            preset_key=preset_key,
        )
        return {
            "goal_preset": preset_key,
            "goal_statement": goal_statement,
            "metrics": metrics,
        }

    def update_goal_and_metrics(
        self,
        user_id: str,
        *,
        goal_preset: str | None = None,
        goal_statement: str | None = None,
        metrics: list[dict[str, Any]] | None = None,
        apply_preset: bool = False,
        health_bridge_available: bool = False,
    ) -> dict[str, Any]:
        with self.transaction() as conn:
            cur = self.get_goal_and_metrics(user_id)
            now = utc_now_iso()

            next_preset = cur["goal_preset"]
            if goal_preset is not None:
                cand = str(goal_preset).strip().lower()
                if cand in PRESETS:
                    next_preset = cand

            next_goal = cur["goal_statement"]
            if goal_statement is not None:
                next_goal = str(goal_statement).strip()[:280]
            elif apply_preset:
                next_goal = str((PRESETS.get(next_preset) or {}).get("default_goal") or "")

            if apply_preset and metrics is None:
                next_metrics = preset_metrics(
                    next_preset, health_bridge_available=health_bridge_available
                )
            elif metrics is not None:
                next_metrics = normalize_metrics_config(metrics, preset_key=next_preset)
            else:
                next_metrics = cur["metrics"]

            legacy_fc = metrics_to_legacy_facet_config(next_metrics)
            stored_legacy = {"facets": legacy_fc["facets"], "show_meds": False}

            conn.execute(
                """
                UPDATE user_profile
                SET goal_preset = ?, goal_statement = ?, metrics_config_json = ?,
                    facet_config_json = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (
                    next_preset,
                    next_goal,
                    json.dumps(next_metrics),
                    json.dumps(stored_legacy),
                    now,
                    user_id,
                ),
            )

            # When explicitly applying a preset, ensure its starter tags are available
            if apply_preset:
                starter_tags = (PRESETS.get(next_preset) or {}).get("starter_tags") or []
                for idx, (slug, label) in enumerate(starter_tags):
                    conn.execute(
                        """
                        INSERT INTO user_tags (id, user_id, slug, label, category, source, active, sort_order, created_at)
                        VALUES (?, ?, ?, ?, 'context', 'default', 1, ?, ?)
                        ON CONFLICT(user_id, slug) DO UPDATE SET active = 1, label = excluded.label
                        """,
                        (new_id("tag"), user_id, slug, label, (idx + 1) * 10, now),
                    )

        return self.get_goal_and_metrics(user_id)

    def snapshot_metrics_state(self, user_id: str) -> dict[str, Any]:
        prof = self.get_profile(user_id)
        return {
            "goal_preset": str(prof.get("goal_preset") or "focus"),
            "goal_statement": str(prof.get("goal_statement") or ""),
            "metrics_config_json": str(prof.get("metrics_config_json") or ""),
            "facet_config_json": str(prof.get("facet_config_json") or ""),
        }

    def restore_metrics_state(self, user_id: str, snapshot: dict[str, Any]) -> dict[str, Any]:
        now = utc_now_iso()
        with self.transaction() as conn:
            self.get_profile(user_id)
            conn.execute(
                """
                UPDATE user_profile
                SET goal_preset = ?, goal_statement = ?, metrics_config_json = ?,
                    facet_config_json = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (
                    str(snapshot.get("goal_preset") or "focus"),
                    str(snapshot.get("goal_statement") or ""),
                    str(snapshot.get("metrics_config_json") or ""),
                    str(snapshot.get("facet_config_json") or ""),
                    now,
                    user_id,
                ),
            )
        return self.get_goal_and_metrics(user_id)

    @staticmethod
    def _row_to_metric_value(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["value_num"] = float(d["value_num"])
        return d

    def upsert_metric_value(
        self,
        user_id: str,
        *,
        local_date: str,
        metric_key: str,
        value_num: float,
        occurred_at: str = "",
        source: str = "manual",
        note: str = "",
    ) -> dict[str, Any]:
        mkey = slugify_metric_key(metric_key)
        if not mkey:
            raise ValueError("Metric key is required.")
        day = str(local_date or date.today().isoformat())[:10]
        src = "health" if str(source or "").strip().lower() == "health" else "manual"
        now = utc_now_iso()
        occ = str(occurred_at or now)[:40]
        clean_note = str(note or "").strip()[:300]
        val = float(value_num)

        with self.transaction() as conn:
            existing = conn.execute(
                """
                SELECT id FROM metric_values
                WHERE user_id = ? AND local_date = ? AND metric_key = ? AND source = ?
                ORDER BY created_at DESC LIMIT 1
                """,
                (user_id, day, mkey, src),
            ).fetchone()
            if existing is not None:
                vid = str(existing["id"])
                conn.execute(
                    """
                    UPDATE metric_values
                    SET value_num = ?, occurred_at = ?, note = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (val, occ, clean_note, now, vid, user_id),
                )
            else:
                vid = new_id("mvl")
                conn.execute(
                    """
                    INSERT INTO metric_values (
                        id, user_id, local_date, occurred_at, metric_key,
                        value_num, source, note, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (vid, user_id, day, occ, mkey, val, src, clean_note, now, now),
                )
            row = conn.execute("SELECT * FROM metric_values WHERE id = ?", (vid,)).fetchone()
            assert row is not None
            return self._row_to_metric_value(row)

    def bulk_upsert_health_metrics(
        self,
        user_id: str,
        rows: list[tuple[str, str, float]],
    ) -> int:
        """Upsert (local_date, metric_key, value_num) tuples with source='health' cleanly."""
        if not rows:
            return 0
        now = utc_now_iso()
        count = 0
        with self.transaction() as conn:
            for day_raw, key_raw, val_raw in rows:
                day = str(day_raw or "")[:10]
                mkey = slugify_metric_key(key_raw)
                if not day or not mkey:
                    continue
                val = float(val_raw)
                conn.execute(
                    """
                    INSERT INTO metric_values (
                        id, user_id, local_date, occurred_at, metric_key,
                        value_num, source, note, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 'health', '', ?, ?)
                    ON CONFLICT(user_id, local_date, metric_key, source)
                    WHERE source = 'health'
                    DO UPDATE SET value_num = excluded.value_num, updated_at = excluded.updated_at
                    """,
                    (new_id("mvl"), user_id, day, f"{day}T08:00:00Z", mkey, val, now, now),
                )
                count += 1
        return count

    def list_metric_values(
        self,
        user_id: str,
        *,
        since_date: str = "",
        local_date: str = "",
        metric_key: str = "",
        limit: int = 2000,
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if local_date:
            clauses.append("local_date = ?")
            params.append(local_date[:10])
        elif since_date:
            clauses.append("local_date >= ?")
            params.append(since_date[:10])
        if metric_key:
            clauses.append("metric_key = ?")
            params.append(slugify_metric_key(metric_key))
        params.append(max(1, min(5000, int(limit))))
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM metric_values
                WHERE {' AND '.join(clauses)}
                ORDER BY local_date DESC, updated_at DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
            return [self._row_to_metric_value(r) for r in rows]

    def delete_metric_value(self, user_id: str, value_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM metric_values WHERE id = ? AND user_id = ?",
                (value_id, user_id),
            )
            return cur.rowcount > 0

    def delete_manual_metric_value_for_day(
        self,
        user_id: str,
        local_date: str,
        metric_key: str,
        *,
        slot: str = "",
    ) -> bool:
        """Delete manual override metric_values for (user_id, local_date, metric_key) so Health or unlogged state shows cleanly."""
        mkey = slugify_metric_key(metric_key)
        day = str(local_date or "")[:10]
        if not mkey or not day:
            return False
        deleted = False
        with self.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM metric_values WHERE user_id = ? AND local_date = ? AND metric_key = ? AND source = 'manual'",
                (user_id, day, mkey),
            )
            if cur.rowcount > 0:
                deleted = True
            clean_slot = slot if slot in {"focus", "mood", "energy"} else (mkey if mkey in {"focus", "mood", "energy"} else "")
            if clean_slot:
                c2 = conn.execute(
                    f"UPDATE daily_logs SET {clean_slot} = NULL WHERE user_id = ? AND local_date = ? AND {clean_slot} IS NOT NULL",
                    (user_id, day),
                )
                if c2.rowcount > 0:
                    deleted = True
                rows = conn.execute(
                    f"SELECT id, focus, mood, energy, med_event, tags_json, activity, note FROM moment_pulses "
                    f"WHERE user_id = ? AND local_date = ? AND {clean_slot} IS NOT NULL",
                    (user_id, day),
                ).fetchall()
                for r in rows:
                    other_slots = [s for s in ("focus", "mood", "energy") if s != clean_slot]
                    has_other = (
                        any(r[s] is not None for s in other_slots)
                        or bool(str(r["med_event"] or "").strip())
                        or bool(_loads_json(r["tags_json"], []))
                        or bool(str(r["activity"] or "").strip())
                        or bool(str(r["note"] or "").strip())
                    )
                    if has_other:
                        conn.execute(
                            f"UPDATE moment_pulses SET {clean_slot} = NULL WHERE id = ? AND user_id = ?",
                            (r["id"], user_id),
                        )
                    else:
                        conn.execute(
                            "DELETE FROM moment_pulses WHERE id = ? AND user_id = ?",
                            (r["id"], user_id),
                        )
                    deleted = True
        return deleted

    def set_day_outcome_value(
        self,
        user_id: str,
        *,
        local_date: str,
        metric_key: str,
        value_num: float,
        slot: str = "",
        occurred_at: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        """Upsert a single authoritative manual outcome reading for one day without double-averaging existing pulses."""
        mkey = slugify_metric_key(metric_key)
        if not mkey:
            raise ValueError("Metric key is required.")
        day = str(local_date or date.today().isoformat())[:10]
        clean_slot = slot if slot in {"focus", "mood", "energy"} else (mkey if mkey in {"focus", "mood", "energy"} else "")
        now = utc_now_iso()
        occ = str(occurred_at or now)[:40]
        clean_note = str(note or "").strip()[:300]
        val = float(value_num)

        with self.transaction() as conn:
            if clean_slot:
                conn.execute(
                    f"UPDATE daily_logs SET {clean_slot} = NULL, updated_at = ? "
                    f"WHERE user_id = ? AND local_date = ? AND {clean_slot} IS NOT NULL",
                    (now, user_id, day),
                )
                rows = conn.execute(
                    f"SELECT id, focus, mood, energy, med_event, tags_json, activity, note FROM moment_pulses "
                    f"WHERE user_id = ? AND local_date = ? AND {clean_slot} IS NOT NULL",
                    (user_id, day),
                ).fetchall()
                for r in rows:
                    other_slots = [s for s in ("focus", "mood", "energy") if s != clean_slot]
                    has_other = (
                        any(r[s] is not None for s in other_slots)
                        or bool(str(r["med_event"] or "").strip())
                        or bool(_loads_json(r["tags_json"], []))
                        or bool(str(r["activity"] or "").strip())
                        or bool(str(r["note"] or "").strip())
                    )
                    if has_other:
                        conn.execute(
                            f"UPDATE moment_pulses SET {clean_slot} = NULL WHERE id = ? AND user_id = ?",
                            (r["id"], user_id),
                        )
                    else:
                        conn.execute(
                            "DELETE FROM moment_pulses WHERE id = ? AND user_id = ?",
                            (r["id"], user_id),
                        )

            existing = conn.execute(
                """
                SELECT id FROM metric_values
                WHERE user_id = ? AND local_date = ? AND metric_key = ? AND source = 'manual'
                ORDER BY created_at DESC LIMIT 1
                """,
                (user_id, day, mkey),
            ).fetchone()
            if existing is not None:
                vid = str(existing["id"])
                conn.execute(
                    """
                    UPDATE metric_values
                    SET value_num = ?, occurred_at = ?, note = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (val, occ, clean_note, now, vid, user_id),
                )
            else:
                vid = new_id("mvl")
                conn.execute(
                    """
                    INSERT INTO metric_values (
                        id, user_id, local_date, occurred_at, metric_key,
                        value_num, source, note, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 'manual', ?, ?, ?)
                    """,
                    (vid, user_id, day, occ, mkey, val, clean_note, now, now),
                )
            row = conn.execute("SELECT * FROM metric_values WHERE id = ?", (vid,)).fetchone()
            assert row is not None
            return self._row_to_metric_value(row)

    # ── Cached Health Bridge Telemetry & Field Catalog ────────────────────────

    def save_health_bridge_cache(
        self,
        user_id: str,
        *,
        available_fields: list[dict[str, Any]] | None = None,
        med_regimen: list[dict[str, Any]] | None = None,
        daily_rows: list[dict[str, Any]] | None = None,
    ) -> int:
        """Persist Health Tracker available fields/meds and daily telemetry rows for Variables & Outcomes."""
        now = utc_now_iso()
        upserted = 0
        with self.transaction() as conn:
            if available_fields is not None or med_regimen is not None:
                self.get_profile(user_id)
                meta_payload = {
                    "available_fields": list(available_fields or []),
                    "med_regimen": list(med_regimen or []),
                }
                conn.execute(
                    "UPDATE user_profile SET health_fields_json = ?, updated_at = ? WHERE user_id = ?",
                    (json.dumps(meta_payload), now, user_id),
                )
            for row in daily_rows or []:
                if not isinstance(row, dict):
                    continue
                ds = str(row.get("date") or "")[:10]
                if not ds:
                    continue
                conn.execute(
                    """
                    INSERT INTO health_daily_cache (user_id, local_date, data_json, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(user_id, local_date) DO UPDATE SET
                        data_json = excluded.data_json,
                        updated_at = excluded.updated_at
                    """,
                    (user_id, ds, json.dumps(row), now),
                )
                upserted += 1
        return upserted

    def get_cached_health_catalog(self, user_id: str) -> dict[str, Any]:
        prof = self.get_profile(user_id)
        parsed = _loads_json(prof.get("health_fields_json"), {})
        if isinstance(parsed, dict):
            return {
                "available_fields": list(parsed.get("available_fields") or []),
                "med_regimen": list(parsed.get("med_regimen") or []),
            }
        return {"available_fields": [], "med_regimen": []}

    def list_health_daily_cache(
        self, user_id: str, *, since_date: str = ""
    ) -> dict[str, dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if since_date:
            clauses.append("local_date >= ?")
            params.append(since_date[:10])
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT local_date, data_json FROM health_daily_cache WHERE {' AND '.join(clauses)} ORDER BY local_date ASC",
                params,
            ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            parsed = _loads_json(r["data_json"], {})
            if isinstance(parsed, dict):
                out[str(r["local_date"])[:10]] = parsed
        return out
