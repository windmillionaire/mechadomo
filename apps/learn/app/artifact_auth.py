"""Learn-specific session + isolated artifact-preview scope token signer."""

from __future__ import annotations

from toolbox_core.auth import DEFAULT_SESSION_MAX_AGE, TokenSigner

SESSION_COOKIE = "learn_session"
SESSION_MAX_AGE = DEFAULT_SESSION_MAX_AGE
ARTIFACT_TOKEN_MAX_AGE = 12 * 3600

__all__ = [
    "ARTIFACT_TOKEN_MAX_AGE",
    "SESSION_COOKIE",
    "SESSION_MAX_AGE",
    "LearnTokenSigner",
]


class LearnTokenSigner(TokenSigner):
    """Extends ``toolbox_core.auth.TokenSigner`` with lesson-scoped artifact preview tokens."""

    def __init__(self, secret_key: str) -> None:
        super().__init__(
            secret_key,
            cookie_name=SESSION_COOKIE,
            salt="learn-session-v1",
            max_age_seconds=SESSION_MAX_AGE,
        )
        self._artifact = TokenSigner(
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
