from __future__ import annotations

import json
import sqlite3
from datetime import date
from typing import Any

from app.db.base import FocusDBBase
from app.db.schema import (
    DEFAULT_USER_TAGS,
    VALID_MED_CHANGE_TYPES,
    VALID_MED_TYPES,
    VALID_TAG_CATEGORIES,
    _loads_json,
    new_id,
    slugify_tag,
    utc_now_iso,
)


def _clean_change_date(raw: Any, fallback: str = "") -> str:
    val = str(raw or "").strip()[:10]
    if len(val) == 10 and val[4] == "-" and val[7] == "-":
        try:
            date.fromisoformat(val)
            return val
        except ValueError:
            pass
    fb = str(fallback or "").strip()[:10]
    if len(fb) == 10:
        try:
            date.fromisoformat(fb)
            return fb
        except ValueError:
            pass
    return date.today().isoformat()


class TagsMedsMixin(FocusDBBase):
    """Custom context/feel tags, tag suggestion dismissals, and medications CRUD."""

    def _ensure_default_tags(self, conn: sqlite3.Connection, user_id: str) -> None:
        count = conn.execute(
            "SELECT COUNT(1) AS n FROM user_tags WHERE user_id = ?", (user_id,)
        ).fetchone()
        if count and int(count["n"]) > 0:
            return
        now = utc_now_iso()
        for idx, (slug, label, cat) in enumerate(DEFAULT_USER_TAGS):
            conn.execute(
                """
                INSERT OR IGNORE INTO user_tags (id, user_id, slug, label, category, source, active, sort_order, created_at)
                VALUES (?, ?, ?, ?, ?, 'default', 1, ?, ?)
                """,
                (new_id("tag"), user_id, slug, label, cat, idx, now),
            )

    def list_user_tags(self, user_id: str, *, include_inactive: bool = False) -> list[dict[str, Any]]:
        with self._connect() as conn:
            self._ensure_default_tags(conn, user_id)
            if include_inactive:
                rows = conn.execute(
                    "SELECT * FROM user_tags WHERE user_id = ? ORDER BY active DESC, sort_order ASC, created_at ASC",
                    (user_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM user_tags WHERE user_id = ? AND active = 1 ORDER BY sort_order ASC, created_at ASC",
                    (user_id,),
                ).fetchall()
            return [dict(r) for r in rows]

    def add_user_tag(
        self,
        user_id: str,
        *,
        label: str,
        slug: str = "",
        category: str = "context",
        source: str = "user",
    ) -> dict[str, Any]:
        clean_label = str(label or "").strip()[:40]
        clean_slug = slugify_tag(slug or clean_label)
        if not clean_slug:
            raise ValueError("Tag label must include letters or numbers.")
        if not clean_label:
            clean_label = clean_slug.replace("_", " ").capitalize()
        cat = category.strip().lower()
        if cat not in VALID_TAG_CATEGORIES:
            cat = "context"
        src = source.strip().lower() if source.strip().lower() in {"default", "user", "advisor", "research"} else "user"
        now = utc_now_iso()
        with self._connect() as conn:
            self._ensure_default_tags(conn, user_id)
            conn.execute(
                "DELETE FROM dismissed_tag_suggestions WHERE user_id = ? AND slug = ?",
                (user_id, clean_slug),
            )
            existing = conn.execute(
                "SELECT * FROM user_tags WHERE user_id = ? AND slug = ?",
                (user_id, clean_slug),
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE user_tags SET label = ?, category = ?, active = 1 WHERE id = ?",
                    (clean_label, cat, existing["id"]),
                )
                row = conn.execute("SELECT * FROM user_tags WHERE id = ?", (existing["id"],)).fetchone()
                assert row is not None
                return dict(row)
            max_row = conn.execute(
                "SELECT COALESCE(MAX(sort_order), 50) AS m FROM user_tags WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            next_order = int(max_row["m"]) + 1 if max_row else 100
            tid = new_id("tag")
            conn.execute(
                """
                INSERT INTO user_tags (id, user_id, slug, label, category, source, active, sort_order, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
                """,
                (tid, user_id, clean_slug, clean_label, cat, src, next_order, now),
            )
            row = conn.execute("SELECT * FROM user_tags WHERE id = ?", (tid,)).fetchone()
            assert row is not None
            return dict(row)

    def remove_user_tag(self, user_id: str, slug: str) -> bool:
        clean_slug = slugify_tag(slug)
        with self._connect() as conn:
            self._ensure_default_tags(conn, user_id)
            row = conn.execute(
                "SELECT id, source FROM user_tags WHERE user_id = ? AND slug = ?",
                (user_id, clean_slug),
            ).fetchone()
            if not row:
                return False
            if row["source"] == "default":
                conn.execute("UPDATE user_tags SET active = 0 WHERE id = ?", (row["id"],))
            else:
                conn.execute("DELETE FROM user_tags WHERE id = ?", (row["id"],))
            return True

    def rename_user_tag(
        self,
        user_id: str,
        old_slug: str,
        new_label: str,
        *,
        category: str | None = None,
    ) -> dict[str, Any] | None:
        clean_old = slugify_tag(old_slug)
        clean_label = str(new_label or "").strip()[:40]
        clean_new = slugify_tag(clean_label)
        if not clean_old or not clean_new:
            raise ValueError("Tag label must include letters or numbers.")
        now = utc_now_iso()
        with self._connect() as conn:
            self._ensure_default_tags(conn, user_id)
            src_row = conn.execute(
                "SELECT * FROM user_tags WHERE user_id = ? AND slug = ?",
                (user_id, clean_old),
            ).fetchone()
            if not src_row:
                return None
            next_cat = (
                category.strip().lower()
                if category and category.strip().lower() in VALID_TAG_CATEGORIES
                else str(src_row["category"] or "context")
            )
            if clean_new == clean_old:
                conn.execute(
                    "UPDATE user_tags SET label = ?, category = ?, active = 1 WHERE id = ?",
                    (clean_label, next_cat, src_row["id"]),
                )
                row = conn.execute("SELECT * FROM user_tags WHERE id = ?", (src_row["id"],)).fetchone()
                assert row is not None
                return dict(row)

            dst_row = conn.execute(
                "SELECT * FROM user_tags WHERE user_id = ? AND slug = ?",
                (user_id, clean_new),
            ).fetchone()
            if dst_row:
                conn.execute(
                    "UPDATE user_tags SET label = ?, category = ?, active = 1 WHERE id = ?",
                    (clean_label, next_cat, dst_row["id"]),
                )
                if src_row["source"] == "default":
                    conn.execute("UPDATE user_tags SET active = 0 WHERE id = ?", (src_row["id"],))
                else:
                    conn.execute("DELETE FROM user_tags WHERE id = ?", (src_row["id"],))
                target_id = dst_row["id"]
            elif src_row["source"] == "default":
                conn.execute("UPDATE user_tags SET active = 0 WHERE id = ?", (src_row["id"],))
                target_id = new_id("tag")
                conn.execute(
                    """
                    INSERT INTO user_tags (id, user_id, slug, label, category, source, active, sort_order, created_at)
                    VALUES (?, ?, ?, ?, ?, 'user', 1, ?, ?)
                    """,
                    (target_id, user_id, clean_new, clean_label, next_cat, int(src_row["sort_order"]), now),
                )
            else:
                conn.execute(
                    "UPDATE user_tags SET slug = ?, label = ?, category = ?, active = 1 WHERE id = ?",
                    (clean_new, clean_label, next_cat, src_row["id"]),
                )
                target_id = src_row["id"]

            pulse_rows = conn.execute(
                "SELECT id, tags_json FROM moment_pulses WHERE user_id = ? AND tags_json LIKE ?",
                (user_id, f'%"{clean_old}"%'),
            ).fetchall()
            for pr in pulse_rows:
                tags = _loads_json(pr["tags_json"], [])
                if not isinstance(tags, list) or clean_old not in tags:
                    continue
                replaced: list[str] = []
                for t in tags:
                    nt = clean_new if t == clean_old else t
                    if nt and nt not in replaced:
                        replaced.append(nt)
                conn.execute(
                    "UPDATE moment_pulses SET tags_json = ? WHERE id = ?",
                    (json.dumps(replaced), pr["id"]),
                )

            daily_rows = conn.execute(
                "SELECT id, context_tags_json FROM daily_logs WHERE user_id = ? AND context_tags_json LIKE ?",
                (user_id, f'%"{clean_old}"%'),
            ).fetchall()
            for dr in daily_rows:
                tags = _loads_json(dr["context_tags_json"], [])
                if not isinstance(tags, list) or clean_old not in tags:
                    continue
                replaced = []
                for t in tags:
                    nt = clean_new if t == clean_old else t
                    if nt and nt not in replaced:
                        replaced.append(nt)
                conn.execute(
                    "UPDATE daily_logs SET context_tags_json = ? WHERE id = ?",
                    (json.dumps(replaced), dr["id"]),
                )

            row = conn.execute("SELECT * FROM user_tags WHERE id = ?", (target_id,)).fetchone()
            assert row is not None
            return dict(row)

    def restore_default_tags(self, user_id: str) -> list[dict[str, Any]]:
        with self.transaction() as conn:
            self._ensure_default_tags(conn, user_id)
            conn.execute(
                "UPDATE user_tags SET active = 1 WHERE user_id = ? AND source = 'default'",
                (user_id,),
            )
            return self.list_user_tags(user_id)

    def list_dismissed_tag_suggestions(self, user_id: str) -> set[str]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT slug FROM dismissed_tag_suggestions WHERE user_id = ?",
                (user_id,),
            ).fetchall()
            return {str(r["slug"]) for r in rows if r["slug"]}

    def dismiss_tag_suggestion(self, user_id: str, slug: str) -> str:
        clean_slug = slugify_tag(slug)
        if not clean_slug:
            raise ValueError("Invalid tag suggestion slug.")
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO dismissed_tag_suggestions (user_id, slug, created_at) VALUES (?, ?, ?)",
                (user_id, clean_slug, utc_now_iso()),
            )
        return clean_slug

    def undismiss_tag_suggestion(self, user_id: str, slug: str) -> bool:
        clean_slug = slugify_tag(slug)
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM dismissed_tag_suggestions WHERE user_id = ? AND slug = ?",
                (user_id, clean_slug),
            )
            return cur.rowcount > 0

    def snapshot_tags_state(self, user_id: str, *, include_entries: bool = True) -> dict[str, Any]:
        self.list_user_tags(user_id, include_inactive=True)
        with self._connect() as conn:
            tag_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM user_tags WHERE user_id = ?",
                    (user_id,),
                ).fetchall()
            ]
            dismissed_rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM dismissed_tag_suggestions WHERE user_id = ?",
                    (user_id,),
                ).fetchall()
            ]
            snap: dict[str, Any] = {
                "tags": tag_rows,
                "dismissed": dismissed_rows,
                "include_entries": bool(include_entries),
            }
            if include_entries:
                snap["pulse_tags"] = [
                    {"id": r["id"], "tags_json": r["tags_json"]}
                    for r in conn.execute(
                        "SELECT id, tags_json FROM moment_pulses WHERE user_id = ?",
                        (user_id,),
                    ).fetchall()
                ]
                snap["daily_tags"] = [
                    {
                        "id": r["id"],
                        "context_tags_json": r["context_tags_json"],
                        "med_feel_tags_json": r["med_feel_tags_json"],
                    }
                    for r in conn.execute(
                        "SELECT id, context_tags_json, med_feel_tags_json FROM daily_logs WHERE user_id = ?",
                        (user_id,),
                    ).fetchall()
                ]
            return snap

    def restore_tags_state(self, user_id: str, snapshot: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM user_tags WHERE user_id = ?", (user_id,))
            for row in snapshot.get("tags") or []:
                conn.execute(
                    """
                    INSERT INTO user_tags (
                        id, user_id, slug, label, category, source, active, sort_order, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row["id"],
                        user_id,
                        row["slug"],
                        row["label"],
                        row.get("category", "context"),
                        row.get("source", "user"),
                        int(row.get("active", 1)),
                        int(row.get("sort_order", 100)),
                        row.get("created_at") or utc_now_iso(),
                    ),
                )
            conn.execute("DELETE FROM dismissed_tag_suggestions WHERE user_id = ?", (user_id,))
            for row in snapshot.get("dismissed") or []:
                conn.execute(
                    "INSERT OR IGNORE INTO dismissed_tag_suggestions (user_id, slug, created_at) VALUES (?, ?, ?)",
                    (user_id, row["slug"], row.get("created_at") or utc_now_iso()),
                )
            if snapshot.get("include_entries"):
                for p in snapshot.get("pulse_tags") or []:
                    conn.execute(
                        "UPDATE moment_pulses SET tags_json = ? WHERE id = ? AND user_id = ?",
                        (p.get("tags_json", "[]"), p["id"], user_id),
                    )
                for d in snapshot.get("daily_tags") or []:
                    conn.execute(
                        "UPDATE daily_logs SET context_tags_json = ?, med_feel_tags_json = ? WHERE id = ? AND user_id = ?",
                        (
                            d.get("context_tags_json", "[]"),
                            d.get("med_feel_tags_json", "[]"),
                            d["id"],
                            user_id,
                        ),
                    )

    def list_medications(self, user_id: str, *, active_only: bool = False) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM medications WHERE user_id = ? ORDER BY active DESC, created_at ASC",
                (user_id,),
            ).fetchall()
            if not rows:
                prof = conn.execute(
                    "SELECT med_name, med_typical_dose FROM user_profile WHERE user_id = ?",
                    (user_id,),
                ).fetchone()
                if prof and str(prof["med_name"] or "").strip():
                    now = utc_now_iso()
                    conn.execute(
                        """
                        INSERT INTO medications (id, user_id, name, dose, med_type, active, notes, created_at, updated_at)
                        VALUES (?, ?, ?, ?, 'stimulant', 1, '', ?, ?)
                        """,
                        (
                            new_id("med"),
                            user_id,
                            str(prof["med_name"]).strip()[:80],
                            str(prof["med_typical_dose"] or "").strip()[:60],
                            now,
                            now,
                        ),
                    )
                    rows = conn.execute(
                        "SELECT * FROM medications WHERE user_id = ? ORDER BY active DESC, created_at ASC",
                        (user_id,),
                    ).fetchall()
            items = [dict(r) for r in rows]
            if active_only:
                items = [m for m in items if int(m.get("active") or 0) == 1]
            return items

    @staticmethod
    def _insert_med_change(
        conn: sqlite3.Connection,
        user_id: str,
        *,
        med_id: str,
        med_name: str,
        change_type: str,
        prev_dose: str,
        next_dose: str,
        effective_date: str,
        note: str = "",
        created_at: str = "",
    ) -> dict[str, Any]:
        cid = new_id("mch")
        now = created_at or utc_now_iso()
        ctype = change_type if change_type in VALID_MED_CHANGE_TYPES else "dose_changed"
        conn.execute(
            """
            INSERT INTO medication_changes (
                id, user_id, med_id, med_name, change_type,
                prev_dose, next_dose, effective_date, note, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cid,
                user_id,
                str(med_id or "").strip()[:60],
                str(med_name or "").strip()[:80],
                ctype,
                str(prev_dose or "").strip()[:60],
                str(next_dose or "").strip()[:60],
                _clean_change_date(effective_date),
                str(note or "").strip()[:300],
                now,
            ),
        )
        row = conn.execute("SELECT * FROM medication_changes WHERE id = ?", (cid,)).fetchone()
        assert row is not None
        return dict(row)

    def create_medication(
        self,
        user_id: str,
        data: dict[str, Any],
        *,
        record_change: bool = True,
        default_effective_date: str = "",
    ) -> dict[str, Any]:
        name = str(data.get("name") or "").strip()[:80]
        if not name:
            raise ValueError("Medication name is required.")
        dose = str(data.get("dose") or "").strip()[:60]
        med_type = str(data.get("med_type") or "stimulant").strip().lower()
        if med_type not in VALID_MED_TYPES:
            med_type = "other"
        notes = str(data.get("notes") or "").strip()[:300]
        now = utc_now_iso()
        mid = new_id("med")
        eff_date = _clean_change_date(data.get("effective_date"), default_effective_date)
        change_note = str(data.get("change_note") or "").strip()[:300]
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO medications (id, user_id, name, dose, med_type, active, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)
                """,
                (mid, user_id, name, dose, med_type, notes, now, now),
            )
            if record_change:
                self._insert_med_change(
                    conn,
                    user_id,
                    med_id=mid,
                    med_name=name,
                    change_type="started",
                    prev_dose="",
                    next_dose=dose,
                    effective_date=eff_date,
                    note=change_note,
                    created_at=now,
                )
            prof_row = conn.execute(
                "SELECT facet_config_json FROM user_profile WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            if prof_row and prof_row["facet_config_json"]:
                cfg_obj = _loads_json(prof_row["facet_config_json"], {})
                if isinstance(cfg_obj, dict) and cfg_obj.get("show_meds") is False:
                    cfg_obj["show_meds"] = None
                    conn.execute(
                        "UPDATE user_profile SET facet_config_json = ?, updated_at = ? WHERE user_id = ?",
                        (json.dumps(cfg_obj), now, user_id),
                    )
            row = conn.execute("SELECT * FROM medications WHERE id = ?", (mid,)).fetchone()
            assert row is not None
            return dict(row)

    def update_medication(
        self,
        user_id: str,
        med_id: str,
        updates: dict[str, Any],
        *,
        record_change: bool = True,
        default_effective_date: str = "",
    ) -> dict[str, Any] | None:
        cols: list[str] = []
        vals: list[Any] = []
        next_name_val: str | None = None
        next_dose_val: str | None = None
        next_active_val: int | None = None
        if "name" in updates and str(updates["name"]).strip():
            next_name_val = str(updates["name"]).strip()[:80]
            cols.append("name = ?")
            vals.append(next_name_val)
        if "dose" in updates:
            next_dose_val = str(updates["dose"] or "").strip()[:60]
            cols.append("dose = ?")
            vals.append(next_dose_val)
        if "med_type" in updates and str(updates["med_type"]).strip().lower() in VALID_MED_TYPES:
            cols.append("med_type = ?")
            vals.append(str(updates["med_type"]).strip().lower())
        if "active" in updates:
            next_active_val = 1 if bool(updates["active"]) else 0
            cols.append("active = ?")
            vals.append(next_active_val)
        if "notes" in updates:
            cols.append("notes = ?")
            vals.append(str(updates["notes"] or "").strip()[:300])
        with self.transaction() as conn:
            prev_row = conn.execute(
                "SELECT * FROM medications WHERE id = ? AND user_id = ?", (med_id, user_id)
            ).fetchone()
            if not prev_row:
                return None
            if not cols:
                return dict(prev_row)
            now = utc_now_iso()
            cols.append("updated_at = ?")
            vals.append(now)
            vals.extend([med_id, user_id])
            conn.execute(
                f"UPDATE medications SET {', '.join(cols)} WHERE id = ? AND user_id = ?",
                vals,
            )
            row = conn.execute(
                "SELECT * FROM medications WHERE id = ? AND user_id = ?",
                (med_id, user_id),
            ).fetchone()
            if not row:
                return None

            if record_change:
                old_dose = str(prev_row["dose"] or "").strip()
                new_dose = str(row["dose"] or "").strip()
                old_active = int(prev_row["active"] or 0)
                new_active = int(row["active"] or 0)
                med_name = str(row["name"] or prev_row["name"] or "").strip()
                eff_date = _clean_change_date(updates.get("effective_date"), default_effective_date)
                change_note = str(updates.get("change_note") or "").strip()[:300]

                if old_active != new_active:
                    if new_active == 0:
                        self._insert_med_change(
                            conn,
                            user_id,
                            med_id=med_id,
                            med_name=med_name,
                            change_type="paused",
                            prev_dose=old_dose,
                            next_dose="",
                            effective_date=eff_date,
                            note=change_note,
                            created_at=now,
                        )
                    else:
                        self._insert_med_change(
                            conn,
                            user_id,
                            med_id=med_id,
                            med_name=med_name,
                            change_type="resumed",
                            prev_dose=old_dose,
                            next_dose=new_dose,
                            effective_date=eff_date,
                            note=change_note,
                            created_at=now,
                        )
                elif old_dose.lower() != new_dose.lower():
                    self._insert_med_change(
                        conn,
                        user_id,
                        med_id=med_id,
                        med_name=med_name,
                        change_type="dose_changed",
                        prev_dose=old_dose,
                        next_dose=new_dose,
                        effective_date=eff_date,
                        note=change_note,
                        created_at=now,
                    )

            return dict(row)

    def delete_medication(self, user_id: str, med_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM medications WHERE id = ? AND user_id = ?",
                (med_id, user_id),
            )
            return cur.rowcount > 0

    def list_medication_changes(
        self,
        user_id: str,
        *,
        since_date: str = "",
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if since_date:
                rows = conn.execute(
                    """
                    SELECT * FROM medication_changes
                    WHERE user_id = ? AND effective_date >= ?
                    ORDER BY effective_date DESC, created_at DESC
                    LIMIT ?
                    """,
                    (user_id, str(since_date)[:10], limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM medication_changes
                    WHERE user_id = ?
                    ORDER BY effective_date DESC, created_at DESC
                    LIMIT ?
                    """,
                    (user_id, limit),
                ).fetchall()
            return [dict(r) for r in rows]

    def create_medication_change(
        self,
        user_id: str,
        data: dict[str, Any],
        *,
        default_effective_date: str = "",
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        raw_ctype = str(data.get("change_type") or "dose_changed").strip().lower()
        change_type = raw_ctype if raw_ctype in VALID_MED_CHANGE_TYPES else "dose_changed"
        med_id = str(data.get("med_id") or "").strip()[:60]
        med_name = str(data.get("med_name") or "").strip()[:80]
        prev_dose = str(data.get("prev_dose") or "").strip()[:60]
        next_dose = str(data.get("next_dose") or "").strip()[:60]
        eff_date = _clean_change_date(data.get("effective_date"), default_effective_date)
        note = str(data.get("note") or "").strip()[:300]
        apply_to_med = bool(data.get("apply_to_medication", False))
        now = utc_now_iso()

        with self.transaction() as conn:
            med_row = None
            if med_id:
                med_row = conn.execute(
                    "SELECT * FROM medications WHERE id = ? AND user_id = ?",
                    (med_id, user_id),
                ).fetchone()
                if med_row is None:
                    med_id = ""
            elif med_name:
                med_row = conn.execute(
                    "SELECT * FROM medications WHERE user_id = ? AND LOWER(TRIM(name)) = LOWER(TRIM(?)) LIMIT 1",
                    (user_id, med_name),
                ).fetchone()
                if med_row is not None:
                    med_id = str(med_row["id"])

            if med_row is not None:
                if not med_name:
                    med_name = str(med_row["name"] or "").strip()[:80]
                if not prev_dose and change_type in {"dose_changed", "paused"}:
                    prev_dose = str(med_row["dose"] or "").strip()[:60]

            if not med_name:
                raise ValueError("Medication name is required.")

            change_row = self._insert_med_change(
                conn,
                user_id,
                med_id=med_id,
                med_name=med_name,
                change_type=change_type,
                prev_dose=prev_dose,
                next_dose=next_dose,
                effective_date=eff_date,
                note=note,
                created_at=now,
            )

            updated_med: dict[str, Any] | None = None
            if apply_to_med and med_row is not None and med_id:
                med_cols: list[str] = []
                med_vals: list[Any] = []
                if change_type == "paused":
                    med_cols.append("active = ?")
                    med_vals.append(0)
                elif change_type in {"resumed", "started"}:
                    med_cols.append("active = ?")
                    med_vals.append(1)
                    if next_dose:
                        med_cols.append("dose = ?")
                        med_vals.append(next_dose)
                elif change_type == "dose_changed" and next_dose:
                    med_cols.append("dose = ?")
                    med_vals.append(next_dose)
                if med_cols:
                    med_cols.append("updated_at = ?")
                    med_vals.append(now)
                    med_vals.extend([med_id, user_id])
                    conn.execute(
                        f"UPDATE medications SET {', '.join(med_cols)} WHERE id = ? AND user_id = ?",
                        med_vals,
                    )
                    refreshed = conn.execute(
                        "SELECT * FROM medications WHERE id = ? AND user_id = ?",
                        (med_id, user_id),
                    ).fetchone()
                    if refreshed:
                        updated_med = dict(refreshed)

            return change_row, updated_med

    def delete_medication_change(self, user_id: str, change_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM medication_changes WHERE id = ? AND user_id = ?",
                (change_id, user_id),
            )
            return cur.rowcount > 0
