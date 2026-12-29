from __future__ import annotations

from pathlib import Path

from toolbox_core.uploads import (
    CONVERT_TO_JPEG,
    MAX_IMAGE_EDGE,
    MAX_UPLOAD_BYTES,
    RESIZEABLE_IMAGES,
    SAFE_CHAR_RE,
    UploadError,
    process_image_bytes,
    save_upload_file,
)
from toolbox_core.uploads import sanitize_filename as _core_sanitize_filename

ALLOWED_EXTENSIONS = frozenset({
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif",
    ".pdf", ".txt", ".md", ".csv", ".tsv", ".json", ".ics",
})


def sanitize_filename(original: str) -> tuple[str, str]:
    return _core_sanitize_filename(original, allowed_extensions=ALLOWED_EXTENSIONS)


def _process_image(raw: bytes, ext: str) -> tuple[bytes, str, str]:
    return process_image_bytes(raw, ext, max_edge=MAX_IMAGE_EDGE)


def save_upload(trip_dir: Path, original_name: str, raw: bytes) -> tuple[str, str, int]:
    return save_upload_file(
        trip_dir,
        original_name,
        raw,
        subdir="uploads",
        allowed_extensions=ALLOWED_EXTENSIONS,
        max_bytes=MAX_UPLOAD_BYTES,
        max_edge=MAX_IMAGE_EDGE,
    )


__all__ = [
    "ALLOWED_EXTENSIONS",
    "CONVERT_TO_JPEG",
    "MAX_IMAGE_EDGE",
    "MAX_UPLOAD_BYTES",
    "RESIZEABLE_IMAGES",
    "SAFE_CHAR_RE",
    "UploadError",
    "_process_image",
    "sanitize_filename",
    "save_upload",
]
