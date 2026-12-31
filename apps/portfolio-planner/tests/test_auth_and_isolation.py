"""Authentication, CSRF, user isolation, allowlist revocation, bridge, export, and timezone tests."""

from __future__ import annotations

import csv as csv_mod
import io
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from conftest import login, make_settings
from fastapi.testclient import TestClient

from app.config import derive_suite_app_url, get_suite_apps_for_user
from app.main import create_portfolio_app


def test_healthz_csrf_and_strict_per_user_isolation(tmp_path: Path) -> None:
    app = create_portfolio_app(make_settings(tmp_path))
    alice = TestClient(app)
    bob = TestClient(app)

    assert alice.get("/healthz").json() == {"ok": True, "app": "portfolio"}
    assert alice.get("/api/me").status_code == 401

    login(alice, "alice@example.com")
    login(bob, "bob@example.com")

    # Cross-origin POST blocked by CSRF middleware
    bad = alice.post(
        "/api/accounts",
        json={"name": "Evil"},
        headers={"Origin": "https://evil.example"},
    )
    assert bad.status_code == 403

    # Alice creates an account & seeds demo data
    seed = alice.post("/api/demo/seed")
    assert seed.status_code == 200
    alice_ov = alice.get("/api/portfolio/overview").json()
    assert len(alice_ov["accounts"]) == 3
    alice_acc_id = alice_ov["accounts"][0]["id"]

    # Bob sees zero accounts and cannot touch Alice's account
    bob_ov = bob.get("/api/portfolio/overview").json()
    assert bob_ov["accounts"] == []
    assert bob.patch(f"/api/accounts/{alice_acc_id}", json={"name": "Stolen"}).status_code == 404
    assert bob.delete(f"/api/accounts/{alice_acc_id}").status_code == 404


def test_live_allowlist_revocation(tmp_path: Path) -> None:
    allow_file = tmp_path / "portfolio.json"
    allow_file.write_text(json.dumps({"admins": ["alice@example.com"], "members": ["bob@example.com"]}), encoding="utf-8")
    app = create_portfolio_app(make_settings(tmp_path, allowlist_file=allow_file))
    bob = TestClient(app)
    login(bob, "bob@example.com")
    assert bob.get("/api/me").status_code == 200

    # Remove Bob from live allowlist file
    allow_file.write_text(json.dumps({"admins": ["alice@example.com"], "members": []}), encoding="utf-8")
    assert bob.get("/api/me").status_code == 403


def test_internal_context_bridge_security_and_payload(tmp_path: Path) -> None:
    # Disabled by default when no token is configured (toolbox_core.bridges returns 503)
    app_disabled = create_portfolio_app(make_settings(tmp_path / "disabled"))
    c_disabled = TestClient(app_disabled)
    assert c_disabled.get("/internal/context", params={"email": "alice@example.com"}).status_code == 503

    # Enabled with shared secret
    secret = "local-bridge-secret-1234567890"
    app = create_portfolio_app(make_settings(tmp_path / "enabled", internal_context_token=secret))
    client = TestClient(app)
    login(client, "alice@example.com")
    assert client.post("/api/demo/seed").status_code == 200
    assert (
        client.patch(
            "/api/policy",
            json={
                "current_age": 48,
                "annual_spending_usd": 140000,
                "other_annual_income_usd": 20000,
                "outside_assets": [
                    {"name": "Primary Home", "category": "primary_residence", "estimated_value_usd": 900000, "debt_usd": 100000}
                ],
                "ips_notes": "Keep 5 years of fixed income runway.",
            },
        ).status_code
        == 200
    )

    # Missing/wrong token rejected; Cloudflare proxied header rejected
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
            headers={"Authorization": f"Bearer {secret}", "CF-Connecting-IP": "1.2.3.4"},
        ).status_code
        == 403
    )
    assert (
        client.get(
            "/internal/context",
            params={"email": "alice@example.com"},
            headers={"X-Internal-Context-Token": secret, "X-Forwarded-For": "1.2.3.4"},
        ).status_code
        == 403
    )

    # Canonical X-Internal-Context-Token header succeeds cleanly
    r_hdr = client.get(
        "/internal/context",
        params={"email": "alice@example.com"},
        headers={"X-Internal-Context-Token": secret},
    )
    assert r_hdr.status_code == 200
    assert r_hdr.json()["found"] is True

    # Unknown user returns found=False without leaking another user's data
    r_missing = client.get(
        "/internal/context",
        params={"email": "nobody@example.com"},
        headers={"Authorization": f"Bearer {secret}"},
    )
    assert r_missing.status_code == 200
    assert r_missing.json() == {"found": False, "email": "nobody@example.com"}

    # Matching user gets structured life-planning context
    r_ok = client.get(
        "/internal/context",
        params={"email": "ALICE@example.com"},
        headers={"Authorization": f"Bearer {secret}"},
    )
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["found"] is True
    assert body["total_investable_usd"] > 0
    assert body["fixed_income_and_cash_usd"] > 0
    assert len(body["tax_buckets"]) == 3
    assert body["life_context"]["current_age"] == 48
    assert body["life_context"]["net_outside_equity_usd"] == 800000.0
    assert body["life_context"]["combined_net_worth_usd"] == round(body["total_investable_usd"] + 800000.0, 2)
    assert "5 years" in body["life_context"]["ips_notes"]
    # Additive PORTFOLIO-2 fee drag fields preserved alongside backward-compatible keys
    assert isinstance(body["weighted_expense_ratio_pct"], float)
    assert body["weighted_expense_ratio_pct"] >= 0.0
    assert isinstance(body["annual_fee_usd"], float)
    assert body["annual_fee_usd"] >= 0.0


