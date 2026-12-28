from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.config import Settings
from app.extractor import HELIUM_MODEL, normalize_extracted_receipt
from app.main import create_spending_app
from toolbox_core.testing import audit_close_button_glyphs


def _make_settings(tmp_path: Path, *, gemini_api_key: str = "") -> Settings:
    return Settings(
        root_dir=tmp_path,
        data_dir=tmp_path / "data",
        spending_origin="http://testserver",
        wake_origin="https://wake.example.com",
        google_oauth_client_id="",
        app_secret_key="test-secret-key-1234567890abcdef",
        admin_emails=frozenset({"alice@example.com"}),
        member_emails=frozenset({"bob@example.com"}),
        gemini_api_key=gemini_api_key,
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
        allowlist_file=None,
    )


def _login(client: TestClient, email: str) -> dict[str, Any]:
    r = client.post("/api/auth/dev-login", json={"email": email})
    assert r.status_code == 200
    return r.json()["user"]


class _FakeReceiptExtractor:
    def __init__(self, raw_payload: dict[str, Any]) -> None:
        self.raw_payload = raw_payload
        self.calls: list[dict[str, Any]] = []

    def extract(
        self,
        *,
        raw_bytes: bytes | None = None,
        mime_type: str = "",
        filename: str = "",
        text: str = "",
        categories: list[dict[str, Any]] | None = None,
        llc_label: str = "LLC",
        default_scope: str = "personal",
        today_iso: str = "",
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "size": len(raw_bytes) if raw_bytes is not None else 0,
                "mime_type": mime_type,
                "filename": filename,
                "text": text,
                "llc_label": llc_label,
                "default_scope": default_scope,
                "today_iso": today_iso,
            }
        )
        normalized = normalize_extracted_receipt(
            self.raw_payload,
            categories or [],
            default_scope=default_scope,
        )
        return {
            "extracted": normalized,
            "model": HELIUM_MODEL,
            "usage": {"input_tokens": 310, "output_tokens": 95, "thinking_tokens": 20},
        }


def test_pwa_manifest_and_service_worker_routes(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path))
    client = TestClient(app)

    r_sw = client.get("/sw.js")
    assert r_sw.status_code == 200
    assert "javascript" in r_sw.headers["content-type"]
    assert r_sw.headers["cache-control"] == "no-cache"
    assert r_sw.headers["service-worker-allowed"] == "/"
    sw_text = r_sw.text
    assert "spending-tracker-shell-v33" in sw_text
    assert "spending-tracker-data-v29" in sw_text
    assert "CLEAR_USER_CACHES" in sw_text
    assert "opaqueredirect" in sw_text
    assert "530" in sw_text
    for asset in (
        "/static/styles.css?v=33",
        "/static/markdown.js?v=33",
        "/static/charts.js?v=33",
        "/static/offline_queue.js?v=33",
        "/static/app.js?v=33",
    ):
        assert asset in sw_text

    r_manifest = client.get("/manifest.json")
    assert r_manifest.status_code == 200
    assert "application/manifest+json" in r_manifest.headers["content-type"]
    assert r_manifest.headers["cache-control"] == "no-cache"
    manifest = json.loads(r_manifest.text)
    assert manifest["name"] == "Spending Tracker"
    assert manifest["start_url"] == "/"
    assert manifest["scope"] == "/"
    assert manifest["icons"][0]["src"] == "/static/icon.svg"

    r_icon = client.get("/static/icon.svg")
    assert r_icon.status_code == 200
    assert "<svg" in r_icon.text

    r_queue = client.get("/static/offline_queue.js")
    assert r_queue.status_code == 200
    for fn in (
        "enqueueOfflineAction",
        "listOfflineActions",
        "removeOfflineActions",
        "clearOfflineActions",
        "checkServerAwake",
    ):
        assert fn in r_queue.text


