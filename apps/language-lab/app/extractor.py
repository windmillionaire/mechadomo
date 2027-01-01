"""Multimodal flashcard and speaking-drill extraction backed by toolbox_core.gemini_extract."""

from __future__ import annotations

import re
from typing import Any

from toolbox_core.gemini_extract import (
    DEFAULT_GEMINI_MODEL,
    ExtractionError,
    extract_structured_json,
)

VALID_CARD_TYPES: frozenset[str] = frozenset({"speak", "recall", "listen", "cloze", "sign"})
VALID_DRILL_CATEGORIES: frozenset[str] = frozenset({"scenario", "minimal_pairs", "shadowing"})
VALID_CEFR_LEVELS: frozenset[str] = frozenset({"A1", "A2", "B1", "B2", "C1", "C2"})

_CARD_EXTRACT_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "cards": {
            "type": "ARRAY",
            "description": (
                "1 flashcard for a single phrase/word/prompt, or 2-12 distinct high-value flashcards "
                "if the photo/snippet is a menu, street sign board, dialogue, or vocabulary list."
            ),
            "items": {
                "type": "OBJECT",
                "properties": {
                    "deck": {
                        "type": "STRING",
                        "description": "Concise thematic deck name (e.g. 'Ordering & Tapas', 'Signs & Menus', 'Travel Phrases').",
                    },
                    "card_type": {
                        "type": "STRING",
                        "enum": ["speak", "recall", "listen", "cloze", "sign"],
                    },
                    "front": {
                        "type": "STRING",
                        "description": (
                            "Prompt side: English cue for speak/recall, foreign sign/menu wording for sign, "
                            "target-language guillemet phrase for listen, or fill-in-the-blank prompt for cloze."
                        ),
                    },
                    "back": {
                        "type": "STRING",
                        "description": (
                            "Answer side: natural target-language phrase in the learner's dialect for speak/recall/cloze, "
                            "or concise English meaning for sign/listen."
                        ),
                    },
                    "example": {
                        "type": "STRING",
                        "description": "Short natural example sentence in the target language (optional).",
                    },
                    "tts_dialect": {
                        "type": "STRING",
                        "description": "BCP-47 voice dialect code (e.g. es-MX, es-ES, ca, fr-FR, ja-JP, de-DE).",
                    },
                    "notes": {
                        "type": "STRING",
                        "description": "Brief dialect, register, or cultural usage tip (optional).",
                    },
                },
                "required": ["deck", "card_type", "front", "back", "example", "tts_dialect", "notes"],
            },
        },
    },
    "required": ["cards"],
}

_DRILL_EXTRACT_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "title": {
            "type": "STRING",
            "description": "Short, concrete drill title (e.g. 'Ordering Vermut in Gràcia').",
        },
        "category": {
            "type": "STRING",
            "enum": ["scenario", "minimal_pairs", "shadowing"],
        },
        "cefr_level": {
            "type": "STRING",
            "enum": ["A1", "A2", "B1", "B2", "C1", "C2"],
        },
        "instructions": {
            "type": "STRING",
            "description": "Clear 1-3 sentence speaking scenario or pronunciation drill prompt tailored to the learner.",
        },
        "reference_phrase": {
            "type": "STRING",
            "description": "Natural target-language model phrase or short 1-2 sentence response the learner can practice.",
        },
        "focus_sounds": {
            "type": "ARRAY",
            "items": {"type": "STRING"},
            "description": (
                "1-4 short snake_case pronunciation or sound focus tags "
                "(e.g. 'single_tap_r', 'rolled_rr', 'pure_vowels', 'word_stress', 'phrase_rhythm')."
            ),
        },
    },
    "required": [
        "title",
        "category",
        "cefr_level",
        "instructions",
        "reference_phrase",
        "focus_sounds",
    ],
}


def _profile_context_block(profile: dict[str, Any]) -> str:
    lines = [
        f"- Profile Name: {profile.get('name') or 'Language Learner'}",
        f"- Target Language: {profile.get('target_lang') or 'es'}",
        f"- Spoken Dialect (learner output): {profile.get('spoken_dialect') or 'es-MX'}",
        f"- Listening Dialect (destination ear): {profile.get('listening_dialect') or 'es-ES'}",
        f"- CEFR Level: {profile.get('cefr_level') or 'A2'}",
    ]
    secondary = str(profile.get("secondary_lang") or "").strip()
    if secondary:
        lines.append(f"- Secondary Survival Language: {secondary}")
    goal_title = str(profile.get("goal_title") or "").strip()
    if goal_title:
        lines.append(f"- Trip / Goal: {goal_title}")
    notes = str(profile.get("notes") or "").strip()
    if notes:
        lines.append(f"- Learner Notes: {notes[:300]}")
    return "\n".join(lines)


