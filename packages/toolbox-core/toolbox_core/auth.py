"""Shared session signing, Google OAuth token verification, CSRF middleware, and /healthz."""

from __future__ import annotations

import hmac
import html as html_lib
from collections.abc import Callable, Iterable
from typing import Any, Literal
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from toolbox_core.csp import CSPPolicy, build_csp_header

DEFAULT_SESSION_MAX_AGE = 14 * 86400
GOOGLE_REDIRECT_AUTH_PATH = "/api/auth/google/redirect"
_GOOGLE_ACCOUNTS_ORIGIN: tuple[str, str] = ("https", "accounts.google.com")
_MAX_GOOGLE_REDIRECT_BODY_BYTES = 65536
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def check_queue_owner(request: Request, user_id: str) -> None:
    """Reject a stale tab replaying its queue with another tab's session cookie."""
    owner = request.headers.get("X-Toolbox-Queue-Owner")
    if owner is not None and owner != str(user_id):
        raise HTTPException(status_code=401, detail="Sign in as the owner of these offline items.")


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


_LOOPBACK_CLIENTS = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1", "testclient"})
_PROXY_HEADERS = ("cf-connecting-ip", "cf-ray", "x-forwarded-for", "x-real-ip")


def is_loopback_request(request: Request) -> bool:
    """Return True only when the request originates directly from loopback without proxy headers."""
    client_host = (request.client.host if request.client else "").strip().lower()
    if client_host not in _LOOPBACK_CLIENTS:
        return False
    return not any((request.headers.get(h) or "").strip() for h in _PROXY_HEADERS)


def is_dev_bypass_allowed(
    dev_bypass_email: str | None,
    secure_cookies: bool,
    *,
    request: Request | None = None,
) -> bool:
    """Dev-bypass login is permitted ONLY when an email is set, HTTPS cookies are off, and caller is loopback."""
    if not (bool((dev_bypass_email or "").strip()) and not bool(secure_cookies)):
        return False
    if request is not None and not is_loopback_request(request):
        return False
    return True


def _normalize_origin_pair(raw: str) -> tuple[str, str] | None:
    clean = (raw or "").strip()
    if not clean or clean.lower() == "null":
        return None
    parsed = urlsplit(clean)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return None
    return parsed.scheme.lower(), parsed.netloc.lower()


async def parse_google_redirect_credential(
    request: Request,
    *,
    allowed_origins: Iterable[str] = (),
) -> str:
    """Validate and extract ``credential`` from a Google Identity Services redirect form POST.

    Enforces:
    1. ``Origin`` / ``Referer`` allowlist (``https://accounts.google.com``, configured app origin,
       or same host when present — blocking arbitrary third-party cross-site POSTs).
    2. Strict body size cap (64 KiB) and ``application/x-www-form-urlencoded`` decoding.
    3. Google's mandatory double-submit CSRF verification (``g_csrf_token`` cookie matches body).
    """
    raw_origin = request.headers.get("origin")
    raw_referer = request.headers.get("referer")
    source_header = raw_origin if raw_origin is not None and raw_origin != "" else raw_referer
    if source_header:
        pair = _normalize_origin_pair(source_header)
        if pair is None:
            raise AuthError("Cross-origin sign-in request rejected.")
        allowed_pairs: set[tuple[str, str]] = {_GOOGLE_ACCOUNTS_ORIGIN}
        for item in allowed_origins or ():
            norm = _normalize_origin_pair(str(item))
            if norm is not None:
                allowed_pairs.add(norm)
        req_host = (request.headers.get("host") or "").strip().lower()
        same_host = bool(req_host) and pair[1] == req_host
        if pair not in allowed_pairs and not same_host:
            raise AuthError("Cross-origin sign-in request rejected.")

    raw_body = await request.body()
    if len(raw_body) > _MAX_GOOGLE_REDIRECT_BODY_BYTES:
        raise AuthError("Sign-in request payload is too large.")
    try:
        decoded = raw_body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise AuthError("Invalid sign-in form encoding.") from exc

    form = parse_qs(decoded, keep_blank_values=False)
    cookie_csrf = (request.cookies.get("g_csrf_token") or "").strip()
    body_csrf = (form.get("g_csrf_token") or [""])[0].strip()
    if not cookie_csrf or not body_csrf:
        raise AuthError("Missing Google Sign-In CSRF token. Please try signing in again.")
    if not hmac.compare_digest(cookie_csrf, body_csrf):
        raise AuthError("Google Sign-In CSRF verification failed. Please try signing in again.")

    credential = (form.get("credential") or [""])[0].strip()
    if not credential:
        raise AuthError("Missing Google Sign-In credential.")
    return credential


