"""Share-target fallbacks and loopback internal bridge routes for Radar."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request, Response
from toolbox_core.bridges import build_context_envelope, verify_internal_bridge_request
from toolbox_core.sample_workspace import is_sample_email

from app.config import Settings
from app.db import RadarDB
from app.routes.deps import get_db, get_settings

router = APIRouter()


@router.post("/share-target")
def share_target_post_fallback() -> Response:
    return Response(status_code=303, headers={"Location": "/?share_error=sw_not_ready"})


@router.get("/share-target")
def share_target_get_fallback() -> Response:
    return Response(status_code=303, headers={"Location": "/"})


@router.get("/internal/context")
def internal_context(
    request: Request,
    email: str = Query(..., min_length=3),
    today: str = Query(default=""),
    cfg: Settings = Depends(get_settings),
    db: RadarDB = Depends(get_db),
) -> dict[str, Any]:
    verify_internal_bridge_request(request, cfg.internal_context_token)
    clean_email = email.strip().lower()
    if is_sample_email(clean_email) or cfg.role_for_email(clean_email) is None:
        return build_context_envelope(cfg.app_key, found=False)
    ctx = db.build_bridge_context(clean_email, today_iso=today)
    return build_context_envelope(
        cfg.app_key,
        found=ctx["found"],
        data=ctx["data"],
        highlights=ctx["highlights"],
        scope=ctx["scope"],
    )
