from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_tax_app
from app.privacy import parse_tax_text_locally, scrub_pii
from app.prompts import StreamingProposalSanitizer, extract_proposals_from_response


def _make_settings(tmp_path: Path, allowlist_file: Path | None = None) -> Settings:
    return Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        tax_origin="http://testserver",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-tax-secret-key-0123456789abcdef",
        admin_emails=frozenset({"alice@example.com"}),
        member_emails=frozenset({"bob@example.com"}),
        gemini_api_key="",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-medium",
        admin_default_effort="medium",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email="alice@example.com",
        allowlist_file=allowlist_file,
    )


def _login(client: TestClient, email: str) -> dict:
    r = client.post("/api/auth/dev-login", json={"email": email})
    assert r.status_code == 200
    return r.json()["user"]


def test_pii_scrubber_and_local_form_parser() -> None:
    sample_w2 = (
        "Form W-2 Wage and Tax Statement 2026\n"
        "Employer's name: Acme Robotics Inc\n"
        "Employee's SSN: 123-45-6789\n"
        "EIN: 94-1234567\n"
        "DOB: 04/12/1988\n"
        "123 Market St Apt 4B\n"
        "Account Number: 987654321012\n"
        "Box 1 Wages, tips, other comp. $285,000.00\n"
        "Box 2 Federal income tax withheld $64,500.00\n"
        "Box 17 State income tax $24,000.00\n"
    )
    scrubbed, counts = scrub_pii(sample_w2)
    assert "123-45-6789" not in scrubbed
    assert "94-1234567" not in scrubbed
    assert "04/12/1988" not in scrubbed
    assert "987654321012" not in scrubbed
    assert "****1012" in scrubbed
    assert counts["ssn"] >= 1
    assert counts["ein"] >= 1

    parsed = parse_tax_text_locally(scrubbed, "w2_2026.pdf")
    assert parsed["form_type"] == "W-2"
    assert parsed["tax_year"] == 2026
    assert len(parsed["suggested_income"]) == 1
    assert parsed["suggested_income"][0]["amount_usd"] == 285_000.0
    assert parsed["suggested_income"][0]["fed_withheld_usd"] == 64_500.0


def test_streaming_proposal_sanitizer_zero_leak() -> None:
    s = StreamingProposalSanitizer("tax-proposal")
    c1, ev1 = s.feed_snapshot("Hello world\n```tax-pro")
    assert "tax-pro" not in c1
    assert ev1 is not None and ev1["building"] is True

    full = (
        "Here is your plan.\n\n"
        "```tax-proposal\n"
        '{"proposal_type":"update_profile","title":"Switch to 2027 Move","summary":"Set June 1 move date","payload":{"residency_mode":"part_year_ca_to_ny","move_date":"2027-06-01"}}\n'
        "```"
    )
    c2, _ = s.feed_snapshot(full)
    assert "tax-proposal" not in c2
    clean_md, props = extract_proposals_from_response(full)
    assert "tax-proposal" not in clean_md
    assert len(props) == 1
    assert props[0]["proposal_type"] == "update_profile"


def test_auth_isolation_csrf_bridges_demo_export_and_proposals(tmp_path: Path) -> None:
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    al_file = al_dir / "tax.json"
    al_file.write_text(json.dumps({"admins": ["alice@example.com"], "members": ["bob@example.com"]}), encoding="utf-8")

    fake_bridges = {
        "portfolio": {
            "found": True,
            "configured": True,
            "connected": True,
            "total_investable_usd": 2_500_000.0,
            "legacy_value_usd": 450_000.0,
            "accounts": [{"name": "Schwab Individual", "tax_bucket": "taxable"}],
        },
        "giving": {
            "found": True,
            "configured": True,
            "connected": True,
            "daf_stock_contributions_fmv_usd": 30_000.0,
            "daf_cash_contributions_fmv_usd": 0.0,
            "direct_charitable_grants_usd": 2_500.0,
            "total_deductible_giving_usd": 32_500.0,
            "avoided_capital_gains_usd": 22_500.0,
        },
        "spending": {
            "found": True,
            "configured": True,
            "connected": True,
            "tax_paid_usd": 14_000.0,
            "property_tax_usd": 16_000.0,
            "tax_payments": [
                {"tx_date": "2026-06-15", "amount_usd": 10_000.0, "kind": "payment", "jurisdiction": "federal", "merchant_name": "IRS"},
                {"tx_date": "2026-06-15", "amount_usd": 4_000.0, "kind": "payment", "jurisdiction": "ca", "merchant_name": "CA FTB"},
            ],
            "llc": {"gross_inflows_usd": 0.0, "gross_expenses_usd": 1_800.0, "tx_count": 4, "has_inflows": False},
        },
    }

    app = create_tax_app(_make_settings(tmp_path, allowlist_file=al_file), bridge_fetcher=lambda _e, _y: fake_bridges)
    c_alice = TestClient(app)
    c_bob = TestClient(app)

    assert c_alice.get("/healthz").json() == {"ok": True}
    assert c_alice.get("/api/overview").status_code == 401
    assert "suite" not in c_alice.get("/api/public-config").json()

    _login(c_alice, "alice@example.com")
    _login(c_bob, "bob@example.com")

    me_alice = c_alice.get("/api/me").json()
    assert me_alice["suite"]["suite_apps"][0]["key"] == "tax"

    # Cross-origin blocked
    assert c_alice.post("/api/income", json={"label": "Bad"}, headers={"Origin": "https://evil.example"}).status_code == 403

    # Demo seed + per-user isolation
    seed = c_alice.post("/api/demo/seed")
    assert seed.status_code == 200
    assert seed.json()["is_sample_data"] is True
    assert len(c_bob.get("/api/overview?tax_year=2026").json()["income_items"]) == 0

    # Sync all 3 bridges into Alice's 2026 return
    synced = c_alice.post("/api/bridges/sync", json={"tax_year": 2026, "source": "all"})
    assert synced.status_code == 200
    s_sum = synced.json()["summary"]
    assert s_sum["giving_items"] == 2
    assert s_sum["spending_payments"] == 2
    assert s_sum["expected_docs_added"] == 2

    # Export JSON packet & .ics reminders
    exp = c_alice.get("/api/export?format=json&tax_year=2026")
    assert exp.status_code == 200
    assert "tax-checkup-2026-packet.json" in exp.headers["content-disposition"]
    ics = c_alice.get("/api/reminders.ics?tax_year=2026")
    assert ics.status_code == 200
    assert "BEGIN:VCALENDAR" in ics.text
    assert "NYC DOF Primary Residence Exemption" in ics.text

    # Apply chat proposal
    db = app.state.db
    uid = me_alice["user"]["id"]
    thr = db.get_or_create_active_thread(uid)
    msg = db.add_chat_message(uid, thr["id"], role="assistant", content="Saved plan.")
    prop = db.create_chat_proposal(
        uid,
        thr["id"],
        msg["id"],
        proposal_type="update_tax_notes",
        title="Save Note",
        summary="Record CA LLC exit",
        payload={"mode": "append", "tax_notes": "Cancel CA LLC before Dec 31."},
    )
    ap = c_alice.post(f"/api/chat/proposals/{prop['id']}/apply?tax_year=2026")
    assert ap.status_code == 200
    assert ap.json()["proposal"]["status"] == "applied"
    assert "Cancel CA LLC before Dec 31." in c_alice.get("/api/overview?tax_year=2026").json()["profile"]["tax_notes"]

    # Live allowlist revocation immediately blocks Bob
    al_file.write_text(json.dumps({"admins": ["alice@example.com"], "members": []}), encoding="utf-8")
    assert c_bob.get("/api/overview?tax_year=2026").status_code == 403


