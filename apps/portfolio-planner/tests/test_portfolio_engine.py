from __future__ import annotations

from datetime import date
from pathlib import Path

from app.db import Database
from app.portfolio_engine import (
    analyze_whatif_scenario,
    apply_completed_plan_as_interim_snapshots,
    compute_portfolio_overview,
    evaluate_wash_sale_risk,
    generate_rebalance_draft,
)
from app.privacy import parse_bond_metadata
from app.reminders import compute_review_status


def _seed_portfolio(tmp_path: Path) -> tuple[Database, str, dict[str, str]]:
    db = Database(tmp_path / "test.db")
    user = db.upsert_user(email="solo@example.com", name="Solo", picture="", role="admin")
    uid = user["id"]

    acc_tax = db.create_account(
        uid, name="Fidelity Brokerage", institution="Fidelity", account_mask="****1111", account_type="taxable_brokerage", tax_bucket="taxable"
    )
    acc_roth = db.create_account(
        uid, name="Fidelity Roth IRA", institution="Fidelity", account_mask="****2222", account_type="roth_ira", tax_bucket="tax_free"
    )
    acc_401k = db.create_account(
        uid, name="Vanguard 401k", institution="Vanguard", account_mask="****3333", account_type="401k", tax_bucket="tax_deferred"
    )

    # Heavily overweight US Equities (~73% vs 55% target), underweight Intl (~8% vs 20%) & Bonds (~7% vs 15%)
    db.create_snapshot(
        uid,
        account_id=acc_tax["id"],
        as_of_date="2026-12-01",
        holdings=[
            {"ticker": "VTI", "name": "Vanguard Total Stock Market ETF", "shares": 400, "price_usd": 300.0, "market_value_usd": 120000.0, "cost_basis_usd": 70000.0},
            {"ticker": "QQQ", "name": "Invesco QQQ Trust", "shares": 40, "price_usd": 500.0, "market_value_usd": 20000.0, "cost_basis_usd": 24000.0},  # Unrealized loss!
            {"ticker": "SPAXX", "name": "Fidelity Money Market", "shares": 10000, "price_usd": 1.0, "market_value_usd": 10000.0, "cost_basis_usd": 10000.0, "is_cash": True},
        ],
    )
    db.create_snapshot(
        uid,
        account_id=acc_roth["id"],
        as_of_date="2026-12-01",
        holdings=[
            {"ticker": "VTI", "name": "Vanguard Total Stock Market ETF", "shares": 100, "price_usd": 300.0, "market_value_usd": 30000.0, "cost_basis_usd": 18000.0},
            {"ticker": "VXUS", "name": "Vanguard Total International ETF", "shares": 250, "price_usd": 60.0, "market_value_usd": 15000.0, "cost_basis_usd": 14000.0},
        ],
    )
    db.create_snapshot(
        uid,
        account_id=acc_401k["id"],
        as_of_date="2026-12-01",
        holdings=[
            {"ticker": "VFIFX", "name": "Vanguard Target Retirement 2050", "shares": 400, "price_usd": 50.0, "market_value_usd": 20000.0},
            {"ticker": "BND", "name": "Vanguard Total Bond Market ETF", "shares": 200, "price_usd": 75.0, "market_value_usd": 15000.0},
        ],
    )
    return db, uid, {"tax": acc_tax["id"], "roth": acc_roth["id"], "401k": acc_401k["id"]}


def test_overview_lookthrough_drift_and_live_pricing(tmp_path: Path) -> None:
    db, uid, _ = _seed_portfolio(tmp_path)
    latest = db.get_latest_snapshots_per_account(uid)
    buckets = db.list_target_buckets(uid)
    policy = db.get_policy(uid)

    stmt_ov = compute_portfolio_overview(
        latest_account_snaps=latest,
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy,
        market_cache={},
        pricing_mode="statement",
    )
    assert stmt_ov["total_value_usd"] == 230000.0
    assert stmt_ov["drift_count"] >= 2

    by_slug = {b["slug"]: b for b in stmt_ov["leaf_allocations"]}
    # VFIFX ($20k) contributes 54% ($10.8k) US, 36% ($7.2k) Intl, 10% ($2k) Bonds!
    assert by_slug["us_equity"]["actual_usd"] == 180800.0
    assert by_slug["intl_equity"]["actual_usd"] == 22200.0
    assert by_slug["bonds"]["actual_usd"] == 17000.0
    assert by_slug["cash"]["actual_usd"] == 10000.0

    # Live pricing updates VTI (500 total shares * $320 = +$10,000 delta) while unquoted VFIFX falls back cleanly
    live_ov = compute_portfolio_overview(
        latest_account_snaps=latest,
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy,
        market_cache={"VTI": {"quote_price": 320.0, "quote_as_of": "2026-12-23T17:00:00Z"}},
        pricing_mode="live",
    )
    assert live_ov["total_value_usd"] == 240000.0
    assert live_ov["live_delta_usd"] == 10000.0
    assert live_ov["live_priced_count"] == 2


def test_rebalance_checklist_and_interim_snapshot(tmp_path: Path) -> None:
    db, uid, acc_ids = _seed_portfolio(tmp_path)

    # Save a manual/proposal execution checklist, check off Roth actions, and apply as interim snapshot
    saved = db.create_rebalance_plan(
        uid,
        title="Test Rebalance Checklist",
        mode="manual",
        new_cash_usd=0.0,
        min_trade_usd=250.0,
        pricing_mode="statement",
        summary={"notes": ["Manual Roth rebalance checklist."]},
        actions=[
            {
                "account_id": acc_ids["roth"],
                "account_name": "Fidelity Roth IRA",
                "institution": "Fidelity",
                "tax_bucket": "tax_free",
                "action": "sell",
                "ticker": "VTI",
                "target_ticker": "VXUS",
                "bucket_name": "US Equities",
                "amount_usd": 10000.0,
                "est_tax_usd": 0.0,
            },
            {
                "account_id": acc_ids["roth"],
                "account_name": "Fidelity Roth IRA",
                "institution": "Fidelity",
                "tax_bucket": "tax_free",
                "action": "buy",
                "ticker": "VXUS",
                "bucket_name": "International Equities",
                "amount_usd": 10000.0,
                "est_tax_usd": 0.0,
            },
        ],
    )
    for act in saved["actions"]:
        db.update_rebalance_action(uid, act["id"], {"is_completed": True})
    snaps = apply_completed_plan_as_interim_snapshots(db, uid, saved["id"])
    assert len(snaps) >= 1
    assert snaps[0]["source_type"] == "interim_rebalance"


