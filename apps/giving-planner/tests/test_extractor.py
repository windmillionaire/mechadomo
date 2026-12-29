from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_giving_app
from app.propublica import ProPublicaError


def _make_client(tmp_path: Path, *, gemini_api_key: str = "test-giving-key") -> TestClient:
    settings = Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        giving_origin="http://127.0.0.1:8150",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-giving-0123456789abcdef",
        admin_emails=frozenset({"alice@example.com"}),
        member_emails=frozenset(),
        gemini_api_key=gemini_api_key,
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-medium",
        admin_default_effort="medium",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "run" / "last-active",
        dev_bypass_email="alice@example.com",
    )
    return TestClient(create_giving_app(settings))


def _mock_gemini_response(payload: dict[str, Any]) -> MagicMock:
    resp = MagicMock()
    resp.ok = True
    resp.status_code = 200
    resp.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {"text": json.dumps(payload)},
                    ]
                }
            }
        ]
    }
    return resp


def test_extract_receipt_auth_validation_text_and_cost_basis(tmp_path: Path) -> None:
    # Missing API key returns 503
    client_no_key = _make_client(tmp_path / "nokey", gemini_api_key="")
    assert client_no_key.post("/api/extract-receipt", data={"text": "Donated $500"}).status_code == 401
    assert client_no_key.post("/api/auth/dev-login").status_code == 200
    assert client_no_key.post("/api/extract-receipt", data={"text": "   "}).status_code == 400
    r_503 = client_no_key.post("/api/extract-receipt", data={"text": "Donated $500 to GiveDirectly"})
    assert r_503.status_code == 503
    assert "GEMINI_API_KEY" in r_503.json()["detail"]

    client = _make_client(tmp_path / "withkey", gemini_api_key="test-giving-key")
    assert client.post("/api/auth/dev-login").status_code == 200

    captured: list[dict[str, Any]] = []

    def _fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float) -> MagicMock:
        assert headers["x-goog-api-key"] == "test-giving-key"
        assert "gemini-helium:generateContent" in url
        captured.append(json)
        if len(captured) == 1:
            return _mock_gemini_response(
                {
                    "entry_kind": "contribution",
                    "tx_date": "2026-04-10",
                    "org_name": "",
                    "ein": "",
                    "amount_usd": 7250.50,
                    "cost_basis_usd": 3100.25,
                    "asset_kind": "etf_fund",
                    "channel": "daf",
                    "designation": "",
                    "symbol": "vti",
                    "shares": 25.5,
                    "memo": "Journaled 25.5 shares VTI to Schwab DAF",
                }
            )
        return _mock_gemini_response(
            {
                "entry_kind": "grant",
                "tx_date": "2026-04-14",
                "org_name": "Against Malaria Foundation",
                "ein": "20-3069841",
                "amount_usd": 1500.0,
                "cost_basis_usd": None,
                "asset_kind": "cash",
                "channel": "daf",
                "designation": "Long-lasting insecticidal nets",
                "symbol": "",
                "shares": None,
                "memo": "DAF grant confirmation #991",
            }
        )

    with patch("toolbox_core.gemini_extract.requests.post", side_effect=_fake_post):
        # 1. Text-only DAF contribution with asset_kind + cost_basis_usd
        r1 = client.post(
            "/api/extract-receipt",
            data={
                "text": "Transferred 25.5 shares of VTI (FMV $7,250.50, cost basis $3,100.25) on 2026-04-10",
                "entry_kind": "contribution",
            },
        )
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["entry_kind"] == "contribution"
        assert d1["tx_date"] == "2026-04-10"
        assert d1["asset_kind"] == "etf_fund"
        assert d1["symbol"] == "VTI"
        assert d1["shares"] == 25.5
        assert d1["amount_usd"] == 7250.50
        assert d1["cost_basis_usd"] == 3100.25

        # 2. Combined text + screenshot grant receipt
        r2 = client.post(
            "/api/extract-receipt",
            data={"text": "Annual malaria nets grant", "entry_kind": "grant"},
            files={"file": ("grant.png", b"\x89PNG\r\n\x1a\nfakebytes", "image/png")},
        )
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["entry_kind"] == "grant"
        assert d2["org_name"] == "Against Malaria Foundation"
        assert d2["ein"] == "203069841"
        assert d2["amount_usd"] == 1500.0
        assert d2["designation"] == "Long-lasting insecticidal nets"

    assert len(captured) == 2
    assert all("inline_data" not in p for p in captured[0]["contents"][0]["parts"])
    assert any("inline_data" in p for p in captured[1]["contents"][0]["parts"])


