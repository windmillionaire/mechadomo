from __future__ import annotations

import base64
import json
import logging
import mimetypes
from io import BytesIO
from pathlib import Path
from typing import Any

import requests

from app.config import Settings
from app.privacy import extract_pdf_text_bytes, parse_tax_text_locally, scrub_text

logger = logging.getLogger("tax_checkup.extractor")

GEMINI_MODEL = "gemini-helium"
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
MAX_EXTRACT_BYTES = 20 * 1024 * 1024
MAX_IMAGE_EDGE = 2200

SUPPORTED_MIMES: frozenset[str] = frozenset(
    {"image/png", "image/jpeg", "image/webp", "image/gif", "application/pdf"}
)
EXT_TO_MIME: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".pdf": "application/pdf",
}

TAX_DOC_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "form_type": {
            "type": "STRING",
            "enum": [
                "W-2",
                "1099-INT",
                "1099-DIV",
                "1099-B",
                "1099-R",
                "1098",
                "DAF-Receipt",
                "Charity-Receipt",
                "NYC-DOF-Notice",
                "CA-568",
                "Payment-Confirmation",
                "Prior-1040",
                "CA-540",
                "NY-IT-201",
                "Other",
            ],
        },
        "tax_year": {"type": "INTEGER", "nullable": True},
        "issuer": {"type": "STRING", "description": "Institution, employer, charity, or IRS/FTB/DTF return name (no PII)."},
        "account_mask": {"type": "STRING", "description": "Masked last-4 only like ****1234, or empty."},
        "notes": {"type": "STRING", "description": "Concise non-PII notes about lines, carryforwards, or special flags."},
        "prior_return_summary": {
            "type": "OBJECT",
            "nullable": True,
            "description": "Populate ONLY when document is a filed Form 1040, CA Form 540/540NR, or NY Form IT-201/IT-203.",
            "properties": {
                "return_year": {"type": "INTEGER", "nullable": True},
                "filing_status": {"type": "STRING", "enum": ["single", "mfj", "hoh", "mfs"]},
                "fed_agi_usd": {"type": "NUMBER", "nullable": True, "description": "Form 1040 Line 11 AGI"},
                "fed_total_tax_usd": {"type": "NUMBER", "nullable": True, "description": "Form 1040 Line 24 Total Tax"},
                "fed_deduction_usd": {"type": "NUMBER", "nullable": True, "description": "Form 1040 Line 12 Deduction"},
                "ca_total_tax_usd": {"type": "NUMBER", "nullable": True, "description": "CA Form 540 Line 64 Total Tax"},
                "ny_total_tax_usd": {"type": "NUMBER", "nullable": True, "description": "NY Form IT-201/203 Total NY+NYC Tax"},
                "treasury_interest_usd": {"type": "NUMBER", "nullable": True, "description": "U.S. Treasury interest subtracted on CA Schedule CA or NY return"},
                "capital_loss_carryforward_usd": {"type": "NUMBER", "nullable": True, "description": "Unused capital loss carryforward to next tax year"},
                "charitable_carryforward_usd": {"type": "NUMBER", "nullable": True, "description": "Unused charitable deduction carryforward to next tax year"},
            },
        },
        "suggested_income": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "category": {
                        "type": "STRING",
                        "enum": [
                            "w2",
                            "interest_bank",
                            "interest_treasury",
                            "div_ordinary",
                            "div_qualified",
                            "stcg",
                            "ltcg",
                            "ira_dist",
                            "other",
                        ],
                    },
                    "label": {"type": "STRING"},
                    "payer": {"type": "STRING"},
                    "amount_usd": {"type": "NUMBER"},
                    "fed_withheld_usd": {"type": "NUMBER"},
                    "ca_withheld_usd": {"type": "NUMBER"},
                    "ny_withheld_usd": {"type": "NUMBER"},
                    "nyc_withheld_usd": {"type": "NUMBER"},
                },
                "required": ["category", "label", "amount_usd"],
            },
        },
        "suggested_deductions": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "category": {
                        "type": "STRING",
                        "enum": [
                            "state_income_tax",
                            "property_tax",
                            "mortgage_interest",
                            "charity_cash",
                            "charity_stock",
                            "hsa",
                            "other_above_line",
                            "other_itemized",
                        ],
                    },
                    "label": {"type": "STRING"},
                    "recipient": {"type": "STRING"},
                    "amount_usd": {"type": "NUMBER"},
                    "cost_basis_usd": {"type": "NUMBER", "nullable": True},
                },
                "required": ["category", "label", "amount_usd"],
            },
        },
        "suggested_payments": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "tax_year": {
                        "type": "INTEGER",
                        "nullable": True,
                        "description": "Tax year this payment applies to (e.g. a Jan 15, 2026 Q4 payment applies to 2025).",
                    },
                    "jurisdiction": {"type": "STRING", "enum": ["federal", "ca", "ny", "nyc"]},
                    "payment_type": {
                        "type": "STRING",
                        "enum": ["estimated_q1", "estimated_q2", "estimated_q3", "estimated_q4", "extension", "balance_due", "refund"],
                    },
                    "pay_date": {"type": "STRING", "description": "ISO date YYYY-MM-DD"},
                    "amount_usd": {"type": "NUMBER"},
                    "memo": {"type": "STRING"},
                },
                "required": ["jurisdiction", "amount_usd"],
            },
        },
    },
    "required": ["form_type", "issuer", "notes", "suggested_income", "suggested_deductions"],
}