def test_whatif_flyer_overlap_risk_and_stress_tests(tmp_path: Path) -> None:
    db, uid, acc_ids = _seed_portfolio(tmp_path)
    buckets = db.list_target_buckets(uid)
    policy = db.get_policy(uid)

    # Synthetic 30-week return series to verify deterministic numpy volatility & correlation math
    dates = [f"2026-01-{d:02d}" for d in range(1, 31)]
    vti_rets = [{"d": d, "r": 0.015 if i % 2 == 0 else -0.008} for i, d in enumerate(dates)]
    qqq_rets = [{"d": d, "r": 0.022 if i % 2 == 0 else -0.012} for i, d in enumerate(dates)]
    bnd_rets = [{"d": d, "r": -0.002 if i % 2 == 0 else 0.003} for i, d in enumerate(dates)]
    nvda_rets = [{"d": d, "r": 0.055 if i % 2 == 0 else -0.042} for i, d in enumerate(dates)]

    market_cache = {
        "VTI": {"quote_price": 300.0, "returns": vti_rets},
        "QQQ": {"quote_price": 500.0, "returns": qqq_rets},
        "BND": {"quote_price": 75.0, "returns": bnd_rets},
        "NVDA": {
            "quote_price": 100.0,
            "name": "NVIDIA Corporation",
            "sector": "Technology",
            "industry": "Semiconductors",
            "beta": 1.45,
            "annual_vol_pct": 48.5,
            "max_drawdown_pct": -54.0,
            "returns": nvda_rets,
        },
    }

    overview = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy,
        market_cache=market_cache,
        pricing_mode="statement",
    )

    res = analyze_whatif_scenario(
        overview=overview,
        target_buckets=buckets,
        policy=policy,
        market_cache=market_cache,
        ticker="NVDA",
        funding_source="new_cash",
        target_account_id=acc_ids["roth"],
        sizing_mode="pct_portfolio",
        sizing_value=2.0,
    )
    assert res["ticker"] == "NVDA"
    assert res["trade_pct_portfolio"] == 2.0
    assert res["est_shares"] is not None and res["est_shares"] > 40
    # Indirect overlap should catch NVDA inside VTI ($150k * 5.5%) and QQQ ($20k * 8.4%)
    assert res["overlap"]["indirect_etf_usd"] > 400.0
    assert len(res["overlap"]["indirect_sources"]) >= 2
    assert res["risk_metrics"]["available"] is True
    assert res["risk_metrics"]["portfolio_vol_after_pct"] > res["risk_metrics"]["portfolio_vol_before_pct"]
    assert res["risk_metrics"]["correlation_to_portfolio"] is not None
    # Stress tests include historical -54% drawdown and +100% doubling
    assert any("Historical Max Drawdown" in s["label"] for s in res["stress_tests"])
    assert any(s["move_pct"] == -50.0 and s["flyer_delta_usd"] < 0 for s in res["stress_tests"])
    assert any(s["move_pct"] == 100.0 and s["flyer_delta_usd"] > 0 for s in res["stress_tests"])


def test_review_status() -> None:
    policy = {"review_cadence": "quarterly", "last_reviewed_at": "2026-01-01"}
    status = compute_review_status(policy, [])
    assert status["cadence"] == "quarterly"
    assert status["status"] == "overdue"


def test_nested_buckets_parent_rollup(tmp_path: Path) -> None:
    db = Database(tmp_path / "nested.db")
    user = db.upsert_user(email="nested@example.com", name="Nested", picture="", role="admin")
    uid = user["id"]

    # Create nested hierarchy: Equities -> (US Large 45%, US Small 15%, Intl 20%) + Bonds 20%
    buckets = db.replace_target_buckets(
        uid,
        [
            {"slug": "equities", "name": "Equities", "target_pct": 80.0, "color": "#1c6b5e"},
            {"slug": "us_large", "parent_slug": "equities", "name": "US Large", "target_pct": 45.0, "proxy_tickers": ["VOO"], "color": "#1c6b5e"},
            {"slug": "us_small", "parent_slug": "equities", "name": "US Small", "target_pct": 15.0, "proxy_tickers": ["AVUV"], "color": "#2d8a7b"},
            {"slug": "intl_equity", "parent_slug": "equities", "name": "Intl Equity", "target_pct": 20.0, "proxy_tickers": ["VXUS"], "color": "#2f7da3"},
            {"slug": "bonds", "name": "Bonds", "target_pct": 20.0, "proxy_tickers": ["BND"], "color": "#7c65a9"},
        ],
    )
    by_slug = {b["slug"]: b["id"] for b in buckets}
    db.upsert_classification(uid, symbol_key="VOO", asset_kind="etf", splits=[{"bucket_id": by_slug["us_large"], "weight_pct": 100.0}])
    db.upsert_classification(uid, symbol_key="SPY", asset_kind="etf", splits=[{"bucket_id": by_slug["us_large"], "weight_pct": 100.0}])

    acc = db.create_account(uid, name="Taxable", institution="Fidelity", tax_bucket="taxable")
    db.create_snapshot(
        uid,
        account_id=acc["id"],
        as_of_date="2026-12-01",
        holdings=[
            {"ticker": "VOO", "name": "Vanguard S&P 500", "shares": 100, "price_usd": 500.0, "market_value_usd": 50000.0, "cost_basis_usd": 49000.0, "has_short_term_lots": True},
            {"ticker": "SPY", "name": "SPDR S&P 500", "shares": 100, "price_usd": 500.0, "market_value_usd": 50000.0, "cost_basis_usd": 45000.0, "has_short_term_lots": False},
        ],
    )
    ov = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications=db.list_classifications(uid),
        policy=db.get_policy(uid),
        market_cache={},
    )
    # Parent Equities bucket should roll up 100% actual vs 80% target
    parent_row = next(r for r in ov["allocations"] if r["slug"] == "equities")
    assert parent_row["is_leaf"] is False
    assert parent_row["actual_pct"] == 100.0
    assert parent_row["target_pct"] == 80.0


