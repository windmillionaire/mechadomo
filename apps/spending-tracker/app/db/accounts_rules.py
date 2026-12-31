from __future__ import annotations

from typing import Any

from app.db.schema import BaseDatabase, new_id, slugify, utc_now
from app.parsers import validate_safe_regex


class AccountsRulesMixin(BaseDatabase):
    """Bank/card accounts, spending categories, and merchant categorization rules."""

    # ── Accounts ──────────────────────────────────────────────────────────────

    @staticmethod
    def _hydrate_account(d: dict[str, Any]) -> dict[str, Any]:
        d["archived"] = bool(d.get("archived"))
        return d

    def list_accounts(self, user_id: str, include_archived: bool = False) -> list[dict[str, Any]]:
        with self._conn() as conn:
            sql = """
                SELECT a.*,
                       COALESCE(tx_agg.tx_count, 0) AS tx_count,
                       tx_agg.first_tx_date AS first_tx_date,
                       tx_agg.last_tx_date AS last_tx_date,
                       COALESCE(imp_agg.import_count, 0) AS import_count,
                       imp_agg.last_import_date_max AS last_import_date_max,
                       imp_agg.last_import_at AS last_import_at
                FROM accounts a
                LEFT JOIN (
                    SELECT account_id,
                           COUNT(id) AS tx_count,
                           MIN(tx_date) AS first_tx_date,
                           MAX(tx_date) AS last_tx_date
                    FROM transactions
                    WHERE user_id = ?
                    GROUP BY account_id
                ) tx_agg ON tx_agg.account_id = a.id
                LEFT JOIN (
                    SELECT account_id,
                           COUNT(id) AS import_count,
                           MAX(NULLIF(date_max, '')) AS last_import_date_max,
                           MAX(created_at) AS last_import_at
                    FROM imports
                    WHERE user_id = ?
                    GROUP BY account_id
                ) imp_agg ON imp_agg.account_id = a.id
                WHERE a.user_id = ?
            """
            params: list[Any] = [user_id, user_id, user_id]
            if not include_archived:
                sql += " AND a.archived = 0"
            sql += " ORDER BY a.archived ASC, a.entity_scope ASC, a.institution ASC, a.name ASC"
            return [self._hydrate_account(dict(r)) for r in conn.execute(sql, params).fetchall()]

    def get_account(self, user_id: str, account_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM accounts WHERE id = ? AND user_id = ?", (account_id, user_id)
            ).fetchone()
            return self._hydrate_account(dict(row)) if row else None

    def create_account(
        self,
        user_id: str,
        *,
        name: str,
        institution: str = "Chase",
        account_mask: str = "",
        account_type: str = "checking",
        entity_scope: str = "personal",
        notes: str = "",
        is_sample: bool = False,
    ) -> dict[str, Any]:
        now = utc_now()
        acc_id = new_id("acc")
        scope = "llc" if entity_scope == "llc" else "personal"
        atype = account_type if account_type in {"checking", "credit_card", "brokerage_cash", "savings"} else "checking"
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO accounts (
                    id, user_id, name, institution, account_mask, account_type,
                    entity_scope, notes, is_sample, archived, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (acc_id, user_id, name.strip(), institution.strip(), account_mask.strip(), atype, scope, notes.strip(), int(is_sample), now, now),
            )
            row = conn.execute("SELECT * FROM accounts WHERE id = ?", (acc_id,)).fetchone()
            return self._hydrate_account(dict(row))

    def update_account(self, user_id: str, account_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"name", "institution", "account_mask", "account_type", "entity_scope", "notes", "archived"}
        filtered = {k: v for k, v in patch.items() if k in allowed and v is not None}
        if not filtered:
            return self.get_account(user_id, account_id)
        if "archived" in filtered:
            filtered["archived"] = 1 if filtered["archived"] else 0
        if "entity_scope" in filtered:
            filtered["entity_scope"] = "llc" if filtered["entity_scope"] == "llc" else "personal"
        if "notes" in filtered:
            filtered["notes"] = str(filtered["notes"]).strip()[:400]
        filtered["updated_at"] = utc_now()
        with self._conn() as conn:
            cols = ", ".join(f"{k} = ?" for k in filtered)
            conn.execute(
                f"UPDATE accounts SET {cols} WHERE id = ? AND user_id = ?",
                [*filtered.values(), account_id, user_id],
            )
            row = conn.execute(
                "SELECT * FROM accounts WHERE id = ? AND user_id = ?", (account_id, user_id)
            ).fetchone()
            return self._hydrate_account(dict(row)) if row else None

    def delete_account(self, user_id: str, account_id: str) -> bool:
        with self._conn() as conn:
            tx_ids = [
                r["id"]
                for r in conn.execute(
                    "SELECT id FROM transactions WHERE user_id = ? AND account_id = ?",
                    (user_id, account_id),
                ).fetchall()
            ]
            cur = conn.execute("DELETE FROM accounts WHERE id = ? AND user_id = ?", (account_id, user_id))
            if tx_ids:
                self._prune_duplicate_reviews_in_tx(conn, user_id, tx_ids)
            return cur.rowcount > 0

    # ── Categories ────────────────────────────────────────────────────────────

    def list_categories(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM categories WHERE user_id = ? ORDER BY entity_scope ASC, sort_order ASC, name ASC",
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_category(self, user_id: str, category_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM categories WHERE id = ? AND user_id = ?", (category_id, user_id)
            ).fetchone()
            return dict(row) if row else None

    def create_category(
        self,
        user_id: str,
        *,
        name: str,
        entity_scope: str = "personal",
        color: str = "#64748b",
        slug: str = "",
    ) -> dict[str, Any]:
        now = utc_now()
        scope = "llc" if entity_scope == "llc" else "personal"
        base_slug = slugify(slug or (f"llc_{name}" if scope == "llc" and not name.lower().startswith("llc") else name))
        with self._conn() as conn:
            final_slug = base_slug
            suffix = 2
            while conn.execute(
                "SELECT 1 FROM categories WHERE user_id = ? AND slug = ?", (user_id, final_slug)
            ).fetchone():
                final_slug = f"{base_slug}_{suffix}"
                suffix += 1
            max_ord = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) AS m FROM categories WHERE user_id = ?", (user_id,)
            ).fetchone()["m"]
            cat_id = new_id("cat")
            conn.execute(
                """
                INSERT INTO categories (id, user_id, slug, name, entity_scope, color, sort_order, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (cat_id, user_id, final_slug, name.strip()[:80], scope, color.strip() or "#64748b", max_ord + 1, now, now),
            )
            return dict(conn.execute("SELECT * FROM categories WHERE id = ?", (cat_id,)).fetchone())

    def update_category(self, user_id: str, category_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"name", "entity_scope", "color", "sort_order"}
        filtered = {k: v for k, v in patch.items() if k in allowed and v is not None}
        if not filtered:
            return self.get_category(user_id, category_id)
        if "entity_scope" in filtered:
            filtered["entity_scope"] = "llc" if filtered["entity_scope"] == "llc" else "personal"
        filtered["updated_at"] = utc_now()
        with self._conn() as conn:
            cols = ", ".join(f"{k} = ?" for k in filtered)
            conn.execute(
                f"UPDATE categories SET {cols} WHERE id = ? AND user_id = ?",
                [*filtered.values(), category_id, user_id],
            )
            row = conn.execute(
                "SELECT * FROM categories WHERE id = ? AND user_id = ?", (category_id, user_id)
            ).fetchone()
            return dict(row) if row else None

    def delete_category(self, user_id: str, category_id: str, reassign_to_id: str | None = None) -> bool:
        with self._conn() as conn:
            if reassign_to_id:
                target = conn.execute(
                    "SELECT id FROM categories WHERE id = ? AND user_id = ?", (reassign_to_id, user_id)
                ).fetchone()
                if target:
                    conn.execute(
                        "UPDATE transactions SET category_id = ? WHERE user_id = ? AND category_id = ?",
                        (reassign_to_id, user_id, category_id),
                    )
                    conn.execute(
                        "UPDATE transaction_splits SET category_id = ? WHERE user_id = ? AND category_id = ?",
                        (reassign_to_id, user_id, category_id),
                    )
                    conn.execute(
                        "UPDATE merchant_rules SET category_id = ? WHERE user_id = ? AND category_id = ?",
                        (reassign_to_id, user_id, category_id),
                    )
            cur = conn.execute("DELETE FROM categories WHERE id = ? AND user_id = ?", (category_id, user_id))
            return cur.rowcount > 0

    # ── Merchant Rules ────────────────────────────────────────────────────────

    @staticmethod
    def _hydrate_rule(d: dict[str, Any]) -> dict[str, Any]:
        if d.get("is_one_off") is not None:
            d["is_one_off"] = bool(d["is_one_off"])
        return d

    def list_rules(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT r.*, c.name AS category_name, c.slug AS category_slug, c.color AS category_color
                FROM merchant_rules r
                LEFT JOIN categories c ON c.id = r.category_id
                WHERE r.user_id = ?
                ORDER BY r.priority DESC, LENGTH(r.pattern) DESC, r.created_at DESC
                """,
                (user_id,),
            ).fetchall()
            return [self._hydrate_rule(dict(r)) for r in rows]

    def get_rule(self, user_id: str, rule_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT r.*, c.name AS category_name, c.slug AS category_slug, c.color AS category_color
                FROM merchant_rules r
                LEFT JOIN categories c ON c.id = r.category_id
                WHERE r.id = ? AND r.user_id = ?
                """,
                (rule_id, user_id),
            ).fetchone()
            return self._hydrate_rule(dict(row)) if row else None

    def upsert_rule(
        self,
        user_id: str,
        *,
        pattern: str,
        match_type: str = "contains",
        account_scope: str = "any",
        clean_merchant: str = "",
        category_id: str | None = None,
        flow_kind: str = "",
        entity_scope: str = "",
        is_one_off: bool | None = None,
        priority: int = 100,
        source: str = "user",
    ) -> dict[str, Any]:
        now = utc_now()
        clean_pat = pattern.strip()
        mtype = match_type if match_type in {"contains", "exact", "regex"} else "contains"
        if mtype == "regex":
            validate_safe_regex(clean_pat)
        ascope = account_scope if account_scope in {"any", "personal", "llc"} else "any"
        fkind = flow_kind if flow_kind in {"", "expense", "tax", "transfer", "income", "refund"} else ""
        escope = entity_scope if entity_scope in {"", "personal", "llc"} else ""
        one_off_val = None if is_one_off is None else (1 if is_one_off else 0)
        with self._conn() as conn:
            existing = conn.execute(
                """
                SELECT id FROM merchant_rules
                WHERE user_id = ? AND LOWER(pattern) = LOWER(?) AND match_type = ? AND account_scope = ?
                """,
                (user_id, clean_pat, mtype, ascope),
            ).fetchone()
            if existing:
                rule_id = existing["id"]
                conn.execute(
                    """
                    UPDATE merchant_rules
                    SET pattern = ?, clean_merchant = ?, category_id = ?, flow_kind = ?,
                        entity_scope = ?, is_one_off = ?, priority = ?, source = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (
                        clean_pat,
                        clean_merchant.strip()[:120],
                        category_id,
                        fkind,
                        escope,
                        one_off_val,
                        int(priority),
                        source,
                        now,
                        rule_id,
                        user_id,
                    ),
                )
            else:
                rule_id = new_id("rul")
                conn.execute(
                    """
                    INSERT INTO merchant_rules (
                        id, user_id, pattern, match_type, account_scope, clean_merchant,
                        category_id, flow_kind, entity_scope, is_one_off, priority, source,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rule_id,
                        user_id,
                        clean_pat,
                        mtype,
                        ascope,
                        clean_merchant.strip()[:120],
                        category_id,
                        fkind,
                        escope,
                        one_off_val,
                        int(priority),
                        source,
                        now,
                        now,
                    ),
                )
            row = conn.execute(
                """
                SELECT r.*, c.name AS category_name, c.slug AS category_slug, c.color AS category_color
                FROM merchant_rules r
                LEFT JOIN categories c ON c.id = r.category_id
                WHERE r.id = ?
                """,
                (rule_id,),
            ).fetchone()
            return self._hydrate_rule(dict(row))

    def update_rule(
        self,
        user_id: str,
        rule_id: str,
        *,
        pattern: str,
        match_type: str = "contains",
        account_scope: str = "any",
        clean_merchant: str = "",
        category_id: str | None = None,
        flow_kind: str = "",
        entity_scope: str = "",
        is_one_off: bool | None = None,
        priority: int = 100,
        source: str = "user",
    ) -> dict[str, Any] | None:
        now = utc_now()
        clean_pat = pattern.strip()
        mtype = match_type if match_type in {"contains", "exact", "regex"} else "contains"
        if mtype == "regex":
            validate_safe_regex(clean_pat)
        ascope = account_scope if account_scope in {"any", "personal", "llc"} else "any"
        fkind = flow_kind if flow_kind in {"", "expense", "tax", "transfer", "income", "refund"} else ""
        escope = entity_scope if entity_scope in {"", "personal", "llc"} else ""
        one_off_val = None if is_one_off is None else (1 if is_one_off else 0)
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT id FROM merchant_rules WHERE id = ? AND user_id = ?",
                (rule_id, user_id),
            ).fetchone()
            if not existing:
                return None
            conflict = conn.execute(
                """
                SELECT id FROM merchant_rules
                WHERE user_id = ? AND id != ?
                  AND LOWER(pattern) = LOWER(?) AND match_type = ? AND account_scope = ?
                """,
                (user_id, rule_id, clean_pat, mtype, ascope),
            ).fetchone()
            if conflict:
                raise ValueError(
                    f"Another rule already exists for pattern '{clean_pat}' in scope '{ascope}'."
                )
            conn.execute(
                """
                UPDATE merchant_rules
                SET pattern = ?, match_type = ?, account_scope = ?, clean_merchant = ?,
                    category_id = ?, flow_kind = ?, entity_scope = ?, is_one_off = ?,
                    priority = ?, source = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    clean_pat,
                    mtype,
                    ascope,
                    clean_merchant.strip()[:120],
                    category_id,
                    fkind,
                    escope,
                    one_off_val,
                    int(priority),
                    source,
                    now,
                    rule_id,
                    user_id,
                ),
            )
            row = conn.execute(
                """
                SELECT r.*, c.name AS category_name, c.slug AS category_slug, c.color AS category_color
                FROM merchant_rules r
                LEFT JOIN categories c ON c.id = r.category_id
                WHERE r.id = ?
                """,
                (rule_id,),
            ).fetchone()
            return self._hydrate_rule(dict(row)) if row else None

    def delete_rule(self, user_id: str, rule_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM merchant_rules WHERE id = ? AND user_id = ?", (rule_id, user_id))
            return cur.rowcount > 0

    def find_rule_by_key(
        self,
        user_id: str,
        *,
        pattern: str,
        match_type: str = "contains",
        account_scope: str = "any",
    ) -> dict[str, Any] | None:
        clean_pat = pattern.strip()
        mtype = match_type if match_type in {"contains", "exact", "regex"} else "contains"
        if mtype == "regex":
            validate_safe_regex(clean_pat)
        ascope = account_scope if account_scope in {"any", "personal", "llc"} else "any"
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT * FROM merchant_rules
                WHERE user_id = ? AND LOWER(pattern) = LOWER(?) AND match_type = ? AND account_scope = ?
                """,
                (user_id, clean_pat, mtype, ascope),
            ).fetchone()
            return self._hydrate_rule(dict(row)) if row else None
