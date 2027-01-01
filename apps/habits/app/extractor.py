from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from typing import Any

from app.config import Settings
from app.db.schema import slugify_tag
from toolbox_core.gemini_extract import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_MAX_MEDIA_BYTES,
    ExtractionError,
    extract_structured_json,
)

logger = logging.getLogger("habits.extractor")

HELIUM_MODEL = DEFAULT_GEMINI_MODEL
MAX_EXTRACT_BYTES = DEFAULT_MAX_MEDIA_BYTES

CHECKIN_TAGS_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "matched_slugs": {
            "type": "ARRAY",
            "items": {"type": "STRING"},
            "description": "Slugs from the user's existing tags list that clearly apply to what they described.",
        },
        "new_tags": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "label": {
                        "type": "STRING",
                        "description": "Concise 1-3 word reusable tag label (e.g. 'Travel day', 'Late workout'). Zero PII.",
                    },
                    "category": {
                        "type": "STRING",
                        "enum": ["context", "feel"],
                        "description": "'feel' for physical symptoms or mental/emotional states; 'context' for activities, sleep, food, or environment.",
                    },
                },
                "required": ["label", "category"],
            },
            "description": "At most 2 concise new tags ONLY for notable recurring factors not covered by existing tags.",
        },
        "summary": {
            "type": "STRING",
            "description": "Brief, plainspoken 1-line summary of the tags matched (<= 80 chars, no exclamation marks or hype).",
        },
        "completed_habit_ids": {
            "type": "ARRAY",
            "items": {"type": "STRING"},
            "description": "IDs from the user's un-reminded habits list that the note clearly confirms they completed today (never include negated mentions).",
        },
    },
    "required": ["matched_slugs", "new_tags"],
}

_LOCAL_SYNONYMS: dict[str, tuple[str, ...]] = {
    "bad_sleep": (
        "rough sleep",
        "bad sleep",
        "poor sleep",
        "slept badly",
        "barely slept",
        "couldn't sleep",
        "couldnt sleep",
        "stayed up late",
        "up late",
        "tired all day",
        "insomnia",
    ),
    "good_sleep": ("good sleep", "slept great", "slept well", "well rested", "full night"),
    "ate_protein": ("protein", "eggs", "chicken", "greek yogurt", "shake", "steak", "bacon", "tofu"),
    "skipped_meal": (
        "skipped meal",
        "skipped lunch",
        "skipped breakfast",
        "forgot to eat",
        "didn't eat",
        "didnt eat",
        "no lunch",
        "no breakfast",
    ),
    "caffeine": (
        "caffeine",
        "coffee",
        "espresso",
        "latte",
        "matcha",
        "energy drink",
        "monster",
        "celsius",
        "red bull",
        "tea",
        "soda",
    ),
    "late_meal": ("late dinner", "late meal", "ate late", "midnight snack", "late snack"),
    "alcohol": ("alcohol", "wine", "beer", "cocktail", "whiskey", "drinks", "drank"),
    "got_outside": ("outside", "outdoors", "sunlight", "sunshine", "park", "fresh air"),
    "moved": (
        "moved",
        "walk",
        "walked",
        "walking",
        "run",
        "ran",
        "running",
        "gym",
        "workout",
        "worked out",
        "exercise",
        "exercised",
        "biked",
        "bike",
        "lifted",
        "swim",
        "practice",
        "soccer",
        "basketball",
    ),
    "phone_spiral": (
        "screen spiral",
        "phone spiral",
        "doomscroll",
        "doomscrolling",
        "scrolled",
        "scrolling",
        "tiktok",
        "instagram",
        "youtube",
        "reels",
        "shorts",
        "on my phone",
    ),
    "in_flow": ("in flow", "locked in", "in the zone", "deep work", "dialed in"),
    "social": ("friends", "dinner out", "hangout", "hung out", "party", "family dinner", "social"),
    "calm": ("calm", "relaxed", "peaceful", "grounded", "steady"),
    "stressed": ("stressed", "stress", "overwhelmed", "anxious", "anxiety", "tense", "on edge"),
    "tired": ("tired", "exhausted", "fatigued", "sluggish", "drained", "sleepy", "low energy"),
    "headache": ("headache", "migraine", "head hurt", "head hurts"),
    # Legacy synonyms retained for existing accounts with older custom/default slugs
    "stuck": ("stuck", "couldn't start", "couldnt start", "procrastinat", "paralyzed"),
    "smooth": ("smooth", "even keel"),
    "flat": ("flat", "numb", "robotic"),
    "wired": ("wired", "jittery", "jitters", "heart racing", "shaky", "overstimulated"),
    "anxious": ("anxious", "anxiety", "panicky", "on edge"),
    "no_appetite": ("no appetite", "not hungry", "zero appetite"),
}


