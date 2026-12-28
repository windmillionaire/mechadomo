from __future__ import annotations

from app.config import Settings
from toolbox_core.auth import (
    DEFAULT_SESSION_MAX_AGE,
    AuthError,
    verify_google_id_token,
)
from toolbox_core.auth import (
    TokenSigner as _CoreTokenSigner,
)

SESSION_COOKIE = "learn_session"
SESSION_MAX_AGE = DEFAULT_SESSION_MAX_AGE
ARTIFACT_TOKEN_MAX_AGE = 12 * 3600

__all__ = [
    "ARTIFACT_TOKEN_MAX_AGE",
    "SESSION_COOKIE",
    "SESSION_MAX_AGE",
    "AuthError",
    "TokenSigner",
    "verify_google_credential",
]


class TokenSigner(_CoreTokenSigner):
    def __init__(self, secret_key: str) -> None:
        super().__init__(
            secret_key,
            cookie_name=SESSION_COOKIE,
            salt="learn-session-v1",
            max_age_seconds=SESSION_MAX_AGE,
        )
        self._artifact = _CoreTokenSigner(
            secret_key,
            cookie_name=SESSION_COOKIE,
            salt="learn-artifact-v1",
            max_age_seconds=ARTIFACT_TOKEN_MAX_AGE,
        )

    def sign_artifact_scope(self, user_id: str, lesson_id: str) -> str:
        return self._artifact.sign({"u": user_id, "l": lesson_id})

    def verify_artifact_scope(self, token: str) -> tuple[str, str] | None:
        data = self._artifact.verify(token, max_age=ARTIFACT_TOKEN_MAX_AGE)
        if isinstance(data, dict) and isinstance(data.get("u"), str) and isinstance(data.get("l"), str):
            return data["u"], data["l"]
        return None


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
