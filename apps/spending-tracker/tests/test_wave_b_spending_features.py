"""Wave B tests for SPENDING-1 (Columnar Monthly Sheet), SPENDING-2 (Zero-Sum Splits & /internal/context), and SPENDING-3 (Rule Preview, 4-Field Edit Regression & Manual Lock Release)."""

from __future__ import annotations

import csv
import io
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_spending_app
from app.routes.advisor import write_sanitized_advisor_workspace

APP_DIR = Path(__file__).resolve().parents[1]


def _make_settings(tmp_path: Path, **overrides) -> Settings:
    return Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        spending_origin="http://testserver",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-wave-b-spending-tests",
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


def _login(client: TestClient, email: str = "alice@example.com") -> dict:
    resp = client.post("/api/auth/dev-login", json={"email": email})
    assert resp.status_code == 200
    return resp.json()["user"]


def _cat_by_slug(client: TestClient) -> dict[str, dict]:
    cats = client.get("/api/categories").json()["categories"]
    return {c["slug"]: c for c in cats}


# ── SPENDING-1: Columnar Monthly Analysis Sheet ───────────────────────────────


def test_spending1_columnar_sheet_cross_foot_and_ui_contract(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client)

    p_acc = client.post(
        "/api/accounts",
        json={"name": "Chase Personal", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]
    llc_acc = client.post(
        "/api/accounts",
        json={"name": "Chase LLC", "institution": "Chase", "account_type": "checking", "entity_scope": "llc"},
    ).json()["account"]
    cats = _cat_by_slug(client)

    rows_to_add = [
        (p_acc["id"], "2026-01-12", "Whole Foods", -410.25, "personal", cats["groceries"]["id"], False),
        (p_acc["id"], "2026-01-18", "Bistro", -125.50, "personal", cats["dining"]["id"], False),
        (llc_acc["id"], "2026-01-22", "Anthropic", -200.00, "llc", cats["llc_software"]["id"], False),
        (p_acc["id"], "2026-02-10", "Whole Foods", -485.00, "personal", cats["groceries"]["id"], False),
        (p_acc["id"], "2026-02-19", "Plumber Repair", -950.00, "personal", cats["home"]["id"], True),
        (p_acc["id"], "2026-03-08", "Whole Foods", -390.75, "personal", cats["groceries"]["id"], False),
        (llc_acc["id"], "2026-03-15", "Anthropic", -220.00, "llc", cats["llc_software"]["id"], False),
    ]
    for acc_id, dt, merch, amt, scope, cid, one_off in rows_to_add:
        r = client.post(
            "/api/transactions",
            json={
                "account_id": acc_id,
                "tx_date": dt,
                "merchant_name": merch,
                "amount_usd": amt,
                "flow_kind": "expense",
                "entity_scope": scope,
                "category_id": cid,
                "is_one_off": one_off,
            },
        )
        assert r.status_code == 200

    ov = client.get("/api/overview", params={"scope": "combined", "timeframe": "full_year", "year": 2026}).json()
    series = ov["monthly_trend"]
    assert len(series) == 3

    # Every month's top_categories must cross-foot to both baseline_usd and total_usd
    row_totals_by_cat: dict[str, float] = {}
    row_base_by_cat: dict[str, float] = {}
    col_total_sum = 0.0
    col_base_sum = 0.0
    for m in series:
        cat_sum_total = round(sum(float(c["total_usd"]) for c in m["top_categories"]), 2)
        cat_sum_base = round(sum(float(c["baseline_usd"]) for c in m["top_categories"]), 2)
        assert cat_sum_total == m["total_usd"]
        assert cat_sum_base == m["baseline_usd"]
        col_total_sum = round(col_total_sum + m["total_usd"], 2)
        col_base_sum = round(col_base_sum + m["baseline_usd"], 2)
        for c in m["top_categories"]:
            cid = c["category_id"]
            row_totals_by_cat[cid] = round(row_totals_by_cat.get(cid, 0.0) + float(c["total_usd"]), 2)
            row_base_by_cat[cid] = round(row_base_by_cat.get(cid, 0.0) + float(c["baseline_usd"]), 2)

    assert round(sum(row_totals_by_cat.values()), 2) == col_total_sum == ov["kpis"]["total_spend_usd"]
    assert round(sum(row_base_by_cat.values()), 2) == col_base_sum == ov["kpis"]["baseline_spend_usd"]

    # Frontend contract verification for CORE-1 print kit + CORE-2 sortable headers
    index_html = (APP_DIR / "app" / "static" / "index.html").read_text(encoding="utf-8")
    charts_js = (APP_DIR / "app" / "static" / "charts.js").read_text(encoding="utf-8")
    overview_js = (APP_DIR / "app" / "static" / "js" / "views" / "overview.js").read_text(encoding="utf-8")
    assert 'id="monthly-ledger-section"' in index_html
    assert "tb-print-sheet" in index_html
    assert "tb-print-only" in index_html
    assert "tb-no-print" in index_html
    assert 'id="monthly-ledger-table"' in index_html
    assert "wireSortableTable" in charts_js
    assert "tb-sort-btn" in charts_js
    assert 'command", "--sort"' in charts_js
    assert "printSection(" in overview_js


# ── SPENDING-2: Zero-Sum Split Transactions ───────────────────────────────────


def test_spending2_split_crud_validation_category_reassign_and_import_cascade(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    alice = TestClient(app)
    bob = TestClient(app)
    _login(alice, "alice@example.com")
    _login(bob, "bob@example.com")

    p_acc = alice.post(
        "/api/accounts",
        json={"name": "Chase CC", "institution": "Chase", "account_type": "credit_card", "entity_scope": "personal"},
    ).json()["account"]
    cats = _cat_by_slug(alice)
    custom_cat = alice.post(
        "/api/categories",
        json={"name": "Warehouse Club", "entity_scope": "personal", "color": "#2f855a"},
    ).json()["category"]

    tx = alice.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2026-04-12",
            "merchant_name": "Costco Wholesale",
            "amount_usd": -245.00,
            "flow_kind": "expense",
            "entity_scope": "personal",
            "category_id": cats["groceries"]["id"],
        },
    ).json()["transaction"]
    orig_fp = tx["tx_fingerprint"]

    # Initially unsplit
    g0 = alice.get(f"/api/transactions/{tx['id']}/splits")
    assert g0.status_code == 200
    assert g0.json()["transaction"]["is_split"] is False
    assert g0.json()["splits"] == []

    # Cross-user isolation
    assert bob.get(f"/api/transactions/{tx['id']}/splits").status_code == 404
    assert bob.put(
        f"/api/transactions/{tx['id']}/splits",
        json={
            "splits": [
                {"category_id": None, "entity_scope": "personal", "flow_kind": "expense", "amount_usd": -100.0},
                {"category_id": None, "entity_scope": "personal", "flow_kind": "expense", "amount_usd": -145.0},
            ]
        },
    ).status_code == 404

    # Rejects <2 lines (422 pydantic validation)
    r_one = alice.put(
        f"/api/transactions/{tx['id']}/splits",
        json={"splits": [{"category_id": cats["groceries"]["id"], "amount_usd": -245.0}]},
    )
    assert r_one.status_code == 422

    # Rejects cent mismatch (off by $0.01)
    r_mismatch = alice.put(
        f"/api/transactions/{tx['id']}/splits",
        json={
            "splits": [
                {"category_id": cats["groceries"]["id"], "entity_scope": "personal", "flow_kind": "expense", "amount_usd": -150.00},
                {"category_id": cats["home"]["id"], "entity_scope": "personal", "flow_kind": "expense", "amount_usd": -94.99},
            ]
        },
    )
    assert r_mismatch.status_code == 400
    assert "must sum exactly" in r_mismatch.json()["detail"].lower()

    # Rejects mixed signs even when algebraic sum equals parent
    r_mixed = alice.put(
        f"/api/transactions/{tx['id']}/splits",
        json={
            "splits": [
                {"category_id": cats["groceries"]["id"], "entity_scope": "personal", "flow_kind": "expense", "amount_usd": -300.00},
                {"category_id": cats["home"]["id"], "entity_scope": "personal", "flow_kind": "expense", "amount_usd": 55.00},
            ]
        },
    )
    assert r_mixed.status_code == 400
    assert "same sign" in r_mixed.json()["detail"].lower()

    # Rejects unknown / foreign category_id
    r_bad_cat = alice.put(
        f"/api/transactions/{tx['id']}/splits",
        json={
            "splits": [
                {"category_id": "cat_does_not_exist", "entity_scope": "personal", "flow_kind": "expense", "amount_usd": -145.00},
                {"category_id": cats["groceries"]["id"], "entity_scope": "personal", "flow_kind": "expense", "amount_usd": -100.00},
            ]
        },
    )
    assert r_bad_cat.status_code == 400

    # Valid 3-way split succeeds and preserves immutable parent amount & fingerprint
    r_ok = alice.put(
        f"/api/transactions/{tx['id']}/splits",
        json={
            "splits": [
                {
                    "category_id": custom_cat["id"],
                    "entity_scope": "personal",
                    "flow_kind": "expense",
                    "is_one_off": False,
                    "amount_usd": -150.00,
                    "memo": "Pantry & produce",
                },
                {
                    "category_id": cats["llc_software"]["id"],
                    "entity_scope": "llc",
                    "flow_kind": "expense",
                    "is_one_off": False,
                    "amount_usd": -60.00,
                    "memo": "Office supplies",
                },
                {
                    "category_id": cats["home"]["id"],
                    "entity_scope": "personal",
                    "flow_kind": "expense",
                    "is_one_off": True,
                    "amount_usd": -35.00,
                    "memo": "Patio lights",
                },
            ]
        },
    )
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert len(body["splits"]) == 3
    parent = body["transaction"]
    assert parent["is_split"] is True
    assert parent["amount_usd"] == -245.0
    assert parent["tx_fingerprint"] == orig_fp
    assert parent["manual_lock"] is True

    # Deleting a category with reassignment also reassigns transaction_splits.category_id
    r_del_cat = alice.delete(f"/api/categories/{custom_cat['id']}", params={"reassign_to_id": cats["groceries"]["id"]})
    assert r_del_cat.status_code == 200
    reloaded_splits = alice.get(f"/api/transactions/{tx['id']}/splits").json()["splits"]
    assert reloaded_splits[0]["category_id"] == cats["groceries"]["id"]
    assert reloaded_splits[0]["category_name"] == "Groceries"

    # Removing split restores unsplit parent cleanly
    r_rm = alice.delete(f"/api/transactions/{tx['id']}/splits")
    assert r_rm.status_code == 200
    assert r_rm.json()["deleted_count"] == 3
    assert r_rm.json()["transaction"]["is_split"] is False
    assert r_rm.json()["transaction"]["splits"] == []