def _normalize_cefr(raw: Any, default: str = "A2") -> str:
    clean = str(raw or "").strip().upper()
    if clean in VALID_CEFR_LEVELS:
        return clean
    for lvl in ("A1", "A2", "B1", "B2", "C1", "C2"):
        if clean.startswith(lvl):
            return lvl
    fallback = str(default or "A2").strip().upper()
    return fallback if fallback in VALID_CEFR_LEVELS else "A2"


def extract_cards(
    *,
    api_key: str,
    profile: dict[str, Any],
    text: str = "",
    media_bytes: bytes | None = None,
    mime_type: str = "",
    filename: str = "",
    model: str = DEFAULT_GEMINI_MODEL,
) -> dict[str, Any]:
    """Extract one or multiple FSRS flashcards from pasted text and/or a photo/PDF."""
    spoken_dialect = str(profile.get("spoken_dialect") or "es-MX").strip() or "es-MX"
    listening_dialect = str(profile.get("listening_dialect") or spoken_dialect).strip() or spoken_dialect
    profile_ctx = _profile_context_block(profile)

    system_prompt = (
        "You are an expert language coach creating practical FSRS flashcards from user-provided text, "
        "menus, street signs, dialogues, or textbook photos.\n\n"
        f"Active Learner Profile:\n{profile_ctx}\n\n"
        "Rules:\n"
        "1. Respect the learner's active target language, spoken dialect, listening dialect, secondary survival "
        "language (if any), and CEFR level.\n"
        "2. If the input contains a single phrase, word, or concept, return exactly 1 polished card in `cards`. "
        "If the input is a photo/list/menu/sign/dialogue with multiple useful vocabulary items or expressions, "
        "extract up to 12 distinct, high-value cards in `cards`.\n"
        "3. Card type guidance:\n"
        "   - `speak` or `recall`: `front` = concise English prompt/meaning; `back` = natural phrase in the "
        "learner's spoken dialect.\n"
        "   - `sign`: for real-world menus, street signs, or notices. `front` = exact foreign sign/menu text; "
        "`back` = concise English meaning; `tts_dialect` = the sign's language/dialect.\n"
        "   - `listen`: `front` = target phrase in guillemets like «...»; `back` = concise English meaning; "
        "`tts_dialect` = listening dialect.\n"
        "   - `cloze`: `front` = sentence with `___` blank + English cue; `back` = completed phrase.\n"
        "4. Always include a short practical `example` sentence in the target language when helpful, a concise "
        "thematic `deck` name, accurate `tts_dialect`, and any helpful dialect/register tip in `notes`.\n"
        "5. Output strict JSON matching the schema."
    )

    raw = extract_structured_json(
        api_key=api_key,
        system_prompt=system_prompt,
        response_schema=_CARD_EXTRACT_SCHEMA,
        text=text,
        media_bytes=media_bytes,
        mime_type=mime_type,
        filename=filename,
        model=model,
    )

    raw_cards_val = raw.get("cards")
    raw_cards: list[Any] = raw_cards_val if isinstance(raw_cards_val, list) else []
    if not raw_cards and (raw.get("front") or raw.get("back")):
        raw_cards = [raw]

    normalized: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw_cards[:20]:
        if not isinstance(item, dict):
            continue
        front = str(item.get("front") or "").strip()[:500]
        back = str(item.get("back") or "").strip()[:500]
        if not front or not back:
            continue
        dedupe_key = (front.lower(), back.lower())
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)

        raw_type = str(item.get("card_type") or "speak").strip().lower()
        card_type = raw_type if raw_type in VALID_CARD_TYPES else "speak"
        default_deck = "Signs & Menus" if card_type == "sign" else "General"
        deck = str(item.get("deck") or default_deck).strip()[:60] or default_deck
        default_dialect = listening_dialect if card_type == "listen" else spoken_dialect
        tts_dialect = (
            str(item.get("tts_dialect") or item.get("voice_dialect") or default_dialect).strip()[:20]
            or default_dialect
        )
        example = str(item.get("example") or "").strip()[:500]
        notes = str(item.get("notes") or "").strip()[:800]

        normalized.append(
            {
                "deck": deck,
                "card_type": card_type,
                "front": front,
                "back": back,
                "example": example,
                "tts_dialect": tts_dialect,
                "voice_dialect": tts_dialect,
                "notes": notes,
            }
        )

    if not normalized:
        raise ExtractionError(
            "Could not extract any flashcards from that input. Try adding clearer text or a sharper photo.",
            status_code=422,
        )

    first = normalized[0]
    return {
        "deck": first["deck"],
        "card_type": first["card_type"],
        "front": first["front"],
        "back": first["back"],
        "example": first["example"],
        "tts_dialect": first["tts_dialect"],
        "voice_dialect": first["tts_dialect"],
        "notes": first["notes"],
        "cards": normalized,
    }