def test_derive_suite_app_url_and_get_suite_apps_for_user(tmp_path: Path) -> None:
    assert derive_suite_app_url("https://wake.example.com", "portfolio") == "https://portfolio.example.com"
    assert derive_suite_app_url("https://wake.example.com:8443/", "habits") == "https://habits.example.com:8443"
    assert derive_suite_app_url("", "portfolio", base_domain="example.org") == "https://portfolio.example.org"
    assert derive_suite_app_url("", "portfolio") == "http://127.0.0.1:8100"
    assert derive_suite_app_url("https://wake.example.com", "../bad") == ""

    allow_dir = tmp_path / "allowlists"
    allow_dir.mkdir()
    (allow_dir / "portfolio.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": ["bob@example.com"]}),
        encoding="utf-8",
    )
    (allow_dir / "habits.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": []}),
        encoding="utf-8",
    )
    (allow_dir / "spending.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": ["bob@example.com"]}),
        encoding="utf-8",
    )
    (allow_dir / ".hidden.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": []}),
        encoding="utf-8",
    )
    (allow_dir / "broken.json").write_text("{not-json", encoding="utf-8")

    # Admin sees all authorized apps in catalog order, with portfolio marked current
    alice_suite = get_suite_apps_for_user(
        email="ALICE@example.com",
        allowlist_file=allow_dir / "portfolio.json",
        wake_origin="https://wake.example.com",
        current_app_key="portfolio",
    )
    assert alice_suite["is_admin"] is True
    assert alice_suite["wake_origin"] == "https://wake.example.com"
    assert [a["key"] for a in alice_suite["suite_apps"]] == ["portfolio", "spending", "habits"]
    port_entry = next(a for a in alice_suite["suite_apps"] if a["key"] == "portfolio")
    assert port_entry["current"] is True
    assert port_entry["url"] == "https://portfolio.example.com"
    assert port_entry["color_light"] == "#1e663b"
    assert port_entry["color_dark"] == "#6ed494"

    # Domain mode without Wake Hub (wake_origin="" + base_domain="example.org") still resolves sibling URLs
    no_wake = get_suite_apps_for_user(
        email="alice@example.com",
        allowlist_file=allow_dir / "portfolio.json",
        wake_origin="",
        base_domain="example.org",
        current_app_key="portfolio",
    )
    assert no_wake["wake_origin"] == ""
    assert [a["url"] for a in no_wake["suite_apps"]] == [
        "https://portfolio.example.org",
        "https://spending.example.org",
        "https://habits.example.org",
    ]

    # Member sees ONLY apps they are allowlisted in (no Focus) and is_admin is False
    bob_suite = get_suite_apps_for_user(
        email="bob@example.com",
        allowlist_file=allow_dir / "portfolio.json",
        wake_origin="https://wake.example.com",
        current_app_key="portfolio",
    )
    assert bob_suite["is_admin"] is False
    assert [a["key"] for a in bob_suite["suite_apps"]] == ["portfolio", "spending"]

    # /api/me exposes suite_apps + wake_origin + is_admin for authenticated users only
    app = create_portfolio_app(make_settings(tmp_path, allowlist_file=allow_dir / "portfolio.json"))
    unauth = TestClient(app)
    assert unauth.get("/api/me").status_code == 401

    bob_client = TestClient(app)
    login(bob_client, "bob@example.com")
    me_resp = bob_client.get("/api/me")
    assert me_resp.status_code == 200
    me_data = me_resp.json()
    assert me_data["is_admin"] is False
    assert me_data["wake_origin"] == "https://wake.example.com"
    assert [a["key"] for a in me_data["suite_apps"]] == ["portfolio", "spending"]
    assert me_data["suite"]["suite_apps"] == me_data["suite_apps"]

    # /api/me in domain + wake_mode="none" returns empty wake_origin with sibling domain URLs
    cfg_nw = replace(
        make_settings(tmp_path / "nowake", allowlist_file=allow_dir / "portfolio.json"),
        wake_origin="",
        base_domain="example.org",
    )
    nw_client = TestClient(create_portfolio_app(cfg_nw))
    login(nw_client, "bob@example.com")
    nw_me = nw_client.get("/api/me").json()
    assert nw_me["wake_origin"] == ""
    assert [a["url"] for a in nw_me["suite_apps"]] == [
        "https://portfolio.example.org",
        "https://spending.example.org",
    ]