def test_spending2_overview_filters_exports_and_advisor_zero_double_count(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    user = _login(client)

    p_acc = client.post(
        "/api/accounts",
        json={"name": "Chase Sapphire", "institution": "Chase", "account_type": "credit_card", "entity_scope": "personal"},
    ).json()["account"]
    cats = _cat_by_slug(client)

    # Split transaction: $245.00 = $150 Personal Groceries + $60 LLC Software + $35 Personal Home (One-off)
    costco = client.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2026-04-12",
            "merchant_name": "Costco",
            "amount_usd": -245.00,
            "flow_kind": "expense",
            "entity_scope": "personal",
            "category_id": cats["groceries"]["id"],
        },
    ).json()["transaction"]
    assert client.put(
        f"/api/transactions/{costco['id']}/splits",
        json={
            "splits": [
                {"category_id": cats["groceries"]["id"], "entity_scope": "personal", "flow_kind": "expense", "is_one_off": False, "amount_usd": -150.00, "memo": "Groceries"},
                {"category_id": cats["llc_software"]["id"], "entity_scope": "llc", "flow_kind": "expense", "is_one_off": False, "amount_usd": -60.00, "memo": "LLC Printer Ink"},
                {"category_id": cats["home"]["id"], "entity_scope": "personal", "flow_kind": "expense", "is_one_off": True, "amount_usd": -35.00, "memo": "Patio Lamp"},
            ]
        },
    ).status_code == 200

    # Regular unsplit transaction: $100.00 Personal Dining
    assert client.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2026-04-15",
            "merchant_name": "Local Bistro",
            "amount_usd": -100.00,
            "flow_kind": "expense",
            "entity_scope": "personal",
            "category_id": cats["dining"]["id"],
        },
    ).status_code == 200

    # 1. Overview (Combined): exact $345 total ($310 baseline + $35 one-off), zero double-counting
    ov_all = client.get("/api/overview", params={"scope": "combined", "timeframe": "full_year", "year": 2026}).json()
    assert ov_all["kpis"]["total_spend_usd"] == 345.0
    assert ov_all["kpis"]["baseline_spend_usd"] == 310.0
    assert ov_all["kpis"]["one_off_spend_usd"] == 35.0
    assert ov_all["entity_split"]["personal"]["total_usd"] == 285.0
    assert ov_all["entity_split"]["personal"]["baseline_usd"] == 250.0
    assert ov_all["entity_split"]["personal"]["one_off_usd"] == 35.0
    assert ov_all["entity_split"]["llc"]["total_usd"] == 60.0
    cat_totals = {c["slug"]: c["total_usd"] for c in ov_all["categories"]}
    assert cat_totals == {"groceries": 150.0, "dining": 100.0, "llc_software": 60.0, "home": 35.0}

    # 2. Overview (Personal vs LLC)
    ov_p = client.get("/api/overview", params={"scope": "personal", "timeframe": "full_year", "year": 2026}).json()
    assert ov_p["kpis"]["total_spend_usd"] == 285.0
    assert ov_p["kpis"]["baseline_spend_usd"] == 250.0
    assert ov_p["kpis"]["one_off_spend_usd"] == 35.0

    ov_l = client.get("/api/overview", params={"scope": "llc", "timeframe": "full_year", "year": 2026}).json()
    assert ov_l["kpis"]["total_spend_usd"] == 60.0
    assert ov_l["kpis"]["baseline_spend_usd"] == 60.0

    # 3. Split-aware Transactions filtering & summary (total_count = parent count; sums = allocated child slice!)
    tx_llc = client.get("/api/transactions", params={"scope": "llc"}).json()
    assert tx_llc["total_count"] == 1
    assert tx_llc["transactions"][0]["id"] == costco["id"]
    assert tx_llc["summary"]["net_spend_usd"] == 60.0

    tx_groc = client.get("/api/transactions", params={"category_id": cats["groceries"]["id"]}).json()
    assert tx_groc["total_count"] == 1
    assert tx_groc["summary"]["net_spend_usd"] == 150.0

    tx_oo = client.get("/api/transactions", params={"only_one_off": "true"}).json()
    assert tx_oo["total_count"] == 1
    assert tx_oo["summary"]["net_spend_usd"] == 35.0

    # 4. CSV & Tax CSV exports expand splits with ZERO parent double-count
    csv_resp = client.get("/api/export", params={"format": "csv", "scope": "combined"})
    assert csv_resp.status_code == 200
    csv_rows = list(csv.DictReader(io.StringIO(csv_resp.text)))
    assert len(csv_rows) == 4  # 3 split legs + 1 unsplit dining row
    assert round(sum(-float(r["Amount USD"].lstrip("'")) for r in csv_rows), 2) == 345.0

    tax_resp = client.get("/api/export", params={"format": "tax_csv", "timeframe": "full_year", "year": 2026})
    assert tax_resp.status_code == 200
    assert "60.00" in tax_resp.text
    assert "245.00" not in tax_resp.text

    # 5. Advisor sanitized workspace writes split-expanded ledger with ZERO parent double-count
    ws_dir = tmp_path / "advisor_ws"
    db = app.state.db
    all_txs = db.list_transactions(user["id"], limit=1000)
    write_sanitized_advisor_workspace(
        ws_dir,
        overview=ov_all,
        accounts=db.list_accounts(user["id"]),
        categories=db.list_categories(user["id"]),
        rules=db.list_rules(user["id"]),
        all_transactions=all_txs,
        user_settings=db.get_settings(user["id"]),
        portfolio_context=None,
    )
    ws_rows = list(csv.DictReader((ws_dir / "transactions.csv").open(encoding="utf-8")))
    assert len(ws_rows) == 4
    assert round(sum(-float(r["amount_usd"]) for r in ws_rows), 2) == 345.0


