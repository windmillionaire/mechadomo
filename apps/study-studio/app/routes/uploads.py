"""Topic file upload, download, and deletion routes for Study Studio."""

from __future__ import annotations

from email.parser import BytesParser
from email.policy import default as email_default_policy
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from starlette.datastructures import UploadFile

from app.prompts import DEFAULT_STUDY_LEVEL, ensure_topic_workspace
from app.routes.deps import get_current_user, get_db, get_settings, require_csrf
from app.uploads import UploadError, save_upload

router = APIRouter()


async def _extract_multipart_uploads(request: Request) -> list[tuple[str, bytes]]:
    """Parse multipart file uploads with stdlib fallback when ``python-multipart`` is absent."""
    content_type = request.headers.get("content-type") or ""
    if "multipart/form-data" not in content_type.lower():
        raise HTTPException(status_code=400, detail="Expected multipart/form-data upload.")

    items: list[tuple[str, bytes]] = []
    try:
        form = await request.form()
        uploads = list(form.getlist("files")) or list(form.getlist("file"))
        for up in uploads:
            if isinstance(up, UploadFile):
                raw = await up.read()
                fname = str(up.filename or "upload")
                items.append((fname, raw))
    except (RuntimeError, AssertionError) as exc:
        if "python-multipart" not in str(exc):
            raise HTTPException(status_code=400, detail="Could not parse upload payload.") from exc
        raw_body = await request.body()
        header_bytes = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1")
        msg = BytesParser(policy=email_default_policy).parsebytes(header_bytes + raw_body)
        if msg.is_multipart():
            for part in msg.iter_parts():
                raw_disp = part.get_param("name", header="content-disposition")
                if isinstance(raw_disp, tuple):
                    disp_name = str(raw_disp[2] or "").strip().lower()
                else:
                    disp_name = str(raw_disp or "").strip().lower()
                part_filename = part.get_filename() or ""
                if part_filename or disp_name in {"files", "file"}:
                    raw_payload = part.get_payload(decode=True)
                    payload = raw_payload if isinstance(raw_payload, bytes) else b""
                    items.append((part_filename or "upload", payload))

    if not items:
        raise HTTPException(status_code=400, detail="No files provided.")
    return items


@router.post("/api/topics/{topic_id}/uploads", dependencies=[Depends(require_csrf)])
async def upload_files(
    topic_id: str,
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = get_settings(request)
    db = get_db(request)
    topic = db.get_topic(topic_id, user["id"])
    if not topic:
        raise HTTPException(status_code=404, detail="Topic not found.")
    topic_dir = ensure_topic_workspace(
        cfg.users_dir,
        user["id"],
        topic_id,
        topic_title=topic["title"],
        topic_description=topic["description"],
        topic_level=topic.get("level") or DEFAULT_STUDY_LEVEL,
    )
    incoming = await _extract_multipart_uploads(request)
    saved = []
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
        saved.append(rec)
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


@router.delete("/api/topics/{topic_id}/uploads/{upload_id}", dependencies=[Depends(require_csrf)])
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
    )
    (topic_dir / "uploads" / deleted["filename"]).unlink(missing_ok=True)
    return {"ok": True}
