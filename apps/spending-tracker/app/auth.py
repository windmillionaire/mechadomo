from __future__ import annotations

from app.config import Settings
from toolbox_core.auth import (
    DEFAULT_SESSION_MAX_AGE as SESSION_MAX_AGE,
)
from toolbox_core.auth import (
    AuthError,
    verify_google_id_token,
)
from toolbox_core.auth import (
    TokenSigner as _CoreTokenSigner,
)

SESSION_COOKIE = "spending_tracker_session"


class TokenSigner(_CoreTokenSigner):
    def __init__(self, secret_key: str) -> None:
        super().__init__(
            secret_key,
            cookie_name=SESSION_COOKIE,
            salt="spending-tracker-session-v1",
            max_age_seconds=SESSION_MAX_AGE,
        )


def verify_google_credential(credential: str, settings: Settings) -> dict[str, str]:
    info = verify_google_id_token(credential, settings.google_oauth_client_id)
    role = settings.role_for_email(info["email"])
    if not role:
        raise AuthError("This Google account is not on the allowlist.")
    return {
        "email": info["email"],
        "name": info["name"],
        "picture": info["picture"],
        "role": role,
    }


__all__ = [
    "AuthError",
    "SESSION_COOKIE",
    "SESSION_MAX_AGE",
    "TokenSigner",
    "verify_google_credential",
]
