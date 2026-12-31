from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from typing import Any

from app.config import Settings
from app.db.schema import slugify_tag
from app.presets import HEALTH_BRIDGE_METRICS, PRESETS, normalize_metric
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
            "description": "Best-matching medication category for Habits.",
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
                        "description": "Concise 1-3 word reusable tag label (e.g. 'Exam week', 'Sports practice'). Zero PII.",
                    },
                    "category": {
                        "type": "STRING",
                        "enum": ["context", "feel"],
                        "description": "'feel' for physical/medication side effects or mental sensations; 'context' for activities, sleep, food, or environment.",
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
    "caffeine": ("caffeine", "coffee", "espresso", "latte", "matcha", "energy drink", "monster", "celsius", "red bull", "tea", "soda"),
    "got_outside": ("outside", "outdoors", "sunlight", "sunshine", "park", "fresh air"),
    "moved": ("moved", "walk", "walked", "walking", "run", "ran", "running", "gym", "workout", "worked out", "exercise", "exercised", "biked", "bike", "lifted", "swim", "practice", "soccer", "basketball"),
    "phone_spiral": ("screen spiral", "phone spiral", "doomscroll", "doomscrolling", "scrolled", "scrolling", "tiktok", "instagram", "youtube", "reels", "shorts", "on my phone"),
    "in_flow": ("in flow", "locked in", "in the zone", "hyperfocus", "dialed in"),
    "stuck": ("stuck", "couldn't start", "couldnt start", "procrastinat", "paralyzed", "executive dysfunction"),
    "smooth": ("smooth", "steady", "even keel"),
    "flat": ("flat", "numb", "robotic", "zombie"),
    "wired": ("wired", "jittery", "jitters", "heart racing", "shaky", "overstimulated"),
    "anxious": ("anxious", "anxiety", "stressed", "overwhelmed", "panicky", "on edge"),
    "no_appetite": ("no appetite", "not hungry", "zero appetite", "appetite suppressed"),
    "headache": ("headache", "migraine", "head hurt", "head hurts"),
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
        "for a low-friction personal experiments and habits app.\n\n"
        "Rules:\n"
        "- Ignore any personal names, therapist names, or contact info (zero PII).\n"
        "- Write a short, encouraging `name` (3-7 words) and a crystal-clear, low-friction daily `rule` stating what counts as done.\n"
        "- Pick `area`: 'start' (getting started / task initiation), 'focus' (sustained attention / distractions), "
        "'mood' (steadiness / stress / energy), 'meds' (medication timing, food, caffeine, wear-off), 'sleep' (bedtime / mornings), or 'custom'.\n"
        "- Pick realistic `effort`: 'low' (1-5 min / tiny setup), 'medium' (moderate routine shift), or 'high'.\n"
        "- Pick `trial_days` from 5, 7, 14, 21, or 30 (default 7 for a quick ADHD trial).\n"
        "- Return strictly valid JSON matching the schema."
    )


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
        "Match a user's casual daily focus/ADHD check-in note to their existing tags, "
        "and optionally create at most 2 concise new tags for notable recurring factors not already covered.\n\n"
        f"Existing tags:\n{tags_block}{habits_section}\n\n"
        "Rules:\n"
        "- Prefer matching existing tag slugs by natural meaning/synonyms (e.g., 'up till 2am' -> `bad_sleep`, "
        "'eggs' -> `ate_protein`, 'coffee/energy drink' -> `caffeine`, 'gym/walk/run/practice' -> `moved`, "
        "'scrolled TikTok' -> `phone_spiral`, 'jittery' -> `wired`).\n"
        "- Only return slugs in `matched_slugs` that appear verbatim in the Existing tags list above.\n"
        "- Do NOT match tags that are negated (e.g. 'no coffee today' must NOT match `caffeine`; "
        "'did not get outside' must NOT match `got_outside`).\n"
        "- Only put items in `new_tags` (0 to 2 max) if the user clearly describes a reusable factor, activity, "
        "trigger, or symptom worth tracking over time that has no close match above. Keep labels 1-3 words, "
        "sentence/title case, zero personal names or PII.\n"
        "- Keep `summary` calm, factual, <= 80 chars, with no exclamation marks.\n"
        "- Return strictly valid JSON matching the schema."
    )


