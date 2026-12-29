from __future__ import annotations

from typing import Any

from app.db.schema import SAMPLE_LIFE_NOTES, BaseDatabase, new_id, utc_now


class TriageAiMixin(BaseDatabase):
    """Duplicate screening cache, workspace clear, persistent AI suggestions, and merchant renormalization."""

    # ── Cached Duplicate Screening Reviews ────────────────────────────────────

    def list_duplicate_reviews(self, user_id: str) -> dict[str, dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM duplicate_reviews WHERE user_id = ?",
                (user_id,),
            ).fetchall()
            return {str(r["pair_key"]): dict(r) for r in rows}

    def upsert_duplicate_reviews(self, user_id: str, reviews: list[dict[str, Any]]) -> int:
        if not reviews:
            return 0
        now = utc_now()
        saved = 0
        with self._conn() as conn:
            for item in reviews:
                pair_key = str(item.get("pair_key") or "").strip()
                if not pair_key:
                    continue
                verdict = str(item.get("verdict") or "not_duplicate").strip().lower()
                if verdict not in {"likely_duplicate", "not_duplicate", "dismissed"}:
                    verdict = "not_duplicate"
                confidence = str(item.get("confidence") or "low").strip().lower()
                if confidence not in {"high", "medium", "low"}:
                    confidence = "low"
                kind = str(item.get("kind") or "double_charge").strip() or "double_charge"
                tx_a_id = str(item.get("tx_a_id") or "").strip()
                tx_b_id = str(item.get("tx_b_id") or "").strip()
                content_hash = str(item.get("content_hash") or "").strip()[:64]
                reason = str(item.get("reason") or "").strip()[:240]
                model = str(item.get("model") or "").strip()[:80]
                cur = conn.execute(
                    """
                    INSERT INTO duplicate_reviews (
                        user_id, pair_key, kind, tx_a_id, tx_b_id, content_hash,
                        verdict, confidence, reason, model, reviewed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, pair_key) DO UPDATE SET
                        kind = excluded.kind,
                        tx_a_id = excluded.tx_a_id,
                        tx_b_id = excluded.tx_b_id,
                        content_hash = excluded.content_hash,
                        verdict = excluded.verdict,
                        confidence = excluded.confidence,
                        reason = excluded.reason,
                        model = excluded.model,
                        reviewed_at = excluded.reviewed_at
                    WHERE duplicate_reviews.verdict != 'dismissed' OR excluded.verdict = 'dismissed'
                    """,
                    (user_id, pair_key, kind, tx_a_id, tx_b_id, content_hash, verdict, confidence, reason, model, now),
                )
                if cur.rowcount > 0:
                    saved += 1
        return saved

    def dismiss_duplicate_pair(
        self,
        user_id: str,
        pair_key: str,
        kind: str,
        tx_a_id: str,
        tx_b_id: str,
    ) -> None:
        now = utc_now()
        clean_pair = (pair_key or "").strip()
        if not clean_pair:
            return
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO duplicate_reviews (
                    user_id, pair_key, kind, tx_a_id, tx_b_id, content_hash,
                    verdict, confidence, reason, model, reviewed_at
                ) VALUES (?, ?, ?, ?, ?, '', 'dismissed', 'high', 'Dismissed by user', 'user', ?)
                ON CONFLICT(user_id, pair_key) DO UPDATE SET
                    kind = excluded.kind,
                    tx_a_id = excluded.tx_a_id,
                    tx_b_id = excluded.tx_b_id,
                    verdict = 'dismissed',
                    confidence = 'high',
                    reason = 'Dismissed by user',
                    model = 'user',
                    reviewed_at = excluded.reviewed_at
                """,
                (user_id, clean_pair, (kind or "double_charge").strip(), str(tx_a_id or ""), str(tx_b_id or ""), now),
            )

    def prune_duplicate_reviews_for_tx(self, user_id: str, tx_ids: list[str] | set[str]) -> int:
        with self._conn() as conn:
            return self._prune_duplicate_reviews_in_tx(conn, user_id, list(tx_ids))

    # ── Clear Workspace Data ──────────────────────────────────────────────────

    def clear_user_spending_data(self, user_id: str, *, only_sample: bool = False) -> dict[str, int]:
        with self._conn() as conn:
            if only_sample:
                conn.execute("BEGIN IMMEDIATE")
                if not conn.execute("SELECT 1 FROM accounts WHERE user_id = ? AND is_sample = 1", (user_id,)).fetchone():
                    return {"accounts": 0, "transactions": 0}
                sample_tx_ids = [
                    r["id"]
                    for r in conn.execute(
                        """SELECT t.id FROM transactions t JOIN imports i ON t.import_id = i.id
                           WHERE t.user_id = ? AND i.is_sample = 1""",
                        (user_id,),
                    )
                ]
                conn.execute(
                    """
                    DELETE FROM ai_suggestions AS s WHERE s.user_id = ?
                    AND EXISTS (
                        SELECT 1 FROM transactions t JOIN imports i ON t.import_id = i.id
                        WHERE t.user_id = s.user_id AND t.merchant_key = s.merchant_key
                        AND t.entity_scope = s.entity_scope AND i.is_sample = 1
                    )
                    AND NOT EXISTS (
                        SELECT 1 FROM transactions t LEFT JOIN imports i ON t.import_id = i.id
                        WHERE t.user_id = s.user_id AND t.merchant_key = s.merchant_key
                        AND t.entity_scope = s.entity_scope AND COALESCE(i.is_sample, 0) = 0
                    )
                    """,
                    (user_id,),
                )
                tx_cur = conn.execute(
                    """DELETE FROM transactions WHERE user_id = ? AND import_id IN
                       (SELECT id FROM imports WHERE user_id = ? AND is_sample = 1)""",
                    (user_id, user_id),
                )
                conn.execute("DELETE FROM imports WHERE user_id = ? AND is_sample = 1", (user_id,))
                acc_cur = conn.execute(
                    """DELETE FROM accounts WHERE user_id = ? AND is_sample = 1
                       AND NOT EXISTS (SELECT 1 FROM transactions WHERE account_id = accounts.id)
                       AND NOT EXISTS (SELECT 1 FROM imports WHERE account_id = accounts.id)""",
                    (user_id,),
                )
                conn.execute(
                    """UPDATE accounts SET is_sample = 0, notes = CASE WHEN notes = '[sample]' THEN '' ELSE notes END
                       WHERE user_id = ? AND is_sample = 1""",
                    (user_id,),
                )
                conn.execute("DELETE FROM merchant_rules WHERE user_id = ? AND source = 'seed'", (user_id,))
                if sample_tx_ids:
                    self._prune_duplicate_reviews_in_tx(conn, user_id, sample_tx_ids)
                conn.execute(
                    "UPDATE user_settings SET life_notes = LTRIM(REPLACE(life_notes, ?, ''), CHAR(10) || CHAR(13)) "
                    "WHERE user_id = ? AND INSTR(life_notes, ?) = 1",
                    (SAMPLE_LIFE_NOTES, user_id, SAMPLE_LIFE_NOTES),
                )
                return {"accounts": acc_cur.rowcount, "transactions": tx_cur.rowcount}
            tx_cur = conn.execute("DELETE FROM transactions WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM imports WHERE user_id = ?", (user_id,))
            acc_cur = conn.execute("DELETE FROM accounts WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM merchant_rules WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM ai_suggestions WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM duplicate_reviews WHERE user_id = ?", (user_id,))
            return {"accounts": acc_cur.rowcount, "transactions": tx_cur.rowcount}

    # ── Persistent AI Categorization Suggestions ──────────────────────────────

    @staticmethod
    def _hydrate_suggestion(d: dict[str, Any]) -> dict[str, Any]:
        d["save_rule"] = bool(d.get("save_rule"))
        return d

    def list_ai_suggestions(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM ai_suggestions WHERE user_id = ? ORDER BY total_usd DESC, tx_count DESC",
                (user_id,),
            ).fetchall()
            return [self._hydrate_suggestion(dict(r)) for r in rows]

    def upsert_ai_suggestions(self, user_id: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        now = utc_now()
        with self._conn() as conn:
            for item in items:
                mkey = str(item.get("merchant_key") or "").strip()
                if not mkey:
                    continue
                scope = "llc" if item.get("entity_scope") == "llc" else "personal"
                existing = conn.execute(
                    "SELECT id FROM ai_suggestions WHERE user_id = ? AND merchant_key = ? AND entity_scope = ?",
                    (user_id, mkey, scope),
                ).fetchone()
                if existing:
                    conn.execute(
                        """
                        UPDATE ai_suggestions
                        SET sample_description = ?, tx_count = ?, total_usd = ?, clean_name = ?,
                            flow_kind = ?, category_slug = ?, category_name = ?, rule_pattern = ?,
                            save_rule = ?, confidence = ?, reason = ?, updated_at = ?
                        WHERE id = ? AND user_id = ?
                        """,
                        (
                            str(item.get("sample_description") or "")[:200],
                            int(item.get("tx_count") or 0),
                            round(float(item.get("total_usd") or 0.0), 2),
                            str(item.get("clean_name") or "")[:120],
                            str(item.get("flow_kind") or "expense"),
                            str(item.get("category_slug") or ""),
                            str(item.get("category_name") or ""),
                            str(item.get("rule_pattern") or mkey)[:120],
                            1 if item.get("save_rule") else 0,
                            str(item.get("confidence") or "medium"),
                            str(item.get("reason") or "")[:240],
                            now,
                            existing["id"],
                            user_id,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO ai_suggestions (
                            id, user_id, merchant_key, entity_scope, sample_description,
                            tx_count, total_usd, clean_name, flow_kind, category_slug,
                            category_name, rule_pattern, save_rule, confidence, reason,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_id("sug"),
                            user_id,
                            mkey,
                            scope,
                            str(item.get("sample_description") or "")[:200],
                            int(item.get("tx_count") or 0),
                            round(float(item.get("total_usd") or 0.0), 2),
                            str(item.get("clean_name") or "")[:120],
                            str(item.get("flow_kind") or "expense"),
                            str(item.get("category_slug") or ""),
                            str(item.get("category_name") or ""),
                            str(item.get("rule_pattern") or mkey)[:120],
                            1 if item.get("save_rule") else 0,
                            str(item.get("confidence") or "medium"),
                            str(item.get("reason") or "")[:240],
                            now,
                            now,
                        ),
                    )
        return self.list_ai_suggestions(user_id)

    def delete_ai_suggestion(self, user_id: str, suggestion_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM ai_suggestions WHERE user_id = ? AND id = ?", (user_id, suggestion_id)
            )
            return cur.rowcount > 0

    def delete_ai_suggestions_by_keys(self, user_id: str, pairs: list[tuple[str, str]]) -> int:
        if not pairs:
            return 0
        removed = 0
        with self._conn() as conn:
            for mkey, scope in pairs:
                cur = conn.execute(
                    "DELETE FROM ai_suggestions WHERE user_id = ? AND merchant_key = ? AND entity_scope = ?",
                    (user_id, mkey, "llc" if scope == "llc" else "personal"),
                )
                removed += cur.rowcount
        return removed

    def clear_ai_suggestions(self, user_id: str) -> int:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM ai_suggestions WHERE user_id = ?", (user_id,))
            return cur.rowcount

    def prune_resolved_ai_suggestions(self, user_id: str) -> int:
        """Remove saved suggestions whose (merchant_key, entity_scope) no longer has any uncategorized rows."""
        with self._conn() as conn:
            cur = conn.execute(
                """
                DELETE FROM ai_suggestions
                WHERE user_id = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM transactions t
                      WHERE t.user_id = ai_suggestions.user_id
                        AND t.merchant_key = ai_suggestions.merchant_key
                        AND t.entity_scope = ai_suggestions.entity_scope
                        AND t.flow_kind IN ('expense', 'refund')
                        AND t.category_id IS NULL
                  )
                """,
                (user_id,),
            )
            return cur.rowcount

    def renormalize_user_merchant_keys(self, user_id: str, normalize_fn: Any) -> int:
        """Recompute merchant_key from raw_description and consolidate merged pending ai_suggestions."""
        now = utc_now()
        updated = 0
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, raw_description, merchant_name, merchant_key, manual_lock FROM transactions WHERE user_id = ?",
                (user_id,),
            ).fetchall()
            for r in rows:
                new_name, new_key = normalize_fn(r["raw_description"])
                if new_key != r["merchant_key"] or (not r["manual_lock"] and new_name != r["merchant_name"]):
                    if r["manual_lock"]:
                        conn.execute(
                            "UPDATE transactions SET merchant_key = ?, updated_at = ? WHERE id = ?",
                            (new_key, now, r["id"]),
                        )
                    else:
                        conn.execute(
                            "UPDATE transactions SET merchant_key = ?, merchant_name = ?, updated_at = ? WHERE id = ?",
                            (new_key, new_name, now, r["id"]),
                        )
                    updated += 1

            sugs = conn.execute(
                "SELECT * FROM ai_suggestions WHERE user_id = ? ORDER BY updated_at DESC",
                (user_id,),
            ).fetchall()
            if sugs:
                stats: dict[tuple[str, str], tuple[int, float, str]] = {}
                uncat = conn.execute(
                    """
                    SELECT merchant_key, entity_scope, COUNT(*) AS c,
                           ROUND(SUM(ABS(amount_usd)), 2) AS tot,
                           MIN(raw_description) AS sample
                    FROM transactions
                    WHERE user_id = ? AND flow_kind IN ('expense', 'refund') AND category_id IS NULL
                    GROUP BY merchant_key, entity_scope
                    """,
                    (user_id,),
                ).fetchall()
                for u in uncat:
                    stats[(u["merchant_key"], u["entity_scope"])] = (int(u["c"]), float(u["tot"] or 0.0), str(u["sample"] or ""))

                seen_merged: set[tuple[str, str]] = set()
                for s in sugs:
                    _, norm_key = normalize_fn(s["sample_description"] or s["merchant_key"])
                    pair = (norm_key, s["entity_scope"])
                    if pair in seen_merged or pair not in stats:
                        conn.execute("DELETE FROM ai_suggestions WHERE id = ?", (s["id"],))
                        continue
                    seen_merged.add(pair)
                    cnt, tot, sample = stats[pair]
                    old_pat = str(s["rule_pattern"] or "").strip()
                    _, norm_pat_key = normalize_fn(old_pat) if old_pat else ("", "")
                    clean_pat = norm_key if (norm_key != s["merchant_key"] or norm_pat_key == norm_key and old_pat != norm_key) else old_pat
                    if norm_key != s["merchant_key"] or cnt != s["tx_count"] or round(tot, 2) != round(float(s["total_usd"]), 2) or clean_pat != old_pat:
                        conn.execute(
                            "DELETE FROM ai_suggestions WHERE user_id = ? AND merchant_key = ? AND entity_scope = ? AND id != ?",
                            (user_id, norm_key, s["entity_scope"], s["id"]),
                        )
                        conn.execute(
                            """
                            UPDATE ai_suggestions
                            SET merchant_key = ?, tx_count = ?, total_usd = ?, sample_description = ?, rule_pattern = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (norm_key, cnt, tot, sample[:200], clean_pat[:120], now, s["id"]),
                        )
        return updated

    def renormalize_all_users_merchant_keys(self, normalize_fn: Any) -> int:
        with self._conn() as conn:
            uids = [r["id"] for r in conn.execute("SELECT id FROM users").fetchall()]
        return sum(self.renormalize_user_merchant_keys(uid, normalize_fn) for uid in uids)
