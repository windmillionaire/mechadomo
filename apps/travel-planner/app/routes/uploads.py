"""Trip file uploads and Gemini Helium screenshot/PDF/snippet booking extraction routes."""

from __future__ import annotations

import asyncio
import mimetypes
from email.parser import BytesParser
from email.policy import default as email_default_policy
from typing import Any
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from starlette.datastructures import UploadFile

from app.exports import resolve_trip_days
from app.extractor import SUPPORTED_EXTRACT_MIMES, ExtractionError
from app.prompts import ensure_trip_workspace
from app.routes.deps import (
    check_member_budget,
    get_current_user,
    get_db,
    get_event_hub,
    get_extractor,
    get_settings,
    require_csrf,
    require_trip,
)
from app.routes.schemas import UploadOfflineToggleRequest
from app.uploads import UploadError, save_upload

router = APIRouter()


async def _parse_request_form(
    request: Request,
) -> tuple[dict[str, str], list[tuple[str, str, str, bytes]]]:
    """Parse multipart/urlencoded/JSON payloads even when ``python-multipart`` is unavailable."""
    content_type = (request.headers.get("content-type") or "").lower()
    fields: dict[str, str] = {}
    files: list[tuple[str, str, str, bytes]] = []

    if "application/json" in content_type:
        try:
            body = await request.json()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
        if isinstance(body, dict):
            for k, v in body.items():
                if v is not None:
                    fields[str(k)] = str(v)
        return fields, files

    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        try:
            form = await request.form()
            for key, val in form.multi_items():
                if isinstance(val, UploadFile):
                    raw = await val.read()
                    files.append(
                        (
                            str(key),
                            str(val.filename or "upload"),
                            str(val.content_type or ""),
                            raw,
                        )
                    )
                else:
                    fields[str(key)] = str(val)
            return fields, files
        except (RuntimeError, AssertionError) as exc:
            if "python-multipart" not in str(exc):
                raise HTTPException(status_code=400, detail="Could not parse form payload.") from exc
            if "application/x-www-form-urlencoded" in content_type:
                raw_qs = (await request.body()).decode("utf-8", errors="replace")
                for k, vals in parse_qs(raw_qs, keep_blank_values=True).items():
                    if vals:
                        fields[str(k)] = str(vals[0])
                return fields, files

            raw_body = await request.body()
            ct_header = request.headers.get("content-type") or ""
            header_bytes = f"Content-Type: {ct_header}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1")
            msg = BytesParser(policy=email_default_policy).parsebytes(header_bytes + raw_body)
            if msg.is_multipart():
                for part in msg.iter_parts():
                    raw_name = part.get_param("name", header="content-disposition")
                    if isinstance(raw_name, tuple) and len(raw_name) >= 3:
                        name = str(raw_name[2] or "").strip()
                    elif isinstance(raw_name, str):
                        name = raw_name.strip()
                    else:
                        name = ""
                    filename = part.get_filename()
                    raw_payload = part.get_payload(decode=True)
                    payload = raw_payload if isinstance(raw_payload, bytes) else b""
                    if filename is not None:
                        files.append(
                            (
                                name,
                                filename or "upload",
                                part.get_content_type() or "",
                                payload,
                            )
                        )
                    elif name:
                        fields[name] = payload.decode("utf-8", errors="replace")
            return fields, files

    return fields, files


@router.post("/api/trips/{trip_id}/uploads", dependencies=[Depends(require_csrf)])
async def upload_files(
    trip_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, user)
    _, uploaded_files = await _parse_request_form(request)
    if not uploaded_files:
        raise HTTPException(status_code=422, detail="At least one file is required.")
    trip_dir = ensure_trip_workspace(cfg.trips_dir, db, trip_id)
    saved = []
    for _field_name, orig_name, _ct, raw in uploaded_files:
        try:
            filename, mime, size = save_upload(trip_dir, orig_name or "upload", raw)
        except UploadError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        rec = db.add_upload(
            trip_id=trip_id,
            uploaded_by_email=user["email"],
            uploaded_by_name=user["name"],
            filename=filename,
            original_name=orig_name or filename,
            mime_type=mime,
            size_bytes=size,
            offline_include=mime == "application/pdf",
        )
        saved.append(rec)
    event_hub.publish(trip_id, "uploads_updated", {"uploads": db.list_uploads(trip_id)})
    return {"uploads": saved}


@router.get("/api/trips/{trip_id}/uploads/{filename}")
def get_upload_file(
    request: Request,
    trip_id: str,
    filename: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    cfg = get_settings(request)
    require_trip(request, trip_id, user)
    if "/" in filename or "\\" in filename or ".." in filename or filename.startswith("."):
        raise HTTPException(status_code=400, detail="Invalid filename.")
    uploads_root = (cfg.trips_dir / trip_id / "uploads").resolve()
    candidate = (uploads_root / filename).resolve()
    try:
        candidate.relative_to(uploads_root)
    except ValueError as exc:
        raise HTTPException(status_code=403, detail="Invalid path.") from exc
    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="File not found.")
    return FileResponse(
        candidate,
        headers={
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline';",
        },
    )


@router.patch("/api/trips/{trip_id}/uploads/{upload_id}", dependencies=[Depends(require_csrf)])
def toggle_upload_offline(
    request: Request,
    trip_id: str,
    upload_id: str,
    body: UploadOfflineToggleRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, user)
    updated = db.set_upload_offline(trip_id, upload_id, body.offline_include)
    if not updated:
        raise HTTPException(status_code=404, detail="Upload not found.")
    event_hub.publish(trip_id, "uploads_updated", {"uploads": db.list_uploads(trip_id)})
    return {"upload": updated}


