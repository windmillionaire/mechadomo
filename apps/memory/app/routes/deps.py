"""Shared FastAPI route dependencies and media helpers for Memory."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request, Response
from toolbox_core.config import check_usage_budget
from toolbox_core.preferences import SuitePrefsDB, effective_suite_tz
from toolbox_core.push import WorkerPushClient
from toolbox_core.tts import GeminiTTSClient
from toolbox_core.tz import resolve_request_tz
from toolbox_core.uploads import UploadError, process_image_bytes

from app.config import Settings
from app.db import MemoryDB

ALLOWED_IMAGE_MIMES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db(request: Request) -> MemoryDB:
    return request.app.state.db


def get_suite_prefs_db(request: Request) -> SuitePrefsDB:
    return request.app.state.suite_prefs_db


def get_tts(request: Request) -> GeminiTTSClient:
    return request.app.state.tts


def get_push_client(request: Request) -> WorkerPushClient:
    return request.app.state.push_client


def require_user(request: Request, response: Response) -> dict[str, Any]:
    dep = request.app.state.require_user
    return dep(request, response)


def resolve_user_tz(request: Request, user: dict[str, Any]) -> str:
    suite_prefs = get_suite_prefs_db(request).get_prefs(user["email"])
    return resolve_request_tz(request, suite_tz=effective_suite_tz(suite_prefs))


def enforce_usage_caps(request: Request, user: dict[str, Any]) -> None:
    cfg = get_settings(request)
    db = get_db(request)
    check_usage_budget(cfg, user, lambda uid: db.get_monthly_usage(uid))


def _detect_image_magic(raw_bytes: bytes) -> tuple[str, str] | None:
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image/jpeg"
    if raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return ".webp", "image/webp"
    if raw_bytes[:6] in {b"GIF87a", b"GIF89a"}:
        return ".gif", "image/gif"
    return None


def save_card_image_bytes(
    cfg: Settings,
    *,
    user_id: str,
    card_id: str,
    side: str,
    raw_bytes: bytes,
    mime_type: str = "",
) -> str:
    """Validate, optionally resize, and atomically persist a card image inside card-media/."""
    clean_side = "back" if side == "back" else "front"
    ext = ALLOWED_IMAGE_MIMES.get((mime_type or "").split(";", 1)[0].strip().lower(), "")
    if not ext:
        detected = _detect_image_magic(raw_bytes)
        if not detected:
            raise HTTPException(status_code=400, detail="Unsupported image format.")
        ext = detected[0]

    processed = raw_bytes
    try:
        processed, ext, _final_mime = process_image_bytes(raw_bytes, ext, max_edge=1600)
    except UploadError as exc:
        if "Pillow is required" in str(exc):
            detected = _detect_image_magic(raw_bytes)
            if not detected:
                raise HTTPException(status_code=400, detail="Unsupported image format.") from exc
            ext = detected[0]
        else:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    media_dir = cfg.user_media_dir(user_id)
    filename = f"{card_id}_{clean_side}{ext}"
    target = (media_dir / filename).resolve()
    if media_dir.resolve() not in target.parents:
        raise HTTPException(status_code=400, detail="Invalid media path.")

    tmp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            dir=str(media_dir), prefix=f".{card_id}-", suffix=".tmp", delete=False
        ) as fh:
            tmp_name = fh.name
            fh.write(processed)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except Exception:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise
    return filename


def resolve_card_media_file(cfg: Settings, user_id: str, rel_filename: str) -> Path | None:
    clean = Path(rel_filename).name
    if not clean or clean in {".", ".."}:
        return None
    media_dir = cfg.user_media_dir(user_id).resolve()
    target = (media_dir / clean).resolve()
    if media_dir not in target.parents or not target.is_file():
        return None
    return target