def test_prior_1040_and_ca540_import_seeds_safe_harbor_and_yoy(tmp_path: Path) -> None:
    sample_1040 = (
        "Form 1040 U.S. Individual Income Tax Return 2025\n"
        "Your social security number: 123-45-6789\n"
        "Identity Protection PIN: 654321\n"
        "Routing number: 021000021\n"
        "Account number: 887766554433\n"
        "Line 1z Add lines 1a through 1h $340,000.00\n"
        "Line 2b Taxable interest $18,000.00\n"
        "Line 3a Qualified dividends $24,000.00\n"
        "Line 3b Ordinary dividends $27,500.00\n"
        "Line 7 Capital gain or (loss) $45,000.00\n"
        "Line 11 Adjusted gross income $430,500.00\n"
        "Line 12 Standard deduction or itemized deductions $58,000.00\n"
        "Line 24 Total tax (Line 24) $94,200.00\n"
        "Line 25d Federal income tax withheld $82,000.00\n"
        "Line 26 2025 estimated tax payments $12,000.00\n"
        "5b State and local real estate taxes $17,000.00\n"
        "8a Home mortgage interest and points $23,000.00\n"
        "12 Other than by cash or check $22,000.00\n"
        "Capital loss carryover to 2026 $4,500.00\n"
    )
    scrubbed, counts = scrub_pii(sample_1040)
    assert "123-45-6789" not in scrubbed
    assert "654321" not in scrubbed
    assert "021000021" not in scrubbed
    assert "887766554433" not in scrubbed
    assert counts["ssn"] >= 1
    assert counts["pins"] >= 1
    assert counts["routing_numbers"] >= 1

    parsed = parse_tax_text_locally(scrubbed, "2025_Form_1040.pdf")
    assert parsed["form_type"] == "Prior-1040"
    assert parsed["tax_year"] == 2025
    prs = parsed["prior_return_summary"]
    assert prs is not None
    assert prs["fed_agi_usd"] == 430_500.0
    assert prs["fed_total_tax_usd"] == 94_200.0
    assert prs["capital_loss_carryforward_usd"] == 4_500.0
    assert len(parsed["suggested_income"]) >= 4
    assert len(parsed["suggested_deductions"]) >= 3

    app = create_tax_app(_make_settings(tmp_path))
    client = TestClient(app)
    _login(client, "alice@example.com")

    # Add a 2026 income item so 2026 has active figures
    assert client.post(
        "/api/income",
        json={"tax_year": 2026, "category": "w2", "label": "2026 Salary", "amount_usd": 360_000.0},
    ).status_code == 200

    # 1. Import 2025 Form 1040 -> populates 2025 AND seeds 2026 safe harbor + carryforward
    imp_fed = client.post(
        "/api/documents/import-prior-return",
        json={
            "return_year": 2025,
            "active_tax_year": 2026,
            "form_type": "Prior-1040",
            "prior_return_summary": prs,
            "suggested_income": parsed["suggested_income"],
            "suggested_deductions": parsed["suggested_deductions"],
            "suggested_payments": parsed["suggested_payments"],
        },
    )
    assert imp_fed.status_code == 200
    body = imp_fed.json()
    assert body["imported"]["return_year"] == 2025
    assert body["imported"]["seeded_next_year"] == 2026
    st_2026 = body["state"]
    assert st_2026["profile"]["prior_year_fed_agi"] == 430_500.0
    assert st_2026["profile"]["prior_year_fed_tax"] == 94_200.0
    assert st_2026["profile"]["capital_loss_carryforward_usd"] == 4_500.0
    assert st_2026["yoy_diff"]["mode"] == "full"
    assert st_2026["yoy_diff"]["prior_year"] == 2025
    assert any(r["key"] == "fed_agi" for r in st_2026["yoy_diff"]["rows"])

    # 2. Import standalone CA Form 540 on top without wiping 2025 federal lines (and reclassifying Treasury interest!)
    imp_ca = client.post(
        "/api/documents/import-prior-return",
        json={
            "return_year": 2025,
            "active_tax_year": 2026,
            "form_type": "CA-540",
            "replace_existing_year_items": False,
            "prior_return_summary": {
                "return_year": 2025,
                "ca_total_tax_usd": 35_400.0,
                "treasury_interest_usd": 12_000.0,
            },
            "suggested_income": [],
            "suggested_deductions": [],
            "suggested_payments": [],
        },
    )
    assert imp_ca.status_code == 200
    assert imp_ca.json()["state"]["profile"]["prior_year_ca_tax"] == 35_400.0
    inc_2025 = client.get("/api/overview?tax_year=2025").json()["income_items"]
    assert any(i["category"] == "interest_treasury" and i["amount_usd"] == 12_000.0 for i in inc_2025)
    assert any(i["category"] == "w2" and i["amount_usd"] == 340_000.0 for i in inc_2025)


