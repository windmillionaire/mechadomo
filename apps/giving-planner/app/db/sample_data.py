"""Synthetic sample data seeding, cleanup, full reset, and full export helpers."""

from __future__ import annotations

import json
import shutil
import sqlite3
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from app.db.advisor import AdvisorMixin
from app.db.schema import _SAMPLE_SETTINGS, _SAMPLE_TABLES, new_id, utc_now_iso
from toolbox_core.sample_workspace import SampleScenario, SampleWorkspaceProvider

if TYPE_CHECKING:
    from fastapi import Request

    from app.config import Settings
    from app.db import Database


class SampleDataMixin(AdvisorMixin):
    def has_user_data(self, user_id: str) -> bool:
        with self._conn() as conn:
            for tbl in (
                "grant_slates",
                "grants",
                "contributions",
                "daf_checkpoints",
                "import_batches",
                "org_documents",
                "org_audits",
                "organizations",
            ):
                row = conn.execute(f"SELECT 1 FROM {tbl} WHERE user_id = ? LIMIT 1", (user_id,)).fetchone()
                if row is not None:
                    return True
        return False

    def _mark_legacy_samples(self, conn: sqlite3.Connection, user_id: str) -> None:
        # Old workspaces have only a global sample flag. Match the original demo records
        # individually and leave unrecognized data alone, even in a flagged workspace.
        if not self.get_user_settings(user_id)["is_sample_data"]:
            return
        checkpoint = conn.execute(
            """SELECT id FROM daf_checkpoints WHERE user_id = ? AND source = 'csv'
               AND notes = 'Sample Schwab DAF Positions snapshot' AND balance_usd = 24850""",
            (user_id,),
        ).fetchone()
        if not checkpoint:
            return
        conn.execute("UPDATE daf_checkpoints SET is_sample = 1 WHERE id = ?", (checkpoint["id"],))
        conn.execute(
            """UPDATE contributions SET is_sample = 1 WHERE user_id = ? AND import_batch_id IS NULL
               AND memo = 'Synthetic monthly appreciated-stock DAF transfer' AND symbol = 'ACME'
               AND asset_description = 'ACME TECHNOLOGIES CORP' AND cost_basis_usd = shares * 98""",
            (user_id,),
        )
        for spec in self._sample_organizations(date.today()):
            org = conn.execute(
                "SELECT id FROM organizations WHERE user_id = ? AND name = ? AND ein = ? AND summary_notes = ?",
                (user_id, spec["name"], spec["ein"], spec["rationale"]),
            ).fetchone()
            if not org:
                continue
            conn.execute("UPDATE organizations SET is_sample = 1 WHERE id = ?", (org["id"],))
            conn.execute(
                """UPDATE grants SET is_sample = 1 WHERE org_id = ? AND user_id = ? AND import_batch_id IS NULL
                   AND raw_org_name = ? AND is_recurring = 1 AND designation = 'Where needed most'
                   AND memo = '' AND amount_usd = ? AND substr(grant_date, 9) = '03'""",
                (org["id"], user_id, spec["name"], spec["monthly_grant"]),
            )
            conn.execute(
                "UPDATE org_audits SET is_sample = 1 WHERE org_id = ? AND user_id = ? AND rationale_md = ?",
                (org["id"], user_id, spec["rationale"]),
            )
        conn.execute(
            """UPDATE grant_slates SET is_sample = 1 WHERE user_id = ? AND title = 'Year-End Rebalance & Audit Slate'
               AND target_budget_usd = 6000 AND created_at = updated_at AND status = 'draft'
               AND notes = 'Deploy accumulated DAF balance toward underweight high-impact climate & local aid.'
               AND NOT EXISTS (SELECT 1 FROM grant_slate_items si JOIN organizations o ON o.id = si.org_id
                               WHERE si.slate_id = grant_slates.id AND o.is_sample = 0)""",
            (user_id,),
        )
        original = {
            "is_sample_data": False,
            "annual_giving_target_usd": 0,
            "target_pct_of_portfolio": 0,
            "thesis_notes": "",
        }
        conn.execute(
            "INSERT INTO sample_settings VALUES (?, ?, ?)",
            (user_id, json.dumps(original), json.dumps(_SAMPLE_SETTINGS)),
        )

    def clear_sample_data(self, user_id: str) -> None:
        with self.transaction() as conn:
            if not conn.execute("SELECT 1 FROM sample_settings WHERE user_id = ?", (user_id,)).fetchone():
                self._mark_legacy_samples(conn, user_id)
            settings = conn.execute("SELECT * FROM sample_settings WHERE user_id = ?", (user_id,)).fetchone()
            if not settings:
                if self.has_user_data(user_id):
                    raise ValueError("Workspace contains unmarked data. Only Clear All Giving Data can remove it.")
                return
            for table in _SAMPLE_TABLES:
                if table != "organizations":
                    conn.execute(f"DELETE FROM {table} WHERE user_id = ? AND is_sample = 1", (user_id,))
            # Keep organizations required by new grants, audits, documents or slate items.
            conn.execute(
                """
                DELETE FROM organizations WHERE user_id = ? AND is_sample = 1
                    AND NOT EXISTS (SELECT 1 FROM grants WHERE org_id = organizations.id)
                    AND NOT EXISTS (SELECT 1 FROM org_audits WHERE org_id = organizations.id)
                    AND NOT EXISTS (SELECT 1 FROM org_documents WHERE org_id = organizations.id)
                    AND NOT EXISTS (SELECT 1 FROM grant_slate_items WHERE org_id = organizations.id)
                """,
                (user_id,),
            )
            conn.execute("UPDATE organizations SET is_sample = 0 WHERE user_id = ?", (user_id,))
            original = json.loads(settings["original_json"])
            seeded = json.loads(settings["seeded_json"])
            current = self.get_user_settings(user_id)
            self.update_user_settings(
                user_id,
                {key: value for key, value in original.items() if current.get(key) == seeded.get(key)},
            )
            conn.execute("DELETE FROM sample_settings WHERE user_id = ?", (user_id,))

    def clear_all_user_data(self, user_id: str) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM sample_settings WHERE user_id = ?", (user_id,))
            for tbl in (
                "grant_slates",
                "grants",
                "contributions",
                "daf_checkpoints",
                "import_batches",
                "org_documents",
                "org_audits",
                "organizations",
            ):
                conn.execute(f"DELETE FROM {tbl} WHERE user_id = ?", (user_id,))
            conn.execute(
                "UPDATE user_settings SET is_sample_data = 0, thesis_notes = '', updated_at = ? WHERE user_id = ?",
                (utc_now_iso(), user_id),
            )

    def seed_sample_data(self, user_id: str) -> dict[str, Any]:
        """Seed 100% synthetic demo DAF & charitable giving history so the app is immediately explorable."""
        with self.transaction() as conn:
            if self.has_user_data(user_id):
                raise ValueError("Sample data can only be loaded into an empty workspace.")
            original = self.get_user_settings(user_id)
            result = self._seed_empty_workspace(user_id)
            # The empty-workspace check and all inserts share one SQLite write transaction.
            for table in _SAMPLE_TABLES:
                conn.execute(f"UPDATE {table} SET is_sample = 1 WHERE user_id = ?", (user_id,))
            conn.execute(
                "INSERT OR REPLACE INTO sample_settings VALUES (?, ?, ?)",
                (user_id, json.dumps(original), json.dumps(self.get_user_settings(user_id))),
            )
            return result

    @staticmethod
    def _sample_organizations(today: date) -> list[dict[str, Any]]:
        # Synthetic organizations (100% placeholder names & EINs)
        return [
            {
                "name": "Meridian Global Health Fund",
                "ein": "910000101",
                "cause": "global_health",
                "verdict": "core",
                "reviewed_days_ago": 75,
                "city": "Oakland",
                "state": "CA",
                "ntee": "Q33",
                "scores": (5, 5, 4, 5, 5),
                "rationale": "Strong randomized-trial evidence base, transparent cost-per-DALY reporting, and clear funding gap.",
                "filings": [
                    (today.year - 1, 84_000_000, 78_500_000, 71_000_000, 4_200_000, 3_300_000, 520_000, 51_000_000, 5_000_000, 46_000_000),
                    (today.year - 2, 72_000_000, 68_000_000, 61_500_000, 3_700_000, 2_800_000, 490_000, 44_000_000, 4_500_000, 39_500_000),
                ],
                "monthly_grant": 1250.0,
            },
            {
                "name": "Direct Horizon Cash Relief",
                "ein": "910000102",
                "cause": "global_health",
                "verdict": "keep",
                "reviewed_days_ago": 110,
                "city": "New York",
                "state": "NY",
                "ntee": "Q30",
                "scores": (5, 4, 5, 5, 4),
                "rationale": "Unconditional mobile cash transfers with benchmarked delivery efficiency and strong third-party evaluations.",
                "filings": [
                    (today.year - 1, 128_000_000, 121_000_000, 111_000_000, 5_800_000, 4_200_000, 610_000, 74_000_000, 8_000_000, 66_000_000),
                ],
                "monthly_grant": 500.0,
            },
            {
                "name": "Metro Community Food Pantry",
                "ein": "910000103",
                "cause": "local_community",
                "verdict": "keep",
                "reviewed_days_ago": 410,  # Overdue (>12 mo)!
                "city": "Austin",
                "state": "TX",
                "ntee": "K31",
                "scores": (4, 4, 4, 4, 5),
                "rationale": "High local meal volume per dollar; due for annual check-in on 2026 warehouse expansion.",
                "filings": [
                    (today.year - 1, 14_200_000, 13_600_000, 11_900_000, 900_000, 800_000, 240_000, 11_000_000, 1_400_000, 9_600_000),
                ],
                "monthly_grant": 400.0,
            },
            {
                "name": "Legacy Wildlife Preservation Society",
                "ein": "910000104",
                "cause": "climate_env",
                "verdict": "watch",
                "reviewed_days_ago": 520,  # Overdue & high reserves (>45 months)!
                "city": "Denver",
                "state": "CO",
                "ntee": "C30",
                "scores": (2, 2, 1, 3, 3),
                "rationale": "Legacy recurring grant not revisited recently; latest 990 shows >48 months of net reserves and rising fundraising share.",
                "filings": [
                    (today.year - 1, 41_000_000, 29_000_000, 19_800_000, 4_600_000, 4_600_000, 1_150_000, 132_000_000, 10_000_000, 122_000_000),
                    (today.year - 2, 39_500_000, 28_500_000, 20_100_000, 4_200_000, 4_200_000, 1_090_000, 118_000_000, 9_500_000, 108_500_000),
                ],
                "monthly_grant": 300.0,
            },
            {
                "name": "Open Digital Commons Library",
                "ein": "910000105",
                "cause": "knowledge_civic",
                "verdict": "keep",
                "reviewed_days_ago": 190,
                "city": "San Francisco",
                "state": "CA",
                "ntee": "B70",
                "scores": (4, 4, 4, 4, 5),
                "rationale": "Core public digital infrastructure with lean staffing and clear funding need.",
                "filings": [
                    (today.year - 1, 22_000_000, 21_400_000, 18_200_000, 2_100_000, 1_100_000, 380_000, 16_500_000, 2_500_000, 14_000_000),
                ],
                "monthly_grant": 150.0,
            },
            {
                "name": "Clean Grid Policy Lab",
                "ein": "910000106",
                "cause": "climate_env",
                "verdict": "unreviewed",
                "reviewed_days_ago": None,
                "city": "Boston",
                "state": "MA",
                "ntee": "C27",
                "scores": None,
                "rationale": "",
                "filings": [
                    (today.year - 1, 9_800_000, 9_100_000, 7_900_000, 750_000, 450_000, 260_000, 6_400_000, 600_000, 5_800_000),
                ],
                "monthly_grant": 0.0,
                "status": "candidate",
            },
        ]

    def _seed_empty_workspace(self, user_id: str) -> dict[str, Any]:
        causes = {c["slug"]: c["id"] for c in self.list_causes(user_id)}
        today = date.today()

        self.update_user_settings(user_id, _SAMPLE_SETTINGS)
        sample_orgs = self._sample_organizations(today)
        org_ids: dict[str, str] = {}
        for spec in sample_orgs:
            org, _ = self.find_or_create_org(
                user_id,
                name=spec["name"],
                ein=spec["ein"],
                cause_bucket_id=causes.get(spec["cause"]),
                status=spec.get("status", "active"),
                verdict=spec["verdict"],
                city=spec["city"],
                state=spec["state"],
                summary_notes=spec["rationale"],
            )
            org_ids[spec["name"]] = org["id"]
            filing_dicts = []
            for fy, rev, exp, prog, adm, fund, off, assets, liab, net in spec["filings"]:
                mo_res = round(net / (exp / 12.0), 1) if exp > 0 else None
                filing_dicts.append(
                    {
                        "tax_year": fy,
                        "tax_prd": f"{fy}12",
                        "form_type": "990",
                        "total_revenue_usd": rev,
                        "total_expenses_usd": exp,
                        "program_expenses_usd": prog,
                        "admin_expenses_usd": adm,
                        "fundraising_expenses_usd": fund,
                        "officer_comp_usd": off,
                        "total_assets_end_usd": assets,
                        "total_liabilities_end_usd": liab,
                        "net_assets_end_usd": net,
                        "months_reserves": mo_res,
                        "pdf_url": "",
                        "raw": {},
                    }
                )
            self.save_org_propublica(
                user_id,
                org["id"],
                ein=spec["ein"],
                org_meta={"name": spec["name"], "city": spec["city"], "state": spec["state"], "ntee_code": spec["ntee"]},
                filings=filing_dicts,
            )
            if spec["scores"] and spec["reviewed_days_ago"] is not None:
                rev_dt = (today - timedelta(days=int(spec["reviewed_days_ago"]))).isoformat()
                se, sc, sr, st, sa = spec["scores"]
                self.add_org_audit(
                    user_id,
                    org["id"],
                    verdict=spec["verdict"],
                    reviewed_at=rev_dt,
                    score_evidence=se,
                    score_cost_effectiveness=sc,
                    score_room_for_funding=sr,
                    score_transparency=st,
                    score_alignment=sa,
                    rationale_md=spec["rationale"],
                    created_by="user",
                )

        # 12 months of synthetic grants & appreciated stock DAF transfers (generic ticker ACME)
        # Anchor to the previous calendar month when today is before the 15th so no sample
        # transactions fall in the future after today's balance checkpoint.
        base_month = today.replace(day=1)
        if today.day < 15:
            base_month = (base_month - timedelta(days=1)).replace(day=1)
        base_month_idx = base_month.year * 12 + (base_month.month - 1)
        for months_back in range(11, -1, -1):
            m_idx = base_month_idx - months_back
            anchor = date(m_idx // 12, (m_idx % 12) + 1, 1)
            shares = 14 + (months_back % 4)
            price = 235.0 + (11 - months_back) * 4.2
            fmv = round(shares * price, 2)
            basis = round(shares * 98.0, 2)
            self.create_contribution(
                user_id,
                contrib_date=(anchor + timedelta(days=14)).isoformat(),
                fmv_usd=fmv,
                asset_kind="stock",
                asset_source="Journal",
                symbol="ACME",
                asset_description="ACME TECHNOLOGIES CORP",
                shares=float(shares),
                cost_basis_usd=basis,
                status="complete",
                memo="Synthetic monthly appreciated-stock DAF transfer",
            )
            for spec in sample_orgs:
                amt = float(spec.get("monthly_grant") or 0.0)
                if amt <= 0:
                    continue
                self.create_grant(
                    user_id,
                    org_id=org_ids[spec["name"]],
                    grant_date=(anchor + timedelta(days=2)).isoformat(),
                    amount_usd=amt,
                    channel="daf",
                    status="approved",
                    is_recurring=True,
                    designation="Where needed most",
                    raw_org_name=spec["name"],
                )

        # Sample DAF positions checkpoint
        self.upsert_daf_checkpoint(
            user_id,
            as_of_date=today.isoformat(),
            balance_usd=24850.00,
            source="csv",
            holdings=[
                {
                    "symbol": "SCBP1",
                    "description": "TOTAL MARKET EQUITY INDEX POOL",
                    "market_value_usd": 23600.00,
                    "price_usd": 71.50,
                    "quantity": 330.07,
                    "asset_type": "Mutual Fund",
                },
                {
                    "symbol": "CASH",
                    "description": "Cash & Cash Investments",
                    "market_value_usd": 1250.00,
                    "price_usd": 1.00,
                    "quantity": 1250.00,
                    "asset_type": "Cash and Money Market",
                },
            ],
            notes="Sample Schwab DAF Positions snapshot",
        )

        # Sample draft grant slate
        self.create_or_replace_slate(
            user_id,
            title="Year-End Rebalance & Audit Slate",
            target_budget_usd=6000.0,
            notes="Deploy accumulated DAF balance toward underweight high-impact climate & local aid.",
            items=[
                {
                    "org_id": org_ids["Meridian Global Health Fund"],
                    "amount_usd": 3000.0,
                    "designation": "Top-priority malaria & vaccine gap",
                    "rationale": "Highest evidence & cost-effectiveness score (5/5).",
                },
                {
                    "org_id": org_ids["Clean Grid Policy Lab"],
                    "amount_usd": 2000.0,
                    "designation": "General operating support",
                    "rationale": "Candidate replacement for high-reserve Legacy Wildlife org.",
                },
                {
                    "org_id": org_ids["Metro Community Food Pantry"],
                    "amount_usd": 1000.0,
                    "designation": "Winter pantry replenishment",
                    "rationale": "Brings Local Community closer to 20% target.",
                },
            ],
        )
        return {"seeded": True, "org_count": len(sample_orgs)}

    def export_all_user_data(self, user_id: str) -> dict[str, Any]:
        return {
            "exported_at": utc_now_iso(),
            "settings": self.get_user_settings(user_id),
            "causes": self.list_causes(user_id),
            "organizations": self.list_orgs(user_id),
            "grants": self.list_grants(user_id),
            "contributions": self.list_contributions(user_id),
            "daf_checkpoints": self.list_daf_checkpoints(user_id),
            "grant_slates": self.list_slates(user_id),
            "import_batches": self.list_import_batches(user_id, limit=100),
        }


GIVING_SAMPLE_SCENARIOS: tuple[SampleScenario, ...] = (
    SampleScenario(
        key="rich",
        label="Full DAF portfolio",
        description="6 charities with Form 990 filings, 12 months of stock transfers and grants, draft slate, and a pending AI Advisor proposal",
        default_role="member",
    ),
    SampleScenario(
        key="near_cap",
        label="Near budget cap",
        description="Full DAF portfolio plus synthetic monthly AI usage near the member budget cap",
        default_role="member",
    ),
    SampleScenario(
        key="empty",
        label="Empty state",
        description="Blank workspace for reviewing Schwab CSV import and first-organization onboarding",
        default_role="member",
    ),
)


def _remove_user_dirs(cfg: Settings, uid: str) -> None:
    safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in str(uid))[:80] or "user"
    for name in {uid, safe}:
        target = cfg.users_dir / name
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)