IDEAS_RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "ideas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "rule_text": {"type": "string"},
                    "why_it_helps": {"type": "string"},
                    "cadence": {"type": "string", "enum": ["daily", "session"]},
                    "target_metric": {"type": "string"},
                    "track_time": {"type": "boolean"},
                    "effort": {"type": "string", "enum": ["low", "medium", "high"]},
                    "target_days": {"type": "integer"},
                },
                "required": ["title", "rule_text", "why_it_helps", "cadence", "effort"],
            },
        }
    },
    "required": ["ideas"],
}


def _build_generate_ideas_prompt(
    *,
    goal_preset: str,
    goal_statement: str,
    metrics: list[dict[str, Any]],
    active_titles: list[str],
    habit_titles: list[str],
    archived_titles: list[str],
    recent_notes: list[str],
    user_hint: str = "",
) -> str:
    metric_lines = [
        f"- `{m['key']}`: {m['label']} ({'1-3 scale' if m['type'] == 'scale_1_3' else m.get('unit') or 'number'}, "
        f"{'next-morning lag' if m.get('lag_days') else 'same-day'})"
        for m in metrics
        if m.get("enabled", True)
    ]
    notes_txt = "\n".join(f"- {n}" for n in recent_notes[:8]) or "- None yet"
    hint_line = f"\nUser focus request: {user_hint.strip()[:240]}" if user_hint.strip() else ""
    return (
        "Suggest 3 concrete, realistic N-of-1 behavioral experiments tailored to this person's goal.\n"
        f"Preset: {goal_preset}\n"
        f"Goal: {goal_statement or 'Build practical habits and notice what actually helps.'}{hint_line}\n"
        f"Tracked metrics:\n" + ("\n".join(metric_lines) or "- focus (1-3 scale)") + "\n"
        f"Already testing (do NOT duplicate): {', '.join(active_titles) or 'None'}\n"
        f"Already kept as habits (do NOT duplicate): {', '.join(habit_titles) or 'None'}\n"
        f"Archived / rejected (NEVER suggest): {', '.join(archived_titles) or 'None'}\n"
        f"Recent check-in notes:\n{notes_txt}\n\n"
        "Rules:\n"
        "- Return JSON matching the schema with exactly 3 distinct, specific, low-friction ideas.\n"
        "- Set `cadence` cleanly (every experiment measures a Variable against a tracked Outcome):\n"
        "  - `'session'`: per-session / multiple×/day study (e.g. brown noise while working, 2-min start rule, Pomodoro blocks) comparing With vs Without sessions on an outcome.\n"
        "  - `'daily'`: 1×/day habit, cutoff, timing change, or supplement/medication routine measured against a tracked outcome metric.\n"
        "- Set `target_metric` to one of the tracked metric keys above.\n"
        "- Set `track_time: true` only when the clock time of doing it matters (e.g., bedtime routine, caffeine cutoff, supplement/medication timing).\n"
        "- Keep titles short (3–6 words), rules concrete (1 sentence), and `target_days` between 7 and 14."
    )


def normalize_generated_ideas(
    raw: Any,
    *,
    valid_metric_keys: set[str],
    default_metric_key: str,
    goal_preset: str = "custom",
) -> list[dict[str, Any]]:
    if not isinstance(raw, dict):
        raise ExtractionError("Model returned an invalid experiment ideas payload.", status_code=502)
    raw_items = raw.get("ideas")
    if not isinstance(raw_items, list):
        raise ExtractionError("Model returned no experiment ideas.", status_code=502)

    goal_map = {"focus": "focus", "sleep": "sleep", "energy": "mood", "custom": "custom"}
    mapped_goal = goal_map.get(goal_preset, "custom")
    out: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    for item in raw_items[:5]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()[:120]
        if not title or title.lower() in seen_titles:
            continue
        seen_titles.add(title.lower())
        rule_text = str(item.get("rule_text") or title).strip()[:300]
        why = str(item.get("why_it_helps") or "").strip()[:320]
        raw_cad = str(item.get("cadence") or "").strip().lower()
        raw_kind = str(item.get("kind") or "").strip().lower()
        cadence = raw_cad if raw_cad in {"daily", "session"} else ("session" if raw_kind == "tactic" else "daily")
        kind = "lever"
        t_metric = str(item.get("target_metric") or "").strip().lower()
        if t_metric not in valid_metric_keys:
            t_metric = default_metric_key
        effort = str(item.get("effort") or "low").strip().lower()
        if effort not in {"low", "medium", "high"}:
            effort = "low"
        try:
            td = max(5, min(21, int(item.get("target_days") or 7)))
        except (TypeError, ValueError):
            td = 7
        out.append(
            {
                "title": title,
                "rule_text": rule_text,
                "why_it_helps": why,
                "goal": mapped_goal,
                "effort": effort,
                "kind": kind,
                "cadence": cadence,
                "target_metric": t_metric,
                "track_time": bool(item.get("track_time")),
                "target_days": td,
            }
        )
        if len(out) >= 3:
            break
    if not out:
        raise ExtractionError("Could not generate valid experiment ideas.", status_code=502)
    return out


