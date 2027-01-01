from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_spending_app
from app.prompts import build_advisor_prompt, extract_categorize_json, extract_proposals_from_response


def _make_settings(tmp_path: Path, allowlist_file: Path | None = None) -> Settings:
    return Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        spending_origin="http://testserver",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-1234567890abcdef",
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
        allowlist_file=allowlist_file,
    )


def _login(client: TestClient, email: str) -> dict:
    r = client.post("/api/auth/dev", json={"email": email})
    assert r.status_code == 200
    return r.json()["user"]


def test_healthz_csrf_isolation_and_live_allowlist_revocation(tmp_path: Path) -> None:
    al_file = tmp_path / "allowlist.json"
    al_file.write_text(json.dumps({"admins": ["alice@example.com"], "members": ["bob@example.com"]}), encoding="utf-8")

    app = create_spending_app(_make_settings(tmp_path, allowlist_file=al_file))
    c_alice = TestClient(app)
    c_bob = TestClient(app)

    assert c_alice.get("/healthz").json() == {"ok": True, "app": "spending"}
    assert c_alice.get("/api/overview").status_code == 401

    _login(c_alice, "alice@example.com")
    _login(c_bob, "bob@example.com")

    # Cross-origin POST blocked
    r_csrf = c_alice.post("/api/accounts", json={"name": "Bad"}, headers={"Origin": "https://evil.example"})
    assert r_csrf.status_code == 403

    # Alice creates an account; Bob must NEVER see it
    r_acc = c_alice.post("/api/accounts", json={"name": "Alice Chase", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"})
    assert r_acc.status_code == 200
    assert len(c_alice.get("/api/accounts").json()["accounts"]) == 1
    assert len(c_bob.get("/api/accounts").json()["accounts"]) == 0

    # Live allowlist revocation immediately blocks Bob
    al_file.write_text(json.dumps({"admins": ["alice@example.com"], "members": []}), encoding="utf-8")
    assert c_bob.get("/api/overview").status_code == 403


def test_csv_import_dedup_rules_categorize_apply_and_triage(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client, "alice@example.com")

    acc = client.post(
        "/api/accounts",
        json={"name": "Hobby LLC Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "llc"},
    ).json()["account"]

    csv_body = "\n".join(
        [
            "Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #",
            "DEBIT,04/01/2026,ORIG CO NAME:NORTHSTAR LABS CONSULTING,-1800.00,ACH_DEBIT,12000.00,",
            "DEBIT,04/15/2026,ORIG CO NAME:NORTHSTAR LABS CONSULTING,-1800.00,ACH_DEBIT,10200.00,",
            "DEBIT,04/20/2026,ORIG CO NAME:GITHUB INC,-44.00,ACH_DEBIT,10156.00,",
        ]
    ).encode("utf-8")

    # First upload inserts 3 rows
    r1 = client.post(
        "/api/imports/csv",
        data={"account_id": acc["id"]},
        files=[("files", ("llc_apr.csv", csv_body, "text/csv"))],
    )
    assert r1.status_code == 200
    s1 = r1.json()["summary"]
    assert s1["rows_inserted"] == 3
    assert s1["rows_duplicate"] == 0
    assert s1["uncategorized_merchant_groups"] == 1  # NORTHSTAR LABS CONSULTING

    # Re-uploading overlapping CSV deduplicates all 3 rows cleanly
    r2 = client.post(
        "/api/imports/csv",
        data={"account_id": acc["id"]},
        files=[("files", ("llc_apr_overlap.csv", csv_body, "text/csv"))],
    )
    assert r2.status_code == 200
    assert r2.json()["summary"]["rows_inserted"] == 0
    assert r2.json()["summary"]["rows_duplicate"] == 3

    # Unknown preview sees NORTHSTAR LABS CONSULTING (2 txs, $3600)
    unk = client.get("/api/categorize/unknowns").json()
    assert unk["total_groups"] == 1
    mkey = unk["merchant_groups"][0]["merchant_key"]
    assert unk["merchant_groups"][0]["total_usd"] == 3600.0

    # Exact merchant_key filter returns ONLY the exact 2 uncategorized rows (not substring matches)
    exact_rows = client.get(
        "/api/transactions",
        params={"merchant_key": mkey, "scope": "llc", "only_uncategorized": "true"},
    ).json()["transactions"]
    assert len(exact_rows) == 2
    assert all(r["merchant_key"] == mkey for r in exact_rows)

    # Applying AI categorizer suggestion updates both rows and saves a reusable rule
    ap = client.post(
        "/api/categorize/apply",
        json={
            "items": [
                {
                    "merchant_key": mkey,
                    "clean_name": "Northstar Labs",
                    "flow_kind": "expense",
                    "category_slug": "llc_contractors",
                    "entity_scope": "llc",
                    "rule_pattern": "NORTHSTAR LABS",
                    "save_rule": True,
                }
            ]
        },
    )
    assert ap.status_code == 200
    assert ap.json()["rules_saved"] == 1
    assert ap.json()["transactions_updated"] == 2
    assert client.get("/api/categorize/unknowns").json()["total_groups"] == 0

    # Unsafe generic rail/check patterns must be rejected from merchant_rules
    r_bad_rule = client.post("/api/rules", json={"pattern": "CHECK PAID", "flow_kind": "expense"})
    assert r_bad_rule.status_code == 400
    r_bad_apply = client.post(
        "/api/categorize/apply",
        json={
            "items": [
                {
                    "merchant_key": "CHECK 1009",
                    "clean_name": "Check #1009",
                    "flow_kind": "expense",
                    "category_slug": "transport",
                    "entity_scope": "personal",
                    "rule_pattern": "CHECK PAID",
                    "save_rule": True,
                }
            ]
        },
    )
    assert r_bad_apply.status_code == 200
    assert r_bad_apply.json()["rules_saved"] == 0

    # Persistent AI suggestions survive reload, prune selectively on apply, and support dismiss
    db = app.state.db
    user_id = client.get("/api/me").json()["user"]["id"]
    saved = db.upsert_ai_suggestions(
        user_id,
        [
            {
                "merchant_key": "STAYING VENDOR",
                "entity_scope": "llc",
                "sample_description": "ORIG CO NAME:STAYING VENDOR",
                "tx_count": 1,
                "total_usd": 450.0,
                "clean_name": "Staying Vendor",
                "flow_kind": "expense",
                "category_slug": "llc_other",
                "category_name": "LLC Other",
                "rule_pattern": "STAYING VENDOR",
                "save_rule": True,
                "confidence": "medium",
                "reason": "Test saved suggestion",
            }
        ],
    )
    assert len(saved) == 1
    ov_with_sug = client.get("/api/overview").json()
    assert len(ov_with_sug["ai_suggestions"]) == 1
    assert ov_with_sug["ai_suggestions"][0]["merchant_key"] == "STAYING VENDOR"
    assert client.delete(f"/api/categorize/suggestions/{saved[0]['id']}").status_code == 200
    assert client.get("/api/overview").json()["ai_suggestions"] == []


def test_demo_seed_proposals_and_advisor_prompt_with_portfolio_bridge(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client, "alice@example.com")

    assert client.post("/api/demo/seed").status_code == 200
    ov = client.get("/api/overview", params={"scope": "combined", "timeframe": "12m"}).json()
    assert ov["is_sample_data"] is True
    assert ov["kpis"]["taxes_usd"] == 11500.0
    assert ov["kpis"]["one_off_spend_usd"] == 8400.0
    assert ov["kpis"]["net_schwab_draw_usd"] == 72000.0  # 6 months * $12k, deduped across Chase + Schwab!
    assert ov["kpis"]["net_llc_funding_usd"] == 25200.0  # 6 months * $4.2k, deduped across Personal + LLC!

    # Test advisor prompt renders live Portfolio Planner withdrawal rates & runway
    fake_portfolio = {
        "found": True,
        "as_of_date": "2026-12-01",
        "is_sample_portfolio": False,
        "total_investable_usd": 4000000.0,
        "core_investable_usd": 3500000.0,
        "legacy_value_usd": 500000.0,
        "fixed_income_and_cash_usd": 800000.0,
        "tax_buckets": [{"key": "taxable", "label": "Taxable", "value_usd": 2500000.0, "pct": 62.5}],
        "leaf_allocations": [{"slug": "us_equity", "name": "US Equities", "actual_usd": 2400000.0, "actual_pct": 60.0, "target_pct": 60.0, "drift_pct": 0.0}],
        "life_context": {
            "current_age": 50,
            "annual_spending_usd": 140000.0,
            "other_annual_income_usd": 0.0,
            "outside_assets": [],
            "net_outside_equity_usd": 900000.0,
            "combined_net_worth_usd": 4900000.0,
            "ips_notes": "Hold 5+ years of bonds.",
        },
    }
    prompt = build_advisor_prompt(
        user_message="Can I afford the LLC hobby long-term?",
        overview=ov,
        all_time_overview=ov,
        accounts=ov["accounts"],
        categories=ov["categories_master"],
        user_settings=ov["settings"],
        portfolio_context=fake_portfolio,
        client_context={"active_tab": "overview"},
    )
    assert "Live Portfolio Planner Context" in prompt
    assert "Personal Baseline only" in prompt
    assert "Personal Baseline + LLC" in prompt
    assert "FI+Cash runway" in prompt

    # Proposal extraction + apply (update_life_notes & create_rule)
    raw_reply = """Here are two quick cleanups:
```spending-proposal
{
  "proposal_type": "update_life_notes",
  "title": "Save LLC Sunset Note",
  "summary": "Append note that LLC hobby runs for 5 more years.",
  "payload": {"mode": "append", "notes": "- Plan to evaluate LLC hobby budget after 2030."}
}
```
"""
    clean_md, props = extract_proposals_from_response(raw_reply)
    assert "spending-proposal" not in clean_md
    assert len(props) == 1

    # Verify categorize JSON extraction helper
    cat_arr = extract_categorize_json(
        '```json\n[{"merchant_key": "ACME", "category_slug": "shopping", "confidence": "high"}]\n```'
    )
    assert len(cat_arr) == 1 and cat_arr[0]["merchant_key"] == "ACME"

    # Save proposal in DB and apply via endpoint
    db = app.state.db
    user_id = client.get("/api/me").json()["user"]["id"]
    thr = db.get_or_create_active_thread(user_id)
    msg = db.add_chat_message(user_id, thr["id"], role="assistant", content=clean_md)
    saved = db.create_chat_proposal(user_id, thr["id"], msg["id"], **props[0])
    r_ap = client.post("/api/advisor/proposals/apply", json={"proposal_id": saved["id"]})
    assert r_ap.status_code == 200
    assert r_ap.json()["proposal"]["status"] == "applied"
    assert "evaluate LLC hobby budget after 2030" in client.get("/api/suite/settings").json()["app"]["ai_notes"]["value"]

    # Verify server-side sorting (largest outflows first, largest inflows first, merchant A-Z) & total_count
    by_outflow = client.get(
        "/api/transactions",
        params={"flow_kind": "expense", "sort_by": "amount", "sort_dir": "desc"},
    ).json()
    assert by_outflow["total_count"] == len(by_outflow["transactions"])
    amts = [t["amount_usd"] for t in by_outflow["transactions"]]
    assert amts == sorted(amts)  # most negative (largest spend) first!

    by_inflow = client.get(
        "/api/transactions",
        params={"sort_by": "amount", "sort_dir": "asc", "limit": 5},
    ).json()
    assert by_inflow["total_count"] >= len(by_inflow["transactions"])
    in_amts = [t["amount_usd"] for t in by_inflow["transactions"]]
    assert in_amts == sorted(in_amts, reverse=True)

    # Verify custom LLC display label persists via unified app-settings and flows into advisor prompt
    r_set = client.patch("/api/suite/app-settings", json={"values": {"llc_label": "StudioCo"}})
    assert r_set.status_code == 200
    assert r_set.json()["values"]["llc_label"] == "StudioCo"
    custom_settings = client.get("/api/overview").json()["settings"]
    assert custom_settings["llc_label"] == "StudioCo"
    custom_prompt = build_advisor_prompt(
        user_message="How much did StudioCo spend?",
        overview=ov,
        all_time_overview=ov,
        accounts=ov["accounts"],
        categories=ov["categories_master"],
        user_settings=custom_settings,
        portfolio_context=fake_portfolio,
        client_context={"active_tab": "overview"},
    )
    assert "Personal Baseline + StudioCo" in custom_prompt
    assert "Net StudioCo Funding" in custom_prompt

    # Verify cross-scope category pick auto-syncs entity_scope, and toggling entity_scope clears mismatched category
    cats_by_slug = {c["slug"]: c["id"] for c in ov["categories_master"]}
    sample_personal_tx = client.get(
        "/api/transactions",
        params={"scope": "personal", "flow_kind": "expense", "limit": 1},
    ).json()["transactions"][0]
    r_cross = client.patch(
        f"/api/transactions/{sample_personal_tx['id']}",
        json={"category_id": cats_by_slug["llc_software"]},
    )
    assert r_cross.status_code == 200
    assert r_cross.json()["transaction"]["entity_scope"] == "llc"
    assert r_cross.json()["transaction"]["category_id"] == cats_by_slug["llc_software"]

    r_flip = client.patch(
        f"/api/transactions/{sample_personal_tx['id']}",
        json={"entity_scope": "personal"},
    )
    assert r_flip.status_code == 200
    assert r_flip.json()["transaction"]["entity_scope"] == "personal"
    assert r_flip.json()["transaction"]["category_id"] is None

    # Verify create_category (with tx move) and rename_category proposals
    cat_props_md = """```spending-proposal
[
  {
    "proposal_type": "create_category",
    "title": "Create Gifts & Support",
    "summary": "Separate personal gifts from charitable giving.",
    "payload": {
      "name": "Gifts & Support",
      "entity_scope": "personal",
      "color": "#65a30d",
      "slug": "gifts_support",
      "tx_ids": ["__TX_ID__"]
    }
  },
  {
    "proposal_type": "rename_category",
    "title": "Rename Gifts & Support",
    "summary": "Polish label.",
    "payload": {
      "category_slug": "gifts_support",
      "new_name": "Gifts & Personal Support"
    }
  }
]
```""".replace("__TX_ID__", sample_personal_tx["id"])
    _, cat_props = extract_proposals_from_response(cat_props_md)
    assert len(cat_props) == 2
    p_create = db.create_chat_proposal(user_id, thr["id"], msg["id"], **cat_props[0])
    p_rename = db.create_chat_proposal(user_id, thr["id"], msg["id"], **cat_props[1])
    # Out-of-order rename before create returns 404 instead of silently succeeding
    assert client.post("/api/advisor/proposals/apply", json={"proposal_id": p_rename["id"]}).status_code == 404
    r_cc = client.post("/api/advisor/proposals/apply", json={"proposal_id": p_create["id"]})
    assert r_cc.status_code == 200
    assert "moved 1 transaction" in r_cc.json()["detail"]
    r_rc = client.post("/api/advisor/proposals/apply", json={"proposal_id": p_rename["id"]})
    assert r_rc.status_code == 200
    all_cats_after = {c["slug"]: c["name"] for c in client.get("/api/categories").json()["categories"]}
    assert all_cats_after["gifts_support"] == "Gifts & Personal Support"

    # Clear sample data resets workspace cleanly
    assert client.post("/api/data/clear", json={"scope": "sample"}).status_code == 200
    assert client.get("/api/accounts").json()["accounts"] == []


def test_cross_account_electronic_withdrawal_auto_matches_chase_and_cc(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client, "alice@example.com")

    sw = client.post(
        "/api/accounts",
        json={"name": "Schwab Checking", "institution": "Schwab", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]
    chase = client.post(
        "/api/accounts",
        json={"name": "Chase Personal Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]
    cc = client.post(
        "/api/accounts",
        json={"name": "Chase Sapphire", "institution": "Chase", "account_type": "credit_card", "entity_scope": "personal"},
    ).json()["account"]

    # 1. Import Schwab CSV FIRST — "Funds Transfer from Brokerage ...465" must be transfer/schwab_draw (NOT income!),
    #    while opaque "Electronic Withdrawal" lands as uncategorized expense initially.
    #    Also verify uploading a Chase CSV into a Schwab account is blocked with 409!
    wrong_chase_csv = b"Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #\nDEBIT,06/05/2026,TEST,-10.00,ACH_DEBIT,100.00,\n"
    r_mismatch = client.post(
        "/api/imports/csv",
        data={"account_id": sw["id"]},
        files=[("files", ("wrong.csv", wrong_chase_csv, "text/csv"))],
    )
    assert r_mismatch.status_code == 409

    sw_csv = "\n".join(
        [
            "Date,Status,Type,CheckNumber,Description,Withdrawal,Deposit,RunningBalance",
            "06/04/2026,Posted,TRANSFER,,Funds Transfer from Brokerage ...465,,$12000.00,$32000.00",
            "06/05/2026,Posted,ACH,,Electronic Withdrawal,$12000.00,,$20000.00",
            "06/10/2026,Posted,ACH,,Electronic Withdrawal,$3412.55,,$16587.45",
        ]
    ).encode("utf-8")
    r_sw = client.post("/api/imports/csv", data={"account_id": sw["id"]}, files=[("files", ("sw.csv", sw_csv, "text/csv"))])
    assert r_sw.status_code == 200
    assert r_sw.json()["summary"]["uncategorized_merchant_groups"] == 1
    ov_sw = client.get("/api/overview", params={"scope": "combined", "timeframe": "12m"}).json()
    assert ov_sw["kpis"]["income_usd"] == 0.0
    assert ov_sw["kpis"]["net_schwab_draw_usd"] == 12000.0

    # 2. Import Chase Personal Checking CSV — $12,000 deposit 1 day later auto-matches Schwab Electronic Withdrawal
    #    as internal_transfer so the $12,000 Brokerage -> Schwab Checking -> Chase Checking flow is NOT double-counted!
    chase_csv = "\n".join(
        [
            "Details,Posting Date,Description,Amount,Type,Balance,Check or Slip #",
            "CREDIT,06/06/2026,ACH CREDIT RECEIVED,12000.00,ACH_CREDIT,18000.00,",
            "CREDIT,06/12/2026,RANDOM REFUND,50.00,ACH_CREDIT,18050.00,",
        ]
    ).encode("utf-8")
    r_ch = client.post("/api/imports/csv", data={"account_id": chase["id"]}, files=[("files", ("ch.csv", chase_csv, "text/csv"))])
    assert r_ch.status_code == 200
    assert r_ch.json()["summary"]["matched_transfer_pairs"] == 1

    # 3. Import Chase Credit Card CSV — $3,412.55 Payment auto-matches the second Electronic Withdrawal,
    #    while an unrelated $50.00 CC purchase MUST NOT match the $50 checking credit!
    cc_csv = "\n".join(
        [
            "Transaction Date,Post Date,Description,Category,Type,Amount,Memo",
            "06/11/2026,06/11/2026,AUTOMATIC PAYMENT - THANK,,Payment,3412.55,",
            "06/12/2026,06/12/2026,CHIPOTLE 1234,Food & Drink,Sale,-50.00,",
        ]
    ).encode("utf-8")
    r_cc = client.post("/api/imports/csv", data={"account_id": cc["id"]}, files=[("files", ("cc.csv", cc_csv, "text/csv"))])
    assert r_cc.status_code == 200
    assert r_cc.json()["summary"]["matched_transfer_pairs"] == 1

    # Zero uncategorized spending, $12k Brokerage Draw counted ONCE (never $24k!), and $50 diner remains expense
    ov = client.get("/api/overview", params={"scope": "combined", "timeframe": "12m"}).json()
    assert ov["kpis"]["uncategorized_count"] == 0
    assert ov["kpis"]["total_spend_usd"] == 50.0
    assert ov["kpis"]["net_schwab_draw_usd"] == 12000.0

    # Verify matched transfer memos explain where the Electronic Withdrawals went
    sw_txs = client.get("/api/transactions", params={"account_id": sw["id"]}).json()["transactions"]
    assert all(t["flow_kind"] == "transfer" for t in sw_txs)
    subtypes = {t["transfer_subtype"] for t in sw_txs}
    assert subtypes == {"schwab_draw", "internal_transfer", "cc_payment"}
    assert any("Chase Personal Checking" in t["memo"] for t in sw_txs)
    assert any("Chase Sapphire" in t["memo"] for t in sw_txs)


def test_timezone_awareness_on_overview_receipt_and_export(tmp_path: Path, monkeypatch) -> None:
    """At 01:30 UTC Dec 25, America/Los_Angeles clients get Dec 24 for overview anchor, receipt prompt, and export."""
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    import toolbox_core.tz as tz_mod
    from app.extractor import _build_receipt_prompt

    fixed_utc = datetime(2026, 12, 25, 1, 30, 0, tzinfo=UTC)
    monkeypatch.setattr(
        tz_mod,
        "now_in_tz",
        lambda tz_name: fixed_utc.astimezone(ZoneInfo(tz_mod.validate_tz(tz_name) or "UTC")),
    )

    cfg = _make_settings(tmp_path)
    app = create_spending_app(cfg)
    client = TestClient(app)
    _login(client, "alice@example.com")

    ov = client.get("/api/overview", headers={"X-Timezone": "America/Los_Angeles"}).json()
    assert ov["date_to"] == "2026-12-24"

    client.cookies.set("toolbox_tz", "America/Los_Angeles")
    exp = client.get("/api/export?format=json")
    assert exp.status_code == 200
    assert "spending-export-2026-12-24.json" in exp.headers.get("Content-Disposition", "")

    prompt = _build_receipt_prompt([], today_iso="2026-12-24")
    assert "Today's date: 2026-12-24" in prompt


def test_internal_context_bridge_for_sibling_apps(tmp_path: Path) -> None:
    from dataclasses import replace

    cfg = replace(_make_settings(tmp_path), internal_context_token="bridge-secret-xyz")
    app = create_spending_app(cfg)
    client = TestClient(app)
    _login(client, "alice@example.com")

    # Rejects missing/invalid token and proxied Cloudflare requests
    assert client.get("/internal/context", params={"email": "alice@example.com"}).status_code == 403
    assert (
        client.get(
            "/internal/context",
            params={"email": "alice@example.com"},
            headers={"Authorization": "Bearer wrong"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/internal/context",
            params={"email": "alice@example.com"},
            headers={"Authorization": "Bearer bridge-secret-xyz", "cf-ray": "abc"},
        ).status_code
        == 403
    )

    p_acc = client.post(
        "/api/accounts",
        json={"name": "Personal Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]
    llc_acc = client.post(
        "/api/accounts",
        json={"name": "Hobby LLC Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "llc"},
    ).json()["account"]

    # Record tax payments + prior-year Jan 15 Q4 + spring refund + LLC expense (0 gross LLC inflows)
    assert client.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2026-01-15",
            "merchant_name": "IRS USATAXPYMT",
            "amount_usd": -10000.0,
            "flow_kind": "tax",
            "entity_scope": "personal",
        },
    ).status_code == 200
    assert client.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2026-05-01",
            "merchant_name": "IRS TREAS 310 TAX REF",
            "amount_usd": 20000.0,
            "flow_kind": "tax",
            "entity_scope": "personal",
        },
    ).status_code == 200
    assert client.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2026-04-15",
            "merchant_name": "IRS USATAXPYMT Q1 EST",
            "amount_usd": -6000.0,
            "flow_kind": "tax",
            "entity_scope": "personal",
        },
    ).status_code == 200
    assert client.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2026-06-15",
            "merchant_name": "CA FTB WEB PAY",
            "amount_usd": -2500.0,
            "flow_kind": "tax",
            "entity_scope": "personal",
        },
    ).status_code == 200
    assert client.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2026-07-15",
            "merchant_name": "IRS USATAXPYMT",
            "amount_usd": -12000.0,
            "flow_kind": "tax",
            "entity_scope": "personal",
            "memo": "2026 Q2 late estimated",
        },
    ).status_code == 200
    assert client.post(
        "/api/transactions",
        json={
            "account_id": llc_acc["id"],
            "tx_date": "2026-03-10",
            "merchant_name": "CA FTB FORM 3522 LLC TAX",
            "amount_usd": -800.0,
            "flow_kind": "expense",
            "entity_scope": "llc",
        },
    ).status_code == 200

    res = client.get(
        "/internal/context",
        params={"email": "alice@example.com", "tax_year": 2026},
        headers={"Authorization": "Bearer bridge-secret-xyz"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["found"] is True
    assert body["tax_year"] == 2026
    # Only true 2026 estimated payments (6000 + 2500 + 12000 = 20500); Jan 15 Q4 & May 1 refund belong to 2025!
    assert body["tax_paid_usd"] == 20500.0
    assert body["tax_refunds_usd"] == 0.0
    assert body["llc"]["gross_inflows_usd"] == 0.0
    assert body["llc"]["gross_expenses_usd"] == 800.0
    assert body["llc"]["has_inflows"] is False
    assert body["llc"]["has_llc_account"] is True
    assert body["llc"]["ca_800_paid"] is True
    assert body["llc"]["ca_800_paid_date"] == "2026-03-10"
    jurisdictions = {p["jurisdiction"] for p in body["tax_payments"]}
    assert {"federal", "ca"}.issubset(jurisdictions)
    july_pay = next(p for p in body["tax_payments"] if p["tx_date"] == "2026-07-15")
    assert july_pay["inferred_payment_type"] == "estimated_q2"

    # Prior year (2025) picks up Jan 15 2026 Q4 payment & May 1 2026 refund cleanly
    res_2025 = client.get(
        "/internal/context",
        params={"email": "alice@example.com", "tax_year": 2025},
        headers={"Authorization": "Bearer bridge-secret-xyz"},
    )
    assert res_2025.status_code == 200
    body_2025 = res_2025.json()
    assert body_2025["tax_paid_usd"] == 10000.0
    assert body_2025["tax_refunds_usd"] == 20000.0
    by_dt_2025 = {p["tx_date"]: p for p in body_2025["tax_payments"]}
    assert by_dt_2025["2026-01-15"]["inferred_payment_type"] == "estimated_q4"
    assert by_dt_2025["2026-05-01"]["inferred_payment_type"] == "refund"


def test_internal_context_bridge_llc_funding_year_scope_archived_and_sample(tmp_path: Path) -> None:
    from dataclasses import replace

    cfg = replace(_make_settings(tmp_path / "real"), internal_context_token="bridge-secret-xyz")
    app = create_spending_app(cfg)
    client = TestClient(app)
    _login(client, "alice@example.com")

    p_acc = client.post(
        "/api/accounts",
        json={"name": "Personal Checking", "institution": "Chase", "account_type": "checking", "entity_scope": "personal"},
    ).json()["account"]
    llc_active = client.post(
        "/api/accounts",
        json={"name": "Active Hobby LLC", "institution": "Chase", "account_type": "checking", "entity_scope": "llc"},
    ).json()["account"]
    llc_closed = client.post(
        "/api/accounts",
        json={"name": "Closed Legacy LLC", "institution": "Chase", "account_type": "checking", "entity_scope": "llc"},
    ).json()["account"]
    assert client.patch(f"/api/accounts/{llc_closed['id']}", json={"archived": True}).status_code == 200

    # 2025 data (should stay strictly isolated to tax_year=2025, not leak into 2026 via trailing 12m fallback)
    t_2025_out = client.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2025-11-10",
            "merchant_name": "ONLINE TRANSFER TO LLC",
            "amount_usd": -3000.0,
            "flow_kind": "transfer",
            "entity_scope": "personal",
        },
    ).json()["transaction"]
    assert client.patch(f"/api/transactions/{t_2025_out['id']}", json={"transfer_subtype": "llc_funding"}).status_code == 200
    assert client.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2025-11-15",
            "merchant_name": "Whole Foods 2025",
            "amount_usd": -1200.0,
            "flow_kind": "expense",
            "entity_scope": "personal",
        },
    ).status_code == 200

    # 2026 paired Personal -> LLC funding ($4,200 deduped across both legs) minus $700 LLC draw = $3,500 net
    t_2026_out = client.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2026-03-04",
            "merchant_name": "ONLINE TRANSFER TO ACTIVE LLC",
            "amount_usd": -4200.0,
            "flow_kind": "transfer",
            "entity_scope": "personal",
        },
    ).json()["transaction"]
    t_2026_in = client.post(
        "/api/transactions",
        json={
            "account_id": llc_active["id"],
            "tx_date": "2026-03-04",
            "merchant_name": "ONLINE TRANSFER FROM PERSONAL",
            "amount_usd": 4200.0,
            "flow_kind": "transfer",
            "entity_scope": "llc",
        },
    ).json()["transaction"]
    t_2026_draw = client.post(
        "/api/transactions",
        json={
            "account_id": llc_active["id"],
            "tx_date": "2026-06-10",
            "merchant_name": "OWNER DRAW TO PERSONAL",
            "amount_usd": -700.0,
            "flow_kind": "transfer",
            "entity_scope": "llc",
        },
    ).json()["transaction"]
    assert client.patch(f"/api/transactions/{t_2026_out['id']}", json={"transfer_subtype": "llc_funding"}).status_code == 200
    assert client.patch(f"/api/transactions/{t_2026_in['id']}", json={"transfer_subtype": "llc_funding"}).status_code == 200
    assert client.patch(f"/api/transactions/{t_2026_draw['id']}", json={"transfer_subtype": "llc_draw"}).status_code == 200

    # 2026 spending: $1,500 personal baseline + $9,000 personal one-off + $2,400 LLC expense
    assert client.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2026-04-01",
            "merchant_name": "Trader Joes",
            "amount_usd": -1500.0,
            "flow_kind": "expense",
            "entity_scope": "personal",
        },
    ).status_code == 200
    assert client.post(
        "/api/transactions",
        json={
            "account_id": p_acc["id"],
            "tx_date": "2026-04-05",
            "merchant_name": "Roof Replacement",
            "amount_usd": -9000.0,
            "flow_kind": "expense",
            "entity_scope": "personal",
            "is_one_off": True,
        },
    ).status_code == 200
    assert client.post(
        "/api/transactions",
        json={
            "account_id": llc_active["id"],
            "tx_date": "2026-05-01",
            "merchant_name": "AWS Cloud",
            "amount_usd": -2400.0,
            "flow_kind": "expense",
            "entity_scope": "llc",
        },
    ).status_code == 200

    hdrs = {"Authorization": "Bearer bridge-secret-xyz"}
    body_2026 = client.get("/internal/context", params={"email": "alice@example.com", "tax_year": 2026}, headers=hdrs).json()
    assert body_2026["is_sample_data"] is False
    assert body_2026["llc"]["net_llc_funding_usd"] == 3500.0
    assert body_2026["llc"]["gross_expenses_usd"] == 2400.0
    assert body_2026["llc"]["has_llc_account"] is True
    assert body_2026["llc"]["llc_account_names"] == ["Active Hobby LLC"]
    # Personal baseline excludes both the $2,400 LLC expense and the $9,000 personal one-off
    assert body_2026["personal_baseline_spend_usd"] == 1500.0

    # 2025 query uses full_year 2025 window (not trailing 12m anchored in 2026)
    body_2025 = client.get("/internal/context", params={"email": "alice@example.com", "tax_year": 2025}, headers=hdrs).json()
    assert body_2025["llc"]["net_llc_funding_usd"] == 3000.0
    assert body_2025["personal_baseline_spend_usd"] == 1200.0

    # Archiving the remaining LLC account sets has_llc_account=False and clears llc_account_names
    assert client.patch(f"/api/accounts/{llc_active['id']}", json={"archived": True}).status_code == 200
    body_archived = client.get("/internal/context", params={"email": "alice@example.com", "tax_year": 2026}, headers=hdrs).json()
    assert body_archived["llc"]["has_llc_account"] is False
    assert body_archived["llc"]["llc_account_names"] == []

    # Demo-seeded workspace reports is_sample_data=True and non-zero net_llc_funding_usd
    demo_cfg = replace(_make_settings(tmp_path / "demo"), internal_context_token="bridge-secret-xyz")
    demo_app = create_spending_app(demo_cfg)
    demo_client = TestClient(demo_app)
    _login(demo_client, "alice@example.com")
    assert demo_client.post("/api/demo/seed").status_code == 200
    ov_demo = demo_client.get("/api/overview", params={"scope": "combined", "timeframe": "12m"}).json()
    demo_year = int(ov_demo["available_years"][0])
    demo_ctx = demo_client.get(
        "/internal/context",
        params={"email": "alice@example.com", "tax_year": demo_year},
        headers=hdrs,
    ).json()
    assert demo_ctx["is_sample_data"] is True
    assert demo_ctx["llc"]["net_llc_funding_usd"] > 0.0


