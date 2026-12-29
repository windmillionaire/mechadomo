"""Study Studio session cookie constants and scoped artifact preview token signer."""

from __future__ import annotations

from toolbox_core.auth import DEFAULT_SESSION_MAX_AGE, TokenSigner

SESSION_COOKIE = "study_studio_session"
SESSION_SALT = "study-studio-session-v1"
SESSION_MAX_AGE = DEFAULT_SESSION_MAX_AGE
ARTIFACT_TOKEN_SALT = "study-studio-artifact-v1"
ARTIFACT_TOKEN_MAX_AGE = 12 * 3600

__all__ = [
    "ARTIFACT_TOKEN_MAX_AGE",
    "ARTIFACT_TOKEN_SALT",
    "SESSION_COOKIE",
    "SESSION_MAX_AGE",
    "SESSION_SALT",
    "ArtifactTokenSigner",
    "make_session_signer",
]


def make_session_signer(secret_key: str) -> TokenSigner:
    """Create the signed session cookie serializer for Study Studio."""
    return TokenSigner(
        secret_key,
        cookie_name=SESSION_COOKIE,
        salt=SESSION_SALT,
        max_age_seconds=SESSION_MAX_AGE,
    )


class ArtifactTokenSigner:
    """Short-lived signed token scoping artifact preview requests to ``(user_id, topic_id)``."""

    def __init__(self, secret_key: str) -> None:
        self._signer = TokenSigner(
            secret_key,
            cookie_name=SESSION_COOKIE,
            salt=ARTIFACT_TOKEN_SALT,
            max_age_seconds=ARTIFACT_TOKEN_MAX_AGE,
        )

    def sign_artifact_scope(self, user_id: str, topic_id: str) -> str:
        return self._signer.sign({"u": user_id, "t": topic_id})

    def verify_artifact_scope(self, token: str) -> tuple[str, str] | None:
        data = self._signer.verify(token, max_age=ARTIFACT_TOKEN_MAX_AGE)
        if isinstance(data, dict) and isinstance(data.get("u"), str) and isinstance(data.get("t"), str):
            return data["u"], data["t"]
        return None
