from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any

from app.config import Settings
from toolbox_core.gemini_extract import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_MAX_MEDIA_BYTES,
    EXT_TO_MIME,
    ExtractionError,
    extract_structured_json_with_usage,
    resolve_media_mime,
)

logger = logging.getLogger("health_tracker.extractor")

HELIUM_MODEL = DEFAULT_GEMINI_MODEL
MAX_EXTRACT_BYTES = DEFAULT_MAX_MEDIA_BYTES

VALID_MED_KINDS: frozenset[str] = frozenset({"medication", "supplement"})
VALID_SCHEDULE_SLOTS: frozenset[str] = frozenset(
    {"morning", "evening", "bedtime", "with_meals", "weekly", "prn"}
)
VALID_WEEKDAYS: frozenset[str] = frozenset(
    {"monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"}
)

VALID_LAB_FLAGS: frozenset[str] = frozenset(
    {"normal", "high", "low", "borderline", "abnormal"}
)

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NUM_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")

MED_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "name": {
            "type": "STRING",
            "description": "Concise medication or supplement name (generic or brand shown on label, e.g. Metformin, Vitamin D3).",
        },
        "kind": {
            "type": "STRING",
            "enum": ["medication", "supplement"],
            "description": "Whether this is a prescription/OTC medication or a dietary supplement/vitamin.",
        },
        "dose": {
            "type": "STRING",
            "description": "Strength / dosage per unit or serving shown on label (e.g. '500 mg', '2000 IU', '0.5 mg').",
        },
        "schedule_slot": {
            "type": "STRING",
            "enum": ["morning", "evening", "bedtime", "with_meals", "weekly", "prn"],
            "description": "Best-matching schedule slot based on label directions.",
        },
        "schedule_day": {
            "type": "STRING",
            "description": "Lowercase weekday name (monday..sunday) only if schedule_slot is 'weekly' and a specific day is shown, else empty string.",
        },
        "started_on": {
            "type": "STRING",
            "description": "Fill/dispense date in YYYY-MM-DD format if clearly visible on label, else empty string.",
        },
        "notes": {
            "type": "STRING",
            "description": "Concise dosing instructions, frequency (e.g. 'Take 1 tablet twice daily with meals'), or indication shown on label.",
        },
    },
    "required": ["name", "kind", "dose", "schedule_slot"],
}

LAB_ITEM_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "test_date": {
            "type": "STRING",
            "description": "Collection or test date in YYYY-MM-DD format if visible, else empty string.",
        },
        "panel": {
            "type": "STRING",
            "description": "Lab panel name (e.g. 'Lipid Panel', 'Comprehensive Metabolic Panel', 'CBC', 'Thyroid Panel', 'General').",
        },
        "biomarker": {
            "type": "STRING",
            "description": "Clean biomarker name (e.g. 'LDL Cholesterol', 'HbA1c', 'ApoB', 'TSH', 'Vitamin D, 25-Hydroxy').",
        },
        "value": {
            "type": "STRING",
            "description": "Measured value as printed (e.g. '115', '5.4', '<0.1', 'Negative').",
        },
        "unit": {
            "type": "STRING",
            "description": "Measurement unit (e.g. 'mg/dL', '%', 'U/L', 'ng/mL', 'mIU/L'), or empty string.",
        },
        "ref_low": {
            "type": "STRING",
            "description": "Numeric lower bound of the reference range as a string (e.g. '70'), or empty string if absent.",
        },
        "ref_high": {
            "type": "STRING",
            "description": "Numeric upper bound of the reference range as a string (e.g. '99'), or empty string if absent.",
        },
        "flag": {
            "type": "STRING",
            "enum": ["normal", "high", "low", "borderline", "abnormal"],
            "description": "Clinical flag compared to reference range.",
        },
        "notes": {
            "type": "STRING",
            "description": "Concise clinical context (e.g. 'Fasting', non-numeric ref text), never patient PII.",
        },
    },
    "required": ["biomarker", "value"],
}

LAB_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "test_date": {
            "type": "STRING",
            "description": "Shared report collection/test date in YYYY-MM-DD format if visible, else empty string.",
        },
        "panel": {
            "type": "STRING",
            "description": "Overall panel name if shown across the screenshot/report, else empty string.",
        },
        "items": {
            "type": "ARRAY",
            "items": LAB_ITEM_SCHEMA,
            "description": "List of every distinct lab biomarker visible in the screenshot, PDF, or text.",
        },
    },
    "required": ["items"],
}