def test_spending2_csv_reimport_dedup_preserves_split_parent_and_children(tmp_path: Path) -> None:
    """Re-uploading the exact same Chase CSV after splitting a transaction deduplicates cleanly with zero duplicate inserts."""
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client)

    acc = client.post(
        "/api/accounts",
        json={"name": "Chase Personal Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]
    cats = _cat_by_slug(client)

    csv_body = "\n".join(
        [
            "Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #",
            "DEBIT,04/12/2026,COSTCO WHSE #0421,-245.00,ACH_DEBIT,9755.00,",
        ]
    ).encode("utf-8")

    # Initial CSV import inserts 1 row
    imp1 = client.post(
        "/api/imports/csv",
        data={"account_id": acc["id"]},
        files=[("files", ("chase_apr.csv", csv_body, "text/csv"))],
    )
    assert imp1.status_code == 200
    assert imp1.json()["summary"]["rows_inserted"] == 1
    assert imp1.json()["summary"]["rows_duplicate"] == 0

    txs = client.get("/api/transactions").json()["transactions"]
    assert len(txs) == 1
    parent_id = txs[0]["id"]
    orig_fp = txs[0]["tx_fingerprint"]

    # Split the imported transaction 2 ways across Personal + LLC
    sp = client.put(
        f"/api/transactions/{parent_id}/splits",
        json={
            "splits": [
                {"category_id": cats["groceries"]["id"], "entity_scope": "personal", "flow_kind": "expense", "is_one_off": False, "amount_usd": -180.00, "memo": "Groceries"},
                {"category_id": cats["llc_software"]["id"], "entity_scope": "llc", "flow_kind": "expense", "is_one_off": False, "amount_usd": -65.00, "memo": "Office"},
            ]
        },
    )
    assert sp.status_code == 200
    assert sp.json()["transaction"]["tx_fingerprint"] == orig_fp

    # Re-upload exact same CSV — parent fingerprint matches so rows_inserted == 0 and splits survive intact!
    imp2 = client.post(
        "/api/imports/csv",
        data={"account_id": acc["id"]},
        files=[("files", ("chase_apr_overlap.csv", csv_body, "text/csv"))],
    )
    assert imp2.status_code == 200
    assert imp2.json()["summary"]["rows_inserted"] == 0
    assert imp2.json()["summary"]["rows_duplicate"] == 1

    txs_after = client.get("/api/transactions").json()["transactions"]
    assert len(txs_after) == 1
    assert txs_after[0]["is_split"] is True
    assert len(txs_after[0]["splits"]) == 2
    assert sorted(float(s["amount_usd"]) for s in txs_after[0]["splits"]) == [-180.0, -65.0]

    # Undoing the original CSV import cascades and removes child splits too
    imp_id = imp1.json()["imports"][0]["id"]
    assert client.delete(f"/api/imports/{imp_id}").status_code == 200
    assert client.get("/api/transactions").json()["transactions"] == []
    with app.state.db._conn() as conn:
        assert int(conn.execute("SELECT COUNT(*) FROM transaction_splits").fetchone()[0]) == 0


def test_spending2_internal_context_zero_double_counting_llc_property_tax_charitable(tmp_path: Path) -> None:
    """CRITICAL CROSS-APP INVARIANT: GET /internal/context emits split-expanded LLC, property-tax, and charitable slices while excluding the split parent row so Tax never double-counts."""
    cfg = replace(_make_settings(tmp_path), internal_context_token="bridge-secret-wave-b")
    app = create_spending_app(cfg)
    client = TestClient(app)
    _login(client, "alice@example.com")

    p_acc = client.post(
        "/api/accounts",
        json={"name": "Chase Personal", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]
    llc_acc = client.post(
        "/api/accounts",
        json={"name": "Studio LLC Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "llc"},
    ).json()["account"]
    cats = _cat_by_slug(client)

    # 1. Mixed Personal/LLC charge ($500): $300 Personal Groceries + $200 LLC Contractors
    tx_mixed = client.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2026-03-10",
            "merchant_name": "COSTCO BUSINESS CENTER",
            "amount_usd": -500.00,
            "flow_kind": "expense",
            "entity_scope": "personal",
            "category_id": cats["groceries"]["id"],
        },
    ).json()["transaction"]
    assert client.put(
        f"/api/transactions/{tx_mixed['id']}/splits",
        json={
            "splits": [
                {"category_id": cats["groceries"]["id"], "entity_scope": "personal", "flow_kind": "expense", "is_one_off": False, "amount_usd": -300.00, "memo": "Home groceries"},
                {"category_id": cats["llc_contractors"]["id"], "entity_scope": "llc", "flow_kind": "expense", "is_one_off": False, "amount_usd": -200.00, "memo": "Studio shoot supplies"},
            ]
        },
    ).status_code == 200

    # 2. County escrow / property-tax split ($4,000): $3,200 Property Tax (flow=tax) + $800 Home Insurance (flow=expense)
    tx_prop = client.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2026-04-02",
            "merchant_name": "COUNTY TAX COLLECTOR ESCROW",
            "amount_usd": -4000.00,
            "flow_kind": "tax",
            "entity_scope": "personal",
            "memo": "County property tax & insurance",
        },
    ).json()["transaction"]
    assert client.put(
        f"/api/transactions/{tx_prop['id']}/splits",
        json={
            "splits": [
                {"category_id": None, "entity_scope": "personal", "flow_kind": "tax", "is_one_off": False, "amount_usd": -3200.00, "memo": "County Property Tax H1"},
                {"category_id": cats["home"]["id"], "entity_scope": "personal", "flow_kind": "expense", "is_one_off": False, "amount_usd": -800.00, "memo": "Homeowners insurance escrow"},
            ]
        },
    ).status_code == 200

    # 3. Charitable gala ticket split ($1,000): $750 deductible Charity + $250 non-deductible Dining
    tx_gala = client.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2026-05-14",
            "merchant_name": "COMMUNITY FOUNDATION GALA",
            "amount_usd": -1000.00,
            "flow_kind": "expense",
            "entity_scope": "personal",
            "category_id": cats["giving"]["id"],
        },
    ).json()["transaction"]
    assert client.put(
        f"/api/transactions/{tx_gala['id']}/splits",
        json={
            "splits": [
                {"category_id": cats["giving"]["id"], "entity_scope": "personal", "flow_kind": "expense", "is_one_off": False, "amount_usd": -750.00, "memo": "Tax-deductible donation"},
                {"category_id": cats["dining"]["id"], "entity_scope": "personal", "flow_kind": "expense", "is_one_off": False, "amount_usd": -250.00, "memo": "Fair market value dinner"},
            ]
        },
    ).status_code == 200

    # 4. Unsplit LLC expense ($150) to confirm split + unsplit LLC expenses sum cleanly
    assert client.post(
        "/api/transactions",
        json={
            "account_id": llc_acc["id"],
            "tx_date": "2026-06-01",
            "merchant_name": "AWS CLOUD",
            "amount_usd": -150.00,
            "flow_kind": "expense",
            "entity_scope": "llc",
            "category_id": cats["llc_software"]["id"],
        },
    ).status_code == 200

    hdrs = {"Authorization": "Bearer bridge-secret-wave-b"}
    ctx = client.get("/internal/context", params={"email": "alice@example.com", "tax_year": 2026}, headers=hdrs)
    assert ctx.status_code == 200
    data = ctx.json()

    # LLC: $200 split leg + $150 unsplit = $350.00 exact (NO $500 parent leak or double-count)
    assert data["llc"]["gross_expenses_usd"] == 350.0
    assert data["llc"]["tx_count"] == 2

    # Property Tax: ONLY the $3,200 tax leg (NOT $4,000 parent, NOT $800 home-insurance sibling leg)
    assert data["property_tax_usd"] == 3200.0
    prop_items = [p for p in data["tax_payments"] if p["jurisdiction"] == "property"]
    assert len(prop_items) == 1
    assert prop_items[0]["amount_usd"] == 3200.0
    assert all(p["amount_usd"] != 4000.0 for p in data["tax_payments"])

    # Charitable Cash: ONLY the $750 charity leg (NOT $1,000 parent, NOT $250 dining sibling leg)
    assert data["charitable_cash_usd"] == 750.0

    # Personal baseline living spend: $300 Groceries + $800 Home + $750 Giving + $250 Dining = $2,100.00 exact
    assert data["personal_baseline_spend_usd"] == 2100.0
    assert data["tax_paid_usd"] == 3200.0


