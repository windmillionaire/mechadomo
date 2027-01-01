"""Wave 1 consolidation tests for Spending Tracker (SPENDING-1..6, Import consolidation, dual-scope categorizer)."""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import date
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.analytics import compute_overview, compute_tax_payment_schedule
from app.config import Settings
from app.db import DEFAULT_CATEGORIES, new_id
from app.main import create_spending_app

APP_DIR = Path(__file__).resolve().parents[1]


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    return Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        spending_origin="http://testserver",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-wave1-consolidation",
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
        allowlist_file=None,
        **overrides,
    )


def _login(client: TestClient, email: str = "alice@example.com") -> dict[str, Any]:
    r = client.post("/api/auth/dev", json={"email": email})
    assert r.status_code == 200
    return r.json()["user"]


def _cat_by_slug(client: TestClient) -> dict[str, dict[str, Any]]:
    cats = client.get("/api/categories").json()["categories"]
    return {c["slug"]: c for c in cats}


# ── SPENDING-1: Scope-coherent Overview (Tax Schedule, Transfer Flows, Runway, Trend) ──


def test_spending1_scope_coherent_tax_schedule_and_transfer_flows() -> None:
    cats = [{**c, "id": new_id("cat")} for c in DEFAULT_CATEGORIES]
    cat_id = {c["slug"]: c["id"] for c in cats}
    accounts = [
        {"id": "a_p", "name": "Chase Personal", "entity_scope": "personal", "account_type": "checking", "archived": False},
        {"id": "a_l", "name": "Chase LLC", "entity_scope": "llc", "account_type": "checking", "archived": False},
        {"id": "a_b", "name": "Schwab Brokerage", "entity_scope": "personal", "account_type": "brokerage_cash", "archived": False},
    ]
    txs = [
        # Personal estimated tax ($6,000) & LLC CA FTB tax ($800)
        {
            "id": "tx_tax_p",
            "account_id": "a_p",
            "tx_date": "2026-04-14",
            "raw_description": "IRS USATAXPYMT",
            "merchant_name": "IRS",
            "merchant_key": "IRS",
            "amount_usd": -6000.0,
            "flow_kind": "tax",
            "entity_scope": "personal",
            "category_id": None,
            "is_one_off": False,
            "memo": "Q1 personal",
            "splits": [],
        },
        {
            "id": "tx_tax_l",
            "account_id": "a_l",
            "tx_date": "2026-04-15",
            "raw_description": "CA FTB LLC TAX 3522",
            "merchant_name": "CA FTB",
            "merchant_key": "CA FTB",
            "amount_usd": -800.0,
            "flow_kind": "tax",
            "entity_scope": "llc",
            "category_id": None,
            "is_one_off": False,
            "memo": "Q1 LLC franchise tax",
            "splits": [],
        },
        # Personal brokerage draw ($10,000 matched across brokerage + personal checking) & contribution ($2,000)
        {
            "id": "tx_sw_p1",
            "account_id": "a_b",
            "tx_date": "2026-04-01",
            "raw_description": "SCHWAB DRAW",
            "merchant_name": "Schwab",
            "merchant_key": "SCHWAB",
            "amount_usd": -10000.0,
            "flow_kind": "transfer",
            "transfer_subtype": "schwab_draw",
            "entity_scope": "personal",
            "category_id": None,
            "is_one_off": False,
            "splits": [],
        },
        {
            "id": "tx_sw_p2",
            "account_id": "a_p",
            "tx_date": "2026-04-02",
            "raw_description": "SCHWAB DRAW",
            "merchant_name": "Schwab",
            "merchant_key": "SCHWAB",
            "amount_usd": 10000.0,
            "flow_kind": "transfer",
            "transfer_subtype": "schwab_draw",
            "entity_scope": "personal",
            "category_id": None,
            "is_one_off": False,
            "splits": [],
        },
        {
            "id": "tx_sw_p_back",
            "account_id": "a_p",
            "tx_date": "2026-04-20",
            "raw_description": "TO SCHWAB BROKERAGE",
            "merchant_name": "Schwab",
            "merchant_key": "SCHWAB",
            "amount_usd": -2000.0,
            "flow_kind": "transfer",
            "transfer_subtype": "schwab_contribution",
            "entity_scope": "personal",
            "category_id": None,
            "is_one_off": False,
            "splits": [],
        },
        # Direct Brokerage -> LLC draw ($3,500)
        {
            "id": "tx_sw_l",
            "account_id": "a_l",
            "tx_date": "2026-04-05",
            "raw_description": "SCHWAB BROKERAGE TO LLC",
            "merchant_name": "Schwab Brokerage",
            "merchant_key": "SCHWAB BROKERAGE",
            "amount_usd": 3500.0,
            "flow_kind": "transfer",
            "transfer_subtype": "schwab_draw",
            "entity_scope": "llc",
            "category_id": None,
            "is_one_off": False,
            "splits": [],
        },
        # Baseline + one-off expenses
        {
            "id": "tx_exp_p",
            "account_id": "a_p",
            "tx_date": "2026-04-10",
            "raw_description": "WHOLE FOODS",
            "merchant_name": "Whole Foods",
            "merchant_key": "WHOLE FOODS",
            "amount_usd": -1000.0,
            "flow_kind": "expense",
            "entity_scope": "personal",
            "category_id": cat_id["groceries"],
            "is_one_off": False,
            "splits": [],
        },
        {
            "id": "tx_exp_l",
            "account_id": "a_l",
            "tx_date": "2026-04-11",
            "raw_description": "AWS",
            "merchant_name": "AWS",
            "merchant_key": "AWS",
            "amount_usd": -500.0,
            "flow_kind": "expense",
            "entity_scope": "llc",
            "category_id": cat_id["llc_software"],
            "is_one_off": False,
            "splits": [],
        },
    ]

    ov_comb = compute_overview(
        all_transactions=txs,
        accounts=accounts,
        categories=cats,
        user_settings={},
        scope="combined",
        timeframe="full_year",
        year=2026,
        today=date(2026, 4, 30),
    )
    ov_pers = compute_overview(
        all_transactions=txs,
        accounts=accounts,
        categories=cats,
        user_settings={},
        scope="personal",
        timeframe="full_year",
        year=2026,
        today=date(2026, 4, 30),
    )
    ov_llc = compute_overview(
        all_transactions=txs,
        accounts=accounts,
        categories=cats,
        user_settings={},
        scope="llc",
        timeframe="full_year",
        year=2026,
        today=date(2026, 4, 30),
    )

    # Tax schedule strictly matches Taxes Paid KPI under every scope
    assert ov_comb["kpis"]["taxes_usd"] == ov_comb["tax_schedule"]["net_usd"] == 6800.0
    assert ov_comb["tax_schedule"]["scope"] == "combined"

    assert ov_pers["kpis"]["taxes_usd"] == ov_pers["tax_schedule"]["net_usd"] == 6000.0
    assert ov_pers["tax_schedule"]["scope"] == "personal"
    assert len(ov_pers["tax_schedule"]["payments"]) == 1

    assert ov_llc["kpis"]["taxes_usd"] == ov_llc["tax_schedule"]["net_usd"] == 800.0
    assert ov_llc["tax_schedule"]["scope"] == "llc"
    assert len(ov_llc["tax_schedule"]["payments"]) == 1

    # Direct helper supports scope param too
    assert compute_tax_payment_schedule(txs, 2026, scope="llc")["paid_usd"] == 800.0
    assert compute_tax_payment_schedule(txs, 2026, scope="personal")["paid_usd"] == 6000.0

    # Net Brokerage Draw slices cleanly by scope without double-counting
    assert ov_comb["kpis"]["net_schwab_draw_usd"] == 11500.0  # (10000 - 2000) + 3500
    assert ov_pers["kpis"]["net_schwab_draw_usd"] == 8000.0   # 10000 - 2000
    assert ov_pers["kpis"]["schwab_draws_usd"] == 10000.0
    assert ov_pers["kpis"]["schwab_contributions_usd"] == 2000.0
    assert ov_llc["kpis"]["net_schwab_draw_usd"] == 3500.0
    assert ov_llc["kpis"]["schwab_draws_usd"] == 3500.0
    assert ov_llc["kpis"]["schwab_contributions_usd"] == 0.0