def render_auth_redirect_error_html(
    detail: str,
    *,
    status_code: int = 403,
    back_href: str = "/",
    retry_after: int | None = None,
) -> HTMLResponse:
    """Render a calm, dark-mode-aware error card for failed Google Sign-In redirect callbacks."""
    safe_msg = html_lib.escape(detail or "Sign-in failed.")
    safe_href = html_lib.escape(back_href or "/")
    doc = (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1,viewport-fit=cover'>"
        "<meta name='color-scheme' content='light dark'>"
        "<title>Sign-In Error</title>"
        "<style>body{font-family:system-ui,-apple-system,sans-serif;margin:0;min-height:100svh;"
        "display:grid;place-items:center;padding:1.5rem;background:Canvas;color:CanvasText}"
        "main{max-width:26rem;width:100%;padding:1.5rem;border:1px solid color-mix(in oklab,CanvasText 16%,transparent);"
        "border-radius:12px}h1{margin:0 0 .5rem;font-size:1.15rem}p{margin:0 0 1.25rem;opacity:.85;line-height:1.45}"
        "a{color:LinkText;font-weight:600;text-decoration:none}a:hover{text-decoration:underline}</style>"
        "</head><body><main>"
        f"<h1>Could not sign in</h1><p>{safe_msg}</p>"
        f"<a href='{safe_href}'>Return to sign in</a></main></body></html>"
    )
    headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
    if retry_after is not None and retry_after > 0:
        headers["Retry-After"] = str(int(retry_after))
    return HTMLResponse(content=doc, status_code=int(status_code), headers=headers)


def install_origin_csrf_middleware(
    app: FastAPI,
    *,
    get_allowed_origins: Callable[[], Iterable[str]] | Iterable[str],
    exempt_prefixes: tuple[str, ...] = ("/internal/", "/healthz"),
    security_headers: bool = True,
    referrer_policy: str = "same-origin",
    frame_options: str = "DENY",
    csp_policy: CSPPolicy | None = None,
) -> None:
    """Install HTTP middleware blocking cross-origin mutating requests via Sec-Fetch-Site/Origin/Referer."""
    if csp_policy is not None:
        app.state.csp_policy = csp_policy

    def _resolve_allowed() -> set[tuple[str, str]]:
        if isinstance(get_allowed_origins, Iterable):
            raw_origins = get_allowed_origins
        else:
            raw_origins = get_allowed_origins()
        pairs: set[tuple[str, str]] = set()
        for item in raw_origins or ():
            pair = _normalize_origin_pair(str(item))
            if pair is not None:
                pairs.add(pair)
        return pairs

    @app.middleware("http")
    async def origin_csrf_and_security_headers(request: Request, call_next: Any) -> Response:
        path = request.url.path
        is_google_redirect = request.method == "POST" and path == GOOGLE_REDIRECT_AUTH_PATH
        is_exempt = is_google_redirect or any(path.startswith(prefix) for prefix in exempt_prefixes)
        if request.method in _MUTATING_METHODS and not is_exempt:
            allowed_pairs = _resolve_allowed()
            sec_fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
            raw_origin = request.headers.get("origin")
            raw_referer = request.headers.get("referer")
            source_header = raw_origin if raw_origin is not None and raw_origin != "" else raw_referer

            if sec_fetch_site == "cross-site":
                return PlainTextResponse("Cross-origin request blocked.", status_code=403)

            if source_header:
                pair = _normalize_origin_pair(source_header)
                if pair is None:
                    return PlainTextResponse("Cross-origin request blocked.", status_code=403)
                req_host = request.headers.get("host", "").strip().lower()
                req_scheme = (request.url.scheme or "http").lower()
                has_https_allowed = any(s == "https" for s, _ in allowed_pairs)
                same_configured = pair in allowed_pairs
                is_https_host = ("https", pair[1]) in allowed_pairs
                is_local_host = pair[1].split(":", 1)[0] in {"127.0.0.1", "localhost", "testserver", "[::1]"}
                # Never downgrade a configured HTTPS host (or any non-local host when HTTPS is configured) to http://.
                scheme_ok = (
                    (pair[0] == "https")
                    if (is_https_host or (has_https_allowed and not is_local_host))
                    else (pair[0] == req_scheme or req_scheme == "http")
                )
                same_host = bool(req_host) and pair[1] == req_host and scheme_ok
                if sec_fetch_site == "same-site" and not same_configured:
                    return PlainTextResponse("Cross-origin request blocked.", status_code=403)
                if not (same_configured or same_host):
                    return PlainTextResponse("Cross-origin request blocked.", status_code=403)
            else:
                # Fail closed on browser/cookie-authenticated mutating requests lacking Origin & Referer.
                client_host = (request.client.host if request.client else "").strip().lower()
                is_proxied = any((request.headers.get(h) or "").strip() for h in _PROXY_HEADERS)
                has_cookies = bool(request.cookies) or bool((request.headers.get("cookie") or "").strip())
                if sec_fetch_site and sec_fetch_site not in {"same-origin", "none"}:
                    return PlainTextResponse("Cross-origin request blocked.", status_code=403)
                if has_cookies and (client_host != "testclient" or is_proxied):
                    if sec_fetch_site != "same-origin":
                        return PlainTextResponse("Missing required request origin header.", status_code=403)

        response: Response = await call_next(request)
        if security_headers:
            response.headers.setdefault("X-Content-Type-Options", "nosniff")
            response.headers.setdefault("Referrer-Policy", referrer_policy)
            if frame_options:
                response.headers.setdefault("X-Frame-Options", frame_options)
            if (
                "content-security-policy" not in response.headers
                and "content-security-policy-report-only" not in response.headers
            ):
                effective_csp = csp_policy or getattr(app.state, "csp_policy", None)
                csp_name, csp_val = build_csp_header(effective_csp)
                response.headers.setdefault(csp_name, csp_val)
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
