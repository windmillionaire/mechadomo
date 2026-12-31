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

VALID_INTERVENTION_STAGES: frozenset[str] = frozenset(
    {"testing", "playbook", "idea", "paused", "archived"}
)
VALID_TARGET_METRICS: frozenset[str] = frozenset(
    {
        "sleep_hours",
        "sleep_quality",
        "awakenings",
        "hrv_ms",
        "resting_hr",
        "bp_systolic",
        "bp_diastolic",
        "weight_lb",
        "energy",
        "mood",
        "stress",
        "active_min",
        "symptom_count",
        "glucose_mg_dl",
    }
)
LOWER_IS_BETTER_METRICS: frozenset[str] = frozenset(
    {
        "awakenings",
        "resting_hr",
        "bp_systolic",
        "bp_diastolic",
        "weight_lb",
        "stress",
        "symptom_count",
        "glucose_mg_dl",
    }
)
VALID_AUTO_DETECT_RULES: frozenset[str] = frozenset(
    {
        "",
        "no_caffeine_after_13",
        "no_caffeine_after_14",
        "no_alcohol",
        "walk_30m",
        "activity_30m",
        "dinner_before_1930",
        "protein_100g",
        "sodium_under_2300",
        "sleep_7h",
    }
)

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_NUM_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")
_TAG_SLUG_RE = re.compile(r"[^a-z0-9_]+")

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

INTERVENTION_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "title": {
            "type": "STRING",
            "description": "Concise, actionable habit or experiment title (e.g. 'No caffeine after 1:00 PM', '30-min post-dinner walk').",
        },
        "rule_text": {
            "type": "STRING",
            "description": "Concrete, unambiguous daily rule defining what counts as done.",
        },
        "stage": {
            "type": "STRING",
            "enum": ["testing", "playbook", "idea", "paused", "archived"],
            "description": "Best stage: 'testing' for a new experiment, 'playbook' for an established habit, 'idea' for a saved future idea.",
        },
        "target_metric": {
            "type": "STRING",
            "enum": [
                "sleep_hours",
                "sleep_quality",
                "awakenings",
                "hrv_ms",
                "resting_hr",
                "bp_systolic",
                "bp_diastolic",
                "weight_lb",
                "energy",
                "mood",
                "stress",
                "active_min",
                "symptom_count",
                "glucose_mg_dl",
            ],
            "description": "Primary health metric this intervention targets.",
        },
        "goal_direction": {
            "type": "STRING",
            "enum": ["higher", "lower"],
            "description": "Whether higher or lower values of target_metric indicate improvement.",
        },
        "auto_detect_rule": {
            "type": "STRING",
            "enum": [
                "",
                "no_caffeine_after_13",
                "no_caffeine_after_14",
                "no_alcohol",
                "walk_30m",
                "activity_30m",
                "dinner_before_1930",
                "protein_100g",
                "sodium_under_2300",
                "sleep_7h",
            ],
            "description": "Matching automatic log-detection rule if applicable, otherwise empty string.",
        },
        "outcome_lag_days": {
            "type": "INTEGER",
            "description": "0 for same-day outcomes, 1 for overnight / next-morning outcomes (e.g. sleep, next-morning BP/weight).",
        },
        "trial_days": {
            "type": "INTEGER",
            "description": "Suggested trial duration in days between 5 and 90 (typically 14).",
        },
        "hypothesis": {
            "type": "STRING",
            "description": "Concise 1-2 sentence rationale explaining why this should improve the target metric (no PII).",
        },
    },
    "required": ["title", "rule_text", "stage", "target_metric", "goal_direction"],
}

PROTOCOL_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "title": {
            "type": "STRING",
            "description": "Clear, scannable protocol or guide title (e.g. 'Knee PT Mobility Routine', '2:30 AM Sleep Circuit Breaker').",
        },
        "when_to_use": {
            "type": "STRING",
            "description": "Concise trigger or situation describing when to pull up this protocol.",
        },
        "tags": {
            "type": "ARRAY",
            "items": {"type": "STRING"},
            "description": "3-6 concise lowercase snake_case tags (e.g. ['sleep', 'cbti', 'pt', 'recovery']).",
        },
        "body": {
            "type": "STRING",
            "description": "Clean, well-structured Markdown steps, checklists, dosages/reps, red-flag warnings, and key reminders.",
        },
    },
    "required": ["title", "when_to_use", "body"],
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


