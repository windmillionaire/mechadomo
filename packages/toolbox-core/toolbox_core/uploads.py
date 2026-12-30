"""Shared sanitized file upload & HEIC/EXIF/resize helper for Personal Toolbox apps."""

from __future__ import annotations

import mimetypes
import os
import re
import threading
import weakref
from collections.abc import Collection
from io import BytesIO
from pathlib import Path
from typing import Any

_PIL_LOCK = threading.Lock()
_PIL_LIMIT_INITIALIZED: weakref.WeakSet[Any] = weakref.WeakSet()
_HEIF_REGISTERED_MODS: weakref.WeakSet[Any] = weakref.WeakSet()

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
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
    "MAX_IMAGE_EDGE",
    "MAX_IMAGE_PIXELS",
    "MAX_UPLOAD_BYTES",
    "RESIZEABLE_IMAGES",
    "SAFE_CHAR_RE",
    "UploadError",
    "process_image_bytes",
    "sanitize_filename",
    "save_upload_file",
]
