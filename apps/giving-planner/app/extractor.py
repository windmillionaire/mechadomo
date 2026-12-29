from __future__ import annotations

import logging
import re
import time
from datetime import date
from io import BytesIO
from typing import Any
from urllib.parse import urlparse

import requests

import toolbox_core.gemini_extract as _ge
from app.config import Settings
from app.db import format_ein, normalize_ein
from app.parsers import scrub_text
from toolbox_core.gemini_extract import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_MAX_MEDIA_BYTES,
    EXT_TO_MIME,
    GEMINI_API_BASE,
    HEIC_MIMES,
    SUPPORTED_MEDIA_MIMES,
    ExtractionError,
    prepare_media_part,
)

logger = logging.getLogger("giving_planner.extractor")

GEMINI_MODEL = DEFAULT_GEMINI_MODEL
MAX_EXTRACT_BYTES = DEFAULT_MAX_MEDIA_BYTES
MAX_IMAGE_EDGE = 2400
SUPPORTED_MIMES = SUPPORTED_MEDIA_MIMES

VALID_CHANNELS: frozenset[str] = frozenset({"daf", "direct", "employer_match"})
VALID_ASSET_KINDS: frozenset[str] = frozenset({"stock", "etf_fund", "cash", "other"})
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

__all__ = [
    "EXT_TO_MIME",
    "ExtractionError",
    "GEMINI_MODEL",
    "HEIC_MIMES",
    "MAX_EXTRACT_BYTES",
    "MAX_IMAGE_EDGE",
    "ORG_SCHEMA",
    "RECEIPT_SCHEMA",
    "SUPPORTED_MIMES",
    "extract_donation_receipt",
    "extract_org_profile",
    "extract_pdf_text_local",
]

RECEIPT_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "entry_kind": {"type": "STRING", "enum": ["grant", "contribution"]},
        "tx_date": {
            "type": "STRING",
            "description": "YYYY-MM-DD date of donation/grant/transfer, or empty string.",
        },
        "org_name": {
            "type": "STRING",
            "description": "Charity legal/display name (for grants), or empty string.",
        },
        "ein": {
            "type": "STRING",
            "description": "9-digit EIN if printed on receipt, or empty string.",
        },
        "amount_usd": {
            "type": "NUMBER",
            "nullable": True,
            "description": "Positive USD amount or Fair Market Value (FMV).",
        },
        "cost_basis_usd": {
            "type": "NUMBER",
            "nullable": True,
            "description": "Original cost basis in USD if listed for a DAF stock/ETF contribution, else null.",
        },
        "asset_kind": {
            "type": "STRING",
            "enum": ["stock", "etf_fund", "cash", "other"],
            "description": "Asset type for DAF contributions (stock, etf_fund, cash, or other).",
        },
        "channel": {"type": "STRING", "enum": ["daf", "direct", "employer_match"]},
        "designation": {
            "type": "STRING",
            "description": "Fund/purpose designation if listed.",
        },
        "symbol": {
            "type": "STRING",
            "description": "Ticker symbol if stock/ETF contribution, else empty.",
        },
        "shares": {
            "type": "NUMBER",
            "nullable": True,
            "description": "Share count if stock/ETF contribution.",
        },
        "memo": {
            "type": "STRING",
            "description": "Concise non-PII summary from receipt.",
        },
    },
    "required": [
        "entry_kind",
        "tx_date",
        "org_name",
        "ein",
        "asset_kind",
        "channel",
        "designation",
        "symbol",
        "memo",
    ],
}

ORG_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "name": {
            "type": "STRING",
            "description": "Official charity or nonprofit organization name.",
        },
        "ein": {
            "type": "STRING",
            "description": "9-digit US IRS EIN (XX-XXXXXXX) if shown or clearly known, else empty string.",
        },
        "website": {
            "type": "STRING",
            "description": "Official organization homepage URL (https://...), or empty string.",
        },
        "suggested_cause": {
            "type": "STRING",
            "description": "Best matching cause slug from the provided cause buckets, or short cause label if none match.",
        },
        "notes": {
            "type": "STRING",
            "description": "Concise 1-2 sentence non-PII mission or program summary from the input.",
        },
    },
    "required": ["name", "ein", "website", "suggested_cause", "notes"],
}