# ── SPENDING-3: Rule Preview, 4-Field Edit Regression & Manual Lock Release ───


def test_spending3_patch_rule_preserves_match_type_entity_scope_one_off_priority_regression(tmp_path: Path) -> None:
    """CRITICAL LATENT BUGFIX REGRESSION: PATCH /api/rules/{id} omitting match_type/entity_scope/is_one_off/priority MUST preserve all 4 values instead of silently resetting them."""
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client)
    cats = _cat_by_slug(client)

    created = client.post(
        "/api/rules",
        json={
            "pattern": r"^UBER\s+(TRIP|EATS)",
            "match_type": "regex",
            "account_scope": "personal",
            "clean_merchant": "Uber",
            "category_id": cats["llc_travel"]["id"],
            "flow_kind": "expense",
            "entity_scope": "llc",
            "is_one_off": True,
            "priority": 175,
            "apply_to_existing": False,
        },
    )
    assert created.status_code == 200
    rule = created.json()["rule"]
    assert rule["match_type"] == "regex"
    assert rule["entity_scope"] == "llc"
    assert rule["is_one_off"] is True
    assert rule["priority"] == 175

    # Partial PATCH omitting all 4 fields (exact payload old UI used to send) MUST preserve all 4!
    patched = client.patch(
        f"/api/rules/{rule['id']}",
        json={
            "pattern": r"^UBER\s+(TRIP|EATS)",
            "clean_merchant": "Uber Business",
            "account_scope": "personal",
            "flow_kind": "expense",
            "category_id": cats["llc_travel"]["id"],
            "apply_to_existing": False,
        },
    )
    assert patched.status_code == 200
    after = patched.json()["rule"]
    assert after["clean_merchant"] == "Uber Business"
    assert after["match_type"] == "regex"
    assert after["entity_scope"] == "llc"
    assert after["is_one_off"] is True
    assert after["priority"] == 175

    # Explicit update & clear of all 4 fields still works cleanly
    updated = client.patch(
        f"/api/rules/{rule['id']}",
        json={
            "pattern": "UBER BUSINESS",
            "match_type": "exact",
            "entity_scope": "",
            "is_one_off": False,
            "priority": 42,
            "apply_to_existing": False,
        },
    )
    assert updated.status_code == 200
    after2 = updated.json()["rule"]
    assert after2["match_type"] == "exact"
    assert after2["entity_scope"] == ""
    assert after2["is_one_off"] is False
    assert after2["priority"] == 42

    # Explicitly setting is_one_off to null ("Leave Unchanged") works
    cleared_oo = client.patch(
        f"/api/rules/{rule['id']}",
        json={"is_one_off": None, "apply_to_existing": False},
    )
    assert cleared_oo.status_code == 200
    assert cleared_oo.json()["rule"]["is_one_off"] is None

    # Out-of-range priority & ReDoS regex rejected
    assert client.patch(f"/api/rules/{rule['id']}", json={"priority": 0}).status_code == 422
    assert client.patch(f"/api/rules/{rule['id']}", json={"priority": 1000}).status_code == 422
    assert client.patch(
        f"/api/rules/{rule['id']}",
        json={"pattern": "(a+)+$", "match_type": "regex"},
    ).status_code == 400


