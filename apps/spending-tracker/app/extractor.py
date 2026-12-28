from __future__ import annotations

import logging
import re
from datetime import date
from typing import Any

from app.config import Settings
from toolbox_core.gemini_extract import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_MAX_MEDIA_BYTES,
    EXT_TO_MIME,
    HEIC_MIMES,
    SUPPORTED_MEDIA_MIMES,
    ExtractionError,
    extract_structured_json,
)

logger = logging.getLogger("spending_tracker.extractor")

HELIUM_MODEL = DEFAULT_GEMINI_MODEL
MAX_EXTRACT_BYTES = DEFAULT_MAX_MEDIA_BYTES
MAX_IMAGE_EDGE = 2400
SUPPORTED_RECEIPT_MIMES = SUPPORTED_MEDIA_MIMES

__all__ = [
    "EXT_TO_MIME",
    "ExtractionError",
    "GeminiReceiptExtractor",
    "HEIC_MIMES",
    "HELIUM_MODEL",
    "MAX_EXTRACT_BYTES",
    "MAX_IMAGE_EDGE",
    "RECEIPT_RESPONSE_SCHEMA",
    "SUPPORTED_RECEIPT_MIMES",
    "normalize_extracted_receipt",
]

VALID_FLOW_KINDS: frozenset[str] = frozenset({"expense", "tax", "refund", "income", "transfer"})
VALID_SCOPES: frozenset[str] = frozenset({"personal", "llc"})
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

RECEIPT_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "tx_date": {
            "type": "STRING",
            "description": "Transaction or receipt date in YYYY-MM-DD format, or empty string if unknown.",
        },
        "merchant_name": {
            "type": "STRING",
            "description": "Concise clean merchant, store, contractor, or vendor display name.",
        },
        "amount_usd": {
            "type": "NUMBER",
            "nullable": True,
            "description": "Positive total paid or charged amount on the receipt (including tax and tip), or null if unreadable.",
        },
        "flow_kind": {
            "type": "STRING",
            "enum": ["expense", "tax", "refund", "income", "transfer"],
        },
        "entity_scope": {
            "type": "STRING",
            "enum": ["personal", "llc"],
        },
        "category_slug": {
            "type": "STRING",
            "description": "Best matching category slug from the provided list, or empty string if uncertain.",
        },
        "is_one_off": {
            "type": "BOOLEAN",
            "description": "True if this appears to be an irregular/extraordinary one-off purchase (e.g. major repair, appliance, trip, annual/tax payment).",
        },
        "memo": {
            "type": "STRING",
            "description": "Concise details visible on the receipt (key items, order #, payment method, tip/tax, or original currency if non-USD).",
        },
    },
    "required": ["tx_date", "merchant_name", "flow_kind", "entity_scope", "category_slug", "is_one_off", "memo"],
}


def _normalize_date_iso(raw: Any) -> str:
    s = str(raw or "").strip()[:10]
    if not _ISO_DATE_RE.match(s):
        return ""
    try:
        date.fromisoformat(s)
    except ValueError:
        return ""
    return s


def _clean_amount(raw: Any) -> float | None:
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
    if val <= 0:
        return None
    return round(val, 2)


