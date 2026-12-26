"""Shared session signing, Google OAuth token verification, CSRF middleware, and /healthz."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

DEFAULT_SESSION_MAX_AGE = 14 * 86400
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


class AuthError(Exception):
    """Raised when Google Sign-In or session authentication fails."""


class TokenSigner:
    """Signed session cookie serializer and HTTP cookie helper."""

    def __init__(
        self,
        secret_key: str,
        *,
        cookie_name: str = "toolbox_session",
        salt: str = "toolbox-session-v1",
        max_age_seconds: int = DEFAULT_SESSION_MAX_AGE,
    ) -> None:
        self.cookie_name = cookie_name
        self.salt = salt
        self.max_age_seconds = int(max_age_seconds)
        self._serializer = URLSafeTimedSerializer(secret_key, salt=salt)

    def sign(self, payload: Any) -> str:
        return self._serializer.dumps(payload)

    def verify(self, token: str | None, *, max_age: int | None = None) -> Any | None:
        if not token:
            return None
        try:
            age = self.max_age_seconds if max_age is None else max_age
            return self._serializer.loads(token, max_age=age)
        except (BadSignature, SignatureExpired):
            return None

    def sign_session(self, user_id: str, email: str, role: str, **extra: Any) -> str:
        payload: dict[str, Any] = {"uid": user_id, "email": email, "role": role}
        payload.update(extra)
        return self.sign(payload)

    def verify_session(self, token: str | None, *, max_age: int | None = None) -> dict[str, Any] | None:
        data = self.verify(token, max_age=max_age)
        if isinstance(data, dict) and data.get("uid") and data.get("email"):
            return data
        return None

    def read_session_from_request(self, request: Request) -> dict[str, Any] | None:
        return self.verify_session(request.cookies.get(self.cookie_name))

    def set_session_cookie(
        self,
        response: Response,
        token: str,
        *,
        secure: bool,
        samesite: Literal["lax", "strict", "none"] = "lax",
        path: str = "/",
        httponly: bool = True,
    ) -> None:
        response.set_cookie(
            key=self.cookie_name,
            value=token,
            max_age=self.max_age_seconds,
            httponly=httponly,
            secure=secure,
            samesite=samesite,
            path=path,
        )

    def clear_session_cookie(
        self,
        response: Response,
        *,
        secure: bool = False,
        samesite: Literal["lax", "strict", "none"] = "lax",
        path: str = "/",
    ) -> None:
        response.delete_cookie(
            key=self.cookie_name,
            path=path,
            httponly=True,
            secure=secure,
            samesite=samesite,
        )

    def build_cookie_header(
        self,
        token: str,
        *,
        secure: bool,
        samesite: str = "Lax",
        path: str = "/",
        httponly: bool = True,
        max_age: int | None = None,
    ) -> str:
        age = self.max_age_seconds if max_age is None else max_age
        parts = [f"{self.cookie_name}={token}", f"Max-Age={int(age)}", f"Path={path}"]
        if httponly:
            parts.append("HttpOnly")
        if samesite:
            parts.append(f"SameSite={samesite}")
        if secure:
            parts.append("Secure")
        return "; ".join(parts)

    def build_clear_cookie_header(
        self,
        *,
        secure: bool = False,
        samesite: str = "Lax",
        path: str = "/",
    ) -> str:
        return self.build_cookie_header(
            "",
            secure=secure,
            samesite=samesite,
            path=path,
            httponly=True,
            max_age=0,
        )


def verify_google_id_token(credential: str, client_id: str) -> dict[str, str]:
    """Verify a Google Identity Services ID token and return normalized identity fields."""
    clean_client = (client_id or "").strip()
    if not clean_client:
        raise AuthError("Google Sign-In is not configured on this server yet.")
    clean_cred = (credential or "").strip()
    if not clean_cred:
        raise AuthError("Missing Google Sign-In credential.")

    try:
        info = id_token.verify_oauth2_token(
            clean_cred,
            google_requests.Request(),
            clean_client,
        )
    except Exception as exc:
        raise AuthError("Invalid or expired Google Sign-In token.") from exc

    if not isinstance(info, dict) or info.get("email_verified") is not True:
        raise AuthError("Google account email is not verified.")

    email = str(info.get("email") or "").strip().lower()
    if not email:
        raise AuthError("Google account did not return an email address.")

    return {
        "email": email,
        "name": str(info.get("name") or email.split("@")[0]).strip(),
        "picture": str(info.get("picture") or "").strip(),
        "sub": str(info.get("sub") or "").strip(),
    }


def is_dev_bypass_allowed(dev_bypass_email: str | None, secure_cookies: bool) -> bool:
    """Dev-bypass login is permitted ONLY when an email is set and HTTPS cookies are off."""
    return bool((dev_bypass_email or "").strip()) and not bool(secure_cookies)


def _normalize_origin_pair(raw: str) -> tuple[str, str] | None:
    clean = (raw or "").strip()
    if not clean or clean.lower() == "null":
        return None
    parsed = urlsplit(clean)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    return parsed.scheme.lower(), parsed.netloc.lower()


def install_origin_csrf_middleware(
    app: FastAPI,
    *,
    get_allowed_origins: Callable[[], Iterable[str]] | Iterable[str],
    exempt_prefixes: tuple[str, ...] = ("/internal/", "/healthz"),
    security_headers: bool = True,
    referrer_policy: str = "same-origin",
) -> None:
    """Install HTTP middleware blocking cross-origin mutating requests via Origin/Referer."""

    def _resolve_allowed() -> set[tuple[str, str]]:
        raw_origins = get_allowed_origins() if callable(get_allowed_origins) else get_allowed_origins
        pairs: set[tuple[str, str]] = set()
        for item in raw_origins or ():
            pair = _normalize_origin_pair(str(item))
            if pair is not None:
                pairs.add(pair)
        return pairs

    @app.middleware("http")
    async def origin_csrf_and_security_headers(request: Request, call_next: Any) -> Response:
        path = request.url.path
        is_exempt = any(path.startswith(prefix) for prefix in exempt_prefixes)
        if request.method in _MUTATING_METHODS and not is_exempt:
            raw_origin = request.headers.get("origin")
            raw_referer = request.headers.get("referer")
            source_header = raw_origin if raw_origin is not None and raw_origin != "" else raw_referer

            if source_header:
                pair = _normalize_origin_pair(source_header)
                if pair is None:
                    return PlainTextResponse("Cross-origin request blocked.", status_code=403)
                allowed_pairs = _resolve_allowed()
                req_host = request.headers.get("host", "").strip().lower()
                req_scheme = (request.url.scheme or "http").lower()
                same_configured = pair in allowed_pairs
                same_host = bool(req_host) and pair[1] == req_host and (
                    pair[0] == req_scheme or req_scheme == "http"
                )
                if not (same_configured or same_host):
                    return PlainTextResponse("Cross-origin request blocked.", status_code=403)

        response: Response = await call_next(request)
        if security_headers:
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("Referrer-Policy", referrer_policy)
        return response


def healthz_response(app_key: str | None = None, wake_origin: str = "") -> JSONResponse:
    """Return standard ``/healthz`` JSON response with optional ``wake_origin`` CORS header."""
    payload: dict[str, Any] = {"ok": True}
    clean_key = (app_key or "").strip()
    if clean_key:
        payload["app"] = clean_key

    headers: dict[str, str] = {}
    clean_wake = (wake_origin or "").strip().rstrip("/")
    if clean_wake:
        headers["Access-Control-Allow-Origin"] = clean_wake
        headers["Vary"] = "Origin"

    return JSONResponse(content=payload, headers=headers)