def test_payment_edit_year_reassignment_bridge_dedupe_and_confirmation_parser(tmp_path: Path) -> None:
    # 1. Local regex parser recognizes IRS Direct Pay / CA FTB payment confirmations
    receipt_txt = (
        "IRS Direct Pay Payment Confirmation\n"
        "Tax Year: 2025\n"
        "Payment Date: 2026-01-15\n"
        "Payment Amount: $10,000.00\n"
        "Form 1040-ES Estimated Tax\n"
    )
    parsed = parse_tax_text_locally(receipt_txt, "irs_direct_pay_2025_q4.pdf")
    assert parsed["form_type"] == "Payment-Confirmation"
    assert len(parsed["suggested_payments"]) == 1
    assert parsed["suggested_payments"][0]["jurisdiction"] == "federal"
    assert parsed["suggested_payments"][0]["payment_type"] == "estimated_q4"
    assert parsed["suggested_payments"][0]["amount_usd"] == 10_000.0
    assert parsed["suggested_payments"][0]["tax_year"] == 2025

    # 2. Dual-year Spending bridge sync + manual edit / year move deduping
    def _bridge_by_year(_email: str, yr: int) -> dict:
        if yr == 2026:
            return {
                "spending": {
                    "found": True,
                    "tax_year": 2026,
                    "tax_payments": [
                        {
                            "tx_date": "2026-07-15",
                            "amount_usd": 12_000.0,
                            "kind": "payment",
                            "jurisdiction": "federal",
                            "inferred_payment_type": "estimated_q3",
                            "merchant_name": "IRS USATAXPYMT",
                        }
                    ],
                }
            }
        if yr == 2025:
            return {
                "spending": {
                    "found": True,
                    "tax_year": 2025,
                    "tax_payments": [
                        {
                            "tx_date": "2026-01-15",
                            "amount_usd": 10_000.0,
                            "kind": "payment",
                            "jurisdiction": "federal",
                            "inferred_payment_type": "estimated_q4",
                            "merchant_name": "IRS USATAXPYMT",
                        },
                        {
                            "tx_date": "2026-05-01",
                            "amount_usd": 20_000.0,
                            "kind": "refund",
                            "jurisdiction": "federal",
                            "inferred_payment_type": "refund",
                            "merchant_name": "IRS TREAS 310 TAX REF",
                        },
                    ],
                }
            }
        return {}

    app = create_tax_app(_make_settings(tmp_path), bridge_fetcher=_bridge_by_year)
    client = TestClient(app)
    _login(client, "alice@example.com")

    # Syncing 2026 also populates 2025 automatically!
    sync1 = client.post("/api/bridges/sync", json={"tax_year": 2026, "source": "spending"})
    assert sync1.status_code == 200
    assert sync1.json()["summary"]["spending_payments"] == 1
    assert sync1.json()["summary"]["prior_year_spending_payments"] == 2

    pays_2026 = sync1.json()["state"]["tax_payments"]
    assert len(pays_2026) == 1
    pay_id = pays_2026[0]["id"]
    assert pays_2026[0]["payment_type"] == "estimated_q3"

    pays_2025 = client.get("/api/overview?tax_year=2025").json()["tax_payments"]
    assert len(pays_2025) == 2
    assert {p["payment_type"] for p in pays_2025} == {"estimated_q4", "refund"}

    # Edit the 2026 payment -> change to Q2 and move to 2025 (verify PATCH + source_origin='manual')
    patched = client.patch(
        f"/api/payments/{pay_id}?active_tax_year=2026",
        json={"tax_year": 2025, "payment_type": "estimated_q2", "memo": "Moved manually"},
    )
    assert patched.status_code == 200
    assert patched.json()["item"]["tax_year"] == 2025
    assert patched.json()["item"]["payment_type"] == "estimated_q2"
    assert patched.json()["item"]["source_origin"] == "manual"
    assert len(patched.json()["state"]["tax_payments"]) == 0

    # Re-syncing 2026 must NOT re-insert a duplicate of the manually moved payment!
    sync2 = client.post("/api/bridges/sync", json={"tax_year": 2026, "source": "spending"})
    assert sync2.status_code == 200
    assert len(sync2.json()["state"]["tax_payments"]) == 0
    pays_2025_after = client.get("/api/overview?tax_year=2025").json()["tax_payments"]
    assert len(pays_2025_after) == 3
    assert any(p["id"] == pay_id and p["payment_type"] == "estimated_q2" for p in pays_2025_after)


def _minimal_png_bytes() -> bytes:
    """Build a valid 1x1 RGB PNG byte string using stdlib only (no Pillow required)."""
    import struct
    import zlib

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\x96\x23\x3a")
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def test_advisor_screenshot_attachments_isolation_and_prompt(tmp_path: Path) -> None:
    from app.prompts import build_advisor_prompt
    from app.tax_engine import compute_tax_return

    png_bytes = _minimal_png_bytes()

    app = create_tax_app(_make_settings(tmp_path))
    c_alice = TestClient(app)
    c_bob = TestClient(app)
    u_alice = _login(c_alice, "alice@example.com")
    _login(c_bob, "bob@example.com")

    # 1. Rejects PDFs in Advisor attachments (directs to Documents tab)
    bad = c_alice.post(
        "/api/chat/attachments",
        files=[("files", ("return.pdf", b"%PDF-1.4 fake", "application/pdf"))],
    )
    assert bad.status_code == 400

    # 2. Uploads PNG screenshot cleanly and serves it ONLY to Alice
    up = c_alice.post(
        "/api/chat/attachments",
        files=[("files", ("irs_payments.png", png_bytes, "image/png"))],
    )
    assert up.status_code == 200
    att = up.json()["attachments"][0]
    fname = att["filename"]
    assert fname.endswith(".png")
    assert att["url"] == f"/api/chat/attachments/{fname}"

    got_alice = c_alice.get(att["url"])
    assert got_alice.status_code == 200
    assert got_alice.headers["content-type"].startswith("image/png")

    # Strict user isolation & path-traversal block
    assert c_bob.get(att["url"]).status_code == 404
    assert c_alice.get("/api/chat/attachments/..%2Ftax_state.json").status_code in {400, 404}

    # 3. Persists attachments on chat messages & wires /workspace/attachments/ into prompt
    db = app.state.db
    thr = db.get_or_create_active_thread(u_alice["id"])
    db.add_chat_message(u_alice["id"], thr["id"], role="user", content="Check these payments", attachments=[fname])
    msgs = c_alice.get(f"/api/chat/threads/{thr['id']}").json()["messages"]
    assert msgs[-1]["attachments"] == [fname]

    comp = compute_tax_return(
        profile={"tax_year": 2026, "filing_status": "single", "residency_mode": "ca_full"},
        income_items=[],
        deduction_items=[],
        tax_payments=[],
    )
    prompt = build_advisor_prompt(
        user_message="",
        tax_year=2026,
        computation=comp,
        profile={"filing_status": "single", "residency_mode": "ca_full"},
        side_entities=[],
        bridges={},
        attachments=[fname],
    )
    assert f"/workspace/attachments/{fname}" in prompt
    assert "read_file" in prompt

    # 4. Delete removes the file
    assert c_alice.delete(att["url"]).status_code == 200
    assert c_alice.get(att["url"]).status_code == 404