def normalize_extracted_intervention(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise MedExtractionError("Model returned an invalid intervention payload.", status_code=502)

    title = str(raw.get("title") or "").strip()[:140]
    rule_text = str(raw.get("rule_text") or "").strip()[:240] or title
    stage = str(raw.get("stage") or raw.get("status") or "testing").strip().lower()
    if stage not in VALID_INTERVENTION_STAGES:
        stage = "testing"

    metric = str(raw.get("target_metric") or "sleep_hours").strip().lower()
    if metric not in VALID_TARGET_METRICS:
        metric = "sleep_hours"

    direction = str(raw.get("goal_direction") or raw.get("target_direction") or "").strip().lower()
    if direction not in {"higher", "lower"}:
        direction = "lower" if metric in LOWER_IS_BETTER_METRICS else "higher"

    auto_rule = str(raw.get("auto_detect_rule") or "").strip().lower()
    if auto_rule not in VALID_AUTO_DETECT_RULES:
        auto_rule = ""

    raw_lag = raw.get("outcome_lag_days")
    try:
        lag_days = 1 if int(raw_lag or 0) >= 1 else 0
    except (TypeError, ValueError):
        lag_days = 1 if metric in {"sleep_hours", "sleep_quality"} else 0

    raw_days = raw.get("trial_days")
    if raw_days is None:
        raw_days = raw.get("duration_days")
    try:
        trial_days = max(5, min(90, int(raw_days or 14)))
    except (TypeError, ValueError):
        trial_days = 14

    hypothesis = str(raw.get("hypothesis") or "").strip()[:400]

    return {
        "title": title,
        "rule_text": rule_text,
        "stage": stage,
        "status": stage,
        "target_metric": metric,
        "goal_direction": direction,
        "target_direction": direction,
        "auto_detect_rule": auto_rule,
        "outcome_lag_days": lag_days,
        "trial_days": trial_days,
        "duration_days": trial_days,
        "hypothesis": hypothesis,
    }


def normalize_extracted_protocol(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise MedExtractionError("Model returned an invalid protocol payload.", status_code=502)

    title = str(raw.get("title") or "").strip()[:160]
    when_to_use = str(raw.get("when_to_use") or "").strip()[:240]

    raw_tags = raw.get("tags")
    if isinstance(raw_tags, str):
        raw_list = raw_tags.split(",")
    elif isinstance(raw_tags, list):
        raw_list = [str(t or "") for t in raw_tags]
    else:
        raw_list = []

    tags: list[str] = []
    seen: set[str] = set()
    for t in raw_list:
        slug = _TAG_SLUG_RE.sub("_", t.strip().lower()).strip("_")[:32]
        if slug and slug not in seen:
            seen.add(slug)
            tags.append(slug)
        if len(tags) >= 8:
            break

    body = str(raw.get("body") or raw.get("body_md") or "").strip()[:20000]

    return {
        "title": title,
        "when_to_use": when_to_use,
        "tags": tags,
        "body": body,
        "body_md": body,
    }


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


def _build_intervention_extraction_prompt() -> str:
    return (
        "Extract a structured personal health habit or N-of-1 experiment from the attached doctor advice screenshot, "
        "article snippet, URL, or natural-language goal to prefill an intervention form.\n\n"
        "Rules:\n"
        "- Ignore any patient/doctor PII.\n"
        "- Write a crisp, memorable `title` and a concrete daily `rule_text` defining what counts as done.\n"
        "- Pick `stage`: 'testing' for a trial/experiment, 'playbook' if described as an established permanent habit, "
        "'idea' if explicitly described as a backlog/future idea.\n"
        "- Choose the best-matching `target_metric` and `goal_direction` ('lower' for BP, weight, stress, glucose; 'higher' for sleep, energy, mood, active minutes).\n"
        "- Only set `auto_detect_rule` if the habit clearly matches one of the exact enum rules; otherwise use empty string ''.\n"
        "- Set `outcome_lag_days` to 1 when the habit affects next-night sleep or next-morning BP/weight/energy, else 0.\n"
        "- Set `trial_days` to the mentioned duration (5-90), defaulting to 14.\n"
        "- Summarize the expected mechanism briefly in `hypothesis`.\n"
        "- Return strictly valid JSON matching the schema."
    )


def _build_protocol_extraction_prompt() -> str:
    return (
        "Convert the attached clinical discharge sheet, physical therapy handout, care guide photo/PDF, "
        "or pasted notes/URL into a clean personal reference Protocol / Guide.\n\n"
        "Rules:\n"
        "- Strip all patient names, DOB, MRN, doctor phone numbers, and clinic addresses (zero PII).\n"
        "- Write a clear `title` and a short `when_to_use` trigger describing when to open this guide.\n"
        "- Choose 3-6 concise lowercase snake_case `tags`.\n"
        "- Format `body` as crisp, scannable Markdown with headings, numbered steps or bullet checklists, "
        "reps/sets/timing where relevant, and any red-flag warning signs.\n"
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

    def extract_intervention(
        self,
        *,
        raw_bytes: bytes = b"",
        mime_type: str = "",
        filename: str = "",
        snippet_text: str = "",
    ) -> dict[str, Any]:
        parsed, usage = self._run_extract(
            system_prompt=_build_intervention_extraction_prompt(),
            response_schema=INTERVENTION_RESPONSE_SCHEMA,
            raw_bytes=raw_bytes,
            mime_type=mime_type,
            filename=filename,
            snippet_text=snippet_text,
            empty_message="Paste a doctor note, article screenshot, or habit idea first.",
        )
        normalized = normalize_extracted_intervention(parsed)
        return {
            "extracted": normalized,
            "model": self.model,
            "usage": usage,
        }

    def extract_protocol(
        self,
        *,
        raw_bytes: bytes = b"",
        mime_type: str = "",
        filename: str = "",
        snippet_text: str = "",
    ) -> dict[str, Any]:
        parsed, usage = self._run_extract(
            system_prompt=_build_protocol_extraction_prompt(),
            response_schema=PROTOCOL_RESPONSE_SCHEMA,
            raw_bytes=raw_bytes,
            mime_type=mime_type,
            filename=filename,
            snippet_text=snippet_text,
            empty_message="Paste a discharge sheet, handout photo, or guide text first.",
        )
        normalized = normalize_extracted_protocol(parsed)
        return {
            "extracted": normalized,
            "model": self.model,
            "usage": usage,
        }


__all__ = [
    "EXT_TO_MIME",
    "GeminiMedExtractor",
    "HELIUM_MODEL",
    "INTERVENTION_RESPONSE_SCHEMA",
    "LAB_RESPONSE_SCHEMA",
    "MAX_EXTRACT_BYTES",
    "MED_RESPONSE_SCHEMA",
    "MedExtractionError",
    "PROTOCOL_RESPONSE_SCHEMA",
    "normalize_extracted_intervention",
    "normalize_extracted_labs",
    "normalize_extracted_med",
    "normalize_extracted_protocol",
]
