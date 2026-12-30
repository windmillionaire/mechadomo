"""Shared sanitized file upload, streaming capped multipart parser, and HEIC/EXIF/resize helper."""

from __future__ import annotations

import asyncio
import inspect
import json
import mimetypes
import os
import re
import threading
import weakref
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from email.parser import BytesParser
from email.policy import default as email_default_policy
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import HTTPException, Request

_PIL_LOCK = threading.Lock()
_PIL_LIMIT_INITIALIZED: weakref.WeakSet[Any] = weakref.WeakSet()
_HEIF_REGISTERED_MODS: weakref.WeakSet[Any] = weakref.WeakSet()

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
UPLOAD_READ_CHUNK_BYTES = 256 * 1024
DEFAULT_MAX_FILES = 10
DEFAULT_FILE_FIELD_HINTS: tuple[str, ...] = (
    "file",
    "files",
    "image",
    "media",
    "audio",
    "document",
)
_MULTIPART_FRAMING_OVERHEAD = 512 * 1024
_DEFAULT_AGGREGATE_CAP = 64 * 1024 * 1024

MAX_IMAGE_EDGE = 2400
MAX_IMAGE_PIXELS = 25_000_000

DEFAULT_ALLOWED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".jpg",
        ".jpeg",
        ".png",
        ".webp",
        ".gif",
        ".heic",
        ".heif",
        ".pdf",
        ".txt",
        ".md",
        ".csv",
        ".tsv",
        ".json",
        ".py",
        ".js",
        ".ts",
        ".html",
        ".css",
        ".tex",
        ".docx",
        ".xlsx",
    }
)

CONVERT_TO_JPEG: frozenset[str] = frozenset({".heic", ".heif"})
RESIZEABLE_IMAGES: frozenset[str] = frozenset({".jpg", ".jpeg", ".png", ".webp"})
SAFE_CHAR_RE = re.compile(r"[^A-Za-z0-9._-]+")


class UploadError(ValueError):
    """Raised when an uploaded file fails validation or image decoding."""


@dataclass(frozen=True)
class ParsedUpload:
    """One uploaded file parsed from a multipart HTTP request."""

    field_name: str
    filename: str
    content_type: str
    data: bytes


@dataclass(frozen=True)
class ParsedFormRequest:
    """Normalized form fields and uploaded files parsed from JSON, urlencoded, or multipart requests."""

    fields: dict[str, list[str]]
    files: list[ParsedUpload]

    def first_field(self, *names: str, default: str = "") -> str:
        """Return the first non-empty string value among ``names``, or ``default``."""
        for name in names:
            vals = self.fields.get(name)
            if vals:
                for val in vals:
                    if val != "":
                        return val
        return default

    def first_file(self, *field_names: str) -> ParsedUpload | None:
        """Return the first uploaded file matching ``field_names`` (or any file when omitted)."""
        if not field_names:
            return self.files[0] if self.files else None
        wanted = set(field_names)
        for item in self.files:
            if item.field_name in wanted:
                return item
        return None

    def files_for(self, *field_names: str) -> list[ParsedUpload]:
        """Return all uploaded files matching ``field_names`` (or all files when omitted)."""
        if not field_names:
            return list(self.files)
        wanted = set(field_names)
        return [item for item in self.files if item.field_name in wanted]


def _limit_detail(prefix: str, max_bytes: int) -> str:
    if max_bytes >= 1024 * 1024:
        limit_mib = max(1, round(max_bytes / (1024 * 1024)))
        return f"{prefix} exceeds the {limit_mib} MiB limit."
    return f"{prefix} exceeds the {max_bytes:,} byte limit."


def _check_content_length(request: Request, max_bytes: int, prefix: str = "Request payload") -> None:
    cl_header = (request.headers.get("content-length") or "").strip()
    if cl_header.isdigit() and int(cl_header) > max_bytes:
        raise HTTPException(status_code=413, detail=_limit_detail(prefix, max_bytes))


async def _close_upload_safely(upload: Any) -> None:
    close_fn = getattr(upload, "close", None)
    if close_fn is None:
        return
    try:
        res = close_fn()
        if inspect.isawaitable(res):
            await res
    except Exception:
        pass