def test_legacy_carveout_daf_interim_and_carry_forward(tmp_path: Path) -> None:
    db = Database(tmp_path / "legacy_daf.db")
    user = db.upsert_user(email="legacy@example.com", name="Legacy", picture="", role="admin")
    uid = user["id"]
    buckets = db.list_target_buckets(uid)
    policy = db.get_policy(uid)
    assert policy["legacy_handling_mode"] == "carve_out"
    assert policy["whatif_basis"] == "core"

    acc = db.create_account(uid, name="Fidelity Taxable", institution="Fidelity", tax_bucket="taxable")
    # $500k concentrated low-basis GOOGL (Legacy + DAF Priority) + $100k Manageable Core
    db.create_snapshot(
        uid,
        account_id=acc["id"],
        as_of_date="2025-12-31",
        holdings=[
            {
                "ticker": "GOOGL",
                "name": "Alphabet Inc Class A",
                "shares": 2500,
                "price_usd": 200.0,
                "market_value_usd": 500000.0,
                "cost_basis_usd": 100000.0,
                "rebalance_policy": "attrition_only",
                "daf_priority": True,
            },
            {"ticker": "VTI", "name": "Vanguard Total Stock ETF", "shares": 250, "price_usd": 300.0, "market_value_usd": 75000.0, "cost_basis_usd": 55000.0},
            {"ticker": "VXUS", "name": "Vanguard Total Intl ETF", "shares": 250, "price_usd": 60.0, "market_value_usd": 15000.0, "cost_basis_usd": 14000.0},
            {"ticker": "BND", "name": "Vanguard Total Bond ETF", "shares": 133.33, "price_usd": 75.0, "market_value_usd": 10000.0, "cost_basis_usd": 10000.0},
        ],
    )

    # New statement snapshot does NOT explicitly pass rebalance_policy/daf_priority -> MUST carry forward!
    snap2 = db.create_snapshot(
        uid,
        account_id=acc["id"],
        as_of_date="2026-12-01",
        holdings=[
            {"ticker": "GOOGL", "name": "Alphabet Inc Class A", "shares": 2400, "price_usd": 200.0, "market_value_usd": 480000.0, "cost_basis_usd": 96000.0},
            {"ticker": "VTI", "name": "Vanguard Total Stock ETF", "shares": 300, "price_usd": 300.0, "market_value_usd": 90000.0, "cost_basis_usd": 65000.0},
            {"ticker": "VXUS", "name": "Vanguard Total Intl ETF", "shares": 250, "price_usd": 60.0, "market_value_usd": 15000.0, "cost_basis_usd": 14000.0},
            {"ticker": "BND", "name": "Vanguard Total Bond ETF", "shares": 200, "price_usd": 75.0, "market_value_usd": 15000.0, "cost_basis_usd": 15000.0},
        ],
    )
    googl_h = next(h for h in snap2["holdings"] if h["ticker"] == "GOOGL")
    assert googl_h["rebalance_policy"] == "attrition_only"
    assert googl_h["daf_priority"] is True

    ov = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy,
        market_cache={},
    )
    assert ov["total_value_usd"] == 600000.0
    assert ov["core_value_usd"] == 120000.0
    assert ov["legacy_value_usd"] == 480000.0
    assert ov["legacy_pct_of_total"] == 80.0
    # Attrition trend from 500/600 (83.33%) -> 480/600 (80.0%) = -3.33%
    assert ov["legacy_summary"]["attrition_delta_pct"] == -3.33
    # Core single-stock guardrail must NOT falsely breach on Legacy GOOGL!
    ss_gr = next(g for g in ov["guardrails"] if g["key"] == "single_stock")
    assert ss_gr["status"] == "pass"

    # Apply completed DAF donation as interim snapshot reduces GOOGL without adding cash!
    saved = db.create_rebalance_plan(
        uid,
        title="DAF Test",
        mode="manual",
        new_cash_usd=0.0,
        daf_gift_usd=20000.0,
        min_trade_usd=250.0,
        pricing_mode="statement",
        summary={"notes": ["Donate $20k GOOGL to DAF"]},
        actions=[
            {
                "account_id": acc["id"],
                "account_name": acc["name"],
                "institution": acc["institution"],
                "tax_bucket": "taxable",
                "action": "donate_daf",
                "ticker": "GOOGL",
                "target_ticker": "DAF",
                "bucket_name": "Legacy / DAF Gift",
                "amount_usd": 20000.0,
                "est_tax_usd": 0.0,
            }
        ],
    )
    db.update_rebalance_action(uid, saved["actions"][0]["id"], {"is_completed": True})
    snaps = apply_completed_plan_as_interim_snapshots(db, uid, saved["id"])
    googl_after = next(h for h in snaps[0]["holdings"] if h["ticker"] == "GOOGL")
    assert googl_after["market_value_usd"] == 460000.0
    assert not any(h["is_cash"] for h in snaps[0]["holdings"])

    # What-If Flyer Lab sizes NVDA against Manageable Core ($120k), NOT $600k total net worth!
    wif = analyze_whatif_scenario(
        overview=ov,
        target_buckets=buckets,
        policy=policy,
        market_cache={"NVDA": {"quote_price": 100.0, "sector": "Technology"}},
        ticker="NVDA",
        funding_source="new_cash",
        sizing_mode="pct_portfolio",
        sizing_value=2.0,
    )
    assert wif["whatif_basis"] == "core"
    assert wif["has_legacy_carveout"] is True
    assert 2000.0 < wif["trade_usd"] < 3000.0  # ~2% of $120k Core, NOT ~$12k!
    assert wif["trade_pct_portfolio"] == 2.0
    assert wif["trade_pct_total_net_worth"] < 0.5


