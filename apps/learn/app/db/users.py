"""User accounts, domain preferences, and AI token/spend usage tracking."""

from __future__ import annotations

import json
from typing import Any

from app.db.schema import BaseDatabase, _loads_json, estimate_cost_usd, new_id, utc_now_iso


class UsersMixin(BaseDatabase):
    def upsert_user(
        self,
        *,
        email: str,
        name: str = "",
        picture: str = "",
        role: str = "member",
    ) -> dict[str, Any]:
        norm_email = email.strip().lower()
        now = utc_now_iso()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
            if row:
                uid = str(row["id"])
                conn.execute(
                    """UPDATE users
                       SET name = ?, picture = ?, role = ?, last_login_at = ?
                       WHERE id = ?""",
                    (name or row["name"], picture or row["picture"], role, now, uid),
                )
            else:
                uid = new_id("usr")
                conn.execute(
                    """INSERT INTO users (id, email, name, picture, role, created_at, last_login_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (uid, norm_email, name or norm_email.split("@")[0], picture, role, now, now),
                )
            updated = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        return dict(updated)

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def list_users(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM users ORDER BY LOWER(name) ASC, LOWER(email) ASC").fetchall()
        return [dict(r) for r in rows]

    def get_preferences(self, user_id: str) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM user_preferences WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        if not row:
            return {
                "fast_mode": False,
                "pinned_domains": [],
                "hidden_domains": [],
                "custom_domains": [],
            }
        return {
            "fast_mode": bool(row["fast_mode"]),
            "pinned_domains": _loads_json(row["pinned_domains_json"], []),
            "hidden_domains": _loads_json(row["hidden_domains_json"], []),
            "custom_domains": _loads_json(row["custom_domains_json"], []),
        }

    def update_preferences(
        self,
        user_id: str,
        *,
        fast_mode: bool | None = None,
        pinned_domains: list[str] | None = None,
        hidden_domains: list[str] | None = None,
        custom_domains: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        with self.transaction() as conn:
            cur = self.get_preferences(user_id)
            next_fast = cur["fast_mode"] if fast_mode is None else bool(fast_mode)
            next_pinned = (
                cur["pinned_domains"]
                if pinned_domains is None
                else [str(k).strip().lower() for k in pinned_domains if str(k).strip()][:24]
            )
            next_hidden = (
                cur["hidden_domains"]
                if hidden_domains is None
                else [str(k).strip().lower() for k in hidden_domains if str(k).strip()][:30]
            )
            next_custom = cur["custom_domains"] if custom_domains is None else custom_domains[:16]
            now = utc_now_iso()
            conn.execute(
                """INSERT INTO user_preferences
                   (user_id, fast_mode, pinned_domains_json, hidden_domains_json, custom_domains_json, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(user_id) DO UPDATE SET
                     fast_mode = excluded.fast_mode,
                     pinned_domains_json = excluded.pinned_domains_json,
                     hidden_domains_json = excluded.hidden_domains_json,
                     custom_domains_json = excluded.custom_domains_json,
                     updated_at = excluded.updated_at""",
                (
                    user_id,
                    1 if next_fast else 0,
                    json.dumps(next_pinned),
                    json.dumps(next_hidden),
                    json.dumps(next_custom),
                    now,
                ),
            )
            return self.get_preferences(user_id)

    def record_usage(
        self,
        user_id: str,
        *,
        workflow: str,
        model: str = "",
        usage: dict[str, Any] | None = None,
        auth_mode: str = "api_key",
    ) -> None:
        u = usage or {}
        in_tok = int(u.get("input_tokens") or u.get("promptTokenCount") or 0)
        out_tok = int(u.get("output_tokens") or u.get("candidatesTokenCount") or 0)
        cached_tok = int(
            u.get("cached_tokens")
            or u.get("cache_read_tokens")
            or u.get("cachedContentTokenCount")
            or 0
        )
        tot_tok = int(u.get("total_tokens") or u.get("totalTokenCount") or (in_tok + out_tok))
        est_usd = (
            0.0
            if auth_mode in {"subscription", "oauth"}
            else estimate_cost_usd(model, in_tok, out_tok, cached_tok)
        )
        with self.connect() as conn:
            conn.execute(
                """INSERT INTO usage_events (
                    id, user_id, workflow, model, auth_mode,
                    input_tokens, output_tokens, cached_tokens, total_tokens, est_usd, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    new_id("usg"),
                    user_id,
                    workflow[:60],
                    model[:80],
                    auth_mode[:32],
                    in_tok,
                    out_tok,
                    cached_tok,
                    tot_tok,
                    est_usd,
                    utc_now_iso(),
                ),
            )

    def get_monthly_usage(self, user_id: str | None = None) -> dict[str, Any]:
        month_prefix = utc_now_iso()[:7]  # YYYY-MM
        with self.connect() as conn:
            if user_id:
                row = conn.execute(
                    """SELECT COALESCE(SUM(total_tokens), 0) AS tokens,
                              COALESCE(SUM(est_usd), 0.0) AS usd,
                              COUNT(*) AS calls
                       FROM usage_events WHERE user_id = ? AND created_at LIKE ?""",
                    (user_id, f"{month_prefix}%"),
                ).fetchone()
            else:
                row = conn.execute(
                    """SELECT COALESCE(SUM(total_tokens), 0) AS tokens,
                              COALESCE(SUM(est_usd), 0.0) AS usd,
                              COUNT(*) AS calls
                       FROM usage_events WHERE created_at LIKE ?""",
                    (f"{month_prefix}%",),
                ).fetchone()
        return {
            "month": month_prefix,
            "total_tokens": int(row["tokens"] or 0),
            "est_usd": round(float(row["usd"] or 0.0), 4),
            "calls": int(row["calls"] or 0),
        }
