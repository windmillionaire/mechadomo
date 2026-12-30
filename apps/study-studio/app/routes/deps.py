"""Shared FastAPI route dependencies, model routing, CSRF, and budget helpers for Study Studio."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from fastapi import Depends, HTTPException, Request, Response

from app.artifact_auth import ArtifactTokenSigner
from app.config import Settings
from app.db import Database
from app.practice_tests import is_valid_practice_test_slug
from toolbox_core.config import check_usage_budget, touch_activity
from toolbox_core.preferences import SuitePrefsDB

ADMIN_MODELS: tuple[tuple[str, str], ...] = (
    ("gemini-4-neon-low", "Deep (Low)"),
    ("gemini-4-neon-medium", "Deep (Medium)"),
    ("gemini-4-neon-high", "Deep (High)"),
    ("gemini-4-neon-xhigh", "Deep (Extra High)"),
    ("gemini-helium-low", "Fast (Low)"),
    ("gemini-helium-medium", "Fast (Medium)"),
    ("gemini-helium-high", "Fast (High)"),
    ("gemini-helium-xhigh", "Fast (Extra High)"),
)

MEMBER_MODELS: tuple[tuple[str, str], ...] = (
    ("gemini-helium-low", "Fast (Low)"),
    ("gemini-helium-medium", "Fast (Medium)"),
    ("gemini-helium-high", "Fast (High)"),
    ("gemini-helium-xhigh", "Fast (Extra High)"),
    ("gemini-4-neon-low", "Deep (Low)"),
    ("gemini-4-neon-medium", "Deep (Medium)"),
    ("gemini-4-neon-high", "Deep (High)"),
    ("gemini-4-neon-xhigh", "Deep (Extra High)"),
)

_ARTIFACT_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_artifact_signer(request: Request) -> ArtifactTokenSigner:
    return request.app.state.artifact_signer


def get_runner(request: Request) -> Any:
    return request.app.state.runner


def get_suite_prefs_db(request: Request) -> SuitePrefsDB:
    return request.app.state.suite_prefs_db


def load_user_ai_prefs(request: Request, user: dict[str, Any]) -> tuple[str, str]:
    """Return ``(ai_tier, combined_ai_notes)`` from SuitePrefsDB for ``user``."""
    prefs_db = get_suite_prefs_db(request)
    email = str(user.get("email") or "").strip().lower()
    if not email:
        return "auto", ""
    suite_prefs = prefs_db.get_prefs(email)
    ai_tier = str(suite_prefs.get("ai_tier") or "auto").strip().lower()
    suite_notes = str(suite_prefs.get("suite_ai_notes") or "").strip()
    app_override = prefs_db.get_app_override(email, "study")
    app_notes = str(app_override.get("ai_notes") or "").strip()
    parts = [p for p in (suite_notes, app_notes) if p]
    return ai_tier, "\n\n".join(parts)


def get_current_user(request: Request, response: Response) -> dict[str, Any]:
    return request.app.state.current_user(request, response)


def require_admin(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access required.")
    return user


def touch_app_activity(settings: Settings) -> None:
    touch_activity(settings.activity_touch_path, data_dir=settings.data_dir)


def sse_event(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def default_model_for(cfg: Settings, user: dict[str, Any]) -> str:
    if user["role"] != "admin":
        raw = cfg.member_default_model
    elif cfg.admin_auth_mode == "api_key":
        raw = cfg.admin_default_model or cfg.member_default_model
    else:
        raw = cfg.admin_default_model
    return "" if raw.strip().lower() == "auto" else raw.strip()


def resolve_model(
    cfg: Settings,
    user: dict[str, Any],
    requested: str | None,
    topic_model: str,
    workflow: str,
    *,
    tier: str = "auto",
) -> str:
    chosen = (requested if requested is not None else topic_model) or ""
    chosen = chosen.strip()
    if chosen and chosen.lower() != "auto":
        return chosen
    return cfg.resolve_auto_model(user["role"], workflow, tier=tier)


def check_member_budget(
    cfg: Settings,
    db: Database,
    user: dict[str, Any],
    *,
    api_key_call: bool = False,
) -> None:
    if not api_key_call and user["role"] == "admin" and cfg.admin_auth_mode != "api_key":
        return

    include_admin_turns = cfg.admin_auth_mode == "api_key"

    def _usage_for(email: str | None) -> dict[str, Any]:
        if email is None:
            return db.get_monthly_usage(None, include_admin_turns=include_admin_turns)
        return db.get_monthly_usage(user["id"], include_admin_turns=include_admin_turns)

    check_usage_budget(cfg, user, _usage_for)


def delete_topic_artifact(
    topic_dir: Path,
    slug: str,
    *,
    require_practice_test: bool = False,
) -> bool:
    clean_slug = (slug or "").strip()
    if require_practice_test:
        if not is_valid_practice_test_slug(clean_slug):
            raise HTTPException(status_code=400, detail="Invalid practice test identifier.")
    elif not _ARTIFACT_SLUG_RE.match(clean_slug) or ".." in clean_slug:
        raise HTTPException(status_code=400, detail="Invalid artifact identifier.")

    artifacts_root = (topic_dir / "artifacts").resolve()
    if not artifacts_root.is_dir():
        return False

    dir_target = (artifacts_root / clean_slug).resolve()
    try:
        dir_target.relative_to(artifacts_root)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid artifact path.") from exc

    if dir_target != artifacts_root and dir_target.is_dir():
        shutil.rmtree(dir_target)
        return True

    if not require_practice_test:
        html_name = clean_slug if clean_slug.lower().endswith(".html") else f"{clean_slug}.html"
        file_target = (artifacts_root / html_name).resolve()
        try:
            file_target.relative_to(artifacts_root)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid artifact path.") from exc
        if file_target != artifacts_root and file_target.is_file():
            file_target.unlink()
            return True

    return False