def test_custom_prompt_override_and_sandbox_oauth_isolation(tmp_path: Path, monkeypatch) -> None:
    from app.agent_runner import DockerAgyRunner
    from toolbox_core.overrides import load_custom_prompt

    cfg = _make_settings(tmp_path)
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    (cfg.data_dir / "custom_prompt.md").write_text(
        "Always report spend in both monthly and annual terms.",
        encoding="utf-8",
    )
    loaded = load_custom_prompt(cfg.data_dir)
    assert "monthly and annual terms" in loaded

    prompt = build_advisor_prompt(
        user_message="How am I tracking?",
        overview={"timeframe_label": "12M", "date_from": "2026-01-01", "date_to": "2026-12-31", "scope": "combined"},
        all_time_overview={"total_all_transactions": 0},
        accounts=[],
        categories=[],
        user_settings={},
        portfolio_context=None,
        client_context={"active_tab": "overview"},
        custom_prompt=loaded,
    )
    assert "## Custom User Instructions" in prompt
    assert "Always report spend in both monthly and annual terms." in prompt

    # Admin OAuth credentials are isolated per-user instead of mounting admin_gemini_dir directly
    src_cli = cfg.admin_gemini_dir / "antigravity-cli"
    src_cli.mkdir(parents=True, exist_ok=True)
    (src_cli / "antigravity-oauth-token-unified").write_text("tok", encoding="utf-8")
    monkeypatch.setenv("TOOLBOX_SANDBOX_MEMORY", "3g")

    runner = DockerAgyRunner(cfg)
    cmd, env_file, auth_mode = runner._build_docker_cmd(
        container_name="app-run-spending-test",
        user_id="usr_1",
        user_role="admin",
        workspace_dir=tmp_path / "ws",
        prompt="hello",
        model="gemini-4-neon-medium",
        effort="medium",
    )
    assert auth_mode == "subscription"
    assert env_file is None
    assert "wake-hub.keep-awake=true" in cmd
    assert "--memory=3g" in cmd
    gemini_mount = next(a for a in cmd if a.endswith(":/home/student/.gemini"))
    assert str(cfg.admin_gemini_dir) not in gemini_mount
    isolated_dir = Path(gemini_mount.split(":", 1)[0])
    assert (isolated_dir / "antigravity-cli" / "antigravity-oauth-token-unified").is_file()