def test_auto_rebalancing_account_included_in_totals_and_bucket_replace(tmp_path: Path) -> None:
    db = Database(tmp_path / "auto_rebal.db")
    user = db.upsert_user(email="schwab@example.com", name="Schwab User", picture="", role="admin")
    uid = user["id"]
    buckets = db.list_target_buckets(uid)
    policy = db.get_policy(uid)

    acc_manual = db.create_account(
        uid, name="Schwab Individual", institution="Charles Schwab", tax_bucket="taxable", is_auto_rebalancing=False
    )
    acc_auto = db.create_account(
        uid,
        name="Schwab Intelligent Portfolios",
        institution="Charles Schwab",
        tax_bucket="tax_deferred",
        is_auto_rebalancing=True,
    )
    assert acc_auto["is_auto_rebalancing"] is True

    # Auto-rebalancing IRA holds $100k heavily overweight VTI; manual taxable holds $50k VTI + $50k VXUS.
    db.create_snapshot(
        uid,
        account_id=acc_manual["id"],
        as_of_date="2026-12-01",
        holdings=[
            {"ticker": "VTI", "name": "Vanguard Total Stock", "shares": 200, "price_usd": 250.0, "market_value_usd": 50000.0, "cost_basis_usd": 40000.0},
            {"ticker": "VXUS", "name": "Vanguard Total Intl", "shares": 500, "price_usd": 100.0, "market_value_usd": 50000.0, "cost_basis_usd": 45000.0},
        ],
    )
    db.create_snapshot(
        uid,
        account_id=acc_auto["id"],
        as_of_date="2026-12-01",
        holdings=[
            {"ticker": "VTI", "name": "Vanguard Total Stock", "shares": 400, "price_usd": 250.0, "market_value_usd": 100000.0, "cost_basis_usd": 80000.0},
        ],
    )

    ov = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy,
        market_cache={},
    )
    # Auto-rebalancing account MUST be included in total/core value and US equity allocation ($150k / $200k = 75%)
    assert ov["total_value_usd"] == 200000.0
    assert ov["core_value_usd"] == 200000.0
    us_bucket = next(b for b in ov["leaf_allocations"] if b["slug"] == "us_equity")
    assert us_bucket["actual_usd"] == 150000.0
    assert us_bucket["actual_pct"] == 75.0

    # Replacing target buckets clears stale auto-classifications so granular sleeves take effect immediately
    default_bonds_id = next(b["id"] for b in buckets if b["slug"] == "bonds")
    db.upsert_classification(
        uid,
        symbol_key="SCHP",
        asset_kind="bond",
        splits=[{"bucket_id": default_bonds_id, "weight_pct": 100.0}],
        source="auto",
    )
    new_buckets = db.replace_target_buckets(
        uid,
        [
            {"slug": "equities", "name": "Equities", "target_pct": 70.0},
            {"slug": "us_equity", "parent_slug": "equities", "name": "US Equity", "target_pct": 70.0, "proxy_tickers": ["VTI"]},
            {"slug": "bonds", "name": "Bonds", "target_pct": 30.0},
            {"slug": "tips", "parent_slug": "bonds", "name": "TIPS", "target_pct": 30.0, "proxy_tickers": ["SCHP"]},
        ],
    )
    assert "SCHP" not in db.list_classifications(uid)
    assert any(b["slug"] == "tips" and b["parent_id"] for b in new_buckets)


def test_individual_bond_cusip_avoids_single_stock_breach(tmp_path: Path) -> None:
    db = Database(tmp_path / "cusip_bonds.db")
    user = db.upsert_user(email="bonds@example.com", name="Bonds User", picture="", role="admin")
    uid = user["id"]
    buckets = db.replace_target_buckets(
        uid,
        [
            {"slug": "equities", "name": "Equities", "target_pct": 70.0},
            {"slug": "us_large", "parent_slug": "equities", "name": "US Large Cap", "target_pct": 70.0, "proxy_tickers": ["SCHX"]},
            {"slug": "bonds", "name": "Bonds", "target_pct": 30.0},
            {"slug": "intermediate_treasuries", "parent_slug": "bonds", "name": "Intermediate-Term Treasuries", "target_pct": 30.0, "proxy_tickers": ["SCHR"]},
        ],
    )
    policy = db.get_policy(uid)
    acc = db.create_account(uid, name="Schwab IRA", institution="Charles Schwab", tax_bucket="tax_deferred")

    # Overweight Intermediate Treasuries (60% vs 30% target) split between individual CUSIP ($40k) & liquid ETF SCHR ($20k)
    db.create_snapshot(
        uid,
        account_id=acc["id"],
        as_of_date="2026-12-01",
        holdings=[
            {"ticker": "SCHX", "name": "Schwab US Large-Cap ETF", "shares": 800, "price_usd": 50.0, "market_value_usd": 40000.0},
            {"ticker": "91282C002", "name": "US TREASUR NT 3.5%09/32", "shares": 40000, "price_usd": 100.0, "market_value_usd": 40000.0},
            {"ticker": "SCHR", "name": "Schwab Intermediate-Term US Treasury ETF", "shares": 400, "price_usd": 50.0, "market_value_usd": 20000.0},
        ],
    )
    ov = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy,
        market_cache={},
    )
    # 91282C002 must NOT count as a single stock or quotable equity ticker
    assert ov["total_quoted_eligible"] == 2  # SCHX & SCHR only, not 91282C002
    ss_gr = next(g for g in ov["guardrails"] if g["key"] == "single_stock")
    assert ss_gr["status"] == "pass"