class MedExtractionError(ExtractionError):
    """Raised when structured health extraction cannot complete."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message, status_code=status_code)


def _normalize_date_iso(raw: Any) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    if _ISO_DATE_RE.match(s[:10]):
        return s[:10]
    for fmt in (
        "%m/%d/%Y",
        "%m/%d/%y",
        "%m-%d-%Y",
        "%b %d, %Y",
        "%B %d, %Y",
        "%Y/%m/%d",
        "%d %b %Y",
        "%d %B %Y",
    ):
        try:
            return datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return ""


def _parse_optional_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    s = str(raw).strip().replace(",", "")
    if not s:
        return None
    s = s.lstrip("<>≤≥= ").strip()
    if _NUM_RE.match(s):
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _normalize_flag(raw: Any) -> str:
    s = str(raw or "normal").strip().lower()
    if s in VALID_LAB_FLAGS:
        return s
    if s in {"h", "hi", "elevated", "above", "high_critical"}:
        return "high"
    if s in {"l", "lo", "below", "low_critical"}:
        return "low"
    if s in {"critical", "out of range", "out_of_range", "a", "positive", "pos", "panic"}:
        return "abnormal"
    if s in {"equivocal", "indeterminate"}:
        return "borderline"
    return "normal"


def normalize_extracted_med(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise MedExtractionError("Model returned an invalid medication payload.", status_code=502)

    name = str(raw.get("name") or "").strip()[:120]
    kind = str(raw.get("kind") or "medication").strip().lower()
    if kind not in VALID_MED_KINDS:
        kind = "medication"

    dose = str(raw.get("dose") or "").strip()[:80]
    slot = str(raw.get("schedule_slot") or "morning").strip().lower()
    if slot not in VALID_SCHEDULE_SLOTS:
        slot = "morning"

    day = str(raw.get("schedule_day") or "").strip().lower()
    if slot != "weekly" or day not in VALID_WEEKDAYS:
        day = ""

    started_on = _normalize_date_iso(raw.get("started_on"))
    notes = str(raw.get("notes") or "").strip()[:400]

    return {
        "name": name,
        "kind": kind,
        "dose": dose,
        "schedule_slot": slot,
        "schedule_day": day,
        "started_on": started_on,
        "notes": notes,
    }


def normalize_extracted_labs(raw: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not isinstance(raw, dict):
        raise MedExtractionError("Model returned an invalid lab payload.", status_code=502)

    top_date = _normalize_date_iso(raw.get("test_date"))
    top_panel = str(raw.get("panel") or raw.get("panel_name") or "").strip()[:100]

    raw_items = raw.get("items")
    if isinstance(raw_items, list) and raw_items:
        candidates = [item for item in raw_items if isinstance(item, dict)]
    elif raw.get("biomarker") or raw.get("value") or raw.get("value_text"):
        candidates = [raw]
    else:
        candidates = []

    items: list[dict[str, Any]] = []
    for entry in candidates[:40]:
        biomarker = str(entry.get("biomarker") or "").strip()[:120]
        val_raw = entry.get("value")
        if val_raw is None or str(val_raw).strip() == "":
            val_raw = entry.get("value_text")
        value = str(val_raw or "").strip()[:80]
        if not biomarker and not value:
            continue
        item_date = _normalize_date_iso(entry.get("test_date")) or top_date
        panel = str(entry.get("panel") or entry.get("panel_name") or top_panel or "General").strip()[:100] or "General"
        unit = str(entry.get("unit") or "").strip()[:40]
        ref_low = _parse_optional_float(entry.get("ref_low"))
        ref_high = _parse_optional_float(entry.get("ref_high"))
        flag = _normalize_flag(entry.get("flag"))
        notes = str(entry.get("notes") or "").strip()[:300]
        items.append(
            {
                "test_date": item_date,
                "panel": panel,
                "biomarker": biomarker,
                "value": value,
                "unit": unit,
                "ref_low": ref_low,
                "ref_high": ref_high,
                "flag": flag,
                "notes": notes,
            }
        )

    if not items:
        empty = {
            "test_date": top_date,
            "panel": top_panel or "General",
            "biomarker": "",
            "value": "",
            "unit": "",
            "ref_low": None,
            "ref_high": None,
            "flag": "normal",
            "notes": "",
        }
        return empty, []

    return items[0], items


def _build_med_extraction_prompt() -> str:
    return (
        "Extract medication or supplement details from the attached prescription bottle photo, "
        "supplement label, pharmacy receipt, or text snippet to prefill a personal medication regimen form.\n\n"
        "Rules:\n"
        "- Extract ONLY facts visible on the label or in the snippet; leave unknown fields as empty string.\n"
        "- Ignore patient names, addresses, phone numbers, Rx/account numbers, and pharmacy addresses (never put PII in notes).\n"
        "- Put the clean medication/supplement name in `name` (e.g. 'Metformin', 'Lisinopril', 'Magnesium Glycinate').\n"
        "- Put the strength/dosage in `dose` (e.g. '500 mg', '2000 IU', '10 mg').\n"
        "- Choose `kind`: 'supplement' for vitamins, minerals, probiotics, omega-3/fish oil, herbal/OTC supplements; 'medication' for prescriptions and drugs.\n"
        "- Choose `schedule_slot`: 'with_meals' if directions say with food/meals/dinner/breakfast; 'bedtime' if at bedtime/before sleep; "
        "'evening' if evening/PM; 'weekly' if once weekly; 'prn' if as needed; otherwise 'morning'.\n"
        "- Put concise directions/frequency (e.g. 'Take 1 tablet twice daily with meals') into `notes`.\n"
        "- Return strictly valid JSON matching the schema."
    )


def _build_lab_extraction_prompt() -> str:
    return (
        "Extract lab bloodwork / diagnostic test results from the attached MyChart screenshot, "
        "lab report photo, PDF, or pasted text snippet to prefill a personal lab results form.\n\n"
        "Rules:\n"
        "- Extract EVERY visible biomarker row into `items[]` (even if there is only 1 biomarker).\n"
        "- Ignore patient name, DOB, MRN, provider address, account/order numbers, and clinic phone numbers (never include PII).\n"
        "- Normalize dates to YYYY-MM-DD when visible, else empty string.\n"
        "- For `ref_low` and `ref_high`, put plain numeric bounds as strings (e.g. for '70 - 99', ref_low='70', ref_high='99'; "
        "for '<100', ref_low='', ref_high='100'; for '>=40', ref_low='40', ref_high='').\n"
        "- Choose `flag` from normal, high, low, borderline, abnormal based on printed H/L/Abnormal indicators or reference range.\n"
        "- Keep `notes` concise (e.g. 'Fasting', 'Calculated', or non-numeric reference text).\n"
        "- Return strictly valid JSON matching the schema."
    )


class GeminiMedExtractor:
    """Direct multimodal Gemini Helium extractor backed by ``toolbox_core.gemini_extract``."""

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

    def _run_extract(
        self,
        *,
        system_prompt: str,
        response_schema: dict[str, Any],
        raw_bytes: bytes = b"",
        mime_type: str = "",
        filename: str = "",
        snippet_text: str = "",
        empty_message: str = "Provide text or an image/PDF to extract.",
    ) -> tuple[dict[str, Any], dict[str, int]]:
        api_key = self.settings.gemini_api_key.strip()
        if not api_key:
            raise MedExtractionError(
                "AI Autofill unavailable (GEMINI_API_KEY is not configured). Switch to Manual or enter fields directly.",
                status_code=503,
            )

        clean_snippet = str(snippet_text or "").strip()[:8000]
        if not raw_bytes and not clean_snippet:
            raise MedExtractionError(empty_message, status_code=400)

        resolved_mime = resolve_media_mime(mime_type, filename) if raw_bytes else ""
        try:
            return extract_structured_json_with_usage(
                api_key=api_key,
                system_prompt=system_prompt,
                response_schema=response_schema,
                text=clean_snippet,
                media_bytes=raw_bytes if raw_bytes else None,
                mime_type=resolved_mime,
                filename=filename,
                model=self.model,
                timeout=self.timeout_seconds,
                max_bytes=MAX_EXTRACT_BYTES,
            )
        except ExtractionError as exc:
            raise MedExtractionError(str(exc), status_code=exc.status_code) from exc

    def extract(
        self,
        *,
        raw_bytes: bytes = b"",
        mime_type: str = "",
        filename: str = "",
        snippet_text: str = "",
    ) -> dict[str, Any]:
        parsed, usage = self._run_extract(
            system_prompt=_build_med_extraction_prompt(),
            response_schema=MED_RESPONSE_SCHEMA,
            raw_bytes=raw_bytes,
            mime_type=mime_type,
            filename=filename,
            snippet_text=snippet_text,
            empty_message="Paste a bottle photo or label text first.",
        )
        normalized = normalize_extracted_med(parsed)
        return {
            "extracted": normalized,
            "model": self.model,
            "usage": usage,
        }

    def extract_lab(
        self,
        *,
        raw_bytes: bytes = b"",
        mime_type: str = "",
        filename: str = "",
        snippet_text: str = "",
    ) -> dict[str, Any]:
        parsed, usage = self._run_extract(
            system_prompt=_build_lab_extraction_prompt(),
            response_schema=LAB_RESPONSE_SCHEMA,
            raw_bytes=raw_bytes,
            mime_type=mime_type,
            filename=filename,
            snippet_text=snippet_text,
            empty_message="Paste a MyChart screenshot, lab PDF, or lab text first.",
        )
        primary, items = normalize_extracted_labs(parsed)
        return {
            "extracted": primary,
            "items": items,
            "model": self.model,
            "usage": usage,
        }


__all__ = [
    "EXT_TO_MIME",
    "GeminiMedExtractor",
    "HELIUM_MODEL",
    "LAB_RESPONSE_SCHEMA",
    "MAX_EXTRACT_BYTES",
    "MED_RESPONSE_SCHEMA",
    "MedExtractionError",
    "normalize_extracted_labs",
    "normalize_extracted_med",
]
