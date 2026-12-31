"""Grants, DAF contributions, checkpoints, import batches, and grant slates persistence."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from app.db.orgs import OrgsMixin
from app.db.schema import (
    VALID_ASSET_KINDS,
    VALID_CHANNELS,
    VALID_GRANT_STATUSES,
    format_ein,
    new_id,
    utc_now_iso,
)


class LedgerMixin(OrgsMixin):
    # ── Grants ───────────────────────────────────────────────────────────────

    def list_grants(
        self,
        user_id: str,
        *,
        date_from: str = "",
        date_to: str = "",
        channel: str = "all",
        org_id: str = "",
        cause_id: str = "",
        search: str = "",
    ) -> list[dict[str, Any]]:
        clauses = ["g.user_id = ?"]
        params: list[Any] = [user_id]
        if date_from:
            clauses.append("g.grant_date >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("g.grant_date <= ?")
            params.append(date_to)
        if channel and channel != "all" and channel in VALID_CHANNELS:
            clauses.append("g.channel = ?")
            params.append(channel)
        if org_id:
            clauses.append("g.org_id = ?")
            params.append(org_id)
        if cause_id == "unassigned":
            clauses.append("o.cause_bucket_id IS NULL")
        elif cause_id:
            clauses.append("o.cause_bucket_id = ?")
            params.append(cause_id)
        if search.strip():
            q = f"%{search.strip()}%"
            clauses.append("(o.name LIKE ? OR g.designation LIKE ? OR g.memo LIKE ? OR o.ein LIKE ?)")
            params.extend([q, q, q, q])

        where = " AND ".join(clauses)
        with self._conn() as conn:
            rows = conn.execute(
                f"""
                SELECT g.*, o.name AS org_name, o.ein AS org_ein, o.verdict AS org_verdict,
                       o.cause_bucket_id, cb.name AS cause_name, cb.slug AS cause_slug, cb.color AS cause_color
                FROM grants g
                JOIN organizations o ON o.id = g.org_id
                LEFT JOIN cause_buckets cb ON cb.id = o.cause_bucket_id
                WHERE {where}
                ORDER BY g.grant_date DESC, g.created_at DESC
                """,
                params,
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["is_recurring"] = bool(d.get("is_recurring"))
                d["cwa_received"] = bool(d.get("cwa_received"))
                d["org_ein_formatted"] = format_ein(d.get("org_ein"))
                out.append(d)
            return out

    def create_grant(
        self,
        user_id: str,
        *,
        org_id: str,
        grant_date: str,
        amount_usd: float,
        channel: str = "daf",
        status: str = "approved",
        paid_date: str = "",
        designation: str = "",
        is_recurring: bool = False,
        cwa_received: bool = False,
        external_ref: str = "",
        fingerprint: str = "",
        memo: str = "",
        raw_org_name: str = "",
        import_batch_id: str | None = None,
    ) -> dict[str, Any]:
        gid = new_id("grt")
        now = utc_now_iso()
        ch = channel if channel in VALID_CHANNELS else "daf"
        st = status if status in VALID_GRANT_STATUSES else "approved"
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO grants
                (id, user_id, org_id, import_batch_id, grant_date, paid_date, amount_usd,
                 channel, status, designation, is_recurring, cwa_received, external_ref, fingerprint,
                 memo, raw_org_name, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    gid,
                    user_id,
                    org_id,
                    import_batch_id,
                    grant_date[:10],
                    (paid_date or "")[:10],
                    round(abs(float(amount_usd)), 2),
                    ch,
                    st,
                    designation.strip()[:300],
                    1 if is_recurring else 0,
                    1 if cwa_received else 0,
                    external_ref.strip()[:80],
                    fingerprint.strip()[:64],
                    memo.strip()[:500],
                    raw_org_name.strip()[:200],
                    now,
                ),
            )
            row = conn.execute(
                """
                SELECT g.*, o.name AS org_name, o.ein AS org_ein, o.verdict AS org_verdict,
                       o.cause_bucket_id, cb.name AS cause_name, cb.slug AS cause_slug, cb.color AS cause_color
                FROM grants g
                JOIN organizations o ON o.id = g.org_id
                LEFT JOIN cause_buckets cb ON cb.id = o.cause_bucket_id
                WHERE g.id = ?
                """,
                (gid,),
            ).fetchone()
            out = dict(row)
            out["is_recurring"] = bool(out["is_recurring"])
            out["cwa_received"] = bool(out.get("cwa_received"))
            out["org_ein_formatted"] = format_ein(out.get("org_ein"))
            return out

    def update_grant(self, user_id: str, grant_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "org_id",
            "grant_date",
            "paid_date",
            "amount_usd",
            "channel",
            "status",
            "designation",
            "is_recurring",
            "cwa_received",
            "memo",
        }
        clean: dict[str, Any] = {}
        for k, v in updates.items():
            if k not in allowed or v is None:
                continue
            if k == "amount_usd":
                clean[k] = round(abs(float(v)), 2)
            elif k == "channel" and str(v) in VALID_CHANNELS:
                clean[k] = str(v)
            elif k == "status" and str(v) in VALID_GRANT_STATUSES:
                clean[k] = str(v)
            elif k in {"is_recurring", "cwa_received"}:
                clean[k] = 1 if v else 0
            elif k in {"grant_date", "paid_date"}:
                clean[k] = str(v)[:10]
            else:
                clean[k] = str(v).strip()
        with self._conn() as conn:
            exists = conn.execute("SELECT id FROM grants WHERE id = ? AND user_id = ?", (grant_id, user_id)).fetchone()
            if not exists:
                return None
            if clean:
                cols = ", ".join(f"{k} = ?" for k in clean)
                conn.execute(
                    f"UPDATE grants SET {cols}, is_sample = 0 WHERE id = ? AND user_id = ?",
                    list(clean.values()) + [grant_id, user_id],
                )
            row = conn.execute(
                """
                SELECT g.*, o.name AS org_name, o.ein AS org_ein, o.verdict AS org_verdict,
                       o.cause_bucket_id, cb.name AS cause_name, cb.slug AS cause_slug, cb.color AS cause_color
                FROM grants g
                JOIN organizations o ON o.id = g.org_id
                LEFT JOIN cause_buckets cb ON cb.id = o.cause_bucket_id
                WHERE g.id = ?
                """,
                (grant_id,),
            ).fetchone()
            out = dict(row)
            out["is_recurring"] = bool(out["is_recurring"])
            out["cwa_received"] = bool(out.get("cwa_received"))
            out["org_ein_formatted"] = format_ein(out.get("org_ein"))
            return out

    def delete_grant(self, user_id: str, grant_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM grants WHERE id = ? AND user_id = ?", (grant_id, user_id))
            if cur.rowcount <= 0:
                return False
            affected_slates = [
                r["slate_id"]
                for r in conn.execute(
                    """
                    SELECT DISTINCT si.slate_id
                    FROM grant_slate_items si
                    JOIN grant_slates gs ON gs.id = si.slate_id
                    WHERE gs.user_id = ? AND si.submitted_grant_id = ?
                    """,
                    (user_id, grant_id),
                ).fetchall()
            ]
            if affected_slates:
                now = utc_now_iso()
                placeholders = ", ".join("?" for _ in affected_slates)
                conn.execute(
                    f"""
                    UPDATE grant_slate_items
                    SET submitted_grant_id = ''
                    WHERE submitted_grant_id = ? AND slate_id IN ({placeholders})
                    """,
                    [grant_id, *affected_slates],
                )
                conn.execute(
                    f"""
                    UPDATE grant_slates
                    SET status = 'draft', updated_at = ?
                    WHERE user_id = ? AND status = 'executed' AND id IN ({placeholders})
                    """,
                    [now, user_id, *affected_slates],
                )
            return True

    def existing_grant_fingerprints(self, user_id: str) -> set[str]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT fingerprint FROM grants WHERE user_id = ? AND fingerprint != ''", (user_id,)
            ).fetchall()
            return {r["fingerprint"] for r in rows}

    # ── Contributions ────────────────────────────────────────────────────────

    def list_contributions(
        self,
        user_id: str,
        *,
        date_from: str = "",
        date_to: str = "",
    ) -> list[dict[str, Any]]:
        clauses = ["user_id = ?"]
        params: list[Any] = [user_id]
        if date_from:
            clauses.append("contrib_date >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("contrib_date <= ?")
            params.append(date_to)
        where = " AND ".join(clauses)
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM contributions WHERE {where} ORDER BY contrib_date DESC, created_at DESC",
                params,
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["date_estimated"] = bool(d.get("date_estimated"))
                basis = d.get("cost_basis_usd")
                fmv = float(d.get("fmv_usd") or 0.0)
                d["avoided_gain_usd"] = round(max(0.0, fmv - float(basis)), 2) if basis is not None else None
                out.append(d)
            return out

    def create_contribution(
        self,
        user_id: str,
        *,
        contrib_date: str,
        fmv_usd: float,
        asset_kind: str = "stock",
        asset_source: str = "",
        symbol: str = "",
        asset_description: str = "",
        shares: float | None = None,
        cost_basis_usd: float | None = None,
        status: str = "complete",
        external_ref: str = "",
        fingerprint: str = "",
        memo: str = "",
        raw_date: str = "",
        date_estimated: bool = False,
        import_batch_id: str | None = None,
    ) -> dict[str, Any]:
        cid = new_id("cnt")
        now = utc_now_iso()
        ak = asset_kind if asset_kind in VALID_ASSET_KINDS else "stock"
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO contributions
                (id, user_id, import_batch_id, contrib_date, raw_date, date_estimated,
                 asset_kind, asset_source, symbol, asset_description, shares, fmv_usd,
                 cost_basis_usd, status, external_ref, fingerprint, memo, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cid,
                    user_id,
                    import_batch_id,
                    contrib_date[:10],
                    (raw_date or contrib_date)[:10],
                    1 if date_estimated else 0,
                    ak,
                    asset_source.strip()[:60],
                    symbol.strip().upper()[:20],
                    asset_description.strip()[:160],
                    round(float(shares), 6) if shares is not None else None,
                    round(abs(float(fmv_usd)), 2),
                    round(max(0.0, float(cost_basis_usd)), 2) if cost_basis_usd is not None else None,
                    status.strip().lower()[:40] or "complete",
                    external_ref.strip()[:80],
                    fingerprint.strip()[:64],
                    memo.strip()[:500],
                    now,
                ),
            )
            row = dict(conn.execute("SELECT * FROM contributions WHERE id = ?", (cid,)).fetchone())
            row["date_estimated"] = bool(row["date_estimated"])
            basis = row.get("cost_basis_usd")
            row["avoided_gain_usd"] = (
                round(max(0.0, float(row["fmv_usd"]) - float(basis)), 2) if basis is not None else None
            )
            return row

    def update_contribution(
        self, user_id: str, contrib_id: str, updates: dict[str, Any]
    ) -> dict[str, Any] | None:
        allowed = {
            "contrib_date",
            "date_estimated",
            "asset_kind",
            "symbol",
            "asset_description",
            "shares",
            "fmv_usd",
            "cost_basis_usd",
            "status",
            "memo",
        }
        clean: dict[str, Any] = {}
        for k, v in updates.items():
            if k not in allowed:
                continue
            if k == "cost_basis_usd":
                clean[k] = None if v in (None, "") else round(max(0.0, float(v)), 2)
            elif k == "shares":
                clean[k] = None if v in (None, "") else round(float(v), 6)
            elif k == "fmv_usd" and v is not None:
                clean[k] = round(abs(float(v)), 2)
            elif k == "contrib_date" and v:
                clean[k] = str(v)[:10]
                clean.setdefault("date_estimated", 0)
            elif k == "date_estimated" and v is not None:
                clean[k] = 1 if v else 0
            elif k == "symbol" and v is not None:
                clean[k] = str(v).strip().upper()[:20]
            elif k == "asset_kind" and str(v) in VALID_ASSET_KINDS:
                clean[k] = str(v)
            elif v is not None:
                clean[k] = str(v).strip()

        with self._conn() as conn:
            exists = conn.execute(
                "SELECT id FROM contributions WHERE id = ? AND user_id = ?", (contrib_id, user_id)
            ).fetchone()
            if not exists:
                return None
            if clean:
                cols = ", ".join(f"{k} = ?" for k in clean)
                conn.execute(
                    f"UPDATE contributions SET {cols}, is_sample = 0 WHERE id = ? AND user_id = ?",
                    list(clean.values()) + [contrib_id, user_id],
                )
            row = dict(conn.execute("SELECT * FROM contributions WHERE id = ?", (contrib_id,)).fetchone())
            row["date_estimated"] = bool(row["date_estimated"])
            basis = row.get("cost_basis_usd")
            row["avoided_gain_usd"] = (
                round(max(0.0, float(row["fmv_usd"]) - float(basis)), 2) if basis is not None else None
            )
            return row

    def delete_contribution(self, user_id: str, contrib_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM contributions WHERE id = ? AND user_id = ?", (contrib_id, user_id)
            )
            return cur.rowcount > 0

    def contribution_import_rows(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    """SELECT c.id, c.fingerprint, c.paired_fingerprint, c.contrib_date, c.date_estimated,
                              c.symbol, c.shares, c.fmv_usd, c.cost_basis_usd, b.detected_format
                       FROM contributions c JOIN import_batches b ON b.id = c.import_batch_id
                       WHERE c.user_id = ? AND c.is_sample = 0 ORDER BY c.rowid""",
                    (user_id,),
                )
            ]

    def pair_contribution(self, user_id: str, row: dict[str, Any]) -> None:
        with self._conn() as conn:
            conn.execute(
                """UPDATE contributions SET contrib_date = ?, date_estimated = 0, paired_fingerprint = ?,
                          fmv_usd = ?, cost_basis_usd = ?
                   WHERE user_id = ? AND id = ?""",
                (
                    row["contrib_date"],
                    row["paired_fingerprint"],
                    row["fmv_usd"],
                    row.get("cost_basis_usd"),
                    user_id,
                    row["id"],
                ),
            )

    # ── DAF Checkpoints ──────────────────────────────────────────────────────

    def list_daf_checkpoints(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM daf_checkpoints WHERE user_id = ? ORDER BY as_of_date DESC, created_at DESC",
                (user_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["holdings"] = json.loads(d.get("holdings_json") or "[]")
                except json.JSONDecodeError:
                    d["holdings"] = []
                out.append(d)
            return out

    def upsert_daf_checkpoint(
        self,
        user_id: str,
        *,
        as_of_date: str,
        balance_usd: float,
        source: str = "manual",
        holdings: list[dict[str, Any]] | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        now = utc_now_iso()
        as_of = as_of_date[:10]
        src = source if source in {"manual", "csv"} else "manual"
        h_json = json.dumps(holdings or [])
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT id FROM daf_checkpoints WHERE user_id = ? AND as_of_date = ? AND source = ?",
                (user_id, as_of, src),
            ).fetchone()
            if existing:
                cid = existing["id"]
                conn.execute(
                    "UPDATE daf_checkpoints SET is_sample = 0, balance_usd = ?, holdings_json = ?, notes = ? WHERE id = ?",
                    (round(max(0.0, float(balance_usd)), 2), h_json, notes.strip()[:500], cid),
                )
            else:
                cid = new_id("chk")
                conn.execute(
                    """
                    INSERT INTO daf_checkpoints (id, user_id, as_of_date, balance_usd, source, holdings_json, notes, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cid,
                        user_id,
                        as_of,
                        round(max(0.0, float(balance_usd)), 2),
                        src,
                        h_json,
                        notes.strip()[:500],
                        now,
                    ),
                )
            row = dict(conn.execute("SELECT * FROM daf_checkpoints WHERE id = ?", (cid,)).fetchone())
            row["holdings"] = json.loads(row.get("holdings_json") or "[]")
            return row

    def delete_daf_checkpoint(self, user_id: str, checkpoint_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM daf_checkpoints WHERE id = ? AND user_id = ?", (checkpoint_id, user_id)
            )
            return cur.rowcount > 0

    # ── Import Batches ───────────────────────────────────────────────────────

    def record_import_batch(
        self,
        user_id: str,
        *,
        filename: str,
        detected_format: str,
        rows_total: int,
        rows_inserted: int,
        rows_duplicate: int,
        rows_skipped: int,
        summary: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        bid = new_id("imp")
        now = utc_now_iso()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO import_batches
                (id, user_id, filename, detected_format, rows_total, rows_inserted, rows_duplicate, rows_skipped, summary_json, imported_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bid,
                    user_id,
                    filename[:180],
                    detected_format[:60],
                    int(rows_total),
                    int(rows_inserted),
                    int(rows_duplicate),
                    int(rows_skipped),
                    json.dumps(summary or {}),
                    now,
                ),
            )
            row = dict(conn.execute("SELECT * FROM import_batches WHERE id = ?", (bid,)).fetchone())
            row["summary"] = json.loads(row.get("summary_json") or "{}")
            return row

    def update_import_batch_counts(
        self,
        batch_id: str,
        *,
        rows_inserted: int,
        rows_duplicate: int,
        summary: dict[str, Any],
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE import_batches SET rows_inserted = ?, rows_duplicate = ?, summary_json = ? WHERE id = ?",
                (int(rows_inserted), int(rows_duplicate), json.dumps(summary), batch_id),
            )

    def list_import_batches(self, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM import_batches WHERE user_id = ? ORDER BY imported_at DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["summary"] = json.loads(d.get("summary_json") or "{}")
                except json.JSONDecodeError:
                    d["summary"] = {}
                out.append(d)
            return out

    # ── Grant Slates ─────────────────────────────────────────────────────────

    def list_slates(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            slates = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM grant_slates WHERE user_id = ? ORDER BY updated_at DESC",
                    (user_id,),
                ).fetchall()
            ]
            for s in slates:
                items = [
                    {**dict(i), "org_ein_formatted": format_ein(i["org_ein"])}
                    for i in conn.execute(
                        """
                        SELECT si.*, o.name AS org_name, o.ein AS org_ein, o.verdict AS org_verdict,
                               o.cause_bucket_id, cb.name AS cause_name, cb.color AS cause_color
                        FROM grant_slate_items si
                        JOIN organizations o ON o.id = si.org_id
                        LEFT JOIN cause_buckets cb ON cb.id = o.cause_bucket_id
                        WHERE si.slate_id = ?
                        ORDER BY si.sort_order ASC, si.amount_usd DESC
                        """,
                        (s["id"],),
                    ).fetchall()
                ]
                s["items"] = items
                s["total_planned_usd"] = round(sum(float(i["amount_usd"] or 0.0) for i in items), 2)
                s["recorded_count"] = sum(1 for i in items if i.get("submitted_grant_id"))
                s["total_items_count"] = len(items)
            return slates

    def create_or_replace_slate(
        self,
        user_id: str,
        *,
        title: str,
        target_budget_usd: float = 0.0,
        notes: str = "",
        items: list[dict[str, Any]] | None = None,
        slate_id: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._conn() as conn:
            existing_by_id: dict[str, dict[str, Any]] = {}
            recorded_by_org: dict[str, list[dict[str, Any]]] = {}
            if slate_id:
                row = conn.execute(
                    "SELECT id FROM grant_slates WHERE id = ? AND user_id = ?", (slate_id, user_id)
                ).fetchone()
                if not row:
                    raise ValueError("Grant slate not found.")
                sid = slate_id
                conn.execute(
                    "UPDATE grant_slates SET is_sample = 0, title = ?, target_budget_usd = ?, notes = ?, updated_at = ? WHERE id = ?",
                    (title.strip()[:140], max(0.0, float(target_budget_usd)), notes.strip()[:1000], now, sid),
                )
                if items is not None:
                    prev_rows = [
                        dict(r)
                        for r in conn.execute(
                            "SELECT id, org_id, submitted_grant_id FROM grant_slate_items WHERE slate_id = ? ORDER BY sort_order ASC",
                            (sid,),
                        ).fetchall()
                    ]
                    for pr in prev_rows:
                        existing_by_id[str(pr["id"])] = pr
                        if pr.get("submitted_grant_id"):
                            recorded_by_org.setdefault(str(pr["org_id"]), []).append(pr)
                    conn.execute("DELETE FROM grant_slate_items WHERE slate_id = ?", (sid,))
            else:
                sid = new_id("slt")
                conn.execute(
                    """
                    INSERT INTO grant_slates (id, user_id, title, target_budget_usd, status, notes, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 'draft', ?, ?, ?)
                    """,
                    (
                        sid,
                        user_id,
                        title.strip()[:140],
                        max(0.0, float(target_budget_usd)),
                        notes.strip()[:1000],
                        now,
                        now,
                    ),
                )
            used_ids: set[str] = set()
            inserted_count = 0
            recorded_count = 0
            for idx, it in enumerate(items or []):
                oid = str(it.get("org_id") or "").strip()
                amt = float(it.get("amount_usd") or 0.0)
                if not oid or amt <= 0:
                    continue
                req_item_id = str(it.get("item_id") or it.get("id") or "").strip()
                matched_prev: dict[str, Any] | None = None
                if req_item_id and req_item_id in existing_by_id and req_item_id not in used_ids:
                    cand = existing_by_id[req_item_id]
                    if cand["org_id"] == oid or not cand.get("submitted_grant_id"):
                        matched_prev = cand
                elif not req_item_id and oid in recorded_by_org:
                    for cand in recorded_by_org[oid]:
                        if cand["id"] not in used_ids:
                            matched_prev = cand
                            break
                item_pk = str(matched_prev["id"]) if matched_prev is not None else new_id("sli")
                submitted_gid = str(matched_prev.get("submitted_grant_id") or "") if matched_prev is not None else ""
                used_ids.add(item_pk)
                inserted_count += 1
                if submitted_gid:
                    recorded_count += 1
                conn.execute(
                    """
                    INSERT INTO grant_slate_items (id, slate_id, org_id, amount_usd, designation, rationale, submitted_grant_id, sort_order)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item_pk,
                        sid,
                        oid,
                        round(amt, 2),
                        str(it.get("designation") or "").strip()[:240],
                        str(it.get("rationale") or "").strip()[:600],
                        submitted_gid,
                        idx,
                    ),
                )
            if slate_id and items is not None:
                next_status = "executed" if inserted_count > 0 and recorded_count == inserted_count else "draft"
                conn.execute("UPDATE grant_slates SET status = ?, updated_at = ? WHERE id = ?", (next_status, now, sid))
        return next(s for s in self.list_slates(user_id) if s["id"] == sid)

    def delete_slate(self, user_id: str, slate_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM grant_slates WHERE id = ? AND user_id = ?", (slate_id, user_id))
            return cur.rowcount > 0

    def execute_slate(
        self,
        user_id: str,
        slate_id: str,
        *,
        grant_date: str = "",
        channel: str = "daf",
        item_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        gdate = (grant_date or date.today().isoformat())[:10]
        now = utc_now_iso()
        created_grants: list[dict[str, Any]] = []
        with self._conn() as conn:
            slate = conn.execute(
                "SELECT * FROM grant_slates WHERE id = ? AND user_id = ?", (slate_id, user_id)
            ).fetchone()
            if not slate:
                raise ValueError("Grant slate not found.")
            rows = conn.execute(
                "SELECT * FROM grant_slate_items WHERE slate_id = ? ORDER BY sort_order ASC",
                (slate_id,),
            ).fetchall()
            selected = set(item_ids) if item_ids is not None else None
            eff_channel = channel if channel in VALID_CHANNELS else "daf"
            for it in rows:
                if it["submitted_grant_id"]:
                    continue
                if selected is not None and it["id"] not in selected:
                    continue
                gid = new_id("grt")
                conn.execute(
                    """
                    INSERT INTO grants
                    (id, user_id, org_id, grant_date, amount_usd, channel, status, designation, memo, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 'approved', ?, ?, ?)
                    """,
                    (
                        gid,
                        user_id,
                        it["org_id"],
                        gdate,
                        round(float(it["amount_usd"]), 2),
                        eff_channel,
                        it["designation"] or "",
                        f"Executed from grant slate: {slate['title']}"[:500],
                        now,
                    ),
                )
                conn.execute(
                    "UPDATE grant_slate_items SET submitted_grant_id = ? WHERE id = ?",
                    (gid, it["id"]),
                )
                created_grants.append(
                    {
                        "id": gid,
                        "item_id": it["id"],
                        "org_id": it["org_id"],
                        "amount_usd": float(it["amount_usd"]),
                        "channel": eff_channel,
                        "grant_date": gdate,
                    }
                )
            total_items = len(rows)
            remaining = int(
                conn.execute(
                    "SELECT COUNT(*) FROM grant_slate_items WHERE slate_id = ? AND submitted_grant_id = ''",
                    (slate_id,),
                ).fetchone()[0]
            )
            next_status = "executed" if total_items > 0 and remaining == 0 else "draft"
            if next_status == "executed":
                conn.execute(
                    "UPDATE grant_slates SET status = 'executed', updated_at = ? WHERE id = ?",
                    (now, slate_id),
                )
            elif created_grants:
                conn.execute(
                    "UPDATE grant_slates SET updated_at = ? WHERE id = ?",
                    (now, slate_id),
                )
        return {
            "created_grants": created_grants,
            "slate_id": slate_id,
            "remaining_count": remaining,
            "status": next_status,
        }