async def read_request_body_capped(
    request: Request,
    max_bytes: int = MAX_UPLOAD_BYTES,
) -> bytes:
    """Read an HTTP request body incrementally, rejecting payloads over ``max_bytes`` with HTTP 413."""
    if max_bytes < 0:
        raise ValueError("max_bytes must be non-negative.")
    _check_content_length(request, max_bytes)
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(status_code=413, detail=_limit_detail("Request payload", max_bytes))
        chunks.append(chunk)
    return b"".join(chunks)


async def read_upload_capped(
    upload: Any,
    max_bytes: int = MAX_UPLOAD_BYTES,
    *,
    chunk_size: int = UPLOAD_READ_CHUNK_BYTES,
) -> bytes:
    """Read an ``UploadFile`` in 256 KiB chunks, enforcing ``max_bytes`` and closing in ``finally``."""
    if max_bytes < 0:
        raise ValueError("max_bytes must be non-negative.")
    step = max(1024, int(chunk_size))
    buf = bytearray()
    try:
        while True:
            chunk = await upload.read(step)
            if not chunk:
                break
            buf.extend(chunk)
            if len(buf) > max_bytes:
                raise HTTPException(status_code=413, detail=_limit_detail("Uploaded file", max_bytes))
        return bytes(buf)
    finally:
        await _close_upload_safely(upload)


def _parse_multipart_bytes_stdlib(
    content_type_header: str,
    raw_body: bytes,
    *,
    file_field_hints: frozenset[str],
    lowercase_field_names: bool,
    max_file_bytes: int,
    max_total_bytes: int,
    max_files: int,
) -> ParsedFormRequest:
    header_bytes = f"Content-Type: {content_type_header}\r\nMIME-Version: 1.0\r\n\r\n".encode(
        "latin-1", errors="ignore"
    )
    msg = BytesParser(policy=email_default_policy).parsebytes(header_bytes + raw_body)

    fields: dict[str, list[str]] = {}
    files: list[ParsedUpload] = []
    total_file_bytes = 0

    if not msg.is_multipart():
        return ParsedFormRequest(fields=fields, files=files)

    for part in msg.iter_parts():
        raw_disp_name = part.get_param("name", header="content-disposition")
        if isinstance(raw_disp_name, tuple) and len(raw_disp_name) >= 3:
            disp_name = str(raw_disp_name[2] or "").strip()
        elif isinstance(raw_disp_name, str):
            disp_name = raw_disp_name.strip()
        else:
            disp_name = ""

        field_key = disp_name.lower() if lowercase_field_names else disp_name
        disp_lower = disp_name.lower()
        part_filename = part.get_filename()
        raw_payload = part.get_payload(decode=True)
        payload = raw_payload if isinstance(raw_payload, bytes) else b""

        is_file_part = part_filename is not None or (disp_lower in file_field_hints and bool(payload))
        if is_file_part:
            clean_filename = str(part_filename or "")
            if not clean_filename and not payload:
                continue
            if len(files) >= max_files:
                raise HTTPException(
                    status_code=400,
                    detail=f"Too many uploaded files (maximum {max_files}).",
                )
            if len(payload) > max_file_bytes:
                raise HTTPException(
                    status_code=413,
                    detail=_limit_detail("Uploaded file", max_file_bytes),
                )
            total_file_bytes += len(payload)
            if total_file_bytes > max_total_bytes:
                raise HTTPException(
                    status_code=413,
                    detail=_limit_detail("Total upload payload", max_total_bytes),
                )
            files.append(
                ParsedUpload(
                    field_name=field_key,
                    filename=clean_filename,
                    content_type=str(part.get_content_type() or ""),
                    data=payload,
                )
            )
        elif field_key:
            fields.setdefault(field_key, []).append(payload.decode("utf-8", errors="replace"))

    return ParsedFormRequest(fields=fields, files=files)


