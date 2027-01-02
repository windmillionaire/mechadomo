"""Lab results CRUD, extraction, and attachment download routes."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from app import parsers
from app.extractor import MedExtractionError
from app.routes.deps import (
    RAW_IMAGE_CONSENT_DETAIL,
    check_usage_limits,
    get_current_user,
    get_db,
    get_extractor_method,
    get_settings,
    read_extract_request,
    user_tz,
)
from app.routes.schemas import LabCreateRequest, LabUpdateRequest
from toolbox_core.gemini_extract import ExtractionError
from toolbox_core.tz import today_iso_in_tz

router = APIRouter(prefix="/api/labs")
logger = logging.getLogger("health_tracker.labs")


@router.get("")
def list_labs(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {"labs": get_db(request).list_labs(user["id"])}


@router.post("")
def create_lab(
    request: Request, req: LabCreateRequest, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    db = get_db(request)
    data = req.model_dump()
    if not data.get("test_date"):
        data["test_date"] = today_iso_in_tz(user_tz(request, db, user["id"]))
    return db.create_lab(user["id"], data)


@router.post("/extract")
async def extract_lab_from_input(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    file_bytes, mime_type, filename, text, allow_raw_image = await read_extract_request(
        request, "Attach/paste a MyChart screenshot, lab PDF, or lab text first."
    )
    is_pdf = bool(file_bytes) and (
        mime_type == "application/pdf" or Path(filename or "").suffix.lower() == ".pdf"
    )
    send_bytes = file_bytes
    send_mime = mime_type
    send_filename = filename
    send_text = text

    if is_pdf:
        try:
            scrubbed_text = await asyncio.to_thread(parsers.extract_pdf_text, file_bytes)
        except Exception as exc:
            logger.warning("Lab PDF extraction failed (%s): %s", filename, exc)
            raise HTTPException(status_code=400, detail="Could not read that PDF file.") from exc
        if scrubbed_text.strip():
            # Digital PDF: locally scrubbed text only — send ZERO raw PDF bytes to Gemini.
            send_bytes = b""
            send_mime = ""
            send_filename = ""
            send_text = f"{text.strip()}\n\n{scrubbed_text}".strip() if text.strip() else scrubbed_text
        elif not allow_raw_image:
            raise HTTPException(status_code=400, detail=RAW_IMAGE_CONSENT_DETAIL)
    elif file_bytes and not allow_raw_image:
        raise HTTPException(status_code=400, detail=RAW_IMAGE_CONSENT_DETAIL)

    db = get_db(request)
    cfg = get_settings(request)
    await asyncio.to_thread(check_usage_limits, db, cfg, user, "api_key")
    try:
        res = await asyncio.to_thread(
            get_extractor_method(request, "extract_lab"),
            raw_bytes=send_bytes,
            mime_type=send_mime,
            filename=send_filename,
            snippet_text=send_text,
        )
    except (MedExtractionError, ExtractionError) as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    if res.get("usage"):
        await asyncio.to_thread(
            db.record_usage,
            user["id"],
            workflow="lab_extract",
            model=str(res.get("model") or "gemini-helium"),
            auth_mode="api_key",
            usage=res.get("usage"),
        )
    return {
        "ok": True,
        "extracted": res.get("extracted") or {},
        "items": res.get("items") or [],
        "model": str(res.get("model") or "gemini-helium"),
        "photo_purged": bool(file_bytes),
    }


@router.patch("/{lab_id}")
def update_lab(
    request: Request, lab_id: str, req: LabUpdateRequest, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, Any]:
    updated = get_db(request).update_lab(user["id"], lab_id, req.model_dump(exclude_none=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Lab result not found.")
    return updated


@router.delete("/{lab_id}")
def delete_lab(
    request: Request, lab_id: str, user: dict[str, Any] = Depends(get_current_user)
) -> dict[str, bool]:
    if not get_db(request).delete_lab(user["id"], lab_id):
        raise HTTPException(status_code=404, detail="Lab result not found.")
    return {"ok": True}


@router.get("/files/{filename}")
def get_lab_file(
    request: Request, filename: str, user: dict[str, Any] = Depends(get_current_user)
) -> FileResponse:
    cfg = get_settings(request)
    safe_name = Path(filename).name
    target = (cfg.user_labs_dir(user["id"]) / safe_name).resolve()
    if target.parent != cfg.user_labs_dir(user["id"]).resolve() or not target.is_file():
        raise HTTPException(status_code=404, detail="Lab file not found.")
    disp_name = safe_name.replace('"', "").replace("\r", "").replace("\n", "")
    return FileResponse(
        target,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": f'attachment; filename="{disp_name}"',
        },
    )
