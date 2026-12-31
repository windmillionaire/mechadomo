"""User onboarding, investment policy settings, and target bucket persistence."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from app.db.base import BasePortfolioDB
from app.db.schema import DEFAULT_TARGET_BUCKETS, new_id, utc_now


class UsersPolicyMixin(BasePortfolioDB):
    # ── Users & Onboarding Defaults ───────────────────────────────────────────

    def upsert_user(self, *, email: str, name: str, picture: str, role: str) -> dict[str, Any]:
        now = utc_now()
        norm_email = email.strip().lower()
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
            if row:
                user_id = row["id"]
                conn.execute(
                    "UPDATE users SET name = ?, picture = ?, role = ?, last_login_at = ? WHERE id = ?",
                    (name, picture, role, now, user_id),
                )
            else:
                user_id = new_id("usr")
                conn.execute(
                    """
                    INSERT INTO users (id, email, name, picture, role, created_at, last_login_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (user_id, norm_email, name, picture, role, now, now),
                )
            self._ensure_user_defaults_in_tx(conn, user_id, now)
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(updated)

    def _ensure_user_defaults_in_tx(self, conn: sqlite3.Connection, user_id: str, now: str) -> None:
        pol = conn.execute("SELECT user_id FROM policy_settings WHERE user_id = ?", (user_id,)).fetchone()
        if not pol:
            conn.execute(
                "INSERT INTO policy_settings (user_id, updated_at) VALUES (?, ?)",
                (user_id, now),
            )
        b_count = conn.execute(
            "SELECT COUNT(*) AS c FROM target_buckets WHERE user_id = ?", (user_id,)
        ).fetchone()["c"]
        if b_count == 0:
            for idx, item in enumerate(DEFAULT_TARGET_BUCKETS):
                conn.execute(
                    """
                    INSERT INTO target_buckets (
                        id, user_id, parent_id, slug, name, target_pct,
                        is_flyer_sleeve, preferred_tax_bucket, proxy_tickers_json,
                        color, sort_order, updated_at
                    ) VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id("bkt"),
                        user_id,
                        item["slug"],
                        item["name"],
                        item["target_pct"],
                        item["is_flyer_sleeve"],
                        item["preferred_tax_bucket"],
                        json.dumps(item["proxy_tickers"]),
                        item["color"],
                        idx,
                        now,
                    ),
                )
        t_count = conn.execute(
            "SELECT COUNT(*) AS c FROM chat_threads WHERE user_id = ?", (user_id,)
        ).fetchone()["c"]
        if t_count == 0:
            conn.execute(
                """
                INSERT INTO chat_threads (id, user_id, title, agy_conversation_id, created_at, updated_at)
                VALUES (?, ?, 'Portfolio Advisor', '', ?, ?)
                """,
                (new_id("thr"), user_id, now, now),
            )

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return dict(row) if row else None

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        norm = email.strip().lower()
        if not norm:
            return None
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm,)).fetchone()
            return dict(row) if row else None

    def update_user_role(self, user_id: str, role: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))

    # ── Policy Settings ───────────────────────────────────────────────────────

    @staticmethod
    def _hydrate_policy(d: dict[str, Any]) -> dict[str, Any]:
        raw_assets = d.pop("outside_assets_json", "[]")
        try:
            assets = json.loads(raw_assets or "[]")
            d["outside_assets"] = assets if isinstance(assets, list) else []
        except json.JSONDecodeError:
            d["outside_assets"] = []
        d["other_annual_income_usd"] = float(d.get("other_annual_income_usd") or 0.0)
        return d

    @staticmethod
    def _normalize_outside_assets(items: Any) -> list[dict[str, Any]]:
        if not isinstance(items, list):
            return []
        cleaned: list[dict[str, Any]] = []
        for raw in items:
            if not isinstance(raw, dict):
                continue
            name = str(raw.get("name") or "").strip()[:100]
            if not name:
                continue
            cat = str(raw.get("category") or "primary_residence").strip()[:40]
            est_val = round(max(0.0, float(raw.get("estimated_value_usd") or 0.0)), 2)
            debt = round(max(0.0, float(raw.get("debt_usd") or 0.0)), 2)
            cf_raw = raw.get("annual_cashflow_usd")
            cf = None if cf_raw in (None, "") else round(float(cf_raw), 2)
            cleaned.append(
                {
                    "id": str(raw.get("id") or new_id("ast")),
                    "name": name,
                    "category": cat,
                    "estimated_value_usd": est_val,
                    "debt_usd": debt,
                    "annual_cashflow_usd": cf,
                    "notes": str(raw.get("notes") or "").strip()[:300],
                }
            )
        return cleaned

    def get_policy(self, user_id: str) -> dict[str, Any]:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM policy_settings WHERE user_id = ?", (user_id,)).fetchone()
            if not row:
                now = utc_now()
                self._ensure_user_defaults_in_tx(conn, user_id, now)
                row = conn.execute("SELECT * FROM policy_settings WHERE user_id = ?", (user_id,)).fetchone()
            return self._hydrate_policy(dict(row))

    def update_policy(self, user_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "review_cadence",
            "last_reviewed_at",
            "drift_abs_threshold_pct",
            "drift_rel_threshold_pct",
            "max_flyer_sleeve_pct",
            "max_single_stock_pct",
            "max_sector_pct",
            "default_ltcg_rate_pct",
            "default_stcg_rate_pct",
            "min_trade_usd",
            "legacy_handling_mode",
            "whatif_basis",
            "current_age",
            "annual_spending_usd",
            "other_annual_income_usd",
            "ips_notes",
        }
        filtered: dict[str, Any] = {}
        for k, v in patch.items():
            if k in allowed:
                if k == "current_age":
                    filtered[k] = None if v in (None, "") else int(v)
                elif k == "annual_spending_usd":
                    filtered[k] = None if v in (None, "") else round(max(0.0, float(v)), 2)
                elif k == "other_annual_income_usd":
                    filtered[k] = 0.0 if v in (None, "") else round(max(0.0, float(v)), 2)
                else:
                    filtered[k] = v
        if "outside_assets" in patch:
            filtered["outside_assets_json"] = json.dumps(self._normalize_outside_assets(patch["outside_assets"]))
        filtered["updated_at"] = utc_now()
        with self._conn() as conn:
            self._ensure_user_defaults_in_tx(conn, user_id, filtered["updated_at"])
            cols = ", ".join(f"{k} = ?" for k in filtered)
            vals = list(filtered.values()) + [user_id]
            conn.execute(f"UPDATE policy_settings SET {cols} WHERE user_id = ?", vals)
            row = conn.execute("SELECT * FROM policy_settings WHERE user_id = ?", (user_id,)).fetchone()
            return self._hydrate_policy(dict(row))

    # ── Target Buckets ────────────────────────────────────────────────────────

    def list_target_buckets(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM target_buckets WHERE user_id = ? ORDER BY sort_order ASC, name ASC",
                (user_id,),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                try:
                    d["proxy_tickers"] = json.loads(d.pop("proxy_tickers_json") or "[]")
                except json.JSONDecodeError:
                    d["proxy_tickers"] = []
                d["is_flyer_sleeve"] = bool(d["is_flyer_sleeve"])
                out.append(d)
            return out

    def replace_target_buckets(self, user_id: str, buckets: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Replace or upsert user's full target bucket tree (preserving existing IDs when supplied)."""
        now = utc_now()
        with self._conn() as conn:
            existing = {
                r["id"]: dict(r)
                for r in conn.execute(
                    "SELECT * FROM target_buckets WHERE user_id = ?", (user_id,)
                ).fetchall()
            }
            existing_by_slug = {r["slug"]: r["id"] for r in existing.values()}

            # First pass: assign stable IDs and map temp client/slug IDs -> final IDs
            resolved: list[dict[str, Any]] = []
            id_map: dict[str, str] = {}
            for idx, item in enumerate(buckets):
                raw_id = str(item.get("id") or "").strip()
                slug = str(item.get("slug") or "").strip().lower()
                if not slug:
                    slug = (
                        "".join(ch if ch.isalnum() else "_" for ch in str(item.get("name") or "bucket").lower())
                        .strip("_")
                        or f"bucket_{idx}"
                    )
                if raw_id and raw_id in existing:
                    final_id = raw_id
                elif slug in existing_by_slug:
                    final_id = existing_by_slug[slug]
                else:
                    final_id = new_id("bkt")
                if raw_id:
                    id_map[raw_id] = final_id
                id_map[slug] = final_id
                resolved.append(
                    {
                        "id": final_id,
                        "raw_parent": str(item.get("parent_id") or item.get("parent_slug") or "").strip(),
                        "slug": slug,
                        "name": str(item.get("name") or slug).strip(),
                        "target_pct": round(float(item.get("target_pct") or 0.0), 4),
                        "is_flyer_sleeve": 1 if item.get("is_flyer_sleeve") else 0,
                        "preferred_tax_bucket": str(item.get("preferred_tax_bucket") or "any").strip(),
                        "proxy_tickers": [
                            str(t).strip().upper()
                            for t in (item.get("proxy_tickers") or [])
                            if str(t).strip()
                        ],
                        "color": str(item.get("color") or "#1c6b5e").strip(),
                        "sort_order": idx,
                    }
                )

            keep_ids = {r["id"] for r in resolved}
            # Remove deleted buckets
            for old_id in list(existing.keys()):
                if old_id not in keep_ids:
                    conn.execute(
                        "DELETE FROM target_buckets WHERE id = ? AND user_id = ?",
                        (old_id, user_id),
                    )

            # Upsert top-level first, then children so parent FKs exist
            ordered = sorted(resolved, key=lambda r: 0 if not r["raw_parent"] else 1)
            for r in ordered:
                parent_id = id_map.get(r["raw_parent"]) if r["raw_parent"] else None
                if parent_id == r["id"]:
                    parent_id = None
                if r["id"] in existing:
                    conn.execute(
                        """
                        UPDATE target_buckets
                        SET parent_id = ?, slug = ?, name = ?, target_pct = ?,
                            is_flyer_sleeve = ?, preferred_tax_bucket = ?,
                            proxy_tickers_json = ?, color = ?, sort_order = ?, updated_at = ?
                        WHERE id = ? AND user_id = ?
                        """,
                        (
                            parent_id,
                            r["slug"],
                            r["name"],
                            r["target_pct"],
                            r["is_flyer_sleeve"],
                            r["preferred_tax_bucket"],
                            json.dumps(r["proxy_tickers"]),
                            r["color"],
                            r["sort_order"],
                            now,
                            r["id"],
                            user_id,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO target_buckets (
                            id, user_id, parent_id, slug, name, target_pct,
                            is_flyer_sleeve, preferred_tax_bucket, proxy_tickers_json,
                            color, sort_order, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            r["id"],
                            user_id,
                            parent_id,
                            r["slug"],
                            r["name"],
                            r["target_pct"],
                            r["is_flyer_sleeve"],
                            r["preferred_tax_bucket"],
                            json.dumps(r["proxy_tickers"]),
                            r["color"],
                            r["sort_order"],
                            now,
                        ),
                    )
            # Clear heuristic auto-classifications so holdings re-map cleanly onto any newly added granular sleeves
            conn.execute(
                "DELETE FROM security_classifications WHERE user_id = ? AND source = 'auto'",
                (user_id,),
            )
        return self.list_target_buckets(user_id)

    def restore_target_buckets(self, user_id: str, buckets: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Restore a full target bucket snapshot (preserving original bucket IDs for Undo)."""
        now = utc_now()
        with self._conn() as conn:
            conn.execute("DELETE FROM target_buckets WHERE user_id = ?", (user_id,))
            ordered = sorted(buckets, key=lambda b: (0 if not b.get("parent_id") else 1, int(b.get("sort_order") or 0)))
            inserted_ids: set[str] = set()
            for idx, b in enumerate(ordered):
                bid = str(b.get("id") or new_id("bkt")).strip()
                pid = str(b.get("parent_id") or "").strip() or None
                if pid and pid not in inserted_ids:
                    pid = None
                conn.execute(
                    """
                    INSERT INTO target_buckets (
                        id, user_id, parent_id, slug, name, target_pct,
                        is_flyer_sleeve, preferred_tax_bucket, proxy_tickers_json,
                        color, sort_order, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        bid,
                        user_id,
                        pid,
                        str(b.get("slug") or f"bucket_{idx}").strip().lower(),
                        str(b.get("name") or f"Bucket {idx}").strip(),
                        round(float(b.get("target_pct") or 0.0), 4),
                        1 if b.get("is_flyer_sleeve") else 0,
                        str(b.get("preferred_tax_bucket") or "any").strip(),
                        json.dumps(list(b.get("proxy_tickers") or [])),
                        str(b.get("color") or "#1c6b5e").strip(),
                        int(b.get("sort_order", idx)),
                        str(b.get("created_at") or now),
                        now,
                    ),
                )
                inserted_ids.add(bid)
        return self.list_target_buckets(user_id)

    # ── Quarterly Review Sign-Off Ledger ──────────────────────────────────────

    VALID_REVIEW_DECISIONS: frozenset[str] = frozenset(
        {"Stayed the Course", "Rebalanced", "Updated IPS"}
    )

    def create_review_log(
        self,
        user_id: str,
        *,
        reviewed_at: str,
        decision: str = "Stayed the Course",
        total_value_usd: float = 0.0,
        core_value_usd: float = 0.0,
        drift_count: int = 0,
        note: str = "",
    ) -> dict[str, Any]:
        now = utc_now()
        clean_decision = str(decision or "").strip()
        if clean_decision not in self.VALID_REVIEW_DECISIONS:
            clean_decision = "Stayed the Course"
        clean_date = str(reviewed_at or "").strip()[:10] or now[:10]
        clean_note = str(note or "").strip()[:400]
        log_id = new_id("rev")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO review_logs (
                    id, user_id, reviewed_at, decision, total_value_usd,
                    core_value_usd, drift_count, note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    log_id,
                    user_id,
                    clean_date,
                    clean_decision,
                    round(float(total_value_usd or 0.0), 2),
                    round(float(core_value_usd or 0.0), 2),
                    max(0, int(drift_count or 0)),
                    clean_note,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM review_logs WHERE id = ?", (log_id,)).fetchone()
            return dict(row)

    def list_review_logs(self, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM review_logs
                WHERE user_id = ?
                ORDER BY reviewed_at DESC, created_at DESC, rowid DESC
                LIMIT ?
                """,
                (user_id, max(1, int(limit))),
            ).fetchall()
            return [dict(r) for r in rows]
