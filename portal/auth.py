from __future__ import annotations

import hmac
from typing import Literal

from fastapi import Response

from toolbox_core.auth import (
    DEFAULT_SESSION_MAX_AGE,
    AuthError,
    TokenSigner,
    verify_google_id_token,
)

SESSION_COOKIE = "wake_hub_session"
SESSION_MAX_AGE = DEFAULT_SESSION_MAX_AGE

__all__ = [
    "SESSION_COOKIE",
    "SESSION_MAX_AGE",
    "AuthError",
    "SessionSigner",
    "verify_google_credential",
    "verify_sync_token",
]


class SessionSigner:
    def __init__(self, secret_key: str) -> None:
        self._signer = TokenSigner(
            secret_key,
            cookie_name=SESSION_COOKIE,
            salt="wake-hub-session-v1",
            max_age_seconds=SESSION_MAX_AGE,
        )

    def sign_session(self, email: str, name: str, picture: str = "") -> str:
        return self._signer.sign({"email": email, "name": name, "picture": picture})

    def verify_session(self, token: str) -> dict[str, str] | None:
        data = self._signer.verify(token, max_age=SESSION_MAX_AGE)
        if isinstance(data, dict) and isinstance(data.get("email"), str) and data["email"]:
            return {
                "email": data["email"].strip().lower(),
                "name": str(data.get("name") or data["email"].split("@")[0]).strip(),
                "picture": str(data.get("picture") or "").strip(),
            }
        return None

    def set_session_cookie(
        self,
        response: Response,
        token: str,
        *,
        secure: bool,
        samesite: Literal["lax", "strict", "none"] = "lax",
        path: str = "/",
    ) -> None:
        self._signer.set_session_cookie(
            response,
            token,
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
        self._signer.clear_session_cookie(
            response,
            secure=secure,
            samesite=samesite,
            path=path,
        )


def verify_google_credential(credential: str, client_id: str) -> dict[str, str]:
    profile = verify_google_id_token(credential, client_id)
    return {
        "email": profile["email"],
        "name": profile["name"],
        "picture": profile["picture"],
    }


def verify_sync_token(auth_header: str | None, expected_token: str) -> bool:
    if not expected_token or not auth_header:
        return False
    prefix = "Bearer "
    if not auth_header.startswith(prefix):
        return False
    provided = auth_header[len(prefix) :].strip()
    if not provided:
        return False
    return hmac.compare_digest(provided, expected_token)