def normalize_extracted_checkin_tags(
    raw: Any,
    existing_tags: Iterable[str | dict[str, Any]],
    *,
    habits: Iterable[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ExtractionError("Model returned an invalid check-in tags payload.", status_code=502)

    valid_existing: set[str] = set()
    label_to_slug: dict[str, str] = {}
    for entry in existing_tags:
        if isinstance(entry, str):
            s = slugify_tag(entry)
            if s:
                valid_existing.add(s)
        elif isinstance(entry, dict):
            s = slugify_tag(str(entry.get("slug") or ""))
            if s:
                valid_existing.add(s)
                lbl_s = slugify_tag(str(entry.get("label") or ""))
                if lbl_s:
                    label_to_slug.setdefault(lbl_s, s)

    matched: list[str] = []
    seen_matched: set[str] = set()
    raw_matched = raw.get("matched_slugs")
    if isinstance(raw_matched, list):
        for item in raw_matched:
            slug = slugify_tag(str(item or ""))
            resolved = slug if slug in valid_existing else label_to_slug.get(slug, "")
            if resolved and resolved not in seen_matched:
                seen_matched.add(resolved)
                matched.append(resolved)
                if len(matched) >= 12:
                    break

    new_tags: list[dict[str, str]] = []
    seen_new: set[str] = set()
    raw_new = raw.get("new_tags")
    if isinstance(raw_new, list):
        for item in raw_new:
            if len(new_tags) >= 2:
                break
            if isinstance(item, str):
                label = item.strip()[:32]
                cat = "context"
            elif isinstance(item, dict):
                label = str(item.get("label") or "").strip()[:32]
                cat = str(item.get("category") or "context").strip().lower()
            else:
                continue
            if cat not in {"context", "feel"}:
                cat = "context"
            slug = slugify_tag(label)
            if not slug:
                continue
            existing_hit = slug if slug in valid_existing else label_to_slug.get(slug, "")
            if existing_hit:
                if existing_hit not in seen_matched and len(matched) < 12:
                    seen_matched.add(existing_hit)
                    matched.append(existing_hit)
                continue
            if slug in seen_new:
                continue
            seen_new.add(slug)
            new_tags.append({"slug": slug, "label": label, "category": cat})

    valid_habit_ids: set[str] = set()
    habit_title_to_id: dict[str, str] = {}
    for h in habits or ():
        if not isinstance(h, dict):
            continue
        hid = str(h.get("id") or "").strip()
        if not hid:
            continue
        valid_habit_ids.add(hid)
        title_key = str(h.get("title") or "").strip().lower()
        if title_key:
            habit_title_to_id.setdefault(title_key, hid)

    completed_habit_ids: list[str] = []
    seen_habits: set[str] = set()
    raw_completed = raw.get("completed_habit_ids")
    if isinstance(raw_completed, list) and valid_habit_ids:
        for item in raw_completed:
            raw_val = str(item or "").strip()
            resolved_h = raw_val if raw_val in valid_habit_ids else habit_title_to_id.get(raw_val.lower(), "")
            if resolved_h and resolved_h not in seen_habits:
                seen_habits.add(resolved_h)
                completed_habit_ids.append(resolved_h)

    summary = str(raw.get("summary") or "").strip()[:100]
    return {
        "matched_slugs": matched,
        "new_tags": new_tags,
        "completed_habit_ids": completed_habit_ids,
        "summary": summary,
    }


_LOCAL_CLEAN_RE = re.compile(r"[^a-z0-9\s'-]+")
_HABIT_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "from",
        "that",
        "this",
        "your",
        "have",
        "into",
        "minutes",
        "minute",
        "daily",
        "every",
        "morning",
        "evening",
        "before",
        "after",
    }
)
_NEGATION_RE = re.compile(
    r"\b(?:no|not|never|didn't|didnt|did\s+not|skipped|skip|forgot|missed|without)\b"
)
_CLAUSE_BREAK_RE = re.compile(r"[.,;!?]|\bbut\b")


