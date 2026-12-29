from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from app.config import Settings
from app.privacy import extract_pdf_text_bytes, parse_tax_text_locally, scrub_pii, scrub_text
from toolbox_core.gemini_extract import (
    DEFAULT_GEMINI_MODEL,
    HEIC_MIMES,
    SUPPORTED_MEDIA_MIMES,
    ExtractionError,
    extract_structured_json,
    resolve_media_mime,
)

logger = logging.getLogger("tax_checkup.extractor")

GEMINI_MODEL = DEFAULT_GEMINI_MODEL
MAX_EXTRACT_BYTES = 20 * 1024 * 1024
MAX_IMAGE_EDGE = 2200

SUPPORTED_MIMES: frozenset[str] = SUPPORTED_MEDIA_MIMES | HEIC_MIMES

_VALID_INCOME_CATS = frozenset(
    {
        "w2",
        "interest_bank",
        "interest_treasury",
        "div_ordinary",
        "div_qualified",
        "stcg",
        "ltcg",
        "ira_dist",
        "other",
    }
)
_VALID_STATE_SOURCES = frozenset({"auto", "ca", "ny", "split", "trailing_ca"})
_VALID_DEDUCTION_CATS = frozenset(
    {
        "state_income_tax",
        "property_tax",
        "mortgage_interest",
        "charity_cash",
        "charity_stock",
        "hsa",
        "other_above_line",
        "other_itemized",
    }
)
_VALID_JURISDICTIONS = frozenset({"federal", "ca", "ny", "nyc"})
_VALID_PAYMENT_TYPES = frozenset(
    {
        "estimated_q1",
        "estimated_q2",
        "estimated_q3",
        "estimated_q4",
        "extension",
        "balance_due",
        "refund",
    }
)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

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
                    "state_source": {
                        "type": "STRING",
                        "enum": ["auto", "ca", "ny", "split", "trailing_ca"],
                    },
                    "event_date": {"type": "STRING", "description": "ISO date YYYY-MM-DD if shown, else empty."},
                    "fed_withheld_usd": {"type": "NUMBER"},
                    "ca_withheld_usd": {"type": "NUMBER"},
                    "ny_withheld_usd": {"type": "NUMBER"},
                    "nyc_withheld_usd": {"type": "NUMBER"},
                    "memo": {"type": "STRING"},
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
                    "event_date": {"type": "STRING", "description": "ISO date YYYY-MM-DD if shown, else empty."},
                    "receipt_verified": {"type": "BOOLEAN"},
                    "memo": {"type": "STRING"},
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


def _opt_num(val: Any) -> float | None:
    if val in (None, ""):
        return None
    try:
        return round(float(val), 2)
    except (TypeError, ValueError):
        return None


def _clean_iso_date(val: Any) -> str:
    s = str(val or "").strip()[:10]
    return s if _ISO_DATE_RE.match(s) else ""


def _merge_redactions(target: dict[str, int], extra: dict[str, int]) -> dict[str, int]:
    merged = dict(target)
    for k, v in (extra or {}).items():
        if v:
            merged[k] = merged.get(k, 0) + int(v)
    return merged