def extract_pdf_text_local(raw_bytes: bytes, *, max_pages: int = 40, max_chars: int = 100_000) -> str:
    """Extract readable text from an uploaded charity Annual Report or Form 990 PDF 100% locally."""
    try:
        from pypdf import PdfReader

        reader = PdfReader(BytesIO(raw_bytes))
        chunks: list[str] = []
        total = 0
        for idx, page in enumerate(reader.pages[:max_pages]):
            txt = (page.extract_text() or "").strip()
            if not txt:
                continue
            header = f"\n--- Page {idx + 1} ---\n"
            chunks.append(header + txt)
            total += len(header) + len(txt)
            if total >= max_chars:
                break
        return scrub_text("\n".join(chunks))[:max_chars]
    except Exception as exc:
        logger.warning("Local PDF text extraction failed: %s", exc)
        return ""


def _clean_iso_date(raw: Any) -> str:
    s = str(raw or "").strip()[:10]
    if not s or not _ISO_DATE_RE.match(s):
        return ""
    try:
        date.fromisoformat(s)
    except ValueError:
        return ""
    return s


def _clean_number(raw: Any, *, decimals: int = 2, allow_zero: bool = False) -> float | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        cleaned = re.sub(r"[^0-9.\-]", "", raw)
        if not cleaned:
            return None
        raw = cleaned
    try:
        val = abs(float(raw))
    except (TypeError, ValueError):
        return None
    if val < 0 or (val == 0 and not allow_zero):
        return None
    return round(val, decimals)


def _clean_website(raw: Any) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    if "://" not in s and re.match(r"^[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?:/.*)?$", s):
        s = f"https://{s}"
    try:
        parsed = urlparse(s)
    except ValueError:
        return ""
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return ""
    return s[:240]


def _extract_json_and_usage(
    *,
    api_key: str,
    system_prompt: str,
    response_schema: dict[str, Any],
    text: str = "",
    media_bytes: bytes | None = None,
    mime_type: str = "",
    filename: str = "",
    model: str = GEMINI_MODEL,
    timeout: float = 35.0,
    temperature: float = 0.1,
    max_bytes: int = MAX_EXTRACT_BYTES,
    max_image_dim: int = MAX_IMAGE_EDGE,
    thinking_level: str | None = "LOW",
    max_retries: int = 1,
    retry_backoff: float = 0.25,
) -> tuple[dict[str, Any], dict[str, int]]:
    """Call Gemini REST generateContent via ``toolbox_core.gemini_extract`` and capture token usage."""
    clean_key = (api_key or "").strip()
    if not clean_key:
        raise ExtractionError("GEMINI_API_KEY is not configured on the server.", status_code=503)

    clean_text = (text or "").strip()
    has_media = media_bytes is not None and len(media_bytes) > 0
    if not has_media and not clean_text:
        raise ExtractionError("Provide text or an image/PDF to extract.", status_code=400)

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
        user_parts.append({"text": "Extract the requested structured JSON from the attached media."})

    generation_config: dict[str, Any] = {
        "responseMimeType": "application/json",
        "responseSchema": response_schema,
        "temperature": temperature,
    }
    if thinking_level:
        generation_config["thinkingConfig"] = {"thinkingLevel": thinking_level}

    payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": user_parts}],
        "generationConfig": generation_config,
    }
    clean_system = (system_prompt or "").strip()
    if clean_system:
        payload["systemInstruction"] = {"parts": [{"text": clean_system}]}

    clean_model = (model or GEMINI_MODEL).strip()
    url = f"{GEMINI_API_BASE}/{clean_model}:generateContent"
    headers = {"x-goog-api-key": clean_key, "Content-Type": "application/json"}

    attempts = max(1, int(max_retries) + 1)
    resp: requests.Response | None = None
    last_exc: requests.RequestException | None = None
    for attempt in range(attempts):
        try:
            resp = _ge.requests.post(url, headers=headers, json=payload, timeout=timeout)
            last_exc = None
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_exc = exc
            if attempt + 1 < attempts:
                if retry_backoff > 0:
                    time.sleep(retry_backoff * (attempt + 1))
                continue
            logger.warning("Gemini structured extraction request failed: %s", exc)
            raise ExtractionError("Could not reach Gemini API right now. Please try again.", status_code=503) from exc
        except requests.RequestException as exc:
            logger.warning("Gemini structured extraction request error: %s", exc)
            raise ExtractionError("Could not reach Gemini API right now. Please try again.", status_code=503) from exc

        if resp.status_code in _ge._RETRYABLE_STATUS_CODES and attempt + 1 < attempts:
            if retry_backoff > 0:
                time.sleep(retry_backoff * (attempt + 1))
            continue
        break

    if resp is None:
        raise ExtractionError("Could not reach Gemini API right now. Please try again.", status_code=503) from last_exc

    if not resp.ok:
        detail = _ge._error_detail_from_response(resp)
        logger.warning("Gemini structured extraction returned HTTP %s: %s", resp.status_code, detail)
        raise ExtractionError(
            detail or f"Gemini extraction failed (HTTP {resp.status_code}).",
            status_code=_ge._status_code_for_upstream(resp.status_code),
        )

    try:
        body = resp.json()
    except ValueError as exc:
        logger.warning("Gemini returned non-JSON HTTP response: %s", exc)
        raise ExtractionError("Could not parse response from Gemini API.", status_code=502) from exc

    return _ge._extract_response_json_dict(body), _ge._normalize_usage_meta(body)