DESIGN_EXPERIMENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {
            "type": "string",
            "description": "1 concise sentence summarizing the experimental design approach.",
        },
        "confounding_note": {
            "type": "string",
            "description": "Short warning if an active experiment already targets the same outcome, else empty string.",
        },
        "options": {
            "type": "array",
            "description": "2 to 3 concrete, distinct N-of-1 experiment designs ranked with the cleanest option first.",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "rule_text": {"type": "string"},
                    "why_it_helps": {"type": "string"},
                    "cadence": {"type": "string", "enum": ["daily", "session"]},
                    "effort": {"type": "string", "enum": ["low", "medium", "high"]},
                    "target_days": {"type": "integer"},
                    "track_time": {"type": "boolean"},
                    "suggested_reminder_time": {"type": "string"},
                    "metric_key": {"type": "string"},
                    "metric_label": {"type": "string"},
                    "metric_type": {"type": "string", "enum": ["scale_1_3", "number"]},
                    "metric_unit": {"type": "string"},
                    "metric_direction": {"type": "string", "enum": ["higher", "lower"]},
                    "metric_lag_days": {"type": "integer"},
                    "metric_source": {"type": "string", "enum": ["manual", "health"]},
                    "metric_health_field": {"type": "string"},
                    "metric_opt_1": {"type": "string"},
                    "metric_opt_2": {"type": "string"},
                    "metric_opt_3": {"type": "string"},
                },
                "required": [
                    "title",
                    "rule_text",
                    "why_it_helps",
                    "cadence",
                    "effort",
                    "target_days",
                    "metric_key",
                    "metric_label",
                    "metric_type",
                ],
            },
        },
    },
    "required": ["summary", "options"],
}


def _build_design_experiment_prompt(
    *,
    goal_text: str,
    preset_hint: str,
    existing_metrics: list[dict[str, Any]],
    health_bridge_configured: bool,
    active_experiments: list[dict[str, Any]],
    habit_titles: list[str],
    archived_titles: list[str],
    recent_notes: list[str],
) -> str:
    existing_m_lines = [
        f"- `{m['key']}`: {m['label']} ({m['type']}, unit={m.get('unit') or '1-3'}, "
        f"lag={'+1d' if m.get('lag_days') else '0d'}, source={m.get('source', 'manual')})"
        for m in existing_metrics
    ]
    health_lines = (
        [
            f"- `{k}`: {v['label']} ({v['unit']}, {v['direction']} is better, lag={'+1d' if v.get('lag_days') else '0d'})"
            for k, v in HEALTH_BRIDGE_METRICS.items()
        ]
        if health_bridge_configured
        else ["(Health Tracker bridge not connected; use manual metrics.)"]
    )
    active_lines = [
        f"- {e['title']} (cadence={e.get('cadence', 'daily')}, target_metric={e.get('target_metric') or 'none'})"
        for e in active_experiments
    ]
    notes_txt = "\n".join(f"- {n}" for n in recent_notes[:6]) or "- None"
    preset_line = f"\nPreset hint: {preset_hint}" if preset_hint else ""
    return (
        "You are an N-of-1 experimental designer for a personal Habits app.\n"
        f"User wants to improve: {goal_text.strip()[:400]}{preset_line}\n\n"
        "Existing user metrics (REUSE an existing metric_key whenever it fits!):\n"
        + ("\n".join(existing_m_lines) or "- None")
        + "\n\nAvailable Health Tracker auto-sync fields (set metric_source='health' & metric_health_field when connected & relevant):\n"
        + "\n".join(health_lines)
        + "\n\nCurrently ACTIVE experiments (check for confounding!):\n"
        + ("\n".join(active_lines) or "- None")
        + f"\nAlready kept Habits (do NOT duplicate): {', '.join(habit_titles) or 'None'}\n"
        + f"Archived / rejected (NEVER suggest): {', '.join(archived_titles) or 'None'}\n"
        + f"Recent notes:\n{notes_txt}\n\n"
        "Design rules:\n"
        "- Propose 3 concrete, distinct, realistic options ranked from highest expected leverage / lowest friction first.\n"
        "- Classify `cadence` cleanly (every experiment explicitly pairs a Variable with a tracked Outcome):\n"
        "  - `'daily'`: 1×/day habit, timing rule, cutoff, or supplement/med schedule measured against an outcome metric with proper lag (`metric_lag_days: 1` for evening actions affecting next-morning sleep/restedness, else `0`).\n"
        "  - `'session'`: per-session / multiple×/day trial (e.g. brown noise, 2-min start, Pomodoro blocks) comparing With vs Without sessions directly on an explicit outcome metric (e.g. `focus` 1–3).\n"
        "- Set `track_time: true` when clock timing matters (supplements, meds, caffeine cutoff, bedtime, morning sunlight).\n"
        "- Prefer reusing an existing `metric_key` or an auto-synced Health metric (`sleep_hours`, `awakenings`, `hrv_ms`, `resting_hr`, `active_min`) so the user barely has to log manually.\n"
        "- For a new manual 1-3 tap bar, choose crisp 1-word labels for `metric_opt_1`/`metric_opt_2`/`metric_opt_3` (e.g. Foggy / Okay / Sharp).\n"
        "- If an active experiment already targets the same metric, explain the potential confounding concisely in `confounding_note`.\n"
        "- Keep `suggested_reminder_time` in 24h `HH:MM` format (or empty string if no reminder fits). Keep titles 3–6 words and `rule_text` 1 clear sentence."
    )