def _build_system_prompt(entry_kind: str) -> str:
    focus = ""
    if entry_kind == "income":
        focus = (
            "\n- FOCUS: The user is autofilling a single Income & Withholding form. "
            "Prioritize populating `suggested_income` with exact category, label, payer, amount_usd, "
            "state_source (`auto`, `ca`, `ny`, `split`, or `trailing_ca`), event_date (YYYY-MM-DD if shown), "
            "all withholding boxes (`fed_withheld_usd`, `ca_withheld_usd`, `ny_withheld_usd`, `nyc_withheld_usd`), and a concise non-PII memo."
        )
    elif entry_kind == "deduction":
        focus = (
            "\n- FOCUS: The user is autofilling a single Deduction form (Form 1098, property tax bill, HSA, or charity/DAF receipt). "
            "Prioritize populating `suggested_deductions` with exact category, label, recipient, amount_usd (or FMV), "
            "cost_basis_usd (for appreciated stock gifts, else null), event_date (YYYY-MM-DD if shown), receipt_verified, and a concise non-PII memo."
        )
    elif entry_kind == "payment":
        focus = (
            "\n- FOCUS: The user is autofilling a single Tax Payment form (IRS Direct Pay, EFTPS, CA FTB Web Pay, or NY DTF confirmation). "
            "Prioritize populating `suggested_payments` with exact tax_year, jurisdiction (`federal`, `ca`, `ny`, `nyc`), "
            "payment_type (`estimated_q1`..`estimated_q4`, `extension`, `balance_due`, `refund`), pay_date (YYYY-MM-DD), amount_usd, and concise non-PII memo."
        )

    return (
        "Extract structured US Federal / California / New York tax form fields from this document or pasted text.\n"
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
        "- If this is a payment confirmation or payment history screenshot/PDF/text from IRS.gov, IRS Direct Pay, EFTPS, California FTB Web Pay, or NY DTF:\n"
        "  1) Set `form_type` to `Payment-Confirmation` and leave `prior_return_summary` null.\n"
        "  2) Extract EVERY visible payment row into `suggested_payments` with exact `tax_year` (the tax period/year the payment applies to, e.g. 2025 for a 2025 Form 1040-ES paid on 2026-01-15), `jurisdiction` (`federal`, `ca`, `ny`, or `nyc`), `payment_type` (`estimated_q1`..`estimated_q4`, `extension`, `balance_due`, or `refund`), `pay_date` (YYYY-MM-DD), `amount_usd`, and a concise non-PII `memo` (e.g. 'IRS Direct Pay 1040-ES' or 'CA FTB Web Pay').\n"
        "- If this is a standalone W-2, 1099, 1098, DAF receipt, property tax bill, or NYC DOF notice, leave `prior_return_summary` null.\n"
        "- Separate U.S. Treasury interest (exempt from CA/NY) from regular bank interest, and separate qualified dividends from non-qualified dividends.\n"
        "- NEVER include taxpayer names, SSNs, EINs, IP PINs, full bank/account numbers, street addresses, emails, or phone numbers in any output field."
        f"{focus}\n"
        "Return strict JSON matching the schema."
    )