def test_bond_maturity_metadata_parsing_and_overview_fields(tmp_path: Path) -> None:
    as_of = date(2026, 12, 24)

    m1 = parse_bond_metadata("US TREASU NT 4.125%10/31/27", as_of=as_of)
    assert m1["maturity_date"] == "2027-10-31"
    assert m1["coupon_pct"] == 4.125
    assert m1["maturity_years"] is not None and 0.8 <= m1["maturity_years"] <= 0.9

    m2 = parse_bond_metadata("US TREASUR NT 3.5%09/32", as_of=as_of)
    assert m2["maturity_date"] == "2032-09-15"
    assert m2["coupon_pct"] == 3.5
    assert m2["maturity_years"] is not None and 5.5 <= m2["maturity_years"] <= 6.0

    m3 = parse_bond_metadata("US TREASU II 1.75%01/34", as_of=as_of)
    assert m3["maturity_date"] == "2034-01-15"
    assert m3["coupon_pct"] == 1.75

    m4 = parse_bond_metadata("US TREASURY BILL 0.00% 02/15/2027", as_of=as_of)
    assert m4["maturity_date"] == "2027-02-15"
    assert m4["coupon_pct"] == 0.0

    m5 = parse_bond_metadata("US TREASURY NOTE 4.25% 2028-05-15", as_of=as_of)
    assert m5["maturity_date"] == "2028-05-15"
    assert m5["coupon_pct"] == 4.25

    # Out-of-range day clamps to end of month instead of failing
    m6 = parse_bond_metadata("US TREASU NT 4.0%02/31/27", as_of=as_of)
    assert m6["maturity_date"] == "2027-02-28"
    assert m6["coupon_pct"] == 4.0

    # Non-dated ETF description returns None fields
    m_etf = parse_bond_metadata("Vanguard Total Bond Market ETF", as_of=as_of)
    assert m_etf == {"maturity_date": None, "maturity_years": None, "coupon_pct": None}

    # Verify compute_portfolio_overview attaches maturity fields ONLY to bond/CUSIP holdings
    db = Database(tmp_path / "bond_ladder.db")
    user = db.upsert_user(email="ladder@example.com", name="Ladder", picture="", role="admin")
    uid = user["id"]
    buckets = db.list_target_buckets(uid)
    policy = db.get_policy(uid)

    acc_tax = db.create_account(uid, name="Schwab Taxable", institution="Charles Schwab", tax_bucket="taxable")
    acc_ira = db.create_account(uid, name="Schwab IRA", institution="Charles Schwab", tax_bucket="tax_deferred")

    db.create_snapshot(
        uid,
        account_id=acc_tax["id"],
        as_of_date="2026-12-24",
        holdings=[
            {"ticker": "VTI", "name": "Vanguard Total Stock 500 01/30", "shares": 100, "price_usd": 300.0, "market_value_usd": 30000.0, "cost_basis_usd": 20000.0},
            {"ticker": "91282C001", "name": "US TREASU NT 4.125%10/31/27", "shares": 25000, "price_usd": 100.0, "market_value_usd": 25000.0, "cost_basis_usd": 24800.0},
            {"ticker": "912797AB1", "name": "US TREASURY BILL 0.00% 02/15/2027", "shares": 15000, "price_usd": 99.5, "market_value_usd": 14925.0, "cost_basis_usd": 14800.0},
        ],
    )
    db.create_snapshot(
        uid,
        account_id=acc_ira["id"],
        as_of_date="2026-12-24",
        holdings=[
            {"ticker": "91282C002", "name": "US TREASUR NT 3.5%09/32", "shares": 20000, "price_usd": 98.0, "market_value_usd": 19600.0, "cost_basis_usd": 19500.0},
            {"ticker": "BND", "name": "Vanguard Total Bond Market ETF", "shares": 100, "price_usd": 75.0, "market_value_usd": 7500.0},
        ],
    )

    ov = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy,
        market_cache={},
    )
    by_tkr = {h["ticker"]: h for h in ov["holdings"]}

    # Equity ETF never parses bond maturity metadata
    assert by_tkr["VTI"]["is_cusip"] is False
    assert by_tkr["VTI"]["maturity_date"] is None
    assert by_tkr["VTI"]["maturity_years"] is None
    assert by_tkr["VTI"]["coupon_pct"] is None

    # Undated bond ETF has None maturity fields
    assert by_tkr["BND"]["is_cusip"] is False
    assert by_tkr["BND"]["maturity_date"] is None
    assert by_tkr["BND"]["coupon_pct"] is None

    # Dated Treasury CUSIPs expose full parsed maturity & coupon metadata
    assert by_tkr["91282C001"]["is_cusip"] is True
    assert by_tkr["91282C001"]["maturity_date"] == "2027-10-31"
    assert by_tkr["91282C001"]["maturity_years"] is not None
    assert by_tkr["91282C001"]["coupon_pct"] == 4.125

    assert by_tkr["912797AB1"]["is_cusip"] is True
    assert by_tkr["912797AB1"]["maturity_date"] == "2027-02-15"
    assert by_tkr["912797AB1"]["coupon_pct"] == 0.0

    assert by_tkr["91282C002"]["is_cusip"] is True
    assert by_tkr["91282C002"]["maturity_date"] == "2032-09-15"
    assert by_tkr["91282C002"]["coupon_pct"] == 3.5

    # Asset-location tax_breakdown sums across taxable & tax_deferred bonds
    bonds_leaf = next(b for b in ov["leaf_allocations"] if b["slug"] == "bonds")
    assert bonds_leaf["tax_breakdown"]["taxable"] == 25000.0
    assert bonds_leaf["tax_breakdown"]["tax_deferred"] == 27100.0






def _checklist(db: Database, uid: str, account_id: str, actions: list[dict]) -> dict:
    return db.create_rebalance_plan(
        uid, title="Reconcile", mode="manual", new_cash_usd=0, min_trade_usd=0,
        pricing_mode="statement", summary={}, actions=[{"account_id": account_id, **act} for act in actions],
    )


