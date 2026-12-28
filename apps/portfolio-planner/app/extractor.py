from __future__ import annotations

import base64
import logging
import math
import re
from typing import Any

from app.config import Settings
from app.privacy import mask_account_number
from toolbox_core.gemini_extract import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_MAX_MEDIA_BYTES,
    ExtractionError,
    extract_structured_json,
    prepare_media_part,
)

logger = logging.getLogger("portfolio_planner.extractor")

HELIUM_MODEL = DEFAULT_GEMINI_MODEL
MAX_EXTRACT_BYTES = DEFAULT_MAX_MEDIA_BYTES
SUPPORTED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".heif", ".pdf"}

_CASH_TICKERS = {
    "CASH",
    "SPAXX",
    "FDRXX",
    "FZFXX",
    "VMFXX",
    "VMMXX",
    "SWVXX",
    "SNAXX",
    "TTTXX",
    "CORE",
    "USD",
    "MMF",
}


def normalize_screenshot_bytes(
    raw_bytes: bytes,
    filename: str = "screenshot.png",
    content_type: str = "",
) -> tuple[bytes, str]:
    """Validate uploaded screenshot/PDF, transcode HEIC, and optionally resize via toolbox_core."""
    part, final_mime = prepare_media_part(
        raw_bytes,
        content_type,
        filename,
        max_bytes=MAX_EXTRACT_BYTES,
    )
    encoded = str((part.get("inline_data") or {}).get("data") or "")
    return base64.b64decode(encoded), final_mime


_EXTRACTION_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "account_name": {"type": "STRING"},
        "institution": {"type": "STRING"},
        "account_mask": {"type": "STRING"},
        "as_of_date": {"type": "STRING"},
        "notes": {"type": "STRING"},
        "holdings": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "ticker": {"type": "STRING"},
                    "name": {"type": "STRING"},
                    "shares": {"type": "NUMBER", "nullable": True},
                    "price_usd": {"type": "NUMBER", "nullable": True},
                    "market_value_usd": {"type": "NUMBER", "nullable": True},
                    "cost_basis_usd": {"type": "NUMBER", "nullable": True},
                    "rebalance_policy": {
                        "type": "STRING",
                        "enum": ["normal", "attrition_only"],
                    },
                    "daf_priority": {"type": "BOOLEAN"},
                    "is_cash": {"type": "BOOLEAN"},
                    "has_short_term_lots": {"type": "BOOLEAN"},
                },
            },
        },
    },
    "required": ["holdings"],
}


_SYSTEM_PROMPT = """You are a financial document, brokerage screenshot, and holding-note extractor.
Extract portfolio holdings visible in the provided brokerage screenshot, PDF, or pasted text snippet.

Rules:
- Extract EVERY visible holding row (stocks, ETFs, mutual funds, bonds, money market, cash sweep).
- Omit summary/total rows (e.g. "Account Total", "Total Portfolio", "Pending Activity").
- ticker: uppercase symbol (e.g. "VTI", "MSFT", "SPAXX", or "" if cash/unnamed). Strip trailing "**" markers.
- name: clean security description (if only a ticker is shown, repeat the ticker as name).
- shares: quantity/shares as a decimal number if visible, else null.
- price_usd: per-share price in USD if visible, else null.
- market_value_usd: current market value / balance in USD (positive number; omit commas/currency signs).
- cost_basis_usd: total cost basis in USD (NOT per-share average cost; if only avg cost per share and shares are shown, multiply shares * avg cost). Use null if cost basis is not shown.
- rebalance_policy: "attrition_only" ONLY if explicitly described as legacy, do-not-sell, or attrition-only; otherwise "normal".
- daf_priority: true ONLY if explicitly marked for DAF gifting or charitable donation; otherwise false.
- is_cash: true for cash balances, settlement funds, or money-market funds (e.g. SPAXX, VMFXX, SWVXX, Core Cash).
- has_short_term_lots: true only if explicitly labeled as short-term (<1 year).
- account_name / institution / as_of_date (YYYY-MM-DD): include if clearly shown, otherwise "".
- account_mask: include ONLY the last 4 digits masked as "****1234" if shown, NEVER full account numbers or SSNs.
- NEVER fabricate numbers that are not visible or directly computable from visible fields.
"""


def _safe_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return f if math.isfinite(f) else None
    cleaned = re.sub(r"[^0-9.\-]", "", str(val))
    if not cleaned or cleaned in {"-", ".", "-."}:
        return None
    try:
        f = float(cleaned)
        return f if math.isfinite(f) else None
    except ValueError:
        return None


