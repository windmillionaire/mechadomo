"""Tests for optional drop-in local brokerage CSV parser hooks (data/custom_broker_parsers.py)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_portfolio_app
from app.privacy import get_custom_hook_errors, parse_csv_statement


def _make_settings(tmp_path: Path) -> Settings:
    return Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        portfolio_origin="http://testserver",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-1234567890abcdef",
        admin_emails=frozenset({"alice@example.com"}),
        member_emails=frozenset(),
        gemini_api_key="",
        member_default_model="gemini-4-neon-high",
        member_default_effort="high",
        admin_default_model="gemini-4-neon-high",
        admin_default_effort="high",
        member_monthly_token_limit=0,
        admin_gemini_dir=tmp_path / "gemini-admin",
        agent_image="study-agent:latest",
        sandbox_network="study_sandbox_net",
        activity_touch_path=tmp_path / "last-active",
        dev_bypass_email="alice@example.com",
    )


def test_custom_broker_parser_hook_normalizes_legacy_aliases_and_pii(tmp_path: Path, monkeypatch) -> None:
    hook = tmp_path / "custom_broker_parsers.py"
    hook.write_text(
        """
def parse_ibkr(raw_bytes, filename):
    text = raw_bytes.decode("utf-8", errors="replace")
    if "IBKR-CUSTOM-HEADER" not in text:
        return None
    return {
        "institution": "Interactive Brokers",
        "statement_date": "2026-12-20",
        "accounts": [
            {
                "name": "IBKR Individual alice@example.com",
                "account_number_mask": "123456789999",
                "holdings": [
                    {"ticker": "VT", "name": "Vanguard Total World SSN 123-45-6789", "shares": 10.0, "price_usd": 120.0, "market_value_usd": 1200.0},
                    {"ticker": "SPAXX", "name": "Fidelity Gov Money Market", "shares": 500.0, "price_usd": 1.0, "market_value_usd": 500.0},
                ],
            }
        ],
        "warnings": [],
    }

CUSTOM_BROKER_CSV_PARSERS = [parse_ibkr]
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("PORTFOLIO_CUSTOM_PARSERS_FILE", str(hook))
    assert get_custom_hook_errors() == []

    res = parse_csv_statement(
        b"IBKR-CUSTOM-HEADER\nOwner SSN 123-45-6789\nVT,10,120\nSPAXX,500,1\n",
        "ibkr.csv",
    )
    assert res["institution"] == "Interactive Brokers"
    assert res["as_of_date"] == "2026-12-20"
    assert "123-45-6789" not in res["scrubbed_preview"]
    assert res["pii_redactions"]["ssn"] >= 1
    assert res["pii_redactions"]["emails"] >= 1
    assert res["pii_redactions"]["account_numbers"] >= 1

    acct = res["accounts"][0]
    assert acct["account_name"] == "IBKR Individual [REDACTED-EMAIL]"
    assert acct["account_mask"] == "****9999"
    assert acct["as_of_date"] == "2026-12-20"
    assert acct["computed_total_usd"] == 1700.0
    assert acct["reported_total_usd"] == 1700.0
    assert acct["holdings"][0]["ticker"] == "VT"
    assert acct["holdings"][0]["is_cash"] is False
    assert "123-45-6789" not in acct["holdings"][0]["name"]
    assert acct["holdings"][1]["ticker"] == "SPAXX"
    assert acct["holdings"][1]["is_cash"] is True