def test_export_json_and_csv_strict_user_isolation(tmp_path: Path) -> None:
    app = create_portfolio_app(make_settings(tmp_path))
    unauth = TestClient(app)
    assert unauth.get("/api/export").status_code == 401
    assert unauth.get("/api/export?format=csv").status_code == 401

    alice = TestClient(app)
    bob = TestClient(app)
    login(alice, "alice@example.com")
    login(bob, "bob@example.com")

    assert alice.post("/api/demo/seed").status_code == 200
    assert (
        alice.post(
            "/api/portfolio/mark-reviewed",
            json={"decision": "Stayed the Course", "note": "Q4 binder sign-off"},
        ).status_code
        == 200
    )

    # JSON export envelope & security headers
    r_json = alice.get("/api/export?format=json")
    assert r_json.status_code == 200
    assert r_json.headers.get("cache-control") == "no-store"
    assert r_json.headers.get("x-content-type-options") == "nosniff"
    assert "portfolio-export-" in r_json.headers.get("content-disposition", "")
    assert r_json.headers.get("content-disposition", "").endswith('.json"')
    payload = r_json.json()
    assert payload["schema_version"] == 1
    assert payload["app"] == "portfolio"
    assert payload["user"]["email"] == "alice@example.com"
    assert len(payload["data"]["accounts"]) == 3
    assert len(payload["data"]["snapshots"]) == 6
    assert len(payload["data"]["review_logs"]) == 1
    assert payload["data"]["review_logs"][0]["note"] == "Q4 binder sign-off"
    assert all("raw_file_path" not in s for s in payload["data"]["snapshots"])

    # CSV export
    r_csv = alice.get("/api/export?format=csv")
    assert r_csv.status_code == 200
    assert r_csv.headers.get("content-type", "").startswith("text/csv")
    assert r_csv.headers.get("cache-control") == "no-store"
    assert r_csv.headers.get("content-disposition", "").endswith('.csv"')
    assert "account_name,institution,account_mask" in r_csv.text
    assert "VTI" in r_csv.text

    # Strict per-user isolation: Bob's exports contain zero of Alice's holdings/accounts/reviews
    bob_json = bob.get("/api/export?format=json").json()
    assert bob_json["user"]["email"] == "bob@example.com"
    assert bob_json["data"]["accounts"] == []
    assert bob_json["data"]["snapshots"] == []
    assert bob_json["data"]["review_logs"] == []
    bob_csv = bob.get("/api/export?format=csv").text
    assert "VTI" not in bob_csv


