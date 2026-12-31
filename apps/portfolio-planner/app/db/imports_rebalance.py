"""Staged imports, rebalance execution checklists, and What-If scenarios."""

from __future__ import annotations

import json
from typing import Any

from app.db.base import BasePortfolioDB
from app.db.schema import new_id, utc_now


class ImportsRebalanceMixin(BasePortfolioDB):
    # ── Staged Imports ────────────────────────────────────────────────────────

    def create_staged_import(
        self,
        user_id: str,
        *,
        filename: str,
        source_type: str,
        raw_file_path: str,
        scrubbed_preview: str = "",
        pii_redactions: dict[str, int] | None = None,
        status: str = "ready",
        error_message: str = "",
        parsed_payload: dict[str, Any] | None = None,
        delete_raw_on_commit: bool = True,
    ) -> dict[str, Any]:
        now = utc_now()
        imp_id = new_id("imp")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO staged_imports (
                    id, user_id, filename, source_type, raw_file_path, scrubbed_preview,
                    pii_redactions_json, status, error_message, parsed_payload_json,
                    delete_raw_on_commit, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    imp_id,
                    user_id,
                    filename,
                    source_type,
                    raw_file_path,
                    scrubbed_preview,
                    json.dumps(pii_redactions or {}),
                    status,
                    error_message,
                    json.dumps(parsed_payload or {}),
                    1 if delete_raw_on_commit else 0,
                    now,
                    now,
                ),
            )
        imp = self.get_staged_import(user_id, imp_id)
        if imp is None:
            raise RuntimeError(f"Newly created staged import {imp_id} could not be loaded.")
        return imp

    def update_staged_import(self, user_id: str, import_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        now = utc_now()
        updates: dict[str, Any] = {"updated_at": now}
        if "status" in patch:
            updates["status"] = patch["status"]
        if "error_message" in patch:
            updates["error_message"] = patch["error_message"]
        if "scrubbed_preview" in patch:
            updates["scrubbed_preview"] = patch["scrubbed_preview"]
        if "pii_redactions" in patch:
            updates["pii_redactions_json"] = json.dumps(patch["pii_redactions"])
        if "parsed_payload" in patch:
            updates["parsed_payload_json"] = json.dumps(patch["parsed_payload"])
        if "delete_raw_on_commit" in patch:
            updates["delete_raw_on_commit"] = 1 if patch["delete_raw_on_commit"] else 0
        if "raw_file_path" in patch:
            updates["raw_file_path"] = patch["raw_file_path"]
        with self._conn() as conn:
            cols = ", ".join(f"{k} = ?" for k in updates)
            # A slow extraction response must never reopen a committed or discarded import.
            changed = conn.execute(
                f"UPDATE staged_imports SET {cols} WHERE id = ? AND user_id = ? "
                "AND status NOT IN ('committed', 'discarded')",
                [*updates.values(), import_id, user_id],
            )
            if not changed.rowcount:
                return None
        return self.get_staged_import(user_id, import_id)

    def get_staged_import(self, user_id: str, import_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM staged_imports WHERE id = ? AND user_id = ?", (import_id, user_id)
            ).fetchone()
            return self._hydrate_staged_import(dict(row)) if row else None

    def list_staged_imports(self, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM staged_imports WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
            return [self._hydrate_staged_import(dict(r)) for r in rows]

    @staticmethod
    def _hydrate_staged_import(d: dict[str, Any]) -> dict[str, Any]:
        d["pii_redactions"] = json.loads(d.pop("pii_redactions_json") or "{}")
        d["parsed_payload"] = json.loads(d.pop("parsed_payload_json") or "{}")
        d["delete_raw_on_commit"] = bool(d["delete_raw_on_commit"])
        d["has_raw_file"] = bool(d.get("raw_file_path"))
        return d

    # ── Rebalance Plans & Execution Checklists ────────────────────────────────

    def create_rebalance_plan(
        self,
        user_id: str,
        *,
        title: str,
        mode: str,
        new_cash_usd: float,
        daf_gift_usd: float = 0.0,
        cash_withdraw_usd: float = 0.0,
        min_trade_usd: float,
        pricing_mode: str,
        summary: dict[str, Any],
        actions: list[dict[str, Any]],
    ) -> dict[str, Any]:
        now = utc_now()
        plan_id = new_id("rbl")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO rebalance_plans (
                    id, user_id, title, mode, new_cash_usd, daf_gift_usd, cash_withdraw_usd,
                    min_trade_usd, pricing_mode, status, summary_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)
                """,
                (
                    plan_id,
                    user_id,
                    title,
                    mode,
                    round(float(new_cash_usd), 2),
                    round(float(daf_gift_usd), 2),
                    round(float(cash_withdraw_usd), 2),
                    round(float(min_trade_usd), 2),
                    pricing_mode,
                    json.dumps(summary),
                    now,
                    now,
                ),
            )
            for idx, act in enumerate(actions):
                conn.execute(
                    """
                    INSERT INTO rebalance_actions (
                        id, plan_id, user_id, account_id, account_name, institution,
                        tax_bucket, action, ticker, target_ticker, bucket_id, bucket_name,
                        amount_usd, est_shares, est_price_usd, rationale, tax_note,
                        est_tax_usd, wash_sale_warning, is_completed, executed_amount_usd,
                        notes, sort_order, completed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, ?, '')
                    """,
                    (
                        new_id("act"),
                        plan_id,
                        user_id,
                        act.get("account_id") or None,
                        str(act.get("account_name") or ""),
                        str(act.get("institution") or ""),
                        str(act.get("tax_bucket") or "taxable"),
                        str(act.get("action") or "buy"),
                        str(act.get("ticker") or "").upper(),
                        str(act.get("target_ticker") or "").upper(),
                        str(act.get("bucket_id") or ""),
                        str(act.get("bucket_name") or ""),
                        round(float(act.get("amount_usd") or 0.0), 2),
                        None if act.get("est_shares") is None else round(float(act["est_shares"]), 4),
                        None if act.get("est_price_usd") is None else round(float(act["est_price_usd"]), 4),
                        str(act.get("rationale") or ""),
                        str(act.get("tax_note") or ""),
                        round(float(act.get("est_tax_usd") or 0.0), 2),
                        1 if act.get("wash_sale_warning") else 0,
                        str(act.get("notes") or ""),
                        idx,
                    ),
                )
        plan = self.get_rebalance_plan(user_id, plan_id)
        if plan is None:
            raise RuntimeError(f"Newly created rebalance plan {plan_id} could not be loaded.")
        return plan

    def get_rebalance_plan(self, user_id: str, plan_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM rebalance_plans WHERE id = ? AND user_id = ?", (plan_id, user_id)
            ).fetchone()
            if not row:
                return None
            plan = dict(row)
            plan["summary"] = json.loads(plan.pop("summary_json") or "{}")
            a_rows = conn.execute(
                "SELECT * FROM rebalance_actions WHERE plan_id = ? AND user_id = ? ORDER BY institution ASC, account_name ASC, sort_order ASC",
                (plan_id, user_id),
            ).fetchall()
            actions = []
            for a in a_rows:
                ad = dict(a)
                ad["wash_sale_warning"] = bool(ad["wash_sale_warning"])
                ad["is_completed"] = bool(ad["is_completed"])
                actions.append(ad)
            plan["actions"] = actions
            return plan

    def list_rebalance_plans(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id FROM rebalance_plans WHERE user_id = ? ORDER BY created_at DESC LIMIT 20",
                (user_id,),
            ).fetchall()
        plans: list[dict[str, Any]] = []
        for r in rows:
            p = self.get_rebalance_plan(user_id, r["id"])
            if p:
                plans.append(p)
        return plans

    def add_action_to_plan(self, user_id: str, plan_id: str, act: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        with self._conn() as conn:
            plan = conn.execute(
                "SELECT id FROM rebalance_plans WHERE id = ? AND user_id = ?", (plan_id, user_id)
            ).fetchone()
            if not plan:
                raise ValueError("Rebalance plan not found")
            max_ord = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) AS m FROM rebalance_actions WHERE plan_id = ?",
                (plan_id,),
            ).fetchone()["m"]
            aid = new_id("act")
            conn.execute(
                """
                INSERT INTO rebalance_actions (
                    id, plan_id, user_id, account_id, account_name, institution,
                    tax_bucket, action, ticker, target_ticker, bucket_id, bucket_name,
                    amount_usd, est_shares, est_price_usd, rationale, tax_note,
                    est_tax_usd, wash_sale_warning, is_completed, executed_amount_usd,
                    notes, sort_order, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, ?, '')
                """,
                (
                    aid,
                    plan_id,
                    user_id,
                    act.get("account_id") or None,
                    str(act.get("account_name") or ""),
                    str(act.get("institution") or ""),
                    str(act.get("tax_bucket") or "taxable"),
                    str(act.get("action") or "buy"),
                    str(act.get("ticker") or "").upper(),
                    str(act.get("target_ticker") or "").upper(),
                    str(act.get("bucket_id") or ""),
                    str(act.get("bucket_name") or ""),
                    round(float(act.get("amount_usd") or 0.0), 2),
                    None if act.get("est_shares") is None else round(float(act["est_shares"]), 4),
                    None if act.get("est_price_usd") is None else round(float(act["est_price_usd"]), 4),
                    str(act.get("rationale") or ""),
                    str(act.get("tax_note") or ""),
                    round(float(act.get("est_tax_usd") or 0.0), 2),
                    1 if act.get("wash_sale_warning") else 0,
                    str(act.get("notes") or ""),
                    max_ord + 1,
                ),
            )
            conn.execute("UPDATE rebalance_plans SET updated_at = ? WHERE id = ?", (now, plan_id))
            row = dict(conn.execute("SELECT * FROM rebalance_actions WHERE id = ?", (aid,)).fetchone())
            row["wash_sale_warning"] = bool(row["wash_sale_warning"])
            row["is_completed"] = bool(row["is_completed"])
            return row

    def update_rebalance_action(
        self, user_id: str, action_id: str, patch: dict[str, Any]
    ) -> dict[str, Any] | None:
        now = utc_now()
        updates: dict[str, Any] = {}
        if "is_completed" in patch:
            done = bool(patch["is_completed"])
            updates["is_completed"] = 1 if done else 0
            updates["completed_at"] = now if done else ""
        if "executed_amount_usd" in patch:
            val = patch["executed_amount_usd"]
            updates["executed_amount_usd"] = None if val in (None, "") else round(float(val), 2)
        if "amount_usd" in patch and patch["amount_usd"] is not None:
            updates["amount_usd"] = round(float(patch["amount_usd"]), 2)
        if "est_shares" in patch:
            val = patch["est_shares"]
            updates["est_shares"] = None if val in (None, "") else round(float(val), 4)
        if "est_price_usd" in patch:
            val = patch["est_price_usd"]
            updates["est_price_usd"] = None if val in (None, "") else round(float(val), 4)
        if "action" in patch and patch["action"]:
            updates["action"] = str(patch["action"]).strip().lower()
        if "notes" in patch:
            updates["notes"] = str(patch["notes"] or "")
        if "rationale" in patch:
            updates["rationale"] = str(patch["rationale"] or "")
        if "tax_note" in patch:
            updates["tax_note"] = str(patch["tax_note"] or "")
        if "est_tax_usd" in patch and patch["est_tax_usd"] is not None:
            updates["est_tax_usd"] = round(max(0.0, float(patch["est_tax_usd"])), 2)
        if "wash_sale_warning" in patch and patch["wash_sale_warning"] is not None:
            updates["wash_sale_warning"] = 1 if patch["wash_sale_warning"] else 0
        if "bucket_name" in patch:
            updates["bucket_name"] = str(patch["bucket_name"] or "")
        if "ticker" in patch and patch["ticker"]:
            updates["ticker"] = str(patch["ticker"] or "").strip().upper()
        if "account_id" in patch:
            updates["account_id"] = patch["account_id"] or None
        if "account_name" in patch:
            updates["account_name"] = str(patch["account_name"] or "")
        if "institution" in patch:
            updates["institution"] = str(patch["institution"] or "")
        if "tax_bucket" in patch and patch["tax_bucket"]:
            updates["tax_bucket"] = str(patch["tax_bucket"])
        if not updates:
            return None
        with self.transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM rebalance_actions WHERE id = ? AND user_id = ?", (action_id, user_id)
            ).fetchone()
            if not existing:
                return None
            if existing["interim_snapshot_id"] and updates.keys() - {"notes"}:
                raise ValueError("This trade has already been applied to a snapshot.")
            cols = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(
                f"UPDATE rebalance_actions SET {cols} WHERE id = ? AND user_id = ?",
                [*updates.values(), action_id, user_id],
            )
            # Update parent plan status if all items complete
            plan_id = existing["plan_id"]
            counts = conn.execute(
                "SELECT COUNT(*) AS total, COALESCE(SUM(is_completed), 0) AS done FROM rebalance_actions WHERE plan_id = ?",
                (plan_id,),
            ).fetchone()
            new_status = "completed" if counts["total"] > 0 and counts["done"] == counts["total"] else "active"
            conn.execute(
                "UPDATE rebalance_plans SET status = ?, updated_at = ? WHERE id = ?",
                (new_status, now, plan_id),
            )
            row = dict(conn.execute("SELECT * FROM rebalance_actions WHERE id = ?", (action_id,)).fetchone())
            row["wash_sale_warning"] = bool(row["wash_sale_warning"])
            row["is_completed"] = bool(row["is_completed"])
            return row

    def get_rebalance_action(self, user_id: str, action_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM rebalance_actions WHERE id = ? AND user_id = ?",
                (action_id, user_id),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["wash_sale_warning"] = bool(d["wash_sale_warning"])
            d["is_completed"] = bool(d["is_completed"])
            return d

    def restore_rebalance_actions(
        self, user_id: str, actions: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Re-insert removed rebalance action snapshots with original IDs for Undo."""
        now = utc_now()
        restored: list[dict[str, Any]] = []
        touched_plans: set[str] = set()
        with self._conn() as conn:
            for act in actions:
                plan_id = str(act.get("plan_id") or "").strip()
                if not plan_id:
                    continue
                plan = conn.execute(
                    "SELECT id FROM rebalance_plans WHERE id = ? AND user_id = ?",
                    (plan_id, user_id),
                ).fetchone()
                if not plan:
                    continue
                aid = str(act.get("id") or new_id("act")).strip()
                conn.execute(
                    """
                    INSERT OR REPLACE INTO rebalance_actions (
                        id, plan_id, user_id, account_id, account_name, institution,
                        tax_bucket, action, ticker, target_ticker, bucket_id, bucket_name,
                        amount_usd, est_shares, est_price_usd, rationale, tax_note,
                        est_tax_usd, wash_sale_warning, is_completed, executed_amount_usd,
                        notes, sort_order, completed_at, interim_snapshot_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        aid,
                        plan_id,
                        user_id,
                        act.get("account_id") or None,
                        str(act.get("account_name") or ""),
                        str(act.get("institution") or ""),
                        str(act.get("tax_bucket") or "taxable"),
                        str(act.get("action") or "buy"),
                        str(act.get("ticker") or "").upper(),
                        str(act.get("target_ticker") or "").upper(),
                        str(act.get("bucket_id") or ""),
                        str(act.get("bucket_name") or ""),
                        round(float(act.get("amount_usd") or 0.0), 2),
                        None if act.get("est_shares") is None else round(float(act["est_shares"]), 4),
                        None if act.get("est_price_usd") is None else round(float(act["est_price_usd"]), 4),
                        str(act.get("rationale") or ""),
                        str(act.get("tax_note") or ""),
                        round(float(act.get("est_tax_usd") or 0.0), 2),
                        1 if act.get("wash_sale_warning") else 0,
                        1 if act.get("is_completed") else 0,
                        None
                        if act.get("executed_amount_usd") in (None, "")
                        else round(float(act["executed_amount_usd"]), 2),
                        str(act.get("notes") or ""),
                        int(act.get("sort_order") or 0),
                        str(act.get("completed_at") or ""),
                        str(act.get("interim_snapshot_id") or ""),
                    ),
                )
                touched_plans.add(plan_id)
                row = dict(conn.execute("SELECT * FROM rebalance_actions WHERE id = ?", (aid,)).fetchone())
                row["wash_sale_warning"] = bool(row["wash_sale_warning"])
                row["is_completed"] = bool(row["is_completed"])
                restored.append(row)
            for pid in touched_plans:
                counts = conn.execute(
                    "SELECT COUNT(*) AS total, COALESCE(SUM(is_completed), 0) AS done FROM rebalance_actions WHERE plan_id = ?",
                    (pid,),
                ).fetchone()
                new_status = "completed" if counts["total"] > 0 and counts["done"] == counts["total"] else "active"
                conn.execute(
                    "UPDATE rebalance_plans SET status = ?, updated_at = ? WHERE id = ?",
                    (new_status, now, pid),
                )
        return restored

    def delete_rebalance_action(self, user_id: str, action_id: str) -> bool:
        now = utc_now()
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT plan_id FROM rebalance_actions WHERE id = ? AND user_id = ?",
                (action_id, user_id),
            ).fetchone()
            if not existing:
                return False
            plan_id = existing["plan_id"]
            cur = conn.execute(
                "DELETE FROM rebalance_actions WHERE id = ? AND user_id = ?",
                (action_id, user_id),
            )
            if cur.rowcount <= 0:
                return False
            counts = conn.execute(
                "SELECT COUNT(*) AS total, COALESCE(SUM(is_completed), 0) AS done FROM rebalance_actions WHERE plan_id = ?",
                (plan_id,),
            ).fetchone()
            new_status = "completed" if counts["total"] > 0 and counts["done"] == counts["total"] else "active"
            conn.execute(
                "UPDATE rebalance_plans SET status = ?, updated_at = ? WHERE id = ?",
                (new_status, now, plan_id),
            )
            return True

    def mark_actions_applied(self, user_id: str, plan_id: str, action_ids: list[str], snapshot_id: str) -> None:
        now = utc_now()
        with self._conn() as conn:
            conn.executemany(
                "UPDATE rebalance_actions SET interim_snapshot_id = ? WHERE user_id = ? AND plan_id = ? AND id = ?",
                [(snapshot_id, user_id, plan_id, action_id) for action_id in action_ids],
            )
            conn.execute(
                "UPDATE rebalance_plans SET interim_applied_at = ?, updated_at = ? WHERE id = ? AND user_id = ?",
                (now, now, plan_id, user_id),
            )

    def delete_rebalance_plan(self, user_id: str, plan_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM rebalance_plans WHERE id = ? AND user_id = ?", (plan_id, user_id))
            return cur.rowcount > 0

    # ── What-If Scenarios ─────────────────────────────────────────────────────

    def list_whatif_scenarios(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM whatif_scenarios WHERE user_id = ? ORDER BY updated_at DESC LIMIT 25",
                (user_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["last_result"] = json.loads(d.pop("last_result_json") or "{}")
                out.append(d)
            return out

    def save_whatif_scenario(self, user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        sid = str(payload.get("id") or "").strip()
        with self._conn() as conn:
            if sid:
                existing = conn.execute(
                    "SELECT id FROM whatif_scenarios WHERE id = ? AND user_id = ?", (sid, user_id)
                ).fetchone()
                if existing:
                    conn.execute(
                        """
                        UPDATE whatif_scenarios
                        SET name = ?, ticker = ?, funding_source = ?, target_account_id = ?,
                            trim_holding_id = ?, sizing_mode = ?, sizing_value = ?,
                            notes = ?, last_result_json = ?, updated_at = ?
                        WHERE id = ? AND user_id = ?
                        """,
                        (
                            str(payload.get("name") or f"{payload.get('ticker', '')} Flyer").strip(),
                            str(payload.get("ticker") or "").strip().upper(),
                            str(payload.get("funding_source") or "new_cash"),
                            str(payload.get("target_account_id") or ""),
                            str(payload.get("trim_holding_id") or ""),
                            str(payload.get("sizing_mode") or "pct_portfolio"),
                            float(payload.get("sizing_value") or 1.5),
                            str(payload.get("notes") or "").strip(),
                            json.dumps(payload.get("last_result") or {}),
                            now,
                            sid,
                            user_id,
                        ),
                    )
                    row = dict(conn.execute("SELECT * FROM whatif_scenarios WHERE id = ?", (sid,)).fetchone())
                    row["last_result"] = json.loads(row.pop("last_result_json") or "{}")
                    return row
            sid = new_id("wif")
            conn.execute(
                """
                INSERT INTO whatif_scenarios (
                    id, user_id, name, ticker, funding_source, target_account_id,
                    trim_holding_id, sizing_mode, sizing_value, notes, last_result_json,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sid,
                    user_id,
                    str(payload.get("name") or f"{payload.get('ticker', '')} Flyer").strip(),
                    str(payload.get("ticker") or "").strip().upper(),
                    str(payload.get("funding_source") or "new_cash"),
                    str(payload.get("target_account_id") or ""),
                    str(payload.get("trim_holding_id") or ""),
                    str(payload.get("sizing_mode") or "pct_portfolio"),
                    float(payload.get("sizing_value") or 1.5),
                    str(payload.get("notes") or "").strip(),
                    json.dumps(payload.get("last_result") or {}),
                    now,
                    now,
                ),
            )
            row = dict(conn.execute("SELECT * FROM whatif_scenarios WHERE id = ?", (sid,)).fetchone())
            row["last_result"] = json.loads(row.pop("last_result_json") or "{}")
            return row

    def update_whatif_scenario(
        self, user_id: str, scenario_id: str, patch: dict[str, Any]
    ) -> dict[str, Any] | None:
        updates: dict[str, Any] = {}
        if "name" in patch and patch["name"] is not None:
            clean_name = str(patch["name"]).strip()
            if clean_name:
                updates["name"] = clean_name
        if "notes" in patch and patch["notes"] is not None:
            updates["notes"] = str(patch["notes"]).strip()
        if not updates:
            return self.get_whatif_scenario(user_id, scenario_id)
        updates["updated_at"] = utc_now()
        with self._conn() as conn:
            cols = ", ".join(f"{k} = ?" for k in updates)
            cur = conn.execute(
                f"UPDATE whatif_scenarios SET {cols} WHERE id = ? AND user_id = ?",
                [*updates.values(), scenario_id, user_id],
            )
            if cur.rowcount <= 0:
                return None
            row = conn.execute(
                "SELECT * FROM whatif_scenarios WHERE id = ? AND user_id = ?",
                (scenario_id, user_id),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["last_result"] = json.loads(d.pop("last_result_json") or "{}")
            return d

    def get_whatif_scenario(self, user_id: str, scenario_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM whatif_scenarios WHERE id = ? AND user_id = ?",
                (scenario_id, user_id),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["last_result"] = json.loads(d.pop("last_result_json") or "{}")
            return d

    def delete_whatif_scenario(self, user_id: str, scenario_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM whatif_scenarios WHERE id = ? AND user_id = ?", (scenario_id, user_id)
            )
            return cur.rowcount > 0
