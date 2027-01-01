from __future__ import annotations

from typing import Any

from app.db.schema import BaseDatabase, new_id, utc_now


class TransactionsMixin(BaseDatabase):
    """CSV imports, transaction queries, snapshots, CRUD, and triage dismissal."""

    def get_transactions_by_ids(self, user_id: str, tx_ids: list[str]) -> list[dict[str, Any]]:
        clean_ids = [str(tid).strip() for tid in tx_ids if str(tid).strip()]
        if not clean_ids:
            return []
        with self._conn() as conn:
            placeholders = ",".join("?" for _ in clean_ids)
            rows = conn.execute(
                f"""
                SELECT id, merchant_name, category_id, flow_kind, entity_scope,
                       is_one_off, memo, triage_reviewed, manual_lock, categorized_by
                FROM transactions
                WHERE user_id = ? AND id IN ({placeholders})
                """,
                [user_id, *clean_ids],
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["is_one_off"] = bool(d.get("is_one_off"))
                d["triage_reviewed"] = bool(d.get("triage_reviewed"))
                d["manual_lock"] = bool(d.get("manual_lock"))
                out.append(d)
            return out

    def restore_transaction_snapshots(self, user_id: str, snapshots: list[dict[str, Any]]) -> int:
        if not snapshots:
            return 0
        now = utc_now()
        restored = 0
        with self._conn() as conn:
            for snap in snapshots:
                tid = str(snap.get("id") or "").strip()
                if not tid:
                    continue
                cur = conn.execute(
                    """
                    UPDATE transactions
                    SET merchant_name = ?,
                        category_id = ?,
                        flow_kind = ?,
                        entity_scope = ?,
                        is_one_off = ?,
                        memo = ?,
                        triage_reviewed = ?,
                        manual_lock = ?,
                        categorized_by = ?,
                        updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (
                        str(snap.get("merchant_name") or ""),
                        snap.get("category_id"),
                        str(snap.get("flow_kind") or "expense"),
                        str(snap.get("entity_scope") or "personal"),
                        1 if snap.get("is_one_off") else 0,
                        str(snap.get("memo") or ""),
                        1 if snap.get("triage_reviewed") else 0,
                        1 if snap.get("manual_lock") else 0,
                        str(snap.get("categorized_by") or "default"),
                        now,
                        tid,
                        user_id,
                    ),
                )
                restored += cur.rowcount
        return restored

    @staticmethod
    def _hydrate_tx(d: dict[str, Any]) -> dict[str, Any]:
        d["is_one_off"] = bool(d.get("is_one_off"))
        d["is_opaque"] = bool(d.get("is_opaque"))
        raw_tr = d.get("triage_reviewed")
        d["triage_dismissed"] = isinstance(raw_tr, int) and not isinstance(raw_tr, bool) and raw_tr >= 2
        d["triage_reviewed"] = bool(raw_tr)
        d["manual_lock"] = bool(d.get("manual_lock"))
        d.setdefault("splits", [])
        d["is_split"] = bool(d["splits"])
        return d

    @staticmethod
    def _hydrate_split(d: dict[str, Any]) -> dict[str, Any]:
        d["is_one_off"] = bool(d.get("is_one_off"))
        d["amount_usd"] = round(float(d.get("amount_usd") or 0.0), 2)
        d["sort_order"] = int(d.get("sort_order") or 0)
        return d

    def _attach_splits_in_conn(
        self,
        conn: Any,
        user_id: str,
        txs: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if not txs:
            return txs
        tx_ids = [str(t["id"]) for t in txs if t.get("id")]
        by_parent: dict[str, list[dict[str, Any]]] = {}
        for idx in range(0, len(tx_ids), 400):
            chunk = tx_ids[idx : idx + 400]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"""
                SELECT s.*,
                       c.name AS category_name,
                       c.slug AS category_slug,
                       c.color AS category_color
                FROM transaction_splits s
                LEFT JOIN categories c ON c.id = s.category_id
                WHERE s.user_id = ? AND s.parent_tx_id IN ({placeholders})
                ORDER BY s.sort_order ASC, s.created_at ASC
                """,
                [user_id, *chunk],
            ).fetchall()
            for r in rows:
                item = self._hydrate_split(dict(r))
                by_parent.setdefault(str(item["parent_tx_id"]), []).append(item)
        for t in txs:
            splits = by_parent.get(str(t["id"]), [])
            t["splits"] = splits
            t["is_split"] = bool(splits)
        return txs

    def create_import_and_insert_transactions(
        self,
        user_id: str,
        *,
        account_id: str,
        filename: str,
        detected_format: str,
        rows_total: int,
        rows_skipped: int,
        parsed_rows: list[dict[str, Any]],
        is_sample: bool = False,
    ) -> dict[str, Any]:
        now = utc_now()
        imp_id = new_id("imp")
        dates = sorted(str(r["tx_date"]) for r in parsed_rows if r.get("tx_date"))
        date_min = dates[0] if dates else ""
        date_max = dates[-1] if dates else ""
        inserted = 0
        duplicates = 0
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO imports (
                    id, user_id, account_id, filename, detected_format,
                    rows_total, rows_inserted, rows_duplicate, rows_skipped,
                    date_min, date_max, is_sample, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?, ?)
                """,
                (imp_id, user_id, account_id, filename[:160], detected_format, rows_total, rows_skipped, date_min, date_max, int(is_sample), now),
            )
            for row in parsed_rows:
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO transactions (
                        id, user_id, account_id, import_id, tx_fingerprint,
                        tx_date, posted_date, raw_description, merchant_name, merchant_key,
                        amount_usd, flow_kind, transfer_subtype, entity_scope,
                        category_id, source_category, source_type, check_number,
                        is_one_off, is_opaque, triage_reviewed, manual_lock,
                        categorized_by, memo, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
                    """,
                    (
                        new_id("tx"),
                        user_id,
                        account_id,
                        imp_id,
                        row["tx_fingerprint"],
                        row["tx_date"],
                        row.get("posted_date", row["tx_date"]),
                        row["raw_description"],
                        row.get("merchant_name", row["raw_description"]),
                        row.get("merchant_key", ""),
                        round(float(row["amount_usd"]), 2),
                        row.get("flow_kind", "expense"),
                        row.get("transfer_subtype", ""),
                        row.get("entity_scope", "personal"),
                        row.get("category_id"),
                        row.get("source_category", ""),
                        row.get("source_type", ""),
                        row.get("check_number", ""),
                        1 if row.get("is_one_off") else 0,
                        1 if row.get("is_opaque") else 0,
                        1 if row.get("triage_reviewed") else 0,
                        row.get("categorized_by", "uncategorized"),
                        row.get("memo", ""),
                        now,
                        now,
                    ),
                )
                if cur.rowcount > 0:
                    inserted += 1
                else:
                    duplicates += 1
            conn.execute(
                "UPDATE imports SET rows_inserted = ?, rows_duplicate = ? WHERE id = ?",
                (inserted, duplicates, imp_id),
            )
            imp_row = conn.execute(
                """
                SELECT i.*, a.name AS account_name, a.entity_scope AS account_scope
                FROM imports i
                JOIN accounts a ON a.id = i.account_id
                WHERE i.id = ?
                """,
                (imp_id,),
            ).fetchone()
            return dict(imp_row)

    def list_imports(self, user_id: str, limit: int = 40) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT i.*, a.name AS account_name, a.entity_scope AS account_scope
                FROM imports i
                JOIN accounts a ON a.id = i.account_id
                WHERE i.user_id = ?
                ORDER BY i.created_at DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_import(self, user_id: str, import_id: str) -> dict[str, int]:
        with self._conn() as conn:
            tx_ids = [
                r["id"]
                for r in conn.execute(
                    "SELECT id FROM transactions WHERE user_id = ? AND import_id = ?",
                    (user_id, import_id),
                ).fetchall()
            ]
            tx_cur = conn.execute(
                "DELETE FROM transactions WHERE user_id = ? AND import_id = ?", (user_id, import_id)
            )
            imp_cur = conn.execute(
                "DELETE FROM imports WHERE user_id = ? AND id = ?", (user_id, import_id)
            )
            if tx_ids:
                self._prune_duplicate_reviews_in_tx(conn, user_id, tx_ids)
            return {"deleted_imports": imp_cur.rowcount, "deleted_transactions": tx_cur.rowcount}

    @staticmethod
    def _build_split_level_clauses(
        alias: str,
        *,
        scope: str = "combined",
        category_id: str = "",
        flow_kind: str = "",
        only_uncategorized: bool = False,
        only_one_off: bool = False,
    ) -> tuple[list[str], list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if scope in {"personal", "llc"}:
            clauses.append(f"{alias}.entity_scope = ?")
            params.append(scope)
        if category_id == "__uncategorized__":
            clauses.append(f"{alias}.category_id IS NULL AND {alias}.flow_kind IN ('expense', 'refund')")
        elif category_id:
            clauses.append(f"{alias}.category_id = ?")
            params.append(category_id)
        if flow_kind:
            clauses.append(f"{alias}.flow_kind = ?")
            params.append(flow_kind)
        if only_uncategorized:
            clauses.append(f"{alias}.category_id IS NULL AND {alias}.flow_kind IN ('expense', 'refund')")
        if only_one_off:
            clauses.append(f"{alias}.is_one_off = 1")
        return clauses, params

    @classmethod
    def _build_parent_only_filters(
        cls,
        user_id: str,
        *,
        account_id: str = "",
        date_from: str = "",
        date_to: str = "",
        merchant_key: str = "",
        min_amount: float | None = None,
        max_amount: float | None = None,
    ) -> tuple[str, list[Any]]:
        where = " WHERE t.user_id = ?"
        params: list[Any] = [user_id]
        if account_id:
            where += " AND t.account_id = ?"
            params.append(account_id)
        if date_from:
            where += " AND t.tx_date >= ?"
            params.append(date_from)
        if date_to:
            where += " AND t.tx_date <= ?"
            params.append(date_to)
        if merchant_key:
            where += " AND t.merchant_key = ?"
            params.append(merchant_key)
        if min_amount is not None:
            where += " AND ABS(t.amount_usd) >= ?"
            params.append(float(min_amount))
        if max_amount is not None:
            where += " AND ABS(t.amount_usd) <= ?"
            params.append(float(max_amount))
        return where, params

    @classmethod
    def _build_tx_filters(
        cls,
        user_id: str,
        *,
        scope: str = "combined",
        account_id: str = "",
        category_id: str = "",
        flow_kind: str = "",
        date_from: str = "",
        date_to: str = "",
        search: str = "",
        merchant_key: str = "",
        only_uncategorized: bool = False,
        only_one_off: bool = False,
        min_amount: float | None = None,
        max_amount: float | None = None,
    ) -> tuple[str, list[Any]]:
        where, params = cls._build_parent_only_filters(
            user_id,
            account_id=account_id,
            date_from=date_from,
            date_to=date_to,
            merchant_key=merchant_key,
            min_amount=min_amount,
            max_amount=max_amount,
        )
        parent_split_clauses, parent_split_params = cls._build_split_level_clauses(
            "t",
            scope=scope,
            category_id=category_id,
            flow_kind=flow_kind,
            only_uncategorized=only_uncategorized,
            only_one_off=only_one_off,
        )
        if parent_split_clauses:
            child_clauses, child_params = cls._build_split_level_clauses(
                "sp",
                scope=scope,
                category_id=category_id,
                flow_kind=flow_kind,
                only_uncategorized=only_uncategorized,
                only_one_off=only_one_off,
            )
            parent_expr = " AND ".join(parent_split_clauses)
            child_expr = " AND ".join(child_clauses)
            where += (
                " AND ("
                f"(NOT EXISTS (SELECT 1 FROM transaction_splits sp WHERE sp.user_id = t.user_id AND sp.parent_tx_id = t.id) AND {parent_expr})"
                f" OR EXISTS (SELECT 1 FROM transaction_splits sp WHERE sp.user_id = t.user_id AND sp.parent_tx_id = t.id AND {child_expr})"
                ")"
            )
            params.extend(parent_split_params)
            params.extend(child_params)
        if search.strip():
            like = f"%{search.strip()}%"
            where += (
                " AND ("
                "t.merchant_name LIKE ? OR t.raw_description LIKE ? OR t.memo LIKE ?"
                " OR (NOT EXISTS (SELECT 1 FROM transaction_splits sp WHERE sp.user_id = t.user_id AND sp.parent_tx_id = t.id) AND COALESCE(c.name, '') LIKE ?)"
                " OR EXISTS ("
                "SELECT 1 FROM transaction_splits sp LEFT JOIN categories sc ON sc.id = sp.category_id "
                "WHERE sp.user_id = t.user_id AND sp.parent_tx_id = t.id "
                "AND (sp.memo LIKE ? OR COALESCE(sc.name, '') LIKE ?)"
                ")"
                ")"
            )
            params.extend([like, like, like, like, like, like])
        return where, params

    @staticmethod
    def _resolve_tx_order_by(sort_by: str, sort_dir: str) -> str:
        d = "ASC" if sort_dir == "asc" else "DESC"
        if sort_by == "amount":
            return "t.amount_usd ASC, t.tx_date DESC" if d == "DESC" else "t.amount_usd DESC, t.tx_date DESC"
        if sort_by == "merchant":
            return f"LOWER(COALESCE(NULLIF(t.merchant_name, ''), t.raw_description)) {d}, t.tx_date DESC"
        if sort_by == "account":
            return f"LOWER(a.name) {d}, t.tx_date DESC"
        if sort_by == "category":
            return f"CASE WHEN c.name IS NULL THEN 1 ELSE 0 END, LOWER(COALESCE(c.name, '')) {d}, t.tx_date DESC"
        if sort_by == "flow":
            return f"t.flow_kind {d}, t.entity_scope ASC, t.tx_date DESC"
        return f"t.tx_date {d}, t.created_at {d}"

    def summarize_transactions(
        self,
        user_id: str,
        *,
        scope: str = "combined",
        account_id: str = "",
        category_id: str = "",
        flow_kind: str = "",
        date_from: str = "",
        date_to: str = "",
        search: str = "",
        merchant_key: str = "",
        only_uncategorized: bool = False,
        only_one_off: bool = False,
        min_amount: float | None = None,
        max_amount: float | None = None,
    ) -> dict[str, Any]:
        count_where, count_params = self._build_tx_filters(
            user_id,
            scope=scope,
            account_id=account_id,
            category_id=category_id,
            flow_kind=flow_kind,
            date_from=date_from,
            date_to=date_to,
            search=search,
            merchant_key=merchant_key,
            only_uncategorized=only_uncategorized,
            only_one_off=only_one_off,
            min_amount=min_amount,
            max_amount=max_amount,
        )
        parent_base_where, parent_base_params = self._build_parent_only_filters(
            user_id,
            account_id=account_id,
            date_from=date_from,
            date_to=date_to,
            merchant_key=merchant_key,
            min_amount=min_amount,
            max_amount=max_amount,
        )
        # Branch 1: unsplit parent rows
        unsplit_where = parent_base_where + " AND NOT EXISTS (SELECT 1 FROM transaction_splits sp WHERE sp.user_id = t.user_id AND sp.parent_tx_id = t.id)"
        unsplit_params = list(parent_base_params)
        p_clauses, p_params = self._build_split_level_clauses(
            "t",
            scope=scope,
            category_id=category_id,
            flow_kind=flow_kind,
            only_uncategorized=only_uncategorized,
            only_one_off=only_one_off,
        )
        if p_clauses:
            unsplit_where += " AND " + " AND ".join(p_clauses)
            unsplit_params.extend(p_params)
        if search.strip():
            like = f"%{search.strip()}%"
            unsplit_where += " AND (t.merchant_name LIKE ? OR t.raw_description LIKE ? OR t.memo LIKE ? OR COALESCE(c.name, '') LIKE ?)"
            unsplit_params.extend([like, like, like, like])

        # Branch 2: split child slices (parent row excluded to prevent double-counting)
        split_where = parent_base_where
        split_params = list(parent_base_params)
        s_clauses, s_params = self._build_split_level_clauses(
            "sp",
            scope=scope,
            category_id=category_id,
            flow_kind=flow_kind,
            only_uncategorized=only_uncategorized,
            only_one_off=only_one_off,
        )
        if s_clauses:
            split_where += " AND " + " AND ".join(s_clauses)
            split_params.extend(s_params)
        if search.strip():
            like = f"%{search.strip()}%"
            split_where += " AND (t.merchant_name LIKE ? OR t.raw_description LIKE ? OR t.memo LIKE ? OR sp.memo LIKE ? OR COALESCE(sc.name, '') LIKE ?)"
            split_params.extend([like, like, like, like, like])

        with self._conn() as conn:
            cnt_row = conn.execute(
                f"""
                SELECT COUNT(*) AS cnt
                FROM transactions t
                JOIN accounts a ON a.id = t.account_id
                LEFT JOIN categories c ON c.id = t.category_id
                {count_where}
                """,
                count_params,
            ).fetchone()
            total_count = int(cnt_row["cnt"] or 0) if cnt_row else 0

            row = conn.execute(
                f"""
                WITH eff AS (
                    SELECT t.amount_usd AS amount_usd, t.flow_kind AS flow_kind
                    FROM transactions t
                    JOIN accounts a ON a.id = t.account_id
                    LEFT JOIN categories c ON c.id = t.category_id
                    {unsplit_where}
                    UNION ALL
                    SELECT sp.amount_usd AS amount_usd, sp.flow_kind AS flow_kind
                    FROM transaction_splits sp
                    JOIN transactions t ON t.id = sp.parent_tx_id AND t.user_id = sp.user_id
                    JOIN accounts a ON a.id = t.account_id
                    LEFT JOIN categories sc ON sc.id = sp.category_id
                    {split_where}
                )
                SELECT COALESCE(SUM(CASE WHEN flow_kind IN ('expense', 'refund') THEN -amount_usd ELSE 0.0 END), 0.0) AS net_spend_usd,
                       COALESCE(SUM(CASE WHEN amount_usd < 0 THEN -amount_usd ELSE 0.0 END), 0.0) AS outflows_usd,
                       COALESCE(SUM(CASE WHEN amount_usd > 0 THEN amount_usd ELSE 0.0 END), 0.0) AS inflows_usd,
                       COALESCE(AVG(CASE WHEN flow_kind = 'expense' AND amount_usd < 0 THEN -amount_usd END), 0.0) AS avg_expense_usd,
                       COALESCE(SUM(CASE WHEN flow_kind = 'expense' AND amount_usd < 0 THEN 1 ELSE 0 END), 0) AS expense_count,
                       COALESCE(SUM(amount_usd), 0.0) AS net_cashflow_usd
                FROM eff
                """,
                [*unsplit_params, *split_params],
            ).fetchone()
            if not row:
                return {
                    "total_count": total_count,
                    "net_spend_usd": 0.0,
                    "outflows_usd": 0.0,
                    "inflows_usd": 0.0,
                    "avg_expense_usd": 0.0,
                    "expense_count": 0,
                    "net_cashflow_usd": 0.0,
                }
            return {
                "total_count": total_count,
                "net_spend_usd": round(float(row["net_spend_usd"] or 0.0), 2),
                "outflows_usd": round(float(row["outflows_usd"] or 0.0), 2),
                "inflows_usd": round(float(row["inflows_usd"] or 0.0), 2),
                "avg_expense_usd": round(float(row["avg_expense_usd"] or 0.0), 2),
                "expense_count": int(row["expense_count"] or 0),
                "net_cashflow_usd": round(float(row["net_cashflow_usd"] or 0.0), 2),
            }

    def count_transactions(
        self,
        user_id: str,
        *,
        scope: str = "combined",
        account_id: str = "",
        category_id: str = "",
        flow_kind: str = "",
        date_from: str = "",
        date_to: str = "",
        search: str = "",
        merchant_key: str = "",
        only_uncategorized: bool = False,
        only_one_off: bool = False,
        min_amount: float | None = None,
        max_amount: float | None = None,
    ) -> int:
        summary = self.summarize_transactions(
            user_id,
            scope=scope,
            account_id=account_id,
            category_id=category_id,
            flow_kind=flow_kind,
            date_from=date_from,
            date_to=date_to,
            search=search,
            merchant_key=merchant_key,
            only_uncategorized=only_uncategorized,
            only_one_off=only_one_off,
            min_amount=min_amount,
            max_amount=max_amount,
        )
        return int(summary["total_count"])

    def list_transactions(
        self,
        user_id: str,
        *,
        scope: str = "combined",
        account_id: str = "",
        category_id: str = "",
        flow_kind: str = "",
        date_from: str = "",
        date_to: str = "",
        search: str = "",
        merchant_key: str = "",
        only_uncategorized: bool = False,
        only_one_off: bool = False,
        min_amount: float | None = None,
        max_amount: float | None = None,
        sort_by: str = "date",
        sort_dir: str = "desc",
        limit: int = 5000,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        where, params = self._build_tx_filters(
            user_id,
            scope=scope,
            account_id=account_id,
            category_id=category_id,
            flow_kind=flow_kind,
            date_from=date_from,
            date_to=date_to,
            search=search,
            merchant_key=merchant_key,
            only_uncategorized=only_uncategorized,
            only_one_off=only_one_off,
            min_amount=min_amount,
            max_amount=max_amount,
        )
        order_by = self._resolve_tx_order_by(sort_by, sort_dir)
        with self._conn() as conn:
            sql = f"""
                SELECT t.*,
                       a.name AS account_name,
                       a.institution AS account_institution,
                       a.account_type AS account_type,
                       c.name AS category_name,
                       c.slug AS category_slug,
                       c.color AS category_color
                FROM transactions t
                JOIN accounts a ON a.id = t.account_id
                LEFT JOIN categories c ON c.id = t.category_id
                {where}
                ORDER BY {order_by}
                LIMIT ? OFFSET ?
            """
            params.extend([limit, offset])
            txs = [self._hydrate_tx(dict(r)) for r in conn.execute(sql, params).fetchall()]
            return self._attach_splits_in_conn(conn, user_id, txs)

    def create_manual_transaction(
        self,
        user_id: str,
        *,
        account_id: str,
        client_id: str = "",
        tx_date: str,
        merchant_name: str,
        merchant_key: str,
        amount_usd: float,
        flow_kind: str = "expense",
        entity_scope: str = "personal",
        category_id: str | None = None,
        is_one_off: bool = False,
        memo: str = "",
        raw_description: str = "",
    ) -> dict[str, Any]:
        now = utc_now()
        tx_id = new_id("tx")
        fingerprint = f"manual:client:{client_id}" if client_id else f"manual:{tx_id}"
        fkind = flow_kind if flow_kind in {"expense", "tax", "transfer", "income", "refund"} else "expense"
        escope = entity_scope if entity_scope in {"personal", "llc"} else "personal"
        cat_id = None if (fkind in {"transfer", "tax", "income"} or not category_id) else str(category_id)
        clean_name = merchant_name.strip()[:140]
        raw_desc = (raw_description or clean_name).strip()[:300]
        mkey = (merchant_key or clean_name).strip().upper()[:120]
        with self._conn() as conn:
            if cat_id:
                cat_row = conn.execute(
                    "SELECT entity_scope FROM categories WHERE id = ? AND user_id = ?",
                    (cat_id, user_id),
                ).fetchone()
                if not cat_row:
                    cat_id = None
                elif cat_row["entity_scope"] in {"personal", "llc"}:
                    escope = cat_row["entity_scope"]
            inserted = conn.execute(
                """
                INSERT INTO transactions (
                    id, user_id, account_id, import_id, tx_fingerprint, tx_date, posted_date,
                    raw_description, merchant_name, merchant_key, amount_usd, flow_kind,
                    transfer_subtype, entity_scope, category_id, source_category, source_type,
                    check_number, is_one_off, is_opaque, triage_reviewed, manual_lock,
                    categorized_by, memo, created_at, updated_at
                ) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, '', 'MANUAL', '', ?, 0, 1, 1, 'manual', ?, ?, ?)
                ON CONFLICT(user_id, tx_fingerprint) DO NOTHING
                """,
                (
                    tx_id,
                    user_id,
                    account_id,
                    fingerprint,
                    tx_date,
                    tx_date,
                    raw_desc,
                    clean_name,
                    mkey,
                    round(float(amount_usd), 2),
                    fkind,
                    escope,
                    cat_id,
                    1 if is_one_off else 0,
                    memo.strip()[:400],
                    now,
                    now,
                ),
            )
            if not inserted.rowcount:
                tx_id = conn.execute(
                    "SELECT id FROM transactions WHERE user_id = ? AND tx_fingerprint = ?",
                    (user_id, fingerprint),
                ).fetchone()["id"]
        created = self.get_transaction(user_id, tx_id)
        assert created is not None
        return created

    def get_transaction(self, user_id: str, tx_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT t.*,
                       a.name AS account_name,
                       a.institution AS account_institution,
                       a.account_type AS account_type,
                       c.name AS category_name,
                       c.slug AS category_slug,
                       c.color AS category_color
                FROM transactions t
                JOIN accounts a ON a.id = t.account_id
                LEFT JOIN categories c ON c.id = t.category_id
                WHERE t.id = ? AND t.user_id = ?
                """,
                (tx_id, user_id),
            ).fetchone()
            if not row:
                return None
            tx = self._hydrate_tx(dict(row))
            self._attach_splits_in_conn(conn, user_id, [tx])
            return tx

    def get_transaction_splits(self, user_id: str, tx_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT s.*,
                       c.name AS category_name,
                       c.slug AS category_slug,
                       c.color AS category_color
                FROM transaction_splits s
                LEFT JOIN categories c ON c.id = s.category_id
                WHERE s.user_id = ? AND s.parent_tx_id = ?
                ORDER BY s.sort_order ASC, s.created_at ASC
                """,
                (user_id, tx_id),
            ).fetchall()
            return [self._hydrate_split(dict(r)) for r in rows]

    def replace_transaction_splits(
        self,
        user_id: str,
        tx_id: str,
        splits: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        if len(splits) < 2:
            raise ValueError("A split transaction requires at least 2 lines.")
        if len(splits) > 25:
            raise ValueError("A transaction can have at most 25 split lines.")
        now = utc_now()
        with self.transaction() as conn:
            parent = conn.execute(
                "SELECT id, amount_usd, flow_kind, entity_scope FROM transactions WHERE id = ? AND user_id = ?",
                (tx_id, user_id),
            ).fetchone()
            if not parent:
                return None
            parent_cents = int(round(float(parent["amount_usd"]) * 100))
            if parent_cents == 0:
                raise ValueError("Cannot split a $0.00 transaction.")

            cat_rows = conn.execute(
                "SELECT id, entity_scope FROM categories WHERE user_id = ?",
                (user_id,),
            ).fetchall()
            cat_scope_by_id = {str(r["id"]): str(r["entity_scope"] or "personal") for r in cat_rows}

            prepared: list[tuple[Any, ...]] = []
            sum_cents = 0
            for idx, leg in enumerate(splits):
                raw_amt = float(leg.get("amount_usd") or 0.0)
                leg_cents = int(round(raw_amt * 100))
                if leg_cents == 0:
                    raise ValueError(f"Split line {idx + 1} must have a non-zero amount.")
                if (leg_cents > 0) != (parent_cents > 0):
                    raise ValueError(
                        f"Split line {idx + 1} amount must have the same sign as the parent bank transaction."
                    )
                sum_cents += leg_cents

                fkind_raw = str(leg.get("flow_kind") or parent["flow_kind"] or "expense").strip().lower()
                fkind = fkind_raw if fkind_raw in {"expense", "tax", "transfer", "income", "refund"} else "expense"

                raw_cat = leg.get("category_id")
                cat_id = None if (fkind in {"transfer", "tax", "income"} or raw_cat in (None, "")) else str(raw_cat)
                if cat_id and cat_id not in cat_scope_by_id:
                    raise ValueError(f"Category '{cat_id}' not found.")

                escope_raw = str(leg.get("entity_scope") or "").strip().lower()
                if escope_raw in {"personal", "llc"}:
                    escope = escope_raw
                elif cat_id and cat_scope_by_id.get(cat_id) in {"personal", "llc"}:
                    escope = cat_scope_by_id[cat_id]
                else:
                    escope = "llc" if parent["entity_scope"] == "llc" else "personal"

                is_one_off = 1 if leg.get("is_one_off") else 0
                memo = str(leg.get("memo") or "").strip()[:400]
                prepared.append(
                    (
                        new_id("spl"),
                        user_id,
                        tx_id,
                        cat_id,
                        escope,
                        fkind,
                        is_one_off,
                        round(leg_cents / 100.0, 2),
                        memo,
                        idx,
                        now,
                        now,
                    )
                )

            if sum_cents != parent_cents:
                diff_usd = (parent_cents - sum_cents) / 100.0
                raise ValueError(
                    f"Split lines must sum exactly to {parent_cents / 100.0:.2f} "
                    f"(got {sum_cents / 100.0:.2f}, off by {diff_usd:+.2f})."
                )

            conn.execute(
                "DELETE FROM transaction_splits WHERE user_id = ? AND parent_tx_id = ?",
                (user_id, tx_id),
            )
            conn.executemany(
                """
                INSERT INTO transaction_splits (
                    id, user_id, parent_tx_id, category_id, entity_scope,
                    flow_kind, is_one_off, amount_usd, memo, sort_order,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                prepared,
            )
            # Lock and mark parent reviewed while preserving immutable CSV dedup fingerprint & bank total
            conn.execute(
                "UPDATE transactions SET manual_lock = 1, triage_reviewed = 1, updated_at = ? WHERE id = ? AND user_id = ?",
                (now, tx_id, user_id),
            )
        return self.get_transaction(user_id, tx_id)

    def delete_transaction_splits(self, user_id: str, tx_id: str) -> tuple[dict[str, Any] | None, int]:
        now = utc_now()
        with self.transaction() as conn:
            parent = conn.execute(
                "SELECT id FROM transactions WHERE id = ? AND user_id = ?",
                (tx_id, user_id),
            ).fetchone()
            if not parent:
                return None, 0
            cur = conn.execute(
                "DELETE FROM transaction_splits WHERE user_id = ? AND parent_tx_id = ?",
                (user_id, tx_id),
            )
            if cur.rowcount > 0:
                conn.execute(
                    "UPDATE transactions SET updated_at = ? WHERE id = ? AND user_id = ?",
                    (now, tx_id, user_id),
                )
        return self.get_transaction(user_id, tx_id), int(cur.rowcount)

    def update_transaction(
        self,
        user_id: str,
        tx_id: str,
        patch: dict[str, Any],
        *,
        mark_manual: bool = True,
    ) -> dict[str, Any] | None:
        filtered: dict[str, Any] = {}
        if "category_id" in patch:
            val = patch["category_id"]
            filtered["category_id"] = None if val in (None, "") else str(val)
            if mark_manual:
                filtered["categorized_by"] = "manual"
                filtered["triage_reviewed"] = 1
        if "merchant_name" in patch and patch["merchant_name"] is not None:
            filtered["merchant_name"] = str(patch["merchant_name"]).strip()[:140]
        if "flow_kind" in patch and patch["flow_kind"] in {"expense", "tax", "transfer", "income", "refund"}:
            filtered["flow_kind"] = patch["flow_kind"]
            if patch["flow_kind"] in {"transfer", "tax", "income"}:
                filtered["category_id"] = None
            if mark_manual:
                filtered["triage_reviewed"] = 1
        if "transfer_subtype" in patch and patch["transfer_subtype"] is not None:
            filtered["transfer_subtype"] = str(patch["transfer_subtype"]).strip()[:40]
        if "entity_scope" in patch and patch["entity_scope"] in {"personal", "llc"}:
            filtered["entity_scope"] = patch["entity_scope"]
        if "is_one_off" in patch and patch["is_one_off"] is not None:
            filtered["is_one_off"] = 1 if patch["is_one_off"] else 0
        if "triage_reviewed" in patch and patch["triage_reviewed"] is not None:
            filtered["triage_reviewed"] = 1 if patch["triage_reviewed"] else 0
        if "memo" in patch and patch["memo"] is not None:
            filtered["memo"] = str(patch["memo"]).strip()[:400]
            if filtered["memo"] and mark_manual:
                filtered["triage_reviewed"] = 1
        explicit_lock = patch["manual_lock"] if ("manual_lock" in patch and patch["manual_lock"] is not None) else None
        if explicit_lock is not None:
            filtered["manual_lock"] = 1 if explicit_lock else 0
        if not filtered:
            return self.get_transaction(user_id, tx_id)
        if mark_manual and explicit_lock is None:
            filtered["manual_lock"] = 1
        filtered["updated_at"] = utc_now()
        with self._conn() as conn:
            if filtered.get("category_id") and "entity_scope" not in filtered:
                cat_row = conn.execute(
                    "SELECT entity_scope FROM categories WHERE id = ? AND user_id = ?",
                    (filtered["category_id"], user_id),
                ).fetchone()
                if cat_row and cat_row["entity_scope"] in {"personal", "llc"}:
                    filtered["entity_scope"] = cat_row["entity_scope"]
            elif "entity_scope" in filtered and "category_id" not in filtered:
                cur_row = conn.execute(
                    """
                    SELECT t.category_id, c.entity_scope AS cat_scope
                    FROM transactions t
                    LEFT JOIN categories c ON c.id = t.category_id
                    WHERE t.id = ? AND t.user_id = ?
                    """,
                    (tx_id, user_id),
                ).fetchone()
                if cur_row and cur_row["category_id"] and cur_row["cat_scope"] and cur_row["cat_scope"] != filtered["entity_scope"]:
                    filtered["category_id"] = None

            cols = ", ".join(f"{k} = ?" for k in filtered)
            conn.execute(
                f"UPDATE transactions SET {cols} WHERE id = ? AND user_id = ?",
                [*filtered.values(), tx_id, user_id],
            )
        return self.get_transaction(user_id, tx_id)

    def get_split_transaction_ids(self, user_id: str, tx_ids: list[str]) -> set[str]:
        """Return the subset of ``tx_ids`` that are split parent transactions for ``user_id``."""
        clean_ids = list(dict.fromkeys(str(tid).strip() for tid in tx_ids if str(tid).strip()))
        if not clean_ids:
            return set()
        found: set[str] = set()
        with self._conn() as conn:
            for idx in range(0, len(clean_ids), 400):
                chunk = clean_ids[idx : idx + 400]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"""
                    SELECT DISTINCT parent_tx_id
                    FROM transaction_splits
                    WHERE user_id = ? AND parent_tx_id IN ({placeholders})
                    """,
                    [user_id, *chunk],
                ).fetchall()
                found.update(str(r["parent_tx_id"]) for r in rows)
        return found

    def bulk_update_transactions(
        self,
        user_id: str,
        tx_ids: list[str],
        patch: dict[str, Any],
        *,
        mark_manual: bool = True,
        categorized_by: str | None = None,
    ) -> int:
        if not tx_ids:
            return 0
        filtered: dict[str, Any] = {}
        if "category_id" in patch:
            val = patch["category_id"]
            filtered["category_id"] = None if val in (None, "") else str(val)
        if "merchant_name" in patch and patch["merchant_name"] is not None:
            filtered["merchant_name"] = str(patch["merchant_name"]).strip()[:140]
        if "flow_kind" in patch and patch["flow_kind"] in {"expense", "tax", "transfer", "income", "refund"}:
            filtered["flow_kind"] = patch["flow_kind"]
            if patch["flow_kind"] in {"transfer", "tax", "income"}:
                filtered["category_id"] = None
        if "transfer_subtype" in patch and patch["transfer_subtype"] is not None:
            filtered["transfer_subtype"] = str(patch["transfer_subtype"]).strip()[:40]
        if "entity_scope" in patch and patch["entity_scope"] in {"personal", "llc"}:
            filtered["entity_scope"] = patch["entity_scope"]
        if "is_one_off" in patch and patch["is_one_off"] is not None:
            filtered["is_one_off"] = 1 if patch["is_one_off"] else 0
        if "triage_reviewed" in patch and patch["triage_reviewed"] is not None:
            filtered["triage_reviewed"] = 1 if patch["triage_reviewed"] else 0
        if "memo" in patch and patch["memo"] is not None:
            filtered["memo"] = str(patch["memo"]).strip()[:400]
        if categorized_by:
            filtered["categorized_by"] = categorized_by
        elif mark_manual and ("category_id" in filtered or "flow_kind" in filtered):
            filtered["categorized_by"] = "manual"
        if mark_manual:
            filtered["manual_lock"] = 1
        if not filtered:
            return 0
        filtered["updated_at"] = utc_now()
        with self._conn() as conn:
            if filtered.get("category_id") and "entity_scope" not in filtered:
                cat_row = conn.execute(
                    "SELECT entity_scope FROM categories WHERE id = ? AND user_id = ?",
                    (filtered["category_id"], user_id),
                ).fetchone()
                if cat_row and cat_row["entity_scope"] in {"personal", "llc"}:
                    filtered["entity_scope"] = cat_row["entity_scope"]
            cols = ", ".join(f"{k} = ?" for k in filtered)
            placeholders = ",".join("?" for _ in tx_ids)
            cur = conn.execute(
                f"""
                UPDATE transactions
                SET {cols}
                WHERE user_id = ?
                  AND id IN ({placeholders})
                  AND NOT EXISTS (
                      SELECT 1 FROM transaction_splits sp
                      WHERE sp.user_id = transactions.user_id AND sp.parent_tx_id = transactions.id
                  )
                """,
                [*filtered.values(), user_id, *tx_ids],
            )
            return cur.rowcount

    def delete_transaction(self, user_id: str, tx_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM transactions WHERE id = ? AND user_id = ?", (tx_id, user_id))
            if cur.rowcount > 0:
                self._prune_duplicate_reviews_in_tx(conn, user_id, [tx_id])
            return cur.rowcount > 0

    def dismiss_triage_items(
        self,
        user_id: str,
        tx_ids: list[str] | None = None,
        *,
        pair_key: str = "",
        kind: str = "",
    ) -> int:
        now = utc_now()
        clean_pair = (pair_key or "").strip()
        clean_kind = (kind or "").strip()
        clean_ids = [str(x).strip() for x in (tx_ids or []) if str(x).strip()]
        with self._conn() as conn:
            updated = 0
            if clean_ids:
                placeholders = ",".join("?" for _ in clean_ids)
                cur = conn.execute(
                    f"UPDATE transactions SET triage_reviewed = 2, updated_at = ? WHERE user_id = ? AND id IN ({placeholders})",
                    [now, user_id, *clean_ids],
                )
                updated = cur.rowcount
            elif not clean_pair:
                cur = conn.execute(
                    "UPDATE transactions SET triage_reviewed = 2, updated_at = ? WHERE user_id = ? AND is_opaque = 1 AND triage_reviewed = 0",
                    (now, user_id),
                )
                updated = cur.rowcount

            if clean_pair:
                tx_a_id = clean_ids[0] if len(clean_ids) >= 1 else ""
                tx_b_id = clean_ids[1] if len(clean_ids) >= 2 else ""
                parts = clean_pair.split(":")
                if len(parts) == 3:
                    if not clean_kind:
                        clean_kind = parts[0]
                    if not tx_a_id:
                        tx_a_id = parts[1]
                    if not tx_b_id:
                        tx_b_id = parts[2]
                if not clean_kind:
                    clean_kind = "double_charge"
                conn.execute(
                    """
                    INSERT INTO duplicate_reviews (
                        user_id, pair_key, kind, tx_a_id, tx_b_id, content_hash,
                        verdict, confidence, reason, model, reviewed_at
                    ) VALUES (?, ?, ?, ?, ?, '', 'dismissed', 'high', 'Dismissed by user', 'user', ?)
                    ON CONFLICT(user_id, pair_key) DO UPDATE SET
                        kind = excluded.kind,
                        tx_a_id = COALESCE(NULLIF(excluded.tx_a_id, ''), duplicate_reviews.tx_a_id),
                        tx_b_id = COALESCE(NULLIF(excluded.tx_b_id, ''), duplicate_reviews.tx_b_id),
                        verdict = 'dismissed',
                        confidence = 'high',
                        reason = 'Dismissed by user',
                        model = 'user',
                        reviewed_at = excluded.reviewed_at
                    """,
                    (user_id, clean_pair, clean_kind, tx_a_id, tx_b_id, now),
                )
                if updated == 0:
                    updated = 1
            return updated