def test_healthz_wake_cors_csv_formula_neutralization_and_redos_rules(tmp_path: Path) -> None:
    import csv as csv_mod
    import io

    app = create_spending_app(_make_settings(tmp_path))
    alice = TestClient(app)

    # 1. /healthz returns canonical {"ok": True, "app": "spending"} with Wake Portal CORS header
    hz = alice.get("/healthz")
    assert hz.status_code == 200
    assert hz.json() == {"ok": True, "app": "spending"}
    assert hz.headers.get("access-control-allow-origin") == "https://wake.example.com"
    assert hz.headers.get("vary") == "Origin"

    _login(alice, "alice@example.com")

    # 2. CSV & tax_csv neutralize spreadsheet formula cells
    acc = alice.post(
        "/api/accounts",
        json={
            "name": "=EVIL_ACC",
            "institution": "Chase",
            "account_type": "checking",
            "entity_scope": "personal",
        },
    ).json()["account"]
    llc_acc = alice.post(
        "/api/accounts",
        json={
            "name": "LLC Checking",
            "institution": "Chase",
            "account_type": "checking",
            "entity_scope": "llc",
        },
    ).json()["account"]
    cats = alice.get("/api/categories").json()["categories"]
    llc_cat = next(c for c in cats if c["entity_scope"] == "llc")

    assert alice.post(
        "/api/transactions",
        json={
            "account_id": acc["id"],
            "tx_date": "2026-04-15",
            "merchant_name": "=CMD|' /C calc'!A0",
            "amount_usd": -250.0,
            "flow_kind": "tax",
            "memo": "@SUM(A1:A10)",
            "raw_description": "+RAW_TAX_DESC",
        },
    ).status_code == 200
    assert alice.post(
        "/api/transactions",
        json={
            "account_id": llc_acc["id"],
            "tx_date": "2026-04-16",
            "merchant_name": "-1+1 Merchant",
            "amount_usd": -120.0,
            "flow_kind": "expense",
            "category_id": llc_cat["id"],
            "memo": "+1+1 Memo",
        },
    ).status_code == 200

    r_csv = alice.get("/api/export", params={"format": "csv"})
    assert r_csv.status_code == 200
    rows = list(csv_mod.DictReader(io.StringIO(r_csv.text)))
    by_flow = {r["Flow"]: r for r in rows}
    assert by_flow["tax"]["Merchant"] == "'=CMD|' /C calc'!A0"
    assert by_flow["tax"]["Account"] == "'=EVIL_ACC"
    assert by_flow["tax"]["Memo"] == "'@SUM(A1:A10)"
    assert by_flow["tax"]["Raw Description"] == "'+RAW_TAX_DESC"
    assert by_flow["expense"]["Merchant"] == "'-1+1 Merchant"
    assert by_flow["expense"]["Memo"] == "'+1+1 Memo"

    r_tax = alice.get("/api/export", params={"format": "tax_csv", "timeframe": "all"})
    assert r_tax.status_code == 200
    tax_rows = list(csv_mod.DictReader(io.StringIO(r_tax.text)))
    tax_tx = next(r for r in tax_rows if r["Section"] == "TAX_TX")
    assert tax_tx["Category / Item"] == "'=CMD|' /C calc'!A0"
    assert tax_tx["Account"] == "'=EVIL_ACC"
    assert tax_tx["Notes"] == "'@SUM(A1:A10)"

    # 3. ReDoS regex patterns rejected with 400 on create & update, while safe regex succeeds
    for bad_pat in ("(a+)+", "(a*)*", "(.+)+", "(foo|fo)+", "[unclosed"):
        r_bad = alice.post(
            "/api/rules",
            json={"pattern": bad_pat, "match_type": "regex", "clean_merchant": "Evil"},
        )
        assert r_bad.status_code == 400, f"Expected 400 for {bad_pat!r}, got {r_bad.status_code}"
    r_too_long = alice.post(
        "/api/rules",
        json={"pattern": "a" * 201, "match_type": "regex", "clean_merchant": "Evil"},
    )
    assert r_too_long.status_code in {400, 422}

    r_ok = alice.post(
        "/api/rules",
        json={"pattern": r"^uber\s*(eats|trip)?", "match_type": "regex", "clean_merchant": "Uber"},
    )
    assert r_ok.status_code == 200
    rule_id = r_ok.json()["rule"]["id"]

    r_bad_patch = alice.patch(
        f"/api/rules/{rule_id}",
        json={"pattern": "(a+)+$", "match_type": "regex", "clean_merchant": "Uber"},
    )
    assert r_bad_patch.status_code == 400


