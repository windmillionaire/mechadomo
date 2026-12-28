"""Shared multimodal Gemini structured JSON extraction helpers for Personal Toolbox apps."""

from __future__ import annotations

import base64
import json
import logging
import mimetypes
import re
import time
from io import BytesIO
from pathlib import Path
from typing import Any

import requests

logger = logging.getLogger("toolbox_core.gemini_extract")

DEFAULT_GEMINI_MODEL = "gemini-helium"
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_MAX_MEDIA_BYTES = 12 * 1024 * 1024
DEFAULT_MAX_IMAGE_DIM = 2048

SUPPORTED_MEDIA_MIMES: frozenset[str] = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/gif",
        "application/pdf",
    }
)

HEIC_MIMES: frozenset[str] = frozenset(
    {
        "image/heic",
        "image/heif",
    }
)

EXT_TO_MIME: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".pdf": "application/pdf",
    ".heic": "image/heic",
    ".heif": "image/heif",
}

_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})
_RESIZABLE_IMAGE_MIMES: frozenset[str] = frozenset({"image/jpeg", "image/png", "image/webp"})
_CODE_FENCE_START_RE = re.compile(r"^```(?:json)?\s*", re.IGNORECASE)
_CODE_FENCE_END_RE = re.compile(r"\s*```$")

__all__ = [
    "DEFAULT_GEMINI_MODEL",
    "DEFAULT_MAX_IMAGE_DIM",
    "DEFAULT_MAX_MEDIA_BYTES",
    "EXT_TO_MIME",
    "ExtractionError",
    "GEMINI_API_BASE",
    "HEIC_MIMES",
    "SUPPORTED_MEDIA_MIMES",
    "extract_structured_json",
    "prepare_media_part",
    "resolve_media_mime",
]


