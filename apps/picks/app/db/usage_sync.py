"""AI token/USD usage metering and external connector sync metadata for Picks."""

from __future__ import annotations

from typing import Any

from app.db.schema import BasePicksDB, estimate_cost_usd, new_id, utc_now


class UsageSyncMixin(BasePicksDB):
    """Monthly AI usage recording/aggregation and per-user sync metadata storage."""

    # ── Usage Tracking ────────────────────────────────────────────────────────

    def record_usage(
        self,
        user_email: str,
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
        clean_mode = (auth_mode or "api_key").strip().lower()[:32]
        est_usd = (
            0.0
            if clean_mode in {"subscription", "oauth"}
            else estimate_cost_usd(model, in_tok, out_tok, cached_tok)
        )
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO usage_log (
                    id, user_email, workflow, model, auth_mode,
                    input_tokens, output_tokens, cached_tokens, total_tokens, est_usd, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    new_id("usg"),
                    user_email,
                    (workflow or "")[:60],
                    (model or "")[:80],
                    clean_mode,
                    in_tok,
                    out_tok,
                    cached_tok,
                    tot_tok,
                    est_usd,
                    utc_now(),
                ),
            )

    def monthly_usage(
        self,
        user_email: str | None = None,
        *,
        month: str = "",
    ) -> dict[str, Any]:
        month_prefix = (month or utc_now()[:7]).strip()[:7]
        with self.connect() as conn:
            if user_email:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(input_tokens), 0) AS input_tokens,
                           COALESCE(SUM(output_tokens), 0) AS output_tokens,
                           COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                           COALESCE(SUM(total_tokens), 0) AS total_tokens,
                           COALESCE(SUM(est_usd), 0.0) AS est_usd,
                           COUNT(*) AS calls
                    FROM usage_log
                    WHERE user_email = ? AND created_at LIKE ?
                    """,
                    (user_email, f"{month_prefix}%"),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT COALESCE(SUM(input_tokens), 0) AS input_tokens,
                           COALESCE(SUM(output_tokens), 0) AS output_tokens,
                           COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                           COALESCE(SUM(total_tokens), 0) AS total_tokens,
                           COALESCE(SUM(est_usd), 0.0) AS est_usd,
                           COUNT(*) AS calls
                    FROM usage_log
                    WHERE created_at LIKE ?
                    """,
                    (f"{month_prefix}%",),
                ).fetchone()
        return {
            "month": month_prefix,
            "input_tokens": int(row["input_tokens"] or 0),
            "output_tokens": int(row["output_tokens"] or 0),
            "cached_tokens": int(row["cached_tokens"] or 0),
            "total_tokens": int(row["total_tokens"] or 0),
            "est_usd": round(float(row["est_usd"] or 0.0), 4),
            "calls": int(row["calls"] or 0),
        }

    def monthly_usage_by_user(self, *, month: str = "") -> list[dict[str, Any]]:
        month_prefix = (month or utc_now()[:7]).strip()[:7]
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT user_email,
                       COALESCE(SUM(input_tokens), 0) AS input_tokens,
                       COALESCE(SUM(output_tokens), 0) AS output_tokens,
                       COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                       COALESCE(SUM(total_tokens), 0) AS total_tokens,
                       COALESCE(SUM(est_usd), 0.0) AS est_usd,
                       COUNT(*) AS calls
                FROM usage_log
                WHERE created_at LIKE ?
                GROUP BY user_email
                ORDER BY total_tokens DESC, user_email ASC
                """,
                (f"{month_prefix}%",),
            ).fetchall()
        return [
            {
                "user_email": str(r["user_email"]),
                "input_tokens": int(r["input_tokens"] or 0),
                "output_tokens": int(r["output_tokens"] or 0),
                "cached_tokens": int(r["cached_tokens"] or 0),
                "total_tokens": int(r["total_tokens"] or 0),
                "est_usd": round(float(r["est_usd"] or 0.0), 4),
                "calls": int(r["calls"] or 0),
            }
            for r in rows
        ]

    # ── Sync Meta ─────────────────────────────────────────────────────────────

    def get_sync_meta(self, user_email: str) -> dict[str, str]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT key, value FROM sync_meta WHERE user_email = ?",
                (user_email,),
            ).fetchall()
        return {str(r["key"]): str(r["value"]) for r in rows}

    def set_sync_meta(self, user_email: str, key: str, value: str) -> None:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO sync_meta (user_email, key, value, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_email, key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (user_email, key, str(value), now),
            )
