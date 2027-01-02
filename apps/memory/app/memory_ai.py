"""Direct Gemini multimodal extraction, single-card drafting, and leech rewriting for Memory."""

from __future__ import annotations

from typing import Any

from toolbox_core.gemini_extract import (
    ExtractionError,
    extract_structured_json_with_usage,
)

from app.config import Settings

_EXTRACT_CARDS_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "deck": {
            "type": "STRING",
            "description": "Suggested concise deck name (e.g. 'People & Names', 'Spanish (MX)', 'Biology').",
        },
        "cards": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "card_type": {"type": "STRING", "enum": ["basic", "cloze"]},
                    "front": {"type": "STRING"},
                    "back": {"type": "STRING"},
                    "hint": {"type": "STRING"},
                    "notes": {"type": "STRING"},
                    "tags": {"type": "ARRAY", "items": {"type": "STRING"}},
                },
                "required": ["card_type", "front", "back"],
            },
        },
    },
    "required": ["deck", "cards"],
}

_DRAFT_SINGLE_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "card_type": {"type": "STRING", "enum": ["basic", "cloze"]},
        "front": {"type": "STRING"},
        "back": {"type": "STRING"},
        "hint": {"type": "STRING"},
        "tags": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
    "required": ["card_type", "front", "back"],
}

_REWRITE_LEECH_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "diagnosis": {"type": "STRING"},
        "card_type": {"type": "STRING", "enum": ["basic", "cloze"]},
        "front": {"type": "STRING"},
        "back": {"type": "STRING"},
        "hint": {"type": "STRING"},
    },
    "required": ["diagnosis", "card_type", "front", "back"],
}


def extract_cards_from_input(
    cfg: Settings,
    *,
    text: str = "",
    media_bytes: bytes | None = None,
    mime_type: str = "",
    filename: str = "",
    deck_hint: str = "",
) -> tuple[dict[str, Any], dict[str, int], str]:
    api_key = (cfg.gemini_api_key or "").strip()
    if not api_key:
        raise ExtractionError("GEMINI_API_KEY is required for AI extraction.", status_code=503)
    if not (text or "").strip() and not media_bytes:
        raise ExtractionError("Provide text, notes, a URL, or an image/PDF to extract cards.", status_code=400)

    deck_ctx = f"Preferred deck: {deck_hint.strip()}.\n" if deck_hint.strip() else ""
    prompt = (
        "Extract 1 to 10 crisp, atomic spaced-repetition flashcards from the user's input.\n"
        f"{deck_ctx}"
        "Rules:\n"
        "- Each card tests ONE concrete recall point (fact, rule, vocabulary, formula, or person's name/context).\n"
        "- Use 'cloze' with `{{c1::answer}}` when a fill-in-the-blank sentence or formula sticks better; otherwise use 'basic'.\n"
        "- Keep fronts brief (1-2 lines) and backs concise and unambiguous.\n"
        "- If input describes people met at an event, create clean front (context/identifying cue) -> back (name + key detail) cards in deck 'People & Names'.\n"
    )
    if (text or "").strip():
        prompt += f"\nInput text:\n{text.strip()[:8000]}"

    parsed, usage = extract_structured_json_with_usage(
        api_key=api_key,
        system_prompt=prompt,
        text=(text or "").strip()[:8000],
        response_schema=_EXTRACT_CARDS_SCHEMA,
        model=cfg.fast_model,
        media_bytes=media_bytes,
        mime_type=mime_type,
        filename=filename,
    )
    raw_cards = parsed.get("cards") if isinstance(parsed, dict) else []
    cards: list[dict[str, Any]] = []
    if isinstance(raw_cards, list):
        for item in raw_cards[:12]:
            if not isinstance(item, dict):
                continue
            front = str(item.get("front") or "").strip()[:1200]
            back = str(item.get("back") or "").strip()[:2000]
            ctype = "cloze" if str(item.get("card_type") or "").lower() == "cloze" else "basic"
            if not front or (ctype == "basic" and not back):
                continue
            cards.append(
                {
                    "card_type": ctype,
                    "front": front,
                    "back": back,
                    "hint": str(item.get("hint") or "").strip()[:300],
                    "notes": str(item.get("notes") or "").strip()[:1200],
                    "tags": [str(t).strip()[:40] for t in (item.get("tags") or []) if str(t).strip()][:6],
                }
            )
    suggested_deck = str((parsed or {}).get("deck") or deck_hint or "General").strip()[:80] or "General"
    return {"deck": suggested_deck, "cards": cards}, usage, cfg.fast_model


