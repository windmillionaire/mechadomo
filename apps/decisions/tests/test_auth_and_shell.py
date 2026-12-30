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

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"
    assert "sw-runtime.js" in sw.text
    assert "decisions" in sw.text

    # Verify every precached asset in /sw.js (including all split JS/CSS modules) serves HTTP 200
    cfg_match = re.search(r"self\.__TOOLBOX_SW__\s*=\s*(\{[\s\S]*?\});", sw.text)
    assert cfg_match is not None
    sw_cfg = json.loads(cfg_match.group(1))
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
    assert fields["mode"] == "deep"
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