def normalize_extracted_receipt(
    raw: Any,
    categories: list[dict[str, Any]] | None = None,
    *,
    default_scope: str = "personal",
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ExtractionError("Model returned an invalid response structure.", status_code=502)

    cats = categories or []
    cat_by_slug = {str(c.get("slug") or "").strip().lower(): c for c in cats if c.get("slug")}
    cat_by_name = {str(c.get("name") or "").strip().lower(): c for c in cats if c.get("name")}

    flow_kind = str(raw.get("flow_kind") or "expense").strip().lower()
    if flow_kind not in VALID_FLOW_KINDS:
        flow_kind = "expense"

    fallback_scope = default_scope if default_scope in VALID_SCOPES else "personal"
    entity_scope = str(raw.get("entity_scope") or fallback_scope).strip().lower()
    if entity_scope not in VALID_SCOPES:
        entity_scope = fallback_scope

    raw_slug = str(raw.get("category_slug") or "").strip().lower()
    matched_cat = cat_by_slug.get(raw_slug) or cat_by_name.get(raw_slug)
    if matched_cat and flow_kind in {"expense", "refund"}:
        category_id = matched_cat.get("id")
        category_slug = str(matched_cat.get("slug") or "")
        category_name = str(matched_cat.get("name") or "")
        cat_scope = str(matched_cat.get("entity_scope") or "")
        if cat_scope in VALID_SCOPES:
            entity_scope = cat_scope
    else:
        category_id = None
        category_slug = ""
        category_name = ""

    return {
        "tx_date": _normalize_date_iso(raw.get("tx_date")),
        "merchant_name": str(raw.get("merchant_name") or "").strip()[:140],
        "amount_usd": _clean_amount(raw.get("amount_usd")),
        "flow_kind": flow_kind,
        "entity_scope": entity_scope,
        "category_id": category_id,
        "category_slug": category_slug,
        "category_name": category_name,
        "is_one_off": bool(raw.get("is_one_off", False)),
        "memo": str(raw.get("memo") or "").strip()[:360],
    }


def _build_receipt_prompt(
    categories: list[dict[str, Any]],
    *,
    llc_label: str = "LLC",
    default_scope: str = "personal",
    today_iso: str = "",
) -> str:
    cat_lines = [
        f"- `{c['slug']}` ({c.get('entity_scope', 'personal')}): {c['name']}"
        for c in categories[:60]
        if c.get("slug") and c.get("name")
    ]
    cats_block = "\n".join(cat_lines) if cat_lines else "- (no categories configured)"
    today_iso = (today_iso or "").strip()[:10] or date.today().isoformat()
    return f"""Extract transaction details from this receipt, invoice, email/SMS confirmation, natural-language note, screenshot, or PDF so the user can log a manual transaction.

Context:
- Today's date: {today_iso}
- Default entity scope when ambiguous: {default_scope}
- Business scope display name (`llc`): {llc_label}
- Available categories (`slug` (scope): name):
{cats_block}

Rules:
- Extract only facts present in the provided text and/or attachment. Leave unknown fields as empty string or null; never fabricate dates or amounts.
- Format `tx_date` strictly as `YYYY-MM-DD`. Resolve relative dates like "today" or "yesterday" relative to {today_iso}; if a receipt omits the year, assume the most recent plausible year relative to {today_iso}.
- Put the FINAL total paid/charged (including tax and tip) as a positive number in `amount_usd`.
- Put a clean, concise merchant or vendor display name in `merchant_name` (strip store numbers, POS noise, or card masks).
- Choose `flow_kind`: usually `"expense"`, or `"refund"` for credit/refund receipts, `"tax"` for tax payments, `"income"` for payouts, `"transfer"` for account transfers.
- Choose `entity_scope`: `"llc"` if clearly a business/work invoice, references "{llc_label}"/"LLC", or matches an `llc` category, else `"{default_scope}"`.
- Choose the single best `category_slug` from the list above (matching `entity_scope`), or `""` for tax/transfer/income or if unsure.
- Set `is_one_off` to `true` for irregular, major, or one-time expenses (e.g. contractor repair, furniture, flight, equipment, or explicitly noted "one-off") and `false` for routine spending (groceries, dining, coffee, gas, recurring bills).
- Put brief helpful receipt specifics in `memo` (e.g. main items purchased, cash/check note, tip amount, invoice #, or non-USD currency note).
- Return strictly valid JSON matching the schema."""


class GeminiReceiptExtractor:
    """Direct multimodal Gemini Helium extractor for receipt text, screenshots & PDFs."""

    def __init__(
        self,
        settings: Settings,
        *,
        model: str = HELIUM_MODEL,
        timeout_seconds: float = 35.0,
    ) -> None:
        self.settings = settings
        self.model = model
        self.timeout_seconds = timeout_seconds

    def extract(
        self,
        *,
        raw_bytes: bytes | None = None,
        mime_type: str = "",
        filename: str = "",
        text: str = "",
        categories: list[dict[str, Any]] | None = None,
        llc_label: str = "LLC",
        default_scope: str = "personal",
        today_iso: str = "",
    ) -> dict[str, Any]:
        api_key = self.settings.gemini_api_key.strip()
        if not api_key:
            raise ExtractionError(
                "GEMINI_API_KEY is not configured on the server. Use local Quick-Add or manual entry instead.",
                status_code=503,
            )

        clean_text = (text or "").strip()
        has_media = raw_bytes is not None and len(raw_bytes) > 0
        if raw_bytes is not None and not has_media and not clean_text:
            raise ExtractionError("Uploaded receipt file is empty.", status_code=400)
        if not has_media and not clean_text:
            raise ExtractionError(
                "Provide receipt text or upload an image/PDF to extract.",
                status_code=400,
            )

        cats = categories or []
        system_prompt = _build_receipt_prompt(
            cats,
            llc_label=llc_label,
            default_scope=default_scope,
            today_iso=today_iso,
        )
        parsed = extract_structured_json(
            api_key=api_key,
            system_prompt=system_prompt,
            response_schema=RECEIPT_RESPONSE_SCHEMA,
            text=clean_text,
            media_bytes=raw_bytes if has_media else None,
            mime_type=mime_type,
            filename=filename,
            model=self.model,
            timeout=self.timeout_seconds,
            temperature=0.1,
            max_bytes=MAX_EXTRACT_BYTES,
            max_image_dim=MAX_IMAGE_EDGE,
            thinking_level="LOW",
        )
        normalized = normalize_extracted_receipt(parsed, cats, default_scope=default_scope)
        return {
            "extracted": normalized,
            "model": self.model,
            "usage": {},
        }