def test_spending_usd_quota_enforced_across_all_ai_endpoints(tmp_path: Path) -> None:
    from dataclasses import replace

    cfg = replace(
        _make_settings(tmp_path),
        member_monthly_usd_limit=0.05,
        app_monthly_usd_limit=0.10,
    )
    app = create_spending_app(cfg)
    db = app.state.db
    bob = TestClient(app)
    alice = TestClient(app)
    bob_user = _login(bob, "bob@example.com")
    _login(alice, "alice@example.com")

    # Record $0.06 spend for Bob -> exceeds member_monthly_usd_limit ($0.05)
    db.record_usage(
        user_id=bob_user["id"],
        email=bob_user["email"],
        user_role="member",
        auth_mode="api_key",
        workflow="chat",
        model="gemini-4-neon-high",
        input_tokens=5000,
        output_tokens=6000,
        cached_tokens=0,
        duration_seconds=1.0,
    )

    # All 4 AI endpoints reject Bob with 429
    assert bob.post("/api/triage/screen-duplicates").status_code == 429
    assert bob.post("/api/transactions/extract-receipt", data={"text": "Coffee $5"}).status_code == 429
    assert bob.post("/api/categorize/swarm").status_code == 429
    assert bob.post("/api/advisor/stream", json={"message": "How much did I spend?"}).status_code == 429

    # Exceed app_monthly_usd_limit ($0.10) -> even admin direct API endpoints (duplicate review & receipt extract) get 429
    db.record_usage(
        user_id=bob_user["id"],
        email=bob_user["email"],
        user_role="member",
        auth_mode="api_key",
        workflow="chat",
        model="gemini-4-neon-high",
        input_tokens=5000,
        output_tokens=6000,
        cached_tokens=0,
        duration_seconds=1.0,
    )
    assert alice.post("/api/triage/screen-duplicates").status_code == 429
    assert alice.post("/api/transactions/extract-receipt", data={"text": "Coffee $5"}).status_code == 429