def test_advisor_update_and_delete_proposals_for_payments_income_deductions(tmp_path: Path) -> None:
    app = create_tax_app(_make_settings(tmp_path))
    client = TestClient(app)
    user = _login(client, "alice@example.com")
    uid = user["id"]
    db = app.state.db

    # Create sample rows in 2026
    pay1 = db.create_payment(uid, 2026, {"jurisdiction": "federal", "payment_type": "estimated_q1", "pay_date": "2026-01-15", "amount_usd": 10000.0, "source_origin": "spending_bridge"})
    pay2 = db.create_payment(uid, 2026, {"jurisdiction": "federal", "payment_type": "refund", "pay_date": "2026-05-01", "amount_usd": 20000.0, "source_origin": "spending_bridge"})
    inc1 = db.create_income(uid, 2026, {"category": "interest_bank", "label": "Bank Interest", "amount_usd": 5000.0})
    ded1 = db.create_deduction(uid, 2026, {"category": "charity_cash", "label": "Charity", "amount_usd": 1000.0, "receipt_verified": False})

    thr = db.get_or_create_active_thread(uid)
    msg = db.add_chat_message(uid, thr["id"], role="assistant", content="Cleaning up your ledger.")

    p_move = db.create_chat_proposal(
        uid, thr["id"], msg["id"],
        proposal_type="update_tax_payment",
        title="Move 2026-01-15 IRS payment to 2025 Q4",
        summary="Reassign Jan 15 Q4 payment to 2025",
        payload={"payment_id": pay1["id"], "tax_year": 2025, "payment_type": "estimated_q4", "memo": "2025 Q4"},
    )
    p_del = db.create_chat_proposal(
        uid, thr["id"], msg["id"],
        proposal_type="delete_tax_payment",
        title="Remove 2025 refund from 2026",
        summary="Delete misassigned refund row",
        payload={"payment_id": pay2["id"]},
    )
    p_inc = db.create_chat_proposal(
        uid, thr["id"], msg["id"],
        proposal_type="update_income_item",
        title="Reclassify Treasury Interest",
        summary="Exempt from CA/NY",
        payload={"item_id": inc1["id"], "category": "interest_treasury"},
    )
    p_ded = db.create_chat_proposal(
        uid, thr["id"], msg["id"],
        proposal_type="update_deduction_item",
        title="Verify Receipt",
        summary="Mark verified",
        payload={"item_id": ded1["id"], "receipt_verified": True},
    )

    for prop in (p_move, p_del, p_inc, p_ded):
        r = client.post(f"/api/chat/proposals/{prop['id']}/apply?tax_year=2026")
        assert r.status_code == 200
        assert r.json()["proposal"]["status"] == "applied"

    # Verify results across 2026 and 2025
    ov_2026 = client.get("/api/overview?tax_year=2026").json()
    assert len(ov_2026["tax_payments"]) == 0
    assert ov_2026["income_items"][0]["category"] == "interest_treasury"
    assert ov_2026["deduction_items"][0]["receipt_verified"] is True

    ov_2025 = client.get("/api/overview?tax_year=2025").json()
    assert len(ov_2025["tax_payments"]) == 1
    assert ov_2025["tax_payments"][0]["id"] == pay1["id"]
    assert ov_2025["tax_payments"][0]["payment_type"] == "estimated_q4"
    assert ov_2025["tax_payments"][0]["source_origin"] == "manual"


def test_checklist_due_dates_crud_ics_and_advisor_proposals(tmp_path: Path) -> None:
    app = create_tax_app(_make_settings(tmp_path))
    client = TestClient(app)
    user = _login(client, "alice@example.com")
    uid = user["id"]
    db = app.state.db

    # 1. Create a dated custom checklist task
    created = client.post(
        "/api/move-checklist",
        json={
            "title": "Pay $15,000 NYC DOF Surcharge",
            "detail": "Submit on or before Dec 31 for 2026 SALT + CA deduction",
            "category": "tax_deadline",
            "due_date": "2026-12-31",
        },
    )
    assert created.status_code == 200
    step = created.json()["step"]
    assert step["due_date"] == "2026-12-31"

    # 2. Update default checklist step by step_key to assign a due date
    patched = client.patch(
        "/api/move-checklist/nyc_dof_primary_exemption",
        json={"due_date": "2027-12-31", "notes": "Target FY 2028-29 exemption"},
    )
    assert patched.status_code == 200
    assert patched.json()["step"]["due_date"] == "2027-12-31"

    # 3. Verify dated items sort to the top by due_date ASC and appear in .ics export
    steps = client.get("/api/overview?tax_year=2026").json()["move_checklist"]
    assert steps[0]["id"] == step["id"]
    assert steps[1]["step_key"] == "nyc_dof_primary_exemption"

    ics = client.get("/api/reminders.ics?tax_year=2026").text
    assert "DTSTART;VALUE=DATE:20261231" in ics
    assert "Tax Action: Pay $15,000 NYC DOF Surcharge" in ics
    assert "DTSTART;VALUE=DATE:20271231" in ics

    # 4. Advisor add / update / delete checklist proposals work cleanly
    thr = db.get_or_create_active_thread(uid)
    msg = db.add_chat_message(uid, thr["id"], role="assistant", content="Scheduled tasks.")
    p_add = db.create_chat_proposal(
        uid, thr["id"], msg["id"],
        proposal_type="add_checklist_item",
        title="Confirm 1099-G",
        summary="Check CA refund taxability",
        payload={"title": "Check CA 1099-G Refund Taxability", "due_date": "2027-02-01", "category": "tax_deadline"},
    )
    r_add = client.post(f"/api/chat/proposals/{p_add['id']}/apply?tax_year=2026")
    assert r_add.status_code == 200
    assert "2027-02-01" in r_add.json()["detail"]

    p_upd = db.create_chat_proposal(
        uid, thr["id"], msg["id"],
        proposal_type="update_checklist_item",
        title="Schedule CA LLC Cancellation",
        summary="Before Dec 31, 2027",
        payload={"step_key": "ca_llc_sos_cancel", "due_date": "2027-12-15", "notes": "File LLC-4/7"},
    )
    assert client.post(f"/api/chat/proposals/{p_upd['id']}/apply?tax_year=2026").status_code == 200

    p_del = db.create_chat_proposal(
        uid, thr["id"], msg["id"],
        proposal_type="delete_checklist_item",
        title="Remove custom task",
        summary="Done",
        payload={"step_id": step["id"]},
    )
    assert client.post(f"/api/chat/proposals/{p_del['id']}/apply?tax_year=2026").status_code == 200

    # Updating a deleted/stale step_id gracefully recreates the task instead of 404ing Apply All!
    p_stale = db.create_chat_proposal(
        uid, thr["id"], msg["id"],
        proposal_type="update_checklist_item",
        title="Set Dec 31 deadline on LLC exit",
        summary="File LLC-4/7 before year-end",
        payload={"step_id": "chk_deleted_id_999", "due_date": "2026-12-31", "notes": "Recreated cleanly"},
    )
    r_stale = client.post(f"/api/chat/proposals/{p_stale['id']}/apply?tax_year=2026")
    assert r_stale.status_code == 200
    assert "2026-12-31" in r_stale.json()["detail"]

    steps_after = client.get("/api/overview?tax_year=2026").json()["move_checklist"]
    assert all(s["id"] != step["id"] for s in steps_after)
    assert any(s["title"] == "Check CA 1099-G Refund Taxability" and s["due_date"] == "2027-02-01" for s in steps_after)
    assert any(s["step_key"] == "ca_llc_sos_cancel" and s["due_date"] == "2027-12-15" for s in steps_after)
    assert any(s["title"] == "Set Dec 31 deadline on LLC exit" and s["due_date"] == "2026-12-31" for s in steps_after)


