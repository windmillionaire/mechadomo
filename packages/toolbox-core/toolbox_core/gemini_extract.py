"""Shared multimodal Gemini structured JSON extraction helpers for Personal Toolbox apps."""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
import logging
import mimetypes
import os
import re
import time
from collections.abc import Callable, Mapping
from io import BytesIO
from pathlib import Path
from typing import Any

import requests
from fastapi import Depends, FastAPI, HTTPException, Request

from toolbox_core.uploads import _init_pil_pixel_limit

logger = logging.getLogger("toolbox_core.gemini_extract")

DEFAULT_GEMINI_MODEL = "gemini-helium"
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
DEFAULT_MAX_MEDIA_BYTES = 12 * 1024 * 1024
DEFAULT_MAX_IMAGE_DIM = 2048
DEFAULT_MAX_IMAGE_PIXELS = 25_000_000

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
    "DEFAULT_MAX_IMAGE_PIXELS",
    "DEFAULT_MAX_MEDIA_BYTES",
    "EXT_TO_MIME",
    "ExtractionError",
    "GEMINI_API_BASE",
    "HEIC_MIMES",
    "SUPPORTED_MEDIA_MIMES",
    "extract_structured_json",
    "extract_structured_json_with_usage",
    "prepare_media_part",
    "register_extract_endpoint",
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
    max_pixels: int = DEFAULT_MAX_IMAGE_PIXELS,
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
            pillow_heif: Any = __import__("pillow_heif")
            pil_mod: Any = __import__("PIL", fromlist=("Image", "ImageOps"))
            Image, ImageOps = pil_mod.Image, pil_mod.ImageOps

            pillow_heif.register_heif_opener()
        except ImportError as exc:
            raise ExtractionError(
                "HEIC/HEIF conversion is unavailable on this server. "
                "Please upload PNG, JPEG, WebP, GIF, or PDF.",
                status_code=400,
            ) from exc

        _init_pil_pixel_limit(Image, max_pixels=DEFAULT_MAX_IMAGE_PIXELS)
        bomb_err = getattr(Image, "DecompressionBombError", None)
        try:
            with Image.open(BytesIO(file_bytes)) as img:
                w, h = img.size
                if max_pixels > 0 and (w * h) > max_pixels:
                    raise ExtractionError(
                        f"Image dimensions ({w}x{h}) exceed the {max_pixels:,} pixel limit.",
                        status_code=400,
                    )
                transposed = ImageOps.exif_transpose(img)
                if max_image_dim > 0 and max(transposed.size) > max_image_dim:
                    transposed.thumbnail((max_image_dim, max_image_dim), _pil_lanczos(Image))
                buf = BytesIO()
                transposed.convert("RGB").save(buf, format="JPEG", quality=88, optimize=True)
                prepared_bytes = buf.getvalue()
                final_mime = "image/jpeg"
        except ExtractionError:
            raise
        except Exception as exc:
            if bomb_err is not None and isinstance(exc, bomb_err):
                raise ExtractionError("Image exceeds the maximum pixel safety limit.", status_code=400) from exc
            raise ExtractionError("Could not decode HEIC/HEIF image.", status_code=400) from exc

    elif resolved_mime not in SUPPORTED_MEDIA_MIMES:
        raise ExtractionError(
            f"Unsupported file type '{resolved_mime or 'unknown'}'. "
            "Use PNG, JPEG, WebP, GIF, HEIC, or PDF.",
            status_code=400,
        )

    elif resolved_mime in _RESIZABLE_IMAGE_MIMES:
        try:
            pil_mod: Any = __import__("PIL", fromlist=("Image", "ImageOps"))
            Image, ImageOps = pil_mod.Image, pil_mod.ImageOps
            _init_pil_pixel_limit(Image, max_pixels=DEFAULT_MAX_IMAGE_PIXELS)
            bomb_err = getattr(Image, "DecompressionBombError", None)
            try:
                with Image.open(BytesIO(file_bytes)) as img:
                    w, h = img.size
                    if max_pixels > 0 and (w * h) > max_pixels:
                        raise ExtractionError(
                            f"Image dimensions ({w}x{h}) exceed the {max_pixels:,} pixel limit.",
                            status_code=400,
                        )
                    if max_image_dim > 0:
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
            except ExtractionError:
                raise
            except Exception as exc:
                if bomb_err is not None and isinstance(exc, bomb_err):
                    raise ExtractionError("Image exceeds the maximum pixel safety limit.", status_code=400) from exc
                raise
        except ImportError:
            pass
        except ExtractionError:
            raise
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
    session: Any = None,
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

    poster = session.post if session is not None else requests.post
    for attempt in range(attempts):
        try:
            resp = poster(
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


def _normalize_usage_meta(body: Any) -> dict[str, int]:
    if not isinstance(body, Mapping):
        return {}
    meta = body.get("usageMetadata")
    if not isinstance(meta, Mapping):
        return {}
    in_tok = int(meta.get("promptTokenCount") or 0)
    out_tok = int(meta.get("candidatesTokenCount") or 0)
    cached_tok = int(meta.get("cachedContentTokenCount") or 0)
    total_tok = int(meta.get("totalTokenCount") or (in_tok + out_tok))
    if not (in_tok or out_tok or cached_tok or total_tok):
        return {}
    return {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cached_tokens": cached_tok,
        "total_tokens": total_tok,
    }


def extract_structured_json_with_usage(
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
    session: requests.Session | None = None,
) -> tuple[dict[str, Any], dict[str, int]]:
    """Same as :func:`extract_structured_json`, returning ``(parsed_dict, usage_dict)``."""
    usage_holder: dict[str, int] = {}

    class _CapturingSession:
        def post(self, *args: Any, **kwargs: Any) -> requests.Response:
            poster = session.post if session is not None else requests.post
            resp = poster(*args, **kwargs)
            if getattr(resp, "ok", False):
                try:
                    usage_holder.update(_normalize_usage_meta(resp.json()))
                except Exception:
                    pass
            return resp

    parsed = extract_structured_json(
        api_key=api_key,
        system_prompt=system_prompt,
        response_schema=response_schema,
        text=text,
        media_bytes=media_bytes,
        mime_type=mime_type,
        filename=filename,
        model=model,
        timeout=timeout,
        temperature=temperature,
        max_bytes=max_bytes,
        max_image_dim=max_image_dim,
        thinking_level=thinking_level,
        max_retries=max_retries,
        session=_CapturingSession(),  # type: ignore[arg-type]
    )
    return parsed, usage_holder


async def _read_request_body_capped(request: Request, max_total_bytes: int) -> bytes:
    """Read request body incrementally while enforcing a hard byte ceiling before buffering."""
    cl_header = (request.headers.get("content-length") or "").strip()
    if cl_header.isdigit() and int(cl_header) > max_total_bytes:
        limit_mib = max(1, round(max_total_bytes / (1024 * 1024)))
        raise HTTPException(status_code=413, detail=f"Request payload exceeds {limit_mib} MiB limit.")
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > max_total_bytes:
            limit_mib = max(1, round(max_total_bytes / (1024 * 1024)))
            raise HTTPException(status_code=413, detail=f"Request payload exceeds {limit_mib} MiB limit.")
        chunks.append(chunk)
    return b"".join(chunks)


async def _read_upload_capped(upload: Any, max_bytes: int) -> bytes:
    """Read an UploadFile in chunks so oversized uploads fail fast with HTTP 413."""
    buf = bytearray()
    while True:
        chunk = await upload.read(256 * 1024)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > max_bytes:
            limit_mib = max(1, round(max_bytes / (1024 * 1024)))
            raise HTTPException(
                status_code=413,
                detail=f"File is too large for extraction ({limit_mib} MiB max).",
            )
    return bytes(buf)


def _call_with_optional_user(fn: Callable[..., Any], *args: Any) -> Any:
    sig = inspect.signature(fn)
    params = list(sig.parameters.values())
    positional = [
        p
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
    if has_varargs:
        return fn(*args)
    return fn(*args[: len(positional)])


async def _parse_multipart_stdlib(request: Request, *, max_bytes: int = DEFAULT_MAX_MEDIA_BYTES) -> tuple[str, str, bytes | None, str, str]:
    """Stdlib multipart/form-data fallback when ``python-multipart`` is not installed."""
    from email.parser import BytesParser
    from email.policy import default as email_default_policy

    raw_body = await _read_request_body_capped(request, max_bytes + 512 * 1024)
    content_type = request.headers.get("content-type") or ""
    header_bytes = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1")
    msg = BytesParser(policy=email_default_policy).parsebytes(header_bytes + raw_body)

    text = ""
    url = ""
    media_bytes: bytes | None = None
    mime_type = ""
    filename = ""
    if msg.is_multipart():
        for part in msg.iter_parts():
            raw_disp_name = part.get_param("name", header="content-disposition")
            if isinstance(raw_disp_name, tuple):
                raw_disp_name = raw_disp_name[2]
            disp_name = raw_disp_name.strip().lower() if isinstance(raw_disp_name, str) else ""
            part_filename = part.get_filename() or ""
            raw_payload = part.get_payload(decode=True)
            payload = raw_payload if isinstance(raw_payload, bytes) else b""
            if part_filename or disp_name in {"file", "image", "media"}:
                if media_bytes is None and payload:
                    media_bytes = payload
                    mime_type = part.get_content_type() or ""
                    filename = part_filename
            elif disp_name == "text":
                text = payload.decode("utf-8", errors="replace").strip()
            elif disp_name == "url":
                url = payload.decode("utf-8", errors="replace").strip()
    return text, url, media_bytes, mime_type, filename


async def _parse_extract_request(
    request: Request,
    *,
    max_bytes: int,
) -> tuple[str, bytes | None, str, str]:
    content_type = (request.headers.get("content-type") or "").lower()
    text = ""
    url = ""
    media_bytes: bytes | None = None
    mime_type = ""
    filename = ""

    if "application/json" in content_type or not content_type:
        # Base64 expands binary payload by ~4/3; cap total JSON envelope before parsing.
        raw_json_bytes = await _read_request_body_capped(request, int(max_bytes * 1.45) + 512 * 1024)
        try:
            body = json.loads(raw_json_bytes.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON request body.") from exc
        if not isinstance(body, Mapping):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object.")
        text = str(body.get("text") or "").strip()
        url = str(body.get("url") or "").strip()
        raw_b64 = body.get("media_base64")
        if isinstance(raw_b64, str) and raw_b64.strip():
            try:
                media_bytes = base64.b64decode(raw_b64.strip(), validate=True)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid base64 media payload.") from exc
            mime_type = str(body.get("mime_type") or "").strip()
            filename = str(body.get("filename") or "").strip()
    elif "multipart/form-data" in content_type or "application/x-www-form-urlencoded" in content_type:
        cl_header = (request.headers.get("content-length") or "").strip()
        if cl_header.isdigit() and int(cl_header) > max_bytes + 1024 * 1024:
            limit_mib = max(1, round(max_bytes / (1024 * 1024)))
            raise HTTPException(
                status_code=413,
                detail=f"File is too large for extraction ({limit_mib} MiB max).",
            )
        try:
            form = await request.form()
            text = str(form.get("text") or "").strip()
            url = str(form.get("url") or "").strip()
            upload = form.get("file") or form.get("image") or form.get("media")
            if upload is not None and hasattr(upload, "read"):
                media_bytes = await _read_upload_capped(upload, max_bytes)
                mime_type = str(getattr(upload, "content_type", "") or "")
                filename = str(getattr(upload, "filename", "") or "")
        except (RuntimeError, AssertionError) as exc:
            if "python-multipart" in str(exc):
                if "multipart/form-data" in content_type:
                    text, url, media_bytes, mime_type, filename = await _parse_multipart_stdlib(
                        request,
                        max_bytes=max_bytes,
                    )
                else:
                    from urllib.parse import parse_qs

                    raw_qs = (await _read_request_body_capped(request, 256 * 1024)).decode("utf-8", errors="replace")
                    parsed_qs = parse_qs(raw_qs, keep_blank_values=False)
                    text = (parsed_qs.get("text") or [""])[0].strip()
                    url = (parsed_qs.get("url") or [""])[0].strip()
            else:
                raise HTTPException(status_code=400, detail="Could not parse form payload.") from exc
    else:
        raise HTTPException(
            status_code=415,
            detail="Unsupported Content-Type. Send application/json or multipart/form-data.",
        )

    if media_bytes is not None and len(media_bytes) > max_bytes:
        limit_mib = max(1, round(max_bytes / (1024 * 1024)))
        raise HTTPException(
            status_code=413,
            detail=f"File is too large for extraction ({limit_mib} MiB max).",
        )

    if url:
        if not url.lower().startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="URL must start with http:// or https://.")
        text = f"{text}\n\nReference URL: {url}".strip() if text else f"Reference URL: {url}"

    if not text and not media_bytes:
        raise HTTPException(
            status_code=400,
            detail="Provide text, a URL, or an image/PDF to extract.",
        )

    return text, media_bytes, mime_type, filename


def register_extract_endpoint(
    app: FastAPI,
    path: str,
    *,
    schema: dict[str, Any],
    system_prompt: str | Callable[..., str],
    get_current_user: Callable[..., Any],
    model: str | Callable[[], str] | None = None,
    postprocess: Callable[..., dict[str, Any]] | None = None,
    api_key: str | None = None,
    api_key_getter: Callable[[], str] | None = None,
    timeout: float = 45.0,
    temperature: float = 0.1,
    max_bytes: int = DEFAULT_MAX_MEDIA_BYTES,
    max_image_dim: int = DEFAULT_MAX_IMAGE_DIM,
    thinking_level: str | None = "LOW",
    max_retries: int = 1,
) -> Callable[..., Any]:
    """Register a standard multimodal ``🤖 Autofill | Manual`` extraction route on ``app``.

    Accepts either ``application/json`` (``{text, url}``) or ``multipart/form-data``
    (``file``/``image``/``media`` plus optional ``text``/``url``), delegates media conversion
    (EXIF/HEIC/PDF) and structured JSON extraction to :func:`extract_structured_json`, and
    returns ``{"ok": True, "fields": {...}, "warnings": [...], "model": "..."}``.
    """

    user_dep = Depends(get_current_user)

    @app.post(path)
    async def _extract_endpoint(
        request: Request,
        user: Any = user_dep,
    ) -> dict[str, Any]:
        if user is None:
            raise HTTPException(status_code=401, detail="Sign in required.")

        text, media_bytes, mime_type, filename = await _parse_extract_request(
            request,
            max_bytes=max_bytes,
        )

        resolved_key = (
            str(api_key_getter() or "").strip()
            if callable(api_key_getter)
            else ((api_key or "").strip() or os.environ.get("GEMINI_API_KEY", "").strip())
        )
        resolved_model = (
            str(model() or "").strip()
            if callable(model)
            else ((model or "").strip() or DEFAULT_GEMINI_MODEL)
        )
        resolved_prompt = (
            str(_call_with_optional_user(system_prompt, user) or "")
            if callable(system_prompt)
            else str(system_prompt)
        )

        try:
            raw_fields = await asyncio.to_thread(
                extract_structured_json,
                api_key=resolved_key,
                system_prompt=resolved_prompt,
                response_schema=schema,
                text=text,
                media_bytes=media_bytes,
                mime_type=mime_type,
                filename=filename,
                model=resolved_model,
                timeout=timeout,
                temperature=temperature,
                max_bytes=max_bytes,
                max_image_dim=max_image_dim,
                thinking_level=thinking_level,
                max_retries=max_retries,
            )
        except ExtractionError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

        warnings: list[str] = []
        fields: dict[str, Any] = dict(raw_fields)
        if postprocess is not None:
            processed = _call_with_optional_user(postprocess, raw_fields, user)
            if isinstance(processed, Mapping):
                if (
                    isinstance(processed.get("fields"), Mapping)
                    and set(processed.keys()).issubset({"ok", "fields", "warnings", "redactions", "model"})
                ):
                    fields = dict(processed["fields"])
                    raw_warnings = processed.get("warnings")
                    if isinstance(raw_warnings, list):
                        warnings = [str(w) for w in raw_warnings if str(w).strip()]
                else:
                    fields = dict(processed)

        return {
            "ok": True,
            "fields": fields,
            "warnings": warnings,
            "model": resolved_model,
        }

    return _extract_endpoint