# ── SPENDING-3: Split Transactions in Recurring & Bulk Update ─────────────────


def test_spending3_recurring_uses_split_expanded_legs_per_scope_and_category() -> None:
    cats = [{**c, "id": new_id("cat")} for c in DEFAULT_CATEGORIES]
    cat_id = {c["slug"]: c["id"] for c in cats}
    accounts = [{"id": "a_p", "name": "Chase Personal", "entity_scope": "personal", "archived": False}]

    # 3 monthly Comcast bills ($100/mo) split $60 Personal Home + $40 LLC Software,
    # PLUS 3 monthly Landlord bills ($2,000/mo) split $1,800 Personal Housing + $200 Personal Home (same scope!)
    txs: list[dict[str, Any]] = []
    for idx, dt in enumerate(("2026-01-15", "2026-02-15", "2026-03-15"), start=1):
        txs.append(
            {
                "id": f"tx_isp_{idx}",
                "account_id": "a_p",
                "account_name": "Chase Personal",
                "tx_date": dt,
                "raw_description": "COMCAST FIBER",
                "merchant_name": "Comcast Fiber",
                "merchant_key": "COMCAST FIBER",
                "amount_usd": -100.0,
                "flow_kind": "expense",
                "entity_scope": "personal",
                "category_id": cat_id["home"],
                "is_one_off": False,
                "is_split": True,
                "splits": [
                    {
                        "id": f"spl_isp_p_{idx}",
                        "category_id": cat_id["home"],
                        "category_name": "Home",
                        "entity_scope": "personal",
                        "flow_kind": "expense",
                        "is_one_off": False,
                        "amount_usd": -60.0,
                        "memo": "Home internet",
                    },
                    {
                        "id": f"spl_isp_l_{idx}",
                        "category_id": cat_id["llc_software"],
                        "category_name": "Software & Services",
                        "entity_scope": "llc",
                        "flow_kind": "expense",
                        "is_one_off": False,
                        "amount_usd": -40.0,
                        "memo": "Office internet",
                    },
                ],
            }
        )
        txs.append(
            {
                "id": f"tx_rent_{idx}",
                "account_id": "a_p",
                "account_name": "Chase Personal",
                "tx_date": dt,
                "raw_description": "OAKWOOD LANDLORD",
                "merchant_name": "Oakwood Landlord",
                "merchant_key": "OAKWOOD LANDLORD",
                "amount_usd": -2000.0,
                "flow_kind": "expense",
                "entity_scope": "personal",
                "category_id": cat_id["housing"],
                "is_one_off": False,
                "is_split": True,
                "splits": [
                    {
                        "id": f"spl_r_h_{idx}",
                        "category_id": cat_id["housing"],
                        "category_name": "Housing",
                        "entity_scope": "personal",
                        "flow_kind": "expense",
                        "is_one_off": False,
                        "amount_usd": -1800.0,
                        "memo": "Base rent",
                    },
                    {
                        "id": f"spl_r_u_{idx}",
                        "category_id": cat_id["home"],
                        "category_name": "Home",
                        "entity_scope": "personal",
                        "flow_kind": "expense",
                        "is_one_off": False,
                        "amount_usd": -200.0,
                        "memo": "Utilities share",
                    },
                ],
            }
        )

    ov_comb = compute_overview(
        all_transactions=txs, accounts=accounts, categories=cats, user_settings={}, scope="combined", timeframe="12m", today=date(2026, 3, 20)
    )
    ov_pers = compute_overview(
        all_transactions=txs, accounts=accounts, categories=cats, user_settings={}, scope="personal", timeframe="12m", today=date(2026, 3, 20)
    )
    ov_llc = compute_overview(
        all_transactions=txs, accounts=accounts, categories=cats, user_settings={}, scope="llc", timeframe="12m", today=date(2026, 3, 20)
    )

    assert ov_comb["recurring"]["monthly_run_rate_usd"] == 2100.0
    assert ov_pers["recurring"]["monthly_run_rate_usd"] == 2060.0
    assert ov_llc["recurring"]["monthly_run_rate_usd"] == 40.0
    assert len(ov_llc["recurring"]["items"]) == 1
    assert ov_llc["recurring"]["items"][0]["merchant_key"] == "COMCAST FIBER"
    assert ov_llc["recurring"]["items"][0]["latest_amount_usd"] == 40.0


