"""Isolated artifact preview server for Study Studio (backed by ``toolbox_core.artifact_server``)."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, Response

from app.artifact_auth import ArtifactTokenSigner
from app.config import Settings
from app.practice_tests import (
    is_valid_practice_test_slug,
    render_existing_practice_test_html,
)
from toolbox_core.artifact_server import (
    create_artifact_preview_app,
    render_embedded_image_html,
)

ALLOWED_TOP_DIRS = frozenset({"artifacts", "uploads"})
_PRACTICE_TEST_PRIVATE_FILES = frozenset({"test.json", "submission.json", "results.json"})
_EMBEDDABLE_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif"})


def _guard_practice_test_private_files(_candidate: Path, resolved_rel: Path) -> None:
    if (
        len(resolved_rel.parts) >= 3
        and resolved_rel.parts[0] == "artifacts"
        and is_valid_practice_test_slug(resolved_rel.parts[1])
        and resolved_rel.parts[-1].lower() in _PRACTICE_TEST_PRIVATE_FILES
    ):
        raise HTTPException(
            status_code=403,
            detail="Practice test data files are not directly accessible.",
        )


def _custom_study_response(
    candidate: Path,
    resolved_rel: Path,
    embed: bool,
) -> Response | None:
    if (
        resolved_rel.parts[0] == "artifacts"
        and len(resolved_rel.parts) >= 2
        and candidate.name == "index.html"
        and is_valid_practice_test_slug(resolved_rel.parts[1])
    ):
        live_html = render_existing_practice_test_html(candidate.parent, resolved_rel.parts[1])
        return HTMLResponse(live_html) if live_html is not None else FileResponse(candidate)
    if (
        embed
        and resolved_rel.parts[0] == "uploads"
        and candidate.suffix.lower() in _EMBEDDABLE_IMAGE_EXTS
    ):
        return HTMLResponse(render_embedded_image_html(candidate.name))
    return None


def create_artifact_app(settings: Settings) -> FastAPI:
    signer = ArtifactTokenSigner(settings.app_secret_key)
    return create_artifact_preview_app(
        title="Study Studio Artifact Preview",
        verify_scope=signer.verify_artifact_scope,
        resolve_scope_root=lambda user_id, topic_id: settings.users_dir / user_id / "topics" / topic_id,
        allowed_top_dirs=ALLOWED_TOP_DIRS,
        app_origin=settings.study_origin,
        dev_port=settings.port,
        print_message_type="study-studio:print",
        require_parent_print_source=False,
        print_bridge_top_dirs=frozenset({"artifacts"}),
        route_prefixes=("/p",),
        scope_label="topic workspace",
        guard_file=_guard_practice_test_private_files,
        custom_response=_custom_study_response,
    )