def test_extract_org_profile_with_propublica_chaining_and_fallback(tmp_path: Path) -> None:
    client = _make_client(tmp_path, gemini_api_key="test-giving-key")
    assert client.post("/api/orgs/extract", data={"text": "GiveDirectly"}).status_code == 401
    assert client.post("/api/auth/dev-login").status_code == 200
    assert client.post("/api/orgs/extract", data={"text": "  "}).status_code == 400

    # Ensure default causes exist so suggested_cause maps to cause_bucket_id
    causes = client.get("/api/causes").json()
    assert causes
    first_cause = causes[0]

    # 1. Text-only URL/blurb without EIN -> chains ProPublica search + fetch_org_990 cleanly
    gemini_resp_no_ein = _mock_gemini_response(
        {
            "name": "GiveDirectly Inc",
            "ein": "",
            "website": "givedirectly.org",
            "suggested_cause": first_cause["slug"],
            "notes": "Direct unconditional cash transfers to families living in extreme poverty.",
        }
    )
    fake_search = [
        {
            "ein": "271661997",
            "ein_formatted": "27-1661997",
            "name": "GIVEDIRECTLY INC",
            "city": "New York",
            "state": "NY",
            "ntee_code": "Q33",
        }
    ]
    fake_990 = {
        "ein": "271661997",
        "org_meta": {
            "ein": "271661997",
            "ein_formatted": "27-1661997",
            "name": "GIVEDIRECTLY INC",
            "city": "New York",
            "state": "NY",
        },
        "filings": [{"tax_year": 2025, "total_revenue_usd": 250_000_000.0}],
    }

    with (
        patch("toolbox_core.gemini_extract.requests.post", return_value=gemini_resp_no_ein),
        patch("app.main.search_nonprofits", return_value=fake_search) as mock_search,
        patch("app.main.fetch_org_990", return_value=fake_990) as mock_fetch,
    ):
        r1 = client.post(
            "/api/orgs/extract",
            data={"text": "https://www.givedirectly.org — GiveWell standout cash transfers"},
        )
        assert r1.status_code == 200
        body = r1.json()
        assert body["name"] == "GiveDirectly Inc"
        assert body["ein"] == "271661997"
        assert body["ein_formatted"] == "27-1661997"
        assert body["website"] == "https://givedirectly.org"
        assert body["suggested_cause"] == first_cause["slug"]
        assert body["suggested_cause_id"] == first_cause["id"]
        assert "cash transfers" in body["notes"]
        assert body["propublica"]["matched"] is True
        assert body["propublica"]["filings_count"] == 1
        mock_search.assert_called_once()
        mock_fetch.assert_called_once_with("271661997")

    # 2. Image screenshot with EIN + ProPublica outage -> still succeeds gracefully!
    gemini_resp_with_ein = _mock_gemini_response(
        {
            "name": "Clean Air Task Force",
            "ein": "04-3512550",
            "website": "https://www.catf.us",
            "suggested_cause": "climate_env",
            "notes": "Climate technology and policy advocacy nonprofit.",
        }
    )
    with (
        patch("toolbox_core.gemini_extract.requests.post", return_value=gemini_resp_with_ein),
        patch("app.main.fetch_org_990", side_effect=ProPublicaError("ProPublica down", status_code=503)),
    ):
        r2 = client.post(
            "/api/orgs/extract",
            files={"file": ("catf.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
        )
        assert r2.status_code == 200
        body2 = r2.json()
        assert body2["name"] == "Clean Air Task Force"
        assert body2["ein"] == "043512550"
        assert body2["ein_formatted"] == "04-3512550"
        assert body2["website"] == "https://www.catf.us"
        assert body2["propublica"] is None

    # 3. Ambiguous ProPublica matches -> returns candidates without failing
    ambiguous_hits = [
        {"ein": "111111111", "ein_formatted": "11-1111111", "name": "HOPE CLINIC A", "city": "Boston", "state": "MA"},
        {"ein": "222222222", "ein_formatted": "22-2222222", "name": "HOPE CLINIC B", "city": "Austin", "state": "TX"},
    ]
    gemini_ambig = _mock_gemini_response(
        {
            "name": "Hope Clinic",
            "ein": "",
            "website": "https://hopeclinic.org",
            "suggested_cause": "",
            "notes": "Community health clinic.",
        }
    )
    with (
        patch("toolbox_core.gemini_extract.requests.post", return_value=gemini_ambig),
        patch("app.main.search_nonprofits", return_value=ambiguous_hits),
    ):
        r3 = client.post("/api/orgs/extract", data={"text": "Hope Clinic donation"})
        assert r3.status_code == 200
        body3 = r3.json()
        assert body3["ein"] == ""
        assert body3["propublica"]["matched"] is False
        assert len(body3["propublica"]["candidates"]) == 2


def test_extract_endpoints_record_usage_and_enforce_quotas(tmp_path: Path) -> None:
    settings = Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        giving_origin="http://127.0.0.1:8150",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-giving-0123456789abcdef",
        admin_emails=frozenset({"alice@example.com"}),
        member_emails=frozenset({"bob@example.com"}),
        gemini_api_key="test-giving-key",
        member_default_model="gemini-helium-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-medium",
        admin_default_effort="medium",
        member_monthly_token_limit=500,
        app_monthly_token_limit=1000,
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "run" / "last-active",
        dev_bypass_email="alice@example.com",
    )
    from app.auth import SESSION_COOKIE, TokenSigner

    app = create_giving_app(settings)
    alice = TestClient(app)
    bob = TestClient(app)
    assert alice.post("/api/auth/dev-login").status_code == 200
    bob_user = app.state.db.upsert_user(
        email="bob@example.com", name="Bob", picture="", role="member"
    )
    bob_tok = TokenSigner(settings.app_secret_key).sign_session(
        bob_user["id"], bob_user["email"], "member"
    )
    bob.cookies.set(SESSION_COOKIE, bob_tok)

    resp = _mock_gemini_response(
        {
            "entry_kind": "grant",
            "tx_date": "2026-04-14",
            "org_name": "GiveDirectly",
            "ein": "27-1661997",
            "amount_usd": 500.0,
            "cost_basis_usd": None,
            "asset_kind": "cash",
            "channel": "daf",
            "designation": "",
            "symbol": "",
            "shares": None,
            "memo": "Grant",
        }
    )
    resp.json.return_value["usageMetadata"] = {
        "promptTokenCount": 400,
        "candidatesTokenCount": 200,
        "totalTokenCount": 600,
    }

    with patch("toolbox_core.gemini_extract.requests.post", return_value=resp):
        r_ok = bob.post("/api/extract-receipt", data={"text": "Donated $500 to GiveDirectly"})
        assert r_ok.status_code == 200

    # Usage recorded in ledger (600 tokens >= Bob's 500 token member limit)
    bob_user = app.state.db.get_user_by_email("bob@example.com")
    bob_usage = app.state.db.get_monthly_usage(bob_user["id"])
    assert bob_usage["total_tokens"] == 600
    assert bob_usage["total_cost_usd"] > 0

    # Both extract endpoints now reject Bob with 429
    assert bob.post("/api/extract-receipt", data={"text": "Another $250"}).status_code == 429
    assert bob.post("/api/orgs/extract", data={"text": "GiveDirectly"}).status_code == 429

    # Once app_monthly_token_limit (1000) is exceeded, even admin extract calls return 429
    app.state.db.record_usage(
        bob_user["id"],
        model="gemini-helium",
        auth_mode="api_key",
        input_tokens=300,
        output_tokens=200,
        cost_usd=0.001,
    )
    assert alice.post("/api/extract-receipt", data={"text": "Admin receipt"}).status_code == 429
    assert alice.post("/api/orgs/extract", data={"text": "Admin org"}).status_code == 429
