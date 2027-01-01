"""Learn-specific session + isolated artifact-preview scope token signer."""

from __future__ import annotations

from toolbox_core.artifact_server import DEFAULT_ARTIFACT_TOKEN_MAX_AGE, ScopedArtifactTokenSigner
from toolbox_core.auth import DEFAULT_SESSION_MAX_AGE, TokenSigner

SESSION_COOKIE = "learn_session"
SESSION_MAX_AGE = DEFAULT_SESSION_MAX_AGE
ARTIFACT_TOKEN_MAX_AGE = DEFAULT_ARTIFACT_TOKEN_MAX_AGE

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
        self._artifact = ScopedArtifactTokenSigner(
            secret_key,
            salt="learn-artifact-v1",
            scope_key="l",
            cookie_name=SESSION_COOKIE,
            max_age_seconds=ARTIFACT_TOKEN_MAX_AGE,
        )

    def sign_artifact_scope(self, user_id: str, lesson_id: str) -> str:
        return self._artifact.sign_artifact_scope(user_id, lesson_id)

    def verify_artifact_scope(self, token: str) -> tuple[str, str] | None:
        return self._artifact.verify_artifact_scope(token)
