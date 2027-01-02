"""Unit and integration tests for ``toolbox_core.csp``."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient

from toolbox_core import (
    CSPPolicy,
    build_csp_header,
    expand_loopback_origin_twin,
    extract_importmap_sha256,
    extract_inline_module_script_sha256s,
    install_origin_csrf_middleware,
    parse_origin,
    register_shell_routes,
    strip_sentry_script_tag,
    with_sentry_csp,
)
from toolbox_core.config import BaseToolboxSettings


def _make_settings(tmp_path: Path) -> BaseToolboxSettings:
    return BaseToolboxSettings(
        app_key="demo",
        app_name="Demo App",
        tagline="Demo tagline",
        origin="http://127.0.0.1:8255",
        port=8255,
        app_secret_key="k" * 40,
        google_oauth_client_id="client-id",
        admin_emails=frozenset({"admin@example.com"}),
        member_emails=frozenset(),
        allowlist_file=None,
        wake_origin="",
        base_domain="",
        dev_bypass_email="",
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "demo.db",
        activity_file=tmp_path / "data" / ".last-active",
    )


def test_parse_origin_normalizes_and_strips_sentry_userinfo() -> None:
    assert parse_origin("https://abc123key@sentry.example.com/67890") == "https://sentry.example.com"
    assert parse_origin("HTTPS://Example.COM:443/path?q=1") == "https://example.com"
    assert parse_origin("http://127.0.0.1:80/foo") == "http://127.0.0.1"
    assert parse_origin("http://127.0.0.1:8081/artifacts") == "http://127.0.0.1:8081"
    assert parse_origin("http://[::1]:8081/x") == "http://[::1]:8081"
    assert parse_origin("") == ""
    assert parse_origin("javascript:alert(1)") == ""
    assert parse_origin("ftp://files.example.com") == ""
    assert parse_origin("https://bad-port:notaport/x") == ""


def test_expand_loopback_origin_twin() -> None:
    assert expand_loopback_origin_twin("http://127.0.0.1:8081") == (
        "http://127.0.0.1:8081",
        "http://localhost:8081",
    )
    assert expand_loopback_origin_twin("http://localhost:8191") == (
        "http://localhost:8191",
        "http://127.0.0.1:8191",
    )
    assert expand_loopback_origin_twin("https://study-artifacts.example.com") == (
        "https://study-artifacts.example.com",
    )
    assert expand_loopback_origin_twin("http://10.0.0.5:8081") == ("http://10.0.0.5:8081",)
    assert expand_loopback_origin_twin("") == ()


def test_extract_importmap_and_inline_module_hashes() -> None:
    body = '{"imports":{"toolbox-ui":"/_toolbox/ui/v/abc/ui.js"}}'
    mod_body = 'import { showToast } from "/_toolbox/ui/v/abc/ui.js"; showToast("hi");'
    html = (
        f'<script type="importmap">{body}</script>'
        f'<script type="module" src="/static/v/1/app.js"></script>'
        f'<script type="module">{mod_body}</script>'
    )
    expected_im = "'sha256-" + base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode("ascii") + "'"
    expected_mod = "'sha256-" + base64.b64encode(hashlib.sha256(mod_body.encode("utf-8")).digest()).decode("ascii") + "'"

    assert extract_importmap_sha256(html) == expected_im
    assert extract_importmap_sha256("<html></html>") is None
    assert extract_inline_module_script_sha256s(html) == (expected_mod,)


def test_build_csp_header_baseline_extras_and_report_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TOOLBOX_CSP_REPORT_ONLY", raising=False)
    importmap_body = '{"imports":{"toolbox-ui":"/_toolbox/ui/v/123/ui.js"}}'
    html = f'<head><script type="importmap">{importmap_body}</script></head>'

    name, value = build_csp_header(html_doc=html)
    assert name == "Content-Security-Policy"
    im_hash = extract_importmap_sha256(html)
    assert im_hash is not None
    assert f"script-src 'self' {im_hash} https://accounts.google.com/gsi/client https://accounts.google.com/gsi/;" in value
    assert "style-src 'self' 'unsafe-inline' https://accounts.google.com/gsi/style;" in value
    assert "font-src 'self' data:;" in value
    assert "img-src 'self' data: blob: https://*.googleusercontent.com;" in value
    assert "frame-src https://accounts.google.com/gsi/;" in value
    assert "connect-src 'self' https://accounts.google.com/gsi/;" in value
    assert "media-src 'self' blob:;" in value
    assert "worker-src 'self';" in value
    assert "object-src 'none';" in value
    assert "base-uri 'self';" in value
    assert "form-action 'self';" in value
    assert value.endswith("frame-ancestors 'none'")
    # script-src must NEVER allow unsafe-inline or unsafe-eval
    script_directive = next(d for d in value.split("; ") if d.startswith("script-src "))
    assert "'unsafe-inline'" not in script_directive
    assert "'unsafe-eval'" not in script_directive

    # Picks Decision #2: https: yields clean img-src 'self' data: blob: https:
    _, picks_val = build_csp_header(CSPPolicy(img_src=("https:",)))
    assert "img-src 'self' data: blob: https:;" in picks_val

    # Header-injection chars in policy tokens are discarded safely
    _, clean_val = build_csp_header(CSPPolicy(script_src=("https://good.example", "https://evil.example; script-src *")))
    assert "https://good.example" in clean_val
    assert "evil.example" not in clean_val

    # Report-only via policy flag or TOOLBOX_CSP_REPORT_ONLY=1
    ro_name, _ = build_csp_header(CSPPolicy(report_only=True))
    assert ro_name == "Content-Security-Policy-Report-Only"

    monkeypatch.setenv("TOOLBOX_CSP_REPORT_ONLY", "1")
    env_ro_name, _ = build_csp_header()
    assert env_ro_name == "Content-Security-Policy-Report-Only"


def test_sentry_csp_and_script_tag_stripping() -> None:
    base = CSPPolicy(script_src=("https://cdn.jsdelivr.net",))
    no_sentry = with_sentry_csp(base, "")
    assert no_sentry == base

    with_sentry = with_sentry_csp(base, "https://secretpub@sentry.example.com/999")
    _, header = build_csp_header(with_sentry)
    assert "https://browser.sentry-cdn.com" in header
    assert "https://sentry.example.com" in header
    assert "connect-src 'self' https://accounts.google.com/gsi/ https://sentry.example.com https://browser.sentry-cdn.com;" in header
    assert "secretpub" not in header
    assert "worker-src 'self' blob:;" in header

    html = (
        '<head>\n'
        '  <script defer src="https://cdn.jsdelivr.net/npm/katex@0.19.1/dist/katex.min.js"></script>\n'
        '  <script\n'
        '    defer\n'
        '    src="https://browser.sentry-cdn.com/11.29.0/bundle.tracing.replay.min.js"\n'
        '    integrity="sha384-abc"\n'
        '    crossorigin="anonymous"\n'
        '    referrerpolicy="no-referrer"\n'
        '  ></script>\n'
        '  <script src="https://accounts.google.com/gsi/client" async defer></script>\n'
        '</head>'
    )
    stripped = strip_sentry_script_tag(html)
    assert "browser.sentry-cdn.com" not in stripped
    assert "katex.min.js" in stripped
    assert "accounts.google.com/gsi/client" in stripped


def test_middleware_fallback_csp_preserves_route_specific_csp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TOOLBOX_CSP_REPORT_ONLY", raising=False)
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text(
        '<!doctype html><html><head><!-- TOOLBOX_UI_HEAD --></head>'
        '<body><script type="module" src="/static/app.js"></script></body></html>',
        encoding="utf-8",
    )
    (static / "styles.css").write_text("body {}\n", encoding="utf-8")
    (static / "app.js").write_text('import { showToast } from "toolbox-ui"; void showToast;\n', encoding="utf-8")
    (static / "manifest.json").write_text(json.dumps({"name": "Demo"}), encoding="utf-8")

    cfg = _make_settings(tmp_path)
    app = FastAPI()
    install_origin_csrf_middleware(app, get_allowed_origins=(cfg.origin,))
    register_shell_routes(
        app,
        settings=cfg,
        static_dir=static,
        csp_policy=CSPPolicy(script_src=("https://cdn.jsdelivr.net",)),
    )

    @app.get("/strict-attachment")
    def strict_attachment() -> PlainTextResponse:
        return PlainTextResponse(
            "safe",
            headers={"Content-Security-Policy": "default-src 'none'; sandbox"},
        )

    client = TestClient(app)

    # "/" gets enforcing CSP with exact SHA-256 of its inline importmap
    idx = client.get("/")
    assert idx.status_code == 200
    csp_idx = idx.headers["Content-Security-Policy"]
    expected_hash = extract_importmap_sha256(idx.text)
    assert expected_hash is not None
    assert expected_hash in csp_idx
    assert "https://cdn.jsdelivr.net" in csp_idx

    # Fallback routes inherit app.state.csp_policy via install_origin_csrf_middleware
    hz = client.get("/healthz")
    assert hz.status_code == 200
    assert "https://cdn.jsdelivr.net" in hz.headers["Content-Security-Policy"]

    # Route-specific stricter CSP is NOT overwritten by middleware fallback
    att = client.get("/strict-attachment")
    assert att.headers["Content-Security-Policy"] == "default-src 'none'; sandbox"
