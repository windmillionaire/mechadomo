"""AI token/USD usage metering and external connector sync metadata for Picks."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.db.advisor import AdvisorMixin
from app.db.schema import utc_now


class UsageSyncMixin(AdvisorMixin):
    """Monthly AI usage recording/aggregation and per-user sync metadata storage."""

    # ── Usage Tracking ────────────────────────────────────────────────────────

    def record_usage(
        self,
        owner: str,
        *,
        workflow: str = "chat",
        model: str = "",
        usage: Mapping[str, Any] | None = None,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cached_tokens: int | None = None,
        total_tokens: int | None = None,
        auth_mode: str = "api_key",
        cost_usd: float | None = None,
        extra: Mapping[str, Any] | None = None,
        created_at: str | None = None,
    ) -> dict[str, Any]:
        clean_mode = (auth_mode or "api_key").strip().lower()[:32]
        resolved_cost = (
            0.0
            if (cost_usd is None and clean_mode in {"subscription", "oauth"})
            else cost_usd
        )
        return super().record_usage(
            owner,
            workflow=(workflow or "")[:60],
            model=(model or "")[:80],
            usage=usage,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_tokens=cached_tokens,
            total_tokens=total_tokens,
            auth_mode=clean_mode,
            cost_usd=resolved_cost,
            extra=extra,
            created_at=created_at,
        )

    def get_monthly_usage(
        self,
        owner: str | None = None,
        *,
        month_key: str | None = None,
    ) -> dict[str, Any]:
        if owner is not None and str(owner).strip():
            out = super().get_monthly_usage(owner, month_key=month_key)
            out["est_usd"] = round(float(out["cost_usd"]), 4)
            out["calls"] = int(out["events"])
            return out
        month = (month_key or utc_now()[:7]).strip()[:7]
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT COALESCE(SUM(input_tokens), 0) AS in_tok,
                       COALESCE(SUM(output_tokens), 0) AS out_tok,
                       COALESCE(SUM(cached_tokens), 0) AS cache_tok,
                       COALESCE(SUM(total_tokens), 0) AS tot_tok,
                       COALESCE(SUM(est_usd), 0.0) AS usd,
                       COUNT(*) AS cnt
                FROM usage_log
                WHERE created_at LIKE ?
                  AND LOWER(user_email) NOT LIKE '%+sample@%'
                  AND LOWER(user_email) NOT LIKE '%-sample@%'
                """,
                (f"{month}%",),
            ).fetchone()
        in_tok = int(row["in_tok"] or 0) if row is not None else 0
        out_tok = int(row["out_tok"] or 0) if row is not None else 0
        cache_tok = int(row["cache_tok"] or 0) if row is not None else 0
        tot_tok = int(row["tot_tok"] or 0) if row is not None else 0
        usd = round(float(row["usd"] or 0.0), 6) if row is not None else 0.0
        cnt = int(row["cnt"] or 0) if row is not None else 0
        return {
            "month": month,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cached_tokens": cache_tok,
            "total_tokens": tot_tok,
            "cost_usd": usd,
            "total_usd": usd,
            "estimated_usd": usd,
            "total_cost_usd": usd,
            "est_usd": round(usd, 4),
            "events": cnt,
            "calls": cnt,
        }

    def monthly_usage(
        self,
        user_email: str | None = None,
        *,
        month: str = "",
    ) -> dict[str, Any]:
        mk = (month or utc_now()[:7]).strip()[:7]
        return self.get_monthly_usage(user_email, month_key=mk)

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
                  AND LOWER(user_email) NOT LIKE '%+sample@%'
                  AND LOWER(user_email) NOT LIKE '%-sample@%'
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