def test_spending3_bulk_update_skips_split_parents_and_reports_skipped_count(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client)
    cats = _cat_by_slug(client)

    acc = client.post(
        "/api/accounts",
        json={"name": "Chase Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]

    normal_tx = client.post(
        "/api/transactions",
        json={
            "account_id": acc["id"],
            "tx_date": "2026-04-10",
            "merchant_name": "TRADER JOES",
            "amount_usd": -75.0,
            "flow_kind": "expense",
            "entity_scope": "personal",
            "category_id": cats["shopping"]["id"],
        },
    ).json()["transaction"]

    split_tx = client.post(
        "/api/transactions",
        json={
            "account_id": acc["id"],
            "tx_date": "2026-04-11",
            "merchant_name": "TARGET MIXED",
            "amount_usd": -120.0,
            "flow_kind": "expense",
            "entity_scope": "personal",
            "category_id": cats["shopping"]["id"],
        },
    ).json()["transaction"]

    assert (
        client.put(
            f"/api/transactions/{split_tx['id']}/splits",
            json={
                "splits": [
                    {"category_id": cats["groceries"]["id"], "entity_scope": "personal", "flow_kind": "expense", "amount_usd": -80.0},
                    {"category_id": cats["llc_software"]["id"], "entity_scope": "llc", "flow_kind": "expense", "amount_usd": -40.0},
                ]
            },
        ).status_code
        == 200
    )

    # Bulk update containing both normal + split parent: updates only normal, skips split parent cleanly
    res = client.post(
        "/api/transactions/bulk-update",
        json={
            "tx_ids": [normal_tx["id"], split_tx["id"]],
            "category_id": cats["dining"]["id"],
            "is_one_off": True,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["updated_count"] == 1
    assert body["skipped_split_count"] == 1

    rows = {t["id"]: t for t in client.get("/api/transactions").json()["transactions"]}
    assert rows[normal_tx["id"]]["category_id"] == cats["dining"]["id"]
    assert rows[normal_tx["id"]]["is_one_off"] is True
    # Split parent row untouched!
    assert rows[split_tx["id"]]["category_id"] == cats["shopping"]["id"]
    assert rows[split_tx["id"]]["is_one_off"] is False
    assert len(rows[split_tx["id"]]["splits"]) == 2

    # Bulk update containing ONLY split parent returns 0 updated and 1 skipped
    res_only_split = client.post(
        "/api/transactions/bulk-update",
        json={"tx_ids": [split_tx["id"]], "flow_kind": "transfer"},
    )
    assert res_only_split.status_code == 200
    assert res_only_split.json() == {"updated_count": 0, "skipped_split_count": 1}


# ── SPENDING-4: Manual Transfer Auto-Reconciliation & Consolidated Re-apply ──


def test_spending4_manual_transfer_auto_reconciles_and_reconcile_route_removed(tmp_path: Path) -> None:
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

    # Import an unmatched LLC deposit first (e.g. generic electronic transfer)
    llc_csv = "\n".join(
        [
            "Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #",
            "CREDIT,04/12/2026,ELECTRONIC DEPOSIT FROM CHECKING,2500.00,ACH_CREDIT,5000.00,",
        ]
    ).encode("utf-8")
    assert (
        client.post(
            "/api/imports/csv",
            data={"account_id": llc_acc["id"]},
            files=[("files", ("llc.csv", llc_csv, "text/csv"))],
        ).status_code
        == 200
    )

    # Manually create the matching outflow transfer leg on Personal Checking -> auto-reconciles immediately!
    r_create = client.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2026-04-12",
            "merchant_name": "Transfer to LLC",
            "amount_usd": -2500.0,
            "flow_kind": "transfer",
            "entity_scope": "personal",
        },
    )
    assert r_create.status_code == 200
    created_tx = r_create.json()["transaction"]
    assert created_tx["flow_kind"] == "transfer"
    assert created_tx["transfer_subtype"] == "llc_funding"

    all_txs = client.get("/api/transactions", params={"scope": "combined"}).json()["transactions"]
    llc_leg = next(t for t in all_txs if t["account_id"] == llc_acc["id"])
    assert llc_leg["flow_kind"] == "transfer"
    assert llc_leg["transfer_subtype"] == "llc_funding"

    # Legacy duplicate endpoint removed; canonical /api/rules/reapply stays active
    assert client.post("/api/transfers/reconcile").status_code == 404
    r_reapply = client.post("/api/rules/reapply")
    assert r_reapply.status_code == 200
    assert "transfers" in r_reapply.json()


# ── SPENDING-5: Advisor Custom Range, Archived Accounts, Split CSV & Proposal Guards ──


def test_spending5_advisor_custom_range_archived_accounts_and_split_csv_and_proposals(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    user = _login(client)
    uid = user["id"]
    cats = _cat_by_slug(client)

    active_acc = client.post(
        "/api/accounts",
        json={"name": "Active Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]
    old_acc = client.post(
        "/api/accounts",
        json={"name": "Closed Card", "institution": "Chase", "account_type": "credit_card", "entity_scope": "personal"},
    ).json()["account"]

    # Create transactions in Feb 2025 (custom range) and Apr 2026 (outside custom range)
    feb_tx = client.post(
        "/api/transactions",
        json={
            "account_id": old_acc["id"],
            "tx_date": "2025-02-14",
            "merchant_name": "WINTER LODGE",
            "amount_usd": -450.0,
            "flow_kind": "expense",
            "entity_scope": "personal",
            "category_id": cats["travel"]["id"],
        },
    ).json()["transaction"]

    # Archive old_acc AFTER adding its historical transaction
    assert client.patch(f"/api/accounts/{old_acc['id']}", json={"archived": True}).status_code == 200

    split_parent = client.post(
        "/api/transactions",
        json={
            "account_id": active_acc["id"],
            "tx_date": "2026-04-10",
            "merchant_name": "COSTCO SPLIT",
            "amount_usd": -300.0,
            "flow_kind": "expense",
            "entity_scope": "personal",
            "category_id": cats["groceries"]["id"],
        },
    ).json()["transaction"]
    sp_res = client.put(
        f"/api/transactions/{split_parent['id']}/splits",
        json={
            "splits": [
                {"category_id": cats["groceries"]["id"], "entity_scope": "personal", "flow_kind": "expense", "amount_usd": -200.0, "memo": "Food"},
                {"category_id": cats["llc_software"]["id"], "entity_scope": "llc", "flow_kind": "expense", "amount_usd": -100.0, "memo": "Supplies"},
            ]
        },
    )
    assert sp_res.status_code == 200
    split_leg_id = f"{split_parent['id']}::split:{sp_res.json()['splits'][0]['id']}"

    unsplit_costco = client.post(
        "/api/transactions",
        json={
            "account_id": active_acc["id"],
            "tx_date": "2026-04-12",
            "merchant_name": "COSTCO SPLIT",
            "amount_usd": -90.0,
            "flow_kind": "expense",
            "entity_scope": "personal",
            "category_id": cats["shopping"]["id"],
        },
    ).json()["transaction"]

    captured: dict[str, Any] = {}

    async def fake_run_turn(**kwargs: Any):
        ws = Path(kwargs["workspace_dir"])
        captured["prompt"] = kwargs["prompt"]
        captured["state"] = json.loads((ws / "spending_state.json").read_text(encoding="utf-8"))
        captured["csv_rows"] = list(csv.DictReader(io.StringIO((ws / "transactions.csv").read_text(encoding="utf-8"))))
        yield {"type": "delta", "content": "Checked custom window."}
        yield {
            "type": "done",
            "content": "Checked custom window.",
            "conversation_id": "conv_w1",
            "usage": {"input_tokens": 10, "output_tokens": 5, "cached_tokens": 0},
            "steps": [],
            "model": "gemini-4-neon-high",
            "auth_mode": "subscription",
            "duration_seconds": 0.1,
        }

    app.state.runner.run_turn = fake_run_turn  # type: ignore[method-assign]

    resp = client.post(
        "/api/advisor/stream",
        json={
            "message": "Summarize my Feb 2025 trip.",
            "scope": "combined",
            "timeframe": "custom",
            "date_from": "2025-02-01",
            "date_to": "2025-02-28",
            "context": {"active_tab": "overview"},
        },
    )
    assert resp.status_code == 200

    # 1. Custom range preserved into compute_overview & prompt (NOT silently dropped to Trailing 12M!)
    ov_state = captured["state"]["overview"]
    assert ov_state["timeframe"] == "custom"
    assert ov_state["date_from"] == "2025-02-01"
    assert ov_state["date_to"] == "2025-02-28"
    assert ov_state["kpis"]["total_spend_usd"] == 450.0
    assert "2025-02-01 to 2025-02-28" in captured["prompt"]

    # 2. Archived accounts included with archived=True flag
    accts_by_id = {a["id"]: a for a in captured["state"]["accounts"]}
    assert old_acc["id"] in accts_by_id
    assert accts_by_id[old_acc["id"]]["archived"] is True
    assert accts_by_id[active_acc["id"]]["archived"] is False
    assert "[archived]" in captured["prompt"]

    # 3. transactions.csv includes is_split_child and parent_tx_id columns, and prompt documents Split modal rule
    csv_by_id = {r["id"]: r for r in captured["csv_rows"]}
    assert split_leg_id in csv_by_id
    assert csv_by_id[split_leg_id]["is_split_child"] == "1"
    assert csv_by_id[split_leg_id]["parent_tx_id"] == split_parent["id"]
    assert csv_by_id[feb_tx["id"]]["is_split_child"] == "0"
    assert "is_split_child" in captured["prompt"]
    assert "Split Transaction" in captured["prompt"]

    # 4. Proposals reject synthetic ::split: IDs (never false "Updated 0 transaction(s)" success)
    db = app.state.db
    thr = db.get_or_create_active_thread(uid)
    msg = db.add_chat_message(uid, thr["id"], role="assistant", content="Proposals")

    p_recat_split = db.create_chat_proposal(
        uid,
        thr["id"],
        msg["id"],
        action="recategorize_transactions",
        title="Recategorize split leg",
        summary="Attempt on synthetic split ID",
        payload={"tx_ids": [split_leg_id], "category_slug": "dining"},
    )
    r_bad_recat = client.post("/api/advisor/proposals/apply", json={"proposal_id": p_recat_split["id"]})
    assert r_bad_recat.status_code == 400
    assert "Split Transaction" in r_bad_recat.json()["detail"]

    p_flag_split = db.create_chat_proposal(
        uid,
        thr["id"],
        msg["id"],
        action="flag_one_offs",
        title="Flag split leg",
        summary="Attempt on synthetic split ID",
        payload={"tx_ids": [split_leg_id], "is_one_off": True},
    )
    r_bad_flag = client.post("/api/advisor/proposals/apply", json={"proposal_id": p_flag_split["id"]})
    assert r_bad_flag.status_code == 400

    # 5. merchant_keys bulk proposal skips split parent and updates ONLY the non-split row
    p_mkey = db.create_chat_proposal(
        uid,
        thr["id"],
        msg["id"],
        action="recategorize_transactions",
        title="Recategorize Costco",
        summary="Move Costco to dining",
        payload={"merchant_keys": [unsplit_costco["merchant_key"]], "category_slug": "dining"},
    )
    r_mkey = client.post("/api/advisor/proposals/apply", json={"proposal_id": p_mkey["id"]})
    assert r_mkey.status_code == 200
    assert "Updated 1 transaction(s)" in r_mkey.json()["detail"]
    assert "skipped 1 split row" in r_mkey.json()["detail"]

    tx_map = {t["id"]: t for t in client.get("/api/transactions").json()["transactions"]}
    assert tx_map[unsplit_costco["id"]]["category_id"] == cats["dining"]["id"]
    assert tx_map[split_parent["id"]]["category_id"] == cats["groceries"]["id"]


# ── Dual-Scope Categorizer Swarm Bugfix ───────────────────────────────────────


def test_categorizer_swarm_preserves_dual_scope_merchants(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client)

    p_acc = client.post(
        "/api/accounts",
        json={"name": "Personal Card", "institution": "Chase", "account_type": "credit_card", "entity_scope": "personal"},
    ).json()["account"]
    l_acc = client.post(
        "/api/accounts",
        json={"name": "LLC Card", "institution": "Chase", "account_type": "credit_card", "entity_scope": "llc"},
    ).json()["account"]

    # Same merchant_key ("CLOUDVENDOR") uncategorized in BOTH Personal and LLC scopes simultaneously!
    for acc_id, scope, amt in ((p_acc["id"], "personal", -35.0), (l_acc["id"], "llc", -140.0)):
        r = client.post(
            "/api/transactions",
            json={
                "account_id": acc_id,
                "tx_date": "2026-04-10",
                "merchant_name": "CLOUDVENDOR",
                "raw_description": "CLOUDVENDOR",
                "amount_usd": amt,
                "flow_kind": "expense",
                "entity_scope": scope,
                "category_id": None,
            },
        )
        assert r.status_code == 200

    async def fake_swarm(**_kwargs: Any):
        yield {
            "type": "done",
            "suggestions": [
                {
                    "merchant_key": "CLOUDVENDOR",
                    "entity_scope": "personal",
                    "clean_name": "CloudVendor Personal",
                    "flow_kind": "expense",
                    "category_slug": "entertainment",
                    "rule_pattern": "CLOUDVENDOR",
                    "save_rule": True,
                    "confidence": "high",
                    "reason": "Personal media plan",
                },
                {
                    "merchant_key": "CLOUDVENDOR",
                    "entity_scope": "llc",
                    "clean_name": "CloudVendor LLC",
                    "flow_kind": "expense",
                    "category_slug": "llc_software",
                    "rule_pattern": "CLOUDVENDOR",
                    "save_rule": True,
                    "confidence": "high",
                    "reason": "Business SaaS plan",
                },
            ],
            "errors": [],
            "duration_seconds": 0.2,
            "model": "gemini-helium-low",
            "usage": {},
        }

    app.state.runner.run_categorize_swarm = fake_swarm  # type: ignore[method-assign]

    r_swarm = client.post("/api/categorize/swarm")
    assert r_swarm.status_code == 200

    ov = client.get("/api/overview").json()
    sugs = ov["ai_suggestions"]
    by_pair = {(s["merchant_key"], s["entity_scope"]): s for s in sugs}
    assert ("CLOUDVENDOR", "personal") in by_pair
    assert ("CLOUDVENDOR", "llc") in by_pair
    assert by_pair[("CLOUDVENDOR", "personal")]["category_slug"] == "entertainment"
    assert by_pair[("CLOUDVENDOR", "llc")]["category_slug"] == "llc_software"
    assert by_pair[("CLOUDVENDOR", "personal")]["total_usd"] == 35.0
    assert by_pair[("CLOUDVENDOR", "llc")]["total_usd"] == 140.0


# ── SPENDING-6 & Frontend Consolidation Contracts ─────────────────────────────


def test_spending6_legacy_routes_removed_and_frontend_consolidation_contracts(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client)

    # Removed legacy routes return 404 (or 405 where POST/DELETE exists on sibling paths)
    assert client.get("/api/settings").status_code == 404
    assert client.patch("/api/settings", json={"llc_label": "X"}).status_code == 404
    assert client.get("/api/categorize/suggestions").status_code in {404, 405}
    assert client.get("/api/chat/thread").status_code == 404
    assert client.post("/api/chat/reset").status_code == 404
    assert client.post("/api/chat/stream", json={"message": "hi"}).status_code == 404
    assert client.post("/api/transfers/reconcile").status_code == 404

    # Active endpoints remain healthy
    assert client.post("/api/categorize/suggestions/clear").status_code == 200
    assert client.get("/api/advisor/threads").status_code == 200

    # Frontend DOM/CSS/JS verification across SPENDING-1..6 & Import Tab consolidation
    static_dir = APP_DIR / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    app_js = (static_dir / "app.js").read_text(encoding="utf-8")
    state_js = (static_dir / "js" / "state.js").read_text(encoding="utf-8")
    api_js = (static_dir / "js" / "api.js").read_text(encoding="utf-8")
    advisor_js = (static_dir / "js" / "advisor.js").read_text(encoding="utf-8")
    overview_js = (static_dir / "js" / "views" / "overview.js").read_text(encoding="utf-8")
    tx_js = (static_dir / "js" / "views" / "transactions.js").read_text(encoding="utf-8")
    triage_js = (static_dir / "js" / "views" / "triage.js").read_text(encoding="utf-8")
    settings_js = (static_dir / "js" / "views" / "settings.js").read_text(encoding="utf-8")

    # SPENDING-1 UI contracts
    assert 'state.scope !== "personal"' in overview_js
    assert 'state.scope === "llc"' in overview_js
    assert 'stackToggle.hidden = isSheet || state.scope !== "combined"' in overview_js
    assert "annLlcBase" in overview_js

    # SPENDING-2 UI contracts: single date source of truth + scope-filtered account dropdown
    assert 'id="tx-date-from"' not in html
    assert 'id="tx-date-to"' not in html
    assert "tx-date-from" not in tx_js
    assert "tx-date-to" not in tx_js
    assert 'state.timeframe = "full_year"' in overview_js
    assert "state.txFilters.account_id = \"\"" in app_js
    assert "scopedActive" in tx_js

    # SPENDING-3 UI contracts: split triage + bulk skipped toast
    assert "tx.is_split" in triage_js
    assert "Edit Split" in triage_js
    assert "openSplitDialog(tx)" in triage_js
    assert "skipped_split_count" in tx_js

    # SPENDING-4 UI contracts: single canonical Re-apply Rules & Transfers action
    assert 'id="match-transfers-btn"' not in html
    assert 'id="import-match-transfers-btn"' not in html
    assert 'id="rules-match-transfers-btn"' not in html
    assert "Re-apply Rules &amp; Transfers" in html
    assert "Match Transfers" not in tx_js

    # SPENDING-5 UI contract: advisor sends custom range dates
    assert "date_from: state.customFrom" in advisor_js
    assert "date_to: state.customTo" in advisor_js

    # SPENDING-6 UI contract: dead 3M mobile pager completely deleted
    assert 'id="ledger-mobile-pager"' not in html
    assert "ledgerMobOffset" not in state_js
    assert "ledgerMobOffset" not in overview_js
    assert ".ledger-mob-pager" not in css

    # Import Tab consolidation: unified Accounts & Statement Coverage + collapsed Recent Imports disclosure
    assert "Accounts &amp; Statement Coverage" in html
    assert 'id="accounts-list"' not in html
    assert 'id="statement-coverage-card"' in html
    assert 'id="open-add-account-btn"' in html
    assert 'id="import-history-disclosure"' in html
    imp_disc = re.search(r'<details[^>]+id="import-history-disclosure"[^>]*>(.*?)</details>', html, re.S)
    assert imp_disc is not None
    assert "tb-disclosure" in imp_disc.group(0)
    # Collapsed by default (no `open` attribute on opening tag)
    imp_open_tag = re.search(r'<details[^>]+id="import-history-disclosure"[^>]*>', html)
    assert imp_open_tag is not None and " open" not in imp_open_tag.group(0)
    # No heading tag inside <summary>
    imp_summary = re.search(r"<summary[^>]*>(.*?)</summary>", imp_disc.group(1), re.S)
    assert imp_summary is not None
    assert not re.search(r"<h[1-6]\b", imp_summary.group(1), re.I)
    assert 'id="import-history-count"' in imp_summary.group(1)
    assert 'id="import-history-latest"' in imp_summary.group(1)
    assert "openAccountDialog(fullAcc)" in settings_js
    assert "deleteAccountWithConfirm" in settings_js
    assert "txFilters.date_from" not in api_js
    assert "txFilters.date_to" not in api_js
    assert "date_from:" not in state_js
    assert "date_to:" not in state_js
