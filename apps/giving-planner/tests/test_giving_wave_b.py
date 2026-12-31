"""Wave B tests for GIVING-1 (Grant Docket), GIVING-2 (Compare Matrix & Audit Parity), and GIVING-3 (Tax Sheet)."""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from conftest import STATIC_DIR, make_settings, read_all_static_js
from fastapi.testclient import TestClient

from app.main import create_giving_app


def _make_client(tmp_path: Path, *, internal_token: str = "wave-b-bridge-token") -> TestClient:
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir(exist_ok=True)
    (al_dir / "giving.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": []}),
        encoding="utf-8",
    )
    settings = make_settings(
        tmp_path,
        internal_context_token=internal_token,
        allowlist_file=al_dir / "giving.json",
    )
    client = TestClient(create_giving_app(settings))
    assert client.post("/api/auth/dev-login").status_code == 200
    return client


def test_giving1_partial_slate_execution_undo_item_preservation_and_context_channels(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    org_a = client.post(
        "/api/orgs",
        json={"name": "Against Malaria Foundation", "ein": "203069841"},
    ).json()
    org_b = client.post(
        "/api/orgs",
        json={"name": "Local Food Network", "ein": "943120456"},
    ).json()
    org_c = client.post(
        "/api/orgs",
        json={"name": "Civic Climate Fund", "ein": "812345678"},
    ).json()

    # Create a 3-item draft slate with distinct designations and rationales
    slate = client.post(
        "/api/slates",
        json={
            "title": "Q4 Rebalance Docket",
            "target_budget_usd": 4500,
            "notes": "Rebalance underweight buckets",
            "items": [
                {
                    "org_id": org_a["id"],
                    "amount_usd": 2000,
                    "designation": "LLIN Bednet Distribution",
                    "rationale": "Top evidence rating",
                },
                {
                    "org_id": org_b["id"],
                    "amount_usd": 1500,
                    "designation": "General Operations",
                    "rationale": "Underweight local bucket",
                },
                {
                    "org_id": org_c["id"],
                    "amount_usd": 1000,
                    "designation": "Grid Decarbonization",
                    "rationale": "Employer match eligible",
                },
            ],
        },
    )
    assert slate.status_code == 201
    sl = slate.json()
    assert sl["status"] == "draft"
    assert sl["recorded_count"] == 0
    assert sl["total_items_count"] == 3
    assert sl["items"][0]["org_ein_formatted"] == "20-3069841"
    assert sl["items"][0]["designation"] == "LLIN Bednet Distribution"
    assert sl["items"][0]["rationale"] == "Top evidence rating"

    item1, item2, item3 = sl["items"]

    # Empty item_ids list must execute ZERO items (regression guard against `if item_ids:` truthiness bug)
    noop = client.post(
        f"/api/slates/{sl['id']}/execute",
        json={"item_ids": [], "grant_date": "2026-10-15", "channel": "daf"},
    )
    assert noop.status_code == 200
    assert len(noop.json()["created_grants"]) == 0
    assert noop.json()["remaining_count"] == 3
    assert noop.json()["status"] == "draft"

    # Partial execution: record item1 via DAF
    ex1 = client.post(
        f"/api/slates/{sl['id']}/execute",
        json={"item_ids": [item1["id"]], "grant_date": "2026-10-15", "channel": "daf"},
    )
    assert ex1.status_code == 200
    ex1_body = ex1.json()
    assert len(ex1_body["created_grants"]) == 1
    assert ex1_body["remaining_count"] == 2
    assert ex1_body["status"] == "draft"
    grant1_id = ex1_body["created_grants"][0]["id"]

    # Verify draft_slate_total_usd excludes already-recorded item1 (only item2 + item3 = $2,500)
    ov_partial = client.get("/api/overview", params={"timeframe": "full_year", "year": 2026}).json()
    assert ov_partial["kpis"]["draft_slate_total_usd"] == 2500.0
    assert ov_partial["kpis"]["daf_granted_usd"] == 2000.0
    assert ov_partial["kpis"]["direct_granted_usd"] == 0.0

    # PUT /api/slates/{id} editing item2 amount MUST preserve item1's id and submitted_grant_id
    put_res = client.put(
        f"/api/slates/{sl['id']}",
        json={
            "title": "Q4 Rebalance Docket",
            "target_budget_usd": 4500,
            "notes": "Updated item2 amount",
            "items": [
                {
                    "item_id": item1["id"],
                    "org_id": org_a["id"],
                    "amount_usd": 2000,
                    "designation": "LLIN Bednet Distribution",
                    "rationale": "Top evidence rating",
                },
                {
                    "item_id": item2["id"],
                    "org_id": org_b["id"],
                    "amount_usd": 1750,
                    "designation": "Emergency Pantry",
                    "rationale": "Bumped allocation",
                },
                {
                    "item_id": item3["id"],
                    "org_id": org_c["id"],
                    "amount_usd": 750,
                    "designation": "Grid Decarbonization",
                    "rationale": "Employer match eligible",
                },
            ],
        },
    )
    assert put_res.status_code == 200
    sl_after_put = put_res.json()
    assert sl_after_put["status"] == "draft"
    assert sl_after_put["recorded_count"] == 1
    assert sl_after_put["items"][0]["id"] == item1["id"]
    assert sl_after_put["items"][0]["submitted_grant_id"] == grant1_id
    assert sl_after_put["items"][1]["id"] == item2["id"]
    assert sl_after_put["items"][1]["amount_usd"] == 1750.0
    assert sl_after_put["items"][1]["designation"] == "Emergency Pantry"

    # Execute item2 via DIRECT channel (tax-deductible in grant year) and item3 via EMPLOYER_MATCH (non-deductible)
    ex2 = client.post(
        f"/api/slates/{sl['id']}/execute",
        json={"item_ids": [item2["id"]], "grant_date": "2026-10-16", "channel": "direct"},
    )
    assert ex2.status_code == 200
    assert ex2.json()["remaining_count"] == 1
    assert ex2.json()["status"] == "draft"
    grant2_id = ex2.json()["created_grants"][0]["id"]

    ex3 = client.post(
        f"/api/slates/{sl['id']}/execute",
        json={"item_ids": [item3["id"]], "grant_date": "2026-10-17", "channel": "employer_match"},
    )
    assert ex3.status_code == 200
    assert ex3.json()["remaining_count"] == 0
    assert ex3.json()["status"] == "executed"

    # Add a $5,000 DAF stock contribution in 2026 and verify /internal/context IRS deductibility invariants
    c_res = client.post(
        "/api/contributions",
        json={
            "contrib_date": "2026-06-15",
            "asset_kind": "stock",
            "symbol": "VTI",
            "shares": 20,
            "fmv_usd": 5000.0,
            "cost_basis_usd": 2000.0,
        },
    )
    assert c_res.status_code == 201

    ctx = client.get(
        "/internal/context",
        params={"email": "alice@example.com", "tax_year": 2026},
        headers={"Authorization": "Bearer wave-b-bridge-token"},
    )
    assert ctx.status_code == 200
    ctx_body = ctx.json()
    assert ctx_body["found"] is True
    # DAF contribution ($5,000) + Direct gift ($1,750) = $6,750 deductible
    # DAF grant ($2,000) and Employer Match ($750) MUST NOT inflate total_deductible_giving_usd or direct_charitable_grants_usd!
    assert ctx_body["daf_contributions_fmv_usd"] == 5000.0
    assert ctx_body["daf_grants_distributed_usd"] == 2000.0
    assert ctx_body["direct_charitable_grants_usd"] == 1750.0
    assert ctx_body["total_deductible_giving_usd"] == 6750.0

    # Overview also tracks employer_match_granted_usd separately from direct_granted_usd
    ov_full = client.get("/api/overview", params={"timeframe": "full_year", "year": 2026}).json()
    assert ov_full["kpis"]["daf_granted_usd"] == 2000.0
    assert ov_full["kpis"]["direct_granted_usd"] == 1750.0
    assert ov_full["kpis"]["employer_match_granted_usd"] == 750.0

    # Undo (DELETE) grant2 -> must clear submitted_grant_id on item2 and reopen executed slate back to draft
    del_res = client.delete(f"/api/grants/{grant2_id}")
    assert del_res.status_code == 200
    slates_after_undo = client.get("/api/slates").json()
    sl_reopened = next(s for s in slates_after_undo if s["id"] == sl["id"])
    assert sl_reopened["status"] == "draft"
    assert sl_reopened["recorded_count"] == 2
    by_item_id = {it["id"]: it for it in sl_reopened["items"]}
    assert by_item_id[item1["id"]]["submitted_grant_id"] == grant1_id
    assert by_item_id[item2["id"]]["submitted_grant_id"] == ""


def test_giving2_audit_parity_yoy_revenue_and_compare_matrix_contract(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    db = client.app.state.db  # type: ignore[union-attr]
    user = db.get_user_by_email("alice@example.com")
    assert user is not None

    org = client.post(
        "/api/orgs",
        json={"name": "GiveDirectly", "ein": "271661997"},
    ).json()

    # Seed two 990 filings so yoy_revenue_pct & officer_comp_pct compute deterministically
    db.save_org_propublica(
        user["id"],
        org["id"],
        ein="271661997",
        org_meta={"name": "GiveDirectly", "city": "New York", "state": "NY"},
        filings=[
            {
                "tax_year": 2024,
                "total_revenue_usd": 120_000_000.0,
                "total_expenses_usd": 100_000_000.0,
                "program_expenses_usd": 88_500_000.0,
                "officer_comp_usd": 1_250_000.0,
                "net_assets_end_usd": 55_000_000.0,
                "months_reserves": 6.6,
            },
            {
                "tax_year": 2023,
                "total_revenue_usd": 100_000_000.0,
                "total_expenses_usd": 95_000_000.0,
                "program_expenses_usd": 82_650_000.0,
                "officer_comp_usd": 1_235_000.0,
                "net_assets_end_usd": 45_000_000.0,
                "months_reserves": 5.7,
            },
        ],
    )

    # Save manual audit with explicit reviewed_at and external_ratings
    audit_res = client.post(
        f"/api/orgs/{org['id']}/audits",
        json={
            "reviewed_at": "2026-04-02",
            "verdict": "increase",
            "score_evidence": 5,
            "score_cost_effectiveness": 5,
            "score_transparency": 4,
            "score_room_for_funding": 5,
            "score_alignment": 4,
            "external_ratings": {
                "givewell": "Top Charity",
                "charity_navigator": "4 Stars (98%)",
                "candid": "Platinum",
            },
            "rationale_md": "Strong RCT evidence base.",
        },
    )
    assert audit_res.status_code == 201
    updated_org = audit_res.json()
    assert updated_org["last_reviewed_at"] == "2026-04-02"
    audit = updated_org["audits"][0]
    assert audit["reviewed_at"] == "2026-04-02"
    assert audit["external_ratings"]["givewell"] == "Top Charity"
    assert audit["external_ratings"]["charity_navigator"] == "4 Stars (98%)"
    assert audit["external_ratings"]["candid"] == "Platinum"

    ov = client.get("/api/overview", params={"timeframe": "all"}).json()
    o_row = next(o for o in ov["organizations"] if o["id"] == org["id"])
    assert o_row["last_reviewed_at"] == "2026-04-02"
    assert o_row["yoy_revenue_pct"] == 20.0
    assert o_row["officer_comp_pct"] == 1.25
    assert o_row["program_expense_pct"] == 88.5
    assert o_row["latest_audit"]["external_ratings"]["givewell"] == "Top Charity"

    # Contract check: GIVING-2 uses CORE-4 inline compare matrix & CORE-2 sortable headers & manual audit parity fields
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    js = read_all_static_js()
    for token in (
        'id="panel-org-compare"',
        'id="compare-back-btn"',
        'class="tb-compare-matrix compare-page-matrix"',
        'class="tb-compare-pair-bar"',
        'id="org-compare-bar"',
        'id="audit-reviewed-at"',
        'id="audit-external-ratings-host"',
        'class="tb-sort-btn"',
    ):
        assert token in html, f"Missing GIVING-2 markup: {token}"
    for removed in (
        'id="compare-modal"',
        'id="dossier-compare-btn"',
        'id="dossier-copy-link-btn"',
        'id="dossier-edit-btn"',
        "Audit with AI",
    ):
        assert removed not in html, f"Removed markup still present: {removed}"
    assert "Audit with AI" not in js
    assert "wireSortableTable" in js
    assert "tb-compare-section" in js
    assert "tb-compare-leader" in js


def test_giving3_tax_csv_export_cwa_persistence_inline_basis_and_print_settings(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # Create org with formula-like name to verify CSV formula neutralization
    org_direct = client.post(
        "/api/orgs",
        json={"name": "=SUM(A1:A2) Direct Relief", "ein": "951831116"},
    ).json()
    org_daf = client.post(
        "/api/orgs",
        json={"name": "DAF Recipient Only", "ein": "131234567"},
    ).json()

    # 1. Noncash stock contribution in 2026 (initially missing cost basis & estimated date)
    c_stock = client.post(
        "/api/contributions",
        json={
            "contrib_date": "2026-01-01",
            "date_estimated": True,
            "asset_kind": "stock",
            "symbol": "AAPL",
            "asset_description": "APPLE INC",
            "shares": 10,
            "fmv_usd": 2500.0,
            "memo": "+Transfer memo",
        },
    ).json()
    assert c_stock["cost_basis_usd"] is None

    # Inline basis + date reconciliation via PATCH /api/contributions/{id}
    patched_c = client.patch(
        f"/api/contributions/{c_stock['id']}",
        json={"contrib_date": "2026-05-12", "date_estimated": False, "cost_basis_usd": 1000.0},
    )
    assert patched_c.status_code == 200
    assert patched_c.json()["contrib_date"] == "2026-05-12"
    assert patched_c.json()["date_estimated"] is False
    assert patched_c.json()["cost_basis_usd"] == 1000.0
    assert patched_c.json()["avoided_gain_usd"] == 1500.0

    # Prior year contribution (2025) that MUST be excluded when year=2026
    client.post(
        "/api/contributions",
        json={
            "contrib_date": "2025-11-20",
            "asset_kind": "cash",
            "fmv_usd": 999.0,
        },
    )

    # 2. Direct gifts in 2026: one >= $250 (CWA required), one < $250 (CWA n/a)
    g_direct_big = client.post(
        "/api/grants",
        json={
            "org_id": org_direct["id"],
            "grant_date": "2026-08-01",
            "amount_usd": 600.0,
            "channel": "direct",
            "designation": "@Medical Aid",
            "cwa_received": False,
        },
    ).json()
    assert g_direct_big["cwa_received"] is False

    # Confirm CWA via PATCH /api/grants/{id}
    g_direct_big_confirmed = client.patch(
        f"/api/grants/{g_direct_big['id']}",
        json={"cwa_received": True},
    )
    assert g_direct_big_confirmed.status_code == 200
    assert g_direct_big_confirmed.json()["cwa_received"] is True

    g_direct_small = client.post(
        "/api/grants",
        json={
            "org_id": org_direct["id"],
            "grant_date": "2026-08-15",
            "amount_usd": 100.0,
            "channel": "direct",
            "designation": "Local Clinic",
        },
    ).json()
    assert g_direct_small["cwa_received"] is False

    # 3. Non-deductible DAF grant and Employer Match in 2026 (MUST be excluded from tax_csv!)
    client.post(
        "/api/grants",
        json={
            "org_id": org_daf["id"],
            "grant_date": "2026-09-01",
            "amount_usd": 3000.0,
            "channel": "daf",
        },
    )
    client.post(
        "/api/grants",
        json={
            "org_id": org_daf["id"],
            "grant_date": "2026-09-02",
            "amount_usd": 500.0,
            "channel": "employer_match",
        },
    )

    # Scoped GET /api/grants & /api/contributions filter accurately
    scoped_grants = client.get(
        "/api/grants",
        params={"date_from": "2026-08-01", "date_to": "2026-08-31", "channel": "direct"},
    ).json()
    assert len(scoped_grants) == 2
    assert all(g["channel"] == "direct" for g in scoped_grants)

    scoped_contribs = client.get(
        "/api/contributions",
        params={"date_from": "2026-01-01", "date_to": "2026-12-31"},
    ).json()
    assert len(scoped_contribs) == 1
    assert scoped_contribs[0]["id"] == c_stock["id"]

    # Overview reflects updated avoided gain & LTCG tax savings
    ov = client.get("/api/overview", params={"timeframe": "full_year", "year": 2026}).json()
    assert ov["kpis"]["avoided_gain_usd"] == 1500.0
    assert ov["kpis"]["est_ltcg_avoided_tax_usd"] > 0

    # Export tax_csv for 2026
    exp = client.get("/api/export", params={"format": "tax_csv", "year": 2026})
    assert exp.status_code == 200
    assert exp.headers["cache-control"] == "private, no-store"
    assert exp.headers["x-content-type-options"] == "nosniff"
    assert "text/csv" in exp.headers["content-type"]

    rows = list(csv.DictReader(io.StringIO(exp.text)))
    # Expect exactly 3 rows: 1 stock contribution + 2 direct gifts (no 2025 row, no DAF grant, no employer match)
    assert len(rows) == 3
    sections = [r["section"] for r in rows]
    assert sections == ["form_8283_daf_noncash", "schedule_a_direct_gift", "schedule_a_direct_gift"]
    assert all(r["tax_year"] == "2026" for r in rows)
    assert all(r["deductible"] == "yes" for r in rows)

    stock_row, big_direct, small_direct = rows
    assert stock_row["date"] == "2026-05-12"
    assert stock_row["date_estimated"] == "no"
    assert stock_row["cost_basis_usd"] == "1000.00"
    assert stock_row["fmv_or_amount_usd"] == "2500.00"
    assert stock_row["avoided_gain_usd"] == "1500.00"
    assert stock_row["memo"].startswith("'+")  # Formula-safe CSV neutralization

    assert big_direct["recipient_or_sponsor"].startswith("'=")  # Formula-safe CSV neutralization
    assert big_direct["security_or_designation"].startswith("'@")
    assert big_direct["ein"] == "95-1831116"
    assert big_direct["cwa_required_250_plus"] == "yes"
    assert big_direct["cwa_confirmed"] == "yes"

    assert small_direct["cwa_required_250_plus"] == "no"
    assert small_direct["cwa_confirmed"] == "n/a"

    # Settings modal advertises print=True and Export Tax Summary CSV
    suite_settings = client.get("/api/suite/settings").json()
    data_actions = suite_settings["data_actions"]
    assert data_actions["print"] is True
    export_urls = [e["url"] for e in data_actions["exports"]]
    assert "/api/export?format=tax_csv" in export_urls

    # Static contract check for GIVING-3 print sheet & CORE-1 printSection
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    js = read_all_static_js()
    assert 'id="tax-sheet-printable"' in html
    assert "tb-print-sheet" in html
    assert 'data-subview="tax"' in html
    assert "printSection(" in js
    assert "wireCopyButtons(" in js
