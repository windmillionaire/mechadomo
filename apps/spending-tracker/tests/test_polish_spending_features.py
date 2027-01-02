"""Tests for Wave 1 Spending Polish: POLISH-SPENDING-1, POLISH-SPENDING-2, and POLISH-SPENDING-3."""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.analytics import compute_overview, compute_statement_coverage, compute_tax_payment_schedule
from app.config import Settings
from app.duplicate_reviewer import HELIUM_MODEL
from app.main import create_spending_app

APP_DIR = Path(__file__).resolve().parents[1]


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    return Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        spending_origin="http://testserver",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-polish-spending-features",
        admin_emails=frozenset({"alice@example.com"}),
        member_emails=frozenset({"bob@example.com"}),
        gemini_api_key="",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-high",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email="alice@example.com",
        **overrides,
    )


def _login(client: TestClient, email: str = "alice@example.com") -> dict[str, Any]:
    resp = client.post("/api/auth/dev", json={"email": email})
    assert resp.status_code == 200
    return resp.json()["user"]


def _cat_by_slug(client: TestClient) -> dict[str, dict[str, Any]]:
    cats = client.get("/api/categories").json()["categories"]
    return {c["slug"]: c for c in cats}


# ── POLISH-SPENDING-1: Statement Coverage Strip, Account Archiving & Notes ───


def test_polish_spending1_account_notes_archiving_and_import_metadata(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client)

    acc_active = client.post(
        "/api/accounts",
        json={
            "name": "Chase Personal Checking",
            "institution": "Chase",
            "account_mask": "****4120",
            "account_type": "checking",
            "entity_scope": "personal",
            "notes": "Statement closes on the 28th",
        },
    ).json()["account"]
    assert acc_active["notes"] == "Statement closes on the 28th"
    assert acc_active["archived"] is False

    acc_old = client.post(
        "/api/accounts",
        json={
            "name": "Old Travel Card",
            "institution": "Chase",
            "account_mask": "****9001",
            "account_type": "credit_card",
            "entity_scope": "personal",
        },
    ).json()["account"]

    # Import CSVs into both accounts
    chk_csv = "\n".join(
        [
            "Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #",
            "DEBIT,02/15/2026,DUKE ENERGY,-180.00,ACH_DEBIT,9820.00,",
            "DEBIT,03/15/2026,DUKE ENERGY,-190.00,ACH_DEBIT,9630.00,",
            "DEBIT,04/20/2026,DUKE ENERGY,-175.00,ACH_DEBIT,9455.00,",
        ]
    ).encode("utf-8")
    assert (
        client.post(
            "/api/imports/csv",
            data={"account_id": acc_active["id"]},
            files=[("files", ("chase_chk.csv", chk_csv, "text/csv"))],
        ).status_code
        == 200
    )

    old_csv = "\n".join(
        [
            "Transaction Date,Post Date,Description,Category,Type,Amount,Memo",
            "01/12/2026,01/13/2026,AIRLINE TICKET,Travel,Sale,-320.00,",
        ]
    ).encode("utf-8")
    assert (
        client.post(
            "/api/imports/csv",
            data={"account_id": acc_old["id"]},
            files=[("files", ("old_card.csv", old_csv, "text/csv"))],
        ).status_code
        == 200
    )

    # list_accounts exposes import_count, last_import_date_max, last_import_at without cartesian inflation
    accts_before = {a["id"]: a for a in client.get("/api/accounts").json()["accounts"]}
    assert accts_before[acc_active["id"]]["tx_count"] == 3
    assert accts_before[acc_active["id"]]["import_count"] == 1
    assert accts_before[acc_active["id"]]["last_import_date_max"] == "2026-04-20"
    assert accts_before[acc_active["id"]]["last_tx_date"] == "2026-04-20"
    assert accts_before[acc_active["id"]]["notes"] == "Statement closes on the 28th"
    assert accts_before[acc_old["id"]]["tx_count"] == 1
    assert accts_before[acc_old["id"]]["last_import_date_max"] == "2026-01-12"

    # Archive Old Travel Card with a closure note
    r_arch = client.patch(
        f"/api/accounts/{acc_old['id']}",
        json={"archived": True, "notes": "  Closed Feb 2026 — annual fee waived  "},
    )
    assert r_arch.status_code == 200
    assert r_arch.json()["account"]["archived"] is True
    assert r_arch.json()["account"]["notes"] == "Closed Feb 2026 — annual fee waived"

    # Default GET /api/accounts excludes archived; include_archived=true returns both
    active_ids = [a["id"] for a in client.get("/api/accounts").json()["accounts"]]
    all_ids = [a["id"] for a in client.get("/api/accounts", params={"include_archived": "true"}).json()["accounts"]]
    assert active_ids == [acc_active["id"]]
    assert set(all_ids) == {acc_active["id"], acc_old["id"]}

    # Overview separates active vs archived accounts, keeps archived transactions in spend, and excludes archived from statement_coverage
    ov = client.get("/api/overview", params={"timeframe": "full_year", "year": 2026}).json()
    assert [a["id"] for a in ov["accounts"]] == [acc_active["id"]]
    assert [a["id"] for a in ov["archived_accounts"]] == [acc_old["id"]]
    assert ov["archived_accounts"][0]["notes"] == "Closed Feb 2026 — annual fee waived"
    assert ov["kpis"]["total_spend_usd"] == 865.0  # 180 + 190 + 175 + 320 (history intact!)

    cov = ov["statement_coverage"]
    assert cov["active_count"] == 1
    assert cov["archived_count"] == 1
    assert [a["account_id"] for a in cov["accounts"]] == [acc_active["id"]]

    # Archived account transactions remain filterable in GET /api/transactions
    tx_old = client.get("/api/transactions", params={"account_id": acc_old["id"]}).json()
    assert tx_old["total_count"] == 1
    assert tx_old["transactions"][0]["amount_usd"] == -320.0

    # Restore account and clear notes
    r_restore = client.patch(
        f"/api/accounts/{acc_old['id']}",
        json={"archived": False, "notes": "   "},
    )
    assert r_restore.status_code == 200
    assert r_restore.json()["account"]["archived"] is False
    assert r_restore.json()["account"]["notes"] == ""
    assert len(client.get("/api/accounts").json()["accounts"]) == 2


