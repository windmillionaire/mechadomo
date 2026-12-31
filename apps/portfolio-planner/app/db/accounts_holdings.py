"""Accounts, snapshots, holdings, and security look-through classifications."""

from __future__ import annotations

import json
from typing import Any

from app.db.base import BasePortfolioDB
from app.db.schema import new_id, normalize_symbol_key, utc_now


class AccountsHoldingsMixin(BasePortfolioDB):
    # ── Accounts, Snapshots & Holdings ────────────────────────────────────────

    def list_accounts(self, user_id: str, include_archived: bool = False) -> list[dict[str, Any]]:
        with self._conn() as conn:
            sql = "SELECT * FROM accounts WHERE user_id = ?"
            params: list[Any] = [user_id]
            if not include_archived:
                sql += " AND archived = 0"
            sql += " ORDER BY institution ASC, name ASC"
            return [self._hydrate_account(dict(r)) for r in conn.execute(sql, params).fetchall()]

    def get_account(self, user_id: str, account_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM accounts WHERE id = ? AND user_id = ?", (account_id, user_id)
            ).fetchone()
            return self._hydrate_account(dict(row)) if row else None

    @staticmethod
    def _hydrate_account(d: dict[str, Any]) -> dict[str, Any]:
        d["archived"] = bool(d.get("archived"))
        d["is_auto_rebalancing"] = bool(d.get("is_auto_rebalancing"))
        return d

    def create_account(
        self,
        user_id: str,
        *,
        name: str,
        institution: str = "",
        account_mask: str = "",
        account_type: str = "taxable_brokerage",
        tax_bucket: str = "taxable",
        is_auto_rebalancing: bool = False,
        is_sample: bool = False,
        notes: str = "",
    ) -> dict[str, Any]:
        now = utc_now()
        acc_id = new_id("acc")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO accounts (
                    id, user_id, name, institution, account_mask, account_type,
                    tax_bucket, is_auto_rebalancing, is_sample, notes, archived, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    acc_id,
                    user_id,
                    name.strip(),
                    institution.strip(),
                    account_mask.strip(),
                    account_type,
                    tax_bucket,
                    1 if is_auto_rebalancing else 0,
                    int(is_sample),
                    notes.strip(),
                    now,
                    now,
                ),
            )
            return self._hydrate_account(dict(conn.execute("SELECT * FROM accounts WHERE id = ?", (acc_id,)).fetchone()))

    def update_account(self, user_id: str, account_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"name", "institution", "account_mask", "account_type", "tax_bucket", "is_auto_rebalancing", "notes", "archived"}
        filtered = {k: v for k, v in patch.items() if k in allowed}
        if not filtered:
            return self.get_account(user_id, account_id)
        if "is_auto_rebalancing" in filtered:
            filtered["is_auto_rebalancing"] = 1 if filtered["is_auto_rebalancing"] else 0
        if "archived" in filtered:
            filtered["archived"] = 1 if filtered["archived"] else 0
        if "notes" in filtered:
            filtered["notes"] = str(filtered["notes"] or "").strip()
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
            cur = conn.execute("DELETE FROM accounts WHERE id = ? AND user_id = ?", (account_id, user_id))
            return cur.rowcount > 0

    def clear_user_portfolio_data(self, user_id: str, *, only_sample: bool = False) -> dict[str, int]:
        with self._conn() as conn:
            if only_sample:
                # Demo snapshots never have uploads. A later real snapshot must keep its account.
                conn.execute("DELETE FROM account_snapshots WHERE user_id = ? AND is_sample = 1", (user_id,))
                deleted_accounts = conn.execute(
                    """DELETE FROM accounts WHERE user_id = ? AND is_sample = 1
                       AND NOT EXISTS (SELECT 1 FROM account_snapshots WHERE account_id = accounts.id)""",
                    (user_id,),
                ).rowcount
                conn.execute(
                    """UPDATE accounts SET is_sample = 0, notes = CASE WHEN notes = '[sample]' THEN '' ELSE notes END
                       WHERE user_id = ? AND is_sample = 1""",
                    (user_id,),
                )
                return {"accounts": deleted_accounts, "plans": 0, "whatifs": 0, "imports": 0}
            deleted_accounts = conn.execute("DELETE FROM accounts WHERE user_id = ?", (user_id,)).rowcount
            deleted_plans = conn.execute(
                "DELETE FROM rebalance_plans WHERE user_id = ?", (user_id,)
            ).rowcount
            deleted_whatifs = conn.execute(
                "DELETE FROM whatif_scenarios WHERE user_id = ?", (user_id,)
            ).rowcount
            deleted_imports = conn.execute(
                "DELETE FROM staged_imports WHERE user_id = ?", (user_id,)
            ).rowcount
            return {
                "accounts": deleted_accounts,
                "plans": deleted_plans,
                "whatifs": deleted_whatifs,
                "imports": deleted_imports,
            }

    def create_snapshot(
        self,
        user_id: str,
        *,
        account_id: str,
        as_of_date: str,
        holdings: list[dict[str, Any]],
        source_type: str = "manual",
        source_filename: str = "",
        raw_file_path: str = "",
        reported_total_usd: float | None = None,
        is_sample: bool = False,
        notes: str = "",
    ) -> dict[str, Any]:
        now = utc_now()
        snap_id = new_id("snp")
        computed_total = round(sum(float(h.get("market_value_usd") or 0.0) for h in holdings), 2)
        reconciled = 1
        if reported_total_usd is not None:
            reconciled = 1 if abs(computed_total - float(reported_total_usd)) <= max(1.0, abs(float(reported_total_usd)) * 0.002) else 0

        with self._conn() as conn:
            acc = conn.execute(
                "SELECT id FROM accounts WHERE id = ? AND user_id = ?", (account_id, user_id)
            ).fetchone()
            if not acc:
                raise ValueError("Account not found")

            # Carry forward user's rebalance_policy / daf_priority from the account's previous latest snapshot
            prev_snap = conn.execute(
                """
                SELECT id FROM account_snapshots
                WHERE user_id = ? AND account_id = ?
                ORDER BY as_of_date DESC, created_at DESC, rowid DESC LIMIT 1
                """,
                (user_id, account_id),
            ).fetchone()
            prev_flags: dict[str, tuple[str, int]] = {}
            if prev_snap:
                for ph in conn.execute(
                    "SELECT ticker, name, rebalance_policy, daf_priority FROM holdings WHERE snapshot_id = ?",
                    (prev_snap["id"],),
                ).fetchall():
                    pkey = normalize_symbol_key(ph["ticker"], ph["name"])
                    prev_flags[pkey] = (str(ph["rebalance_policy"] or "normal"), int(ph["daf_priority"] or 0))

            conn.execute(
                """
                INSERT INTO account_snapshots (
                    id, user_id, account_id, as_of_date, source_type, source_filename,
                    raw_file_path, reported_total_usd, computed_total_usd, reconciled, is_sample, notes, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snap_id,
                    user_id,
                    account_id,
                    as_of_date,
                    source_type,
                    source_filename,
                    raw_file_path,
                    reported_total_usd,
                    computed_total,
                    reconciled,
                    int(is_sample),
                    notes,
                    now,
                ),
            )
            for h in holdings:
                sym = str(h.get("ticker") or "").strip().upper()
                h_name = str(h.get("name") or sym or "Holding").strip()
                h_key = normalize_symbol_key(sym, h_name)
                carried_pol, carried_daf = prev_flags.get(h_key, ("normal", 0))
                raw_pol = h.get("rebalance_policy")
                rebal_pol = str(raw_pol).strip() if raw_pol in {"normal", "attrition_only"} else carried_pol
                daf_prio = (
                    (1 if h["daf_priority"] else 0)
                    if "daf_priority" in h and h["daf_priority"] is not None
                    else carried_daf
                )
                conn.execute(
                    """
                    INSERT INTO holdings (
                        id, user_id, snapshot_id, account_id, ticker, name,
                        shares, price_usd, market_value_usd, cost_basis_usd,
                        has_short_term_lots, is_cash, rebalance_policy, daf_priority, notes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id("hld"),
                        user_id,
                        snap_id,
                        account_id,
                        sym,
                        h_name,
                        None if h.get("shares") in (None, "") else float(h["shares"]),
                        None if h.get("price_usd") in (None, "") else float(h["price_usd"]),
                        round(float(h.get("market_value_usd") or 0.0), 2),
                        None if h.get("cost_basis_usd") in (None, "") else round(float(h["cost_basis_usd"]), 2),
                        1 if h.get("has_short_term_lots") else 0,
                        1 if h.get("is_cash") else 0,
                        rebal_pol,
                        daf_prio,
                        str(h.get("notes") or "").strip(),
                    ),
                )
        snap = self.get_snapshot(user_id, snap_id)
        if snap is None:
            raise RuntimeError(f"Newly created snapshot {snap_id} could not be loaded.")
        return snap

    def get_snapshot(self, user_id: str, snapshot_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM account_snapshots WHERE id = ? AND user_id = ?",
                (snapshot_id, user_id),
            ).fetchone()
            if not row:
                return None
            snap = dict(row)
            snap["reconciled"] = bool(snap["reconciled"])
            h_rows = conn.execute(
                "SELECT * FROM holdings WHERE snapshot_id = ? AND user_id = ? ORDER BY market_value_usd DESC",
                (snapshot_id, user_id),
            ).fetchall()
            snap["holdings"] = [self._hydrate_holding(dict(r)) for r in h_rows]
            return snap

    def list_snapshots(self, user_id: str, account_id: str | None = None) -> list[dict[str, Any]]:
        with self._conn() as conn:
            sql = """
                SELECT s.*, a.name AS account_name, a.institution, a.tax_bucket,
                       COALESCE((
                           SELECT SUM(h.market_value_usd)
                           FROM holdings h
                           WHERE h.snapshot_id = s.id AND h.rebalance_policy = 'attrition_only'
                       ), 0.0) AS legacy_total_usd
                FROM account_snapshots s
                JOIN accounts a ON a.id = s.account_id
                WHERE s.user_id = ?
            """
            params: list[Any] = [user_id]
            if account_id:
                sql += " AND s.account_id = ?"
                params.append(account_id)
            sql += " ORDER BY s.as_of_date DESC, s.created_at DESC, s.rowid DESC"
            out = []
            for r in conn.execute(sql, params).fetchall():
                d = dict(r)
                d["reconciled"] = bool(d["reconciled"])
                d["has_raw_file"] = bool(d.get("raw_file_path"))
                d["legacy_total_usd"] = round(float(d.get("legacy_total_usd") or 0.0), 2)
                out.append(d)
            return out

    def get_latest_snapshots_per_account(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            accounts = conn.execute(
                "SELECT * FROM accounts WHERE user_id = ? AND archived = 0 ORDER BY institution ASC, name ASC",
                (user_id,),
            ).fetchall()
            result: list[dict[str, Any]] = []
            for acc in accounts:
                snap = conn.execute(
                    """
                    SELECT * FROM account_snapshots
                    WHERE user_id = ? AND account_id = ?
                    ORDER BY as_of_date DESC, created_at DESC, rowid DESC
                    LIMIT 1
                    """,
                    (user_id, acc["id"]),
                ).fetchone()
                if not snap:
                    result.append({"account": self._hydrate_account(dict(acc)), "snapshot": None, "holdings": []})
                    continue
                h_rows = conn.execute(
                    "SELECT * FROM holdings WHERE snapshot_id = ? AND user_id = ? ORDER BY market_value_usd DESC",
                    (snap["id"], user_id),
                ).fetchall()
                snap_d = dict(snap)
                snap_d["reconciled"] = bool(snap_d["reconciled"])
                snap_d["has_raw_file"] = bool(snap_d.get("raw_file_path"))
                result.append(
                    {
                        "account": self._hydrate_account(dict(acc)),
                        "snapshot": snap_d,
                        "holdings": [self._hydrate_holding(dict(h)) for h in h_rows],
                    }
                )
            return result

    def delete_snapshot(self, user_id: str, snapshot_id: str) -> str | None:
        """Delete a snapshot and return its raw_file_path (if any) for disk cleanup."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT raw_file_path FROM account_snapshots WHERE id = ? AND user_id = ?",
                (snapshot_id, user_id),
            ).fetchone()
            if not row:
                return None
            raw_path = row["raw_file_path"] or ""
            conn.execute("DELETE FROM account_snapshots WHERE id = ? AND user_id = ?", (snapshot_id, user_id))
            return raw_path

    def clear_snapshot_raw_file(self, user_id: str, snapshot_id: str) -> str | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT raw_file_path FROM account_snapshots WHERE id = ? AND user_id = ?",
                (snapshot_id, user_id),
            ).fetchone()
            if not row:
                return None
            raw_path = row["raw_file_path"] or ""
            conn.execute(
                "UPDATE account_snapshots SET raw_file_path = '' WHERE id = ? AND user_id = ?",
                (snapshot_id, user_id),
            )
            return raw_path

    @staticmethod
    def _recompute_snapshot_totals(conn: Any, snap_id: str) -> None:
        total = float(
            conn.execute(
                "SELECT COALESCE(SUM(market_value_usd), 0.0) AS tot FROM holdings WHERE snapshot_id = ?",
                (snap_id,),
            ).fetchone()["tot"]
        )
        computed = round(total, 2)
        snap_row = conn.execute(
            "SELECT reported_total_usd FROM account_snapshots WHERE id = ?",
            (snap_id,),
        ).fetchone()
        reported = snap_row["reported_total_usd"] if snap_row else None
        reconciled = 1
        if reported is not None:
            rep_f = float(reported)
            reconciled = 1 if abs(computed - rep_f) <= max(1.0, abs(rep_f) * 0.002) else 0
        conn.execute(
            "UPDATE account_snapshots SET computed_total_usd = ?, reconciled = ? WHERE id = ?",
            (computed, reconciled, snap_id),
        )

    def update_holding(self, user_id: str, holding_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "ticker",
            "name",
            "shares",
            "price_usd",
            "market_value_usd",
            "cost_basis_usd",
            "has_short_term_lots",
            "is_cash",
            "rebalance_policy",
            "daf_priority",
            "notes",
        }
        filtered = {k: v for k, v in patch.items() if k in allowed}
        if not filtered:
            return None
        if "ticker" in filtered:
            filtered["ticker"] = str(filtered["ticker"] or "").strip().upper()
        if "notes" in filtered:
            filtered["notes"] = str(filtered["notes"] or "").strip()
        if "has_short_term_lots" in filtered:
            filtered["has_short_term_lots"] = 1 if filtered["has_short_term_lots"] else 0
        if "is_cash" in filtered:
            filtered["is_cash"] = 1 if filtered["is_cash"] else 0
        if "daf_priority" in filtered:
            filtered["daf_priority"] = 1 if filtered["daf_priority"] else 0
        if "rebalance_policy" in filtered:
            pol = str(filtered["rebalance_policy"] or "normal").strip()
            filtered["rebalance_policy"] = pol if pol in {"normal", "attrition_only"} else "normal"
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT * FROM holdings WHERE id = ? AND user_id = ?", (holding_id, user_id)
            ).fetchone()
            if not existing:
                return None
            cols = ", ".join(f"{k} = ?" for k in filtered)
            conn.execute(
                f"UPDATE holdings SET {cols} WHERE id = ? AND user_id = ?",
                [*filtered.values(), holding_id, user_id],
            )
            # Recompute snapshot total and reconciliation status
            self._recompute_snapshot_totals(conn, existing["snapshot_id"])
            updated = conn.execute("SELECT * FROM holdings WHERE id = ?", (holding_id,)).fetchone()
            return self._hydrate_holding(dict(updated))

    def delete_holding(self, user_id: str, holding_id: str) -> bool:
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT snapshot_id FROM holdings WHERE id = ? AND user_id = ?", (holding_id, user_id)
            ).fetchone()
            if not existing:
                return False
            conn.execute("DELETE FROM holdings WHERE id = ? AND user_id = ?", (holding_id, user_id))
            self._recompute_snapshot_totals(conn, existing["snapshot_id"])
            return True

    def add_holding_to_snapshot(
        self, user_id: str, snapshot_id: str, holding: dict[str, Any]
    ) -> dict[str, Any]:
        with self._conn() as conn:
            snap = conn.execute(
                "SELECT * FROM account_snapshots WHERE id = ? AND user_id = ?", (snapshot_id, user_id)
            ).fetchone()
            if not snap:
                raise ValueError("Snapshot not found")
            hid = new_id("hld")
            conn.execute(
                """
                INSERT INTO holdings (
                    id, user_id, snapshot_id, account_id, ticker, name,
                    shares, price_usd, market_value_usd, cost_basis_usd,
                    has_short_term_lots, is_cash, rebalance_policy, daf_priority, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    hid,
                    user_id,
                    snapshot_id,
                    snap["account_id"],
                    str(holding.get("ticker") or "").strip().upper(),
                    str(holding.get("name") or holding.get("ticker") or "Holding").strip(),
                    None if holding.get("shares") in (None, "") else float(holding["shares"]),
                    None if holding.get("price_usd") in (None, "") else float(holding["price_usd"]),
                    round(float(holding.get("market_value_usd") or 0.0), 2),
                    None if holding.get("cost_basis_usd") in (None, "") else round(float(holding["cost_basis_usd"]), 2),
                    1 if holding.get("has_short_term_lots") else 0,
                    1 if holding.get("is_cash") else 0,
                    "attrition_only" if holding.get("rebalance_policy") == "attrition_only" else "normal",
                    1 if holding.get("daf_priority") else 0,
                    str(holding.get("notes") or "").strip(),
                ),
            )
            self._recompute_snapshot_totals(conn, snapshot_id)
            return self._hydrate_holding(dict(conn.execute("SELECT * FROM holdings WHERE id = ?", (hid,)).fetchone()))

    @staticmethod
    def _hydrate_holding(d: dict[str, Any]) -> dict[str, Any]:
        d["has_short_term_lots"] = bool(d.get("has_short_term_lots"))
        d["is_cash"] = bool(d.get("is_cash"))
        d["rebalance_policy"] = str(d.get("rebalance_policy") or "normal")
        d["daf_priority"] = bool(d.get("daf_priority"))
        d["symbol_key"] = normalize_symbol_key(d.get("ticker"), d.get("name", ""))
        return d

    # ── Security Classifications (Look-Through Splits) ────────────────────────

    def list_classifications(self, user_id: str) -> dict[str, dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM security_classifications WHERE user_id = ? ORDER BY symbol_key ASC",
                (user_id,),
            ).fetchall()
            out: dict[str, dict[str, Any]] = {}
            for r in rows:
                d = dict(r)
                try:
                    d["splits"] = json.loads(d.pop("splits_json") or "[]")
                except json.JSONDecodeError:
                    d["splits"] = []
                out[d["symbol_key"]] = d
            return out

    def upsert_classification(
        self,
        user_id: str,
        *,
        symbol_key: str,
        display_name: str = "",
        asset_kind: str = "etf",
        splits: list[dict[str, Any]],
        expense_ratio_pct: float | None = None,
        sector: str = "",
        source: str = "user",
    ) -> dict[str, Any]:
        now = utc_now()
        key = symbol_key.strip().upper()
        norm_splits = [
            {"bucket_id": str(s["bucket_id"]), "weight_pct": round(float(s["weight_pct"]), 2)}
            for s in splits
            if s.get("bucket_id") and float(s.get("weight_pct") or 0.0) > 0
        ]
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT id FROM security_classifications WHERE user_id = ? AND symbol_key = ?",
                (user_id, key),
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE security_classifications
                    SET display_name = ?, asset_kind = ?, splits_json = ?,
                        expense_ratio_pct = ?, sector = ?, source = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        display_name or key,
                        asset_kind,
                        json.dumps(norm_splits),
                        expense_ratio_pct,
                        sector,
                        source,
                        now,
                        existing["id"],
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO security_classifications (
                        id, user_id, symbol_key, display_name, asset_kind,
                        splits_json, expense_ratio_pct, sector, source, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_id("cls"),
                        user_id,
                        key,
                        display_name or key,
                        asset_kind,
                        json.dumps(norm_splits),
                        expense_ratio_pct,
                        sector,
                        source,
                        now,
                    ),
                )
            row = conn.execute(
                "SELECT * FROM security_classifications WHERE user_id = ? AND symbol_key = ?",
                (user_id, key),
            ).fetchone()
            d = dict(row)
            d["splits"] = json.loads(d.pop("splits_json") or "[]")
            return d

    def delete_classification(self, user_id: str, symbol_key: str) -> bool:
        key = symbol_key.strip().upper()
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM security_classifications WHERE user_id = ? AND symbol_key = ?",
                (user_id, key),
            )
            return cur.rowcount > 0
