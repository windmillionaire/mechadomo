"""User accounts, settings, and cause bucket persistence for Giving Planner."""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from app.db.schema import (
    DEFAULT_CAUSE_BUCKETS,
    GivingDatabaseBase,
    new_id,
    slugify_cause,
    utc_now_iso,
)

_HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})$")


def _normalize_hex_color(raw: Any, default: str = "#4a6318") -> str:
    s = str(raw or "").strip()
    if not _HEX_COLOR_RE.match(s):
        return default
    if len(s) == 4:
        return f"#{s[1] * 2}{s[2] * 2}{s[3] * 2}".lower()
    return s.lower()


class UsersAndCausesMixin(GivingDatabaseBase):
    def upsert_user(self, *, email: str, name: str, picture: str, role: str) -> dict[str, Any]:
        norm = email.strip().lower()
        now = utc_now_iso()
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm,)).fetchone()
            if row:
                user_id = row["id"]
                conn.execute(
                    "UPDATE users SET name = ?, picture = ?, role = ?, last_seen_at = ? WHERE id = ?",
                    (name or row["name"], picture or row["picture"], role, now, user_id),
                )
            else:
                user_id = new_id("usr")
                conn.execute(
                    "INSERT INTO users (id, email, name, picture, role, created_at, last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (user_id, norm, name or norm.split("@")[0], picture or "", role, now, now),
                )
            self._ensure_user_defaults_conn(conn, user_id)
            user = dict(conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone())
        return user

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (email.strip().lower(),)).fetchone()
            return dict(row) if row else None

    def _ensure_user_defaults_conn(self, conn: sqlite3.Connection, user_id: str) -> None:
        now = utc_now_iso()
        conn.execute(
            """
            INSERT OR IGNORE INTO user_settings (user_id, updated_at)
            VALUES (?, ?)
            """,
            (user_id, now),
        )
        cnt = conn.execute("SELECT COUNT(*) FROM cause_buckets WHERE user_id = ?", (user_id,)).fetchone()[0]
        if cnt == 0:
            for item in DEFAULT_CAUSE_BUCKETS:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO cause_buckets
                    (id, user_id, slug, name, target_pct, color, description, sort_order, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id("cause"),
                        user_id,
                        item["slug"],
                        item["name"],
                        item["target_pct"],
                        item["color"],
                        item["description"],
                        item["sort_order"],
                        now,
                    ),
                )

    def get_user_settings(self, user_id: str) -> dict[str, Any]:
        with self._conn() as conn:
            self._ensure_user_defaults_conn(conn, user_id)
            row = conn.execute("SELECT * FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
            out = dict(row)
            out["is_sample_data"] = bool(out.get("is_sample_data"))
            return out

    def update_user_settings(self, user_id: str, updates: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "daf_provider",
            "annual_giving_target_usd",
            "target_pct_of_portfolio",
            "review_cadence_months",
            "marginal_fed_state_rate_pct",
            "ltcg_rate_pct",
            "thesis_notes",
            "is_sample_data",
        }
        clean = {k: v for k, v in updates.items() if k in allowed and v is not None}
        if not clean:
            return self.get_user_settings(user_id)
        if "is_sample_data" in clean:
            clean["is_sample_data"] = 1 if clean["is_sample_data"] else 0
        if "review_cadence_months" in clean:
            clean["review_cadence_months"] = max(1, min(60, int(clean["review_cadence_months"])))
        clean["updated_at"] = utc_now_iso()
        cols = ", ".join(f"{k} = ?" for k in clean)
        vals = list(clean.values()) + [user_id]
        with self._conn() as conn:
            self._ensure_user_defaults_conn(conn, user_id)
            conn.execute(f"UPDATE user_settings SET {cols} WHERE user_id = ?", vals)
        return self.get_user_settings(user_id)

    # ── Cause Buckets ────────────────────────────────────────────────────────

    def list_causes(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            self._ensure_user_defaults_conn(conn, user_id)
            rows = conn.execute(
                "SELECT * FROM cause_buckets WHERE user_id = ? ORDER BY sort_order ASC, name ASC",
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def create_cause(
        self,
        user_id: str,
        *,
        name: str,
        target_pct: float = 0.0,
        color: str = "#4a6318",
        description: str = "",
        slug: str = "",
    ) -> dict[str, Any]:
        clean_name = name.strip()[:80]
        if not clean_name:
            raise ValueError("Cause name is required.")
        base_slug = slugify_cause(slug or clean_name)
        now = utc_now_iso()
        with self._conn() as conn:
            existing_slugs = {
                r["slug"]
                for r in conn.execute("SELECT slug FROM cause_buckets WHERE user_id = ?", (user_id,)).fetchall()
            }
            final_slug = base_slug
            idx = 2
            while final_slug in existing_slugs:
                final_slug = f"{base_slug}_{idx}"
                idx += 1
            max_order = conn.execute(
                "SELECT COALESCE(MAX(sort_order), 0) FROM cause_buckets WHERE user_id = ?", (user_id,)
            ).fetchone()[0]
            cid = new_id("cause")
            conn.execute(
                """
                INSERT INTO cause_buckets (id, user_id, slug, name, target_pct, color, description, sort_order, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    user_id,
                    final_slug,
                    clean_name,
                    max(0.0, min(100.0, float(target_pct))),
                    _normalize_hex_color(color),
                    description.strip()[:400],
                    int(max_order) + 1,
                    now,
                ),
            )
            return dict(conn.execute("SELECT * FROM cause_buckets WHERE id = ?", (cid,)).fetchone())

    def update_cause(self, user_id: str, cause_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"name", "target_pct", "color", "description", "sort_order"}
        clean = {k: v for k, v in updates.items() if k in allowed and v is not None}
        if "target_pct" in clean:
            clean["target_pct"] = max(0.0, min(100.0, float(clean["target_pct"])))
        if "name" in clean:
            trimmed = str(clean["name"]).strip()[:80]
            if trimmed:
                clean["name"] = trimmed
            else:
                clean.pop("name")
        if "description" in clean:
            clean["description"] = str(clean["description"]).strip()[:400]
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM cause_buckets WHERE id = ? AND user_id = ?", (cause_id, user_id)
            ).fetchone()
            if not row:
                return None
            if "color" in clean:
                clean["color"] = _normalize_hex_color(
                    clean["color"], default=_normalize_hex_color(row["color"])
                )
            if clean:
                cols = ", ".join(f"{k} = ?" for k in clean)
                conn.execute(
                    f"UPDATE cause_buckets SET {cols} WHERE id = ? AND user_id = ?",
                    list(clean.values()) + [cause_id, user_id],
                )
            return dict(conn.execute("SELECT * FROM cause_buckets WHERE id = ?", (cause_id,)).fetchone())

    def delete_cause(self, user_id: str, cause_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM cause_buckets WHERE id = ? AND user_id = ?", (cause_id, user_id)
            )
            return cur.rowcount > 0

    def snapshot_causes_and_assignments(self, user_id: str) -> dict[str, Any]:
        with self._conn() as conn:
            self._ensure_user_defaults_conn(conn, user_id)
            causes = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, slug, name, target_pct, color, description, sort_order, created_at "
                    "FROM cause_buckets WHERE user_id = ? ORDER BY sort_order ASC, name ASC",
                    (user_id,),
                ).fetchall()
            ]
            org_causes = {
                r["id"]: r["cause_bucket_id"]
                for r in conn.execute(
                    "SELECT id, cause_bucket_id FROM organizations WHERE user_id = ?",
                    (user_id,),
                ).fetchall()
            }
            return {"causes": causes, "org_causes": org_causes}

    def restore_causes_and_assignments(self, user_id: str, snapshot: dict[str, Any]) -> None:
        causes = snapshot.get("causes") or []
        org_causes = snapshot.get("org_causes") or {}
        now = utc_now_iso()
        with self._conn() as conn:
            conn.execute("UPDATE organizations SET cause_bucket_id = NULL WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM cause_buckets WHERE user_id = ?", (user_id,))
            for c in causes:
                if not isinstance(c, dict) or not c.get("id") or not c.get("slug"):
                    continue
                conn.execute(
                    """
                    INSERT INTO cause_buckets
                    (id, user_id, slug, name, target_pct, color, description, sort_order, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(c["id"]),
                        user_id,
                        str(c["slug"]),
                        str(c.get("name") or c["slug"])[:80],
                        float(c.get("target_pct") or 0.0),
                        str(c.get("color") or "#4a6318"),
                        str(c.get("description") or "")[:400],
                        int(c.get("sort_order") or 100),
                        str(c.get("created_at") or now),
                    ),
                )
            valid_ids = {str(c["id"]) for c in causes if isinstance(c, dict) and c.get("id")}
            for oid, cid in org_causes.items():
                target_cid = str(cid) if cid and str(cid) in valid_ids else None
                conn.execute(
                    "UPDATE organizations SET cause_bucket_id = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                    (target_cid, now, str(oid), user_id),
                )