@router.delete("/api/trips/{trip_id}/uploads/{upload_id}", dependencies=[Depends(require_csrf)])
def delete_upload(
    request: Request,
    trip_id: str,
    upload_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    cfg = get_settings(request)
    db = get_db(request)
    event_hub = get_event_hub(request)
    require_trip(request, trip_id, user)
    existing = db.get_upload(trip_id, upload_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Upload not found.")
    if user["role"] != "admin" and existing.get("uploaded_by_email") != user["email"]:
        raise HTTPException(status_code=403, detail="Only the admin or uploader can delete this file.")
    deleted = db.delete_upload(upload_id, trip_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Upload not found.")
    (cfg.trips_dir / trip_id / "uploads" / deleted["filename"]).unlink(missing_ok=True)
    event_hub.publish(trip_id, "uploads_updated", {"uploads": db.list_uploads(trip_id)})
    return {"ok": True}


@router.post("/api/trips/{trip_id}/extract-booking", dependencies=[Depends(require_csrf)])
async def extract_booking_from_screenshot(
    trip_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    event_hub = get_event_hub(request)
    booking_extractor = get_extractor(request)
    trip = require_trip(request, trip_id, user)
    check_member_budget(cfg, db, user)
    trip_dir = ensure_trip_workspace(cfg.trips_dir, db, trip_id)

    form_fields, form_files = await _parse_request_form(request)
    existing_filename = form_fields.get("existing_filename", "")
    snippet_text = form_fields.get("snippet_text") or form_fields.get("text") or ""
    target = form_fields.get("target") or "schedule"
    stage = form_fields.get("stage", "")
    template_type = form_fields.get("template_type", "")
    existing_title = form_fields.get("existing_title", "")
    first_file = form_files[0] if form_files else None

    upload_record: dict[str, Any] | None = None
    file_bytes = b""
    mime = ""
    clean_snippet = snippet_text.strip()[:8000]
    if first_file is not None:
        _field_name, orig_name, _ct, raw = first_file
        try:
            saved_name, mime, size = save_upload(trip_dir, orig_name or "screenshot.png", raw)
        except UploadError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if mime not in SUPPORTED_EXTRACT_MIMES:
            (trip_dir / "uploads" / saved_name).unlink(missing_ok=True)
            raise HTTPException(
                status_code=400,
                detail="Please paste or select an image (PNG, JPEG, WebP, GIF, HEIC) or PDF confirmation.",
            )
        saved_path = (trip_dir / "uploads" / saved_name).resolve()
        file_bytes = saved_path.read_bytes()
        upload_record = db.add_upload(
            trip_id=trip_id,
            uploaded_by_email=user["email"],
            uploaded_by_name=user["name"],
            filename=saved_name,
            original_name=orig_name or saved_name,
            mime_type=mime,
            size_bytes=size,
            offline_include=True,
        )
        all_uploads = db.list_uploads(trip_id)
        event_hub.publish(trip_id, "uploads_updated", {"uploads": all_uploads})
    elif existing_filename.strip():
        clean_name = existing_filename.strip()
        if "/" in clean_name or "\\" in clean_name or ".." in clean_name or clean_name.startswith("."):
            raise HTTPException(status_code=400, detail="Invalid filename.")
        uploads_root = (cfg.trips_dir / trip_id / "uploads").resolve()
        candidate = (uploads_root / clean_name).resolve()
        try:
            candidate.relative_to(uploads_root)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Invalid path.") from exc
        if not candidate.is_file():
            raise HTTPException(status_code=404, detail="Attached file not found.")
        all_uploads = db.list_uploads(trip_id)
        upload_record = next((u for u in all_uploads if u["filename"] == clean_name), None)
        mime = (
            upload_record["mime_type"]
            if upload_record and upload_record.get("mime_type")
            else (mimetypes.guess_type(candidate.name)[0] or "application/octet-stream")
        )
        if mime not in SUPPORTED_EXTRACT_MIMES:
            raise HTTPException(
                status_code=400,
                detail="Selected attachment is not an image or PDF that Helium can read.",
            )
        file_bytes = candidate.read_bytes()
    elif clean_snippet:
        all_uploads = db.list_uploads(trip_id)
    else:
        raise HTTPException(status_code=400, detail="Paste or choose a screenshot, PDF, or text snippet first.")

    legs = db.list_legs(trip_id)
    decisions = db.list_decisions(trip_id)
    schedule_items = db.list_schedule_items(trip_id)
    days = resolve_trip_days(legs, decisions, schedule_items)
    trip_context = {
        "trip_title": trip.get("title", ""),
        "legs": legs,
        "days": days,
        "stage": stage.strip(),
        "template_type": template_type.strip(),
        "existing_title": existing_title.strip()[:160],
    }

    extract_kwargs: dict[str, Any] = {
        "raw_bytes": file_bytes,
        "mime_type": mime,
        "target": target.strip().lower(),
        "trip_context": trip_context,
    }
    if clean_snippet:
        extract_kwargs["snippet_text"] = clean_snippet

    try:
        result = await asyncio.to_thread(
            booking_extractor.extract,
            **extract_kwargs,
        )
    except ExtractionError as exc:
        status_code = 503 if "GEMINI_API_KEY" in str(exc) else 422
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc

    return {
        "extracted": result["extracted"],
        "model": result.get("model", "gemini-helium"),
        "usage": result.get("usage", {}),
        "upload": upload_record,
        "uploads": all_uploads,
    }