def draft_single_card(
    cfg: Settings,
    *,
    source_text: str,
    source_heading: str = "",
    deck_hint: str = "",
    source_app: str = "",
) -> tuple[dict[str, Any], dict[str, int], str]:
    api_key = (cfg.gemini_api_key or "").strip()
    if not api_key:
        raise ExtractionError("GEMINI_API_KEY is required to draft a card.", status_code=503)
    prompt = (
        "Turn the passage below into ONE crisp, high-retention spaced-repetition flashcard.\n"
        f"Context: source={source_app or 'note'}, deck={deck_hint or 'General'}, heading={source_heading or 'None'}.\n"
        "Prefer a clear 'basic' Q&A card, or 'cloze' using `{{c1::answer}}` for key terms/formulas.\n"
        "Keep front under 25 words and back concise.\n\n"
        f"Passage:\n{(source_text or source_heading).strip()[:6000]}"
    )
    parsed, usage = extract_structured_json_with_usage(
        api_key=api_key,
        system_prompt=prompt,
        text=(source_text or source_heading).strip()[:6000],
        response_schema=_DRAFT_SINGLE_SCHEMA,
        model=cfg.fast_model,
    )
    ctype = "cloze" if str(parsed.get("card_type") or "").lower() == "cloze" else "basic"
    draft = {
        "card_type": ctype,
        "front": str(parsed.get("front") or "").strip()[:1200],
        "back": str(parsed.get("back") or "").strip()[:2000],
        "hint": str(parsed.get("hint") or "").strip()[:300],
        "tags": [str(t).strip()[:40] for t in (parsed.get("tags") or []) if str(t).strip()][:6],
    }
    return draft, usage, cfg.fast_model


def rewrite_leech_card(
    cfg: Settings,
    *,
    front: str,
    back: str,
    hint: str = "",
    notes: str = "",
    lapses: int = 3,
) -> tuple[dict[str, Any], dict[str, int], str]:
    api_key = (cfg.gemini_api_key or "").strip()
    if not api_key:
        raise ExtractionError("GEMINI_API_KEY is required to rewrite cards.", status_code=503)
    prompt = (
        f"This flashcard has been missed {lapses} times (a leech). Diagnose why it is hard to recall "
        "(e.g., ambiguous prompt, too many facts at once, weak retrieval cue) and rewrite it into a "
        "sharper, more memorable card (using 'basic' or 'cloze' with `{{c1::...}}`).\n\n"
        f"Front: {front}\nBack: {back}\nHint: {hint}\nNotes: {notes}"
    )
    parsed, usage = extract_structured_json_with_usage(
        api_key=api_key,
        system_prompt=prompt,
        text=f"Front: {front}\nBack: {back}",
        response_schema=_REWRITE_LEECH_SCHEMA,
        model=cfg.fast_model,
    )
    ctype = "cloze" if str(parsed.get("card_type") or "").lower() == "cloze" else "basic"
    out = {
        "diagnosis": str(parsed.get("diagnosis") or "").strip()[:320],
        "card_type": ctype,
        "front": str(parsed.get("front") or front).strip()[:1200],
        "back": str(parsed.get("back") or back).strip()[:2000],
        "hint": str(parsed.get("hint") or "").strip()[:300],
    }
    return out, usage, cfg.fast_model