class ExtractionError(RuntimeError):
    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


def _resolve_mime(mime_type: str, filename: str) -> str:
    clean = (mime_type or "").split(";")[0].strip().lower()
    if clean == "image/jpg":
        clean = "image/jpeg"
    if clean in SUPPORTED_MIMES:
        return clean
    ext = Path(filename or "").suffix.lower()
    if ext in EXT_TO_MIME:
        return EXT_TO_MIME[ext]
    guessed = (mimetypes.guess_type(filename or "")[0] or "").lower()
    return "image/jpeg" if guessed == "image/jpg" else (guessed or clean)


def _resize_image_if_large(raw_bytes: bytes, mime: str) -> tuple[bytes, str]:
    if mime not in {"image/jpeg", "image/png", "image/webp"} or len(raw_bytes) <= 4 * 1024 * 1024:
        return raw_bytes, mime
    try:
        from PIL import Image, ImageOps

        with Image.open(BytesIO(raw_bytes)) as img:
            img = ImageOps.exif_transpose(img)
            if max(img.size) > MAX_IMAGE_EDGE:
                img.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)
                buf = BytesIO()
                fmt = "PNG" if mime == "image/png" else ("WEBP" if mime == "image/webp" else "JPEG")
                if fmt == "JPEG":
                    img.convert("RGB").save(buf, format="JPEG", quality=88, optimize=True)
                else:
                    img.save(buf, format=fmt)
                return buf.getvalue(), mime
    except Exception:
        pass
    return raw_bytes, mime


def _opt_num(val: Any) -> float | None:
    if val in (None, ""):
        return None
    try:
        return round(float(val), 2)
    except (TypeError, ValueError):
        return None


