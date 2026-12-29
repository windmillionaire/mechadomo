"""Organizations, IRS Form 990 filings, effectiveness audits, and uploaded org documents."""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from typing import Any

from app.db.schema import (
    VALID_ORG_STATUSES,
    VALID_VERDICTS,
    format_ein,
    new_id,
    normalize_ein,
    normalize_org_key,
    utc_now_iso,
)
from app.db.users import UsersAndCausesMixin


class OrgsMixin(UsersAndCausesMixin):
    def _hydrate_org(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        org = dict(row)
        try:
            org["propublica_meta"] = json.loads(org.get("propublica_json") or "{}")
        except json.JSONDecodeError:
            org["propublica_meta"] = {}
        org["ein_formatted"] = format_ein(org.get("ein"))
        filings = [
            dict(f)
            for f in conn.execute(
                "SELECT * FROM org_990_filings WHERE org_id = ? ORDER BY tax_year DESC, tax_prd DESC LIMIT 6",
                (org["id"],),
            ).fetchall()
        ]
        for f in filings:
            f.pop("raw_json", None)
        org["filings_990"] = filings
        org["latest_990"] = filings[0] if filings else None

        audits = [
            dict(a)
            for a in conn.execute(
                "SELECT * FROM org_audits WHERE org_id = ? ORDER BY reviewed_at DESC, created_at DESC LIMIT 10",
                (org["id"],),
            ).fetchall()
        ]
        for a in audits:
            try:
                a["external_ratings"] = json.loads(a.get("external_ratings_json") or "{}")
            except json.JSONDecodeError:
                a["external_ratings"] = {}
        org["audits"] = audits
        org["latest_audit"] = audits[0] if audits else None

        docs = [
            {
                "id": d["id"],
                "filename": d["filename"],
                "mime_type": d["mime_type"],
                "doc_kind": d["doc_kind"],
                "uploaded_at": d["uploaded_at"],
                "text_length": len(d["extracted_text"] or ""),
            }
            for d in conn.execute(
                "SELECT id, filename, mime_type, doc_kind, uploaded_at, extracted_text "
                "FROM org_documents WHERE org_id = ? ORDER BY uploaded_at DESC",
                (org["id"],),
            ).fetchall()
        ]
        org["documents"] = docs
        return org

    def list_orgs(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT o.*, cb.name AS cause_name, cb.slug AS cause_slug, cb.color AS cause_color
                FROM organizations o
                LEFT JOIN cause_buckets cb ON cb.id = o.cause_bucket_id
                WHERE o.user_id = ?
                ORDER BY o.name COLLATE NOCASE ASC
                """,
                (user_id,),
            ).fetchall()
            return [self._hydrate_org(conn, r) for r in rows]

    def get_org(self, user_id: str, org_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT o.*, cb.name AS cause_name, cb.slug AS cause_slug, cb.color AS cause_color
                FROM organizations o
                LEFT JOIN cause_buckets cb ON cb.id = o.cause_bucket_id
                WHERE o.id = ? AND o.user_id = ?
                """,
                (org_id, user_id),
            ).fetchone()
            return self._hydrate_org(conn, row) if row else None

    def find_or_create_org(
        self,
        user_id: str,
        *,
        name: str,
        ein: str = "",
        cause_bucket_id: str | None = None,
        status: str = "active",
        verdict: str = "unreviewed",
        city: str = "",
        state: str = "",
        website: str = "",
        summary_notes: str = "",
    ) -> tuple[dict[str, Any], bool]:
        clean_name = " ".join(str(name or "").split())[:160]
        if not clean_name:
            raise ValueError("Organization name is required.")
        norm_ein = normalize_ein(ein)
        ckey = normalize_org_key(clean_name)
        st = status if status in VALID_ORG_STATUSES else "active"
        vd = verdict if verdict in VALID_VERDICTS else "unreviewed"
        now = utc_now_iso()

        with self._conn() as conn:
            row = None
            if norm_ein:
                row = conn.execute(
                    "SELECT * FROM organizations WHERE user_id = ? AND ein = ?",
                    (user_id, norm_ein),
                ).fetchone()
            if row is None:
                row = conn.execute(
                    "SELECT * FROM organizations WHERE user_id = ? AND canonical_key = ?",
                    (user_id, ckey),
                ).fetchone()
            if row is not None:
                # Optionally backfill missing EIN or cause if provided
                updates: dict[str, Any] = {}
                if norm_ein and not row["ein"]:
                    updates["ein"] = norm_ein
                if cause_bucket_id and not row["cause_bucket_id"]:
                    updates["cause_bucket_id"] = cause_bucket_id
                if updates:
                    updates["updated_at"] = now
                    cols = ", ".join(f"{k} = ?" for k in updates)
                    conn.execute(
                        f"UPDATE organizations SET {cols} WHERE id = ?",
                        list(updates.values()) + [row["id"]],
                    )
                full = conn.execute(
                    """
                    SELECT o.*, cb.name AS cause_name, cb.slug AS cause_slug, cb.color AS cause_color
                    FROM organizations o
                    LEFT JOIN cause_buckets cb ON cb.id = o.cause_bucket_id
                    WHERE o.id = ?
                    """,
                    (row["id"],),
                ).fetchone()
                return self._hydrate_org(conn, full), False

            oid = new_id("org")
            conn.execute(
                """
                INSERT INTO organizations
                (id, user_id, name, canonical_key, ein, cause_bucket_id, status, verdict,
                 city, state, website, summary_notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    oid,
                    user_id,
                    clean_name,
                    ckey,
                    norm_ein,
                    cause_bucket_id,
                    st,
                    vd,
                    city.strip()[:80],
                    state.strip()[:16],
                    website.strip()[:240],
                    summary_notes.strip()[:2000],
                    now,
                    now,
                ),
            )
            full = conn.execute(
                """
                SELECT o.*, cb.name AS cause_name, cb.slug AS cause_slug, cb.color AS cause_color
                FROM organizations o
                LEFT JOIN cause_buckets cb ON cb.id = o.cause_bucket_id
                WHERE o.id = ?
                """,
                (oid,),
            ).fetchone()
            return self._hydrate_org(conn, full), True

    def update_org(self, user_id: str, org_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {
            "name",
            "ein",
            "cause_bucket_id",
            "status",
            "verdict",
            "city",
            "state",
            "ntee_code",
            "website",
            "summary_notes",
            "last_reviewed_at",
        }
        clean: dict[str, Any] = {}
        for k, v in updates.items():
            if k not in allowed:
                continue
            if k == "ein":
                clean[k] = normalize_ein(v)
            elif k == "status":
                if str(v) in VALID_ORG_STATUSES:
                    clean[k] = str(v)
            elif k == "verdict":
                if str(v) in VALID_VERDICTS:
                    clean[k] = str(v)
            elif k == "cause_bucket_id":
                clean[k] = v or None
            elif k == "name" and v is not None:
                nm = " ".join(str(v).split())[:160]
                if nm:
                    clean["name"] = nm
            elif v is not None:
                clean[k] = str(v).strip()

        with self._conn() as conn:
            existing = conn.execute(
                "SELECT * FROM organizations WHERE id = ? AND user_id = ?", (org_id, user_id)
            ).fetchone()
            if not existing:
                return None
            if clean:
                clean["updated_at"] = utc_now_iso()
                cols = ", ".join(f"{k} = ?" for k in clean)
                conn.execute(
                    f"UPDATE organizations SET {cols}, is_sample = 0 WHERE id = ? AND user_id = ?",
                    list(clean.values()) + [org_id, user_id],
                )
        return self.get_org(user_id, org_id)

    def delete_org(self, user_id: str, org_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute("DELETE FROM organizations WHERE id = ? AND user_id = ?", (org_id, user_id))
            return cur.rowcount > 0

    def save_org_propublica(
        self,
        user_id: str,
        org_id: str,
        *,
        ein: str,
        org_meta: dict[str, Any],
        filings: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        norm_ein = normalize_ein(ein)
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM organizations WHERE id = ? AND user_id = ?", (org_id, user_id)
            ).fetchone()
            if not row:
                return None
            conn.execute(
                """
                UPDATE organizations
                SET ein = COALESCE(NULLIF(?, ''), ein),
                    city = COALESCE(NULLIF(?, ''), city),
                    state = COALESCE(NULLIF(?, ''), state),
                    ntee_code = COALESCE(NULLIF(?, ''), ntee_code),
                    propublica_synced_at = ?,
                    propublica_json = ?,
                    updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    norm_ein,
                    str(org_meta.get("city") or "").strip()[:80],
                    str(org_meta.get("state") or "").strip()[:16],
                    str(org_meta.get("ntee_code") or "").strip()[:20],
                    now,
                    json.dumps(org_meta),
                    now,
                    org_id,
                    user_id,
                ),
            )
            for f in filings:
                conn.execute(
                    """
                    INSERT INTO org_990_filings
                    (id, org_id, tax_year, tax_prd, form_type, total_revenue_usd, total_expenses_usd,
                     program_expenses_usd, admin_expenses_usd, fundraising_expenses_usd,
                     officer_comp_usd, total_assets_end_usd, total_liabilities_end_usd,
                     net_assets_end_usd, months_reserves, pdf_url, raw_json, synced_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(org_id, tax_year, tax_prd) DO UPDATE SET
                        form_type = excluded.form_type,
                        total_revenue_usd = excluded.total_revenue_usd,
                        total_expenses_usd = excluded.total_expenses_usd,
                        program_expenses_usd = excluded.program_expenses_usd,
                        admin_expenses_usd = excluded.admin_expenses_usd,
                        fundraising_expenses_usd = excluded.fundraising_expenses_usd,
                        officer_comp_usd = excluded.officer_comp_usd,
                        total_assets_end_usd = excluded.total_assets_end_usd,
                        total_liabilities_end_usd = excluded.total_liabilities_end_usd,
                        net_assets_end_usd = excluded.net_assets_end_usd,
                        months_reserves = excluded.months_reserves,
                        pdf_url = excluded.pdf_url,
                        raw_json = excluded.raw_json,
                        synced_at = excluded.synced_at
                    """,
                    (
                        new_id("f990"),
                        org_id,
                        int(f["tax_year"]),
                        str(f.get("tax_prd") or ""),
                        str(f.get("form_type") or "990"),
                        f.get("total_revenue_usd"),
                        f.get("total_expenses_usd"),
                        f.get("program_expenses_usd"),
                        f.get("admin_expenses_usd"),
                        f.get("fundraising_expenses_usd"),
                        f.get("officer_comp_usd"),
                        f.get("total_assets_end_usd"),
                        f.get("total_liabilities_end_usd"),
                        f.get("net_assets_end_usd"),
                        f.get("months_reserves"),
                        str(f.get("pdf_url") or ""),
                        json.dumps(f.get("raw") or {}),
                        now,
                    ),
                )
        return self.get_org(user_id, org_id)

    def add_org_audit(
        self,
        user_id: str,
        org_id: str,
        *,
        verdict: str,
        reviewed_at: str = "",
        score_evidence: int | None = None,
        score_cost_effectiveness: int | None = None,
        score_room_for_funding: int | None = None,
        score_transparency: int | None = None,
        score_alignment: int | None = None,
        external_ratings: dict[str, Any] | None = None,
        rationale_md: str = "",
        created_by: str = "user",
    ) -> dict[str, Any] | None:
        vd = verdict if verdict in VALID_VERDICTS else "keep"
        rev_date = (reviewed_at or date.today().isoformat())[:10]
        now = utc_now_iso()

        def _clamp(v: int | None) -> int | None:
            if v is None or v == "":
                return None
            return max(1, min(5, int(v)))

        with self._conn() as conn:
            exists = conn.execute(
                "SELECT id FROM organizations WHERE id = ? AND user_id = ?", (org_id, user_id)
            ).fetchone()
            if not exists:
                return None
            aid = new_id("aud")
            conn.execute(
                """
                INSERT INTO org_audits
                (id, org_id, user_id, reviewed_at, verdict,
                 score_evidence, score_cost_effectiveness, score_room_for_funding,
                 score_transparency, score_alignment, external_ratings_json,
                 rationale_md, created_by, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    aid,
                    org_id,
                    user_id,
                    rev_date,
                    vd,
                    _clamp(score_evidence),
                    _clamp(score_cost_effectiveness),
                    _clamp(score_room_for_funding),
                    _clamp(score_transparency),
                    _clamp(score_alignment),
                    json.dumps(external_ratings or {}),
                    rationale_md.strip()[:8000],
                    created_by if created_by in {"user", "advisor"} else "user",
                    now,
                ),
            )
            conn.execute(
                """
                UPDATE organizations
                SET verdict = ?, last_reviewed_at = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (vd, rev_date, now, org_id, user_id),
            )
        return self.get_org(user_id, org_id)

    def delete_org_audit(self, user_id: str, audit_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM org_audits WHERE id = ? AND user_id = ?", (audit_id, user_id)
            )
            return cur.rowcount > 0

    def restore_org_snapshot(
        self, user_id: str, org_id: str, snapshot: dict[str, Any]
    ) -> dict[str, Any] | None:
        with self._conn() as conn:
            existing = conn.execute(
                "SELECT id FROM organizations WHERE id = ? AND user_id = ?", (org_id, user_id)
            ).fetchone()
            if not existing:
                return None
            cb_id = snapshot.get("cause_bucket_id") or None
            if cb_id is not None:
                found_cb = conn.execute(
                    "SELECT id FROM cause_buckets WHERE id = ? AND user_id = ?", (cb_id, user_id)
                ).fetchone()
                if not found_cb:
                    cb_id = None
            conn.execute(
                """
                UPDATE organizations
                SET name = ?, ein = ?, cause_bucket_id = ?, status = ?, verdict = ?,
                    city = ?, state = ?, website = ?, summary_notes = ?,
                    last_reviewed_at = ?, updated_at = ?
                WHERE id = ? AND user_id = ?
                """,
                (
                    str(snapshot.get("name") or "")[:160],
                    normalize_ein(snapshot.get("ein")),
                    cb_id,
                    str(snapshot.get("status") or "active")
                    if str(snapshot.get("status") or "active") in VALID_ORG_STATUSES
                    else "active",
                    str(snapshot.get("verdict") or "unreviewed")
                    if str(snapshot.get("verdict") or "unreviewed") in VALID_VERDICTS
                    else "unreviewed",
                    str(snapshot.get("city") or "")[:80],
                    str(snapshot.get("state") or "")[:16],
                    str(snapshot.get("website") or "")[:240],
                    str(snapshot.get("summary_notes") or "")[:2000],
                    str(snapshot.get("last_reviewed_at") or ""),
                    utc_now_iso(),
                    org_id,
                    user_id,
                ),
            )
        return self.get_org(user_id, org_id)

    def add_org_document(
        self,
        user_id: str,
        org_id: str,
        *,
        filename: str,
        stored_path: str,
        mime_type: str,
        extracted_text: str,
        doc_kind: str = "impact_report",
    ) -> dict[str, Any]:
        did = new_id("doc")
        now = utc_now_iso()
        kind = doc_kind if doc_kind in {"impact_report", "form_990", "other"} else "impact_report"
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO org_documents
                (id, org_id, user_id, filename, stored_path, mime_type, extracted_text, doc_kind, uploaded_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    did,
                    org_id,
                    user_id,
                    filename[:180],
                    stored_path,
                    mime_type[:80],
                    extracted_text[:120000],
                    kind,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM org_documents WHERE id = ?", (did,)).fetchone()
            return dict(row)

    def list_org_documents_for_user(self, user_id: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT d.*, o.name AS org_name
                FROM org_documents d
                JOIN organizations o ON o.id = d.org_id
                WHERE d.user_id = ?
                ORDER BY d.uploaded_at DESC
                """,
                (user_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_org_document(
        self,
        user_id: str,
        doc_id: str,
        *,
        org_id: str | None = None,
    ) -> dict[str, Any] | None:
        with self._conn() as conn:
            if org_id is not None:
                row = conn.execute(
                    "SELECT * FROM org_documents WHERE id = ? AND user_id = ? AND org_id = ?",
                    (doc_id, user_id, org_id),
                ).fetchone()
                if not row:
                    return None
                conn.execute(
                    "DELETE FROM org_documents WHERE id = ? AND user_id = ? AND org_id = ?",
                    (doc_id, user_id, org_id),
                )
                return dict(row)
            row = conn.execute(
                "SELECT * FROM org_documents WHERE id = ? AND user_id = ?", (doc_id, user_id)
            ).fetchone()
            if not row:
                return None
            conn.execute("DELETE FROM org_documents WHERE id = ? AND user_id = ?", (doc_id, user_id))
            return dict(row)