def extract_drill(
    *,
    api_key: str,
    profile: dict[str, Any],
    text: str = "",
    media_bytes: bytes | None = None,
    mime_type: str = "",
    filename: str = "",
    model: str = DEFAULT_GEMINI_MODEL,
) -> dict[str, Any]:
    """Extract a structured speaking drill from a situation prompt and/or menu/dialogue photo."""
    default_cefr = _normalize_cefr(profile.get("cefr_level"), "A2")
    profile_ctx = _profile_context_block(profile)

    system_prompt = (
        "You are an expert pronunciation and speaking coach creating a focused speaking drill from the "
        "user's situation description, café/restaurant menu photo, sign, or dialogue snippet.\n\n"
        f"Active Learner Profile:\n{profile_ctx}\n\n"
        "Rules:\n"
        "1. Tailor the speaking scenario, vocabulary, and reference phrase to the learner's active target "
        "language, spoken dialect, destination listening dialect, and CEFR level.\n"
        "2. `title`: concise, memorable drill title (3-7 words).\n"
        "3. `category`: pick `scenario` for roleplay/real-world situations (default), `minimal_pairs` for "
        "contrasting tricky sounds, or `shadowing` for mimicking a specific dialogue/clip.\n"
        "4. `cefr_level`: A1, A2, B1, B2, C1, or C2 appropriate for the learner and material.\n"
        "5. `instructions`: clear 1-3 sentence English instructions describing what the learner should say "
        "out loud and any specific detail from the photo/prompt to include.\n"
        "6. `reference_phrase`: one natural target-language phrase or 1-2 sentence model response in the "
        "learner's spoken dialect so they can play native TTS and compare.\n"
        "7. `focus_sounds`: 1-4 concise snake_case sound tags (e.g. `single_tap_r`, `rolled_rr`, "
        "`pure_vowels`, `word_stress`, `phrase_rhythm`) matching the pronunciation targets trained by "
        "this drill so Accent Trouble Log filtering matches it.\n"
        "8. Output strict JSON matching the schema."
    )

    raw = extract_structured_json(
        api_key=api_key,
        system_prompt=system_prompt,
        response_schema=_DRILL_EXTRACT_SCHEMA,
        text=text,
        media_bytes=media_bytes,
        mime_type=mime_type,
        filename=filename,
        model=model,
    )

    title = str(raw.get("title") or "").strip()[:140]
    instructions = str(raw.get("instructions") or raw.get("prompt") or "").strip()[:1200]
    if not title and not instructions:
        raise ExtractionError(
            "Could not draft a speaking drill from that input. Try describing a situation or attaching a clearer photo.",
            status_code=422,
        )
    if not title:
        title = "Speaking Practice Drill"
    if not instructions:
        instructions = f"Practice speaking naturally for: {title}"

    raw_cat = str(raw.get("category") or "scenario").strip().lower()
    category = raw_cat if raw_cat in VALID_DRILL_CATEGORIES else "scenario"
    cefr_level = _normalize_cefr(raw.get("cefr_level") or raw.get("difficulty"), default_cefr)
    reference_phrase = str(raw.get("reference_phrase") or raw.get("target_phrase") or "").strip()[:500]
    raw_sounds = raw.get("focus_sounds")
    focus_sounds: list[str] = []
    seen_sounds: set[str] = set()
    if isinstance(raw_sounds, list):
        for item in raw_sounds:
            tag = re.sub(r"[^a-z0-9_]+", "_", str(item or "").strip().lower()).strip("_")[:60]
            if tag and tag not in seen_sounds:
                seen_sounds.add(tag)
                focus_sounds.append(tag)
            if len(focus_sounds) >= 8:
                break

    return {
        "title": title,
        "category": category,
        "cefr_level": cefr_level,
        "difficulty": cefr_level,
        "instructions": instructions,
        "prompt": instructions,
        "reference_phrase": reference_phrase,
        "target_phrase": reference_phrase,
        "focus_sounds": focus_sounds,
    }