def reset_giving_sample(db: Database, cfg: Settings, user: dict[str, Any]) -> dict[str, int]:
    """Delete all domain rows, advisor history, usage ledger, and workspace files for the sample user."""
    uid = str(user["id"])
    removed: dict[str, int] = {}
    db.clear_all_user_data(uid)
    with db._conn() as conn:
        for table in ("advisor_threads", "usage_ledger", "cause_buckets", "user_settings"):
            cur = conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (uid,))
            removed[table] = cur.rowcount
    # Re-create fresh default settings and cause buckets
    db.get_user_settings(uid)
    db.list_causes(uid)
    _remove_user_dirs(cfg, uid)
    return removed


def has_giving_sample_data(db: Database, user: dict[str, Any]) -> bool:
    return bool(db.has_user_data(str(user["id"])))


def _seed_sample_advisor_thread(db: Database, uid: str) -> None:
    orgs = db.list_orgs(uid)
    candidate = next((o for o in orgs if o.get("name") == "Clean Grid Policy Lab"), None)
    thread = db.create_advisor_thread(uid, title="Annual giving audit & slate")
    db.add_advisor_message(
        thread["id"],
        role="user",
        content=(
            "Legacy Wildlife has over 48 months of reserves. Should we audit Clean Grid Policy Lab "
            "as a climate replacement for the year-end slate?"
        ),
    )
    proposals: list[dict[str, Any]] = []
    if candidate is not None:
        proposals.append(
            {
                "id": new_id("prop"),
                "action": "upsert_org_audit",
                "title": "Record baseline audit for Clean Grid Policy Lab",
                "summary": "Score Clean Grid Policy Lab (Keep, 4.4/5 avg) based on lean 990 ratios and clear funding room.",
                "status": "pending",
                "payload": {
                    "org_id": candidate["id"],
                    "org_name": candidate["name"],
                    "ein": candidate.get("ein") or "910000106",
                    "cause_slug": "climate_env",
                    "verdict": "keep",
                    "score_evidence": 4,
                    "score_cost_effectiveness": 4,
                    "score_room_for_funding": 5,
                    "score_transparency": 4,
                    "score_alignment": 5,
                    "rationale_md": (
                        "87% program expense ratio on latest Form 990 with ~7.6 months of net reserves — "
                        "strong climate policy replacement for high-reserve Legacy Wildlife."
                    ),
                },
            }
        )
    db.add_advisor_message(
        thread["id"],
        role="assistant",
        content=(
            "Clean Grid Policy Lab's Form 990 shows 87% program spend and lean reserves (~7.6 months), "
            "which is a sharp contrast to Legacy Wildlife's >48 months of reserves. I drafted a baseline "
            "audit scorecard below so you can apply it directly to your roster."
        ),
        model="gemini-4-neon-medium",
        proposals=proposals,
    )