def test_manual_transaction_replay_is_idempotent_per_user(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    app = create_spending_app(_make_settings(tmp_path))
    for email in ("alice@example.com", "bob@example.com"):
        client = TestClient(app)
        uid = _login(client, email)["id"]
        account_id = client.post("/api/accounts", json={"name": "Checking"}).json()["account"]["id"]
        body = {"client_id": "retry-123", "account_id": account_id,
                "tx_date": "2026-01-04", "amount_usd": -7.5, "merchant_name": "Cafe"}

        def send(_, client=client, body=body):
            return client.post("/api/transactions", json=body).json()["transaction"]["id"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            ids = set(pool.map(send, range(2)))
        assert ids == {send(2)}
        assert len(app.state.db.list_transactions(uid)) == 1
        body["client_id"] = "different-id"
        assert send(3) not in ids


def test_clear_sample_keeps_personal_notes_and_non_sample_suggestions(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)
    uid = _login(client, "alice@example.com")["id"]
    db = app.state.db
    assert client.post("/api/demo/seed").status_code == 200
    notes = db.get_settings(uid)["life_notes"]
    db.update_settings(uid, {"life_notes": notes + "\nMy added note"})
    tx = db.list_transactions(uid, scope="personal")[0]
    manual = db.create_manual_transaction(
        uid, account_id=tx["account_id"], tx_date="2026-01-01", amount_usd=-42,
        merchant_name="User Merchant", merchant_key="USER MERCHANT",
    )
    db.upsert_ai_suggestions(uid, [
        {"merchant_key": tx["merchant_key"], "entity_scope": "personal"},
        {"merchant_key": "USER MERCHANT", "entity_scope": "personal"},
    ])
    assert client.post("/api/data/clear", json={"scope": "sample"}).status_code == 200
    assert db.get_settings(uid)["life_notes"] == "My added note"
    assert [t["id"] for t in db.list_transactions(uid)] == [manual["id"]]
    assert [r["merchant_key"] for r in db.list_ai_suggestions(uid)] == ["USER MERCHANT"]


def test_manual_transaction_failed_refresh_does_not_requeue(tmp_path: Path) -> None:
    import shutil
    import subprocess

    import pytest

    node = shutil.which("node")
    if not node:
        pytest.skip("Node required to exercise the manual transaction handler")
    js = (Path(__file__).parents[1] / "app/static/js/modals/dialogs.js").read_text()
    start = js.index('  $("transaction-form").addEventListener("submit"')
    end = js.index("  // Account, Category & Rule dialogs", start)
    script = tmp_path / "manual-save.cjs"
    script.write_text("""
const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const navigator = {onLine: true};
let submit, loseResponse = false;
const sent = [], sentHeaders = [], queued = [];
function $(id) { return {value: "15", addEventListener: (_, f) => {submit = f;}}; }
const controllers = {txAddCategoryPicker: null};
const state = {accounts: [], categories: [], user: {id: "user"}};
const actions = {
    queueOwnerHeaders: (owner) => ({ "X-Toolbox-Queue-Owner": owner }),
    renderTransactionsTable() {},
    async refreshAll() { throw {isOffline: true}; },
};
function closeDialog() {}
function showToast() {}
async function refreshPendingOfflineActions() {}
async function enqueueOfflineAction(kind, payload, clientId) { queued.push({payload, clientId}); }
async function api(path, options) {
    sent.push(options.body);
    sentHeaders.push(options.headers || {});
    if (loseResponse) throw {isOffline: true};
}
""" + js[start:end] + """
(async () => {
    await submit({preventDefault() {}});
    assert.equal(sent.length, 1);
    assert.equal(sentHeaders[0]["X-Toolbox-Queue-Owner"], "user");
    assert.equal(queued.length, 0);
    loseResponse = true;
    await submit({preventDefault() {}});
    assert.equal(queued.length, 1);
    assert.ok(sent[1].client_id);
    assert.equal(queued[0].clientId, sent[1].client_id);
    assert.equal(queued[0].payload.client_id, sent[1].client_id);
})().catch(err => { console.error(err); process.exitCode = 1; });
""")
    subprocess.run([node, str(script)], check=True)


def test_old_spending_demo_account_keeps_manual_entries(tmp_path: Path) -> None:
    client = TestClient(create_spending_app(_make_settings(tmp_path)))
    uid = _login(client, "alice@example.com")["id"]
    db = client.app.state.db
    assert client.post("/api/demo/seed").status_code == 200
    acct = db.list_accounts(uid)[0]["id"]
    manual = db.create_manual_transaction(
        uid, account_id=acct, tx_date="2026-01-01", amount_usd=-42,
        merchant_name="User Merchant", merchant_key="USER MERCHANT",
    )
    with db._conn() as conn:
        conn.execute("UPDATE accounts SET notes = '[sample]'")
        conn.execute("ALTER TABLE accounts DROP COLUMN is_sample")
        conn.execute("ALTER TABLE imports DROP COLUMN is_sample")
        conn.execute("PRAGMA user_version = 0")
    db._init_db()
    assert client.post("/api/data/clear", json={"scope": "sample"}).status_code == 200
    assert [r["id"] for r in db.list_transactions(uid)] == [manual["id"]]
    assert [a["id"] for a in db.list_accounts(uid)] == [acct]


def test_dev_bypass_blocked_on_proxied_and_https_requests(tmp_path: Path) -> None:
    from dataclasses import replace

    from app.main import SESSION_COOKIE
    from toolbox_core.auth import TokenSigner

    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)

    direct_pub = client.get("/api/public-config").json()
    assert direct_pub["dev_bypass_enabled"] is True
    assert direct_pub["dev_bypass_active"] is True
    assert direct_pub["dev_bypass_email"] == "alice@example.com"

    for proxy_headers in (
        {"CF-Connecting-IP": "203.0.113.10"},
        {"X-Forwarded-For": "203.0.113.10"},
    ):
        pub = client.get("/api/public-config", headers=proxy_headers).json()
        assert pub["dev_bypass_enabled"] is False
        assert pub["dev_bypass_active"] is False
        assert pub["dev_bypass_email"] == ""
        assert client.get("/api/config", headers=proxy_headers).status_code == 404

        resp = client.post(
            "/api/auth/dev",
            json={"email": "alice@example.com"},
            headers={"Origin": "http://testserver", **proxy_headers},
        )
        assert resp.status_code == 403
        assert "disabled" in resp.json()["detail"].lower()
        assert "set-cookie" not in resp.headers

    # Session dev-bypass fallback must also enforce loopback and not secure_cookies
    dev_only_cfg = replace(
        _make_settings(tmp_path / "devonly"),
        admin_emails=frozenset(),
        member_emails=frozenset(),
        dev_bypass_email="devonly@example.com",
    )
    dev_only_app = create_spending_app(dev_only_cfg)
    dev_client = TestClient(dev_only_app)
    _login(dev_client, "devonly@example.com")
    assert dev_client.get("/api/me").status_code == 200
    assert (
        dev_client.get("/api/me", headers={"CF-Connecting-IP": "203.0.113.10"}).status_code == 403
    )

    https_data_dir = tmp_path / "https" / "data"
    https_cfg = replace(
        dev_only_cfg,
        data_dir=https_data_dir,
        db_path=https_data_dir / "spending.db",
        origin="https://spending.example.com",
        spending_origin="https://spending.example.com",
    )
    assert https_cfg.secure_cookies is True
    https_app = create_spending_app(https_cfg)
    https_client = TestClient(https_app, base_url="https://spending.example.com")
    https_pub = https_client.get("/api/public-config").json()
    assert https_pub["dev_bypass_enabled"] is False
    assert https_pub["dev_bypass_active"] is False
    assert https_pub["dev_bypass_email"] == ""
    assert (
        https_client.post(
            "/api/auth/dev",
            json={"email": "devonly@example.com"},
            headers={"Origin": "https://spending.example.com"},
        ).status_code
        == 403
    )
    user = https_app.state.db.upsert_user(
        email="devonly@example.com",
        name="Dev Only",
        picture="",
        role="admin",
    )
    signer = TokenSigner(
        https_cfg.app_secret_key,
        cookie_name=SESSION_COOKIE,
        salt="spending-tracker-session-v1",
    )
    token = signer.sign_session(user["id"], user["email"], user["role"])
    https_client.cookies.set(SESSION_COOKIE, token)
    assert https_client.get("/api/me").status_code == 403


def test_openapi_lockdown_and_capped_upload_413(tmp_path: Path, monkeypatch) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)

    assert app.openapi_url is None and app.docs_url is None and app.redoc_url is None
    for doc_path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(doc_path).status_code == 404

    _login(client, "alice@example.com")
    monkeypatch.setattr("app.routes.transactions.MAX_EXTRACT_BYTES", 1024)
    resp_413 = client.post(
        "/api/transactions/extract-receipt",
        files={"file": ("receipt.png", b"x" * 2048, "image/png")},
    )
    assert resp_413.status_code == 413