def test_polish_spending1_statement_coverage_gap_detection_unit() -> None:
    today = date(2026, 5, 10)
    accounts = [
        {"id": "a_ok", "name": "Chase Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "personal", "notes": "Primary", "archived": False},
        {"id": "a_gap", "name": "Chase Sapphire", "institution": "Chase", "account_type": "credit_card", "entity_scope": "personal", "notes": "", "archived": False},
        {"id": "a_stale", "name": "LLC Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "llc", "notes": "", "archived": False},
        {"id": "a_empty", "name": "Schwab Cash", "institution": "Schwab", "account_type": "brokerage_cash", "entity_scope": "personal", "notes": "", "archived": False},
        {"id": "a_arch", "name": "Closed Card", "institution": "Chase", "account_type": "credit_card", "entity_scope": "personal", "notes": "Closed", "archived": True},
    ]
    txs = [
        # a_ok: covered Dec..Apr (May in progress — NOT missing)
        {"id": "t1", "account_id": "a_ok", "tx_date": "2025-12-10"},
        {"id": "t2", "account_id": "a_ok", "tx_date": "2026-01-10"},
        {"id": "t3", "account_id": "a_ok", "tx_date": "2026-02-10"},
        {"id": "t4", "account_id": "a_ok", "tx_date": "2026-03-10"},
        {"id": "t5", "account_id": "a_ok", "tx_date": "2026-04-28"},
        # a_gap: has Jan, Feb, Apr — missing Mar! (interior 1-month gap -> warn)
        {"id": "g1", "account_id": "a_gap", "tx_date": "2026-01-15"},
        {"id": "g2", "account_id": "a_gap", "tx_date": "2026-02-14"},
        {"id": "g3", "account_id": "a_gap", "tx_date": "2026-04-25"},
        # a_stale: last tx Feb 18 -> 81 days old, missing Mar & Apr -> stale
        {"id": "s1", "account_id": "a_stale", "tx_date": "2026-01-05"},
        {"id": "s2", "account_id": "a_stale", "tx_date": "2026-02-18"},
        # a_arch: archived account must be excluded
        {"id": "x1", "account_id": "a_arch", "tx_date": "2025-06-01"},
    ]
    imports = [
        {"account_id": "a_ok", "date_min": "2025-12-01", "date_max": "2026-04-28", "created_at": "2026-05-01T10:00:00Z"},
        {"account_id": "a_gap", "date_min": "2026-01-01", "date_max": "2026-02-28", "created_at": "2026-03-01T10:00:00Z"},
        {"account_id": "a_gap", "date_min": "2026-04-01", "date_max": "2026-04-25", "created_at": "2026-05-01T10:00:00Z"},
        {"account_id": "a_stale", "date_min": "2026-01-01", "date_max": "2026-02-18", "created_at": "2026-02-20T10:00:00Z"},
    ]

    cov = compute_statement_coverage(
        accounts=accounts,
        all_transactions=txs,
        imports=imports,
        archived_count=1,
        today=today,
    )
    assert cov["months"] == ["2025-12", "2026-01", "2026-02", "2026-03", "2026-04", "2026-05"]
    assert cov["active_count"] == 4
    assert cov["archived_count"] == 1
    assert cov["gap_count"] == 3
    assert cov["stale_count"] == 1
    assert cov["warn_count"] == 1
    assert cov["empty_count"] == 1

    by_id = {a["account_id"]: a for a in cov["accounts"]}
    assert "a_arch" not in by_id

    ok = by_id["a_ok"]
    assert ok["status"] == "ok"
    assert ok["gap_days"] == 12
    assert ok["missing_months"] == []
    assert [m["state"] for m in ok["months"]] == ["covered", "covered", "covered", "covered", "covered", "in_progress"]

    gap = by_id["a_gap"]
    assert gap["status"] == "warn"
    assert gap["missing_months"] == ["2026-03"]
    assert [m["state"] for m in gap["months"]] == ["before_start", "covered", "covered", "missing", "covered", "in_progress"]

    stale = by_id["a_stale"]
    assert stale["status"] == "stale"
    assert stale["gap_days"] == 81
    assert stale["missing_months"] == ["2026-03", "2026-04"]

    empty = by_id["a_empty"]
    assert empty["status"] == "empty"
    assert empty["gap_days"] is None
    assert empty["latest_date"] == ""


# ── POLISH-SPENDING-2: Tax-Year Schedule Popover & Timeframe-Wired Tax CSV ───


def test_polish_spending2_tax_schedule_bridge_parity_and_year_scoped_tax_csv(tmp_path: Path) -> None:
    cfg = replace(_make_settings(tmp_path), internal_context_token="polish-bridge-token")
    app = create_spending_app(cfg)
    client = TestClient(app)
    _login(client)

    acc = client.post(
        "/api/accounts",
        json={"name": "Chase Personal", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]
    cats = _cat_by_slug(client)

    # 2025 Tax Year payments:
    # - Q1 Federal ($6,000 on 2025-04-14)
    # - Q2 CA FTB ($2,500 on 2025-06-12)
    # - Q3 Federal ($6,000 on 2025-09-12)
    # - Q4 Federal ($5,500 paid Jan 14, 2026 -> IRS calendar attributes to Tax Year 2025 Q4!)
    # - Property tax via split parent ($3,000 tax + $500 home insurance -> ONLY $3,000 counts!)
    # - Refund in Apr 2026 ($1,000 IRS refund -> attributed to Tax Year 2025!)
    # Plus a 2026 Q1 payment ($7,000 on 2026-04-14) that belongs strictly to 2026!
    rows = [
        ("2025-04-14", "IRS USATAXPYMT", -6000.0, "tax", "Q1 estimated"),
        ("2025-06-12", "CA FRANCHISE TAX BOARD", -2500.0, "tax", "Q2 CA"),
        ("2025-09-12", "IRS USATAXPYMT", -6000.0, "tax", "Q3 estimated"),
        ("2026-01-14", "IRS USATAXPYMT", -5500.0, "tax", "Q4 estimated"),
        ("2026-04-20", "IRS TREAS 310 TAX REFUND", 1000.0, "tax", "Prior year refund"),
        ("2026-04-14", "IRS USATAXPYMT", -7000.0, "tax", "Q1 2026 estimated"),
    ]
    for dt, merch, amt, flow, memo in rows:
        r = client.post(
            "/api/transactions",
            json={
                "account_id": acc["id"],
                "tx_date": dt,
                "merchant_name": merch,
                "amount_usd": amt,
                "flow_kind": flow,
                "entity_scope": "personal",
                "memo": memo,
            },
        )
        assert r.status_code == 200

    # Split county property tax in 2025 ($3,500 = $3,000 Property Tax + $500 Home Insurance)
    tx_escrow = client.post(
        "/api/transactions",
        json={
            "account_id": acc["id"],
            "tx_date": "2025-11-10",
            "merchant_name": "COUNTY TAX COLLECTOR ESCROW",
            "amount_usd": -3500.0,
            "flow_kind": "tax",
            "entity_scope": "personal",
            "memo": "Property tax escrow",
        },
    ).json()["transaction"]
    assert (
        client.put(
            f"/api/transactions/{tx_escrow['id']}/splits",
            json={
                "splits": [
                    {"category_id": None, "entity_scope": "personal", "flow_kind": "tax", "amount_usd": -3000.0, "memo": "County Property Tax"},
                    {"category_id": cats["home"]["id"], "entity_scope": "personal", "flow_kind": "expense", "amount_usd": -500.0, "memo": "Insurance"},
                ]
            },
        ).status_code
        == 200
    )

    # 1. Overview for Full Year 2025 includes full Q1-Q4 + Property + Refund tax_schedule
    ov_2025 = client.get("/api/overview", params={"timeframe": "full_year", "year": 2025}).json()
    sched = ov_2025["tax_schedule"]
    assert sched["tax_year"] == 2025
    assert sched["paid_usd"] == 23000.0  # 6000 + 2500 + 6000 + 5500 + 3000
    assert sched["refunds_usd"] == 1000.0
    assert sched["net_usd"] == 22000.0
    assert sched["property_tax_usd"] == 3000.0
    assert "raw_payments" not in sched

    q_by_key = {q["key"]: q for q in sched["quarters"]}
    assert q_by_key["estimated_q1"]["federal_usd"] == 6000.0
    assert q_by_key["estimated_q2"]["state_usd"] == 2500.0
    assert q_by_key["estimated_q3"]["federal_usd"] == 6000.0
    assert q_by_key["estimated_q4"]["federal_usd"] == 5500.0
    assert sched["other_buckets"]["property_usd"] == 3000.0
    assert sched["other_buckets"]["refund_usd"] == 1000.0

    # 2. Exact parity with GET /internal/context bridge (preserving zero split parent double-count)
    ctx_2025 = client.get(
        "/internal/context",
        params={"email": "alice@example.com", "tax_year": 2025},
        headers={"Authorization": "Bearer polish-bridge-token"},
    ).json()
    assert ctx_2025["tax_paid_usd"] == sched["paid_usd"] == 23000.0
    assert ctx_2025["tax_refunds_usd"] == sched["refunds_usd"] == 1000.0
    assert ctx_2025["net_tax_outflow_usd"] == sched["net_usd"] == 22000.0
    assert ctx_2025["property_tax_usd"] == sched["property_tax_usd"] == 3000.0

    # 3. Overview for Full Year 2026 shows only 2026 Q1 ($7,000)
    ov_2026 = client.get("/api/overview", params={"timeframe": "full_year", "year": 2026}).json()
    assert ov_2026["tax_schedule"]["tax_year"] == 2026
    assert ov_2026["tax_schedule"]["paid_usd"] == 7000.0
    assert ov_2026["tax_schedule"]["net_usd"] == 7000.0

    # 4. GET /api/export?format=tax_csv&year=2025 scopes to 2025 even without explicit timeframe param
    r_tax_yr = client.get("/api/export", params={"format": "tax_csv", "year": 2025})
    assert r_tax_yr.status_code == 200
    assert 'filename="spending-tax-summary-2025.csv"' in r_tax_yr.headers["content-disposition"]
    tax_rows = list(csv.DictReader(io.StringIO(r_tax_yr.text)))
    tx_dates = [r["Date"] for r in tax_rows if r["Section"] == "TAX_TX"]
    assert all(d.startswith("2025-") for d in tx_dates)
    assert "2026-04-14" not in r_tax_yr.text
    assert any(r["Section"] == "SUMMARY" and r["Date"] == "2025-01-01..2025-12-31" for r in tax_rows)


def test_polish_spending2_rolling_12m_falls_back_to_prior_tax_year_when_new_year_empty() -> None:
    txs = [
        {
            "id": "tx_q4",
            "account_id": "a1",
            "tx_date": "2026-01-14",
            "merchant_name": "IRS USATAXPYMT",
            "raw_description": "IRS USATAXPYMT",
            "amount_usd": -4200.0,
            "flow_kind": "tax",
            "entity_scope": "personal",
            "memo": "Q4 estimated",
            "splits": [],
        },
        {
            "id": "tx_gro",
            "account_id": "a1",
            "tx_date": "2026-02-05",
            "merchant_name": "Whole Foods",
            "raw_description": "WHOLE FOODS",
            "amount_usd": -120.0,
            "flow_kind": "expense",
            "entity_scope": "personal",
            "memo": "",
            "splits": [],
        },
    ]
    # Direct helper check
    assert compute_tax_payment_schedule(txs, 2026)["payment_count"] == 0
    assert compute_tax_payment_schedule(txs, 2025)["paid_usd"] == 4200.0

    # Rolling 12m ending in Feb 2026 surfaces Tax Year 2025 schedule (since Jan 14 payment belongs to 2025!)
    ov = compute_overview(
        all_transactions=txs,
        accounts=[{"id": "a1", "name": "Checking", "entity_scope": "personal", "archived": False}],
        categories=[],
        user_settings={},
        timeframe="12m",
        today=date(2026, 2, 10),
    )
    assert ov["tax_schedule"]["tax_year"] == 2025
    assert ov["tax_schedule"]["paid_usd"] == 4200.0


# ── POLISH-SPENDING-3: On-Demand Re-screen Duplicates & Metadata Inspection ──


class _StubDuplicateReviewer:
    def __init__(self) -> None:
        self.calls = 0

    def review_candidates(self, candidates: list[dict[str, Any]]) -> dict[str, Any]:
        self.calls += 1
        reviews = [
            {
                "pair_key": c["pair_key"],
                "kind": c["kind"],
                "tx_a_id": c["tx_ids"][0],
                "tx_b_id": c["tx_ids"][1],
                "content_hash": c["content_hash"],
                "verdict": "likely_duplicate",
                "confidence": "high",
                "reason": "Identical same-day charge on non-habitual merchant.",
                "model": HELIUM_MODEL,
            }
            for c in candidates
        ]
        return {
            "reviews": reviews,
            "model": HELIUM_MODEL,
            "usage": {"input_tokens": 120, "output_tokens": 45, "thinking_tokens": 0},
            "duration_seconds": 0.2,
        }


def test_polish_spending3_rescreen_duplicates_and_check_source_category_metadata(tmp_path: Path) -> None:
    reviewer = _StubDuplicateReviewer()
    app = create_spending_app(_make_settings(tmp_path), duplicate_reviewer=reviewer)
    client = TestClient(app)
    _login(client)

    chk = client.post(
        "/api/accounts",
        json={"name": "Chase Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]
    cc = client.post(
        "/api/accounts",
        json={"name": "Chase Sapphire", "institution": "Chase", "account_type": "credit_card", "entity_scope": "personal"},
    ).json()["account"]

    chk_csv = "\n".join(
        [
            "Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #",
            "CHECK,04/10/2026,CHECK #1088,-650.00,CHECK_PAID,9350.00,1088",
        ]
    ).encode("utf-8")
    assert (
        client.post(
            "/api/imports/csv",
            data={"account_id": chk["id"]},
            files=[("files", ("chk.csv", chk_csv, "text/csv"))],
        ).status_code
        == 200
    )

    cc_csv = "\n".join(
        [
            "Transaction Date,Post Date,Description,Category,Type,Amount,Memo",
            "04/11/2026,04/13/2026,BLUE BOTTLE ROASTERY,Food & Drink,Sale,-28.50,",
            "04/14/2026,04/14/2026,NORTHSTAR LABS,Professional Services,Sale,-199.00,",
            "04/14/2026,04/14/2026,NORTHSTAR LABS,Professional Services,Sale,-199.00,",
        ]
    ).encode("utf-8")
    assert (
        client.post(
            "/api/imports/csv",
            data={"account_id": cc["id"]},
            files=[("files", ("cc.csv", cc_csv, "text/csv"))],
        ).status_code
        == 200
    )

    # Check row exposes check_number; CC row exposes source_category and distinct posted_date
    txs = client.get("/api/transactions").json()["transactions"]
    chk_tx = next(t for t in txs if "1088" in t["raw_description"])
    assert chk_tx["check_number"] == "1088"
    coffee_tx = next(t for t in txs if "BLUE BOTTLE" in t["raw_description"])
    assert coffee_tx["source_category"] == "Food & Drink"
    assert coffee_tx["tx_date"] == "2026-04-11"
    assert coffee_tx["posted_date"] == "2026-04-13"

    # On-demand POST /api/triage/screen-duplicates completes and surfaces the likely duplicate
    r_screen = client.post("/api/triage/screen-duplicates")
    assert r_screen.status_code == 200
    body = r_screen.json()
    assert body["likely_duplicates"] == 1
    ov = client.get("/api/overview").json()
    assert ov["triage"]["duplicate_count"] == 1
    assert "NORTHSTAR" in ov["triage"]["duplicates"][0]["merchant_name"].upper()


def test_polish_spending_frontend_ux_and_autofill_contracts() -> None:
    static_dir = APP_DIR / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    overview_js = (static_dir / "js" / "views" / "overview.js").read_text(encoding="utf-8")
    settings_js = (static_dir / "js" / "views" / "settings.js").read_text(encoding="utf-8")
    triage_js = (static_dir / "js" / "views" / "triage.js").read_text(encoding="utf-8")
    inspect_js = (static_dir / "js" / "modals" / "inspect.js").read_text(encoding="utf-8")
    api_js = (static_dir / "js" / "api.js").read_text(encoding="utf-8")
    tx_js = (static_dir / "js" / "views" / "transactions.js").read_text(encoding="utf-8")

    # POLISH-SPENDING-1 DOM & JS contracts
    assert 'id="statement-coverage-card"' in html
    assert 'id="statement-coverage-list"' in html
    assert 'id="archived-accounts-disclosure"' in html
    assert 'id="acc-notes-input"' in html
    assert 'id="acc-archived-input"' in html
    notes_tag = re.search(r'<textarea[^>]+id="acc-notes-input"[^>]*>', html, re.S)
    assert notes_tag is not None
    for attr in ('autocomplete="off"', 'data-1p-ignore="true"', 'data-lpignore="true"', 'data-bwignore="true"', 'data-form-type="other"'):
        assert attr in notes_tag.group(0)
    ph_match = re.search(r'placeholder="([^"]*)"', notes_tag.group(0))
    assert ph_match is not None and len(ph_match.group(1)) <= 50
    assert "renderStatementCoverage" in settings_js
    assert "archiveOrRestoreAccount" in settings_js
    assert "archivedAccounts" in tx_js

    # POLISH-SPENDING-2 DOM, Popover, Anchor Positioning & Tax CSV contracts
    assert 'id="tax-schedule-popover"' in html
    assert 'popover="auto"' in html
    assert 'popovertarget", "tax-schedule-popover"' in overview_js
    assert 'downloadExport("tax_csv"' in overview_js
    assert "resolveActiveTaxYear" in api_js
    assert "@supports (position-area: block-end)" in css
    assert "position-area: none;" in css
    # Plain popover panel must NOT use role="menu" or aria-haspopup
    assert 'role="menu"' not in html
    assert "aria-haspopup" not in overview_js

    # POLISH-SPENDING-3 Re-screen button & row metadata inspection contracts
    assert 'id="rescreen-duplicates-btn"' in html
    assert "/api/triage/screen-duplicates" in triage_js
    assert "runRescreenDuplicates" in triage_js
    assert "tx.check_number" in inspect_js
    assert "tx.source_category" in inspect_js
    assert "tx.posted_date" in inspect_js
    assert 'data-meta = "check-number"' not in inspect_js  # uses dataset.meta cleanly
    assert 'dataset.meta = "check-number"' in inspect_js
    assert 'dataset.meta = "source-category"' in inspect_js


def test_wave5_card_actions_and_shared_overflow_menu_contracts() -> None:
    static_dir = APP_DIR / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    tx_js = (static_dir / "js" / "views" / "transactions.js").read_text(encoding="utf-8")
    settings_js = (static_dir / "js" / "views" / "settings.js").read_text(encoding="utf-8")
    triage_js = (static_dir / "js" / "views" / "triage.js").read_text(encoding="utf-8")

    # 1. Hand-rolled transaction action popovers completely removed; #tax-schedule-popover preserved
    for dead_id in ("tx-mobile-actions-popover", "tx-row-actions-popover", "tx-action-popover"):
        assert dead_id not in html
        assert dead_id not in css
        assert dead_id not in tx_js
    assert 'id="tax-schedule-popover"' in html
    assert 'role="menu"' not in html
    assert 'aria-controls="tx-mobile-actions-popover"' not in html

    # 2. Desktop ledger rows & mobile toolbar use shared overflow menu; mobile rows are clean single-tap
    assert "openActionMenu(" in tx_js
    assert "createOverflowButton(" in tx_js
    assert "closeActionMenu()" in tx_js
    assert "closeActionMenu()" in app_js
    assert 'import("toolbox-ui").ActionMenuItem[]' in tx_js
    assert 'align: "end"' in tx_js
    assert "Split Transaction" in tx_js
    assert "Edit Split" in tx_js
    assert "Create Rule" in tx_js
    assert "Merchant History" in tx_js
    assert "Mark One-Off" in tx_js
    assert "Clear One-Off" in tx_js
    assert "tx-mob-more-btn" not in tx_js
    assert "tx-mob-more-btn" not in css

    # #tx-edit-dialog: sleek single-row hairline action strip + Delete on left of dialog footer
    assert "tx-edit-quick-actions" not in html
    assert "tx-edit-quick-actions" not in css
    assert 'class="tb-card-actions tx-edit-action-strip"' in html
    assert 'class="tb-dialog-foot tb-dialog-foot-split tx-edit-foot"' in html
    for btn_id in (
        'id="tx-edit-split-btn"',
        'id="tx-edit-rule-btn"',
        'id="tx-edit-history-btn"',
        'id="tx-edit-delete-btn"',
        'id="tx-edit-save-btn"',
        'id="tx-edit-oneoff"',
        'id="tx-edit-memo"',
    ):
        assert btn_id in html

    # 3. Settings: statement coverage, archived accounts & mobile stacked rules use flush createCardActions();
    #    desktop #rules-table keeps compact createOverflowButton(); preserved guardrails intact
    assert "createCardActions(" in settings_js
    assert settings_js.count("createCardActions(") >= 3
    assert "createOverflowButton(" in settings_js
    assert "closeActionMenu()" in settings_js
    assert 'import("toolbox-ui").ActionMenuItem[]' in settings_js
    assert 'import("toolbox-ui").CardPrimaryAction[]' in settings_js
    assert ".cat-chip-actions" in css
    assert '"cat-chip-actions"' in settings_js
    assert ".list-item-actions" in css
    assert '"list-item-actions"' in settings_js
    assert 'td[data-label="Actions"]::before' in css
    assert "rules-row-actions-mobile" in settings_js
    assert "rules-row-more-desktop" in settings_js
    assert ".cov-actions" not in css

    # 4. Triage duplicate review, triage, statement coverage & archived account cards use single-source card tokens
    assert "createCardActions(" in triage_js
    assert "closeActionMenu()" in triage_js
    assert 'import("toolbox-ui").CardPrimaryAction[]' in triage_js
    assert ".triage-dup-actions" not in css
    assert ".triage-dup-body {" in css
    assert ".triage-row-body {" in css
    assert ".cov-row-body {" in css
    for cls in (r"\.triage-dup-row", r"\.triage-row", r"\.cov-row", r"\.list-item\.is-archived"):
        m = re.search(rf"(?m)^\s*{cls}\s*\{{([^}}]*)\}}", css)
        assert m is not None, f"{cls} rule missing"
        block = m.group(1)
        for decl in (
            "--tb-card-pad-t:",
            "--tb-card-pad-x:",
            "--tb-card-pad-b:",
            "--tb-card-radius:",
            "padding: var(--tb-card-pad-t) var(--tb-card-pad-x) var(--tb-card-pad-b);",
            "corner-shape: squircle;",
        ):
            assert decl in block, f"Missing {decl!r} in {cls}"

    # 5. Zero 3px left accent stripes in CSS
    assert "border-inline-start: 3px" not in css
    assert "border-left: 3px" not in css

    # 6. Every icon referenced via `icon:` in migrated JS views is valid in manifest.json
    manifest_path = APP_DIR.parents[1] / "packages" / "toolbox-core" / "toolbox_core" / "ui" / "static" / "manifest.json"
    allowed_icons = set(json.loads(manifest_path.read_text(encoding="utf-8"))["icons"]["allowed"])
    for fname, src in (("transactions.js", tx_js), ("settings.js", settings_js), ("triage.js", triage_js)):
        for m in re.finditer(r"\bicon:\s*([^,\n}]+)", src):
            for icon_name in re.findall(r'["\']([a-z0-9-]+)["\']', m.group(1)):
                assert icon_name in allowed_icons, f"Invalid action menu icon {icon_name!r} in {fname}"


def test_playtest_ux_polish_and_toast_audit_contracts() -> None:
    static_dir = APP_DIR / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    advisor_js = (static_dir / "js" / "advisor.js").read_text(encoding="utf-8")
    charts_js = (static_dir / "charts.js").read_text(encoding="utf-8")
    dialogs_js = (static_dir / "js" / "modals" / "dialogs.js").read_text(encoding="utf-8")
    inspect_js = (static_dir / "js" / "modals" / "inspect.js").read_text(encoding="utf-8")
    overview_js = (static_dir / "js" / "views" / "overview.js").read_text(encoding="utf-8")
    tx_js = (static_dir / "js" / "views" / "transactions.js").read_text(encoding="utf-8")

    # X1: Tab switching & click listeners strictly scoped to Spending's #tabs-bar and workspace panels
    assert 'class="tabs-bar" id="tabs-bar"' in html
    assert '#tabs-bar .tab-btn[data-tab]' in app_js
    assert '#workspace-main > section[role="tabpanel"]' in app_js
    assert "if (!tabName || !TAB_ORDER.includes(tabName)) return;" in app_js

    # X6: Advisor boots collapsed, standardized robot header, + New button, stacked starter prompts
    assert 'id="workspace-layout" class="workspace-layout advisor-collapsed"' in html
    assert 'class="advisor-header advisor-head"' in html
    assert '<tb-icon name="robot" size="md" class="robot-icon"></tb-icon>' in html
    assert "<span>+ New</span>" in html
    assert 'id="advisor-prompts" class="advisor-prompts" hidden' in html
    assert 'starterPromptsEl: $("advisor-prompts")' in advisor_js
    assert 'threadBarEl: $("advisor-thread-bar")' in advisor_js
    assert ".advisor-prompts {" not in css

    # 2.3: Category Share donut stacks cleanly above legend on narrow screens; Monthly Trend avg label margin
    assert "#category-donut-container" in css
    assert "aspect-ratio: 1 / 1;" in css
    assert "flex-direction: column;" in css
    assert "Math.max(100, Math.ceil(avgText.length * 8.5) + 18)" in charts_js

    # 2.4: Shortcuts dialog closes on Esc and formats Cmd/Ctrl + . and a as distinct keys
    assert 'id="shortcuts-dialog"' in html
    assert 'dialog: $("shortcuts-dialog")' in app_js
    assert 'keys: ["Cmd/Ctrl + .", "a"]' in app_js
    assert 'e.key === "Escape" && controllers.shortcutsCtrl?.dialog?.open' in app_js

    # 2.5: Merchant History modal widened to tb-dialog-xl with 5-column layout (Account moved under Description)
    assert 'id="inspect-rows-dialog" class="tb-dialog tb-dialog-xl"' in html
    assert 'class="tx-table inspect-rows-table"' in html
    assert "inspect-acct-sub" in inspect_js
    assert "td.colSpan = 5;" in inspect_js

    # 2.8: Compact desktop card actions & single-column mobile Personal vs. LLC split
    assert "@container main-pane (min-width: 820px)" in css
    assert ".split-grid {\n      grid-template-columns: minmax(0, 1fr);" in css

    # 2.9: Mixed-scope category bars render neutral Mixed text instead of LLC pill
    assert 'c.entity_scope === "mixed"' in charts_js

    # 2.11: Inline novalidate form validation + non-truncated recurring dates
    for fid in ("account-form", "category-form", "rule-form", "transaction-form"):
        form_tag = re.search(rf'<form[^>]+id="{fid}"[^>]*>', html)
        assert form_tag is not None and "novalidate" in form_tag.group(0)
    assert ".field-error {" in css
    assert "recurring-next-date" in overview_js
    assert ".recurring-next-date" in css

    # X8: Redundant immediate-feedback toasts removed
    for noisy in (
        "Manual transaction added.",
        "Account updated.",
        "Category updated.",
        "Transaction updated.",
        "Note saved.",
        "Category set to",
    ):
        assert noisy not in dialogs_js
        assert noisy not in tx_js