def test_spending_bridge_auto_creates_and_updates_hobby_llc(tmp_path: Path) -> None:
    fake = {
        "spending": {
            "found": True,
            "tax_year": 2026,
            "llc_label": "Studio Hobby LLC",
            "tax_payments": [],
            "llc": {
                "gross_inflows_usd": 0.0,
                "gross_expenses_usd": 2_450.0,
                "tx_count": 6,
                "has_inflows": False,
                "has_llc_account": True,
                "ca_800_paid": True,
                "ca_800_paid_date": "2026-03-10",
            },
        }
    }
    app = create_tax_app(_make_settings(tmp_path), bridge_fetcher=lambda _e, _y: fake)
    client = TestClient(app)
    _login(client, "alice@example.com")

    # Syncing Spending when no LLC exists auto-creates it with label, $0 inflows, expenses, and CA $800 paid status!
    r1 = client.post("/api/bridges/sync", json={"tax_year": 2026, "source": "spending"})
    assert r1.status_code == 200
    assert r1.json()["summary"]["llc_synced"] == 1
    ents = r1.json()["state"]["side_entities"]
    assert len(ents) == 1
    assert ents[0]["name"] == "Studio Hobby LLC"
    assert ents[0]["gross_revenue_usd"] == 0.0
    assert ents[0]["expenses_usd"] == 2_450.0
    assert ents[0]["ca_568_status"] == "paid"

    # Second sync updates existing entity without duplicating
    fake["spending"]["llc"]["gross_expenses_usd"] = 2_900.0
    r2 = client.post("/api/bridges/sync", json={"tax_year": 2026, "source": "spending"})
    assert r2.status_code == 200
    ents2 = r2.json()["state"]["side_entities"]
    assert len(ents2) == 1
    assert ents2[0]["expenses_usd"] == 2_900.0