def test_interim_snapshot_only_applies_newly_completed_actions(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    db, uid, ids = _seed_portfolio(tmp_path)
    plan = _checklist(db, uid, ids["tax"], [
        {"action": "donate_daf", "ticker": "QQQ", "amount_usd": 1000},
        {"action": "donate_daf", "ticker": "QQQ", "amount_usd": 2000},
    ])
    first, second = plan["actions"]
    db.update_rebalance_action(uid, first["id"], {"is_completed": True})

    def apply(day):
        return apply_completed_plan_as_interim_snapshots(db, uid, plan["id"], today=date(2026, 12, day))

    with ThreadPoolExecutor(max_workers=2) as pool:
        snaps = [s for result in pool.map(apply, [20, 20]) for s in result]
    assert [s["computed_total_usd"] for s in snaps] == [149000]
    assert db.get_rebalance_action(uid, first["id"])["interim_snapshot_id"] == snaps[0]["id"]
    assert apply(21) == []
    db.update_rebalance_action(uid, second["id"], {"is_completed": True})
    assert apply(21)[0]["computed_total_usd"] == 147000


def test_interim_sales_reject_missing_or_insufficient_lots_and_conserve_balance(tmp_path: Path) -> None:
    import pytest

    db, uid, ids = _seed_portfolio(tmp_path)
    for ticker, amount in (("MISSING", 2000), ("QQQ", 25000)):
        plan = _checklist(db, uid, ids["tax"], [
            {"action": "sell", "ticker": "VTI", "amount_usd": 500, "account_id": ids["roth"]},
            {"action": "sell", "ticker": ticker, "amount_usd": amount},
        ])
        for action in plan["actions"]:
            db.update_rebalance_action(uid, action["id"], {"is_completed": True})
        with pytest.raises(ValueError, match="Insufficient"):
            apply_completed_plan_as_interim_snapshots(db, uid, plan["id"], today=date(2026, 12, 20))
        assert len(db.list_snapshots(uid)) == 3
        assert not any(a["interim_snapshot_id"] for a in db.get_rebalance_plan(uid, plan["id"])["actions"])

    for amount in (5000, 15000):
        plan = _checklist(db, uid, ids["tax"], [{"action": "sell", "ticker": "QQQ", "amount_usd": amount}])
        db.update_rebalance_action(uid, plan["actions"][0]["id"], {"is_completed": True})
        snap = apply_completed_plan_as_interim_snapshots(db, uid, plan["id"], today=date(2026, 12, 20))[0]
        assert snap["computed_total_usd"] == 150000
    assert not any(h["ticker"] == "QQQ" for h in snap["holdings"])


def test_interim_manual_buy_falls_back_to_amount_without_fill_price(tmp_path: Path) -> None:
    for price, expected_shares in ((None, None), (300, 410)):
        db, uid, ids = _seed_portfolio(tmp_path / str(price))
        plan = _checklist(db, uid, ids["tax"], [
            {"action": "buy", "ticker": "VTI", "amount_usd": 3000, "est_price_usd": price},
        ])
        db.update_rebalance_action(uid, plan["actions"][0]["id"], {"is_completed": True})
        snap = apply_completed_plan_as_interim_snapshots(db, uid, plan["id"], today=date(2026, 12, 20))[0]
        assert next(h["shares"] for h in snap["holdings"] if h["ticker"] == "VTI") == expected_shares
        ov = compute_portfolio_overview(
            latest_account_snaps=db.get_latest_snapshots_per_account(uid), all_snapshots=db.list_snapshots(uid),
            target_buckets=db.list_target_buckets(uid), classifications={}, policy=db.get_policy(uid),
            market_cache={"VTI": {"quote_price": 300}}, pricing_mode="live",
        )
        assert ov["total_value_usd"] == 230000


def test_rebalance_draft_deploy_raise_tax_aware_and_wash_sale(tmp_path: Path) -> None:
    db, uid, ids = _seed_portfolio(tmp_path)
    # Add QQQ inside Roth IRA as well so selling QQQ at a taxable loss triggers cross-account IRA/Roth wash-sale warning
    db.create_snapshot(
        uid,
        account_id=ids["roth"],
        as_of_date="2026-12-02",
        holdings=[
            {"ticker": "VTI", "name": "Vanguard Total Stock Market ETF", "shares": 100, "price_usd": 300.0, "market_value_usd": 30000.0, "cost_basis_usd": 18000.0},
            {"ticker": "VXUS", "name": "Vanguard Total International ETF", "shares": 250, "price_usd": 60.0, "market_value_usd": 15000.0, "cost_basis_usd": 14000.0},
            {"ticker": "QQQ", "name": "Invesco QQQ Trust", "shares": 10, "price_usd": 500.0, "market_value_usd": 5000.0, "cost_basis_usd": 4500.0},
        ],
    )
    # Add an auto-rebalancing account (must count in drift, never receive manual orders)
    acc_auto = db.create_account(
        uid,
        name="Schwab Intelligent Portfolios",
        institution="Charles Schwab",
        account_type="traditional_ira",
        tax_bucket="tax_deferred",
        is_auto_rebalancing=True,
    )
    db.create_snapshot(
        uid,
        account_id=acc_auto["id"],
        as_of_date="2026-12-02",
        holdings=[
            {"ticker": "VTI", "name": "Vanguard Total Stock Market ETF", "shares": 100, "price_usd": 300.0, "market_value_usd": 30000.0},
        ],
    )
    # Add a legacy DAF-priority holding in taxable brokerage (protected from auto-sells, prioritized for DAF gifts)
    db.create_snapshot(
        uid,
        account_id=ids["tax"],
        as_of_date="2026-12-02",
        holdings=[
            {"ticker": "VTI", "name": "Vanguard Total Stock Market ETF", "shares": 400, "price_usd": 300.0, "market_value_usd": 120000.0, "cost_basis_usd": 70000.0},
            {"ticker": "QQQ", "name": "Invesco QQQ Trust", "shares": 40, "price_usd": 500.0, "market_value_usd": 20000.0, "cost_basis_usd": 24000.0},
            {"ticker": "GOOGL", "name": "Alphabet Inc", "shares": 200, "price_usd": 200.0, "market_value_usd": 40000.0, "cost_basis_usd": 8000.0, "rebalance_policy": "attrition_only", "daf_priority": True},
            {"ticker": "SPAXX", "name": "Fidelity Money Market", "shares": 20000, "price_usd": 1.0, "market_value_usd": 20000.0, "cost_basis_usd": 20000.0, "is_cash": True},
        ],
    )

    policy = db.get_policy(uid)
    buckets = db.list_target_buckets(uid)
    ov = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy,
        market_cache={},
    )
    ov["policy"] = policy

    # 1. Deploy Cash mode: $0 sells, $0 tax, directs new cash to underweight sleeves, computes zero_sell_cash_usd
    deploy = generate_rebalance_draft(overview=ov, mode="deploy_cash", new_cash_usd=10000.0)
    assert deploy["zero_sell_cash_usd"] > 0
    assert deploy["summary"]["total_sells_usd"] == 0.0
    assert deploy["summary"]["total_est_tax_usd"] == 0.0
    assert round(deploy["summary"]["total_buys_usd"], 2) == 10000.0
    assert all(a["action"] == "buy" for a in deploy["actions"])
    assert all(a["account_id"] != acc_auto["id"] for a in deploy["actions"])
    assert "Schwab Intelligent Portfolios" in deploy["excluded_auto_accounts"]
    # Proxy tickers from default buckets are used (e.g., VXUS / BND)
    assert any(a["ticker"] in {"VXUS", "BND"} for a in deploy["actions"])

    # 2. Deploy Cash + DAF gift prioritizes DAF-priority legacy GOOGL lot at $0 tax
    with_daf = generate_rebalance_draft(overview=ov, mode="deploy_cash", new_cash_usd=5000.0, daf_gift_usd=10000.0)
    daf_acts = [a for a in with_daf["actions"] if a["action"] == "donate_daf"]
    assert len(daf_acts) == 1
    assert daf_acts[0]["ticker"] == "GOOGL"
    assert daf_acts[0]["amount_usd"] == 10000.0
    assert daf_acts[0]["est_tax_usd"] == 0.0

    # 3. Raise Cash mode draws idle cash above target first, then sells taxable loss lot (QQQ) before appreciated VTI, flagging wash-sale
    raise_d = generate_rebalance_draft(overview=ov, mode="raise_cash", cash_withdraw_usd=25000.0)
    assert raise_d["summary"]["total_sells_usd"] == 25000.0
    assert raise_d["actions"][0]["ticker"] == "SPAXX"  # Excess cash drawn first
    qqq_sell = next((a for a in raise_d["actions"] if a["ticker"] == "QQQ"), None)
    assert qqq_sell is not None
    assert qqq_sell["est_tax_usd"] == 0.0
    assert qqq_sell["wash_sale_warning"] is True
    assert "wash-sale" in qqq_sell["tax_note"].lower()
    # Legacy GOOGL is never auto-sold
    assert not any(a["ticker"] == "GOOGL" and a["action"] == "sell" for a in raise_d["actions"])

    # 4. Full Tax-Aware mode uses tax-advantaged swaps & loss lots before appreciated taxable lots, reduces drift breaches
    full = generate_rebalance_draft(overview=ov, mode="full_tax_aware", new_cash_usd=2000.0)
    assert full["after_breaches"] <= full["before_breaches"]
    assert all(a["account_id"] != acc_auto["id"] for a in full["actions"])
    assert not any(a["ticker"] == "GOOGL" and a["action"] == "sell" for a in full["actions"])
    assert full["summary"]["wash_sale_count"] >= 1
    # Appreciated VTI sell in taxable incurs positive LTCG tax estimate
    vti_taxable_sells = [a for a in full["actions"] if a["action"] == "sell" and a["ticker"] == "VTI" and a["tax_bucket"] == "taxable"]
    if vti_taxable_sells:
        assert vti_taxable_sells[0]["est_tax_usd"] > 0.0

    # 5. Direct unit test of evaluate_wash_sale_risk()
    flagged, msg = evaluate_wash_sale_risk(
        ov["holdings"],
        {"action": "buy", "ticker": "QQQ", "tax_bucket": "tax_free"},
    )
    assert flagged is True
    assert "QQQ" in msg

    # 6. Empty portfolio returns clean zero draft
    empty_ov = {"total_value_usd": 0.0, "core_value_usd": 0.0, "accounts": [], "holdings": [], "leaf_allocations": [], "policy": policy}
    empty_draft = generate_rebalance_draft(overview=empty_ov, mode="deploy_cash", new_cash_usd=5000.0)
    assert empty_draft["actions"] == []
    assert empty_draft["zero_sell_cash_usd"] == 0.0