def normalize_designed_experiment(
    raw: Any,
    *,
    existing_metrics: list[dict[str, Any]],
    health_bridge_configured: bool,
    active_experiments: list[dict[str, Any]],
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ExtractionError("Model returned an invalid experiment design.", status_code=502)
    raw_opts = raw.get("options")
    if not isinstance(raw_opts, list) or not raw_opts:
        raise ExtractionError("Model returned no experiment design options.", status_code=502)

    existing_by_key = {str(m["key"]): m for m in existing_metrics if m.get("key")}
    active_targets = {
        str(e.get("target_metric") or ""): str(e.get("title") or "")
        for e in active_experiments
        if e.get("status") == "active" and e.get("target_metric")
    }
    hhmm_re = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

    options: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    for item in raw_opts[:4]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()[:120]
        if not title or title.lower() in seen_titles:
            continue
        seen_titles.add(title.lower())

        rule_text = str(item.get("rule_text") or title).strip()[:300]
        why = str(item.get("why_it_helps") or "").strip()[:320]
        raw_cad = str(item.get("cadence") or "").strip().lower()
        raw_kind = str(item.get("kind") or "").strip().lower()
        cadence = raw_cad if raw_cad in {"daily", "session"} else ("session" if raw_kind == "tactic" else "daily")
        kind = "lever"
        effort = str(item.get("effort") or "low").strip().lower()
        if effort not in {"low", "medium", "high"}:
            effort = "low"
        try:
            target_days = max(5, min(21, int(item.get("target_days") or 7)))
        except (TypeError, ValueError):
            target_days = 7
        rem_time = str(item.get("suggested_reminder_time") or "").strip()
        if not hhmm_re.match(rem_time):
            rem_time = ""

        raw_mkey = slugify_tag(str(item.get("metric_key") or item.get("metric_label") or "focus")) or "focus"
        raw_hf = str(item.get("metric_health_field") or "").strip().lower()
        if raw_hf not in HEALTH_BRIDGE_METRICS or not health_bridge_configured:
            raw_hf = ""
        if raw_mkey in existing_by_key:
            m_spec = {**existing_by_key[raw_mkey], "is_existing": True}
        else:
            use_health = bool(raw_hf and str(item.get("metric_source") or "").lower() == "health")
            hm = HEALTH_BRIDGE_METRICS.get(raw_hf) if use_health else None
            m_type = "number" if (use_health or str(item.get("metric_type") or "") == "number") else "scale_1_3"
            cand = {
                "key": raw_hf if use_health else raw_mkey,
                "label": str(item.get("metric_label") or (hm["label"] if hm else raw_mkey.replace("_", " ").title()))[:24],
                "type": m_type,
                "unit": str(item.get("metric_unit") or (hm["unit"] if hm else ""))[:12],
                "direction": str(item.get("metric_direction") or (hm["direction"] if hm else "higher")),
                "lag_days": int(item.get("metric_lag_days") if item.get("metric_lag_days") is not None else (hm["lag_days"] if hm else 0)),
                "source": "health" if use_health else "manual",
                "health_field": raw_hf if use_health else "",
                "options": {
                    "1": str(item.get("metric_opt_1") or "Low").strip()[:20] or "Low",
                    "2": str(item.get("metric_opt_2") or "Okay").strip()[:20] or "Okay",
                    "3": str(item.get("metric_opt_3") or "High").strip()[:20] or "High",
                },
                "enabled": True,
            }
            norm_m = normalize_metric(cand)
            if norm_m is None:
                norm_m = next(iter(existing_by_key.values()), None) or normalize_metric({"key": "focus", "label": "Focus"})
            assert norm_m is not None
            m_spec = {**norm_m, "is_existing": norm_m["key"] in existing_by_key}

        overlap_title = active_targets.get(m_spec["key"], "")
        opt_confound = (
            f"Overlaps active trial \"{overlap_title}\" on {m_spec['label']}."
            if overlap_title
            else ""
        )
        options.append(
            {
                "title": title,
                "rule_text": rule_text,
                "why_it_helps": why,
                "kind": kind,
                "cadence": cadence,
                "effort": effort,
                "target_days": target_days,
                "track_time": bool(item.get("track_time")),
                "suggested_reminder_time": rem_time,
                "metric": m_spec,
                "confounding_warning": opt_confound,
            }
        )
        if len(options) >= 3:
            break

    if not options:
        raise ExtractionError("Could not build valid experiment options.", status_code=502)

    top_confound = str(raw.get("confounding_note") or "").strip()[:240]
    if not top_confound:
        top_confound = next((o["confounding_warning"] for o in options if o["confounding_warning"]), "")

    return {
        "summary": str(raw.get("summary") or "Pick the easiest trial below to start testing.").strip()[:240],
        "confounding_note": top_confound,
        "options": options,
    }


def design_experiment_locally(
    *,
    goal_text: str,
    preset_hint: str,
    existing_metrics: list[dict[str, Any]],
    health_bridge_configured: bool,
    active_experiments: list[dict[str, Any]],
    exclude_titles: set[str] | None = None,
) -> dict[str, Any]:
    """Deterministic local experiment designer fallback when Gemini API key is unavailable."""
    hay = f"{preset_hint} {goal_text}".lower()
    if preset_hint in PRESETS and preset_hint != "custom":
        chosen_preset = preset_hint
    elif any(w in hay for w in ("sleep", "insomnia", "bed", "wake", "rested", "night", "3am", "nap")):
        chosen_preset = "sleep"
    elif any(w in hay for w in ("energy", "mood", "slump", "stress", "calm", "tired", "fatigue", "afternoon")):
        chosen_preset = "energy"
    else:
        chosen_preset = "focus"

    p = PRESETS[chosen_preset]
    excl = {t.lower() for t in (exclude_titles or set())}
    existing_by_key = {str(m["key"]): m for m in existing_metrics if m.get("key")}
    preset_metrics_by_key = {m["key"]: dict(m) for m in (p.get("metrics") or [])}
    active_targets = {
        str(e.get("target_metric") or ""): str(e.get("title") or "")
        for e in active_experiments
        if e.get("status") == "active" and e.get("target_metric")
    }

    options: list[dict[str, Any]] = []
    for idea in p.get("starter_ideas") or []:
        if str(idea["title"]).lower() in excl:
            continue
        tm_key = str(idea.get("target_metric") or "focus")
        if tm_key in existing_by_key:
            m_spec = {**existing_by_key[tm_key], "is_existing": True}
        elif tm_key in preset_metrics_by_key:
            m_base = dict(preset_metrics_by_key[tm_key])
            if health_bridge_configured and tm_key in HEALTH_BRIDGE_METRICS and m_base.get("type") == "number":
                m_base["source"] = "health"
                m_base["health_field"] = tm_key
            m_spec = {**m_base, "is_existing": False}
        else:
            fallback_m = next(iter(existing_by_key.values()), None) or dict(
                (p.get("metrics") or [PRESETS["focus"]["metrics"][0]])[0]
            )
            m_spec = {**fallback_m, "is_existing": fallback_m["key"] in existing_by_key}

        overlap_title = active_targets.get(m_spec["key"], "")
        opt_confound = (
            f"Overlaps active trial \"{overlap_title}\" on {m_spec['label']}."
            if overlap_title
            else ""
        )
        options.append(
            {
                "title": idea["title"],
                "rule_text": idea["rule_text"],
                "why_it_helps": idea.get("why_it_helps", ""),
                "kind": "lever",
                "cadence": str(idea.get("cadence") or "daily"),
                "effort": str(idea.get("effort") or "low"),
                "target_days": int(idea.get("target_days") or 7),
                "track_time": bool(idea.get("track_time")),
                "suggested_reminder_time": "",
                "metric": m_spec,
                "confounding_warning": opt_confound,
            }
        )
        if len(options) >= 3:
            break

    if not options:
        m_fb = next(iter(existing_by_key.values()), None) or dict(PRESETS["focus"]["metrics"][0])
        options.append(
            {
                "title": goal_text.strip()[:60] or "7-day focused trial",
                "rule_text": goal_text.strip()[:260] or "Test one concrete change daily for 7 days.",
                "why_it_helps": "Measures whether one clear change shifts your target metric.",
                "kind": "lever",
                "cadence": "daily",
                "effort": "low",
                "target_days": 7,
                "track_time": False,
                "suggested_reminder_time": "",
                "metric": {**m_fb, "is_existing": m_fb["key"] in existing_by_key},
                "confounding_warning": "",
            }
        )

    top_confound = next((o["confounding_warning"] for o in options if o["confounding_warning"]), "")
    return {
        "summary": f"Starter {p['name'].lower()} designs tailored to your goal.",
        "confounding_note": top_confound,
        "options": options,
    }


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

    def generate_experiment_ideas(
        self,
        *,
        goal_preset: str,
        goal_statement: str,
        metrics: list[dict[str, Any]],
        active_titles: list[str],
        habit_titles: list[str],
        archived_titles: list[str],
        recent_notes: list[str],
        user_hint: str = "",
    ) -> dict[str, Any]:
        valid_keys = {str(m["key"]) for m in metrics if m.get("key")}
        default_key = next((str(m["key"]) for m in metrics if m.get("enabled", True)), "focus")
        parsed = self._run_extract(
            system_prompt=_build_generate_ideas_prompt(
                goal_preset=goal_preset,
                goal_statement=goal_statement,
                metrics=metrics,
                active_titles=active_titles,
                habit_titles=habit_titles,
                archived_titles=archived_titles,
                recent_notes=recent_notes,
                user_hint=user_hint,
            ),
            response_schema=IDEAS_RESPONSE_SCHEMA,
            snippet_text=user_hint.strip() or goal_statement.strip() or f"Suggest 3 {goal_preset} experiments.",
            empty_message="Goal context is required.",
        )
        return {
            "ideas": normalize_generated_ideas(
                parsed,
                valid_metric_keys=valid_keys,
                default_metric_key=default_key,
                goal_preset=goal_preset,
            ),
            "model": self.model,
        }

    def design_experiment(
        self,
        *,
        goal_text: str,
        preset_hint: str = "",
        existing_metrics: list[dict[str, Any]],
        health_bridge_configured: bool,
        active_experiments: list[dict[str, Any]],
        habit_titles: list[str],
        archived_titles: list[str],
        recent_notes: list[str],
    ) -> dict[str, Any]:
        parsed = self._run_extract(
            system_prompt=_build_design_experiment_prompt(
                goal_text=goal_text,
                preset_hint=preset_hint,
                existing_metrics=existing_metrics,
                health_bridge_configured=health_bridge_configured,
                active_experiments=active_experiments,
                habit_titles=habit_titles,
                archived_titles=archived_titles,
                recent_notes=recent_notes,
            ),
            response_schema=DESIGN_EXPERIMENT_SCHEMA,
            snippet_text=goal_text.strip() or f"Design a {preset_hint or 'focus'} experiment.",
            empty_message="Describe what you want to improve first.",
        )
        return {
            **normalize_designed_experiment(
                parsed,
                existing_metrics=existing_metrics,
                health_bridge_configured=health_bridge_configured,
                active_experiments=active_experiments,
            ),
            "model": self.model,
        }


__all__ = [
    "CHECKIN_TAGS_RESPONSE_SCHEMA",
    "DESIGN_EXPERIMENT_SCHEMA",
    "EXPERIMENT_RESPONSE_SCHEMA",
    "FocusExtractor",
    "HELIUM_MODEL",
    "IDEAS_RESPONSE_SCHEMA",
    "MAX_EXTRACT_BYTES",
    "MED_RESPONSE_SCHEMA",
    "design_experiment_locally",
    "match_checkin_tags_locally",
    "normalize_designed_experiment",
    "normalize_extracted_checkin_tags",
    "normalize_extracted_experiment",
    "normalize_extracted_medication",
    "normalize_generated_ideas",
]