def test_allowlist_model_defaults_and_static_html_script_tag(tmp_path: Path) -> None:
    al_file = tmp_path / "tax.json"
    al_file.write_text(
        json.dumps(
            {
                "admins": ["alice@example.com"],
                "members": ["bob@example.com"],
                "model_defaults": {
                    "admin_chat": "gemini-4-neon-high",
                    "admin_heavy": "gemini-4-neon-xhigh",
                    "member_chat": "gemini-helium-medium",
                    "member_heavy": "gemini-4-neon-high",
                },
            }
        ),
        encoding="utf-8",
    )
    cfg = _make_settings(tmp_path, allowlist_file=al_file)
    assert cfg.effective_model_defaults() == {
        "admin_chat": "gemini-4-neon-high",
        "admin_heavy": "gemini-4-neon-xhigh",
        "member_chat": "gemini-helium-medium",
        "member_heavy": "gemini-4-neon-high",
    }
    assert cfg.effective_models_for_role("admin") == ("gemini-4-neon-high", "high")
    assert cfg.effective_models_for_role("admin", workflow="heavy") == ("gemini-4-neon-xhigh", "xhigh")
    assert cfg.effective_models_for_role("member") == ("gemini-helium-medium", "medium")
    assert cfg.resolve_auto_model("member", workflow="heavy") == "gemini-4-neon-high"

    # Legacy "models" key fallback
    legacy_al = tmp_path / "tax_legacy.json"
    legacy_al.write_text(
        json.dumps(
            {
                "admins": ["alice@example.com"],
                "members": [],
                "models": {"admin_default_model": "gemini-4-neon-low", "admin_default_effort": "low"},
            }
        ),
        encoding="utf-8",
    )
    legacy_cfg = _make_settings(tmp_path, allowlist_file=legacy_al)
    assert legacy_cfg.effective_models_for_role("admin") == ("gemini-4-neon-low", "low")

    # No stray duplicate </script> tag in index.html
    html = (Path(__file__).resolve().parents[1] / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert "</script></script>" not in html


def test_suite_switcher_modes_custom_prompt_sandbox_isolation_and_custom_tax_year_api(
    tmp_path: Path, monkeypatch
) -> None:
    from dataclasses import replace

    from app.agent_runner import DockerAgyRunner
    from app.config import get_suite_apps_for_user
    from app.prompts import build_advisor_prompt
    from app.tax_engine import compute_tax_return
    from toolbox_core.overrides import clear_override_caches, load_custom_prompt

    clear_override_caches()

    # 1. Suite Switcher in domain-without-wake and local modes
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    (al_dir / "tax.json").write_text(json.dumps({"admins": ["alice@example.com"], "members": []}), encoding="utf-8")
    (al_dir / "giving.json").write_text(json.dumps({"admins": ["alice@example.com"], "members": []}), encoding="utf-8")

    no_wake = get_suite_apps_for_user(
        email="alice@example.com",
        allowlist_file=al_dir / "tax.json",
        wake_origin="",
        base_domain="example.org",
        current_app_key="tax",
    )
    assert no_wake["wake_origin"] == ""
    assert [a["url"] for a in no_wake["suite_apps"]] == [
        "https://giving.example.org",
        "https://tax.example.org",
    ]

    local_suite = get_suite_apps_for_user(
        email="alice@example.com",
        allowlist_file=al_dir / "tax.json",
        wake_origin="",
        current_app_key="tax",
    )
    assert local_suite["wake_origin"] == ""
    assert [a["key"] for a in local_suite["suite_apps"]] == ["giving", "tax"]
    assert all(a["url"].startswith("http://127.0.0.1:") for a in local_suite["suite_apps"])

    # 2. custom_prompt.md & custom_tax_rules.json wired through app data_dir
    cfg = replace(_make_settings(tmp_path, allowlist_file=al_dir / "tax.json"), admin_auth_mode="antigravity")
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    (cfg.data_dir / "custom_prompt.md").write_text(
        "Always highlight CA vs NYC marginal rate spread.",
        encoding="utf-8",
    )
    (cfg.data_dir / "custom_tax_rules.json").write_text(
        json.dumps({"federal": {"2028": {"standard_deduction": {"single": 18250.0}}}}),
        encoding="utf-8",
    )

    custom = load_custom_prompt(cfg.data_dir)
    comp = compute_tax_return(
        profile={"tax_year": 2028, "filing_status": "single", "residency_mode": "ca_full"},
        income_items=[],
        deduction_items=[],
        tax_payments=[],
        data_dir=cfg.data_dir,
    )
    prompt = build_advisor_prompt(
        user_message="Compare 2028 options",
        tax_year=2028,
        computation=comp,
        profile={"filing_status": "single", "residency_mode": "ca_full"},
        side_entities=[],
        bridges={},
        custom_prompt=custom,
    )
    assert "## Custom User Instructions" in prompt
    assert "CA vs NYC marginal rate spread" in prompt

    # API overview exposes 2028 in available_years and applies custom_tax_rules.json
    client = TestClient(create_tax_app(cfg))
    _login(client, "alice@example.com")
    ov_2028 = client.get("/api/overview?tax_year=2028")
    assert ov_2028.status_code == 200
    body = ov_2028.json()
    assert 2028 in body["available_years"]
    assert body["computation"]["deductions"]["fed_standard_usd"] == 18_250.0

    # 3. Admin OAuth isolation & Docker sandbox args
    src_cli = cfg.admin_gemini_dir / "antigravity-cli"
    src_cli.mkdir(parents=True, exist_ok=True)
    (src_cli / "antigravity-oauth-token-unified").write_text("tok", encoding="utf-8")
    monkeypatch.setenv("TOOLBOX_SANDBOX_MEMORY", "4g")

    runner = DockerAgyRunner(cfg)
    cmd, env_file, auth_mode = runner._build_docker_cmd(
        container_name="app-run-tax-test",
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
    assert "--memory=4g" in cmd
    gemini_mount = next(a for a in cmd if a.endswith(":/home/student/.gemini"))
    assert str(cfg.admin_gemini_dir) not in gemini_mount
    isolated_dir = Path(gemini_mount.split(":", 1)[0])
    assert (isolated_dir / "antigravity-cli" / "antigravity-oauth-token-unified").is_file()


def test_documents_extract_preview_only_text_and_multimodal_across_entry_kinds(
    tmp_path: Path, monkeypatch
) -> None:
    from dataclasses import replace

    import app.extractor as extractor_mod

    cfg = replace(_make_settings(tmp_path), gemini_api_key="test-gemini-key")
    app = create_tax_app(cfg)
    client = TestClient(app)
    _login(client, "alice@example.com")

    # 1. Empty request (neither text nor file) returns 400
    empty = client.post("/api/documents/extract", data={"tax_year": "2026", "preview_only": "true"})
    assert empty.status_code == 400

    captured: list[dict] = []

    def fake_extract_structured_json(**kwargs):
        captured.append(kwargs)
        sys_prompt = kwargs.get("system_prompt") or ""
        if "single Income" in sys_prompt:
            return {
                "form_type": "W-2",
                "tax_year": 2026,
                "issuer": "Acme Robotics Inc",
                "account_mask": "",
                "notes": "W-2 parsed cleanly",
                "prior_return_summary": None,
                "suggested_income": [
                    {
                        "category": "w2",
                        "label": "W-2 Wages (Acme Robotics)",
                        "payer": "Acme Robotics Inc",
                        "amount_usd": 240000.0,
                        "state_source": "ca",
                        "event_date": "2026-12-31",
                        "fed_withheld_usd": 52000.0,
                        "ca_withheld_usd": 18500.0,
                        "ny_withheld_usd": 0.0,
                        "nyc_withheld_usd": 0.0,
                        "memo": "2026 W-2 Box 1/2/17",
                    }
                ],
                "suggested_deductions": [],
                "suggested_payments": [],
            }
        if "single Deduction" in sys_prompt:
            return {
                "form_type": "DAF-Receipt",
                "tax_year": 2026,
                "issuer": "Schwab Charitable",
                "account_mask": "****9988",
                "notes": "Appreciated stock gift",
                "prior_return_summary": None,
                "suggested_income": [],
                "suggested_deductions": [
                    {
                        "category": "charity_stock",
                        "label": "DAF Stock Gift (40 sh VTI)",
                        "recipient": "Schwab Charitable",
                        "amount_usd": 11400.0,
                        "cost_basis_usd": 3200.0,
                        "event_date": "2026-11-18",
                        "receipt_verified": True,
                        "memo": "Substantiated DAF receipt",
                    }
                ],
                "suggested_payments": [],
            }
        return {
            "form_type": "Payment-Confirmation",
            "tax_year": 2026,
            "issuer": "IRS Direct Pay",
            "account_mask": "",
            "notes": "Confirmed",
            "prior_return_summary": None,
            "suggested_income": [],
            "suggested_deductions": [],
            "suggested_payments": [
                {
                    "tax_year": 2026,
                    "jurisdiction": "federal",
                    "payment_type": "estimated_q2",
                    "pay_date": "2026-06-15",
                    "amount_usd": 10000.0,
                    "memo": "IRS Direct Pay 1040-ES Q2",
                }
            ],
        }

    monkeypatch.setattr(extractor_mod, "extract_structured_json", fake_extract_structured_json)

    # 2. Income preview_only + text-only: scrubs SSN locally before Gemini AND creates zero tax_documents rows!
    inc_res = client.post(
        "/api/documents/extract",
        data={
            "tax_year": "2026",
            "preview_only": "true",
            "entry_kind": "income",
            "text": "Form W-2 2026 SSN 123-45-6789 Acme Robotics Wages $240,000 Fed $52,000 CA $18,500",
        },
    )
    assert inc_res.status_code == 200
    inc_body = inc_res.json()
    assert inc_body["document"] is None
    assert inc_body["extraction"]["extractor_mode"] == "gemini_scrubbed_text"
    assert inc_body["extraction"]["pii_redactions"].get("ssn", 0) >= 1
    assert "123-45-6789" not in captured[0]["text"]
    assert captured[0]["media_bytes"] is None
    inc_item = inc_body["extraction"]["suggested_income"][0]
    assert inc_item["category"] == "w2"
    assert inc_item["state_source"] == "ca"
    assert inc_item["event_date"] == "2026-12-31"
    assert inc_item["ca_withheld_usd"] == 18500.0
    assert inc_item["memo"] == "2026 W-2 Box 1/2/17"

    # 3. Deduction preview_only + text-only
    ded_res = client.post(
        "/api/documents/extract",
        data={
            "tax_year": "2026",
            "preview_only": "true",
            "entry_kind": "deduction",
            "text": "Schwab Charitable DAF stock gift: 40 sh VTI FMV $11,400, basis $3,200 on 2026-11-18",
        },
    )
    assert ded_res.status_code == 200
    assert ded_res.json()["document"] is None
    ded_item = ded_res.json()["extraction"]["suggested_deductions"][0]
    assert ded_item["category"] == "charity_stock"
    assert ded_item["amount_usd"] == 11400.0
    assert ded_item["cost_basis_usd"] == 3200.0
    assert ded_item["event_date"] == "2026-11-18"
    assert ded_item["receipt_verified"] is True

    # 4. Payment preview_only + screenshot upload (multimodal)
    fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    pay_res = client.post(
        "/api/documents/extract",
        files={"file": ("irs_q2.png", fake_png, "image/png")},
        data={"tax_year": "2026", "preview_only": "true", "entry_kind": "payment"},
    )
    assert pay_res.status_code == 200
    assert pay_res.json()["document"] is None
    assert pay_res.json()["extraction"]["extractor_mode"] == "gemini_multimodal"
    assert captured[2]["media_bytes"] == fake_png
    pay_item = pay_res.json()["extraction"]["suggested_payments"][0]
    assert pay_item["jurisdiction"] == "federal"
    assert pay_item["payment_type"] == "estimated_q2"
    assert pay_item["pay_date"] == "2026-06-15"
    assert pay_item["amount_usd"] == 10000.0

    # Verify ZERO tax_documents rows were created across all 3 preview_only calls!
    assert client.get("/api/overview?tax_year=2026").json()["documents"] == []

    # 5. Digital PDF PII redaction stays intact & preview_only=false still records a tax_documents row
    monkeypatch.setattr(
        extractor_mod,
        "extract_pdf_text_bytes",
        lambda _raw: {
            "page_count": 1,
            "is_scanned": False,
            "scrubbed_text": "IRS Direct Pay Payment Confirmation [REDACTED-SSN] $10,000.00 2026-06-15",
            "pii_redactions": {"ssn": 1},
        },
    )
    full_res = client.post(
        "/api/documents/extract",
        files={"file": ("irs_2026_q2.pdf", b"%PDF-1.4 dummy", "application/pdf")},
        data={"tax_year": "2026", "preview_only": "false"},
    )
    assert full_res.status_code == 200
    assert full_res.json()["document"] is not None
    assert full_res.json()["extraction"]["extractor_mode"] == "gemini_scrubbed_text"
    assert full_res.json()["extraction"]["pii_redactions"] == {"ssn": 1}
    assert captured[3]["media_bytes"] is None
    assert len(client.get("/api/overview?tax_year=2026").json()["documents"]) == 1


def test_shared_ui_chassis_sw_and_strict_bootstrap(tmp_path: Path) -> None:
    from toolbox_core.ui import get_ui_version_hash

    al_dir = tmp_path / "allowlists"
    al_dir.mkdir()
    al_file = al_dir / "tax.json"
    al_file.write_text(json.dumps({"admins": ["alice@example.com"], "members": []}), encoding="utf-8")

    app = create_tax_app(_make_settings(tmp_path, allowlist_file=al_file))
    client = TestClient(app)

    # 1. Strict 401 on /api/bootstrap, /api/me, /api/auth/me when unauthenticated
    for path in ("/api/bootstrap", "/api/me", "/api/auth/me"):
        r = client.get(path)
        assert r.status_code == 401
        assert "suite" not in r.text

    # 2. Index HTML injects shared /_toolbox/ui/v/<hash>/ chassis, importmap, and hashed static URLs (zero ?v=)
    ui_hash = get_ui_version_hash()
    idx = client.get("/")
    assert idx.status_code == 200
    html = idx.text
    assert f"/_toolbox/ui/v/{ui_hash}/tokens.css" in html
    assert f"/_toolbox/ui/v/{ui_hash}/advisor.css" in html
    assert '<script type="importmap">' in html
    assert f'"toolbox-ui":"/_toolbox/ui/v/{ui_hash}/ui.js"' in html
    assert "/static/v/" in html
    assert "?v=" not in html

    # 3. Versioned shared UI & app static assets return immutable cache headers
    ui_css = client.get(f"/_toolbox/ui/v/{ui_hash}/tokens.css")
    assert ui_css.status_code == 200
    assert "immutable" in ui_css.headers.get("cache-control", "")

    ui_js = client.get(f"/_toolbox/ui/v/{ui_hash}/ui.js")
    assert ui_js.status_code == 200
    assert "immutable" in ui_js.headers.get("cache-control", "")

    # 4. Generated Wake-Portal-aware Service Worker
    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"
    assert "sw-runtime.js" in sw.text
    assert "tax-shell-" in sw.text
    assert "tax-data-v1" in sw.text
    assert "/api/overview" in sw.text

    # 5. Authenticated /api/bootstrap returns canonical envelope
    _login(client, "alice@example.com")
    boot = client.get("/api/bootstrap")
    assert boot.status_code == 200
    body = boot.json()
    assert body["authenticated"] is True
    assert body["app"]["key"] == "tax"
    assert body["app"]["accent"]["light"] == "#96233a"
    assert body["capabilities"]["proposal_undo"] is True
    assert body["capabilities"]["entity_extract"] is True
    assert body["ui_version"] == ui_hash
    assert body["user"]["email"] == "alice@example.com"
    assert body["suite"]["suite_apps"][0]["key"] == "tax"


def test_entity_extract_endpoint_json_and_multipart(tmp_path: Path, monkeypatch) -> None:
    import toolbox_core.gemini_extract as gex

    captured: list[dict] = []

    def fake_extract(**kwargs):
        captured.append(kwargs)
        return {
            "name": "Atelier Hobby LLC (EIN 12-3456789)",
            "entity_type": "single_member_llc",
            "formation_state": "ca",
            "ca_nexus": True,
            "ny_nexus": False,
            "tax_treatment": "hobby_unreported",
            "gross_revenue_usd": 0,
            "expenses_usd": 2450.5,
            "ca_568_status": "pending",
            "renewal_due_date": "2026-12-31",
            "notes": "Contact owner@example.com about Form 568 ($800).",
        }

    monkeypatch.setattr(gex, "extract_structured_json", fake_extract)

    app = create_tax_app(_make_settings(tmp_path))
    client = TestClient(app)

    # Unauthenticated blocked
    assert client.post("/api/entities/extract", json={"text": "Atelier LLC"}).status_code == 401

    _login(client, "alice@example.com")

    # JSON extraction + PII scrubbing + enum normalization
    r_json = client.post(
        "/api/entities/extract",
        json={"text": "CA SOS Statement of Information: Atelier Hobby LLC, $0 gross, $2,450.50 expenses"},
    )
    assert r_json.status_code == 200
    data = r_json.json()
    assert data["ok"] is True
    fields = data["fields"]
    assert "12-3456789" not in fields["name"]
    assert "owner@example.com" not in fields["notes"]
    assert fields["formation_state"] == "CA"
    assert fields["entity_type"] == "single_member_llc"
    assert fields["ca_568_status"] == "pending"
    assert fields["expenses_usd"] == 2450.5
    assert fields["renewal_due_date"] == "2026-12-31"

    # Multipart image upload works cleanly without python-multipart installed
    r_file = client.post(
        "/api/entities/extract",
        files={"file": ("ftb_568.png", _minimal_png_bytes(), "image/png")},
        data={"text": "CA Form 568 notice"},
    )
    assert r_file.status_code == 200
    assert r_file.json()["ok"] is True
    assert captured[-1]["media_bytes"] is not None


def test_canonical_proposal_registry_batch_dismiss_and_10s_undo(tmp_path: Path) -> None:
    app = create_tax_app(_make_settings(tmp_path))
    client = TestClient(app)
    user = _login(client, "alice@example.com")
    uid = user["id"]
    db = app.state.db

    # Registry exposes all 17 reversible actions
    actions = app.state.proposal_registry.list_actions()
    assert len(actions) == 17
    assert all(a["undoable"] is True for a in actions)

    thr = db.get_or_create_active_thread(uid)
    msg = db.add_chat_message(uid, thr["id"], role="assistant", content="Proposed tax actions.")

    # 1. Apply + Undo add_income_item
    p_inc = db.create_chat_proposal(
        uid,
        thr["id"],
        msg["id"],
        action="add_income_item",
        title="Add Treasury Bill Interest",
        summary="Log $12,000 SGOV interest",
        payload={"tax_year": 2026, "category": "interest_treasury", "label": "SGOV Bills", "amount_usd": 12000.0},
    )
    ap = client.post("/api/advisor/apply-proposal", json={"proposal_id": p_inc["id"], "tax_year": 2026})
    assert ap.status_code == 200
    ap_body = ap.json()
    assert ap_body["ok"] is True
    assert ap_body["undoable"] is True
    assert ap_body["proposal"]["status"] == "applied"
    assert ap_body["proposal"]["meta"]["undo_expires_at"]
    assert len(client.get("/api/overview?tax_year=2026").json()["income_items"]) == 1

    # Undo within 10s deletes the added income item and marks status='undone'
    un = client.post(f"/api/advisor/proposals/{p_inc['id']}/undo?tax_year=2026")
    assert un.status_code == 200
    assert un.json()["proposal"]["status"] == "undone"
    assert client.get("/api/overview?tax_year=2026").json()["income_items"] == []

    # 2. Apply + Undo update_profile restores prior residency_mode & tax_notes
    p_prof = db.create_chat_proposal(
        uid,
        thr["id"],
        msg["id"],
        action="update_profile",
        title="Switch 2026 to NY Full",
        summary="Test profile mutation undo",
        payload={"tax_year": 2026, "residency_mode": "ny_full", "tax_notes": "Temporary edit"},
    )
    assert client.post("/api/advisor/apply-proposal", json={"proposal_id": p_prof["id"], "tax_year": 2026}).status_code == 200
    assert client.get("/api/overview?tax_year=2026").json()["profile"]["residency_mode"] == "ny_full"
    assert client.post(f"/api/advisor/proposals/{p_prof['id']}/undo?tax_year=2026").status_code == 200
    restored_prof = client.get("/api/overview?tax_year=2026").json()["profile"]
    assert restored_prof["residency_mode"] == "ca_full"
    assert restored_prof["tax_notes"] == ""

    # 3. Batch Apply & Dismiss + Expired Undo returns 409
    p_b1 = db.create_chat_proposal(
        uid, thr["id"], msg["id"],
        action="add_deduction_item",
        title="Add HSA",
        summary="Log HSA",
        payload={"tax_year": 2026, "category": "hsa", "label": "Fidelity HSA", "amount_usd": 4400.0},
    )
    p_b2 = db.create_chat_proposal(
        uid, thr["id"], msg["id"],
        action="add_expected_document",
        title="Track 1099-DIV",
        summary="Expect Schwab 1099-DIV",
        payload={"tax_year": 2026, "form_type": "1099-DIV", "issuer": "Schwab"},
    )
    p_dis = db.create_chat_proposal(
        uid, thr["id"], msg["id"],
        action="update_tax_notes",
        title="Dismiss me",
        summary="No-op",
        payload={"tax_year": 2026, "tax_notes": "Ignored"},
    )

    batch = client.post(
        "/api/advisor/proposals/batch-apply",
        json={"proposal_ids": [p_b1["id"], p_b2["id"]], "tax_year": 2026},
    )
    assert batch.status_code == 200
    assert batch.json()["count"] == 2
    assert len(client.get("/api/overview?tax_year=2026").json()["deduction_items"]) == 1
    assert len(client.get("/api/overview?tax_year=2026").json()["documents"]) == 1

    dis = client.post("/api/advisor/proposals/dismiss", json={"proposal_id": p_dis["id"]})
    assert dis.status_code == 200
    assert dis.json()["proposal"]["status"] == "dismissed"

    # Simulate elapsed >10s undo window -> must reject with HTTP 409
    stored = db.get_proposal(uid, p_b1["id"])
    assert stored is not None
    db.update_proposal_state(
        uid,
        p_b1["id"],
        status="applied",
        applied_at="2020-01-01T00:00:00.000000Z",
        undo_payload=stored["undo_payload"],
        meta={**stored["meta"], "undo_expires_at": "2020-01-01T00:00:10.000000Z"},
    )
    expired = client.post(f"/api/advisor/proposals/{p_b1['id']}/undo?tax_year=2026")
    assert expired.status_code == 409


def test_runner_workspace_manifest_is_secret_free(tmp_path: Path) -> None:
    from dataclasses import replace

    cfg = replace(
        _make_settings(tmp_path),
        portfolio_bridge_url="http://127.0.0.1:8001/internal/context",
        portfolio_bridge_token="super-secret-bridge-token-999999",
    )
    app = create_tax_app(cfg)
    runner = app.state.runner
    assert runner.enable_feedback is True

    ws = tmp_path / "ws_manifest"
    runner.prepare_workspace(ws, user_role="admin", active_tab="overview")
    manifest_file = ws / "_toolbox_manifest.json"
    assert manifest_file.is_file()
    raw = manifest_file.read_text(encoding="utf-8")
    assert "super-secret-bridge-token-999999" not in raw
    assert "http://127.0.0.1:8001" not in raw
    manifest = json.loads(raw)
    assert manifest["app"]["key"] == "tax"
    assert manifest["bridges"]["portfolio"]["configured"] is True
    assert manifest["bridges"]["giving"]["configured"] is False
    assert len(manifest["proposal_actions"]) == 17




