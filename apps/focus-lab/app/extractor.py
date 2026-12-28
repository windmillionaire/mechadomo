from __future__ import annotations

import logging
from typing import Any

from app.config import Settings
from toolbox_core.gemini_extract import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_MAX_MEDIA_BYTES,
    ExtractionError,
    extract_structured_json,
    resolve_media_mime,
)

logger = logging.getLogger("focus.extractor")

HELIUM_MODEL = DEFAULT_GEMINI_MODEL
MAX_EXTRACT_BYTES = DEFAULT_MAX_MEDIA_BYTES

VALID_MED_TYPES: frozenset[str] = frozenset(
    {"stimulant", "non_stimulant", "antidepressant", "anxiety_sleep", "supplement"}
)
VALID_AREAS: frozenset[str] = frozenset({"start", "focus", "mood", "meds", "sleep", "custom"})
VALID_EFFORTS: frozenset[str] = frozenset({"low", "medium", "high"})
VALID_TRIAL_DAYS: tuple[int, ...] = (5, 7, 14, 21, 30)

MED_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "name": {
            "type": "STRING",
            "description": "Concise medication or supplement name shown on the Rx bottle or note (e.g. 'Vyvanse', 'Lexapro', 'Magnesium Glycinate').",
        },
        "dose": {
            "type": "STRING",
            "description": "Strength / dosage per unit (e.g. '30mg', '10mg', '400mg'), or empty string if absent.",
        },
        "med_type": {
            "type": "STRING",
            "enum": ["stimulant", "non_stimulant", "antidepressant", "anxiety_sleep", "supplement"],
            "description": "Best-matching medication category for Focus Lab.",
        },
        "notes": {
            "type": "STRING",
            "description": "Concise dosing schedule or timing note (e.g. 'daily AM with protein', 'as needed'), zero PII.",
        },
    },
    "required": ["name", "med_type"],
}

EXPERIMENT_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "name": {
            "type": "STRING",
            "description": "Short, memorable experiment or habit title (e.g. 'Phone in another room for 20m', 'Morning protein before meds').",
        },
        "rule": {
            "type": "STRING",
            "description": "Simple, concrete daily rule stating clearly what counts as done.",
        },
        "area": {
            "type": "STRING",
            "enum": ["start", "focus", "mood", "meds", "sleep", "custom"],
            "description": "Best-matching area: start (task initiation), focus, mood, meds (med effects), sleep, or custom (general).",
        },
        "effort": {
            "type": "STRING",
            "enum": ["low", "medium", "high"],
            "description": "Realistic friction / effort level to follow daily.",
        },
        "trial_days": {
            "type": "INTEGER",
            "description": "Suggested trial duration in days (prefer one of 5, 7, 14, 21, 30; default 7).",
        },
    },
    "required": ["name", "rule", "area", "effort"],
}


def _snap_trial_days(raw: Any) -> int:
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return 7
    if val <= 0:
        return 7
    return min(VALID_TRIAL_DAYS, key=lambda d: abs(d - val))


