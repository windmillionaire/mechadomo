"""Guided planning helper: neutral, realistic time estimation and tradeoff notes.

Combines deterministic math (planner.py) with lightweight structured Gemini JSON
calls for brain-dump unpacking, estimate reality checks, and concise tradeoff
phrasing. Every function has a clean offline/no-API-key fallback.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, timedelta
from typing import Any

import requests

from app.config import Settings
from app.db import VALID_EFFORTS, VALID_SLOTS, VALID_TIERS
from app.planner import WEEKDAY_NAMES, format_minutes_short
from toolbox_core.gemini_extract import (
    DEFAULT_GEMINI_MODEL,
    ExtractionError,
    extract_structured_json,
    prepare_media_part,
)

logger = logging.getLogger("schedule.guided")

DRAFT_MODEL = "gemini-4-neon"
DRAFT_THINKING_LEVEL = "MEDIUM"
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

GUIDE_VOICE = """You are a calm, practical scheduling guide helping someone turn a pile of obligations, homework, errands, and personal want-tos into a realistic multi-day plan.
Voice rules:
- Plain, matter-of-fact, respectful, peer-level. Works naturally for a teenager on school break or an adult planning a busy week.
- Short sentences. No cheerleading, praise, exclamation marks, emoji, guilt, or lecturing ("You've got this!", "Great job!", "Make sure you finish homework before fun!").
- Treat fun, hobbies, and rest as legitimate parts of a realistic day.
- Be honest about time: people consistently underestimate essays, studying, and open-ended projects. Suggest realistic durations and concrete 25-50 minute chunks when an item is big or vague.
- Plain English only; never mention JSON, IDs, schemas, or internal mechanics."""

PARSE_DUMP_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "tasks": {
            "type": "ARRAY",
            "description": "Structured tasks extracted from the user's brain dump, with realistic time estimates.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "title": {"type": "STRING", "description": "Short, concrete action title."},
                    "tier": {
                        "type": "STRING",
                        "description": "One of: must (hard deadline/obligation), should (important/ongoing), want (hobby/fun/rest/social).",
                    },
                    "tag": {"type": "STRING", "description": "Short category tag from the user's tag list or empty string."},
                    "effort": {"type": "STRING", "description": "One of: light, medium, deep."},
                    "est_minutes": {
                        "type": "INTEGER",
                        "description": "Realistic duration in minutes (10 to 240, multiples of 5 or 15).",
                    },
                    "due_date": {
                        "type": "STRING",
                        "description": "YYYY-MM-DD if the user stated a deadline, otherwise empty string.",
                    },
                    "preferred_date": {
                        "type": "STRING",
                        "description": "YYYY-MM-DD if the user explicitly tied the item to a specific day, otherwise empty string.",
                    },
                    "preferred_slot": {
                        "type": "STRING",
                        "description": "One of: anytime, morning, afternoon, evening.",
                    },
                    "estimate_note": {
                        "type": "STRING",
                        "description": "Optional brief reality-check note (<= 16 words) if the estimate may surprise the user, else empty string.",
                    },
                    "split_suggestion": {
                        "type": "ARRAY",
                        "description": "If the task is vague or >= 75 minutes, propose 2-4 concrete 20-50m sub-chunks; otherwise empty array.",
                        "items": {
                            "type": "OBJECT",
                            "properties": {
                                "title": {"type": "STRING"},
                                "est_minutes": {"type": "INTEGER"},
                                "effort": {"type": "STRING"},
                            },
                            "required": ["title", "est_minutes", "effort"],
                        },
                    },
                },
                "required": [
                    "title",
                    "tier",
                    "tag",
                    "effort",
                    "est_minutes",
                    "due_date",
                    "preferred_date",
                    "preferred_slot",
                    "estimate_note",
                    "split_suggestion",
                ],
            },
        },
        "day_hints": {
            "type": "ARRAY",
            "description": "Optional fixed commitments or availability hints mentioned in the dump (e.g. 'Dinner out 6pm').",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "date": {"type": "STRING", "description": "YYYY-MM-DD within the horizon."},
                    "anchor": {"type": "STRING", "description": "Short fixed event note."},
                    "suggested_energy": {"type": "STRING", "description": "light, normal, or high."},
                },
                "required": ["date", "anchor", "suggested_energy"],
            },
        },
    },
    "required": ["tasks", "day_hints"],
}

REALITY_CHECK_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "headline": {"type": "STRING", "description": "Short factual 5-10 word summary of fit."},
        "observation": {
            "type": "STRING",
            "description": "1-3 short plain sentences naming the real numbers and any bottlenecks or missing downtime.",
        },
        "suggestions": {
            "type": "ARRAY",
            "description": "1-3 concrete, specific adjustment options (<= 18 words each).",
            "items": {"type": "STRING"},
        },
    },
    "required": ["headline", "observation", "suggestions"],
}

PLAN_NOTE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "note": {
            "type": "STRING",
            "description": "1-2 short plain sentences explaining the main placement choices and any overflow to Backlog.",
        }
    },
    "required": ["note"],
}

TASK_EXTRACT_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "title": {
            "type": "STRING",
            "description": "Short, concrete, actionable task title (<= 180 chars).",
        },
        "tier": {
            "type": "STRING",
            "enum": ["must", "should", "want"],
            "description": "must (hard deadline/obligation), should (important/ongoing), or want (hobby/fun/rest/social).",
        },
        "est_minutes": {
            "type": "INTEGER",
            "description": "Realistic duration in minutes (5 to 480, multiples of 5 or 15).",
        },
        "scheduled_date": {
            "type": "STRING",
            "description": "YYYY-MM-DD if the input specifies a day to work on this task, otherwise empty string.",
        },
        "slot": {
            "type": "STRING",
            "enum": ["anytime", "morning", "afternoon", "evening"],
            "description": "Preferred time of day: anytime, morning, afternoon, or evening.",
        },
        "effort": {
            "type": "STRING",
            "enum": ["light", "medium", "deep"],
            "description": "Focus level required: light, medium, or deep.",
        },
        "tag": {
            "type": "STRING",
            "description": "Best matching tag from the user's tag list, or empty string if none fit.",
        },
        "due_date": {
            "type": "STRING",
            "description": "YYYY-MM-DD deadline if mentioned, otherwise empty string.",
        },
        "notes": {
            "type": "STRING",
            "description": "Concise helpful details from the input (links, chapter pages, submission notes, time/location), or empty string.",
        },
    },
    "required": [
        "title",
        "tier",
        "est_minutes",
        "scheduled_date",
        "slot",
        "effort",
        "tag",
        "due_date",
        "notes",
    ],
}

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _clean_valid_date(raw: Any) -> str:
    txt = str(raw or "").strip()
    if not _ISO_DATE_RE.match(txt):
        return ""
    try:
        date.fromisoformat(txt)
    except ValueError:
        return ""
    return txt


def _normalize_extracted_task(
    raw: dict[str, Any],
    *,
    available_tags: list[str] | None = None,
) -> dict[str, Any]:
    title = str(raw.get("title") or "").strip()[:240]
    tier = str(raw.get("tier") or "should").strip().lower()
    if tier not in VALID_TIERS:
        tier = "should"

    try:
        est_minutes = max(5, min(480, int(round(float(raw.get("est_minutes") or 30) / 5.0) * 5)))
    except (TypeError, ValueError):
        est_minutes = 30

    scheduled_date = _clean_valid_date(raw.get("scheduled_date"))
    due_date = _clean_valid_date(raw.get("due_date"))

    slot = str(raw.get("slot") or raw.get("time_slot") or "anytime").strip().lower()
    if slot not in VALID_SLOTS:
        slot = "anytime"

    effort = str(raw.get("effort") or "medium").strip().lower()
    if effort not in VALID_EFFORTS:
        effort = "medium"

    raw_tag = str(raw.get("tag") or "").strip()[:32]
    tags_list = [str(t).strip() for t in (available_tags or []) if str(t).strip()]
    if tags_list:
        tag_map = {t.lower(): t for t in tags_list}
        tag = tag_map.get(raw_tag.lower(), "")
    else:
        tag = raw_tag

    notes = str(raw.get("notes") or "").strip()[:2000]

    return {
        "title": title,
        "tier": tier,
        "est_minutes": est_minutes,
        "scheduled_date": scheduled_date,
        "slot": slot,
        "effort": effort,
        "tag": tag,
        "due_date": due_date,
        "notes": notes,
    }


def extract_task_fields(
    settings: Settings,
    *,
    text: str = "",
    media_bytes: bytes | None = None,
    mime_type: str = "",
    filename: str = "",
    today_iso: str = "",
    available_tags: list[str] | None = None,
    model: str = DEFAULT_GEMINI_MODEL,
) -> dict[str, Any]:
    """Extract structured single-task form fields from pasted text and/or an image/PDF."""
    today_clean = _clean_valid_date(today_iso) or date.today().isoformat()
    weekday_name = WEEKDAY_NAMES[date.fromisoformat(today_clean).weekday()]
    tags_clean = [str(t).strip() for t in (available_tags or []) if str(t).strip()]
    tags_hint = ", ".join(tags_clean) if tags_clean else "(none)"

    system_prompt = (
        f"{GUIDE_VOICE}\n\n"
        f"Today is {today_clean} ({weekday_name}).\n"
        f"User's available tags: {tags_hint}.\n\n"
        "Extract a single structured task from the user's pasted text (email, Canvas/LMS assignment, "
        "message, or rough note) and/or attached screenshot, photo, or PDF.\n"
        "- Resolve relative dates ('today', 'tomorrow', 'Friday', 'next Tuesday') into YYYY-MM-DD using Today.\n"
        "- Set due_date to the hard deadline if one is mentioned or visible.\n"
        "- Set scheduled_date ONLY if the input specifies when the user should work on or attend it; otherwise leave it empty.\n"
        "- Choose a realistic est_minutes (5 to 480, multiples of 5 or 15).\n"
        "- Pick tier from must (hard deadline/obligation), should (important/ongoing), or want (fun/hobby/rest).\n"
        "- Pick slot from anytime, morning, afternoon, evening.\n"
        "- Pick effort from light, medium, deep.\n"
        "- Pick tag from the user's available tags when one fits clearly, else empty string.\n"
        "- Put useful context (pages, rubric details, links, meeting time/location) concisely into notes."
    )

    raw = extract_structured_json(
        api_key=settings.gemini_api_key,
        system_prompt=system_prompt,
        response_schema=TASK_EXTRACT_SCHEMA,
        text=text,
        media_bytes=media_bytes,
        mime_type=mime_type,
        filename=filename,
        model=model,
    )
    return _normalize_extracted_task(raw, available_tags=tags_clean)


def _call_gemini_json(
    settings: Settings,
    *,
    prompt: str,
    schema: dict[str, Any],
    media_part: dict[str, Any] | None = None,
    model: str = DRAFT_MODEL,
    thinking_level: str = DRAFT_THINKING_LEVEL,
    timeout_seconds: float = 45.0,
    temperature: float = 0.3,
) -> tuple[dict[str, Any] | None, dict[str, int]]:
    api_key = settings.gemini_api_key.strip()
    if not api_key:
        return None, {}

    user_parts: list[dict[str, Any]] = []
    if media_part is not None:
        user_parts.append(media_part)
    user_parts.append({"text": prompt})

    payload = {
        "contents": [{"role": "user", "parts": user_parts}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "responseSchema": schema,
            "temperature": temperature,
            "thinkingConfig": {"thinkingLevel": thinking_level.upper()},
        },
    }
    url = f"{GEMINI_API_BASE}/{model}:generateContent"
    try:
        resp = requests.post(
            url,
            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
            json=payload,
            timeout=timeout_seconds,
        )
        if not resp.ok:
            logger.warning(
                "Gemini guided call (%s/%s) returned HTTP %s: %s",
                model,
                thinking_level,
                resp.status_code,
                resp.text[:200].strip(),
            )
            return None, {}

        body = resp.json()
        candidates = body.get("candidates") or []
        res_parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
        text_part = ""
        for part in res_parts:
            if not isinstance(part, dict) or part.get("thought"):
                continue
            if isinstance(part.get("text"), str) and part["text"].strip():
                text_part = part["text"].strip()
                break
        if not text_part:
            return None, {}
        parsed = json.loads(text_part)
        raw_usage = body.get("usageMetadata") or {}
        usage = {
            "input_tokens": int(raw_usage.get("promptTokenCount") or 0),
            "output_tokens": int(raw_usage.get("candidatesTokenCount") or 0),
            "total_tokens": int(raw_usage.get("totalTokenCount") or 0),
        }
        return (parsed if isinstance(parsed, dict) else None), usage
    except Exception as exc:
        logger.warning("Gemini guided generation failed, using deterministic fallback: %s", exc)
        return None, {}


_HOURS_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:hours?|hrs?|h)\b", re.IGNORECASE)
_MINS_RE = re.compile(r"\b(\d+)\s*(?:minutes?|mins?|m)\b", re.IGNORECASE)
_WEEKDAY_LOOKUP = {
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tue": 1,
    "tues": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thu": 3,
    "thurs": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sat": 5,
    "sunday": 6,
    "sun": 6,
}

_MUST_HINTS = ("homework", "hw", "essay", "paper", "lab", "exam", "test", "quiz", "due", "submit", "apply", "assignment", "study")
_WANT_HINTS = ("hang", "friend", "paint", "draw", "game", "gaming", "read", "book", "movie", "music", "guitar", "piano", "bake", "cook", "shop", "walk", "run", "gym", "chill", "nap", "craft", "fun", "art", "watch")
_DEEP_HINTS = ("essay", "paper", "study", "exam", "test", "lab", "math", "physics", "chem", "code", "project", "report", "outline", "draft", "problem set")
_BIG_SPLIT_HINTS = ("essay", "paper", "report", "project", "study for", "presentation", "clean room", "organize")


def _extract_duration_minutes(text: str) -> int | None:
    total = 0
    found = False
    for m in _HOURS_RE.finditer(text):
        total += int(round(float(m.group(1)) * 60))
        found = True
    for m in _MINS_RE.finditer(text):
        total += int(m.group(1))
        found = True
    if not found or total <= 0:
        return None
    return max(10, min(240, int(round(total / 5.0) * 5)))


def _detect_mentioned_date(text: str, today_iso: str, horizon_dates: list[str]) -> str:
    low = text.lower()
    today = date.fromisoformat(today_iso)
    if "today" in low or "tonight" in low:
        return today_iso
    if "tomorrow" in low:
        return (today + timedelta(days=1)).isoformat()
    for token, wd in _WEEKDAY_LOOKUP.items():
        if re.search(rf"\b{token}\b", low):
            for d_iso in horizon_dates:
                if date.fromisoformat(d_iso).weekday() == wd:
                    return d_iso
            delta = (wd - today.weekday()) % 7
            return (today + timedelta(days=delta or 7)).isoformat()
    return ""


def _default_split_for_text(title: str, est_mins: int) -> list[dict[str, Any]]:
    low = title.lower()
    if any(w in low for w in ("essay", "paper", "report")):
        return [
            {"title": f"Outline & notes: {title}", "est_minutes": 30, "effort": "medium"},
            {"title": f"First draft: {title}", "est_minutes": 50, "effort": "deep"},
            {"title": f"Revise & polish: {title}", "est_minutes": 30, "effort": "medium"},
        ]
    if "study" in low or "exam" in low or "test" in low:
        return [
            {"title": f"Review notes & key topics ({title})", "est_minutes": 35, "effort": "medium"},
            {"title": f"Practice questions ({title})", "est_minutes": 40, "effort": "deep"},
            {"title": f"Quick recap of weak spots ({title})", "est_minutes": 25, "effort": "light"},
        ]
    if est_mins >= 90:
        half = max(25, int(round((est_mins / 2) / 5.0) * 5))
        return [
            {"title": f"{title} — part 1", "est_minutes": half, "effort": "medium"},
            {"title": f"{title} — part 2", "est_minutes": max(20, est_mins - half), "effort": "medium"},
        ]
    return []


def _fallback_parse_dump(
    dump_text: str,
    *,
    today_iso: str,
    horizon_dates: list[str],
    available_tags: list[str],
) -> dict[str, Any]:
    raw_lines: list[str] = []
    for line in dump_text.replace("\r\n", "\n").split("\n"):
        cleaned = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).strip()
        if not cleaned:
            continue
        if ";" in cleaned:
            raw_lines.extend(part.strip() for part in cleaned.split(";") if part.strip())
        elif len(dump_text.splitlines()) == 1 and "," in cleaned and len(cleaned) > 35:
            raw_lines.extend(part.strip() for part in cleaned.split(",") if part.strip())
        else:
            raw_lines.append(cleaned)

    tag_map = {t.lower(): t for t in available_tags}
    tasks: list[dict[str, Any]] = []
    for idx, line in enumerate(raw_lines[:24]):
        low = line.lower()
        explicit_mins = _extract_duration_minutes(line)
        is_must = any(w in low for w in _MUST_HINTS)
        is_want = (not is_must) and any(w in low for w in _WANT_HINTS)
        tier = "must" if is_must else ("want" if is_want else "should")
        effort = "deep" if any(w in low for w in _DEEP_HINTS) else ("light" if is_want else "medium")

        if explicit_mins is not None:
            est_mins = explicit_mins
        elif any(w in low for w in ("essay", "paper", "project")):
            est_mins = 110
        elif "study" in low or "exam" in low or "lab" in low:
            est_mins = 90
        elif is_want:
            est_mins = 45
        else:
            est_mins = 35

        mentioned_date = _detect_mentioned_date(line, today_iso, horizon_dates)
        is_due_phrase = bool(re.search(r"\b(due|by|before)\b", low))
        due_date = mentioned_date if (mentioned_date and is_due_phrase) else ""
        pref_date = mentioned_date if (mentioned_date and not is_due_phrase and mentioned_date in horizon_dates) else ""

        slot = "anytime"
        if "morning" in low:
            slot = "morning"
        elif "afternoon" in low:
            slot = "afternoon"
        elif "evening" in low or "tonight" in low or "night" in low:
            slot = "evening"

        tag = ""
        if any(w in low for w in ("homework", "hw", "essay", "bio", "math", "chem", "history", "study", "exam", "test", "quiz", "class", "lab")):
            tag = tag_map.get("school", "School")
        elif is_want:
            tag = tag_map.get("fun", "Fun")
        elif any(w in low for w in ("clean", "laundry", "room", "buy", "grocery", "call", "dentist", "errand")):
            tag = tag_map.get("errand", "Errand")
        elif "project" in low:
            tag = tag_map.get("project", "Project")

        clean_title = re.sub(r"\s*\([^)]*(?:min|hr|hour)[^)]*\)\s*", " ", line, flags=re.IGNORECASE).strip()
        clean_title = re.sub(r"\s+", " ", clean_title)[:180] or line[:180]

        split_suggestion = (
            _default_split_for_text(clean_title, est_mins)
            if (est_mins >= 75 or any(w in low for w in _BIG_SPLIT_HINTS))
            else []
        )
        estimate_note = (
            f"Big item ({format_minutes_short(est_mins)}) — consider splitting into shorter chunks."
            if split_suggestion
            else ""
        )

        tasks.append(
            {
                "draft_id": f"c_{idx + 1}",
                "title": clean_title,
                "tier": tier,
                "tag": tag,
                "effort": effort,
                "est_minutes": est_mins,
                "due_date": due_date,
                "preferred_date": pref_date,
                "preferred_slot": slot,
                "estimate_note": estimate_note,
                "split_suggestion": split_suggestion,
                "included": True,
                "source": "dump",
            }
        )
    return {"tasks": tasks, "day_hints": [], "used_ai": False}


def _normalize_parsed_tasks(raw_tasks: Any, horizon_dates: list[str]) -> list[dict[str, Any]]:
    if not isinstance(raw_tasks, list):
        return []
    out: list[dict[str, Any]] = []
    date_re = re.compile(r"^\d{4}-\d{2}-\d{2}$")
    horizon_set = set(horizon_dates)
    for idx, item in enumerate(raw_tasks[:30]):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()[:180]
        if not title:
            continue
        tier = str(item.get("tier") or "should").strip().lower()
        if tier not in VALID_TIERS:
            tier = "should"
        effort = str(item.get("effort") or "medium").strip().lower()
        if effort not in VALID_EFFORTS:
            effort = "medium"
        slot = str(item.get("preferred_slot") or "anytime").strip().lower()
        if slot not in VALID_SLOTS:
            slot = "anytime"
        try:
            est = max(5, min(240, int(round(float(item.get("est_minutes") or 30) / 5.0) * 5)))
        except (TypeError, ValueError):
            est = 30
        due = str(item.get("due_date") or "").strip()
        due = due if date_re.match(due) else ""
        pref = str(item.get("preferred_date") or "").strip()
        pref = pref if (date_re.match(pref) and pref in horizon_set) else ""

        splits: list[dict[str, Any]] = []
        raw_splits = item.get("split_suggestion")
        if isinstance(raw_splits, list):
            for sp in raw_splits[:5]:
                if not isinstance(sp, dict):
                    continue
                st = str(sp.get("title") or "").strip()[:160]
                if not st:
                    continue
                se = str(sp.get("effort") or effort).strip().lower()
                if se not in VALID_EFFORTS:
                    se = effort
                try:
                    sm = max(10, min(120, int(round(float(sp.get("est_minutes") or 30) / 5.0) * 5)))
                except (TypeError, ValueError):
                    sm = 30
                splits.append({"title": st, "est_minutes": sm, "effort": se})

        out.append(
            {
                "draft_id": f"c_{idx + 1}",
                "title": title,
                "tier": tier,
                "tag": str(item.get("tag") or "").strip()[:32],
                "effort": effort,
                "est_minutes": est,
                "due_date": due,
                "preferred_date": pref,
                "preferred_slot": slot,
                "estimate_note": str(item.get("estimate_note") or "").strip()[:160],
                "split_suggestion": splits,
                "included": True,
                "source": "dump",
            }
        )
    return out


def parse_brain_dump(
    settings: Settings,
    *,
    dump_text: str,
    today_iso: str,
    horizon_dates: list[str],
    day_capacities: list[dict[str, Any]],
    available_tags: list[str],
    media_bytes: bytes | None = None,
    mime_type: str = "",
    filename: str = "",
) -> tuple[dict[str, Any], dict[str, int]]:
    clean_dump = str(dump_text or "").strip()
    has_media = media_bytes is not None and len(media_bytes) > 0
    if not clean_dump and not has_media:
        return {"tasks": [], "day_hints": [], "used_ai": False}, {}

    media_part: dict[str, Any] | None = None
    if has_media and media_bytes is not None:
        media_part, _ = prepare_media_part(media_bytes, mime_type, filename)
        if not settings.gemini_api_key.strip() and not clean_dump:
            raise ExtractionError(
                "GEMINI_API_KEY is not configured on the server.",
                status_code=503,
            )

    day_lines = [
        f"- {c['date']} ({WEEKDAY_NAMES[date.fromisoformat(c['date']).weekday()]}): "
        f"{format_minutes_short(int(c.get('usable_mins') or 0))} usable"
        + (f", note: {c['note']}" if c.get("note") else "")
        for c in day_capacities
    ]
    if has_media and clean_dump:
        source_block = (
            "Extract tasks from BOTH the attached image/PDF (e.g. whiteboard, syllabus, assignment list, "
            "or email screenshot) AND the user's brain dump below.\n\n"
            f"Brain dump:\n{clean_dump[:4000]}"
        )
    elif has_media:
        source_block = (
            "Extract all distinct tasks, assignments, deadlines, and fixed appointments/events visible in "
            "the attached image/PDF (e.g. whiteboard, syllabus, assignment list, or email screenshot)."
        )
    else:
        source_block = f"Brain dump:\n{clean_dump[:4000]}"

    prompt = (
        f"{GUIDE_VOICE}\n\n"
        f"Today is {today_iso} ({WEEKDAY_NAMES[date.fromisoformat(today_iso).weekday()]}).\n"
        f"Planning horizon days:\n" + "\n".join(day_lines) + "\n"
        f"User tags: {', '.join(available_tags)}\n\n"
        "Turn the user's messy brain dump or attached material into concrete tasks with realistic time estimates.\n"
        "- Preserve every distinct task or fun/personal want-to mentioned or shown.\n"
        "- If an item is big or vague (like writing a paper, studying for a test, or a multi-step project, typically >= 75m), "
        "keep the realistic total in est_minutes AND populate split_suggestion with 2-4 bite-sized 20-50m chunks.\n"
        "- Set preferred_date ONLY if the user explicitly tied the item to a specific day in the horizon.\n"
        "- Set due_date if a deadline is mentioned or shown.\n"
        "- Put fixed appointments/events (like 'dentist Tue 2pm' or 'dinner out Wed') in day_hints rather than inflating task time unless preparation is needed.\n\n"
        f"{source_block}"
    )

    parsed, usage = _call_gemini_json(
        settings,
        prompt=prompt,
        schema=PARSE_DUMP_SCHEMA,
        media_part=media_part,
    )
    if parsed and isinstance(parsed.get("tasks"), list):
        tasks = _normalize_parsed_tasks(parsed.get("tasks"), horizon_dates)
        horizon_set = set(horizon_dates)
        hints: list[dict[str, str]] = []
        for h in parsed.get("day_hints") or []:
            if isinstance(h, dict) and str(h.get("date") or "") in horizon_set and str(h.get("anchor") or "").strip():
                hints.append(
                    {
                        "date": str(h["date"]),
                        "anchor": str(h["anchor"]).strip()[:120],
                        "suggested_energy": str(h.get("suggested_energy") or "normal").strip().lower(),
                    }
                )
        if tasks or hints:
            return {"tasks": tasks, "day_hints": hints, "used_ai": True}, usage

    if clean_dump:
        return _fallback_parse_dump(
            clean_dump,
            today_iso=today_iso,
            horizon_dates=horizon_dates,
            available_tags=available_tags,
        ), {}

    raise ExtractionError(
        "Could not extract tasks from the attached image/PDF. Please try again or type items directly.",
        status_code=502,
    )


def _fallback_reality_check(analysis: dict[str, Any]) -> dict[str, Any]:
    cand = int(analysis.get("total_candidate_mins") or 0)
    free = int(analysis.get("total_free_mins") or 0)
    gap = int(analysis.get("gap_mins") or 0)
    big = analysis.get("big_tasks") or []
    suggestions: list[str] = []

    if gap > 15:
        headline = f"About {format_minutes_short(gap)} over your open time"
        obs = (
            f"You have {format_minutes_short(cand)} listed across {len(analysis.get('days') or [])} days "
            f"with {format_minutes_short(free)} of buffered room available."
        )
        suggestions.append(f"Move roughly {format_minutes_short(gap)} of lower-priority tasks to Backlog for later.")
    elif analysis.get("verdict") == "tight":
        headline = "Fits, with little extra margin"
        obs = (
            f"Your list ({format_minutes_short(cand)}) uses most of your {format_minutes_short(free)} "
            "buffered room. If anything runs long, one item may need to slide."
        )
        suggestions.append("Trim one Should-Do estimate or park a flexible task in Backlog for breathing room.")
    else:
        headline = "Realistic load with room to spare"
        obs = (
            f"You have {format_minutes_short(cand)} planned inside {format_minutes_short(free)} "
            "of realistic room, leaving comfortable margin."
        )

    if big:
        names = ", ".join(b["title"] for b in big[:2])
        suggestions.append(f"Split larger blocks ({names}) into 30–45m pieces so they are easier to start.")
    if not analysis.get("has_want_time") and cand > 0:
        suggestions.append("Consider adding one Want-To item (hobby, hangout, or rest) so the plan is not only obligations.")
    if not suggestions:
        suggestions.append("Everything looks right-sized — continue to build the day-by-day draft.")

    return {
        "headline": headline,
        "observation": obs,
        "suggestions": suggestions[:3],
        "used_ai": False,
    }


def generate_reality_check(
    settings: Settings,
    *,
    analysis: dict[str, Any],
    tasks: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, int]]:
    active_tasks = [t for t in tasks if t.get("included", True)]
    if not active_tasks:
        return {
            "headline": "Add at least one task to check fit",
            "observation": "Your draft list is empty right now. Add a few items or pull from Backlog to compare against your open time.",
            "suggestions": ["Add 2–4 things you need or want to do over these days."],
            "used_ai": False,
        }, {}

    summary_lines = [
        f"Total realistic room across {len(analysis.get('days') or [])} days: {format_minutes_short(analysis['total_free_mins'])}",
        f"Total planned list: {format_minutes_short(analysis['total_candidate_mins'])} "
        f"(Must: {format_minutes_short(analysis['must_mins'])}, Should: {format_minutes_short(analysis['should_mins'])}, Want: {format_minutes_short(analysis['want_mins'])})",
        f"Gap (planned minus room): {analysis['gap_mins']} minutes (verdict: {analysis['verdict']})",
        "Tasks:",
    ]
    for t in active_tasks[:20]:
        summary_lines.append(
            f"- {t['title']} [{t.get('tier', 'should')}, {t.get('est_minutes', 30)}m, {t.get('effort', 'medium')}]"
            + (f" due {t['due_date']}" if t.get("due_date") else "")
        )

    prompt = (
        f"{GUIDE_VOICE}\n\n"
        "Give a brief, factual reality check on whether this task list fits the user's open time.\n"
        "Refer to actual task names and numbers. Keep suggestions concrete and low-pressure.\n\n"
        + "\n".join(summary_lines)
    )
    parsed, usage = _call_gemini_json(settings, prompt=prompt, schema=REALITY_CHECK_SCHEMA)
    if parsed and str(parsed.get("observation") or "").strip():
        return {
            "headline": str(parsed.get("headline") or "Capacity check").strip()[:120],
            "observation": str(parsed.get("observation") or "").strip()[:500],
            "suggestions": [str(s).strip()[:160] for s in (parsed.get("suggestions") or []) if str(s).strip()][:3],
            "used_ai": True,
        }, usage

    return _fallback_reality_check(analysis), {}


def generate_plan_note(
    settings: Settings,
    *,
    packed: dict[str, Any],
) -> tuple[str, dict[str, int]]:
    days = packed.get("days") or []
    overflow = packed.get("overflow") or []
    placed_count = len(packed.get("placed") or [])
    if placed_count == 0 and not overflow:
        return "No tasks in the draft yet.", {}

    # Clean deterministic fallback
    fallback_parts = [f"Placed {placed_count} item{'s' if placed_count != 1 else ''} across {len(days)} day{'s' if len(days) != 1 else ''} while respecting daily capacity."]
    if overflow:
        fallback_parts.append(
            f"{len(overflow)} item{'s' if len(overflow) != 1 else ''} stayed in Backlog so no day is overstuffed."
        )
    fallback = " ".join(fallback_parts)

    lines = ["Draft schedule placement:"]
    for d in days:
        cap = d["capacity"]
        t_names = ", ".join(f"{t['title']} ({t['est_minutes']}m, {t['tier']})" for t in d["tasks"]) or "open"
        lines.append(
            f"- {d['date']} ({d['weekday_name']}, room {format_minutes_short(cap['usable_mins'])}, "
            f"planned {format_minutes_short(d['draft_mins'])}): {t_names}"
        )
    if overflow:
        lines.append(
            "Left in Backlog (overflow): " + ", ".join(f"{t['title']} ({t['est_minutes']}m)" for t in overflow)
        )

    prompt = (
        f"{GUIDE_VOICE}\n\n"
        "Write 1-2 short plain sentences explaining how this draft plan balanced the days and noting any items left in Backlog.\n\n"
        + "\n".join(lines)
    )
    parsed, usage = _call_gemini_json(settings, prompt=prompt, schema=PLAN_NOTE_SCHEMA)
    if parsed and str(parsed.get("note") or "").strip():
        return str(parsed["note"]).strip()[:400], usage
    return fallback, {}