async def parse_multipart_or_json(
    request: Request,
    *,
    max_file_bytes: int = MAX_UPLOAD_BYTES,
    max_total_bytes: int | None = None,
    max_files: int = DEFAULT_MAX_FILES,
    allow_json: bool = True,
    file_field_hints: Collection[str] = DEFAULT_FILE_FIELD_HINTS,
    lowercase_field_names: bool = False,
) -> ParsedFormRequest:
    """Parse JSON, urlencoded, or multipart requests with strict streaming byte/file ceilings.

    Enforces an upfront ``Content-Length`` HTTP 413 check, reads ``UploadFile`` streams in
    256 KiB chunks (closing every handle in ``finally``), and offloads stdlib ``BytesParser``
    fallback parsing to a worker thread when ``python-multipart`` is unavailable.
    """
    if max_file_bytes < 0:
        raise ValueError("max_file_bytes must be non-negative.")
    if max_total_bytes is not None and max_total_bytes < 0:
        raise ValueError("max_total_bytes must be non-negative.")
    if max_files < 0:
        raise ValueError("max_files must be non-negative.")

    if max_total_bytes is not None:
        aggregate_file_limit = max_total_bytes
        raw_body_limit = max_total_bytes
    else:
        default_multi = max_file_bytes * max(1, max_files)
        aggregate_file_limit = max(max_file_bytes, min(default_multi, _DEFAULT_AGGREGATE_CAP))
        raw_body_limit = aggregate_file_limit + _MULTIPART_FRAMING_OVERHEAD

    content_type_raw = request.headers.get("content-type") or ""
    content_type = content_type_raw.lower()
    hints_lower = frozenset(str(h).strip().lower() for h in file_field_hints if str(h).strip())

    # 1. JSON (or empty Content-Type when allow_json is enabled)
    if "application/json" in content_type or not content_type:
        if not allow_json:
            raise HTTPException(
                status_code=415,
                detail="Unsupported Content-Type. Send multipart/form-data.",
            )
        raw_json_bytes = await read_request_body_capped(request, raw_body_limit)
        if not content_type and not raw_json_bytes.strip():
            return ParsedFormRequest(fields={}, files=[])
        try:
            body = json.loads(raw_json_bytes.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
        if not isinstance(body, Mapping):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object.")

        fields: dict[str, list[str]] = {}
        for raw_key, val in body.items():
            if val is None:
                continue
            key = str(raw_key).lower() if lowercase_field_names else str(raw_key)
            if isinstance(val, bool):
                fields.setdefault(key, []).append("true" if val else "false")
            elif isinstance(val, list):
                fields.setdefault(key, []).extend(str(item) for item in val if item is not None)
            elif isinstance(val, Mapping):
                fields.setdefault(key, []).append(json.dumps(dict(val), ensure_ascii=False))
            else:
                fields.setdefault(key, []).append(str(val))
        return ParsedFormRequest(fields=fields, files=[])

    # 2. Multipart / URL-encoded form data
    if "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        _check_content_length(request, raw_body_limit)
        try:
            form = await request.form()
        except (RuntimeError, AssertionError) as exc:
            if "python-multipart" not in str(exc):
                raise HTTPException(status_code=400, detail="Could not parse form payload.") from exc
            if "application/x-www-form-urlencoded" in content_type:
                raw_qs = (await read_request_body_capped(request, raw_body_limit)).decode(
                    "utf-8", errors="replace"
                )
                qs_fields: dict[str, list[str]] = {}
                for raw_key, vals in parse_qs(raw_qs, keep_blank_values=True).items():
                    key = str(raw_key).lower() if lowercase_field_names else str(raw_key)
                    qs_fields.setdefault(key, []).extend(str(v) for v in vals)
                return ParsedFormRequest(fields=qs_fields, files=[])

            raw_body = await read_request_body_capped(request, raw_body_limit)
            return await asyncio.to_thread(
                _parse_multipart_bytes_stdlib,
                content_type_raw,
                raw_body,
                file_field_hints=hints_lower,
                lowercase_field_names=lowercase_field_names,
                max_file_bytes=max_file_bytes,
                max_total_bytes=aggregate_file_limit,
                max_files=max_files,
            )

        form_fields: dict[str, list[str]] = {}
        form_files: list[ParsedUpload] = []
        total_file_bytes = 0
        opened_uploads: list[Any] = []
        items = list(form.multi_items())
        for _, val in items:
            if hasattr(val, "read"):
                opened_uploads.append(val)

        try:
            for raw_key, val in items:
                key = str(raw_key).lower() if lowercase_field_names else str(raw_key)
                if hasattr(val, "read"):
                    filename = str(getattr(val, "filename", "") or "")
                    upload_ct = str(getattr(val, "content_type", "") or "")
                    if filename and len(form_files) >= max_files:
                        raise HTTPException(
                            status_code=400,
                            detail=f"Too many uploaded files (maximum {max_files}).",
                        )
                    remaining = aggregate_file_limit - total_file_bytes
                    if remaining < 0:
                        raise HTTPException(
                            status_code=413,
                            detail=_limit_detail("Total upload payload", aggregate_file_limit),
                        )
                    per_read_cap = min(max_file_bytes, remaining)
                    data = await read_upload_capped(val, per_read_cap)
                    if not filename and not data:
                        continue
                    if len(form_files) >= max_files:
                        raise HTTPException(
                            status_code=400,
                            detail=f"Too many uploaded files (maximum {max_files}).",
                        )
                    total_file_bytes += len(data)
                    form_files.append(
                        ParsedUpload(
                            field_name=key,
                            filename=filename,
                            content_type=upload_ct,
                            data=data,
                        )
                    )
                else:
                    form_fields.setdefault(key, []).append(str(val))
            return ParsedFormRequest(fields=form_fields, files=form_files)
        finally:
            close_form = getattr(form, "close", None)
            if callable(close_form):
                try:
                    res = close_form()
                    if inspect.isawaitable(res):
                        await res
                except Exception:
                    pass
            for up in opened_uploads:
                await _close_upload_safely(up)

    raise HTTPException(
        status_code=415,
        detail="Unsupported Content-Type. Send application/json or multipart/form-data.",
    )


def _init_pil_pixel_limit(image_mod: Any, *, max_pixels: int = MAX_IMAGE_PIXELS) -> None:
    """Idempotently configure ``PIL.Image.MAX_IMAGE_PIXELS`` once under a lock."""
    with _PIL_LOCK:
        if image_mod in _PIL_LIMIT_INITIALIZED:
            return
        current = getattr(image_mod, "MAX_IMAGE_PIXELS", None)
        if current is None or (isinstance(current, int) and current > max_pixels):
            image_mod.MAX_IMAGE_PIXELS = max_pixels
        _PIL_LIMIT_INITIALIZED.add(image_mod)


def _ensure_heif_registered() -> None:
    pillow_heif: Any = __import__("pillow_heif")
    with _PIL_LOCK:
        if pillow_heif in _HEIF_REGISTERED_MODS:
            return
        pillow_heif.register_heif_opener()
        _HEIF_REGISTERED_MODS.add(pillow_heif)


def sanitize_filename(
    original: str,
    *,
    allowed_extensions: Collection[str] = DEFAULT_ALLOWED_EXTENSIONS,
) -> tuple[str, str]:
    base = Path(original or "upload").name
    ext = Path(base).suffix.lower()
    if ext not in allowed_extensions:
        raise UploadError(f"Unsupported file type '{ext or '(none)'}'.")
    stem = Path(base).stem
    clean_stem = SAFE_CHAR_RE.sub("-", stem).strip(".-_")[:80] or "file"
    return clean_stem, ext


def process_image_bytes(
    raw: bytes,
    ext: str,
    *,
    max_edge: int = MAX_IMAGE_EDGE,
    max_pixels: int = MAX_IMAGE_PIXELS,
) -> tuple[bytes, str, str]:
    try:
        pil_mod: Any = __import__("PIL", fromlist=("Image", "ImageOps"))
        Image, ImageOps = pil_mod.Image, pil_mod.ImageOps
    except ImportError as exc:
        if ext in CONVERT_TO_JPEG:
            raise UploadError(
                "HEIC/HEIF conversion is unavailable on this server. "
                "Please upload PNG, JPEG, WebP, GIF, or PDF."
            ) from exc
        mime = mimetypes.guess_type(f"x{ext}")[0] or "application/octet-stream"
        return raw, ext, mime

    if ext in CONVERT_TO_JPEG:
        try:
            _ensure_heif_registered()
        except ImportError as exc:
            raise UploadError(
                "HEIC/HEIF conversion is unavailable on this server. "
                "Please upload PNG, JPEG, WebP, GIF, or PDF."
            ) from exc

    _init_pil_pixel_limit(Image)
    bomb_err = getattr(Image, "DecompressionBombError", None)
    try:
        with Image.open(BytesIO(raw)) as img:
            w, h = img.size
            if max_pixels > 0 and (w * h) > max_pixels:
                raise UploadError(
                    f"Image dimensions ({w}x{h}) exceed the {max_pixels:,} pixel limit."
                )
            img = ImageOps.exif_transpose(img)
            w, h = img.size
            needs_resize = max_edge > 0 and max(w, h) > max_edge
            if needs_resize:
                resampling = getattr(Image, "Resampling", None)
                lanczos = getattr(resampling, "LANCZOS", getattr(Image, "LANCZOS", 1))
                img.thumbnail((max_edge, max_edge), lanczos)

            if ext in CONVERT_TO_JPEG or (ext in {".jpg", ".jpeg"} and needs_resize):
                rgb = img.convert("RGB")
                buf = BytesIO()
                rgb.save(buf, format="JPEG", quality=88, optimize=True)
                return buf.getvalue(), ".jpg", "image/jpeg"

            if needs_resize and ext == ".png":
                buf = BytesIO()
                img.save(buf, format="PNG", optimize=True)
                return buf.getvalue(), ".png", "image/png"

            if needs_resize and ext == ".webp":
                buf = BytesIO()
                img.save(buf, format="WEBP", quality=88)
                return buf.getvalue(), ".webp", "image/webp"
    except UploadError:
        raise
    except Exception as exc:
        if bomb_err is not None and isinstance(exc, bomb_err):
            raise UploadError("Image exceeds the maximum pixel safety limit.") from exc
        raise

    mime = mimetypes.guess_type(f"x{ext}")[0] or "application/octet-stream"
    return raw, ext, mime


def save_upload_file(
    base_dir: Path,
    original_name: str,
    raw: bytes,
    *,
    subdir: str = "uploads",
    allowed_extensions: Collection[str] = DEFAULT_ALLOWED_EXTENSIONS,
    max_bytes: int = MAX_UPLOAD_BYTES,
    max_edge: int = MAX_IMAGE_EDGE,
    file_mode: int = 0o600,
) -> tuple[str, str, int]:
    """Validate, optionally EXIF-transpose/resize/HEIC-convert, and store an uploaded file."""
    if not raw:
        raise UploadError("Uploaded file is empty.")
    if len(raw) > max_bytes:
        limit_mib = max(1, round(max_bytes / (1024 * 1024)))
        raise UploadError(f"File exceeds the {limit_mib} MiB upload limit.")

    stem, ext = sanitize_filename(original_name, allowed_extensions=allowed_extensions)
    if ext in CONVERT_TO_JPEG or ext in RESIZEABLE_IMAGES:
        try:
            payload, out_ext, mime = process_image_bytes(raw, ext, max_edge=max_edge)
        except UploadError:
            raise
        except Exception as exc:
            raise UploadError("Could not read image file.") from exc
    else:
        payload = raw
        out_ext = ext
        mime = mimetypes.guess_type(f"x{ext}")[0] or "application/octet-stream"

    uploads_dir = base_dir / subdir if subdir else base_dir
    uploads_dir.mkdir(parents=True, exist_ok=True)

    candidate = f"{stem}{out_ext}"
    counter = 2
    while (uploads_dir / candidate).exists():
        candidate = f"{stem}-{counter}{out_ext}"
        counter += 1

    target = uploads_dir / candidate
    target.write_bytes(payload)
    try:
        os.chmod(target, file_mode)
    except OSError:
        pass
    return candidate, mime, len(payload)


__all__ = [
    "CONVERT_TO_JPEG",
    "DEFAULT_ALLOWED_EXTENSIONS",
    "DEFAULT_FILE_FIELD_HINTS",
    "DEFAULT_MAX_FILES",
    "MAX_IMAGE_EDGE",
    "MAX_IMAGE_PIXELS",
    "MAX_UPLOAD_BYTES",
    "ParsedFormRequest",
    "ParsedUpload",
    "RESIZEABLE_IMAGES",
    "SAFE_CHAR_RE",
    "UPLOAD_READ_CHUNK_BYTES",
    "UploadError",
    "parse_multipart_or_json",
    "process_image_bytes",
    "read_request_body_capped",
    "read_upload_capped",
    "sanitize_filename",
    "save_upload_file",
]
