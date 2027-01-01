"""Study Studio session cookie constants and scoped artifact preview token signer."""

from __future__ import annotations

from toolbox_core.artifact_server import (
    DEFAULT_ARTIFACT_TOKEN_MAX_AGE,
    ScopedArtifactTokenSigner,
)
from toolbox_core.auth import DEFAULT_SESSION_MAX_AGE, TokenSigner

SESSION_COOKIE = "study_studio_session"
SESSION_SALT = "study-studio-session-v1"
SESSION_MAX_AGE = DEFAULT_SESSION_MAX_AGE
ARTIFACT_TOKEN_SALT = "study-studio-artifact-v1"
ARTIFACT_TOKEN_MAX_AGE = DEFAULT_ARTIFACT_TOKEN_MAX_AGE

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


class ArtifactTokenSigner(ScopedArtifactTokenSigner):
    """Short-lived signed token scoping artifact preview requests to ``(user_id, topic_id)``."""

    def __init__(self, secret_key: str) -> None:
        super().__init__(
            secret_key,
            salt=ARTIFACT_TOKEN_SALT,
            scope_key="t",
            cookie_name=SESSION_COOKIE,
            max_age_seconds=ARTIFACT_TOKEN_MAX_AGE,
        )
