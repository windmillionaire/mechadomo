"""Auth boundaries, shell/PWA assets, extraction endpoint, and runner inheritance tests."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from conftest import make_settings
from fastapi.testclient import TestClient

from app.main import STATIC_DIR, create_decisions_app


def test_healthz_unauth_boundary_and_csrf_guard(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_decisions_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8170")

    assert client.get("/healthz").json() == {"ok": True, "app": "decisions"}

    pub = client.get("/api/public-config")
    assert pub.status_code == 200
    pub_body = pub.json()
    assert pub_body["app_key"] == "decisions"
    assert pub_body["app_name"] == "Decisions"
    assert pub_body["google_oauth_client_id"] == cfg.google_oauth_client_id
    assert pub_body["google_client_id"] == cfg.google_oauth_client_id
    assert pub_body["dev_bypass_active"] is True
    assert pub_body["dev_bypass"] is True
    assert "sentry_frontend_dsn" in pub_body
    assert "sentry_environment" in pub_body
    assert "sentry_release" in pub_body
    assert "suite" not in pub_body
    assert "user" not in pub_body
    # Ensure /api/public-config is registered once (deduplicated)
    pub_routes = [
        p for p, spec in app.openapi()["paths"].items() if p == "/api/public-config" and "get" in spec
    ]
    assert len(pub_routes) == 1

    # Strict 401 on all bootstrap / session identity endpoints when unauthenticated
    for path in ("/api/bootstrap", "/api/me", "/api/auth/me"):
        resp = client.get(path)
        assert resp.status_code == 401, f"{path} should return 401 when unauthenticated"

    assert client.get("/api/decisions").status_code == 401

    # Cross-origin POST blocked by CSRF origin guard
    bad = client.post("/api/auth/dev", headers={"Origin": "https://evil.example.com"})
    assert bad.status_code == 403


def test_https_runtime_rejects_dev_bypass(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path, origin="https://decisions.example.com", dev_email="admin@example.com")
    with pytest.raises(RuntimeError, match="DECISIONS_DEV_BYPASS_EMAIL"):
        cfg.validate_runtime()


def test_toolbox_ui_assets_importmap_and_sw(tmp_path: Path) -> None:
    cfg = make_settings(tmp_path)
    app = create_decisions_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8170")

    home = client.get("/")
    assert home.status_code == 200
    html = home.text
    assert "?v=" not in html
    assert '<script type="importmap">' in html
    assert '"toolbox-ui"' in html

    ui_asset_match = re.search(r"/_toolbox/ui/v/[0-9a-f]+/ui\.js", html)
    assert ui_asset_match is not None
    ui_resp = client.get(ui_asset_match.group(0))
    assert ui_resp.status_code == 200
    assert "immutable" in (ui_resp.headers.get("cache-control") or "")

    app_asset_match = re.search(r"/static/v/[0-9a-f]+/app\.js", html)
    assert app_asset_match is not None
    app_resp = client.get(app_asset_match.group(0))
    assert app_resp.status_code == 200
    assert "immutable" in (app_resp.headers.get("cache-control") or "")
    assert "OPEN_URL" in app_resp.text
    assert 'name="apple-mobile-web-app-capable" content="yes"' in html
    assert 'rel="apple-touch-icon"' in html

    manifest_resp = client.get("/manifest.json")
    assert manifest_resp.status_code == 200
    icon_srcs = [item["src"] for item in manifest_resp.json().get("icons", [])]
    assert any(src.endswith("/icon-192.png") for src in icon_srcs)
    assert any(src.endswith("/icon-512.png") for src in icon_srcs)
    for src in icon_srcs:
        assert client.get(src).status_code == 200

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"
    assert "sw-runtime.js" in sw.text
    assert "decisions" in sw.text

    # Verify every precached asset in /sw.js (including all split JS/CSS modules) serves HTTP 200
    cfg_match = re.search(r"self\.__TOOLBOX_SW__\s*=\s*(\{[\s\S]*?\});", sw.text)
    assert cfg_match is not None
    sw_cfg = json.loads(cfg_match.group(1))
    assert sw_cfg.get("enablePush") is True
    assert sw_cfg.get("pushDefaultUrl") == "/#tab=journal"
    precached = list(sw_cfg.get("uiAssets") or []) + list(sw_cfg.get("extraPrecache") or [])
    assert precached
    for url in precached:
        r = client.get(url)
        assert r.status_code == 200, f"Precached URL {url} returned {r.status_code}"

    # Verify every JS/CSS file under static/ is present in extraPrecache
    extra_precache = sw_cfg.get("extraPrecache") or []
    for asset in sorted(STATIC_DIR.rglob("*")):
        if asset.is_file() and asset.suffix in {".js", ".css"}:
            rel = asset.relative_to(STATIC_DIR).as_posix()
            assert any(u.endswith(f"/{rel}") for u in extra_precache), f"Missing {rel} from /sw.js precache"


def test_decisions_extract_autofill_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = replace(make_settings(tmp_path), gemini_api_key="test-gemini-key")
    app = create_decisions_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8170")

    # Unauthenticated returns 401
    assert client.post("/api/decisions/extract", json={"text": "Offer A vs B"}).status_code == 401

    assert client.post("/api/auth/dev").status_code == 200

    def fake_extract(**kwargs: Any) -> dict[str, Any]:
        assert "Offer A" in kwargs.get("text", "")
        return {
            "title": "Choose between Job Offer A and Staying",
            "mode": "deep",
            "reversibility": "costly",
            "core_question": "Does the extra scope outweigh the commute?",
            "deadline": "2026-06-15",
            "brain_dump": "Offer A pays 15% more with a 35-minute commute.",
            "options": [{"title": "Accept Offer A"}, {"title": "Stay in current role"}],
            "criteria": [{"name": "Daily Commute", "weight": 5, "is_dealbreaker": False}],
            "parked": [{"kind": "worry", "text": "Will the new manager be supportive?"}],
        }

    monkeypatch.setattr("toolbox_core.gemini_extract.extract_structured_json", fake_extract)

    res = client.post("/api/decisions/extract", json={"text": "Offer A pays 15% more..."})
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    fields = body["fields"]
    assert fields["title"] == "Choose between Job Offer A and Staying"
    assert fields["mode"] == "manual"
    assert fields["reversibility"] == "costly"
    assert len(fields["options"]) == 2
    assert len(fields["criteria"]) == 1
    assert len(fields["parked"]) == 1


def test_decisions_agent_runner_inherits_shared_kernel(tmp_path: Path) -> None:
    from app.agent_runner import DecisionsAgentRunner
    from toolbox_core.agent_runner import ToolboxAgentRunner

    cfg = make_settings(tmp_path)
    runner = DecisionsAgentRunner(cfg)
    assert isinstance(runner, ToolboxAgentRunner)
    assert runner.enable_feedback is True
    assert runner.write_manifest is True
    assert runner.proposal_fence_tag == "decisions-proposal"


def test_openapi_lockdown_proxy_dev_bypass_and_extract_usage_recording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = replace(make_settings(tmp_path), gemini_api_key="test-gemini-key")
    app = create_decisions_app(cfg)
    client = TestClient(app, base_url="http://127.0.0.1:8170")

    # OpenAPI & interactive docs locked down
    assert app.openapi_url is None and app.docs_url is None and app.redoc_url is None
    for doc_path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(doc_path).status_code == 404

    # Proxied requests cannot use dev bypass or dev-login
    for proxy_headers in ({"CF-Connecting-IP": "203.0.113.10"}, {"X-Forwarded-For": "203.0.113.10"}):
        pub = client.get("/api/public-config", headers=proxy_headers).json()
        assert pub["dev_bypass_active"] is False
        assert pub["dev_bypass"] is False
        for endpoint in ("/api/auth/dev", "/api/auth/dev-login"):
            resp = client.post(
                endpoint,
                headers={"Origin": "http://127.0.0.1:8170", **proxy_headers},
            )
            assert resp.status_code == 403
            assert "set-cookie" not in resp.headers

    # Extract route records token usage via register_extract_endpoint(record_usage=...)
    assert client.post("/api/auth/dev-login").status_code == 200
    uid = client.get("/api/auth/me").json()["user"]["id"]
    assert app.state.db.monthly_usage(uid)["total_tokens"] == 0

    def fake_extract_with_usage(**_kwargs: Any) -> tuple[dict[str, Any], dict[str, int]]:
        return (
            {
                "title": "Pick Laptop",
                "mode": "quick",
                "reversibility": "reversible",
                "core_question": "Which laptop?",
                "options": [{"title": "Model X"}, {"title": "Model Y"}],
            },
            {"input_tokens": 120, "output_tokens": 45, "total_tokens": 165},
        )

    monkeypatch.setattr(
        "toolbox_core.gemini_extract.extract_structured_json_with_usage",
        fake_extract_with_usage,
    )
    res = client.post("/api/decisions/extract", json={"text": "Model X vs Model Y"})
    assert res.status_code == 200
    assert app.state.db.monthly_usage(uid)["total_tokens"] == 165


def test_decisions_suite_settings_retired_tab_and_tz_sync(tmp_path: Path) -> None:
    from conftest import FakeCoachRunner

    cfg = make_settings(tmp_path)
    runner = FakeCoachRunner(["Consider reversible steps first."])
    app = create_decisions_app(cfg, coach_runner=runner)
    client = TestClient(app, base_url="http://127.0.0.1:8170")

    # 1. Tab 4 Settings retired; primary nav is Option B desktop topbar switch + mobile bottom nav (Decisions / Calibration)
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert 'data-tab="settings"' not in html
    assert 'id="tab-settings"' not in html
    assert 'id="templates-grid"' not in html
    assert 'id="dec-share-btn"' not in html
    assert 'id="dec-print-btn"' not in html
    assert 'id="dec-export-md-btn"' not in html
    assert '<tb-settings-modal id="settings-modal"></tb-settings-modal>' in html
    nav_switch = re.search(r'<div id="nav-switch"[^>]*>(.*?)</div>', html, re.S)
    assert nav_switch is not None
    desktop_nav_labels = [
        re.sub(
            r"\s+",
            " ",
            re.sub(r"<[^>]+>", "", re.sub(r'<span[^>]*class="[^"]*tb-count[^"]*"[^>]*>.*?</span>\s*</span>', "", m, flags=re.S)),
        ).strip()
        for m in re.findall(r'<button[^>]+class="nav-switch-btn"[^>]*>(.*?)</button>', nav_switch.group(1), re.S)
    ]
    assert desktop_nav_labels == ["Decisions", "Calibration"]
    mobile_nav = re.search(r'<nav id="mobile-bottom-nav"[^>]*>(.*?)</nav>', html, re.S)
    assert mobile_nav is not None
    mobile_nav_labels = [
        re.sub(
            r"\s+",
            " ",
            re.sub(r"<[^>]+>", "", re.sub(r'<span[^>]*class="[^"]*tb-count[^"]*"[^>]*>.*?</span>\s*</span>', "", m, flags=re.S)),
        ).strip()
        for m in re.findall(r'<button[^>]+class="[^"]*mobile-nav-btn[^"]*"[^>]*>(.*?)</button>', mobile_nav.group(1), re.S)
    ]
    assert mobile_nav_labels == ["Decisions", "Calibration"]
    assert 'id="step-bar-wrap"' in html
    assert 'id="step-rail"' in html
    events_js = (STATIC_DIR / "js" / "events.js").read_text(encoding="utf-8")
    assert "setUtilities(" not in events_js
    workbench_js = (STATIC_DIR / "js" / "views" / "workbench.js").read_text(encoding="utf-8")
    assert 'tab === "settings"' in workbench_js
    assert "openSettingsModal()" in workbench_js

    # 2. Authenticate and inspect GET /api/suite/settings
    assert client.post("/api/auth/dev").status_code == 200
    st = client.get("/api/suite/settings", headers={"X-Timezone": "America/Los_Angeles"})
    assert st.status_code == 200, st.text
    st_body = st.json()
    assert st_body["app"]["schema"][0]["key"] == "default_mode"
    assert st_body["app"]["values"]["default_mode"] == "guided"
    assert st_body["app"]["ai_notes"]["supported"] is True
    assert st_body["app"]["ai_notes"]["label"] == "Personal decision principles"
    assert st_body["usage"]["supported"] is True
    assert st_body["push"]["supported"] is True
    assert [s["id"] for s in st_body["push"]["slots"]] == ["revisit"]
    assert st_body["push"]["slots"][0]["enabled"] is False
    assert not st_body.get("shares", {}).get("supported")
    assert st_body["data_actions"]["print"] is False
    assert st_body["data_actions"]["exports"] == [
        {"label": "Export JSON", "url": "/api/export?format=json", "format": "json"}
    ]

    # 3. PATCH /api/suite/app-settings updates default_mode and notes
    app_patch = client.patch(
        "/api/suite/app-settings",
        json={
            "values": {"default_mode": "manual"},
            "ai_notes": "Prefer reversible experiments before irreversible commitments.",
        },
    )
    assert app_patch.status_code == 200, app_patch.text
    assert app_patch.json()["values"]["default_mode"] == "manual"
    assert app_patch.json()["ai_notes"] == "Prefer reversible experiments before irreversible commitments."
    # Invalid default_mode rejected cleanly
    assert client.patch("/api/suite/app-settings", json={"values": {"default_mode": "invalid"}}).status_code == 400

    # 4. Legacy profile timezone pin cleared cleanly on PATCH /api/suite/settings (Auto reset works!)
    assert client.patch("/api/profile", json={"timezone": "Europe/London"}).status_code == 200
    assert (
        client.get("/api/bootstrap", headers={"X-Timezone": "America/New_York"}).json()["profile"]["effective_timezone"]
        == "Europe/London"
    )
    suite_auto = client.patch(
        "/api/suite/settings",
        json={"timezone_mode": "auto", "suite_ai_notes": "Keep tradeoffs concrete."},
    )
    assert suite_auto.status_code == 200
    boot_after = client.get("/api/bootstrap", headers={"X-Timezone": "America/New_York"}).json()
    assert boot_after["profile"]["effective_timezone"] == "America/New_York"
    assert boot_after["suite_prefs"]["timezone_mode"] == "auto"

    # Pinned suite timezone overrides X-Timezone header
    assert (
        client.patch(
            "/api/suite/settings",
            json={"timezone_mode": "pinned", "timezone": "America/Chicago"},
        ).status_code
        == 200
    )
    boot_pinned = client.get("/api/bootstrap", headers={"X-Timezone": "Asia/Tokyo"}).json()
    assert boot_pinned["profile"]["effective_timezone"] == "America/Chicago"

    # Advisor prompt inherits suite_ai_notes
    th = client.post("/api/advisor/threads", json={"title": "Suite notes"}).json()["thread"]
    assert client.post(f"/api/advisor/threads/{th['id']}/chat", json={"message": "Help decide"}).status_code == 200
    assert "Keep tradeoffs concrete." in runner.last_prompt

    # Usage endpoint returns JSON and admin CSV
    u_json = client.get("/api/usage")
    assert u_json.status_code == 200 and u_json.json()["supported"] is True
    u_csv = client.get("/api/usage?format=csv")
    assert u_csv.status_code == 200 and "month,email,total_tokens,cost_usd,calls" in u_csv.text
