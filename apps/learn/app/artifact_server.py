"""Isolated artifact preview server for Learn (shares artifacts.<domain> via /learn/p/{token}/...)."""

from __future__ import annotations

from fastapi import FastAPI

from app.artifact_auth import LearnTokenSigner
from app.config import Settings
from toolbox_core.artifact_server import create_artifact_preview_app

ALLOWED_TOP_DIRS = frozenset({"artifacts", "media"})


def create_artifact_app(settings: Settings) -> FastAPI:
    signer = LearnTokenSigner(settings.app_secret_key)
    return create_artifact_preview_app(
        title="Learn Artifact Preview",
        verify_scope=signer.verify_artifact_scope,
        resolve_scope_root=lambda user_id, lesson_id: settings.users_dir / user_id / "lessons" / lesson_id,
        allowed_top_dirs=ALLOWED_TOP_DIRS,
        app_origin=settings.app_origin,
        dev_port=8190,
        print_message_type="learn:print",
        route_prefixes=("/learn/p", "/p"),
        scope_label="lesson workspace",
    )