def extract_donation_receipt(
    settings: Settings,
    raw_bytes: bytes | None = None,
    *,
    text: str = "",
    mime_type: str = "",
    filename: str = "",
    default_entry_kind: str = "",
    usage_out: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Use Gemini multimodal API to parse a charity tax receipt, email, or DAF confirmation."""
    api_key = (settings.gemini_api_key or "").strip()
    if not api_key:
        raise ExtractionError(
            "GEMINI_API_KEY is not configured for multimodal receipt extraction.",
            status_code=503,
        )

    clean_text = (text or "").strip()
    has_media = raw_bytes is not None and len(raw_bytes) > 0
    if raw_bytes is not None and not has_media and not clean_text:
        raise ExtractionError("Uploaded file is empty.", status_code=400)
    if not has_media and not clean_text:
        raise ExtractionError("Provide receipt text or upload an image/PDF to extract.", status_code=400)

    kind_hint = ""
    if default_entry_kind == "grant":
        kind_hint = " The user opened the Record Grant modal; prefer entry_kind='grant' unless clearly a DAF contribution transfer."
    elif default_entry_kind == "contribution":
        kind_hint = " The user opened the Log DAF Contribution modal; prefer entry_kind='contribution' unless clearly a grant to a charity."

    system_prompt = (
        "Extract charitable grant or Donor-Advised Fund (DAF) contribution fields from the provided text, "
        "email confirmation, screenshot, photo, or PDF."
        f"{kind_hint} "
        "For DAF stock/ETF contributions, extract `asset_kind` (`stock`, `etf_fund`, `cash`, or `other`), "
        "`symbol`, `shares`, `amount_usd` (Fair Market Value), and `cost_basis_usd` if present. "
        "For grants, extract `org_name`, `ein`, `amount_usd`, `channel`, and `designation`. "
        "Use YYYY-MM-DD for `tx_date` (leave empty if unknown). "
        "Do NOT include personal street addresses, account numbers, emails, or phone numbers in memo. "
        "Return strict JSON matching the schema."
    )

    parsed, usage = _extract_json_and_usage(
        api_key=api_key,
        system_prompt=system_prompt,
        response_schema=RECEIPT_SCHEMA,
        text=clean_text,
        media_bytes=raw_bytes if has_media else None,
        mime_type=mime_type,
        filename=filename,
        model=GEMINI_MODEL,
        timeout=35.0,
        temperature=0.1,
        max_bytes=MAX_EXTRACT_BYTES,
        max_image_dim=MAX_IMAGE_EDGE,
        thinking_level="LOW",
    )
    if usage_out is not None and usage:
        usage_out.update(usage)

    symbol = str(parsed.get("symbol") or "").strip().upper()[:20]
    raw_kind = str(parsed.get("entry_kind") or "").strip().lower()
    if raw_kind in {"grant", "contribution"}:
        entry_kind = raw_kind
    elif default_entry_kind in {"grant", "contribution"}:
        entry_kind = default_entry_kind
    else:
        entry_kind = "grant"

    raw_asset_kind = str(parsed.get("asset_kind") or "").strip().lower()
    if raw_asset_kind in VALID_ASSET_KINDS:
        asset_kind = raw_asset_kind
    else:
        asset_kind = "stock" if symbol else "cash"

    raw_channel = str(parsed.get("channel") or "").strip().lower()
    channel = raw_channel if raw_channel in VALID_CHANNELS else "daf"

    return {
        "entry_kind": entry_kind,
        "tx_date": _clean_iso_date(parsed.get("tx_date")),
        "org_name": scrub_text(str(parsed.get("org_name") or ""))[:160],
        "ein": normalize_ein(parsed.get("ein")),
        "amount_usd": _clean_number(parsed.get("amount_usd"), decimals=2),
        "cost_basis_usd": _clean_number(parsed.get("cost_basis_usd"), decimals=2, allow_zero=True),
        "asset_kind": asset_kind,
        "channel": channel,
        "designation": scrub_text(str(parsed.get("designation") or ""))[:300],
        "symbol": symbol,
        "shares": _clean_number(parsed.get("shares"), decimals=6),
        "memo": scrub_text(str(parsed.get("memo") or ""))[:400],
    }


def extract_org_profile(
    settings: Settings,
    raw_bytes: bytes | None = None,
    *,
    text: str = "",
    mime_type: str = "",
    filename: str = "",
    causes: list[dict[str, Any]] | None = None,
    usage_out: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Use Gemini multimodal API to extract charity metadata from a URL, blurb, email, or screenshot/PDF."""
    api_key = (settings.gemini_api_key or "").strip()
    if not api_key:
        raise ExtractionError(
            "GEMINI_API_KEY is not configured for multimodal organization extraction.",
            status_code=503,
        )

    clean_text = (text or "").strip()
    has_media = raw_bytes is not None and len(raw_bytes) > 0
    if raw_bytes is not None and not has_media and not clean_text:
        raise ExtractionError("Uploaded file is empty.", status_code=400)
    if not has_media and not clean_text:
        raise ExtractionError(
            "Provide a charity name, URL, blurb, or screenshot/PDF to extract.",
            status_code=400,
        )

    cause_list = causes or []
    cause_lines = [
        f"- `{c['slug']}`: {c['name']}"
        for c in cause_list[:40]
        if c.get("slug") and c.get("name")
    ]
    causes_block = "\n".join(cause_lines) if cause_lines else "- (no custom cause buckets configured)"

    system_prompt = f"""Extract charitable organization details from the provided charity URL, GiveWell/charity blurb, donation email, screenshot, or PDF so the user can add the organization to their giving portfolio.

Available user cause buckets (`slug`: name):
{causes_block}

Rules:
- Extract the official charity `name`, 9-digit US IRS `ein` (if visible or unambiguous, otherwise `""`), and official homepage `website` (`https://...`, or `""`).
- Choose `suggested_cause` as the single best matching cause `slug` from the list above (or a short cause label if none match, or `""` if unknown).
- Put a concise 1-2 sentence non-PII summary of the organization's mission/focus in `notes`. Do NOT include donor names, addresses, emails, or account numbers.
- Never fabricate EINs. Return strict JSON matching the schema."""

    parsed, usage = _extract_json_and_usage(
        api_key=api_key,
        system_prompt=system_prompt,
        response_schema=ORG_SCHEMA,
        text=clean_text,
        media_bytes=raw_bytes if has_media else None,
        mime_type=mime_type,
        filename=filename,
        model=GEMINI_MODEL,
        timeout=35.0,
        temperature=0.1,
        max_bytes=MAX_EXTRACT_BYTES,
        max_image_dim=MAX_IMAGE_EDGE,
        thinking_level="LOW",
    )
    if usage_out is not None and usage:
        usage_out.update(usage)

    ein = normalize_ein(parsed.get("ein"))
    raw_cause = str(parsed.get("suggested_cause") or "").strip()
    cause_by_slug = {str(c.get("slug") or "").strip().lower(): c for c in cause_list if c.get("slug")}
    cause_by_name = {str(c.get("name") or "").strip().lower(): c for c in cause_list if c.get("name")}
    matched_cause = cause_by_slug.get(raw_cause.lower()) or cause_by_name.get(raw_cause.lower())

    return {
        "name": scrub_text(str(parsed.get("name") or ""))[:160],
        "ein": ein,
        "ein_formatted": format_ein(ein) if ein else "",
        "website": _clean_website(parsed.get("website")),
        "suggested_cause": str(matched_cause.get("slug") or "") if matched_cause else scrub_text(raw_cause)[:80],
        "suggested_cause_id": matched_cause.get("id") if matched_cause else None,
        "notes": scrub_text(str(parsed.get("notes") or ""))[:600],
    }
