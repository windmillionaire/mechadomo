"""Trip file uploads and Gemini Helium screenshot/PDF/snippet booking extraction routes."""

from __future__ import annotations

import asyncio
import mimetypes
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse

from app.exports import resolve_trip_days
from app.extractor import MAX_EXTRACT_BYTES, SUPPORTED_EXTRACT_MIMES, ExtractionError
from app.prompts import ensure_trip_workspace
from app.routes.deps import (
    check_member_budget,
    get_current_user,
    get_db,
    get_event_hub,
    get_extractor,
    get_settings,
    require_trip,
)
from app.routes.schemas import UploadOfflineToggleRequest
from app.uploads import MAX_UPLOAD_BYTES, UploadError, save_upload
from toolbox_core.uploads import parse_multipart_or_json

router = APIRouter()


async def _parse_request_form(
    request: Request,
    *,
    max_file_bytes: int = MAX_UPLOAD_BYTES,
    max_files: int = 20,
) -> tuple[dict[str, str], list[tuple[str, str, str, bytes]]]:
    """Parse multipart/urlencoded/JSON payloads with streaming byte caps."""
    parsed = await parse_multipart_or_json(
        request,
        max_file_bytes=max_file_bytes,
        max_files=max_files,
        allow_json=True,
        file_field_hints=("files", "file", "image", "media"),
    )
    fields = {k: vals[-1] for k, vals in parsed.fields.items() if vals}
    files = [
        (up.field_name, up.filename or "upload", up.content_type, up.data)
        for up in parsed.files
    ]
    return fields, files


@router.post("/api/trips/{trip_id}/uploads")
async def upload_files(
    trip_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    event_hub = get_event_hub(request)
    await asyncio.to_thread(require_trip, request, trip_id, user)
    _, uploaded_files = await _parse_request_form(request)
    if not uploaded_files:
        raise HTTPException(status_code=422, detail="At least one file is required.")

    def _save_all() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        trip_dir = ensure_trip_workspace(cfg.trips_dir, db, trip_id)
        saved_records: list[dict[str, Any]] = []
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
            saved_records.append(rec)
        return saved_records, db.list_uploads(trip_id)

    saved, all_uploads = await asyncio.to_thread(_save_all)
    event_hub.publish(trip_id, "uploads_updated", {"uploads": all_uploads})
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


@router.patch("/api/trips/{trip_id}/uploads/{upload_id}")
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


@router.delete("/api/trips/{trip_id}/uploads/{upload_id}")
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


@router.post("/api/trips/{trip_id}/extract-booking")
async def extract_booking_from_screenshot(
    trip_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    event_hub = get_event_hub(request)
    booking_extractor = get_extractor(request)

    def _preflight() -> tuple[dict[str, Any], Any]:
        loaded_trip = require_trip(request, trip_id, user)
        check_member_budget(cfg, db, user, api_key_call=True)
        loaded_dir = ensure_trip_workspace(cfg.trips_dir, db, trip_id)
        return loaded_trip, loaded_dir

    trip, trip_dir = await asyncio.to_thread(_preflight)

    form_fields, form_files = await _parse_request_form(
        request,
        max_file_bytes=MAX_EXTRACT_BYTES,
        max_files=4,
    )
    existing_filename = form_fields.get("existing_filename", "")
    snippet_text = form_fields.get("snippet_text") or form_fields.get("text") or ""
    target = form_fields.get("target") or "schedule"
    stage = form_fields.get("stage", "")
    template_type = form_fields.get("template_type", "")
    existing_title = form_fields.get("existing_title", "")
    first_file = form_files[0] if form_files else None
    clean_snippet = snippet_text.strip()[:8000]

    def _stage_input_and_context() -> tuple[
        bytes,
        str,
        dict[str, Any] | None,
        list[dict[str, Any]],
        dict[str, Any],
        bool,
    ]:
        upload_rec: dict[str, Any] | None = None
        raw_file_bytes = b""
        resolved_mime = ""
        publish_uploads = False

        if first_file is not None:
            _field_name, orig_name, _ct, raw = first_file
            try:
                saved_name, resolved_mime, size = save_upload(trip_dir, orig_name or "screenshot.png", raw)
            except UploadError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if resolved_mime not in SUPPORTED_EXTRACT_MIMES:
                (trip_dir / "uploads" / saved_name).unlink(missing_ok=True)
                raise HTTPException(
                    status_code=400,
                    detail="Please paste or select an image (PNG, JPEG, WebP, GIF, HEIC) or PDF confirmation.",
                )
            saved_path = (trip_dir / "uploads" / saved_name).resolve()
            raw_file_bytes = saved_path.read_bytes()
            upload_rec = db.add_upload(
                trip_id=trip_id,
                uploaded_by_email=user["email"],
                uploaded_by_name=user["name"],
                filename=saved_name,
                original_name=orig_name or saved_name,
                mime_type=resolved_mime,
                size_bytes=size,
                offline_include=True,
            )
            uploads_list = db.list_uploads(trip_id)
            publish_uploads = True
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
            uploads_list = db.list_uploads(trip_id)
            upload_rec = next((u for u in uploads_list if u["filename"] == clean_name), None)
            resolved_mime = (
                upload_rec["mime_type"]
                if upload_rec and upload_rec.get("mime_type")
                else (mimetypes.guess_type(candidate.name)[0] or "application/octet-stream")
            )
            if resolved_mime not in SUPPORTED_EXTRACT_MIMES:
                raise HTTPException(
                    status_code=400,
                    detail="Selected attachment is not an image or PDF that Helium can read.",
                )
            raw_file_bytes = candidate.read_bytes()
        elif clean_snippet:
            uploads_list = db.list_uploads(trip_id)
        else:
            raise HTTPException(status_code=400, detail="Paste or choose a screenshot, PDF, or text snippet first.")

        legs = db.list_legs(trip_id)
        decisions = db.list_decisions(trip_id)
        schedule_items = db.list_schedule_items(trip_id)
        days = resolve_trip_days(legs, decisions, schedule_items)
        ctx = {
            "trip_title": trip.get("title", ""),
            "legs": legs,
            "days": days,
            "stage": stage.strip(),
            "template_type": template_type.strip(),
            "existing_title": existing_title.strip()[:160],
        }
        return raw_file_bytes, resolved_mime, upload_rec, uploads_list, ctx, publish_uploads

    file_bytes, mime, upload_record, all_uploads, trip_context, should_publish = await asyncio.to_thread(
        _stage_input_and_context
    )
    if should_publish:
        event_hub.publish(trip_id, "uploads_updated", {"uploads": all_uploads})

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

    usage = result.get("usage") or {}
    model_used = str(result.get("model") or "gemini-helium")
    if usage:
        await asyncio.to_thread(
            db.record_api_usage,
            user["id"],
            workflow="booking_extract",
            model=model_used,
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            cached_tokens=int(usage.get("cached_tokens") or usage.get("cache_read_tokens") or 0),
        )

    return {
        "extracted": result["extracted"],
        "model": model_used,
        "usage": usage,
        "upload": upload_record,
        "uploads": all_uploads,
    }
