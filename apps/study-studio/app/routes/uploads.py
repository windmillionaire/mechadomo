"""Topic file upload, download, and deletion routes for Study Studio."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse

from app.prompts import DEFAULT_STUDY_LEVEL, DEFAULT_TUTOR_MODE, ensure_topic_workspace
from app.routes.deps import get_current_user, get_db, get_settings
from app.uploads import MAX_UPLOAD_BYTES, UploadError, save_upload
from toolbox_core.uploads import parse_multipart_or_json

router = APIRouter()


async def _extract_multipart_uploads(request: Request) -> list[tuple[str, bytes]]:
    """Parse multipart file uploads with streaming byte caps."""
    content_type = request.headers.get("content-type") or ""
    if "multipart/form-data" not in content_type.lower():
        raise HTTPException(status_code=400, detail="Expected multipart/form-data upload.")

    parsed = await parse_multipart_or_json(
        request,
        max_file_bytes=MAX_UPLOAD_BYTES,
        max_files=20,
        allow_json=False,
        file_field_hints=("files", "file"),
        lowercase_field_names=True,
    )
    uploads = parsed.files_for("files", "file") or parsed.files
    items = [(up.filename or "upload", up.data) for up in uploads]
    if not items:
        raise HTTPException(status_code=400, detail="No files provided.")
    return items


@router.post("/api/topics/{topic_id}/uploads")
async def upload_files(
    topic_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)

    def _prepare_topic_dir() -> Path:
        topic = db.get_topic(topic_id, user["id"])
        if not topic:
            raise HTTPException(status_code=404, detail="Topic not found.")
        return ensure_topic_workspace(
            cfg.users_dir,
            user["id"],
            topic_id,
            topic_title=topic["title"],
            topic_description=topic["description"],
            topic_level=topic.get("level") or DEFAULT_STUDY_LEVEL,
            topic_tutor_mode=topic.get("tutor_mode") or DEFAULT_TUTOR_MODE,
        )

    topic_dir = await asyncio.to_thread(_prepare_topic_dir)
    incoming = await _extract_multipart_uploads(request)

    def _save_all() -> list[dict[str, Any]]:
        saved_records: list[dict[str, Any]] = []
        for original_name, raw in incoming:
            try:
                filename, mime, size = save_upload(topic_dir, original_name, raw)
            except UploadError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            rec = db.add_upload(
                topic_id=topic_id,
                filename=filename,
                original_name=original_name or filename,
                mime_type=mime,
                size_bytes=size,
            )
            saved_records.append(rec)
        return saved_records

    saved = await asyncio.to_thread(_save_all)
    return {"uploads": saved}


@router.get("/api/topics/{topic_id}/uploads/{upload_id}/download")
def download_upload(
    request: Request,
    topic_id: str,
    upload_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> FileResponse:
    cfg = get_settings(request)
    db = get_db(request)
    topic = db.get_topic(topic_id, user["id"])
    if not topic:
        raise HTTPException(status_code=404, detail="Topic not found.")
    rec = db.get_upload(upload_id, topic_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Upload not found.")
    uploads_root = (cfg.users_dir / user["id"] / "topics" / topic_id / "uploads").resolve()
    target = (uploads_root / rec["filename"]).resolve()
    try:
        target.relative_to(uploads_root)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid upload path.") from exc
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Uploaded file not found on disk.")
    safe_dl_name = Path(rec.get("original_name") or rec["filename"]).name
    return FileResponse(
        target,
        media_type=rec.get("mime_type") or "application/octet-stream",
        filename=safe_dl_name,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/api/topics/{topic_id}/uploads/{upload_id}")
def delete_upload(
    request: Request,
    topic_id: str,
    upload_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, bool]:
    cfg = get_settings(request)
    db = get_db(request)
    topic = db.get_topic(topic_id, user["id"])
    if not topic:
        raise HTTPException(status_code=404, detail="Topic not found.")
    deleted = db.delete_upload(upload_id, topic_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Upload not found.")
    topic_dir = ensure_topic_workspace(
        cfg.users_dir,
        user["id"],
        topic_id,
        topic_title=topic["title"],
        topic_description=topic["description"],
        topic_level=topic.get("level") or DEFAULT_STUDY_LEVEL,
        topic_tutor_mode=topic.get("tutor_mode") or DEFAULT_TUTOR_MODE,
    )
    (topic_dir / "uploads" / deleted["filename"]).unlink(missing_ok=True)
    return {"ok": True}