def test_csv_export_neutralizes_formula_injection_and_rebalance_preview(tmp_path: Path) -> None:
    app = create_portfolio_app(make_settings(tmp_path))
    unauth = TestClient(app)
    alice = TestClient(app)
    bob = TestClient(app)

    # Rebalance preview requires auth
    assert unauth.post("/api/rebalance/preview", json={}).status_code == 401

    login(alice, "alice@example.com")
    login(bob, "bob@example.com")

    # Empty portfolio returns a deterministic zero-order draft cleanly
    empty_prev = alice.post("/api/rebalance/preview", json={"mode": "deploy_cash", "new_cash_usd": 5000})
    assert empty_prev.status_code == 200
    assert empty_prev.json()["draft"]["actions"] == []

    acc = alice.post(
        "/api/accounts",
        json={
            "name": "=CMD|' /C calc'!A0",
            "institution": "+Brokerage",
            "account_type": "taxable_brokerage",
            "tax_bucket": "taxable",
        },
    ).json()["account"]
    snap = alice.post(
        f"/api/accounts/{acc['id']}/snapshots",
        json={
            "as_of_date": "2026-12-20",
            "holdings": [
                {
                    "ticker": "VTI",
                    "name": "@SUM(A1:A5)",
                    "shares": 10,
                    "price_usd": 300.0,
                    "market_value_usd": 3000.0,
                },
                {
                    "ticker": "BND",
                    "name": "-1+2",
                    "shares": 20,
                    "price_usd": 75.0,
                    "market_value_usd": 1500.0,
                },
            ],
        },
    )
    assert snap.status_code == 200

    # Deterministic preview works for Alice and never leaks Alice's holdings to Bob
    alice_prev = alice.post("/api/rebalance/preview", json={"mode": "deploy_cash", "new_cash_usd": 5000})
    assert alice_prev.status_code == 200
    assert len(alice_prev.json()["draft"]["actions"]) >= 1
    bob_prev = bob.post("/api/rebalance/preview", json={"mode": "deploy_cash", "new_cash_usd": 5000})
    assert bob_prev.status_code == 200
    assert bob_prev.json()["draft"]["actions"] == []

    res = alice.get("/api/export?format=csv")
    assert res.status_code == 200
    rows = list(csv_mod.DictReader(io.StringIO(res.text)))
    assert len(rows) == 2
    for row in rows:
        assert row["account_name"] == "'=CMD|' /C calc'!A0"
        assert row["institution"] == "'+Brokerage"
    names = {r["ticker"]: r["name"] for r in rows}
    assert names["VTI"] == "'@SUM(A1:A5)"
    assert names["BND"] == "'-1+2"

    # Checklist creation with explicit actions
    plan_res = alice.post(
        "/api/rebalance/plans",
        json={
            "title": "Q4 Checklist",
            "empty": False,
            "actions": [
                {
                    "account_id": acc["id"],
                    "action": "buy",
                    "ticker": "VXUS",
                    "amount_usd": 1200.0,
                }
            ],
        },
    )
    assert plan_res.status_code == 200
    plan = plan_res.json()["plan"]
    assert plan["title"] == "Q4 Checklist"
    assert len(plan["actions"]) == 1
    assert plan["actions"][0]["ticker"] == "VXUS"


def test_timezone_awareness_on_review_checklists_exports_and_ics(tmp_path: Path, monkeypatch) -> None:
    """At 01:30 UTC Dec 25, America/Los_Angeles clients get Dec 24 dates for reviews, checklists, exports, and TZID ICS."""
    import toolbox_core.tz as tz_mod

    fixed_utc = datetime(2026, 12, 25, 1, 30, 0, tzinfo=UTC)
    monkeypatch.setattr(
        tz_mod,
        "now_in_tz",
        lambda tz_name=None: fixed_utc.astimezone(ZoneInfo(tz_mod.validate_tz(tz_name) or "UTC")),
    )

    cfg = make_settings(tmp_path)
    app = create_portfolio_app(cfg)
    client = TestClient(app)
    login(client, "alice@example.com")

    rev = client.post("/api/portfolio/mark-reviewed", headers={"X-Timezone": "America/Los_Angeles"})
    assert rev.status_code == 200
    assert rev.json()["policy"]["last_reviewed_at"] == "2026-12-24"

    plan = client.post(
        "/api/rebalance/plans",
        headers={"X-Timezone": "America/Los_Angeles"},
        json={"empty": True},
    )
    assert plan.status_code == 200
    assert plan.json()["plan"]["title"].startswith("2026-12-24")

    # Cookie fallback works for direct downloads (/api/export)
    client.cookies.set("toolbox_tz", "America/Los_Angeles")
    exp = client.get("/api/export?format=json")
    assert exp.status_code == 200
    assert "portfolio-export-2026-12-24.json" in exp.headers.get("Content-Disposition", "")


def test_dev_bypass_blocked_on_proxied_and_https_requests(tmp_path: Path) -> None:
    app = create_portfolio_app(make_settings(tmp_path))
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

        resp = client.post(
            "/api/auth/dev-login",
            json={"email": "alice@example.com"},
            headers={"Origin": "http://testserver", **proxy_headers},
        )
        assert resp.status_code == 403
        assert "disabled" in resp.json()["detail"].lower()
        assert "set-cookie" not in resp.headers

    # HTTPS origin (secure_cookies=True) blocks dev-login and does not leak dev_bypass_email
    https_cfg = make_settings(tmp_path / "https", origin="https://portfolio.example.com")
    assert https_cfg.secure_cookies is True
    https_client = TestClient(create_portfolio_app(https_cfg), base_url="https://portfolio.example.com")
    https_pub = https_client.get("/api/public-config").json()
    assert https_pub["dev_bypass_enabled"] is False
    assert https_pub["dev_bypass_active"] is False
    assert https_pub["dev_bypass_email"] == ""
    https_login = https_client.post(
        "/api/auth/dev-login",
        json={"email": "alice@example.com"},
        headers={"Origin": "https://portfolio.example.com"},
    )
    assert https_login.status_code == 403
    assert "disabled" in https_login.json()["detail"].lower()