def extract_tax_document(
    settings: Settings,
    raw_bytes: bytes | None = None,
    *,
    mime_type: str = "",
    filename: str = "",
    text: str = "",
    entry_kind: str = "",
) -> dict[str, Any]:
    """
    Privacy-first tax document, prior-year 1040/CA-540, and single-entry autofill extractor:
    - Digital PDFs & pasted text: extracts and scrubs SSNs/EINs/IP PINs/routing/addresses locally BEFORE sending text to Gemini.
    - Supports file-only, text-only, or combined text + image/PDF inputs via ``toolbox_core.gemini_extract``.
    - Falls back cleanly to local deterministic regex parsing if GEMINI_API_KEY is unset or Gemini fails.
    - Raw bytes are never persisted to disk.
    """
    clean_text = (text or "").strip()
    has_file = raw_bytes is not None and len(raw_bytes) > 0
    if raw_bytes is not None and len(raw_bytes) == 0 and not clean_text:
        raise ExtractionError("Uploaded file is empty.", status_code=400)
    if not has_file and not clean_text:
        raise ExtractionError("Provide pasted text or upload a PDF/image to extract.", status_code=400)

    resolved_mime = ""
    if has_file and raw_bytes is not None:
        if len(raw_bytes) > MAX_EXTRACT_BYTES:
            raise ExtractionError("File exceeds 20 MiB limit.", status_code=413)
        resolved_mime = resolve_media_mime(mime_type, filename)
        if resolved_mime not in SUPPORTED_MIMES:
            raise ExtractionError(
                f"Unsupported file type '{resolved_mime or 'unknown'}'. Upload a PDF, PNG, JPEG, WebP, GIF, or HEIC.",
                status_code=400,
            )

    pii_redactions: dict[str, int] = {}
    pdf_scrubbed_text = ""
    is_scanned_pdf = False

    if has_file and raw_bytes is not None and resolved_mime == "application/pdf":
        pdf_info = extract_pdf_text_bytes(raw_bytes)
        pii_redactions = _merge_redactions(pii_redactions, pdf_info["pii_redactions"])
        pdf_scrubbed_text = pdf_info["scrubbed_text"]
        is_scanned_pdf = bool(pdf_info["is_scanned"])

    pasted_scrubbed_text = ""
    if clean_text:
        pasted_scrubbed_text, text_redactions = scrub_pii(clean_text)
        pii_redactions = _merge_redactions(pii_redactions, text_redactions)

    combined_scrubbed = "\n\n".join(part for part in (pasted_scrubbed_text, pdf_scrubbed_text) if part).strip()

    local_result: dict[str, Any] = {
        "form_type": "Other",
        "tax_year": None,
        "issuer": Path(filename or "Pasted Tax Text").stem[:80],
        "account_mask": "",
        "suggested_income": [],
        "suggested_deductions": [],
        "suggested_payments": [],
        "prior_return_summary": None,
        "notes": "",
        "extractor_mode": "local_regex",
    }
    if combined_scrubbed:
        local_result = parse_tax_text_locally(combined_scrubbed, filename or "pasted_text")

    if not settings.gemini_api_key:
        if has_file and (resolved_mime != "application/pdf" or is_scanned_pdf) and not pasted_scrubbed_text:
            local_result["notes"] = (
                (local_result.get("notes") or "")
                + " Configure GEMINI_API_KEY for OCR on scanned PDFs/images, or enter fields manually."
            ).strip()
        return {
            **local_result,
            "pii_redactions": pii_redactions,
            "scrubbed_preview": combined_scrubbed[:1200],
            "raw_file_purged": True,
        }

    system_prompt = _build_system_prompt((entry_kind or "").strip().lower())
    use_media = bool(has_file and raw_bytes is not None and (resolved_mime != "application/pdf" or is_scanned_pdf))

    if use_media:
        mode_used = "gemini_multimodal"
        user_text_parts: list[str] = []
        if filename:
            user_text_parts.append(f"Filename: {filename}")
        if pasted_scrubbed_text:
            user_text_parts.append(f"Additional PII-SCRUBBED user text:\n{pasted_scrubbed_text[:20000]}")
        user_text = "\n\n".join(user_text_parts)
    else:
        mode_used = "gemini_scrubbed_text"
        header = f"Filename: {filename}\n\n" if filename else ""
        user_text = f"{header}PII-SCRUBBED TEXT:\n{combined_scrubbed[:65000]}"

    try:
        parsed = extract_structured_json(
            api_key=settings.gemini_api_key,
            system_prompt=system_prompt,
            response_schema=TAX_DOC_SCHEMA,
            text=user_text,
            media_bytes=raw_bytes if use_media else None,
            mime_type=resolved_mime if use_media else "",
            filename=filename if use_media else "",
            model=GEMINI_MODEL,
            timeout=50.0,
            temperature=0.1,
            max_bytes=MAX_EXTRACT_BYTES,
            max_image_dim=MAX_IMAGE_EDGE,
            thinking_level="LOW",
        )
    except ExtractionError as exc:
        if exc.status_code in {400, 413}:
            raise
        logger.warning("Gemini tax form extraction fell back to local parser: %s", exc)
        return {
            **local_result,
            "pii_redactions": pii_redactions,
            "scrubbed_preview": combined_scrubbed[:1200],
            "raw_file_purged": True,
        }
    except Exception as exc:
        logger.warning("Gemini tax form extraction fell back to local parser: %s", exc)
        return {
            **local_result,
            "pii_redactions": pii_redactions,
            "scrubbed_preview": combined_scrubbed[:1200],
            "raw_file_purged": True,
        }

    clean_income = []
    for item in parsed.get("suggested_income") or []:
        if not isinstance(item, dict):
            continue
        cat = str(item.get("category") or "other")
        if cat not in _VALID_INCOME_CATS:
            cat = "other"
        src = str(item.get("state_source") or "auto")
        if src not in _VALID_STATE_SOURCES:
            src = "auto"
        clean_income.append(
            {
                "category": cat,
                "label": scrub_text(str(item.get("label") or "Income item"))[:140],
                "payer": scrub_text(str(item.get("payer") or parsed.get("issuer") or ""))[:100],
                "amount_usd": round(float(item.get("amount_usd") or 0.0), 2),
                "state_source": src,
                "event_date": _clean_iso_date(item.get("event_date")),
                "fed_withheld_usd": round(max(0.0, float(item.get("fed_withheld_usd") or 0.0)), 2),
                "ca_withheld_usd": round(max(0.0, float(item.get("ca_withheld_usd") or 0.0)), 2),
                "ny_withheld_usd": round(max(0.0, float(item.get("ny_withheld_usd") or 0.0)), 2),
                "nyc_withheld_usd": round(max(0.0, float(item.get("nyc_withheld_usd") or 0.0)), 2),
                "memo": scrub_text(str(item.get("memo") or ""))[:200],
            }
        )

    clean_deds = []
    for item in parsed.get("suggested_deductions") or []:
        if not isinstance(item, dict):
            continue
        cat = str(item.get("category") or "other_itemized")
        if cat not in _VALID_DEDUCTION_CATS:
            cat = "other_itemized"
        cb = _opt_num(item.get("cost_basis_usd"))
        raw_verified = item.get("receipt_verified")
        clean_deds.append(
            {
                "category": cat,
                "label": scrub_text(str(item.get("label") or "Deduction"))[:140],
                "recipient": scrub_text(str(item.get("recipient") or parsed.get("issuer") or ""))[:100],
                "amount_usd": round(max(0.0, float(item.get("amount_usd") or 0.0)), 2),
                "cost_basis_usd": max(0.0, cb) if cb is not None else None,
                "event_date": _clean_iso_date(item.get("event_date")),
                "receipt_verified": True if raw_verified is None else bool(raw_verified),
                "memo": scrub_text(str(item.get("memo") or ""))[:200],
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
        jur = str(item.get("jurisdiction") or "federal")
        if jur not in _VALID_JURISDICTIONS:
            jur = "federal"
        ptype = str(item.get("payment_type") or "estimated_q4")
        if ptype not in _VALID_PAYMENT_TYPES:
            ptype = "estimated_q4"
        clean_pays.append(
            {
                "tax_year": pay_ty,
                "jurisdiction": jur,
                "payment_type": ptype,
                "pay_date": _clean_iso_date(item.get("pay_date")),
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
        "scrubbed_preview": combined_scrubbed[:1200],
        "extractor_mode": mode_used,
        "raw_file_purged": True,
    }


_VALID_ENTITY_TYPES = frozenset({"single_member_llc", "multi_member_llc", "sole_prop"})
_VALID_TAX_TREATMENTS = frozenset({"hobby_unreported", "hobby_sch1", "business_sch_c"})
_VALID_CA_568_STATUSES = frozenset({"pending", "paid", "final_filed", "cancelled", "na"})

ENTITY_EXTRACT_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "name": {"type": "STRING", "description": "Legal or DBA name of the LLC / side entity (no personal SSN/EIN)."},
        "entity_type": {
            "type": "STRING",
            "enum": ["single_member_llc", "multi_member_llc", "sole_prop"],
        },
        "formation_state": {"type": "STRING", "description": "2-letter US state code like CA, DE, NY."},
        "ca_nexus": {"type": "BOOLEAN", "description": "True if formed in CA, registered in CA, or managed by a CA resident."},
        "ny_nexus": {"type": "BOOLEAN", "description": "True if formed in NY, registered in NY, or doing business in NY."},
        "tax_treatment": {
            "type": "STRING",
            "enum": ["hobby_unreported", "hobby_sch1", "business_sch_c"],
        },
        "gross_revenue_usd": {"type": "NUMBER", "nullable": True},
        "expenses_usd": {"type": "NUMBER", "nullable": True},
        "ca_568_status": {
            "type": "STRING",
            "enum": ["pending", "paid", "final_filed", "cancelled", "na"],
        },
        "renewal_due_date": {"type": "STRING", "description": "YYYY-MM-DD renewal/filing due date if present, else empty."},
        "notes": {"type": "STRING", "description": "Concise non-PII compliance summary (never include EIN/SSN/street address)."},
    },
    "required": ["name"],
}

ENTITY_EXTRACT_SYSTEM_PROMPT = (
    "You extract US side-entity / LLC registration, CA Form 568 / Form 3522, Secretary of State Statement of "
    "Information, or cancellation notice fields into strict JSON. "
    "Privacy rule: NEVER include SSNs, EINs, full account numbers, phone numbers, email addresses, or home "
    "street addresses in any output field. "
    "Normalize formation_state to a 2-letter uppercase state code (e.g. CA, DE, NY). "
    "If gross revenue is $0 and the entity is a personal/hobby LLC, set tax_treatment='hobby_unreported'. "
    "Only populate renewal_due_date if an explicit calendar date is shown (YYYY-MM-DD)."
)


def postprocess_entity_extraction(raw: dict[str, Any]) -> dict[str, Any]:
    """Scrub PII and normalize enums/dates/numbers from Gemini side-entity extraction."""
    entity_type = str(raw.get("entity_type") or "single_member_llc").strip()
    if entity_type not in _VALID_ENTITY_TYPES:
        entity_type = "single_member_llc"

    tax_treatment = str(raw.get("tax_treatment") or "hobby_unreported").strip()
    if tax_treatment not in _VALID_TAX_TREATMENTS:
        tax_treatment = "hobby_unreported"

    ca_568 = str(raw.get("ca_568_status") or "pending").strip()
    if ca_568 not in _VALID_CA_568_STATUSES:
        ca_568 = "pending"

    raw_state = scrub_text(str(raw.get("formation_state") or "CA")).upper()
    formation_state = re.sub(r"[^A-Z]", "", raw_state)[:2] or "CA"

    gross = _opt_num(raw.get("gross_revenue_usd"))
    expenses = _opt_num(raw.get("expenses_usd"))
    ca_nexus = bool(raw.get("ca_nexus")) if raw.get("ca_nexus") is not None else (formation_state == "CA")
    ny_nexus = bool(raw.get("ny_nexus")) if raw.get("ny_nexus") is not None else (formation_state == "NY")

    fields: dict[str, Any] = {
        "name": scrub_text(str(raw.get("name") or ""))[:120],
        "entity_type": entity_type,
        "formation_state": formation_state,
        "ca_nexus": ca_nexus,
        "ny_nexus": ny_nexus,
        "tax_treatment": tax_treatment,
        "gross_revenue_usd": round(max(0.0, gross), 2) if gross is not None else 0.0,
        "expenses_usd": round(max(0.0, expenses), 2) if expenses is not None else 0.0,
        "ca_568_status": ca_568,
        "renewal_due_date": _clean_iso_date(raw.get("renewal_due_date")),
        "notes": scrub_text(str(raw.get("notes") or ""))[:600],
    }
    warnings: list[str] = []
    if not fields["name"]:
        warnings.append("Entity name could not be detected; enter it manually.")
    return {"fields": fields, "warnings": warnings}
