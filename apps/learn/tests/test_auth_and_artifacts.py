"""Auth boundary, isolated artifact preview server, and static UI parity tests."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from conftest import STATIC_DIR, make_settings, read_all_static_js
from fastapi.testclient import TestClient

from app.artifact_auth import LearnTokenSigner
from app.artifact_server import create_artifact_app
from app.main import create_learn_app


def test_auth_boundary_and_healthz(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    app = create_learn_app(settings)
    client = TestClient(app, base_url="http://127.0.0.1:8190")

    assert client.get("/healthz").json() == {"ok": True, "app": "learn"}

    for ep in ("/api/bootstrap", "/api/me", "/api/auth/me"):
        anon = client.get(ep)
        assert anon.status_code == 401
        assert "suite" not in anon.text

    pub = client.get("/api/public-config").json()
    assert pub["dev_bypass_enabled"] is True
    assert "suite" not in pub and "user" not in pub

    assert client.get("/api/domains").status_code == 401

    login = client.post("/api/auth/dev")
    assert login.status_code == 200
    me_authed = client.get("/api/auth/me").json()
    assert me_authed["authenticated"] is True
    assert me_authed["user"]["email"] == "admin@example.com"
    assert "suite" in me_authed

    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/auth/me").status_code == 401


def test_dev_bypass_blocked_on_proxied_requests_and_logout_cookie_flags(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    app = create_learn_app(settings)
    client = TestClient(app, base_url="http://127.0.0.1:8190")

    direct_pub = client.get("/api/public-config").json()
    assert direct_pub["dev_bypass_enabled"] is True
    assert direct_pub["dev_bypass_active"] is True

    for proxy_headers in (
        {"CF-Connecting-IP": "203.0.113.10"},
        {"X-Forwarded-For": "203.0.113.10"},
    ):
        pub = client.get("/api/public-config", headers=proxy_headers).json()
        assert pub["dev_bypass_enabled"] is False
        assert pub["dev_bypass_active"] is False

        for endpoint in ("/api/auth/dev", "/api/auth/dev-login"):
            resp = client.post(
                endpoint,
                headers={"Origin": "http://127.0.0.1:8190", **proxy_headers},
            )
            assert resp.status_code == 403
            assert "disabled" in resp.json()["detail"].lower()
            assert "set-cookie" not in resp.headers

    # Logout emits HttpOnly and SameSite=lax (without Secure on HTTP)
    assert client.post("/api/auth/dev").status_code == 200
    logout_http = client.post("/api/auth/logout", headers={"Origin": "http://127.0.0.1:8190"})
    assert logout_http.status_code == 200
    cookie_http = (logout_http.headers.get("set-cookie") or "").lower()
    assert "learn_session=" in cookie_http
    assert "httponly" in cookie_http
    assert "samesite=lax" in cookie_http
    assert "secure" not in cookie_http

    # On HTTPS (secure_cookies=True), logout also emits Secure
    https_cfg = make_settings(tmp_path / "https", origin="https://learn.example.com")
    assert https_cfg.secure_cookies is True
    https_client = TestClient(create_learn_app(https_cfg), base_url="https://learn.example.com")
    logout_https = https_client.post(
        "/api/auth/logout",
        headers={"Origin": "https://learn.example.com"},
    )
    assert logout_https.status_code == 200
    cookie_https = (logout_https.headers.get("set-cookie") or "").lower()
    assert "learn_session=" in cookie_https
    assert "httponly" in cookie_https
    assert "samesite=lax" in cookie_https
    assert "secure" in cookie_https


def test_isolated_artifact_server_path_prefix_and_security(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    signer = LearnTokenSigner(settings.app_secret_key)
    lesson_dir = settings.lesson_dir("usr_1", "lsn_1")
    art_dir = lesson_dir / "artifacts" / "mannerism-explorer"
    art_dir.mkdir(parents=True, exist_ok=True)
    (art_dir / "index.html").write_text("<html><body><h1>Mannerism</h1></body></html>", encoding="utf-8")
    (lesson_dir / "secret.txt").write_text("do not serve", encoding="utf-8")

    token = signer.sign_artifact_scope("usr_1", "lsn_1")
    art_client = TestClient(create_artifact_app(settings))

    assert art_client.get("/healthz").json() == {"ok": True}

    # Serves on shared /learn/p/{token}/... path prefix
    ok = art_client.get(f"/learn/p/{token}/artifacts/mannerism-explorer/index.html")
    assert ok.status_code == 200
    assert "Mannerism" in ok.text
    assert "learn:print" in ok.text
    assert "e.source===window.parent" in ok.text
    assert ok.headers["x-content-type-options"] == "nosniff"
    assert ok.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors http://127.0.0.1:8190" in ok.headers["content-security-policy"]

    # Rejects bad token and non-artifact files
    assert art_client.get("/learn/p/bad-token/artifacts/mannerism-explorer/index.html").status_code == 403
    assert art_client.get(f"/learn/p/{token}/secret.txt").status_code == 403
    assert art_client.get(f"/learn/p/{token}/artifacts/../../secret.txt").status_code in {400, 403, 404}


def test_learn_artifact_symlink_escape_and_https_csp(tmp_path: Path) -> None:
    https_settings = replace(make_settings(tmp_path), origin="https://learn.example.com")
    signer = LearnTokenSigner(https_settings.app_secret_key)
    lesson_dir = https_settings.lesson_dir("usr_1", "lsn_1")

    outside = tmp_path / "host-secret.txt"
    outside.write_text("SECRET_OUTSIDE", encoding="utf-8")

    # Directory whose index.html symlinks outside the lesson workspace
    escape_dir = lesson_dir / "artifacts" / "escape-visual"
    escape_dir.mkdir(parents=True, exist_ok=True)
    (escape_dir / "index.html").symlink_to(outside)

    # Normal artifact verifies hardened HTTPS CSP (no localhost frame-ancestors)
    ok_dir = lesson_dir / "artifacts" / "good-visual"
    ok_dir.mkdir(parents=True, exist_ok=True)
    (ok_dir / "index.html").write_text("<html><body><h1>Safe</h1></body></html>", encoding="utf-8")

    tok = signer.sign_artifact_scope("usr_1", "lsn_1")
    art_client = TestClient(create_artifact_app(https_settings))

    assert art_client.get(f"/learn/p/{tok}/artifacts/escape-visual").status_code == 403
    assert art_client.get(f"/learn/p/{tok}/artifacts/escape-visual/index.html").status_code == 403

    ok = art_client.get(f"/learn/p/{tok}/artifacts/good-visual")
    assert ok.status_code == 200
    csp = ok.headers["content-security-policy"]
    assert "form-action 'none'" in csp
    assert "base-uri 'self'" in csp
    assert "frame-ancestors https://learn.example.com;" in csp
    assert "127.0.0.1:8190" not in csp
    assert "localhost:8190" not in csp


def test_css_hidden_rule_and_cache_bust_parity() -> None:
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    js = read_all_static_js(STATIC_DIR)
    advisor_js = (STATIC_DIR / "js" / "advisor.js").read_text(encoding="utf-8")

    # Shared UI chassis & zero manual ?v=N cache busting
    assert "@layer app" in css
    assert "<!-- TOOLBOX_UI_HEAD -->" in html
    assert "?v=" not in html and "?v=" not in js
    assert 'from "toolbox-ui"' in js
    assert "createAdvisorController" in advisor_js
    assert not (STATIC_DIR / "sw.js").exists()
    assert not (STATIC_DIR / "markdown.js").exists()
    assert not (STATIC_DIR / "offline_queue.js").exists()

    assert 'viewBox="0 0 12 12"' not in html and "M2.5 2.5l7 7" not in js
    assert 'id="card-mode-toggle"' in html and 'id="card-autofill-pane"' in html
    assert 'id="card-autofill-dropzone"' in html and 'id="card-autofill-submit"' in html
    assert "tb-segmented" in html and "attachAutofillPane" in js
    assert "makeUiIcon(" in js and "runCardAutofill" in js
    assert "katex.min.css" in html and "katex.min.js" in html
    assert 'id="share-dialog"' in html and 'id="topbar-new-btn"' in html and 'id="shortcuts-dialog"' in html
    assert 'id="scroll-jump-controls"' in html and 'id="scroll-top-btn"' in html and 'id="scroll-bottom-btn"' in html
    assert "closeOpenQuizIfAny" in js and "scroll-jump-controls" in css
    assert "recs-group-head" in js and "recs-group-head" in css
    assert "recs-details" in js and "recs-details" in css
    assert "toggleOrLoadLessonRecs" in js
    assert 'id="illustration-dialog"' in html and 'id="illustration-style-chips"' in html
    assert 'id="illustration-section-select"' in html and 'id="illustration-prompt-input"' in html
    assert 'id="illustration-replace-check"' in html and 'id="lightbox-delete-btn"' in html and 'id="lightbox-replace-btn"' in html
    assert "openIllustrationDialog" in js and "remove_illustration" in js and "generate_illustration" in js
    assert "renderMathNode" in js and "renderInlineMarkdown" in js
    assert 'id="shelf-add-form"' in html and "safeThumbnailUrl" in js
    assert 'id="share-sent-disclosure"' in html and "loadLessonSentShares" in js
    assert "share-sent-chevron" not in html and "share-sent-chevron" not in css
    assert 'id="artifact-print-btn"' in html and 'id="lesson-print-btn"' in html
    assert "partitionLessonMedia" in js and "triggerArtifactPrint" in js

    # Ensure UI stays plain/anodyne with zero model names, gimmicky phrasing, or misaligned Unicode arrows
    combined_ui = (html + "\n" + js).lower()
    for banned in ("falling into", "snack-sized", "rabbit hole", "rabbit-hole", "helium", "neon"):
        assert banned not in combined_ui, f"Unexpected UI copy {banned!r} found in static HTML/JS"
    for glyph in ("✓", "→", "←", "↳", "↗"):
        assert glyph not in js and glyph not in html, f"Found unaligned Unicode glyph {glyph!r} in static UI"


def test_openapi_lockdown_and_capped_upload_413(tmp_path: Path, monkeypatch) -> None:
    settings = make_settings(tmp_path)
    app = create_learn_app(settings)
    client = TestClient(app, base_url="http://127.0.0.1:8190")

    assert app.openapi_url is None and app.docs_url is None and app.redoc_url is None
    for doc_path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(doc_path).status_code == 404

    art_app = create_artifact_app(settings)
    art_client = TestClient(art_app)
    assert art_app.openapi_url is None and art_app.docs_url is None and art_app.redoc_url is None
    for doc_path in ("/openapi.json", "/docs", "/redoc"):
        assert art_client.get(doc_path).status_code == 404

    assert client.post("/api/auth/dev-login").status_code == 200
    monkeypatch.setattr("app.routes.deps.DEFAULT_MAX_MEDIA_BYTES", 1024)
    resp_413 = client.post(
        "/api/cards/draft",
        files={"file": ("huge.png", b"x" * 2048, "image/png")},
    )
    assert resp_413.status_code == 413