def test_spending3_live_rule_preview_manual_lock_release_and_priority(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client)

    p_acc = client.post(
        "/api/accounts",
        json={"name": "Chase Personal", "institution": "Chase", "account_type": "credit_card", "entity_scope": "personal"},
    ).json()["account"]
    llc_acc = client.post(
        "/api/accounts",
        json={"name": "Chase LLC", "institution": "Chase", "account_type": "credit_card", "entity_scope": "llc"},
    ).json()["account"]
    cats = _cat_by_slug(client)

    # Import 3 unlocked + 1 locked + 1 split transactions via CSV so imported rows start unlocked (manual_lock=0)
    csv_body = "\n".join(
        [
            "Transaction Date,Post Date,Description,Category,Type,Amount,Memo",
            "04/01/2026,04/02/2026,ANTHROPIC API USAGE,Shopping,Sale,-40.00,",
            "04/05/2026,04/06/2026,ANTHROPIC CLAUDE PRO,Shopping,Sale,-20.00,",
            "04/08/2026,04/09/2026,ANTHROPIC ENTERPRISE,Shopping,Sale,-100.00,",
            "04/10/2026,04/11/2026,ANTHROPIC MIXED RECEIPT,Shopping,Sale,-80.00,",
            "04/12/2026,04/13/2026,WHOLE FOODS MARKET,Groceries,Sale,-95.00,",
        ]
    ).encode("utf-8")
    imp = client.post(
        "/api/imports/csv",
        data={"account_id": p_acc["id"]},
        files=[("files", ("chase_cc.csv", csv_body, "text/csv"))],
    )
    assert imp.status_code == 200
    assert imp.json()["summary"]["rows_inserted"] == 5

    # Also add one LLC row matching ANTHROPIC to test account_scope filtering
    csv_llc = "\n".join(
        [
            "Transaction Date,Post Date,Description,Category,Type,Amount,Memo",
            "04/14/2026,04/15/2026,ANTHROPIC API LLC,Shopping,Sale,-50.00,",
        ]
    ).encode("utf-8")
    assert client.post(
        "/api/imports/csv",
        data={"account_id": llc_acc["id"]},
        files=[("files", ("chase_llc_cc.csv", csv_llc, "text/csv"))],
    ).status_code == 200

    txs = client.get("/api/transactions", params={"scope": "combined"}).json()["transactions"]
    tx_by_desc = {t["raw_description"]: t for t in txs}

    # Manually edit ANTHROPIC ENTERPRISE so manual_lock becomes True
    ent_id = tx_by_desc["ANTHROPIC ENTERPRISE"]["id"]
    p_lock = client.patch(f"/api/transactions/{ent_id}", json={"category_id": cats["shopping"]["id"]})
    assert p_lock.status_code == 200
    assert p_lock.json()["transaction"]["manual_lock"] is True

    # Split ANTHROPIC MIXED RECEIPT so it's protected as a split parent
    mix_id = tx_by_desc["ANTHROPIC MIXED RECEIPT"]["id"]
    assert client.put(
        f"/api/transactions/{mix_id}/splits",
        json={
            "splits": [
                {"category_id": cats["shopping"]["id"], "entity_scope": "personal", "flow_kind": "expense", "amount_usd": -50.0},
                {"category_id": cats["llc_software"]["id"], "entity_scope": "llc", "flow_kind": "expense", "amount_usd": -30.0},
            ]
        },
    ).status_code == 200

    # 1. Invalid previews return valid=False cleanly without 500
    for bad_body in (
        {"pattern": "A", "match_type": "contains"},
        {"pattern": "ZELLE", "match_type": "contains"},
        {"pattern": "[unclosed", "match_type": "regex"},
        {"pattern": "(a+)+$", "match_type": "regex"},
    ):
        r_inv = client.post("/api/rules/preview", json=bad_body)
        assert r_inv.status_code == 200
        assert r_inv.json()["valid"] is False
        assert r_inv.json()["error"]

    # 2. Valid regex preview scoped to Personal accounts: matches 4 personal ANTHROPIC rows (2 unlocked, 1 manual_lock, 1 split)
    prev = client.post(
        "/api/rules/preview",
        json={
            "pattern": r"^ANTHROPIC\s+",
            "match_type": "regex",
            "account_scope": "personal",
            "clean_merchant": "Anthropic",
            "category_id": cats["llc_software"]["id"],
            "flow_kind": "expense",
            "entity_scope": "llc",
            "is_one_off": False,
            "priority": 150,
            "apply_to_existing": True,
        },
    )
    assert prev.status_code == 200
    pdata = prev.json()
    assert pdata["valid"] is True
    assert pdata["matched_count"] == 4
    assert pdata["matched_total_usd"] == 240.0
    assert pdata["unlocked_count"] == 2
    assert pdata["will_change_count"] == 2
    assert pdata["locked_count"] == 2
    assert len(pdata["locked_samples"]) == 2

    # Preview MUST be read-only (ANTHROPIC API USAGE is still uncategorized/personal)
    tx_check = {t["raw_description"]: t for t in client.get("/api/transactions", params={"scope": "combined"}).json()["transactions"]}
    assert tx_check["ANTHROPIC API USAGE"]["entity_scope"] == "personal"

    # 3. Release manual_lock via PATCH /api/transactions/{id} with {"manual_lock": false}
    r_unlock = client.patch(f"/api/transactions/{ent_id}", json={"manual_lock": False})
    assert r_unlock.status_code == 200
    assert r_unlock.json()["transaction"]["manual_lock"] is False

    # Re-preview now shows 3 unlocked/will_change and only 1 locked (the split parent)!
    prev2 = client.post(
        "/api/rules/preview",
        json={
            "pattern": r"^ANTHROPIC\s+",
            "match_type": "regex",
            "account_scope": "personal",
            "clean_merchant": "Anthropic",
            "category_id": cats["llc_software"]["id"],
            "flow_kind": "expense",
            "entity_scope": "llc",
            "priority": 150,
            "apply_to_existing": True,
        },
    ).json()
    assert prev2["unlocked_count"] == 3
    assert prev2["will_change_count"] == 3
    assert prev2["locked_count"] == 1

    # 4. Save rule and verify higher-priority tie-breaking + split parent preservation
    r_low = client.post(
        "/api/rules",
        json={
            "pattern": "ANTHROPIC",
            "match_type": "contains",
            "account_scope": "personal",
            "clean_merchant": "Anthropic Low",
            "category_id": cats["shopping"]["id"],
            "flow_kind": "expense",
            "priority": 50,
            "apply_to_existing": False,
        },
    )
    assert r_low.status_code == 200
    r_high = client.post(
        "/api/rules",
        json={
            "pattern": r"^ANTHROPIC\s+",
            "match_type": "regex",
            "account_scope": "personal",
            "clean_merchant": "Anthropic High",
            "category_id": cats["llc_software"]["id"],
            "flow_kind": "expense",
            "entity_scope": "llc",
            "priority": 200,
            "apply_to_existing": True,
        },
    )
    assert r_high.status_code == 200
    assert r_high.json()["reapplied_count"] >= 3

    tx_final = {t["raw_description"]: t for t in client.get("/api/transactions", params={"scope": "combined"}).json()["transactions"]}
    # All 3 unlocked personal ANTHROPIC rows received the high-priority rule's LLC override & category
    for desc in ("ANTHROPIC API USAGE", "ANTHROPIC CLAUDE PRO", "ANTHROPIC ENTERPRISE"):
        assert tx_final[desc]["merchant_name"] == "Anthropic High"
        assert tx_final[desc]["entity_scope"] == "llc"
        assert tx_final[desc]["category_id"] == cats["llc_software"]["id"]
    # Split parent row was NOT overwritten and retains its 2 split allocations!
    assert tx_final["ANTHROPIC MIXED RECEIPT"]["is_split"] is True
    assert len(tx_final["ANTHROPIC MIXED RECEIPT"]["splits"]) == 2
    assert tx_final["ANTHROPIC MIXED RECEIPT"]["merchant_name"] != "Anthropic High"

    # Frontend regression guard: dialogs.js must send all 4 fields & hit /api/rules/preview
    dialogs_js = (APP_DIR / "app" / "static" / "js" / "modals" / "dialogs.js").read_text(encoding="utf-8")
    assert "/api/rules/preview" in dialogs_js
    assert "match_type" in dialogs_js
    assert "entity_scope" in dialogs_js
    assert "is_one_off" in dialogs_js
    assert "priority" in dialogs_js
    assert "manual_lock: false" in dialogs_js
