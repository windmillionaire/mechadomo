"""Staged imports, CSV/screenshot/quick-paste extraction, demo seeding, and transactional safety tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import login, make_settings
from fastapi.testclient import TestClient

from app.extractor import _normalize_extracted_payload
from app.main import create_portfolio_app


def test_end_to_end_csv_upload_commit_raw_purge_whatif_and_ics(tmp_path: Path) -> None:
    app = create_portfolio_app(make_settings(tmp_path))
    client = TestClient(app)
    login(client, "alice@example.com")

    csv_body = (
        "Account Number,Account Name,Symbol,Description,Quantity,Last Price,Current Value,Cost Basis Total\n"
        "Z11112222,Fidelity Taxable,VTI,Vanguard Total Stock ETF,300,$300.00,$90000.00,$60000.00\n"
        "Z11112222,Fidelity Taxable,SPAXX,Fidelity Money Market,10000,$1.00,$10000.00,$10000.00\n"
    )
    up = client.post(
        "/api/imports/upload",
        files={"file": ("fidelity_2025.csv", csv_body.encode("utf-8"), "text/csv")},
        data={"delete_raw_on_commit": "true"},
    )
    assert up.status_code == 200
    imp = up.json()["import"]
    assert imp["status"] == "ready"
    assert imp["pii_redactions"].get("account_numbers", 0) >= 1
    raw_path = Path(imp["raw_file_path"])
    assert raw_path.is_file()

    # Commit staged import -> raw file purged automatically!
    commit = client.post(f"/api/imports/{imp['id']}/commit", json={"delete_raw_on_commit": True})
    assert commit.status_code == 200
    assert commit.json()["raw_file_purged"] is True
    assert not raw_path.exists()

    # Run What-If without live network fetch and promote to Action To-Do List
    wif = client.post(
        "/api/whatif/analyze",
        json={
            "ticker": "NVDA",
            "funding_source": "new_cash",
            "sizing_mode": "pct_portfolio",
            "sizing_value": 2.0,
            "refresh_market": False,
        },
    )
    assert wif.status_code == 200
    res = wif.json()["result"]
    assert res["overlap"]["indirect_etf_usd"] > 0

    prom = client.post(
        "/api/whatif/promote-to-plan",
        json={"ticker": "NVDA", "trade_usd": res["trade_usd"], "funding_source": "new_cash"},
    )
    assert prom.status_code == 200
    assert any(a["ticker"] == "NVDA" for a in prom.json()["plan"]["actions"])


def test_sample_portfolio_detection_and_clear(tmp_path: Path) -> None:
    app = create_portfolio_app(make_settings(tmp_path))
    client = TestClient(app)
    login(client, "alice@example.com")

    seeded = client.post("/api/demo/seed")
    assert seeded.status_code == 200
    assert seeded.json()["overview"]["is_sample_portfolio"] is True

    cleared = client.post("/api/portfolio/clear", json={"scope": "sample"})
    assert cleared.status_code == 200
    assert cleared.json()["deleted"]["accounts"] == 3
    assert cleared.json()["overview"]["accounts"] == []
    assert cleared.json()["overview"]["is_sample_portfolio"] is False


def test_screenshot_extract_endpoint_single_staged_and_missing_key(tmp_path: Path, monkeypatch) -> None:
    app = create_portfolio_app(make_settings(tmp_path))
    alice = TestClient(app)
    bob = TestClient(app)

    fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    assert (
        alice.post(
            "/api/holdings/extract-screenshot",
            files={"file": ("shot.png", fake_png, "image/png")},
        ).status_code
        == 401
    )

    login(alice, "alice@example.com")
    login(bob, "bob@example.com")

    # Missing GEMINI_API_KEY returns graceful 503
    no_key = alice.post(
        "/api/holdings/extract-screenshot",
        files={"file": ("shot.png", fake_png, "image/png")},
    )
    assert no_key.status_code == 503
    assert "GEMINI_API_KEY" in no_key.json()["detail"]

    # Unsupported file extension returns 400
    bad_ext = alice.post(
        "/api/holdings/extract-screenshot",
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert bad_ext.status_code == 400

    # Mock extractor for single prefill (stage=false) and staged table import (stage=true)
    def fake_extract(*, raw_bytes, mime_type, mode="table"):
        assert raw_bytes == fake_png
        assert mime_type == "image/png"
        return {
            "extracted": {
                "account_name": "Schwab Brokerage",
                "institution": "Schwab",
                "account_mask": "****4321",
                "as_of_date": "2026-12-24",
                "notes": "Extracted cleanly.",
                "holdings": [
                    {
                        "ticker": "VTI",
                        "name": "Vanguard Total Stock Market ETF",
                        "shares": 120.0,
                        "price_usd": 285.0,
                        "market_value_usd": 34200.0,
                        "cost_basis_usd": 24000.0,
                        "is_cash": False,
                        "has_short_term_lots": False,
                    },
                    {
                        "ticker": "SPAXX",
                        "name": "Fidelity Money Market",
                        "shares": 5000.0,
                        "price_usd": 1.0,
                        "market_value_usd": 5000.0,
                        "cost_basis_usd": 5000.0,
                        "is_cash": True,
                        "has_short_term_lots": False,
                    },
                ],
            },
            "model": "gemini-helium",
            "usage": {"input_tokens": 120, "output_tokens": 45, "total_tokens": 165},
        }

    monkeypatch.setattr(app.state.extractor, "extract", fake_extract)

    # Single holding modal prefill (stage=false)
    single_res = alice.post(
        "/api/holdings/extract-screenshot",
        files={"file": ("holding.png", fake_png, "image/png")},
        data={"stage": "false", "mode": "single"},
    )
    assert single_res.status_code == 200
    single_body = single_res.json()
    assert single_body["model"] == "gemini-helium"
    assert len(single_body["extracted"]["holdings"]) == 2
    assert single_body["extracted"]["holdings"][0]["ticker"] == "VTI"
    assert "import" not in single_body

    # Staged import (stage=true) targeting Alice's account
    alice_acc = alice.post("/api/accounts", json={"name": "Alice Brokerage", "institution": "Schwab"}).json()["account"]
    staged_res = alice.post(
        "/api/holdings/extract-screenshot",
        files={"file": ("positions.png", fake_png, "image/png")},
        data={"stage": "true", "mode": "table", "existing_account_id": alice_acc["id"]},
    )
    assert staged_res.status_code == 200
    staged_imp = staged_res.json()["import"]
    assert staged_imp["status"] == "ready"
    assert staged_imp["source_type"] == "screenshot"
    assert staged_imp["parsed_payload"]["accounts"][0]["existing_account_id"] == alice_acc["id"]
    assert len(staged_imp["parsed_payload"]["accounts"][0]["holdings"]) == 2

    # Bob cannot stage into Alice's account
    bob_forbid = bob.post(
        "/api/holdings/extract-screenshot",
        files={"file": ("positions.png", fake_png, "image/png")},
        data={"stage": "true", "mode": "table", "existing_account_id": alice_acc["id"]},
    )
    assert bob_forbid.status_code == 404


def test_stage_quick_paste_rows_and_extractor_normalization(tmp_path: Path) -> None:
    norm = _normalize_extracted_payload(
        {
            "account_name": "Fidelity Brokerage",
            "account_mask": "Z99887766",
            "holdings": [
                {"ticker": "vti", "name": "", "shares": 100, "price_usd": 285.5},
                {"ticker": "SPAXX", "name": "Core Sweep", "market_value_usd": "12,500.00"},
                {"ticker": "", "name": ""},
            ],
        }
    )
    assert norm["account_mask"] == "****7766"
    assert len(norm["holdings"]) == 2
    assert norm["holdings"][0]["ticker"] == "VTI"
    assert norm["holdings"][0]["market_value_usd"] == 28550.0
    assert norm["holdings"][1]["is_cash"] is True

    app = create_portfolio_app(make_settings(tmp_path))
    alice = TestClient(app)
    bob = TestClient(app)
    assert alice.post("/api/imports/stage-rows", json={"holdings": [{"name": "VTI", "market_value_usd": 100}]}).status_code == 401

    login(alice, "alice@example.com")
    login(bob, "bob@example.com")
    acc = alice.post("/api/accounts", json={"name": "Taxable", "institution": "Fidelity"}).json()["account"]

    res = alice.post(
        "/api/imports/stage-rows",
        json={
            "existing_account_id": acc["id"],
            "holdings": [
                {"ticker": "VTI", "name": "Vanguard Total Stock", "shares": 120, "market_value_usd": 34200, "cost_basis_usd": 25000},
                {"ticker": "MSFT", "name": "Microsoft", "shares": 50, "market_value_usd": 21000, "cost_basis_usd": 15000},
            ],
        },
    )
    assert res.status_code == 200
    imp = res.json()["import"]
    assert imp["status"] == "ready"
    assert imp["source_type"] == "quick_paste"
    assert len(imp["parsed_payload"]["accounts"][0]["holdings"]) == 2

    # Commit staged quick-paste rows cleanly into Alice's account
    commit = alice.post(f"/api/imports/{imp['id']}/commit", json={})
    assert commit.status_code == 200
    ov = alice.get("/api/portfolio/overview").json()
    assert ov["total_value_usd"] == 55200.0

    # Strict user isolation
    assert (
        bob.post(
            "/api/imports/stage-rows",
            json={
                "existing_account_id": acc["id"],
                "holdings": [{"ticker": "VTI", "name": "VTI", "market_value_usd": 1000}],
            },
        ).status_code
        == 404
    )


def test_holding_autofill_text_only_and_text_plus_image_via_toolbox_core(tmp_path: Path, monkeypatch) -> None:
    import app.extractor as extractor_mod

    cfg = replace(make_settings(tmp_path), gemini_api_key="test-gemini-key")
    app = create_portfolio_app(cfg)
    alice = TestClient(app)
    login(alice, "alice@example.com")

    # Reject empty request with neither text nor file
    empty_res = alice.post("/api/holdings/extract-screenshot", data={"mode": "single", "stage": "false"})
    assert empty_res.status_code == 400

    captured_calls: list[dict] = []

    def fake_extract_structured_json(**kwargs):
        captured_calls.append(kwargs)
        return {
            "account_name": "Schwab Taxable",
            "institution": "Charles Schwab",
            "account_mask": "12345678",
            "as_of_date": "2026-12-28",
            "notes": "Parsed cleanly",
            "holdings": [
                {
                    "ticker": "AAPL",
                    "name": "Apple Inc.",
                    "shares": 150,
                    "price_usd": 240.0,
                    "market_value_usd": 36000.0,
                    "cost_basis_usd": 9000.0,
                    "rebalance_policy": "attrition_only",
                    "daf_priority": True,
                    "is_cash": False,
                    "has_short_term_lots": False,
                }
            ],
        }

    monkeypatch.setattr(extractor_mod, "extract_structured_json", fake_extract_structured_json)

    # 1. Text-only extraction (no file upload)
    text_res = alice.post(
        "/api/holdings/extract-screenshot",
        data={
            "text": "Legacy AAPL 150 shares @ $240, cost basis $9k, prefer for DAF gifting",
            "mode": "single",
            "stage": "false",
        },
    )
    assert text_res.status_code == 200
    body = text_res.json()
    assert body["model"] == "gemini-helium"
    assert body["extracted"]["account_mask"] == "****5678"
    h0 = body["extracted"]["holdings"][0]
    assert h0["ticker"] == "AAPL"
    assert h0["shares"] == 150.0
    assert h0["market_value_usd"] == 36000.0
    assert h0["cost_basis_usd"] == 9000.0
    assert h0["rebalance_policy"] == "attrition_only"
    assert h0["daf_priority"] is True
    assert captured_calls[0]["media_bytes"] is None
    assert "Legacy AAPL 150 shares" in captured_calls[0]["text"]

    # 2. Combined text + screenshot extraction
    fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    combo_res = alice.post(
        "/api/holdings/extract-screenshot",
        files={"file": ("lot.png", fake_png, "image/png")},
        data={
            "text": "Hold this position for DAF gifting",
            "mode": "single",
            "stage": "false",
        },
    )
    assert combo_res.status_code == 200
    assert len(captured_calls) == 2
    assert captured_calls[1]["media_bytes"] == fake_png
    assert captured_calls[1]["mime_type"] == "image/png"
    assert "Hold this position for DAF gifting" in captured_calls[1]["text"]


def test_sample_clear_preserves_staged_upload_and_user_plans(tmp_path: Path) -> None:
    app = create_portfolio_app(make_settings(tmp_path))
    client = TestClient(app)
    uid = login(client, "alice@example.com")["id"]
    db = app.state.db
    assert client.post("/api/demo/seed").status_code == 200
    source = (
        b"Account Number,Account Name,Symbol,Description,Quantity,Last Price,Current Value,Cost Basis Total\n"
        b"Z11112222,Fidelity Taxable,VTI,Vanguard Total Stock ETF,300,$300.00,$90000.00,$60000.00\n"
    )
    staged = client.post("/api/imports/upload", files={"file": ("statement.csv", source, "text/csv")}).json()["import"]
    plan = client.post("/api/rebalance/plans", json={"title": "Keep"}).json()["plan"]
    scenario = client.post("/api/whatif/scenarios", json={"name": "Keep", "ticker": "VTI"}).json()["scenario"]
    # Names, masks and freeform notes do not constitute provenance.
    real = db.create_account(uid, name="Fidelity Individual Brokerage", account_mask="****4821", notes="[sample]")
    assert client.post("/api/portfolio/clear", json={"scope": "sample"}).status_code == 200
    assert db.get_account(uid, real["id"])
    assert db.get_rebalance_plan(uid, plan["id"])
    assert db.get_whatif_scenario(uid, scenario["id"])
    assert db.get_staged_import(uid, staged["id"])["status"] == "ready"
    assert Path(staged["raw_file_path"]).read_bytes() == source


def test_staged_import_commits_once_and_rejects_discarded(tmp_path: Path) -> None:
    client = TestClient(create_portfolio_app(make_settings(tmp_path)))
    uid = login(client, "alice@example.com")["id"]
    db = client.app.state.db
    data = {"holdings": [{"name": "VTI", "market_value_usd": 100}]}
    imp = client.post("/api/imports/stage-rows", json=data).json()["import"]
    url = f"/api/imports/{imp['id']}"
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(lambda _: client.post(f"{url}/commit", json={}).status_code, range(2)))
    assert sorted(statuses) == [200, 409]
    assert client.post(f"{url}/commit", json={}).status_code == 409
    assert client.post(f"{url}/discard").status_code == 409
    assert len(db.list_accounts(uid)) == len(db.list_snapshots(uid)) == 1
    saved = db.get_staged_import(uid, imp["id"])
    assert saved["parsed_payload"]["committed_snapshot_ids"] == [db.list_snapshots(uid)[0]["id"]]

    imp = client.post("/api/imports/stage-rows", json=data).json()["import"]
    url = f"/api/imports/{imp['id']}"
    assert client.post(f"{url}/discard").status_code == 200
    assert client.post(f"{url}/commit", json={}).status_code == 409
    assert len(db.list_accounts(uid)) == 1


def test_staged_import_rolls_back_on_snapshot_failure(tmp_path: Path, monkeypatch) -> None:
    client = TestClient(create_portfolio_app(make_settings(tmp_path)))
    uid = login(client, "alice@example.com")["id"]
    db = client.app.state.db
    data = {"holdings": [{"name": "VTI", "market_value_usd": 100}]}
    imp = client.post("/api/imports/stage-rows", json=data).json()["import"]

    def fail_snapshot(*args, **kwargs):
        raise RuntimeError("fixture write failure")

    monkeypatch.setattr(db, "create_snapshot", fail_snapshot)
    with pytest.raises(RuntimeError, match="fixture write failure"):
        client.post(f"/api/imports/{imp['id']}/commit", json={})
    assert db.list_accounts(uid) == []
    assert db.get_staged_import(uid, imp["id"])["status"] == "ready"


def test_old_sample_account_with_new_real_snapshot_keeps_only_real_snapshot(tmp_path: Path) -> None:
    client = TestClient(create_portfolio_app(make_settings(tmp_path)))
    uid = login(client, "alice@example.com")["id"]
    db = client.app.state.db
    assert client.post("/api/demo/seed").status_code == 200
    account_id = db.list_accounts(uid)[0]["id"]
    real = db.create_snapshot(
        uid,
        account_id=account_id,
        as_of_date="2026-12-15",
        holdings=[{"ticker": "ABC", "name": "My holding", "market_value_usd": 500}],
    )
    with db._conn() as conn:
        conn.execute("UPDATE accounts SET notes = '[sample]', is_sample = 0")
        conn.execute("ALTER TABLE account_snapshots DROP COLUMN is_sample")
        conn.execute("PRAGMA user_version = 0")
    db._init_db()
    assert client.post("/api/portfolio/clear", json={"scope": "sample"}).status_code == 200
    assert [s["id"] for s in db.list_snapshots(uid)] == [real["id"]]
    assert [a["id"] for a in db.list_accounts(uid)] == [account_id]


def test_unified_screenshot_upload_fast_extract_and_fallback_when_no_key(tmp_path: Path, monkeypatch) -> None:
    """PORTFOLIO-2: /api/imports/upload runs in-memory Gemini extraction with zero raw-file persistence when keyed, and falls back to pending_ai only when GEMINI_API_KEY is unset."""
    fake_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64

    # 1. With GEMINI_API_KEY set: fast in-memory extraction, zero raw file saved on disk, staged directly as ready
    cfg_keyed = replace(make_settings(tmp_path / "keyed"), gemini_api_key="test-gemini-key")
    app_keyed = create_portfolio_app(cfg_keyed)
    alice = TestClient(app_keyed)
    uid = login(alice, "alice@example.com")["id"]

    calls: list[dict] = []

    def fake_extract(*, raw_bytes, mime_type, mode="table"):
        calls.append({"size": len(raw_bytes), "mime_type": mime_type, "mode": mode})
        return {
            "extracted": {
                "account_name": "Schwab Brokerage",
                "institution": "Charles Schwab",
                "account_mask": "****9012",
                "as_of_date": "2026-12-28",
                "notes": "Parsed cleanly in memory.",
                "holdings": [
                    {
                        "ticker": "VTI",
                        "name": "Vanguard Total Stock Market ETF",
                        "shares": 100.0,
                        "price_usd": 300.0,
                        "market_value_usd": 30000.0,
                        "cost_basis_usd": 20000.0,
                        "is_cash": False,
                        "has_short_term_lots": False,
                    }
                ],
            },
            "model": "gemini-helium",
            "usage": {"input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
        }

    monkeypatch.setattr(app_keyed.state.extractor, "extract", fake_extract)

    up_ok = alice.post(
        "/api/imports/upload",
        files={"file": ("positions.png", fake_png, "image/png")},
        data={"delete_raw_on_commit": "true"},
    )
    assert up_ok.status_code == 200
    body = up_ok.json()
    imp = body["import"]
    assert imp["status"] == "ready"
    assert imp["source_type"] == "screenshot"
    assert imp["raw_file_path"] == ""
    assert imp["has_raw_file"] is False
    assert imp["parsed_payload"]["parser_mode"] == "gemini_helium_screenshot"
    assert len(imp["parsed_payload"]["accounts"][0]["holdings"]) == 1
    assert len(calls) == 1
    # Zero raw-file disk persistence under user statements dir
    stmt_dir = cfg_keyed.user_statements_dir(uid)
    assert list(stmt_dir.iterdir()) == []

    # With explicit existing_account_id (e.g., from Quick Paste Ctrl/Cmd+V paste)
    acc = alice.post("/api/accounts", json={"name": "Schwab Roth", "institution": "Charles Schwab", "tax_bucket": "tax_free"}).json()["account"]
    up_paste = alice.post(
        "/api/imports/upload",
        files={"file": ("clipboard.png", fake_png, "image/png")},
        data={"existing_account_id": acc["id"]},
    )
    assert up_paste.status_code == 200
    assert up_paste.json()["import"]["parsed_payload"]["accounts"][0]["existing_account_id"] == acc["id"]
    assert list(stmt_dir.iterdir()) == []

    # Commit staged screenshot import cleanly
    commit = alice.post(f"/api/imports/{up_paste.json()['import']['id']}/commit", json={})
    assert commit.status_code == 200
    assert commit.json()["snapshots"][0]["computed_total_usd"] == 30000.0

    # 2. With GEMINI_API_KEY unset: falls back to pending_ai sandbox path
    cfg_nokey = replace(make_settings(tmp_path / "nokey"), gemini_api_key="")
    app_nokey = create_portfolio_app(cfg_nokey)
    bob = TestClient(app_nokey)
    login(bob, "bob@example.com")

    up_fb = bob.post(
        "/api/imports/upload",
        files={"file": ("scan.jpg", b"\xff\xd8\xff\xe0" + b"\x00" * 32, "image/jpeg")},
    )
    assert up_fb.status_code == 200
    fb_imp = up_fb.json()["import"]
    assert fb_imp["status"] == "pending_ai"
    assert fb_imp["source_type"] == "screenshot"
    assert fb_imp["parsed_payload"]["parser_mode"] == "image_vision"
    assert fb_imp["parsed_payload"]["is_scanned"] is True
    assert Path(fb_imp["raw_file_path"]).is_file()