class ExtractionError(RuntimeError):
    """Raised when media preparation or Gemini structured extraction fails."""

    def __init__(self, message: str, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def resolve_media_mime(mime_type: str, filename: str = "") -> str:
    """Resolve and normalize an uploaded file's MIME type from Content-Type and filename."""
    clean = (mime_type or "").split(";")[0].strip().lower()
    if clean in {"image/jpg", "image/pjpeg"}:
        clean = "image/jpeg"
    if clean in SUPPORTED_MEDIA_MIMES or clean in HEIC_MIMES:
        return clean

    ext = Path(filename or "").suffix.lower()
    if ext in EXT_TO_MIME:
        return EXT_TO_MIME[ext]

    guessed = (mimetypes.guess_type(filename or "")[0] or "").lower()
    if guessed in {"image/jpg", "image/pjpeg"}:
        guessed = "image/jpeg"
    return guessed or clean


def _pil_lanczos(image_mod: Any) -> Any:
    resampling = getattr(image_mod, "Resampling", None)
    if resampling is not None and hasattr(resampling, "LANCZOS"):
        return resampling.LANCZOS
    return getattr(image_mod, "LANCZOS", 1)


def prepare_media_part(
    file_bytes: bytes,
    mime_type: str,
    filename: str = "",
    *,
    max_bytes: int = DEFAULT_MAX_MEDIA_BYTES,
    max_image_dim: int = DEFAULT_MAX_IMAGE_DIM,
) -> tuple[dict[str, Any], str]:
    """Validate, convert (HEIC -> JPEG), optionally resize, and base64-encode media for Gemini.

    Supports PNG, JPEG, WebP, GIF, HEIC/HEIF (when ``pillow`` and ``pillow-heif`` are installed),
    and ``application/pdf``. Returns ``({"inline_data": {"mime_type": ..., "data": ...}}, mime)``.
    """
    if not file_bytes:
        raise ExtractionError("Uploaded file is empty.", status_code=400)
    if len(file_bytes) > max_bytes:
        limit_mib = max(1, round(max_bytes / (1024 * 1024)))
        raise ExtractionError(
            f"File is too large for extraction ({limit_mib} MiB max).",
            status_code=413,
        )

    resolved_mime = resolve_media_mime(mime_type, filename)
    prepared_bytes = file_bytes
    final_mime = resolved_mime

    if resolved_mime in HEIC_MIMES:
        try:
            import pillow_heif  # type: ignore[import-not-found]
            from PIL import Image, ImageOps  # type: ignore[import-not-found]

            pillow_heif.register_heif_opener()
        except ImportError as exc:
            raise ExtractionError(
                "HEIC/HEIF conversion is unavailable on this server. "
                "Please upload PNG, JPEG, WebP, GIF, or PDF.",
                status_code=400,
            ) from exc

        try:
            with Image.open(BytesIO(file_bytes)) as img:
                transposed = ImageOps.exif_transpose(img)
                if max_image_dim > 0 and max(transposed.size) > max_image_dim:
                    transposed.thumbnail((max_image_dim, max_image_dim), _pil_lanczos(Image))
                buf = BytesIO()
                transposed.convert("RGB").save(buf, format="JPEG", quality=88, optimize=True)
                prepared_bytes = buf.getvalue()
                final_mime = "image/jpeg"
        except Exception as exc:
            raise ExtractionError("Could not decode HEIC/HEIF image.", status_code=400) from exc

    elif resolved_mime not in SUPPORTED_MEDIA_MIMES:
        raise ExtractionError(
            f"Unsupported file type '{resolved_mime or 'unknown'}'. "
            "Use PNG, JPEG, WebP, GIF, HEIC, or PDF.",
            status_code=400,
        )

    elif resolved_mime in _RESIZABLE_IMAGE_MIMES and max_image_dim > 0:
        try:
            from PIL import Image, ImageOps  # type: ignore[import-not-found]

            with Image.open(BytesIO(file_bytes)) as img:
                transposed = ImageOps.exif_transpose(img)
                if max(transposed.size) > max_image_dim:
                    transposed.thumbnail((max_image_dim, max_image_dim), _pil_lanczos(Image))
                    buf = BytesIO()
                    if resolved_mime == "image/png":
                        transposed.save(buf, format="PNG", optimize=True)
                    elif resolved_mime == "image/webp":
                        transposed.save(buf, format="WEBP", quality=88)
                    else:
                        transposed.convert("RGB").save(buf, format="JPEG", quality=88, optimize=True)
                    prepared_bytes = buf.getvalue()
        except ImportError:
            pass
        except Exception:
            logger.debug("Optional Pillow resize skipped for media payload.", exc_info=True)

    encoded = base64.b64encode(prepared_bytes).decode("ascii")
    part: dict[str, Any] = {
        "inline_data": {
            "mime_type": final_mime,
            "data": encoded,
        }
    }
    return part, final_mime


def _extract_response_json_dict(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise ExtractionError("Gemini returned an invalid response envelope.", status_code=502)

    candidates = body.get("candidates") or []
    parts = (
        ((candidates[0].get("content") or {}).get("parts") or [])
        if candidates and isinstance(candidates[0], dict)
        else []
    )
    text_part = ""
    for part in parts:
        if not isinstance(part, dict) or part.get("thought"):
            continue
        raw_text = part.get("text")
        if isinstance(raw_text, str) and raw_text.strip():
            text_part = raw_text.strip()
            break

    if not text_part:
        raise ExtractionError("Gemini returned an empty extraction response.", status_code=502)

    cleaned = text_part
    if cleaned.startswith("```"):
        cleaned = _CODE_FENCE_START_RE.sub("", cleaned)
        cleaned = _CODE_FENCE_END_RE.sub("", cleaned).strip()

    try:
        parsed = json.loads(cleaned)
    except ValueError as exc:
        raise ExtractionError(
            "Could not parse structured JSON from Gemini response.",
            status_code=502,
        ) from exc

    if not isinstance(parsed, dict):
        raise ExtractionError(
            "Gemini returned a non-object JSON payload.",
            status_code=502,
        )
    return parsed


def _error_detail_from_response(resp: requests.Response) -> str:
    try:
        err_obj = resp.json().get("error") or {}
        if isinstance(err_obj, dict):
            detail = str(err_obj.get("message") or "").strip()
            if detail:
                return detail
    except ValueError:
        pass
    return (resp.text or "").strip()[:200]


def _status_code_for_upstream(upstream_status: int) -> int:
    if upstream_status == 429:
        return 429
    if upstream_status >= 500 or upstream_status in {401, 403}:
        return 502
    return 400


def extract_structured_json(
    *,
    api_key: str,
    system_prompt: str,
    response_schema: dict[str, Any],
    text: str = "",
    media_bytes: bytes | None = None,
    mime_type: str = "",
    filename: str = "",
    model: str = DEFAULT_GEMINI_MODEL,
    timeout: float = 45.0,
    temperature: float = 0.1,
    max_bytes: int = DEFAULT_MAX_MEDIA_BYTES,
    max_image_dim: int = DEFAULT_MAX_IMAGE_DIM,
    thinking_level: str | None = "LOW",
    max_retries: int = 1,
    retry_backoff: float = 0.25,
) -> dict[str, Any]:
    """Call Gemini REST ``generateContent`` with text and/or image/PDF and return parsed JSON.

    Raises ``ExtractionError`` (with an HTTP-friendly ``status_code``) when inputs are empty,
    ``api_key`` is missing, media validation fails, the upstream call fails, or the response
    cannot be parsed as a JSON object.
    """
    clean_key = (api_key or "").strip()
    if not clean_key:
        raise ExtractionError(
            "GEMINI_API_KEY is not configured on the server.",
            status_code=503,
        )

    clean_text = (text or "").strip()
    has_media = media_bytes is not None and len(media_bytes) > 0
    if not has_media and not clean_text:
        raise ExtractionError(
            "Provide text or an image/PDF to extract.",
            status_code=400,
        )

    user_parts: list[dict[str, Any]] = []
    if has_media and media_bytes is not None:
        media_part, _ = prepare_media_part(
            media_bytes,
            mime_type,
            filename,
            max_bytes=max_bytes,
            max_image_dim=max_image_dim,
        )
        user_parts.append(media_part)

    if clean_text:
        user_parts.append({"text": clean_text})
    else:
        user_parts.append(
            {"text": "Extract the requested structured JSON from the attached media."}
        )

    generation_config: dict[str, Any] = {
        "responseMimeType": "application/json",
        "responseSchema": response_schema,
        "temperature": temperature,
    }
    if thinking_level:
        generation_config["thinkingConfig"] = {"thinkingLevel": thinking_level}

    payload: dict[str, Any] = {
        "contents": [
            {
                "role": "user",
                "parts": user_parts,
            }
        ],
        "generationConfig": generation_config,
    }
    clean_system = (system_prompt or "").strip()
    if clean_system:
        payload["systemInstruction"] = {"parts": [{"text": clean_system}]}

    clean_model = (model or DEFAULT_GEMINI_MODEL).strip()
    url = f"{GEMINI_API_BASE}/{clean_model}:generateContent"
    headers = {
        "x-goog-api-key": clean_key,
        "Content-Type": "application/json",
    }

    attempts = max(1, int(max_retries) + 1)
    resp: requests.Response | None = None
    last_exc: requests.RequestException | None = None

    for attempt in range(attempts):
        try:
            resp = requests.post(
                url,
                headers=headers,
                json=payload,
                timeout=timeout,
            )
            last_exc = None
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_exc = exc
            if attempt + 1 < attempts:
                if retry_backoff > 0:
                    time.sleep(retry_backoff * (attempt + 1))
                continue
            logger.warning("Gemini structured extraction request failed: %s", exc)
            raise ExtractionError(
                "Could not reach Gemini API right now. Please try again.",
                status_code=503,
            ) from exc
        except requests.RequestException as exc:
            logger.warning("Gemini structured extraction request error: %s", exc)
            raise ExtractionError(
                "Could not reach Gemini API right now. Please try again.",
                status_code=503,
            ) from exc

        if resp.status_code in _RETRYABLE_STATUS_CODES and attempt + 1 < attempts:
            if retry_backoff > 0:
                time.sleep(retry_backoff * (attempt + 1))
            continue
        break

    if resp is None:
        raise ExtractionError(
            "Could not reach Gemini API right now. Please try again.",
            status_code=503,
        ) from last_exc

    if not resp.ok:
        detail = _error_detail_from_response(resp)
        logger.warning("Gemini structured extraction returned HTTP %s: %s", resp.status_code, detail)
        raise ExtractionError(
            detail or f"Gemini extraction failed (HTTP {resp.status_code}).",
            status_code=_status_code_for_upstream(resp.status_code),
        )

    try:
        body = resp.json()
    except ValueError as exc:
        logger.warning("Gemini returned non-JSON HTTP response: %s", exc)
        raise ExtractionError(
            "Could not parse response from Gemini API.",
            status_code=502,
        ) from exc

    return _extract_response_json_dict(body)