def test_portfolio_xray_fee_drag_lookthrough_stocks_and_reconciliation(tmp_path: Path) -> None:
    db, uid, ids = _seed_portfolio(tmp_path)
    # Add direct AAPL stock + an unreconciled reported_total_usd snapshot
    db.create_snapshot(
        uid,
        account_id=ids["tax"],
        as_of_date="2026-12-10",
        reported_total_usd=175000.0,  # Intentionally $5k higher than computed $170k -> reconciled=False
        holdings=[
            {"ticker": "VTI", "name": "Vanguard Total Stock Market ETF", "shares": 400, "price_usd": 300.0, "market_value_usd": 120000.0, "cost_basis_usd": 70000.0},
            {"ticker": "QQQ", "name": "Invesco QQQ Trust", "shares": 40, "price_usd": 500.0, "market_value_usd": 20000.0, "cost_basis_usd": 24000.0},
            {"ticker": "AAPL", "name": "Apple Inc.", "shares": 100, "price_usd": 200.0, "market_value_usd": 20000.0, "cost_basis_usd": 12000.0},
            {"ticker": "SPAXX", "name": "Fidelity Money Market", "shares": 10000, "price_usd": 1.0, "market_value_usd": 10000.0, "cost_basis_usd": 10000.0, "is_cash": True},
        ],
    )
    buckets = db.list_target_buckets(uid)
    us_bid = next(b["id"] for b in buckets if b["slug"] == "us_equity")
    # User overrides QQQ expense_ratio_pct to 0.35% (must beat fallback 0.20%)
    db.upsert_classification(
        uid,
        symbol_key="QQQ",
        asset_kind="etf",
        splits=[{"bucket_id": us_bid, "weight_pct": 100.0}],
        expense_ratio_pct=0.35,
    )

    ov = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications=db.list_classifications(uid),
        policy=db.get_policy(uid),
        market_cache={},
    )

    # PORTFOLIO-2: Fee Summary
    fee = ov["fee_summary"]
    assert fee["weighted_expense_ratio_pct"] > 0.0
    assert fee["annual_fee_usd"] > 0.0
    assert fee["er_coverage_pct"] == 100.0
    assert set(fee["compounded_drag"].keys()) == {"10", "20", "30"}
    assert fee["compounded_drag"]["30"]["vs_zero_usd"] > fee["compounded_drag"]["10"]["vs_zero_usd"]

    qqq_fee = next(r for r in fee["holdings"] if r["ticker"] == "QQQ")
    assert qqq_fee["expense_ratio_pct"] == 0.35
    assert qqq_fee["expense_ratio_source"] == "user"
    assert qqq_fee["annual_fee_usd"] == 70.0  # $20k * 0.35%
    vti_fee = next(r for r in fee["holdings"] if r["ticker"] == "VTI")
    assert vti_fee["expense_ratio_pct"] == 0.03
    assert vti_fee["expense_ratio_source"] == "fallback"
    aapl_fee = next(r for r in fee["holdings"] if r["ticker"] == "AAPL")
    assert aapl_fee["expense_ratio_pct"] == 0.0

    # PORTFOLIO-2: Look-Through Top Underlying Stocks (direct AAPL + indirect AAPL inside VTI & QQQ)
    stocks = ov["top_underlying_stocks"]
    aapl_xray = next(s for s in stocks if s["ticker"] == "AAPL")
    assert aapl_xray["direct_usd"] == 20000.0
    assert aapl_xray["indirect_usd"] > 5000.0  # Inside $150k VTI + $20k QQQ + VFIFX
    assert aapl_xray["effective_usd"] == round(aapl_xray["direct_usd"] + aapl_xray["indirect_usd"], 2)
    assert aapl_xray["exceeds_single_stock_cap"] is True  # $20k / $250k = 8% > 2.5% policy cap
    assert any(src.startswith("Direct") for src in aapl_xray["sources"])
    assert any(src.startswith("VTI") for src in aapl_xray["sources"])

    # PORTFOLIO-3: Account reconciliation fields surfaced on overview accounts
    tax_acc = next(a for a in ov["accounts"] if a["id"] == ids["tax"])
    assert tax_acc["reconciled"] is False
    assert tax_acc["reported_total_usd"] == 175000.0
    assert tax_acc["reconciliation_diff_usd"] == -5000.0