def extract_tax_document(
    settings: Settings,
    raw_bytes: bytes,
    *,
    mime_type: str = "",
    filename: str = "",
) -> dict[str, Any]:
    """
    Privacy-first tax document & prior-year 1040/CA-540 extractor:
    - Digital PDFs: extracts text locally and scrubs SSNs/EINs/IP PINs/routing/addresses BEFORE sending text to Gemini.
    - Falls back cleanly to local deterministic regex parsing if GEMINI_API_KEY is unset or Gemini fails.
    - Raw bytes are never persisted to disk.
    """
    if not raw_bytes:
        raise ExtractionError("Uploaded file is empty.", status_code=400)
    if len(raw_bytes) > MAX_EXTRACT_BYTES:
        raise ExtractionError("File exceeds 20 MiB limit.", status_code=413)

    resolved_mime = _resolve_mime(mime_type, filename)
    if resolved_mime not in SUPPORTED_MIMES:
        raise ExtractionError(
            f"Unsupported file type '{resolved_mime or 'unknown'}'. Upload a PDF, PNG, JPEG, or WebP.",
            status_code=400,
        )

    pii_redactions: dict[str, int] = {}
    scrubbed_text = ""
    is_scanned_pdf = False
    local_result: dict[str, Any] = {
        "form_type": "Other",
        "tax_year": None,
        "issuer": Path(filename or "Tax Document").stem[:80],
        "account_mask": "",
        "suggested_income": [],
        "suggested_deductions": [],
        "suggested_payments": [],
        "prior_return_summary": None,
        "notes": "",
        "extractor_mode": "local_regex",
    }

    if resolved_mime == "application/pdf":
        pdf_info = extract_pdf_text_bytes(raw_bytes)
        pii_redactions = pdf_info["pii_redactions"]
        scrubbed_text = pdf_info["scrubbed_text"]
        is_scanned_pdf = bool(pdf_info["is_scanned"])
        if scrubbed_text:
            local_result = parse_tax_text_locally(scrubbed_text, filename)

    if not settings.gemini_api_key:
        if resolved_mime != "application/pdf" or is_scanned_pdf:
            local_result["notes"] = (
                (local_result.get("notes") or "")
                + " Configure GEMINI_API_KEY for OCR on scanned PDFs/images, or enter boxes manually."
            ).strip()
        return {
            **local_result,
            "pii_redactions": pii_redactions,
            "scrubbed_preview": scrubbed_text[:1200],
            "raw_file_purged": True,
        }

    prompt = (
        "Extract structured US Federal / California / New York tax form fields from this document.\n"
        "- If this is a complete filed tax return (Form 1040, CA Form 540/540NR, NY IT-201/IT-203, or combined Federal+State PDF packet):\n"
        "  1) Populate `prior_return_summary` with return_year, filing_status, Form 1040 Line 11 AGI (fed_agi_usd), Line 24 Total Tax (fed_total_tax_usd), "
        "Line 12 deduction (fed_deduction_usd), CA Form 540 Total Tax (ca_total_tax_usd), NY+NYC Total Tax (ny_total_tax_usd), any U.S. Treasury interest subtraction (treasury_interest_usd), "
        "and any capital-loss or charitable carryforwards to the next year.\n"
        "  2) Populate `suggested_income` with summary 1040 lines WITHOUT double-counting (Line 1z wages + Line 25d fed_withheld_usd and CA/NY withholding; "
        "Line 2b split into interest_treasury vs interest_bank if Schedule CA/B shows Treasury interest; Line 3a div_qualified and Line 3b minus 3a div_ordinary; "
        "Schedule D / Line 7 net stcg and ltcg; Line 4b/5b ira_dist; Schedule 1 other income).\n"
        "  3) Populate `suggested_deductions` with Schedule A items (Line 5a state_income_tax, Line 5b property_tax, Line 8a mortgage_interest, Line 11 charity_cash, Line 12 charity_stock) "
        "and Schedule 1 HSA deduction (hsa).\n"
        "  4) Populate `suggested_payments` with Form 1040 Line 26 estimated payments and CA/NY estimated payments if shown.\n"
        "- If this is a payment confirmation or payment history screenshot/PDF from IRS.gov, IRS Direct Pay, EFTPS, California FTB Web Pay, or NY DTF:\n"
        "  1) Set `form_type` to `Payment-Confirmation` and leave `prior_return_summary` null.\n"
        "  2) Extract EVERY visible payment row into `suggested_payments` with exact `tax_year` (the tax period/year the payment applies to, e.g. 2025 for a 2025 Form 1040-ES paid on 2026-01-15), `jurisdiction` (`federal`, `ca`, `ny`, or `nyc`), `payment_type` (`estimated_q1`..`estimated_q4`, `extension`, `balance_due`, or `refund`), `pay_date` (YYYY-MM-DD), `amount_usd`, and a concise non-PII `memo` (e.g. 'IRS Direct Pay 1040-ES' or 'CA FTB Web Pay').\n"
        "- If this is a standalone W-2, 1099, 1098, DAF receipt, or NYC DOF notice, leave `prior_return_summary` null.\n"
        "- Separate U.S. Treasury interest (exempt from CA/NY) from regular bank interest, and separate qualified dividends from non-qualified dividends.\n"
        "- NEVER include taxpayer names, SSNs, EINs, IP PINs, full bank/account numbers, street addresses, emails, or phone numbers in any output field.\n"
        "Return strict JSON matching the schema."
    )
    parts: list[dict[str, Any]] = [{"text": prompt}]
    if resolved_mime == "application/pdf" and scrubbed_text and not is_scanned_pdf:
        parts.append({"text": f"Filename: {filename}\n\nPII-SCRUBBED TEXT:\n{scrubbed_text[:65000]}"})
        mode_used = "gemini_scrubbed_text"
    else:
        prepared, final_mime = _resize_image_if_large(raw_bytes, resolved_mime)
        parts.append(
            {
                "inline_data": {
                    "mime_type": final_mime,
                    "data": base64.b64encode(prepared).decode("ascii"),
                }
            }
        )
        mode_used = "gemini_multimodal"

    try:
        resp = requests.post(
            f"{GEMINI_API_BASE}/{GEMINI_MODEL}:generateContent",
            params={"key": settings.gemini_api_key},
            json={
                "contents": [{"parts": parts}],
                "generationConfig": {
                    "temperature": 0.1,
                    "responseMimeType": "application/json",
                    "responseSchema": TAX_DOC_SCHEMA,
                },
            },
            timeout=50.0,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        data = resp.json()
        parsed = json.loads(data["candidates"][0]["content"]["parts"][0]["text"])
    except Exception as exc:
        logger.warning("Gemini tax form extraction fell back to local parser: %s", exc)
        return {
            **local_result,
            "pii_redactions": pii_redactions,
            "scrubbed_preview": scrubbed_text[:1200],
            "raw_file_purged": True,
        }

    clean_income = []
    for item in parsed.get("suggested_income") or []:
        if not isinstance(item, dict):
            continue
        clean_income.append(
            {
                "category": str(item.get("category") or "other"),
                "label": scrub_text(str(item.get("label") or "Income item"))[:140],
                "payer": scrub_text(str(item.get("payer") or parsed.get("issuer") or ""))[:100],
                "amount_usd": round(float(item.get("amount_usd") or 0.0), 2),
                "fed_withheld_usd": round(max(0.0, float(item.get("fed_withheld_usd") or 0.0)), 2),
                "ca_withheld_usd": round(max(0.0, float(item.get("ca_withheld_usd") or 0.0)), 2),
                "ny_withheld_usd": round(max(0.0, float(item.get("ny_withheld_usd") or 0.0)), 2),
                "nyc_withheld_usd": round(max(0.0, float(item.get("nyc_withheld_usd") or 0.0)), 2),
            }
        )
    clean_deds = []
    for item in parsed.get("suggested_deductions") or []:
        if not isinstance(item, dict):
            continue
        cb = _opt_num(item.get("cost_basis_usd"))
        clean_deds.append(
            {
                "category": str(item.get("category") or "other_itemized"),
                "label": scrub_text(str(item.get("label") or "Deduction"))[:140],
                "recipient": scrub_text(str(item.get("recipient") or parsed.get("issuer") or ""))[:100],
                "amount_usd": round(max(0.0, float(item.get("amount_usd") or 0.0)), 2),
                "cost_basis_usd": max(0.0, cb) if cb is not None else None,
                "receipt_verified": True,
            }
        )
    clean_pays = []
    for item in parsed.get("suggested_payments") or []:
        if not isinstance(item, dict):
            continue
        amt = _opt_num(item.get("amount_usd"))
        if not amt or amt <= 0:
            continue
        raw_ty = item.get("tax_year")
        pay_ty = int(raw_ty) if isinstance(raw_ty, (int, float)) and 2023 <= int(raw_ty) <= 2030 else None
        clean_pays.append(
            {
                "tax_year": pay_ty,
                "jurisdiction": str(item.get("jurisdiction") or "federal"),
                "payment_type": str(item.get("payment_type") or "estimated_q4"),
                "pay_date": str(item.get("pay_date") or "")[:10],
                "amount_usd": abs(amt),
                "memo": scrub_text(str(item.get("memo") or ""))[:200],
            }
        )

    prs_raw = parsed.get("prior_return_summary")
    clean_prs: dict[str, Any] | None = None
    if isinstance(prs_raw, dict):
        clean_prs = {
            "return_year": prs_raw.get("return_year") or parsed.get("tax_year") or local_result.get("tax_year"),
            "filing_status": str(prs_raw.get("filing_status") or "single").lower(),
            "fed_agi_usd": _opt_num(prs_raw.get("fed_agi_usd")),
            "fed_total_tax_usd": _opt_num(prs_raw.get("fed_total_tax_usd")),
            "fed_deduction_usd": _opt_num(prs_raw.get("fed_deduction_usd")),
            "ca_total_tax_usd": _opt_num(prs_raw.get("ca_total_tax_usd")),
            "ny_total_tax_usd": _opt_num(prs_raw.get("ny_total_tax_usd")),
            "treasury_interest_usd": _opt_num(prs_raw.get("treasury_interest_usd")),
            "capital_loss_carryforward_usd": _opt_num(prs_raw.get("capital_loss_carryforward_usd")) or 0.0,
            "charitable_carryforward_usd": _opt_num(prs_raw.get("charitable_carryforward_usd")) or 0.0,
        }

    return {
        "form_type": str(parsed.get("form_type") or local_result["form_type"]),
        "tax_year": parsed.get("tax_year") or (clean_prs or {}).get("return_year") or local_result.get("tax_year"),
        "issuer": scrub_text(str(parsed.get("issuer") or local_result["issuer"]))[:100],
        "account_mask": scrub_text(str(parsed.get("account_mask") or ""))[:20],
        "notes": scrub_text(str(parsed.get("notes") or ""))[:400],
        "suggested_income": clean_income,
        "suggested_deductions": clean_deds,
        "suggested_payments": clean_pays,
        "prior_return_summary": clean_prs,
        "pii_redactions": pii_redactions,
        "scrubbed_preview": scrubbed_text[:1200],
        "extractor_mode": mode_used,
        "raw_file_purged": True,
    }