def _seed_near_cap_usage(db: Database, cfg: Settings, uid: str) -> None:
    limits = cfg.effective_limits()
    usd_lim = float(limits.get("member_monthly_usd_limit") or 0.0)
    tok_lim = int(limits.get("member_monthly_token_limit") or 0)
    target_usd = round(usd_lim * 0.85, 2) if usd_lim > 0 else 4.25
    target_tokens = int(tok_lim * 0.85) if tok_lim > 0 else 1_700_000
    in_tok = int(target_tokens * 0.75)
    out_tok = max(1, target_tokens - in_tok)
    db.record_usage(
        uid,
        model="gemini-4-neon-medium",
        auth_mode="api_key",
        input_tokens=in_tok,
        output_tokens=out_tok,
        cost_usd=target_usd,
    )


def seed_giving_sample(
    db: Database,
    cfg: Settings,
    user: dict[str, Any],
    scenario: str,
    request: Request | None = None,
) -> dict[str, Any]:
    """Seed one curated Giving Planner scenario into the sample user's isolated workspace."""
    _ = request
    uid = str(user["id"])
    if scenario == "empty":
        return {"seeded": False, "org_count": 0}
    res = db.seed_sample_data(uid)
    _seed_sample_advisor_thread(db, uid)
    res["proposals"] = 1
    if scenario == "near_cap":
        _seed_near_cap_usage(db, cfg, uid)
        res["usage_events"] = 1
    return res


def build_giving_sample_provider(db: Database, cfg: Settings) -> SampleWorkspaceProvider:
    return SampleWorkspaceProvider(
        scenarios=GIVING_SAMPLE_SCENARIOS,
        default_scenario="rich",
        seed=lambda user, scenario, request=None: seed_giving_sample(db, cfg, user, scenario, request),
        reset=lambda user, _request=None: reset_giving_sample(db, cfg, user),
        has_data=lambda user, _request=None: has_giving_sample_data(db, user),
    )