def match_checkin_tags_locally(
    text: str,
    existing_tags: list[dict[str, Any]],
    *,
    habits: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Deterministic local keyword/synonym fallback when Gemini extraction is unavailable."""
    hay = f" {_LOCAL_CLEAN_RE.sub(' ', str(text or '').lower())} "
    matched: list[str] = []
    seen: set[str] = set()

    for tag in existing_tags:
        slug = slugify_tag(str(tag.get("slug") or ""))
        if not slug or slug in seen:
            continue
        label = str(tag.get("label") or "").strip().lower()
        phrases: list[str] = []
        if label:
            phrases.append(label)
        slug_phrase = slug.replace("_", " ")
        if slug_phrase and slug_phrase not in phrases:
            phrases.append(slug_phrase)
        phrases.extend(_LOCAL_SYNONYMS.get(slug, ()))

        for phrase in phrases:
            clean_p = phrase.strip().lower()
            if len(clean_p) < 3:
                continue
            if re.search(rf"(?<![a-z0-9]){re.escape(clean_p)}(?![a-z0-9])", hay):
                seen.add(slug)
                matched.append(slug)
                break
        if len(matched) >= 12:
            break

    raw_lower = f" {str(text or '').lower()} "
    completed_habit_ids: list[str] = []
    for h in habits or ():
        hid = str(h.get("id") or "").strip()
        title_clean = _LOCAL_CLEAN_RE.sub(" ", str(h.get("title") or "").lower()).strip()
        if not hid or not title_clean:
            continue
        candidates = [title_clean]
        for tok in title_clean.split():
            if len(tok) >= 5 and tok not in _HABIT_STOPWORDS and tok not in candidates:
                candidates.append(tok)
        for phrase in candidates:
            m = re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", raw_lower)
            if not m:
                continue
            prefix = raw_lower[max(0, m.start() - 36) : m.start()]
            clause = _CLAUSE_BREAK_RE.split(prefix)[-1]
            if _NEGATION_RE.search(clause):
                continue
            completed_habit_ids.append(hid)
            break

    return {
        "matched_slugs": matched,
        "new_tags": [],
        "completed_habit_ids": completed_habit_ids,
        "summary": (
            f"Matched {len(matched)} tag{'' if len(matched) == 1 else 's'} locally."
            if matched
            else "Saved check-in note."
        ),
    }


def _build_checkin_tags_prompt(
    existing_tags: list[dict[str, Any]],
    habits: list[dict[str, Any]] | None = None,
) -> str:
    tag_lines = [
        f"- `{t['slug']}`: {t['label']} [{t.get('category', 'context')}]"
        for t in existing_tags[:60]
        if t.get("slug")
    ]
    tags_block = "\n".join(tag_lines) or "(none yet)"
    habit_lines = [
        f"- `{h['id']}`: {h['title']}" + (f" — {h['rule_text']}" if h.get("rule_text") else "")
        for h in (habits or ())[:20]
        if h.get("id") and h.get("title")
    ]
    habits_section = (
        "\n\nHabits without a reminder (put an ID in `completed_habit_ids` ONLY if the note clearly "
        "confirms they did that habit today; ignore negated mentions):\n"
        + "\n".join(habit_lines)
        if habit_lines
        else ""
    )
    return (
        "Match a user's casual daily check-in note in a personal habits and self-tracking app to their existing tags, "
        "and optionally create at most 2 concise new tags for notable recurring factors not already covered.\n\n"
        f"Existing tags:\n{tags_block}{habits_section}\n\n"
        "Rules:\n"
        "- Prefer matching existing tag slugs by natural meaning/synonyms (e.g., 'up till 2am' -> `bad_sleep`, "
        "'eggs' -> `ate_protein`, 'coffee/tea' -> `caffeine`, 'gym/walk/run' -> `moved`, "
        "'scrolled phone' -> `phone_spiral`, 'overwhelmed' -> `stressed`).\n"
        "- Only return slugs in `matched_slugs` that appear verbatim in the Existing tags list above.\n"
        "- Do NOT match tags that are negated (e.g. 'no coffee today' must NOT match `caffeine`; "
        "'did not get outside' must NOT match `got_outside`).\n"
        "- Only put items in `new_tags` (0 to 2 max) if the user clearly describes a reusable factor, activity, "
        "trigger, or symptom worth tracking over time that has no close match above. Keep labels 1-3 words, "
        "sentence/title case, zero personal names or PII.\n"
        "- Keep `summary` calm, factual, <= 80 chars, with no exclamation marks.\n"
        "- Return strictly valid JSON matching the schema."
    )


class FocusExtractor:
    """Direct Gemini structured extractor for Daily Check-In auto-tagging."""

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
        snippet_text: str = "",
        empty_message: str = "Provide a check-in note first.",
    ) -> dict[str, Any]:
        api_key = self.settings.gemini_api_key.strip()
        if not api_key:
            raise ExtractionError(
                "AI tag matching unavailable (GEMINI_API_KEY is not configured).",
                status_code=503,
            )

        clean_snippet = str(snippet_text or "").strip()[:6000]
        if not clean_snippet:
            raise ExtractionError(empty_message, status_code=400)

        return extract_structured_json(
            api_key=api_key,
            system_prompt=system_prompt,
            response_schema=response_schema,
            text=clean_snippet,
            model=self.model,
            timeout=self.timeout_seconds,
            max_bytes=MAX_EXTRACT_BYTES,
        )

    def extract_checkin_tags(
        self,
        *,
        text: str,
        existing_tags: list[dict[str, Any]],
        habits: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        clean = str(text or "").strip()[:1500]
        if not clean:
            raise ExtractionError("Write a quick check-in note first.", status_code=400)
        parsed = self._run_extract(
            system_prompt=_build_checkin_tags_prompt(existing_tags, habits=habits),
            response_schema=CHECKIN_TAGS_RESPONSE_SCHEMA,
            snippet_text=clean,
            empty_message="Write a quick check-in note first.",
        )
        return {
            "extracted": normalize_extracted_checkin_tags(parsed, existing_tags, habits=habits),
            "model": self.model,
        }


__all__ = [
    "CHECKIN_TAGS_RESPONSE_SCHEMA",
    "FocusExtractor",
    "HELIUM_MODEL",
    "MAX_EXTRACT_BYTES",
    "match_checkin_tags_locally",
    "normalize_extracted_checkin_tags",
]
