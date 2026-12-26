from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient

from toolbox_core.auth import (
    AuthError,
    TokenSigner,
    healthz_response,
    install_origin_csrf_middleware,
    is_dev_bypass_allowed,
    verify_google_id_token,
)


def test_token_signer_roundtrip_tamper_and_cookie_headers() -> None:
    signer = TokenSigner(
        "super-secret-signing-key-0123456789abcdef",
        cookie_name="demo_session",
        salt="demo-salt-v1",
        max_age_seconds=3600,
    )
    tok = signer.sign_session("u_1", "alice@example.com", "admin")
    claims = signer.verify_session(tok)
    assert claims == {"uid": "u_1", "email": "alice@example.com", "role": "admin"}

    # Tampered token rejected.
    assert signer.verify_session(tok + "tamper") is None

    # Wrong salt rejected.
    other_salt = TokenSigner("super-secret-signing-key-0123456789abcdef", salt="other-salt")
    assert other_salt.verify_session(tok) is None

    # Expired token rejected.
    assert signer.verify_session(tok, max_age=-1) is None

    # Cookie header formatting.
    hdr = signer.build_cookie_header(tok, secure=True)
    assert hdr.startswith(f"demo_session={tok}; Max-Age=3600; Path=/; HttpOnly; SameSite=Lax; Secure")
    clear_hdr = signer.build_clear_cookie_header(secure=False)
    assert "demo_session=; Max-Age=0" in clear_hdr
    assert "Secure" not in clear_hdr


def test_token_signer_fastapi_cookie_flow() -> None:
    app = FastAPI()
    signer = TokenSigner("secret-key-for-fastapi-cookie-tests-1234", cookie_name="app_sess")

    @app.post("/login")
    def login(response: Response) -> dict[str, bool]:
        tok = signer.sign_session("u_42", "alice@example.com", "member")
        signer.set_session_cookie(response, tok, secure=False)
        return {"ok": True}

    @app.get("/me")
    def me(request: Request) -> dict[str, Any]:
        return {"session": signer.read_session_from_request(request)}

    @app.post("/logout")
    def logout(response: Response) -> dict[str, bool]:
        signer.clear_session_cookie(response, secure=False)
        return {"ok": True}

    client = TestClient(app)
    assert client.get("/me").json()["session"] is None
    assert client.post("/login").status_code == 200
    assert client.get("/me").json()["session"]["email"] == "alice@example.com"
    assert client.post("/logout").status_code == 200
    assert client.get("/me").json()["session"] is None


def test_verify_google_id_token(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(AuthError, match="not configured"):
        verify_google_id_token("cred", "")

    with pytest.raises(AuthError, match="Missing"):
        verify_google_id_token("", "client-123")

    monkeypatch.setattr(
        "toolbox_core.auth.id_token.verify_oauth2_token",
        lambda cred, req, cid: {
            "email": "Alice@Example.com",
            "email_verified": True,
            "name": "Alice",
            "picture": "https://img.example/a.png",
            "sub": "sub_123",
        },
    )
    info = verify_google_id_token("valid-jwt", "client-123")
    assert info == {
        "email": "alice@example.com",
        "name": "Alice",
        "picture": "https://img.example/a.png",
        "sub": "sub_123",
    }

    monkeypatch.setattr(
        "toolbox_core.auth.id_token.verify_oauth2_token",
        lambda cred, req, cid: {"email": "a@example.com", "email_verified": False},
    )
    with pytest.raises(AuthError, match="not verified"):
        verify_google_id_token("unverified-jwt", "client-123")

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise ValueError("bad signature")

    monkeypatch.setattr("toolbox_core.auth.id_token.verify_oauth2_token", _boom)
    with pytest.raises(AuthError, match="Invalid or expired"):
        verify_google_id_token("bad-jwt", "client-123")


def test_is_dev_bypass_allowed() -> None:
    assert is_dev_bypass_allowed("dev@example.com", False) is True
    assert is_dev_bypass_allowed("dev@example.com", True) is False
    assert is_dev_bypass_allowed("", False) is False
    assert is_dev_bypass_allowed("   ", False) is False
    assert is_dev_bypass_allowed(None, False) is False


def test_origin_csrf_middleware_and_healthz() -> None:
    app = FastAPI()
    install_origin_csrf_middleware(
        app,
        get_allowed_origins=lambda: ["https://spending.example.com"],
        exempt_prefixes=("/internal/", "/healthz"),
    )

    @app.get("/healthz")
    def healthz() -> Response:
        return healthz_response(app_key="spending", wake_origin="https://wake.example.com/")

    @app.post("/api/item")
    def create_item() -> dict[str, bool]:
        return {"created": True}

    @app.post("/internal/sync")
    def internal_sync() -> dict[str, bool]:
        return {"synced": True}

    client = TestClient(app)

    # /healthz returns ok + app key + wake CORS header + security headers.
    r_hz = client.get("/healthz")
    assert r_hz.status_code == 200
    assert r_hz.json() == {"ok": True, "app": "spending"}
    assert r_hz.headers["access-control-allow-origin"] == "https://wake.example.com"
    assert r_hz.headers["x-content-type-options"] == "nosniff"
    assert r_hz.headers["referrer-policy"] == "same-origin"

    # Same-host TestClient without Origin allowed.
    assert client.post("/api/item").status_code == 200

    # Allowed configured origin passes.
    assert (
        client.post("/api/item", headers={"Origin": "https://spending.example.com"}).status_code == 200
    )

    # Same-host origin passes.
    assert client.post("/api/item", headers={"Origin": "http://testserver"}).status_code == 200

    # Cross-origin Origin header blocked.
    assert client.post("/api/item", headers={"Origin": "https://evil.example"}).status_code == 403

    # Opaque null origin blocked.
    assert client.post("/api/item", headers={"Origin": "null"}).status_code == 403

    # Cross-origin Referer blocked when Origin absent.
    assert (
        client.post("/api/item", headers={"Referer": "https://evil.example/attack"}).status_code == 403
    )

    # Exempt prefix bypasses CSRF check.
    assert (
        client.post("/internal/sync", headers={"Origin": "https://evil.example"}).status_code == 200
    )

    # Minimal healthz without app_key or wake_origin.
    plain_resp = healthz_response()
    assert plain_resp.body == b'{"ok":true}'
    assert "access-control-allow-origin" not in plain_resp.headers