def _normalize_date(raw: Any) -> str:
    s = str(raw or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return s
    return ""


def _normalize_extracted_payload(raw: dict[str, Any]) -> dict[str, Any]:
    raw_holdings = raw.get("holdings")
    if not isinstance(raw_holdings, list):
        raw_holdings = []

    holdings: list[dict[str, Any]] = []
    for item in raw_holdings:
        if not isinstance(item, dict):
            continue
        raw_ticker = re.sub(r"[^A-Za-z0-9.\-]", "", str(item.get("ticker") or "").strip()).upper()[:16]
        name = str(item.get("name") or "").strip()[:160]
        shares = _safe_float(item.get("shares"))
        price = _safe_float(item.get("price_usd"))
        value = _safe_float(item.get("market_value_usd"))
        basis = _safe_float(item.get("cost_basis_usd"))

        if value is None and shares is not None and price is not None:
            value = round(shares * price, 2)
        if price is None and value is not None and shares is not None and shares > 0:
            price = round(value / shares, 4)

        if not raw_ticker and not name and value is None:
            continue

        is_cash = bool(item.get("is_cash"))
        lower_name = name.lower()
        if raw_ticker in _CASH_TICKERS or any(
            kw in lower_name for kw in ("money market", "cash sweep", "settlement fund", "core account")
        ):
            is_cash = True
        if is_cash and not name:
            name = raw_ticker or "Cash / Money Market"
        if not name:
            name = raw_ticker or "Holding"

        policy_raw = str(item.get("rebalance_policy") or "normal").strip().lower()
        rebalance_policy = "attrition_only" if policy_raw == "attrition_only" else "normal"

        holdings.append(
            {
                "ticker": raw_ticker,
                "name": name,
                "shares": round(shares, 6) if shares is not None else None,
                "price_usd": round(price, 4) if price is not None else None,
                "market_value_usd": round(value, 2) if value is not None else 0.0,
                "cost_basis_usd": round(basis, 2) if basis is not None else None,
                "rebalance_policy": rebalance_policy,
                "daf_priority": bool(item.get("daf_priority")),
                "is_cash": is_cash,
                "has_short_term_lots": bool(item.get("has_short_term_lots")),
            }
        )

    raw_mask = str(raw.get("account_mask") or "").strip()
    masked = mask_account_number(raw_mask) if raw_mask else ""

    return {
        "account_name": str(raw.get("account_name") or "").strip()[:120],
        "institution": str(raw.get("institution") or "").strip()[:80],
        "account_mask": masked,
        "as_of_date": _normalize_date(raw.get("as_of_date")),
        "notes": str(raw.get("notes") or "").strip()[:400],
        "holdings": holdings,
    }


class GeminiHoldingExtractor:
    """Fast multimodal brokerage screenshot, PDF, and text extractor backed by Gemini Helium."""

    def __init__(self, settings: Settings, *, model: str = HELIUM_MODEL, timeout: int = 60) -> None:
        self.settings = settings
        self.model = model
        self.timeout = timeout

    def extract(
        self,
        *,
        raw_bytes: bytes | None = None,
        mime_type: str = "",
        filename: str = "",
        text: str = "",
        mode: str = "table",
    ) -> dict[str, Any]:
        clean_text = (text or "").strip()
        has_media = raw_bytes is not None and len(raw_bytes) > 0
        if not has_media and not clean_text:
            raise ExtractionError(
                "Provide pasted holding text or a brokerage screenshot/PDF to extract.",
                status_code=400,
            )

        hint = (
            "Extract the primary holding shown for prefilling a single holding form "
            "(if multiple holdings are visible, include all of them in order with the most prominent first)."
            if mode == "single"
            else "Extract all brokerage holding rows visible."
        )
        prompt_text = f"{hint}\n\nPasted holding text / notes:\n{clean_text[:20000]}" if clean_text else hint

        parsed = extract_structured_json(
            api_key=self.settings.gemini_api_key,
            system_prompt=_SYSTEM_PROMPT,
            response_schema=_EXTRACTION_SCHEMA,
            text=prompt_text,
            media_bytes=raw_bytes if has_media else None,
            mime_type=mime_type,
            filename=filename,
            model=self.model,
            timeout=float(self.timeout),
            temperature=0.1,
            max_bytes=MAX_EXTRACT_BYTES,
            thinking_level="LOW",
        )
        normalized = _normalize_extracted_payload(parsed)
        return {
            "extracted": normalized,
            "model": self.model,
            "usage": {},
        }