def test_whatif_basis_derived_from_legacy_mode_and_excludes_legacy_under_carveout(tmp_path: Path) -> None:
    """PORTFOLIO-1: What-If basis derives strictly from legacy_handling_mode; allocations sum to 100% and sector % rises."""
    db = Database(tmp_path / "whatif_basis.db")
    user = db.upsert_user(email="wif@example.com", name="Wif", picture="", role="admin")
    uid = user["id"]
    buckets = db.list_target_buckets(uid)

    acc_tax = db.create_account(uid, name="Taxable", institution="Fidelity", tax_bucket="taxable")
    acc_roth = db.create_account(uid, name="Roth IRA", institution="Fidelity", tax_bucket="tax_free")

    # Legacy sleeve ($400k: $300k NVDA + $100k VTI) + Manageable Core ($100k: $60k VTI + $25k VXUS + $15k BND)
    snap_tax = db.create_snapshot(
        uid,
        account_id=acc_tax["id"],
        as_of_date="2026-12-20",
        holdings=[
            {
                "ticker": "NVDA",
                "name": "NVIDIA Corporation",
                "shares": 3000,
                "price_usd": 100.0,
                "market_value_usd": 300000.0,
                "cost_basis_usd": 30000.0,
                "rebalance_policy": "attrition_only",
                "daf_priority": True,
            },
            {
                "ticker": "VTI",
                "name": "Legacy VTI Lot",
                "shares": 333.33,
                "price_usd": 300.0,
                "market_value_usd": 100000.0,
                "cost_basis_usd": 40000.0,
                "rebalance_policy": "attrition_only",
            },
            {
                "ticker": "VXUS",
                "name": "Vanguard Total Intl ETF",
                "shares": 416.67,
                "price_usd": 60.0,
                "market_value_usd": 25000.0,
                "cost_basis_usd": 22000.0,
            },
            {
                "ticker": "BND",
                "name": "Vanguard Total Bond ETF",
                "shares": 200,
                "price_usd": 75.0,
                "market_value_usd": 15000.0,
                "cost_basis_usd": 15000.0,
            },
        ],
    )
    db.create_snapshot(
        uid,
        account_id=acc_roth["id"],
        as_of_date="2026-12-20",
        holdings=[
            {
                "ticker": "VTI",
                "name": "Vanguard Total Stock ETF",
                "shares": 200,
                "price_usd": 300.0,
                "market_value_usd": 60000.0,
                "cost_basis_usd": 45000.0,
            },
        ],
    )
    legacy_nvda_id = next(h["id"] for h in snap_tax["holdings"] if h["ticker"] == "NVDA")

    market_cache = {
        "NVDA": {"quote_price": 100.0, "name": "NVIDIA Corporation", "sector": "Technology", "industry": "Semiconductors"},
    }

    # 1. Conflicting DB row: legacy_handling_mode="carve_out" with stale whatif_basis="total"
    #    What-If MUST ignore stale whatif_basis and stay strictly on Core basis.
    policy_carve = db.update_policy(uid, {"legacy_handling_mode": "carve_out", "whatif_basis": "total"})
    ov_carve = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy_carve,
        market_cache=market_cache,
    )
    wif_carve = analyze_whatif_scenario(
        overview=ov_carve,
        target_buckets=buckets,
        policy=policy_carve,
        market_cache=market_cache,
        ticker="NVDA",
        funding_source="new_cash",
        target_account_id=acc_roth["id"],
        sizing_mode="pct_portfolio",
        sizing_value=2.0,
    )
    assert wif_carve["whatif_basis"] == "core"
    assert wif_carve["has_legacy_carveout"] is True
    # 2% of $100k Core (+ new cash) ~= $2,040.82 (NOT ~2% of $500k Total Net Worth!)
    assert 2000.0 <= wif_carve["trade_usd"] <= 2100.0
    assert wif_carve["trade_pct_portfolio"] == 2.0
    # Total Net Worth % stays secondary metadata (~0.41%)
    assert 0.35 <= wif_carve["trade_pct_total_net_worth"] <= 0.45
    # Post-trade allocation percentages MUST sum cleanly to 100%
    after_sum = sum(row["after_pct"] for row in wif_carve["allocation_impact"])
    assert abs(after_sum - 100.0) <= 0.05, f"Expected ~100%, got {after_sum}"
    # Buying into Technology MUST raise Tech sector % (never make it drop!)
    assert wif_carve["overlap"]["sector_after_pct"] > wif_carve["overlap"]["sector_before_pct"]
    # Legacy NVDA ($300k) and Legacy VTI ($100k) MUST be excluded from direct_existing_usd and indirect_sources
    assert wif_carve["overlap"]["direct_existing_usd"] == 0.0
    assert len(wif_carve["overlap"]["indirect_sources"]) == 1
    assert wif_carve["overlap"]["indirect_sources"][0]["account_name"] == "Roth IRA"
    # Direct single-stock cap must NOT be falsely breached by carved-out Legacy NVDA
    ss_check = next(g for g in wif_carve["guardrails"] if g["key"] == "single_stock_cap")
    assert ss_check["after_pct"] == 2.0
    assert ss_check["status"] == "pass"

    # Attempting to trim a Legacy holding under carve_out must NOT subtract it from Core buckets
    wif_trim_legacy = analyze_whatif_scenario(
        overview=ov_carve,
        target_buckets=buckets,
        policy=policy_carve,
        market_cache=market_cache,
        ticker="AAPL",
        funding_source="trim_holding",
        trim_holding_id=legacy_nvda_id,
        sizing_mode="usd",
        sizing_value=5000.0,
    )
    assert "Select a holding to trim" in wif_trim_legacy["funding_note"]

    # 2. Switch to legacy_handling_mode="include_no_sell" (even with stale whatif_basis="core")
    #    What-If MUST derive Total basis so numerators & denominators stay aligned at 100%.
    policy_inc = db.update_policy(uid, {"legacy_handling_mode": "include_no_sell", "whatif_basis": "core"})
    ov_inc = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy_inc,
        market_cache=market_cache,
    )
    wif_inc = analyze_whatif_scenario(
        overview=ov_inc,
        target_buckets=buckets,
        policy=policy_inc,
        market_cache=market_cache,
        ticker="NVDA",
        funding_source="new_cash",
        target_account_id=acc_roth["id"],
        sizing_mode="pct_portfolio",
        sizing_value=2.0,
    )
    assert wif_inc["whatif_basis"] == "total"
    assert wif_inc["has_legacy_carveout"] is False
    assert wif_inc["overlap"]["direct_existing_usd"] == 300000.0
    after_sum_inc = sum(row["after_pct"] for row in wif_inc["allocation_impact"])
    assert abs(after_sum_inc - 100.0) <= 0.05, f"Expected ~100%, got {after_sum_inc}"
    assert wif_inc["overlap"]["sector_after_pct"] > wif_inc["overlap"]["sector_before_pct"]


def test_empty_portfolio_reports_neutral_empty_status_and_zero_drift(tmp_path: Path) -> None:
    db = Database(tmp_path / "empty_portfolio.db")
    user = db.upsert_user(email="empty@example.com", name="Empty User", picture="", role="member")
    uid = user["id"]
    buckets = db.list_target_buckets(uid)
    policy = db.get_policy(uid)

    ov = compute_portfolio_overview(
        latest_account_snaps=db.get_latest_snapshots_per_account(uid),
        all_snapshots=db.list_snapshots(uid),
        target_buckets=buckets,
        classifications={},
        policy=policy,
        market_cache={},
    )
    assert ov["total_value_usd"] == 0.0
    assert ov["allocation_base_usd"] == 0.0
    assert ov["drift_count"] == 0
    assert len(ov["leaf_allocations"]) > 0
    for row in ov["allocations"]:
        assert row["status"] == "empty"
        assert row["drift_pct"] == 0.0
        assert row["drift_usd"] == 0.0
        assert row["breached"] is False
