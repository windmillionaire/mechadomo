"""AI Advisor streaming, proposals, threads, checklists, market quotes, treasury curve, and quota tests."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from conftest import login, make_settings
from fastapi.testclient import TestClient

from app.agent_runner import DockerAgyRunner
from app.main import create_portfolio_app
from app.prompts import StreamingProposalSanitizer, build_advisor_prompt, extract_proposals_from_response


def test_ai_proposal_extraction_and_apply(tmp_path: Path) -> None:
    app = create_portfolio_app(make_settings(tmp_path))
    client = TestClient(app)
    user = login(client, "alice@example.com")

    md_with_proposal = """Here is a tighter policy for your flyers sleeve.

```portfolio-proposal
{"proposal_type": "update_policy", "title": "Cap Flyers at 4%", "summary": "Lower flyer sleeve cap to 4% and single stock cap to 2%.", "payload": {"max_flyer_sleeve_pct": 4.0, "max_single_stock_pct": 2.0}}
```
"""
    clean_md, props = extract_proposals_from_response(md_with_proposal)
    assert "portfolio-proposal" not in clean_md
    assert len(props) == 1

    db = app.state.db
    thread = db.get_or_create_default_thread(user["id"])
    msg = db.add_chat_message(user["id"], thread["id"], role="assistant", content=clean_md)
    saved = db.create_chat_proposal(
        user["id"],
        thread_id=thread["id"],
        message_id=msg["id"],
        **props[0],
    )

    apply_resp = client.post("/api/advisor/proposals/apply", json={"proposal_id": saved["id"]})
    assert apply_resp.status_code == 200
    assert apply_resp.json()["proposal"]["status"] == "applied"
    assert db.get_policy(user["id"])["max_flyer_sleeve_pct"] == 4.0
    assert db.get_policy(user["id"])["max_single_stock_pct"] == 2.0


def test_chat_attachments_auto_rebalance_account_and_staged_skip(tmp_path: Path) -> None:
    app = create_portfolio_app(make_settings(tmp_path))
    client = TestClient(app)
    login(client, "alice@example.com")

    # 1. Create and patch is_auto_rebalancing on an account
    acc_resp = client.post(
        "/api/accounts",
        json={
            "name": "Schwab Intelligent Portfolios",
            "institution": "Charles Schwab",
            "account_type": "traditional_ira",
            "tax_bucket": "tax_deferred",
            "is_auto_rebalancing": True,
        },
    )
    assert acc_resp.status_code == 200
    acc = acc_resp.json()["account"]
    assert acc["is_auto_rebalancing"] is True

    patch_resp = client.patch(f"/api/accounts/{acc['id']}", json={"is_auto_rebalancing": False})
    assert patch_resp.status_code == 200
    assert patch_resp.json()["account"]["is_auto_rebalancing"] is False

    # 2. Upload multi-account Schwab CSV where DAF is auto-flagged include_in_import=False and verify commit skips it
    schwab_csv = (
        '"Positions for All-Accounts as of 12/31/2025"\n\n'
        '"Individual ...7777"\n'
        '"Symbol","Description","Qty (Quantity)","Price","Mkt Val (Market Value)","Cost Basis"\n'
        '"VTI","VANGUARD TOTAL STOCK ETF","100","$300.00","$30,000.00","$20,000.00"\n'
        '"Account Total","","","","$30,000.00","$20,000.00"\n\n'
        '"Schwab Charitable DAF ...8888"\n'
        '"Symbol","Description","Qty (Quantity)","Price","Mkt Val (Market Value)","Cost Basis"\n'
        '"SWTSX","SCHWAB TOTAL STOCK","100","$90.00","$9,000.00","$4,000.00"\n'
        '"Account Total","","","","$9,000.00","$4,000.00"\n'
    )
    up = client.post(
        "/api/imports/upload",
        files={"file": ("schwab_all.csv", schwab_csv.encode("utf-8"), "text/csv")},
        data={"delete_raw_on_commit": "true"},
    )
    assert up.status_code == 200
    imp = up.json()["import"]
    assert len(imp["parsed_payload"]["accounts"]) == 2
    daf_entry = next(a for a in imp["parsed_payload"]["accounts"] if a["account_mask"] == "****8888")
    assert daf_entry["include_in_import"] is False

    commit = client.post(f"/api/imports/{imp['id']}/commit", json={"delete_raw_on_commit": True})
    assert commit.status_code == 200
    assert len(commit.json()["snapshots"]) == 1
    ov = client.get("/api/portfolio/overview").json()
    assert not any("DAF" in a["name"] for a in ov["accounts"])
    assert any(a["account_mask"] == "****7777" for a in ov["accounts"])

    # 3. Upload a chat attachment (image/note) and reject unsupported executable extensions
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    att = client.post(
        "/api/chat/attachments",
        files={"file": ("my_allocation_plan.png", png_bytes, "image/png")},
    )
    assert att.status_code == 200
    att_info = att.json()["attachment"]
    assert att_info["filename"] == "my_allocation_plan.png"
    assert att_info["relpath"].startswith("attachments/")

    bad_att = client.post(
        "/api/chat/attachments",
        files={"file": ("malware.exe", b"MZ", "application/octet-stream")},
    )
    assert bad_att.status_code == 400


def test_rebalance_action_delete_edit_and_advisor_checklist_proposals(tmp_path: Path) -> None:
    app = create_portfolio_app(make_settings(tmp_path))
    alice = TestClient(app)
    bob = TestClient(app)
    user = login(alice, "alice@example.com")
    login(bob, "bob@example.com")

    db = app.state.db
    plan = db.create_rebalance_plan(
        user["id"],
        title="Advisor Action Checklist",
        mode="full_tax_aware",
        new_cash_usd=0.0,
        min_trade_usd=250.0,
        pricing_mode="statement",
        summary={},
        actions=[
            {"action": "sell", "ticker": "ACME", "amount_usd": 15000.0, "account_name": "Brokerage", "institution": "Schwab", "tax_bucket": "taxable", "rationale": "Harvest loss"},
            {"action": "buy", "ticker": "AVUV", "amount_usd": 15000.0, "account_name": "Brokerage", "institution": "Schwab", "tax_bucket": "taxable", "rationale": "Redeploy proceeds"},
            {"action": "buy", "ticker": "VGIT", "amount_usd": 25000.0, "account_name": "Brokerage", "institution": "Schwab", "tax_bucket": "taxable", "rationale": "Close bond gap"},
        ],
    )
    act_sell, act_avuv, act_vgit = plan["actions"]

    # 1. Advisor prompt must expose every individual checklist item with its exact action_id AND all holdings across accounts (not capped at 18!)
    many_holdings = [
        {"id": f"h_tax_{i}", "account_id": "acc_tax", "account_name": "Brokerage", "tax_bucket": "taxable", "ticker": f"ETF{i}", "name": f"ETF {i}", "effective_value_usd": 20000.0 - i * 250, "splits": []}
        for i in range(20)
    ] + [
        {"id": "h_ira_1", "account_id": "acc_ira", "account_name": "Retirement", "tax_bucket": "tax_deferred", "ticker": "DFAS", "name": "Dimensional US Small Cap", "effective_value_usd": 6000.0, "splits": []},
        {"id": "h_ira_2", "account_id": "acc_ira", "account_name": "Retirement", "tax_bucket": "tax_deferred", "ticker": "DFEM", "name": "Dimensional EM", "effective_value_usd": 5500.0, "splits": []},
    ]
    prompt = build_advisor_prompt(
        user_message="Drop VGIT and cut AVUV to $10k",
        overview={
            "total_value_usd": 400000.0,
            "leaf_allocations": [],
            "tax_buckets": [],
            "accounts": [
                {"id": "acc_tax", "name": "Brokerage", "institution": "Schwab", "tax_bucket": "taxable", "total_value_usd": 388500.0, "as_of_date": "2026-12-23", "holdings_count": 20},
                {"id": "acc_ira", "name": "Retirement", "institution": "Schwab", "tax_bucket": "tax_deferred", "total_value_usd": 11500.0, "as_of_date": "2026-12-23", "holdings_count": 2},
            ],
            "holdings": many_holdings,
            "guardrails": [],
        },
        policy={"drift_abs_threshold_pct": 3.0, "drift_rel_threshold_pct": 25.0},
        target_buckets=[],
        active_plan=plan,
        client_context={},
    )
    assert act_sell["id"] in prompt
    assert act_vgit["id"] in prompt
    assert "VGIT" in prompt
    assert "DFAS" in prompt and "DFEM" in prompt

    # 2. Bob cannot delete Alice's action; Alice can delete an individual item via DELETE endpoint
    assert bob.delete(f"/api/rebalance/actions/{act_sell['id']}").status_code == 404
    del_resp = alice.delete(f"/api/rebalance/actions/{act_sell['id']}")
    assert del_resp.status_code == 200
    assert len(db.get_rebalance_plan(user["id"], plan["id"])["actions"]) == 2

    # 3. Advisor 1-click proposals can update & remove specific checklist items
    md = f"""Updated your checklist as requested.