def normalize_extracted_medication(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ExtractionError("Model returned an invalid medication payload.", status_code=502)

    name = str(raw.get("name") or "").strip()[:80]
    dose = str(raw.get("dose") or "").strip()[:60]
    med_type = str(raw.get("med_type") or "stimulant").strip().lower()
    if med_type not in VALID_MED_TYPES:
        med_type = "stimulant"
    notes = str(raw.get("notes") or "").strip()[:300]

    return {
        "name": name,
        "dose": dose,
        "med_type": med_type,
        "notes": notes,
    }


def normalize_extracted_experiment(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ExtractionError("Model returned an invalid experiment payload.", status_code=502)

    name = str(raw.get("name") or raw.get("title") or "").strip()[:140]
    rule = str(raw.get("rule") or raw.get("rule_text") or "").strip()[:320] or name
    area = str(raw.get("area") or raw.get("goal") or "custom").strip().lower()
    if area not in VALID_AREAS:
        area = "custom"
    effort = str(raw.get("effort") or "low").strip().lower()
    if effort not in VALID_EFFORTS:
        effort = "low"
    trial_days = _snap_trial_days(raw.get("trial_days") or raw.get("target_days") or 7)

    return {
        "name": name,
        "rule": rule,
        "area": area,
        "effort": effort,
        "trial_days": trial_days,
    }


def _build_med_prompt() -> str:
    return (
        "Extract medication or supplement details from the attached prescription bottle photo, "
        "pharmacy label, or text snippet for a personal focus/mood tracker.\n\n"
        "Rules:\n"
        "- Extract ONLY details visible on the label or snippet; leave unknown fields empty.\n"
        "- Ignore patient names, prescriber names, addresses, phone numbers, and Rx numbers (zero PII in notes).\n"
        "- Classify `med_type`:\n"
        "  - 'stimulant': ADHD stimulants (Vyvanse/lisdexamfetamine, Adderall/amphetamine salts, Concerta/Ritalin/methylphenidate, Focalin, Jornay, Azstarys).\n"
        "  - 'non_stimulant': ADHD non-stimulants (Strattera/atomoxetine, Intuniv/guanfacine, Qelbree/viloxazine, clonidine).\n"
        "  - 'antidepressant': SSRIs, SNRIs, NDRIs, mood stabilizers (Lexapro, Wellbutrin/bupropion, Zoloft, Prozac, lamotrigine).\n"
        "  - 'anxiety_sleep': anxiety or sleep medications (hydroxyzine, trazodone, buspirone, propranolol, melatonin Rx).\n"
        "  - 'supplement': vitamins, minerals, omega-3, magnesium, L-theanine, OTC supplements.\n"
        "- Put brief timing/frequency directions in `notes` (e.g. 'daily AM', 'as needed').\n"
        "- Return strictly valid JSON matching the schema."
    )


def _build_experiment_prompt(mode: str = "experiment") -> str:
    kind = "daily habit" if mode == "habit" else "short personal experiment"
    return (
        f"Convert the attached therapy note, ADHD tip screenshot, article snippet, or rough idea into a clean {kind} "
        "for a low-friction ADHD/focus lab.\n\n"
        "Rules:\n"
        "- Ignore any personal names, therapist names, or contact info (zero PII).\n"
        "- Write a short, encouraging `name` (3-7 words) and a crystal-clear, low-friction daily `rule` stating what counts as done.\n"
        "- Pick `area`: 'start' (getting started / task initiation), 'focus' (sustained attention / distractions), "
        "'mood' (steadiness / stress / energy), 'meds' (medication timing, food, caffeine, wear-off), 'sleep' (bedtime / mornings), or 'custom'.\n"
        "- Pick realistic `effort`: 'low' (1-5 min / tiny setup), 'medium' (moderate routine shift), or 'high'.\n"
        "- Pick `trial_days` from 5, 7, 14, 21, or 30 (default 7 for a quick ADHD trial).\n"
        "- Return strictly valid JSON matching the schema."
    )


class FocusExtractor:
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
    ) -> dict[str, Any]:
        api_key = self.settings.gemini_api_key.strip()
        if not api_key:
            raise ExtractionError(
                "AI Autofill unavailable (GEMINI_API_KEY is not configured). Switch to Manual to enter fields directly.",
                status_code=503,
            )

        clean_snippet = str(snippet_text or "").strip()[:6000]
        if not raw_bytes and not clean_snippet:
            raise ExtractionError(empty_message, status_code=400)

        resolved_mime = resolve_media_mime(mime_type, filename) if raw_bytes else ""
        return extract_structured_json(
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

    def extract_medication(
        self,
        *,
        raw_bytes: bytes = b"",
        mime_type: str = "",
        filename: str = "",
        snippet_text: str = "",
    ) -> dict[str, Any]:
        parsed = self._run_extract(
            system_prompt=_build_med_prompt(),
            response_schema=MED_RESPONSE_SCHEMA,
            raw_bytes=raw_bytes,
            mime_type=mime_type,
            filename=filename,
            snippet_text=snippet_text,
            empty_message="Paste a prescription label or attach a bottle photo first.",
        )
        return {
            "extracted": normalize_extracted_medication(parsed),
            "model": self.model,
        }

    def extract_experiment(
        self,
        *,
        raw_bytes: bytes = b"",
        mime_type: str = "",
        filename: str = "",
        snippet_text: str = "",
        mode: str = "experiment",
    ) -> dict[str, Any]:
        parsed = self._run_extract(
            system_prompt=_build_experiment_prompt(mode=mode),
            response_schema=EXPERIMENT_RESPONSE_SCHEMA,
            raw_bytes=raw_bytes,
            mime_type=mime_type,
            filename=filename,
            snippet_text=snippet_text,
            empty_message="Paste a therapy note, ADHD tip screenshot, or idea first.",
        )
        return {
            "extracted": normalize_extracted_experiment(parsed),
            "model": self.model,
        }


__all__ = [
    "EXPERIMENT_RESPONSE_SCHEMA",
    "FocusExtractor",
    "HELIUM_MODEL",
    "MAX_EXTRACT_BYTES",
    "MED_RESPONSE_SCHEMA",
    "normalize_extracted_experiment",
    "normalize_extracted_medication",
]