def test_custom_broker_upload_and_commit_end_to_end_canonical_and_alias_keys(
    tmp_path: Path, monkeypatch
) -> None:
    hook = tmp_path / "custom_broker_parsers.py"
    hook.write_text(
        """
def parse_alias_broker(raw_bytes, filename):
    text = raw_bytes.decode("utf-8", errors="replace")
    if "ALIAS-BROKER-CSV" not in text:
        return None
    return {
        "institution": "Alias Broker",
        "statement_date": "2026-12-18",
        "accounts": [
            {
                "name": "Alias Taxable",
                "account_number_mask": "****4321",
                "holdings": [
                    {"ticker": "VTI", "name": "Vanguard Total Stock", "shares": 20.0, "price_usd": 250.0, "market_value_usd": 5000.0},
                    {"ticker": "CASH", "name": "Cash Sweep", "market_value_usd": 750.0},
                ],
            }
        ],
    }

def parse_canonical_broker(raw_bytes, filename):
    text = raw_bytes.decode("utf-8", errors="replace")
    if "CANONICAL-BROKER-CSV" not in text:
        return None
    return {
        "institution": "Canonical Broker",
        "as_of_date": "2026-12-19",
        "accounts": [
            {
                "account_name": "Canonical Roth IRA",
                "account_mask": "****8765",
                "as_of_date": "2026-12-19",
                "holdings": [
                    {"ticker": "VXUS", "name": "Vanguard Total Intl", "shares": 40.0, "price_usd": 60.0, "market_value_usd": 2400.0, "is_cash": False},
                ],
            }
        ],
    }

CUSTOM_BROKER_CSV_PARSERS = [parse_alias_broker, parse_canonical_broker]
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("PORTFOLIO_CUSTOM_PARSERS_FILE", str(hook))

    client = TestClient(create_portfolio_app(_make_settings(tmp_path)))
    assert client.post("/api/auth/dev-login", json={"email": "alice@example.com"}).status_code == 200

    # 1) Legacy alias keys upload + commit
    up1 = client.post(
        "/api/imports/upload",
        files={"file": ("alias.csv", b"ALIAS-BROKER-CSV\nVTI,20,250\n", "text/csv")},
        data={"delete_raw_on_commit": "true"},
    )
    assert up1.status_code == 200
    imp1 = up1.json()["import"]
    assert imp1["status"] == "ready"
    acct1 = imp1["parsed_payload"]["accounts"][0]
    assert acct1["account_name"] == "Alias Taxable"
    assert acct1["account_mask"] == "****4321"
    assert acct1["as_of_date"] == "2026-12-18"
    assert acct1["computed_total_usd"] == 5750.0
    assert acct1["holdings"][1]["is_cash"] is True

    c1 = client.post(f"/api/imports/{imp1['id']}/commit", json={"delete_raw_on_commit": True})
    assert c1.status_code == 200
    assert len(c1.json()["snapshots"]) == 1
    assert c1.json()["snapshots"][0]["computed_total_usd"] == 5750.0

    # 2) Canonical keys upload + commit
    up2 = client.post(
        "/api/imports/upload",
        files={"file": ("canonical.csv", b"CANONICAL-BROKER-CSV\nVXUS,40,60\n", "text/csv")},
        data={"delete_raw_on_commit": "true"},
    )
    assert up2.status_code == 200
    imp2 = up2.json()["import"]
    assert imp2["status"] == "ready"
    acct2 = imp2["parsed_payload"]["accounts"][0]
    assert acct2["account_name"] == "Canonical Roth IRA"
    assert acct2["tax_bucket"] == "tax_free"
    assert acct2["computed_total_usd"] == 2400.0

    c2 = client.post(f"/api/imports/{imp2['id']}/commit", json={"delete_raw_on_commit": True})
    assert c2.status_code == 200
    assert len(c2.json()["snapshots"]) == 1
    assert c2.json()["snapshots"][0]["computed_total_usd"] == 2400.0

    ov = client.get("/api/portfolio/overview").json()
    names = {a["name"] for a in ov["accounts"]}
    assert {"Alias Taxable", "Canonical Roth IRA"}.issubset(names)


def test_custom_broker_hook_errors_reported(tmp_path: Path, monkeypatch) -> None:
    bad_hook = tmp_path / "broken_broker.py"
    bad_hook.write_text("def broken(:\n", encoding="utf-8")
    monkeypatch.setenv("PORTFOLIO_CUSTOM_PARSERS_FILE", str(bad_hook))
    errs = get_custom_hook_errors()
    assert len(errs) == 1
    assert "broken_broker.py" in errs[0]