```portfolio-proposal
{{"proposal_type": "update_rebalance_action", "title": "Resize AVUV Buy to $10,000", "summary": "Adjust AVUV purchase amount to $10,000.", "payload": {{"action_id": "{act_avuv['id']}", "amount_usd": 10000.0, "rationale": "Scaled down AVUV buy"}}}}
```

```portfolio-proposal
{{"proposal_type": "remove_rebalance_action", "title": "Remove VGIT from Checklist", "summary": "Remove BUY VGIT from the active checklist.", "payload": {{"action_id": "{act_vgit['id']}"}}}}
```
"""
    _, props = extract_proposals_from_response(md)
    assert len(props) == 2

    thread = db.get_or_create_default_thread(user["id"])
    msg = db.add_chat_message(user["id"], thread["id"], role="assistant", content="Updated.")
    for p in props:
        saved = db.create_chat_proposal(user["id"], thread_id=thread["id"], message_id=msg["id"], **p)
        res = alice.post("/api/advisor/proposals/apply", json={"proposal_id": saved["id"]})
        assert res.status_code == 200

    final_actions = db.get_rebalance_plan(user["id"], plan["id"])["actions"]
    assert len(final_actions) == 1
    assert final_actions[0]["ticker"] == "AVUV"
    assert final_actions[0]["amount_usd"] == 10000.0
    assert final_actions[0]["rationale"] == "Scaled down AVUV buy"


def test_chat_thread_history_switch_and_delete(tmp_path: Path) -> None:
    app = create_portfolio_app(make_settings(tmp_path))
    alice = TestClient(app)
    bob = TestClient(app)
    user = login(alice, "alice@example.com")
    login(bob, "bob@example.com")

    db = app.state.db
    t1 = db.get_or_create_default_thread(user["id"])
    db.add_chat_message(user["id"], t1["id"], role="user", content="Original rebalancing plan walkthrough")

    # Starting a new thread keeps t1 saved in history!
    reset = alice.post("/api/chat/reset")
    assert reset.status_code == 200
    t2_id = reset.json()["thread"]["id"]
    assert t2_id != t1["id"]
    assert len(reset.json()["threads"]) == 2

    # Switch back to t1 via ?thread_id=
    back = alice.get(f"/api/chat/thread?thread_id={t1['id']}")
    assert back.status_code == 200
    assert back.json()["thread"]["id"] == t1["id"]
    assert len(back.json()["messages"]) == 1
    assert "Original rebalancing plan" in back.json()["messages"][0]["content"]

    # Bob cannot delete Alice's thread; Alice can delete t2
    assert bob.delete(f"/api/chat/threads/{t2_id}").status_code == 404
    deleted = alice.delete(f"/api/chat/threads/{t2_id}")
    assert deleted.status_code == 200
    assert len(deleted.json()["threads"]) == 1
    assert deleted.json()["thread"]["id"] == t1["id"]


def test_life_context_outside_assets_policy_and_advisor_runway(tmp_path: Path) -> None:
    app = create_portfolio_app(make_settings(tmp_path))
    client = TestClient(app)
    login(client, "alice@example.com")

    # Seed sample brokerage portfolio (~$230k investable)
    client.post("/api/demo/seed")
    ov_before = client.get("/api/portfolio/overview").json()
    investable_before = ov_before["total_value_usd"]

    patch = client.patch(
        "/api/policy",
        json={
            "current_age": 50,
            "annual_spending_usd": 120000.0,
            "other_annual_income_usd": 20000.0,
            "outside_assets": [
                {
                    "name": "Primary Home",
                    "category": "primary_residence",
                    "estimated_value_usd": 900000.0,
                    "debt_usd": 0.0,
                    "annual_cashflow_usd": -14000.0,
                    "notes": "Paid off",
                },
                {
                    "name": "City Condo",
                    "category": "secondary_residence",
                    "estimated_value_usd": 600000.0,
                    "debt_usd": 0.0,
                    "annual_cashflow_usd": -12000.0,
                    "notes": "Paid off",
                },
            ],
        },
    )
    assert patch.status_code == 200
    pol = patch.json()["policy"]
    assert pol["current_age"] == 50
    assert pol["annual_spending_usd"] == 120000.0
    assert len(pol["outside_assets"]) == 2

    # Outside assets MUST NOT alter investable brokerage totals or allocation percentages
    ov_after = client.get("/api/portfolio/overview").json()
    assert ov_after["total_value_usd"] == investable_before

    # Advisor prompt includes outside equity, combined net worth, withdrawal rate, and fixed-income runway
    prompt = build_advisor_prompt(
        user_message="How much can I spend per year without worrying?",
        overview=ov_after,
        policy=pol,
        target_buckets=ov_after["target_buckets"],
        active_plan=None,
        client_context={},
    )
    assert "Life Context & Outside Balance Sheet" in prompt
    assert "Current Age: 50" in prompt
    assert "Target Annual Spending: $120,000/yr" in prompt
    assert "Fixed-Income + Cash Runway" in prompt
    assert "$1,500,000 net equity" in prompt
    assert "Primary Home" in prompt and "City Condo" in prompt


def test_streaming_proposal_sanitizer_zero_leak_incremental_and_sse(tmp_path: Path) -> None:
    full_response = (
        "Here is a quick check:\n"
        "```python\n"
        "print(2 + 2)\n"
        "```\n"
        "And here is your 1-click update:\n"
        "```portfolio-proposal\n"
        '{"proposal_type": "update_policy", "title": "Raise Flyer Cap to 5%", "summary": "Sets cap to 5%.", "payload": {"max_flyer_sleeve_pct": 5.0}}\n'
        "```\n"
        "All done! Keep `VTI` steady."
    )

    # 1. Character-by-character incremental streaming must never emit raw proposal JSON or fence
    san = StreamingProposalSanitizer("portfolio-proposal")
    emitted_parts: list[str] = []
    building_events: list[dict] = []
    for ch in full_response:
        delta, prop_ev = san.feed_chunk(ch)
        if delta:
            emitted_parts.append(delta)
        if prop_ev:
            building_events.append(prop_ev)
    tail = san.flush_chunk()
    if tail:
        emitted_parts.append(tail)

    streamed_text = "".join(emitted_parts)
    assert "portfolio-proposal" not in streamed_text
    assert "max_flyer_sleeve_pct" not in streamed_text
    assert "```python\nprint(2 + 2)\n```" in streamed_text
    assert "All done! Keep `VTI` steady." in streamed_text
    assert building_events
    assert any("Raise Flyer Cap to 5%" in ev["titles"] for ev in building_events)

    # 2. Trailing non-proposal backticks are flushed cleanly on stream end
    san2 = StreamingProposalSanitizer("portfolio-proposal")
    d1, ev1 = san2.feed_chunk("Note: ``")
    assert d1 == "Note: "
    assert ev1 is None
    assert san2.flush_chunk() == "``"

    # 3. End-to-end /api/advisor/stream SSE route masks proposal JSON over the wire
    app = create_portfolio_app(make_settings(tmp_path))

    async def _fake_run_turn(**_kwargs):
        yield {"type": "init", "conversation_id": "conv_test", "model": "test-model"}
        for piece in [
            "Summary before proposal.\n``",
            '`portfolio-proposal\n{"proposal_type": "update_policy", ',
            '"title": "Update IPS", "summary": "Updates IPS.", ',
            '"payload": {"ips_notes": "Stay the course."}}\n```',
            "\nDone!",
        ]:
            yield {"type": "delta", "text": piece}
        yield {
            "type": "result",
            "conversation_id": "conv_test",
            "status": "SUCCESS",
            "response": (
                "Summary before proposal.\n```portfolio-proposal\n"
                '{"proposal_type": "update_policy", "title": "Update IPS", '
                '"summary": "Updates IPS.", "payload": {"ips_notes": "Stay the course."}}\n'
                "```\nDone!"
            ),
            "error": "",
            "usage": {},
            "duration_seconds": 0.4,
        }

    app.state.runner.run_turn = _fake_run_turn
    app.state.market.get_treasury_yield_curve = lambda: {"available": False}

    client = TestClient(app)
    login(client, "alice@example.com")
    resp = client.post("/api/advisor/stream", json={"message": "Update my IPS notes."})
    assert resp.status_code == 200
    raw_sse = resp.text

    events: list[tuple[str, dict]] = []
    for block in raw_sse.strip().split("\n\n"):
        ev_name = ""
        data_line = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                data_line += line[5:].strip()
        if ev_name and data_line:
            events.append((ev_name, json.loads(data_line)))

    delta_text = "".join(payload["text"] for name, payload in events if name == "delta")
    assert "Summary before proposal." in delta_text
    assert "Done!" in delta_text
    assert "portfolio-proposal" not in delta_text
    assert "ips_notes" not in delta_text

    prop_events = [payload for name, payload in events if name == "proposal_building"]
    assert prop_events
    assert any("Update IPS" in ev["titles"] for ev in prop_events)

    done_events = [payload for name, payload in events if name == "done"]
    assert len(done_events) == 1
    assert len(done_events[0]["message"]["proposals"]) == 1
    assert done_events[0]["message"]["proposals"][0]["title"] == "Update IPS"
    assert done_events[0]["message"]["context"]["model"] == "test-model"

    # Thread endpoint exposes default_model
    thr = client.get("/api/chat/thread").json()
    assert thr["default_model"]


def test_nested_client_temp_id_buckets_and_trade_account_update(tmp_path: Path) -> None:
    app = create_portfolio_app(make_settings(tmp_path))
    alice = TestClient(app)
    login(alice, "alice@example.com")
    assert alice.post("/api/demo/seed").status_code == 200

    # Create parent + children in one shot using client temp IDs (no prior save needed)
    res = alice.put(
        "/api/targets",
        json={
            "buckets": [
                {"id": "tmp_bkt_1", "parent_id": None, "name": "Equities", "target_pct": 80, "color": "#1e663b"},
                {"id": "tmp_bkt_2", "parent_id": "tmp_bkt_1", "name": "US Stocks", "target_pct": 55, "color": "#2f7da3"},
                {"id": "tmp_bkt_3", "parent_id": "tmp_bkt_1", "name": "Intl Stocks", "target_pct": 25, "color": "#58a6ff"},
                {"id": "tmp_bkt_4", "parent_id": None, "name": "Bonds", "target_pct": 20, "color": "#9e5210"},
            ]
        },
    )
    assert res.status_code == 200
    buckets = res.json()["target_buckets"]
    eq = next(b for b in buckets if b["name"] == "Equities")
    us = next(b for b in buckets if b["name"] == "US Stocks")
    intl = next(b for b in buckets if b["name"] == "Intl Stocks")
    assert us["parent_id"] == eq["id"]
    assert intl["parent_id"] == eq["id"]

    # Manual trade create + account reassignment via PATCH
    ov = alice.get("/api/portfolio/overview").json()
    acc1, acc2 = ov["accounts"][0], ov["accounts"][1]
    plan = alice.post("/api/rebalance/plans", json={"title": "Manual Test", "empty": True}).json()["plan"]
    act = alice.post(
        f"/api/rebalance/plans/{plan['id']}/actions",
        json={
            "account_id": acc1["id"],
            "account_name": acc1["name"],
            "institution": acc1["institution"],
            "tax_bucket": acc1["tax_bucket"],
            "action": "buy",
            "ticker": "VXUS",
            "amount_usd": 2500.0,
        },
    ).json()["action"]
    updated = alice.patch(
        f"/api/rebalance/actions/{act['id']}",
        json={"account_id": acc2["id"], "amount_usd": 3000.0},
    ).json()["action"]
    assert updated["account_id"] == acc2["id"]
    assert updated["account_name"] == acc2["name"]
    assert updated["amount_usd"] == 3000.0


def test_market_quote_endpoint_cache_lookup_and_graceful_fallback(tmp_path: Path, monkeypatch) -> None:
    app = create_portfolio_app(make_settings(tmp_path))
    alice = TestClient(app)

    # Requires auth
    assert alice.get("/api/market/quote?ticker=VTI").status_code == 401
    login(alice, "alice@example.com")

    # Non-quotable CUSIP returns graceful unavailable response
    cusip_res = alice.get("/api/market/quote?ticker=912828YV6")
    assert cusip_res.status_code == 200
    assert cusip_res.json()["available"] is False

    # Fake market refresh returns quote & metadata
    def fake_refresh(symbols, *, force=False, include_analytics=False):
        assert symbols == ["VTI"]
        return {
            "VTI": {
                "symbol": "VTI",
                "name": "Vanguard Total Stock Market ETF",
                "quote_price": 285.42,
                "currency": "USD",
                "sector": "",
                "quote_type": "ETF",
                "quote_as_of": "2026-12-24T15:00:00Z",
            }
        }

    monkeypatch.setattr(app.state.market, "refresh_symbols", fake_refresh)
    ok_res = alice.get("/api/market/quote?ticker=vti")
    assert ok_res.status_code == 200
    body = ok_res.json()
    assert body["available"] is True
    assert body["ticker"] == "VTI"
    assert body["name"] == "Vanguard Total Stock Market ETF"
    assert body["price_usd"] == 285.42
    assert body["suggested_asset_kind"] == "etf"

    # Provider error degrades gracefully without HTTP 500
    def failing_refresh(symbols, *, force=False, include_analytics=False):
        raise RuntimeError("Upstream market feed timeout")

    monkeypatch.setattr(app.state.market, "refresh_symbols", failing_refresh)
    fail_res = alice.get("/api/market/quote?ticker=MSFT")
    assert fail_res.status_code == 200
    fail_body = fail_res.json()
    assert fail_body["available"] is False
    assert "timeout" in fail_body["error"].lower()


def test_treasury_curve_endpoint_snapshot_diff_and_whatif_comparison_payloads(tmp_path: Path, monkeypatch) -> None:
    app = create_portfolio_app(make_settings(tmp_path))
    alice = TestClient(app)
    bob = TestClient(app)

    # 1. /api/market/treasury-curve requires authentication
    assert alice.get("/api/market/treasury-curve").status_code == 401

    login(alice, "alice@example.com")
    login(bob, "bob@example.com")

    curve_calls: list[bool] = []

    def fake_curve(*, force: bool = False):
        curve_calls.append(force)
        return {
            "available": True,
            "as_of_date": "2026-12-24",
            "nominal_par_yields_pct": {"1M": 4.3, "2Y": 4.75, "5Y": 4.82, "10Y": 5.01, "30Y": 5.18},
            "tips_real_yields_pct": {"5Y": 2.61, "10Y": 2.84, "30Y": 2.95},
            "breakeven_inflation_pct": {"5Y": 2.21, "10Y": 2.17, "30Y": 2.23},
            "source": "U.S. Department of the Treasury (home.treasury.gov)",
        }

    monkeypatch.setattr(app.state.market, "get_treasury_yield_curve", fake_curve)

    r_curve = alice.get("/api/market/treasury-curve")
    assert r_curve.status_code == 200
    body = r_curve.json()["curve"]
    assert body["available"] is True
    assert body["nominal_par_yields_pct"]["10Y"] == 5.01
    assert body["tips_real_yields_pct"]["10Y"] == 2.84
    assert body["breakeven_inflation_pct"]["10Y"] == 2.17
    assert curve_calls == [False]

    r_force = alice.get("/api/market/treasury-curve?force=true")
    assert r_force.status_code == 200
    assert curve_calls == [False, True]

    # 2. Multi-snapshot account with bond CUSIP -> verify overview maturity fields + GET /api/snapshots/{id} diff payload & isolation
    acc = alice.post(
        "/api/accounts",
        json={"name": "Schwab Brokerage", "institution": "Charles Schwab", "tax_bucket": "taxable"},
    ).json()["account"]

    snap1 = alice.post(
        f"/api/accounts/{acc['id']}/snapshots",
        json={
            "as_of_date": "2026-09-30",
            "holdings": [
                {"ticker": "VTI", "name": "Vanguard Total Stock ETF", "shares": 100, "price_usd": 290.0, "market_value_usd": 29000.0, "cost_basis_usd": 20000.0},
                {"ticker": "QQQ", "name": "Invesco QQQ Trust", "shares": 20, "price_usd": 500.0, "market_value_usd": 10000.0, "cost_basis_usd": 12000.0},
            ],
        },
    ).json()["snapshot"]

    snap2 = alice.post(
        f"/api/accounts/{acc['id']}/snapshots",
        json={
            "as_of_date": "2026-12-24",
            "holdings": [
                {"ticker": "VTI", "name": "Vanguard Total Stock ETF", "shares": 110, "price_usd": 300.0, "market_value_usd": 33000.0, "cost_basis_usd": 23000.0},
                {"ticker": "91282C001", "name": "US TREASU NT 4.125%10/31/27", "shares": 10000, "price_usd": 100.0, "market_value_usd": 10000.0, "cost_basis_usd": 9950.0},
            ],
        },
    ).json()["snapshot"]

    ov = alice.get("/api/portfolio/overview").json()
    bond_h = next(h for h in ov["holdings"] if h["ticker"] == "91282C001")
    assert bond_h["is_cusip"] is True
    assert bond_h["maturity_date"] == "2027-10-31"
    assert bond_h["coupon_pct"] == 4.125
    assert bond_h["maturity_years"] is not None

    # Snapshot detail route returns full holdings for Alice and 404 for Bob
    d1 = alice.get(f"/api/snapshots/{snap1['id']}")
    d2 = alice.get(f"/api/snapshots/{snap2['id']}")
    assert d1.status_code == 200 and d2.status_code == 200
    assert {h["ticker"] for h in d1.json()["snapshot"]["holdings"]} == {"VTI", "QQQ"}
    assert {h["ticker"] for h in d2.json()["snapshot"]["holdings"]} == {"VTI", "91282C001"}
    assert bob.get(f"/api/snapshots/{snap2['id']}").status_code == 404

    # 3. What-If analysis returns allocation_impact and saved scenario preserves full last_result metrics
    wif = alice.post(
        "/api/whatif/analyze",
        json={
            "ticker": "NVDA",
            "funding_source": "new_cash",
            "target_account_id": acc["id"],
            "sizing_mode": "pct_portfolio",
            "sizing_value": 2.0,
            "refresh_market": False,
        },
    )
    assert wif.status_code == 200
    res = wif.json()["result"]
    assert res["allocation_impact"]
    assert all("before_pct" in row and "after_pct" in row and "delta_pct" in row for row in res["allocation_impact"])

    saved = alice.post(
        "/api/whatif/scenarios",
        json={
            "name": "NVDA (2% of Portfolio)",
            "ticker": "NVDA",
            "funding_source": "new_cash",
            "target_account_id": acc["id"],
            "sizing_mode": "pct_portfolio",
            "sizing_value": 2.0,
            "last_result": res,
        },
    )
    assert saved.status_code == 200
    listed = alice.get("/api/whatif/scenarios").json()["scenarios"]
    assert len(listed) == 1
    assert listed[0]["last_result"]["trade_usd"] == res["trade_usd"]
    assert listed[0]["last_result"]["overlap"]["total_effective_pct"] == res["overlap"]["total_effective_pct"]
    assert listed[0]["last_result"]["allocation_impact"] == res["allocation_impact"]


def test_custom_prompt_override_active_tab_and_sandbox_isolation(tmp_path: Path, monkeypatch) -> None:
    cfg = make_settings(tmp_path)
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    (cfg.data_dir / "custom_prompt.md").write_text(
        "Prefer low-cost Vanguard ETFs and highlight state-tax-exempt Treasuries.",
        encoding="utf-8",
    )

    app = create_portfolio_app(cfg)
    captured: list[dict] = []

    async def _fake_run_turn(**kwargs):
        captured.append(kwargs)
        yield {"type": "init", "conversation_id": "conv_cp", "model": "test-model"}
        yield {
            "type": "result",
            "conversation_id": "conv_cp",
            "status": "SUCCESS",
            "response": "Noted.",
            "error": "",
            "usage": {},
            "duration_seconds": 0.2,
        }

    app.state.runner.run_turn = _fake_run_turn
    app.state.market.get_treasury_yield_curve = lambda: {"available": False}

    client = TestClient(app)
    login(client, "alice@example.com")
    resp = client.post(
        "/api/advisor/stream",
        json={"message": "How should I invest new cash?", "context": {"active_tab": "rebalance"}},
    )
    assert resp.status_code == 200
    assert len(captured) == 1
    assert "Prefer low-cost Vanguard ETFs and highlight state-tax-exempt Treasuries." in captured[0]["prompt"]
    assert captured[0]["active_tab"] == "rebalance"

    # Verify DockerAgyRunner isolates admin OAuth dir and applies sandbox resource overrides
    src_admin = cfg.admin_gemini_dir
    assert src_admin is not None
    (src_admin / "antigravity-cli").mkdir(parents=True)
    (src_admin / "antigravity-cli" / "antigravity-oauth-token-unified").write_text("tok", encoding="utf-8")
    (src_admin / "conversation_summaries.db").write_text("sqlite-lock", encoding="utf-8")
    monkeypatch.setenv("TOOLBOX_SANDBOX_MEMORY", "3g")
    real_runner = DockerAgyRunner(cfg)
    cmd, env_file, auth_mode = real_runner._build_docker_cmd(
        container_name="app-run-portfolio-test",
        user_id="usr_1",
        user_role="admin",
        workspace_dir=cfg.user_workspace_dir("usr_1"),
        prompt="hello",
        model="gemini-4-neon-medium",
        effort="medium",
    )
    assert env_file is None
    assert auth_mode == "subscription"
    assert "wake-hub.keep-awake=true" in cmd
    assert "--memory=3g" in cmd
    iso_dir = cfg.users_dir / "usr_1" / "gemini-state" / "admin"
    assert f"{iso_dir}:/home/student/.gemini" in cmd
    assert f"{src_admin}:/home/student/.gemini" not in cmd
    assert (iso_dir / "antigravity-cli" / "antigravity-oauth-token-unified").is_file()
    assert not (iso_dir / "conversation_summaries.db").exists()


def test_quota_enforced_for_usd_limits_and_parse_with_ai(tmp_path: Path) -> None:
    cfg = replace(
        make_settings(tmp_path),
        member_monthly_usd_limit=0.05,
        app_monthly_usd_limit=0.10,
    )
    app = create_portfolio_app(cfg)
    db = app.state.db
    bob = TestClient(app)
    alice = TestClient(app)
    bob_user = login(bob, "bob@example.com")
    login(alice, "alice@example.com")

    # Stage an import for Bob so parse-with-ai can be exercised
    imp = db.create_staged_import(
        bob_user["id"],
        filename="statement.pdf",
        source_type="pdf",
        raw_file_path="",
        status="needs_ai_parse",
        parsed_payload={"is_scanned": False},
    )

    # Record $0.06 usage for Bob -> exceeds member_monthly_usd_limit ($0.05)
    db.log_usage(
        user_id=bob_user["id"],
        email=bob_user["email"],
        user_role="member",
        auth_mode="api_key",
        workflow="chat",
        model="gemini-4-neon-high",
        usage={"input_tokens": 5000, "output_tokens": 6000, "total_tokens": 11000},
        duration_seconds=1.2,
    )

    # All three AI endpoints must reject Bob with 429
    r_chat = bob.post("/api/advisor/stream", json={"message": "Analyze drift"})
    assert r_chat.status_code == 429

    r_ext = bob.post("/api/holdings/extract-screenshot", data={"text": "AAPL 10 shares"})
    assert r_ext.status_code == 429

    r_parse = bob.post(f"/api/imports/{imp['id']}/parse-with-ai")
    assert r_parse.status_code == 429

    # PORTFOLIO-6: Local CSV upload, commit, and discard MUST NOT be blocked by monthly AI budget!
    csv_body = (
        "Account Number,Account Name,Symbol,Description,Quantity,Last Price,Current Value,Cost Basis Total\n"
        "Z11112222,Bob Brokerage,VTI,Vanguard Total Stock ETF,10,$300.00,$3000.00,$2500.00\n"
    )
    up_csv1 = bob.post(
        "/api/imports/upload",
        files={"file": ("local1.csv", csv_body.encode("utf-8"), "text/csv")},
    )
    assert up_csv1.status_code == 200
    imp_csv1 = up_csv1.json()["import"]
    # Unused GET /api/imports/{import_id} route is removed (405 Method Not Allowed)
    assert bob.get(f"/api/imports/{imp_csv1['id']}").status_code == 405
    # Local CSV commit succeeds despite exhausted AI budget
    commit_csv = bob.post(f"/api/imports/{imp_csv1['id']}/commit", json={})
    assert commit_csv.status_code == 200

    up_csv2 = bob.post(
        "/api/imports/upload",
        files={"file": ("local2.csv", csv_body.encode("utf-8"), "text/csv")},
    )
    assert up_csv2.status_code == 200
    # Local CSV discard succeeds despite exhausted AI budget
    discard_csv = bob.post(f"/api/imports/{up_csv2.json()['import']['id']}/discard")
    assert discard_csv.status_code == 200

    # Record another $0.06 -> exceeds app_monthly_usd_limit ($0.10); even admin direct API extract is blocked!
    db.log_usage(
        user_id=bob_user["id"],
        email=bob_user["email"],
        user_role="member",
        auth_mode="api_key",
        workflow="chat",
        model="gemini-4-neon-high",
        usage={"input_tokens": 5000, "output_tokens": 6000, "total_tokens": 11000},
        duration_seconds=1.0,
    )
    r_admin_ext = alice.post("/api/holdings/extract-screenshot", data={"text": "AAPL 10 shares"})
    assert r_admin_ext.status_code == 429


def test_openapi_lockdown_capped_upload_413_and_heic_offload(tmp_path: Path, monkeypatch) -> None:
    from toolbox_core.uploads import UploadError

    app = create_portfolio_app(make_settings(tmp_path))
    client = TestClient(app)

    assert app.openapi_url is None and app.docs_url is None and app.redoc_url is None
    for doc_path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(doc_path).status_code == 404

    login(client, "alice@example.com")

    # HEIC attachment delegates to shared process_image_bytes off-loop
    called: list[tuple[bytes, str]] = []

    def fake_process(raw: bytes, ext: str, **_kwargs: Any) -> tuple[bytes, str, str]:
        called.append((raw, ext))
        return b"\xff\xd8\xff\xe0converted", ".jpg", "image/jpeg"

    monkeypatch.setattr("app.routes.advisor.process_image_bytes", fake_process)
    ok_heic = client.post(
        "/api/chat/attachments",
        files={"file": ("statement.heic", b"fake-heic-bytes", "image/heic")},
    )
    assert ok_heic.status_code == 200
    assert called == [(b"fake-heic-bytes", ".heic")]
    assert ok_heic.json()["attachment"]["relpath"].endswith(".jpg")

    # UploadError from process_image_bytes (e.g., pixel bomb) returns clean 400
    def fail_process(_raw: bytes, _ext: str, **_kwargs: Any) -> tuple[bytes, str, str]:
        raise UploadError("Image dimensions exceed limit.")

    monkeypatch.setattr("app.routes.advisor.process_image_bytes", fail_process)
    bad_heic = client.post(
        "/api/chat/attachments",
        files={"file": ("bomb.heic", b"fake-heic", "image/heic")},
    )
    assert bad_heic.status_code == 400

    # Oversized upload rejected cleanly with HTTP 413 by capped streaming parser
    monkeypatch.setattr("app.routes.deps.MAX_UPLOAD_BYTES", 1024)
    resp_413 = client.post(
        "/api/chat/attachments",
        files={"file": ("huge.png", b"x" * 2048, "image/png")},
    )
    assert resp_413.status_code == 413


def test_wave_b_rebalance_preview_xray_er_override_and_review_ledger_apis(tmp_path: Path) -> None:
    app = create_portfolio_app(make_settings(tmp_path))
    alice = TestClient(app)
    bob = TestClient(app)
    user = login(alice, "alice@example.com")
    login(bob, "bob@example.com")

    assert alice.post("/api/demo/seed").status_code == 200
    ov0 = alice.get("/api/portfolio/overview").json()
    tax_acc = next(a for a in ov0["accounts"] if a["tax_bucket"] == "taxable")
    roth_acc = next(a for a in ov0["accounts"] if a["tax_bucket"] == "tax_free")

    # Add QQQ at a taxable loss AND in Roth IRA to exercise automatic cross-account wash-sale enrichment
    assert (
        alice.post(
            f"/api/accounts/{tax_acc['id']}/snapshots",
            json={
                "as_of_date": "2026-12-20",
                "holdings": [
                    {"ticker": "VTI", "name": "Vanguard Total Stock ETF", "shares": 400, "price_usd": 300.0, "market_value_usd": 120000.0, "cost_basis_usd": 70000.0},
                    {"ticker": "QQQ", "name": "Invesco QQQ Trust", "shares": 40, "price_usd": 500.0, "market_value_usd": 20000.0, "cost_basis_usd": 25000.0},
                    {"ticker": "SPAXX", "name": "Fidelity Money Market", "shares": 15000, "price_usd": 1.0, "market_value_usd": 15000.0, "is_cash": True},
                ],
            },
        ).status_code
        == 200
    )
    assert (
        alice.post(
            f"/api/accounts/{roth_acc['id']}/snapshots",
            json={
                "as_of_date": "2026-12-20",
                "holdings": [
                    {"ticker": "VTI", "name": "Vanguard Total Stock ETF", "shares": 100, "price_usd": 300.0, "market_value_usd": 30000.0},
                    {"ticker": "QQQ", "name": "Invesco QQQ Trust", "shares": 10, "price_usd": 500.0, "market_value_usd": 5000.0},
                    {"ticker": "VXUS", "name": "Vanguard Total Intl ETF", "shares": 250, "price_usd": 60.0, "market_value_usd": 15000.0},
                ],
            },
        ).status_code
        == 200
    )

    # 1. PORTFOLIO-1: Preview across all 3 modes + stage into persistent checklist with automatic wash-sale & est_tax_usd
    for mode, body in (
        ("deploy_cash", {"mode": "deploy_cash", "new_cash_usd": 5000.0}),
        ("raise_cash", {"mode": "raise_cash", "cash_withdraw_usd": 20000.0}),
        ("full_tax_aware", {"mode": "full_tax_aware", "new_cash_usd": 2000.0}),
    ):
        prev = alice.post("/api/rebalance/preview", json=body)
        assert prev.status_code == 200
        draft = prev.json()["draft"]
        assert draft["mode"] == mode
        assert len(draft["actions"]) >= 1

    stage_draft = alice.post(
        "/api/rebalance/preview", json={"mode": "full_tax_aware", "new_cash_usd": 1000.0}
    ).json()["draft"]
    staged = alice.post(
        "/api/rebalance/plans",
        json={
            "title": "Wave B Staged Draft",
            "mode": stage_draft["mode"],
            "new_cash_usd": stage_draft["new_cash_usd"],
            "empty": False,
            "summary": stage_draft["summary"],
            "actions": stage_draft["actions"],
        },
    )
    assert staged.status_code == 200
    plan = staged.json()["plan"]
    assert len(plan["actions"]) == len(stage_draft["actions"])

    # Adding a manual taxable sell of QQQ auto-flags wash_sale_warning and persists est_tax_usd
    added = alice.post(
        f"/api/rebalance/plans/{plan['id']}/actions",
        json={
            "account_id": tax_acc["id"],
            "account_name": tax_acc["name"],
            "institution": tax_acc["institution"],
            "tax_bucket": "taxable",
            "action": "sell",
            "ticker": "QQQ",
            "amount_usd": 5000.0,
            "est_tax_usd": 125.5,
        },
    )
    assert added.status_code == 200
    act = added.json()["action"]
    assert act["wash_sale_warning"] is True
    assert act["est_tax_usd"] == 125.5

    patched = alice.patch(f"/api/rebalance/actions/{act['id']}", json={"est_tax_usd": 0.0})
    assert patched.status_code == 200
    assert patched.json()["action"]["est_tax_usd"] == 0.0

    # 2. PORTFOLIO-2: Classification expense_ratio_pct validation & live fee_summary update + advisor state export
    us_bid = next(b["id"] for b in ov0["target_buckets"] if b["slug"] == "us_equity")
    assert (
        alice.put(
            "/api/classifications",
            json={
                "symbol_key": "QQQ",
                "asset_kind": "etf",
                "splits": [{"bucket_id": us_bid, "weight_pct": 100.0}],
                "expense_ratio_pct": 15.0,  # > 10.0 rejected
            },
        ).status_code
        == 422
    )
    cls_ok = alice.put(
        "/api/classifications",
        json={
            "symbol_key": "QQQ",
            "asset_kind": "etf",
            "splits": [{"bucket_id": us_bid, "weight_pct": 100.0}],
            "expense_ratio_pct": 0.45,
        },
    )
    assert cls_ok.status_code == 200
    ov_after_er = alice.get("/api/portfolio/overview").json()
    qqq_fee_rows = [r for r in ov_after_er["fee_summary"]["holdings"] if r["ticker"] == "QQQ"]
    assert qqq_fee_rows and all(r["expense_ratio_pct"] == 0.45 for r in qqq_fee_rows)
    assert len(ov_after_er["top_underlying_stocks"]) >= 1

    # Verify advisor stream writes fee_summary and top_underlying_stocks into portfolio_state.json
    async def _noop_run_turn(**_kwargs):
        yield {"type": "init", "conversation_id": "conv_xray", "model": "test-model"}
        yield {
            "type": "result",
            "conversation_id": "conv_xray",
            "status": "SUCCESS",
            "response": "Checked X-Ray.",
            "error": "",
            "usage": {},
            "duration_seconds": 0.1,
        }

    app.state.runner.run_turn = _noop_run_turn
    app.state.market.get_treasury_yield_curve = lambda: {"available": False}
    assert alice.post("/api/advisor/stream", json={"message": "Review fees"}).status_code == 200
    state_json_path = app.state.settings.user_workspace_dir(user["id"]) / "advisor" / "portfolio_state.json"
    advisor_state = json.loads(state_json_path.read_text(encoding="utf-8"))
    assert "fee_summary" in advisor_state and "top_underlying_stocks" in advisor_state

    # 3. PORTFOLIO-3: Mark-reviewed backward compat (empty body) + structured {decision, note} + user isolation
    rev_empty = alice.post("/api/portfolio/mark-reviewed")
    assert rev_empty.status_code == 200
    assert rev_empty.json()["review_log"]["decision"] == "Stayed the Course"

    rev_full = alice.post(
        "/api/portfolio/mark-reviewed",
        json={"decision": "Rebalanced", "note": "Deployed $5k Q4 cash into VXUS and BND."},
    )
    assert rev_full.status_code == 200
    rev_body = rev_full.json()
    assert rev_body["review_log"]["decision"] == "Rebalanced"
    assert rev_body["review_log"]["note"] == "Deployed $5k Q4 cash into VXUS and BND."
    assert len(rev_body["review_logs"]) == 2
    assert rev_body["review_status"]["status"] == "on_track"

    alice_ov = alice.get("/api/portfolio/overview").json()
    assert len(alice_ov["review_logs"]) == 2
    bob_ov = bob.get("/api/portfolio/overview").json()
    assert bob_ov["review_logs"] == []


def test_polish_notes_endpoints_and_snapshot_reconciliation_updates(tmp_path: Path) -> None:
    app = create_portfolio_app(make_settings(tmp_path))
    alice = TestClient(app)
    bob = TestClient(app)
    login(alice, "alice@example.com")
    login(bob, "bob@example.com")

    # 1. POLISH-PORTFOLIO-2: accounts.notes create, display in overview, patch, clear, and user isolation
    acc_res = alice.post(
        "/api/accounts",
        json={
            "name": "Fidelity Taxable",
            "institution": "Fidelity",
            "tax_bucket": "taxable",
            "notes": "  Core taxable brokerage — keep low-turnover ETFs  ",
        },
    )
    assert acc_res.status_code == 200
    acc = acc_res.json()["account"]
    assert acc["notes"] == "Core taxable brokerage — keep low-turnover ETFs"

    ov1 = alice.get("/api/portfolio/overview").json()
    assert ov1["accounts"][0]["notes"] == "Core taxable brokerage — keep low-turnover ETFs"

    assert bob.patch(f"/api/accounts/{acc['id']}", json={"notes": "hijack"}).status_code == 404
    acc_patch = alice.patch(f"/api/accounts/{acc['id']}", json={"notes": "  Updated account note  "})
    assert acc_patch.status_code == 200
    assert acc_patch.json()["account"]["notes"] == "Updated account note"

    # 2. POLISH-PORTFOLIO-2 + POLISH-PORTFOLIO-3: holdings.notes + snapshot reconciliation recomputation
    snap_res = alice.post(
        f"/api/accounts/{acc['id']}/snapshots",
        json={
            "as_of_date": "2026-12-15",
            "reported_total_usd": 50000.0,
            "holdings": [
                {
                    "ticker": "VTI",
                    "name": "Vanguard Total Stock ETF",
                    "shares": 100,
                    "price_usd": 400.0,
                    "market_value_usd": 40000.0,
                    "notes": "Long-term core lot",
                }
            ],
        },
    )
    assert snap_res.status_code == 200
    snap = snap_res.json()["snapshot"]
    assert snap["reconciled"] is False
    assert snap["reported_total_usd"] == 50000.0
    assert snap["computed_total_usd"] == 40000.0
    hld = snap["holdings"][0]
    assert hld["notes"] == "Long-term core lot"

    # Patch holding notes cleanly (and verify Bob cannot touch Alice's holding)
    assert bob.patch(f"/api/holdings/{hld['id']}", json={"notes": "hijack"}).status_code == 404
    hld_patch = alice.patch(f"/api/holdings/{hld['id']}", json={"notes": "  Tax-loss swap candidate  "})
    assert hld_patch.status_code == 200
    assert hld_patch.json()["holding"]["notes"] == "Tax-loss swap candidate"
    ov2 = alice.get("/api/portfolio/overview").json()
    assert ov2["holdings"][0]["notes"] == "Tax-loss swap candidate"

    # Adding missing $10,000 holding reconciles the snapshot automatically
    added_h = alice.post(
        f"/api/snapshots/{snap['id']}/holdings",
        json={
            "ticker": "SPAXX",
            "name": "Fidelity Money Market",
            "shares": 10000,
            "price_usd": 1.0,
            "market_value_usd": 10000.0,
            "is_cash": True,
            "notes": "Settlement cash",
        },
    )
    assert added_h.status_code == 200
    cash_hld = added_h.json()["holding"]
    assert cash_hld["notes"] == "Settlement cash"

    snaps_after_add = alice.get(f"/api/snapshots?account_id={acc['id']}").json()["snapshots"]
    assert len(snaps_after_add) == 1
    assert snaps_after_add[0]["computed_total_usd"] == 50000.0
    assert snaps_after_add[0]["reconciled"] is True

    # Editing holding value below tolerance flips reconciled back to False
    assert alice.patch(f"/api/holdings/{cash_hld['id']}", json={"market_value_usd": 5000.0}).status_code == 200
    snap_after_edit = alice.get(f"/api/snapshots/{snap['id']}").json()["snapshot"]
    assert snap_after_edit["computed_total_usd"] == 45000.0
    assert snap_after_edit["reconciled"] is False

    # Deleting holding also keeps computed_total_usd & reconciled in sync
    assert alice.delete(f"/api/holdings/{cash_hld['id']}").status_code == 200
    snap_after_del = alice.get(f"/api/snapshots/{snap['id']}").json()["snapshot"]
    assert snap_after_del["computed_total_usd"] == 40000.0
    assert snap_after_del["reconciled"] is False

    # 3. POLISH-PORTFOLIO-2: whatif_scenarios.notes save, PATCH edit/clear preserving last_result, and isolation
    saved_wif = alice.post(
        "/api/whatif/scenarios",
        json={
            "name": "NVDA (1.5% of Core)",
            "ticker": "NVDA",
            "funding_source": "new_cash",
            "target_account_id": acc["id"],
            "sizing_mode": "pct_portfolio",
            "sizing_value": 1.5,
            "notes": "  Wait for earnings pullback  ",
            "last_result": {"trade_usd": 750.0, "ticker": "NVDA"},
        },
    )
    assert saved_wif.status_code == 200
    wif = saved_wif.json()["scenario"]
    assert wif["notes"] == "Wait for earnings pullback"

    assert bob.patch(f"/api/whatif/scenarios/{wif['id']}", json={"notes": "hijack"}).status_code == 404
    patched_wif = alice.patch(
        f"/api/whatif/scenarios/{wif['id']}",
        json={"notes": "  Keep under 2% cap; buy in Roth  "},
    )
    assert patched_wif.status_code == 200
    updated_wif = patched_wif.json()["scenario"]
    assert updated_wif["notes"] == "Keep under 2% cap; buy in Roth"
    assert updated_wif["last_result"] == {"trade_usd": 750.0, "ticker": "NVDA"}

    cleared_wif = alice.patch(f"/api/whatif/scenarios/{wif['id']}", json={"notes": ""})
    assert cleared_wif.status_code == 200
    assert cleared_wif.json()["scenario"]["notes"] == ""

    scenarios = alice.get("/api/whatif/scenarios").json()["scenarios"]
    assert len(scenarios) == 1
    assert scenarios[0]["notes"] == ""


def test_wave1_targets_undo_advisor_trade_enrichment_whatif_state_promote_live_and_account_archived(tmp_path: Path) -> None:
    """PORTFOLIO-3, PORTFOLIO-4, PORTFOLIO-6: update_targets Undo SQL, selected_plan_id + wash-sale/tax enrichment, classify_holding schema, saved whatif_scenarios in state/prompt, live promote-to-plan, and AccountUpdateRequest archived removal."""
    app = create_portfolio_app(make_settings(tmp_path))
    alice = TestClient(app)
    user = login(alice, "alice@example.com")
    db = app.state.db

    # 1. PORTFOLIO-3: Applying AND undoing update_targets (including nested parent/child) succeeds with HTTP 200
    orig_buckets = db.list_target_buckets(user["id"])
    orig_ids_and_pcts = [(b["id"], b["slug"], b["target_pct"], b["parent_id"]) for b in orig_buckets]

    thread = db.get_or_create_default_thread(user["id"])
    msg = db.add_chat_message(user["id"], thread["id"], role="assistant", content="Proposed targets.")
    p_targets = db.create_chat_proposal(
        user["id"],
        thread_id=thread["id"],
        message_id=msg["id"],
        action="update_targets",
        title="Switch to 70/30 nested",
        summary="Update target buckets to 70/30.",
        payload={
            "buckets": [
                {"slug": "equities", "name": "Equities", "target_pct": 70.0, "color": "#1e663b"},
                {"slug": "us_eq", "parent_slug": "equities", "name": "US Equity", "target_pct": 50.0, "color": "#1e663b"},
                {"slug": "intl_eq", "parent_slug": "equities", "name": "Intl Equity", "target_pct": 20.0, "color": "#2f7da3"},
                {"slug": "bonds", "name": "Bonds", "target_pct": 30.0, "color": "#7c65a9"},
            ]
        },
    )
    apply_t = alice.post("/api/advisor/proposals/apply", json={"proposal_id": p_targets["id"]})
    assert apply_t.status_code == 200
    assert apply_t.json()["proposal"]["status"] == "applied"
    assert len(db.list_target_buckets(user["id"])) == 4

    undo_t = alice.post("/api/advisor/proposals/undo", json={"proposal_id": p_targets["id"]})
    assert undo_t.status_code == 200
    assert undo_t.json()["proposal"]["status"] == "undone"
    restored = db.list_target_buckets(user["id"])
    assert [(b["id"], b["slug"], b["target_pct"], b["parent_id"]) for b in restored] == orig_ids_and_pcts

    # 2. PORTFOLIO-3: selected_plan_id routing + wash-sale & est_tax_usd enrichment in _apply_add_rebalance_action
    acc_tax = alice.post(
        "/api/accounts",
        json={"name": "Taxable Brokerage", "institution": "Fidelity", "tax_bucket": "taxable"},
    ).json()["account"]
    acc_roth = alice.post(
        "/api/accounts",
        json={"name": "Roth IRA", "institution": "Fidelity", "tax_bucket": "tax_free"},
    ).json()["account"]

    # PORTFOLIO-6: archived is removed from AccountUpdateRequest (PATCH ignores archived and keeps account active)
    patch_arch = alice.patch(f"/api/accounts/{acc_tax['id']}", json={"name": "Taxable Main", "archived": True})
    assert patch_arch.status_code == 200
    assert patch_arch.json()["account"]["name"] == "Taxable Main"
    assert patch_arch.json()["account"]["archived"] is False
    assert len(db.list_accounts(user["id"])) == 2

    snap_tax = alice.post(
        f"/api/accounts/{acc_tax['id']}/snapshots",
        json={
            "as_of_date": "2026-12-20",
            "holdings": [
                {"ticker": "VTI", "name": "Vanguard Total Stock", "shares": 100, "price_usd": 300.0, "market_value_usd": 30000.0, "cost_basis_usd": 15000.0},
                {"ticker": "QQQ", "name": "Invesco QQQ Trust", "shares": 20, "price_usd": 500.0, "market_value_usd": 10000.0, "cost_basis_usd": 14000.0},
            ],
        },
    ).json()["snapshot"]
    alice.post(
        f"/api/accounts/{acc_roth['id']}/snapshots",
        json={
            "as_of_date": "2026-12-20",
            "holdings": [
                {"ticker": "QQQ", "name": "Invesco QQQ Trust", "shares": 10, "price_usd": 500.0, "market_value_usd": 5000.0},
            ],
        },
    )

    plan_first = alice.post("/api/rebalance/plans", json={"title": "Checklist A", "empty": True}).json()["plan"]
    plan_second = alice.post("/api/rebalance/plans", json={"title": "Checklist B", "empty": True}).json()["plan"]

    p_sell_gain = db.create_chat_proposal(
        user["id"],
        thread_id=thread["id"],
        message_id=msg["id"],
        action="add_rebalance_action",
        title="Trim VTI",
        summary="Trim $10,000 of appreciated VTI.",
        payload={
            "account_id": acc_tax["id"],
            "action": "sell",
            "ticker": "VTI",
            "amount_usd": 10000.0,
        },
    )
    res_gain = alice.post(
        "/api/advisor/proposals/apply",
        json={"proposal_id": p_sell_gain["id"], "selected_plan_id": plan_first["id"]},
    )
    assert res_gain.status_code == 200
    # Landed on selected_plan_id (plan_first), NOT the newest plan (plan_second)
    p1_after = db.get_rebalance_plan(user["id"], plan_first["id"])
    p2_after = db.get_rebalance_plan(user["id"], plan_second["id"])
    assert p1_after is not None and len(p1_after["actions"]) == 1
    assert p2_after is not None and len(p2_after["actions"]) == 0
    # Proportional gain: ($15k gain * $10k/$30k) = $5k * 15% LTCG = $750
    assert p1_after["actions"][0]["est_tax_usd"] == 750.0

    p_sell_loss = db.create_chat_proposal(
        user["id"],
        thread_id=thread["id"],
        message_id=msg["id"],
        action="add_rebalance_action",
        title="Harvest QQQ loss",
        summary="Sell QQQ taxable loss lot.",
        payload={
            "account_id": acc_tax["id"],
            "action": "sell",
            "ticker": "QQQ",
            "amount_usd": 5000.0,
        },
    )
    res_loss = alice.post(
        "/api/advisor/proposals/apply",
        json={"proposal_id": p_sell_loss["id"], "selected_plan_id": plan_first["id"]},
    )
    assert res_loss.status_code == 200
    qqq_act = next(a for a in db.get_rebalance_plan(user["id"], plan_first["id"])["actions"] if a["ticker"] == "QQQ")
    assert qqq_act["wash_sale_warning"] is True
    assert "wash-sale" in qqq_act["tax_note"].lower()
    assert qqq_act["est_tax_usd"] == 0.0

    # 3. PORTFOLIO-3: classify_holding prompt schema documents expense_ratio_pct & sector; saved whatif_scenarios in state & prompt
    alice.post(
        "/api/whatif/scenarios",
        json={
            "name": "NVDA 2% Starter",
            "ticker": "NVDA",
            "funding_source": "new_cash",
            "target_account_id": acc_roth["id"],
            "sizing_mode": "pct_portfolio",
            "sizing_value": 2.0,
            "notes": "Wait for dip",
            "last_result": {"trade_usd": 900.0, "trade_pct_portfolio": 2.0, "overlap": {"total_effective_pct": 2.8}},
        },
    )
    captured_prompts: list[str] = []

    async def _capture_run_turn(**kwargs):
        captured_prompts.append(kwargs["prompt"])
        yield {"type": "init", "conversation_id": "conv_w1", "model": "test-model"}
        yield {
            "type": "result",
            "conversation_id": "conv_w1",
            "status": "SUCCESS",
            "response": "Reviewed.",
            "error": "",
            "usage": {},
            "duration_seconds": 0.1,
        }

    app.state.runner.run_turn = _capture_run_turn
    app.state.market.get_treasury_yield_curve = lambda: {"available": False}
    assert alice.post("/api/advisor/stream", json={"message": "Review my What-If scenarios"}).status_code == 200
    assert len(captured_prompts) == 1
    assert '"expense_ratio_pct"' in captured_prompts[0]
    assert '"sector"' in captured_prompts[0]
    assert "NVDA 2% Starter" in captured_prompts[0]

    state_json_path = app.state.settings.user_workspace_dir(user["id"]) / "advisor" / "portfolio_state.json"
    advisor_state = json.loads(state_json_path.read_text(encoding="utf-8"))
    assert "whatif_scenarios" in advisor_state
    assert len(advisor_state["whatif_scenarios"]) == 1
    assert advisor_state["whatif_scenarios"][0]["ticker"] == "NVDA"
    assert advisor_state["whatif_scenarios"][0]["notes"] == "Wait for dip"

    # 4. PORTFOLIO-4: /api/whatif/promote-to-plan honors pricing_mode="live" for new plan & trim_holding price/shares
    db.delete_rebalance_plan(user["id"], plan_first["id"])
    db.delete_rebalance_plan(user["id"], plan_second["id"])
    db.upsert_market_cache({"symbol": "VTI", "quote_price": 350.0, "quote_as_of": "2026-12-28T16:00:00Z"})
    vti_id = next(h["id"] for h in snap_tax["holdings"] if h["ticker"] == "VTI")
    prom_live = alice.post(
        "/api/whatif/promote-to-plan",
        json={
            "ticker": "NVDA",
            "funding_source": "trim_holding",
            "target_account_id": acc_tax["id"],
            "trim_holding_id": vti_id,
            "trade_usd": 3500.0,
            "pricing_mode": "live",
        },
    )
    assert prom_live.status_code == 200
    assert prom_live.json()["plan"]["pricing_mode"] == "live"
    added = prom_live.json()["added_actions"]
    sell_leg = next(a for a in added if a["action"] == "sell" and a["ticker"] == "VTI")
    assert sell_leg["est_price_usd"] == 350.0
    assert sell_leg["est_shares"] == 10.0