def test_extract_receipt_auth_missing_key_and_validation(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path, gemini_api_key=""))
    client = TestClient(app)

    # Unauthenticated blocked
    r_unauth = client.post(
        "/api/transactions/extract-receipt",
        files={"file": ("receipt.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
    )
    assert r_unauth.status_code == 401

    _login(client, "alice@example.com")

    # Empty upload rejected cleanly
    r_empty = client.post(
        "/api/transactions/extract-receipt",
        files={"file": ("empty.png", b"", "image/png")},
    )
    assert r_empty.status_code == 400

    # Neither file nor text rejected cleanly
    r_neither = client.post("/api/transactions/extract-receipt", data={"text": "   "})
    assert r_neither.status_code == 400

    # Missing GEMINI_API_KEY returns graceful 503
    r_no_key = client.post(
        "/api/transactions/extract-receipt",
        files={"file": ("receipt.png", b"\x89PNG\r\n\x1a\nfake", "image/png")},
    )
    assert r_no_key.status_code == 503
    assert "GEMINI_API_KEY" in r_no_key.json()["detail"]

    # Unsupported file type rejected before outbound API call even when key is present
    app_with_key = create_spending_app(_make_settings(tmp_path / "k", gemini_api_key="dummy-key"))
    client_with_key = TestClient(app_with_key)
    _login(client_with_key, "alice@example.com")
    r_bad_mime = client_with_key.post(
        "/api/transactions/extract-receipt",
        files={"file": ("notes.txt", b"hello world", "text/plain")},
    )
    assert r_bad_mime.status_code == 400
    assert "Unsupported file type" in r_bad_mime.json()["detail"]


def test_extract_receipt_with_mocked_extractor_and_normalizer(tmp_path: Path) -> None:
    fake = _FakeReceiptExtractor(
        {
            "tx_date": "2026-04-18",
            "merchant_name": "Ace Plumbing Co",
            "amount_usd": "$184.50",
            "flow_kind": "expense",
            "entity_scope": "personal",
            "category_slug": "home",
            "is_one_off": True,
            "memo": "Sink valve replacement + cash tip",
        }
    )
    app = create_spending_app(_make_settings(tmp_path), extractor=fake)
    client = TestClient(app)
    user = _login(client, "alice@example.com")

    cats = client.get("/api/categories").json()["categories"]
    home_cat = next(c for c in cats if c["slug"] == "home")

    r = client.post(
        "/api/transactions/extract-receipt",
        data={"scope": "personal"},
        files={"file": ("plumber_receipt.jpg", b"\xff\xd8\xff\xe0fakejpeg", "image/jpeg")},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["model"] == HELIUM_MODEL
    ext = body["extracted"]
    assert ext["tx_date"] == "2026-04-18"
    assert ext["merchant_name"] == "Ace Plumbing Co"
    assert ext["amount_usd"] == 184.50
    assert ext["flow_kind"] == "expense"
    assert ext["entity_scope"] == "personal"
    assert ext["category_id"] == home_cat["id"]
    assert ext["category_slug"] == "home"
    assert ext["is_one_off"] is True
    assert "Sink valve" in ext["memo"]

    assert len(fake.calls) == 1
    assert fake.calls[0]["filename"] == "plumber_receipt.jpg"
    assert app.state.db.monthly_token_usage(user["id"]) == 405

    # Unit check normalizer edge cases
    norm_edge = normalize_extracted_receipt(
        {
            "tx_date": "not-a-date",
            "merchant_name": "  Cloud SaaS  ",
            "amount_usd": "-49.99",
            "flow_kind": "unknown_flow",
            "entity_scope": "personal",
            "category_slug": "llc_software",
            "is_one_off": False,
            "memo": "Annual license",
        },
        categories=cats,
        default_scope="personal",
    )
    assert norm_edge["tx_date"] == ""
    assert norm_edge["merchant_name"] == "Cloud SaaS"
    assert norm_edge["amount_usd"] == 49.99
    assert norm_edge["flow_kind"] == "expense"
    # Matched an LLC category -> scope aligns cleanly to llc
    assert norm_edge["category_slug"] == "llc_software"
    assert norm_edge["entity_scope"] == "llc"


def test_extract_receipt_text_only_and_multimodal_via_toolbox_core(tmp_path: Path) -> None:
    app = create_spending_app(_make_settings(tmp_path, gemini_api_key="test-gemini-key"))
    client = TestClient(app)
    _login(client, "alice@example.com")

    def _mock_gemini_resp(payload: dict[str, Any]) -> MagicMock:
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

    captured_payloads: list[dict[str, Any]] = []

    def _fake_post(url: str, *, headers: dict[str, str], json: dict[str, Any], timeout: float) -> MagicMock:
        assert headers["x-goog-api-key"] == "test-gemini-key"
        assert "gemini-helium:generateContent" in url
        captured_payloads.append(json)
        if len(captured_payloads) == 1:
            return _mock_gemini_resp(
                {
                    "tx_date": "2026-04-19",
                    "merchant_name": "Anthropic",
                    "amount_usd": 120.0,
                    "flow_kind": "expense",
                    "entity_scope": "llc",
                    "category_slug": "llc_software",
                    "is_one_off": False,
                    "memo": "API credits email receipt",
                }
            )
        return _mock_gemini_resp(
            {
                "tx_date": "2026-04-20",
                "merchant_name": "Green Valley Nursery",
                "amount_usd": 84.25,
                "flow_kind": "expense",
                "entity_scope": "personal",
                "category_slug": "home",
                "is_one_off": True,
                "memo": "Soil and planters + cash note",
            }
        )

    with patch("toolbox_core.gemini_extract.requests.post", side_effect=_fake_post):
        # 1. Text-only extraction (pasted email/SMS receipt)
        r_text = client.post(
            "/api/transactions/extract-receipt",
            data={"text": "Receipt from Anthropic: $120.00 paid 2026-04-19 for API credits (LLC)", "scope": "llc"},
        )
        assert r_text.status_code == 200
        ext1 = r_text.json()["extracted"]
        assert ext1["merchant_name"] == "Anthropic"
        assert ext1["amount_usd"] == 120.0
        assert ext1["entity_scope"] == "llc"
        assert ext1["category_slug"] == "llc_software"

        # 2. Combined text + image extraction
        r_both = client.post(
            "/api/transactions/extract-receipt",
            data={"text": "Paid cash for backyard planters", "scope": "personal"},
            files={"file": ("nursery.png", b"\x89PNG\r\n\x1a\nfakebytes", "image/png")},
        )
        assert r_both.status_code == 200
        ext2 = r_both.json()["extracted"]
        assert ext2["merchant_name"] == "Green Valley Nursery"
        assert ext2["amount_usd"] == 84.25
        assert ext2["is_one_off"] is True

    assert len(captured_payloads) == 2
    parts_text_only = captured_payloads[0]["contents"][0]["parts"]
    assert all("inline_data" not in p for p in parts_text_only)
    assert any("Anthropic" in p.get("text", "") for p in parts_text_only)

    parts_both = captured_payloads[1]["contents"][0]["parts"]
    assert any("inline_data" in p and p["inline_data"]["mime_type"] == "image/png" for p in parts_both)
    assert any("backyard planters" in p.get("text", "") for p in parts_both)


def test_stage3_frontend_contracts_and_v24_assets() -> None:
    static_dir = Path(__file__).resolve().parents[1] / "app" / "static"
    html = (static_dir / "index.html").read_text(encoding="utf-8")
    js = (static_dir / "app.js").read_text(encoding="utf-8")
    charts = (static_dir / "charts.js").read_text(encoding="utf-8")
    css = (static_dir / "styles.css").read_text(encoding="utf-8")
    sw = (static_dir / "sw.js").read_text(encoding="utf-8")

    # Cache-bust bumped cleanly to ?v=33 with zero stale ?v=19..32
    for stale in (
        "?v=19", "?v=20", "?v=21", "?v=22", "?v=23", "?v=24", "?v=25",
        "?v=26", "?v=27", "?v=28", "?v=29", "?v=30", "?v=31", "?v=32",
    ):
        assert stale not in html
        assert stale not in js
        assert stale not in sw
    assert "/static/styles.css?v=33" in html
    assert "/static/app.js?v=33" in html
    assert 'rel="manifest" href="/manifest.json"' in html
    assert 'id="tx-nl-input"' in html
    assert 'id="tx-receipt-dropzone"' in html
    assert 'id="tx-mode-toggle"' in html
    assert 'id="tx-autofill-file-chip"' in html
    assert 'id="tx-autofill-banner"' in html
    assert 'id="tx-autofill-run-btn"' in html
    assert audit_close_button_glyphs(static_dir) == []
    assert 'id="offline-queue-banner"' in html
    assert 'id="scope-filter-bar"' in html
    assert 'id="shortcuts-dialog"' in html
    assert 'id="suite-shortcuts-btn"' in html
    assert 'id="suite-account-section"' in html
    assert 'class="btn-icon advisor-toggle-btn"' in html
    assert 'class="robot-icon"' in html
    assert 'id="overview-ask-advisor-btn"' not in html
    assert 'id="tx-ask-advisor-btn"' not in html
    assert 'id="topbar-spend-pill"' not in html
    assert 'id="portfolio-pill"' not in html
    assert 'id="shortcuts-popover"' not in html
    assert 'id="user-pill"' not in html
    assert 'id="logout-btn"' not in html

    # Editorial Badge & Pill Contract (§1): crisp 6px badges, restrained semantic tints, 999px counters only
    assert "padding: 0.36rem 0.6rem" not in css
    assert "padding: 0.2rem 0.5rem;" in css
    assert "border-radius: 6px;" in css
    assert "min-height: auto;" in css
    assert "padding-block: 0.28rem;" in css
    assert "padding-block: 0.22rem;" in css
    assert "text-box: trim-both cap alphabetic;" in css
    assert ".pill > span:not(.badge-dot):not(.swatch)" in css
    assert ".tx-total-chip > span" in css
    for tok in ("--accent", "--ok", "--warm", "--danger", "--llc"):
        assert f"color-mix(in srgb, var({tok}) 12%, var(--surface))" in css
        assert f"color-mix(in srgb, var({tok}) 32%, var(--border))" in css
    # Only scrollbar thumb and Type C .tab-badge use 999px
    assert css.count("border-radius: 999px") == 2

    # S1-S7 key DOM hooks
    for dom_id in (
        'id="top-merchants-list"',
        'id="recurring-charges-list"',
        'id="tx-totals-strip"',
        'id="tx-bulk-total"',
        'id="csv-routing-panel"',
        'id="triage-duplicates-list"',
        'id="triage-dup-scan-note"',
        'id="portfolio-runway-strip"',
        'id="inspect-merchant-stats"',
        'id="inspect-rows-rule-btn"',
    ):
        assert dom_id in html

    # Settings Categories grid + Accounts / Rules non-wrapping action rows
    assert "repeat(auto-fill, minmax(min(340px, 100%), 1fr))" in css
    assert ".cat-chip-actions" in css
    assert '"cat-chip-actions"' in js
    assert ".list-item-actions" in css
    assert '"list-item-actions"' in js

    # Interactive donut chart tooltip & keyboard/click accessibility contract
    assert "donut-slice" in charts
    assert "donut-legend-btn" in charts
    assert 'role", "tooltip"' in charts
    assert '"aria-describedby": tooltipId' in charts
    assert 'popover' in charts

    # Autofill pulse & print suppression
    assert ".autofilled-flash" in css
    assert "@keyframes autofill-pulse" in css

    # No native confirm/alert/prompt calls in static JS
    for fname in ("app.js", "charts.js", "markdown.js", "offline_queue.js", "sw.js"):
        src = (static_dir / fname).read_text(encoding="utf-8")
        assert not re.search(r"\b(?:window\.)?(?:confirm|alert|prompt)\s*\(", src), f"Native dialog call in {fname}"
