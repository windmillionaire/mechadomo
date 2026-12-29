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
from toolbox_core.config import touch_activity

ADMIN_MODELS: tuple[tuple[str, str], ...] = (
    ("gemini-4-neon-low", "Gemini Neon (Low)"),
    ("gemini-4-neon-medium", "Gemini Neon (Medium)"),
    ("gemini-4-neon-high", "Gemini Neon (High)"),
    ("gemini-4-neon-xhigh", "Gemini Neon (Extra High)"),
    ("gemini-helium-low", "Gemini Helium (Low)"),
    ("gemini-helium-medium", "Gemini Helium (Medium)"),
    ("gemini-helium-high", "Gemini Helium (High)"),
    ("gemini-helium-xhigh", "Gemini Helium (Extra High)"),
)

MEMBER_MODELS: tuple[tuple[str, str], ...] = (
    ("gemini-helium-low", "Gemini Helium (Low)"),
    ("gemini-helium-medium", "Gemini Helium (Medium)"),
    ("gemini-helium-high", "Gemini Helium (High)"),
    ("gemini-helium-xhigh", "Gemini Helium (Extra High)"),
    ("gemini-4-neon-low", "Gemini Neon (Low)"),
    ("gemini-4-neon-medium", "Gemini Neon (Medium)"),
    ("gemini-4-neon-high", "Gemini Neon (High)"),
    ("gemini-4-neon-xhigh", "Gemini Neon (Extra High)"),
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


def get_current_user(request: Request, response: Response) -> dict[str, Any]:
    return request.app.state.current_user(request, response)


def require_admin(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin access required.")
    return user


def require_csrf(request: Request) -> None:
    if request.headers.get("X-Requested-With") == "StudyStudio":
        return
    cfg = get_settings(request)
    origin = (request.headers.get("Origin") or "").rstrip("/")
    if origin and origin in {cfg.study_origin, "http://127.0.0.1:8080", "http://localhost:8080"}:
        return
    raise HTTPException(status_code=403, detail="Missing required request origin header.")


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
) -> str:
    chosen = (requested if requested is not None else topic_model) or ""
    chosen = chosen.strip()
    if chosen and chosen.lower() != "auto":
        return chosen
    return cfg.resolve_auto_model(user["role"], workflow)


def check_member_budget(cfg: Settings, db: Database, user: dict[str, Any]) -> None:
    if user["role"] != "member":
        return
    limits = cfg.effective_limits()
    mem_tok_lim = int(limits["member_monthly_token_limit"])
    mem_usd_lim = float(limits["member_monthly_usd_limit"])
    app_tok_lim = int(limits["app_monthly_token_limit"])
    app_usd_lim = float(limits["app_monthly_usd_limit"])

    if mem_tok_lim > 0 or mem_usd_lim > 0:
        usage = db.user_monthly_usage(user["id"])
        used_tok = int(usage["input_tokens"]) + int(usage["output_tokens"])
        used_usd = float(usage["estimated_cost_usd"])
        if mem_tok_lim > 0 and used_tok >= mem_tok_lim:
            raise HTTPException(
                status_code=429,
                detail="Monthly token limit reached for this account. Ask your Study Studio admin to raise the limit.",
            )
        if mem_usd_lim > 0 and used_usd >= mem_usd_lim:
            raise HTTPException(
                status_code=429,
                detail=f"Monthly API budget (${mem_usd_lim:.2f}) reached for this account. Ask your admin to raise the limit.",
            )

    if app_tok_lim > 0 or app_usd_lim > 0:
        app_usage = db.app_monthly_member_usage()
        app_tok = int(app_usage["input_tokens"]) + int(app_usage["output_tokens"])
        app_usd = float(app_usage["estimated_cost_usd"])
        if app_tok_lim > 0 and app_tok >= app_tok_lim:
            raise HTTPException(
                status_code=429,
                detail="App-wide monthly API token limit reached. Ask your admin to raise the limit in Wake Hub.",
            )
        if app_usd_lim > 0 and app_usd >= app_usd_lim:
            raise HTTPException(
                status_code=429,
                detail=f"App-wide monthly API budget (${app_usd_lim:.2f}) reached. Ask your admin to raise the limit in Wake Hub.",
            )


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
