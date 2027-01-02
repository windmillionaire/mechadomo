"""Taste-grounded Gemini JSON pipelines for Picks: interactive deals, steering & spoiler-free deep looks."""

from __future__ import annotations

import json
import logging
import random
import re
from pathlib import Path
from typing import Any

import requests
from toolbox_core.agy_json import call_agy_json as _core_call_agy_json
from toolbox_core.agy_json import strip_json_fences as _strip_json_fences
from toolbox_core.gemini_extract import ExtractionError, extract_structured_json
from toolbox_core.overrides import load_custom_prompt

from app.config import Settings
from app.db import (
    DEFAULT_GENRES,
    PicksDB,
    normalize_key,
    parse_length_refiner_limit,
    parse_length_value,
)
from app.media_verify import (
    persisted_trailer_url,
    truncate_clean,
    verify_candidate,
    verify_candidates_parallel,
)

logger = logging.getLogger("picks.ai")

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

CURATOR_VOICE = """Voice and curation rules (MANDATORY):
- Act as an erudite, sharp-eyed independent bookstore buyer and repertory film programmer.
- Every recommendation MUST be a real, published book or released feature film — NEVER invent titles, creators, or years.
- Use the user's Great-rated anchors, favorite subgenres, and creators as a compass rather than a cage — respect their Meh/Bad anti-anchors and passed-on patterns, but DO NOT serve 4 near-identical dead matches.
- Deliberately mix bullseye matches with 1–2 surprising, unusual, or left-field picks (an unexpected era, country/language, genre hybrid, tonal detour, or overlooked cult/deep-cut gem) that broaden the shelf while still honoring their taste for craft.
- In `why_it_fits`, cite concrete connections to 1–2 specific titles from the user's favorites when relevant — or, for a wildcard pick, candidly explain why it's an intriguing left-turn from their usual lane (no generic praise like "a gripping masterpiece").
- Keep `description` and `why_it_fits` strictly spoiler-free, crisp, and concrete.
- Never recommend titles that appear in the user's already-consumed or excluded list."""

DEAL_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "trail_title": {
            "type": "STRING",
            "description": "Short 2-5 word vivid, concrete angle for this round (e.g. '1970s Boston Crime Noir', 'Italian Giallo & Velvet', 'Arctic Isolation Horror') — vary era, craft, or geography rather than repeating generic mood words.",
        },
        "picks": {
            "type": "ARRAY",
            "description": "8 real, distinct, high-craft recommendations NOT in the user's exclusion list (we verify and surface the top 4).",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "title": {"type": "STRING"},
                    "creator": {"type": "STRING", "description": "Author (for books) or Director (for movies)."},
                    "translator": {"type": "STRING", "description": "Translator name if translated book, else empty string."},
                    "release_year": {"type": "INTEGER"},
                    "genres": {
                        "type": "ARRAY",
                        "items": {"type": "STRING"},
                        "description": "1-3 primary genres from the medium's standard genres.",
                    },
                    "subgenre": {"type": "STRING", "description": "Specific crisp subgenre (2-5 words, e.g. 'Rural mystery', 'Korean revenge thriller')."},
                    "description": {"type": "STRING", "description": "Tight 1-2 sentence spoiler-free premise."},
                    "why_it_fits": {"type": "STRING", "description": "1-2 sharp sentences tying this pick directly to the user's Great-rated favorites, tone preferences, or steering prompt."},
                    "vibe_tags": {
                        "type": "ARRAY",
                        "items": {"type": "STRING"},
                        "description": "2-3 concise mood/craft tags (e.g. 'Taut dialogue', 'Slow burn', 'Bleak wit').",
                    },
                    "runtime_or_pages": {"type": "STRING", "description": "Approximate length if known (e.g. '~240 pp.' or '1h 58m'), else empty string."},
                },
                "required": [
                    "title",
                    "creator",
                    "translator",
                    "release_year",
                    "genres",
                    "subgenre",
                    "description",
                    "why_it_fits",
                    "vibe_tags",
                    "runtime_or_pages",
                ],
            },
        },
        "pivot_chips": {
            "type": "ARRAY",
            "description": "5 short, clickable steering refinements (2-4 words each) tailored to this exact set so the user can pivot the next round (e.g. 'Darker & bleaker', 'Tighter & faster', 'Dry humor', '1970s-80s era', 'Non-English').",
            "items": {"type": "STRING"},
        },
    },
    "required": ["trail_title", "picks", "pivot_chips"],
}

DEEP_LOOK_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "pitch": {"type": "STRING", "description": "2-3 concrete sentences on what makes the craft, voice, or tension distinctive (strictly spoiler-free)."},
        "pacing_and_mood": {"type": "STRING", "description": "1 crisp sentence describing tempo, atmosphere, and emotional temperature."},
        "taste_alignment": {"type": "STRING", "description": "1-2 sentences mapping specifically to the user's favorites and calling out any potential caveat against their dislikes."},
        "branch_angles": {
            "type": "ARRAY",
            "description": "3 distinct rabbit-hole directions branching off this specific title (2-5 words each).",
            "items": {"type": "STRING"},
        },
    },
    "required": ["pitch", "pacing_and_mood", "taste_alignment", "branch_angles"],
}


def _extract_usage(data: dict[str, Any]) -> dict[str, int]:
    meta = data.get("usageMetadata") or {}
    in_tok = int(meta.get("promptTokenCount") or 0)
    out_tok = int(meta.get("candidatesTokenCount") or 0)
    cached_tok = int(meta.get("cachedContentTokenCount") or 0)
    tot_tok = int(meta.get("totalTokenCount") or (in_tok + out_tok))
    if not (in_tok or out_tok or cached_tok or tot_tok):
        return {}
    return {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cached_tokens": cached_tok,
        "total_tokens": tot_tok,
    }


def _sum_usage(a: dict[str, int], b: dict[str, int]) -> dict[str, int]:
    if not a:
        return dict(b or {})
    if not b:
        return dict(a)
    return {
        "input_tokens": int(a.get("input_tokens") or 0) + int(b.get("input_tokens") or 0),
        "output_tokens": int(a.get("output_tokens") or 0) + int(b.get("output_tokens") or 0),
        "cached_tokens": int(a.get("cached_tokens") or 0) + int(b.get("cached_tokens") or 0),
        "total_tokens": int(a.get("total_tokens") or 0) + int(b.get("total_tokens") or 0),
    }


def _unpack_llm_result(res: tuple[Any, ...]) -> tuple[dict[str, Any] | None, dict[str, int], str]:
    """Support both 3-tuple ``(parsed, usage, model)`` and legacy 2-tuple ``(parsed, model)`` mocks."""
    if len(res) == 3:
        parsed, usage, model = res
        return (
            parsed if isinstance(parsed, dict) else None,
            dict(usage) if isinstance(usage, dict) else {},
            str(model or ""),
        )
    parsed, model = res[0], res[1]
    return (parsed if isinstance(parsed, dict) else None), {}, str(model or "")


def call_agy_json(
    settings: Settings,
    *,
    user_id: str,
    model: str,
    system_instruction: str,
    user_prompt: str,
    response_schema: dict[str, Any],
    tier: str = "medium",
    timeout: int = 120,
) -> tuple[dict[str, Any] | None, dict[str, int], str]:
    """Run a sandboxed one-shot Docker `agy` call using admin subscription OAuth for structured JSON."""
    return _core_call_agy_json(
        app_key="picks",
        users_dir=settings.users_dir,
        admin_gemini_dir=settings.admin_gemini_dir or (Path.home() / ".gemini"),
        admin_auth_mode=settings.admin_auth_mode,
        agent_image=settings.agent_image,
        sandbox_network=settings.sandbox_network,
        user_id=user_id,
        model=model,
        system_instruction=system_instruction,
        user_prompt=user_prompt,
        response_schema=response_schema,
        tier=tier,
        timeout=timeout,
    )


def call_gemini_json(
    settings: Settings,
    *,
    model: str,
    system_instruction: str,
    user_prompt: str,
    response_schema: dict[str, Any],
    temperature: float = 0.65,
    timeout: int = 45,
) -> tuple[dict[str, Any] | None, dict[str, int], str]:
    api_key = settings.gemini_api_key.strip()
    if not api_key:
        return None, {}, "fallback"
    url = f"{GEMINI_API_BASE}/{model}:generateContent"
    body: dict[str, Any] = {
        "systemInstruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": temperature,
            "responseMimeType": "application/json",
            "responseSchema": response_schema,
        },
    }
    try:
        resp = requests.post(
            url,
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
            json=body,
            timeout=timeout,
        )
        if resp.status_code != 200:
            logger.warning("Gemini API returned %s: %s", resp.status_code, resp.text[:300])
            return None, {}, "fallback"
        data = resp.json()
        usage = _extract_usage(data)
        candidates = data.get("candidates") or []
        if not candidates:
            return None, usage, "fallback"
        parts = ((candidates[0].get("content") or {}).get("parts")) or []
        raw_text = "".join(str(p.get("text") or "") for p in parts if not p.get("thought")).strip()
        if not raw_text:
            return None, usage, "fallback"
        parsed = json.loads(_strip_json_fences(raw_text))
        return (parsed if isinstance(parsed, dict) else None), usage, model
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Gemini JSON call failed: %s", exc)
        return None, {}, "fallback"


def build_compact_taste_prompt_context(
    db: PicksDB,
    user_email: str,
    medium: str,
    *,
    genre_hint: str = "",
    include_shelf: bool = False,
) -> dict[str, Any]:
    """Assemble high-signal taste anchors, anti-anchors, and exclusion list without prompt bloat."""
    items, _ = db.list_items(user_email, medium=medium, limit=2000)
    genre_low = genre_hint.strip().casefold()

    genre_greats: list[str] = []
    other_greats: list[str] = []
    goods_in_genre: list[str] = []
    anti_anchors: list[str] = []
    passed_not_taste: list[str] = []
    passed_titles: list[str] = []
    shelf_candidates: list[str] = []
    consumed_in_genre: list[str] = []
    consumed_other: list[str] = []
    want_in_genre: list[str] = []
    want_other: list[str] = []

    for it in items:
        genres = [g.casefold() for g in (it.get("genres") or [])]
        in_genre = bool(genre_low) and (
            genre_low in genres or genre_low in str(it.get("subgenre") or "").casefold()
        )
        label = f"{it['title']} ({it['creator'] or 'Unknown'}, {it['release_year'] or 'n/a'})"
        if it["subgenre"]:
            label += f" [{it['subgenre']}]"

        if it["status"] == "consumed":
            if in_genre:
                consumed_in_genre.append(it["title"])
            else:
                consumed_other.append(it["title"])
            if it["rating"] == "Great":
                (genre_greats if in_genre else other_greats).append(label)
            elif it["rating"] == "Good" and in_genre:
                goods_in_genre.append(label)
            elif it["rating"] in ("Meh", "Bad"):
                anti_anchors.append(f"{label} — rated {it['rating']}")
        elif it["status"] == "passed":
            passed_titles.append(it["title"])
            reason = f" ({it['pass_reason']})" if it["pass_reason"] else ""
            passed_not_taste.append(f"{it['title']}{reason}")
        elif it["status"] == "want":
            if in_genre:
                want_in_genre.append(it["title"])
            else:
                want_other.append(it["title"])
            if include_shelf and (not genre_low or in_genre):
                shelf_candidates.append(label)

    rng = random.Random()
    if len(genre_greats) > 14:
        rng.shuffle(genre_greats)
    if len(other_greats) > 10:
        rng.shuffle(other_greats)
    if len(goods_in_genre) > 8:
        rng.shuffle(goods_in_genre)
    if len(anti_anchors) > 12:
        rng.shuffle(anti_anchors)
    if len(shelf_candidates) > 14:
        rng.shuffle(shelf_candidates)

    summary = db.compute_taste_summary(user_email, medium)
    top_creators = [f"{c['name']} ({c['count']})" for c in summary["top_creators"][:10]]
    if include_shelf:
        raw_exclusions = [*consumed_in_genre, *passed_titles, *consumed_other]
    else:
        raw_exclusions = [*consumed_in_genre, *want_in_genre, *passed_titles, *consumed_other, *want_other]
    exclusions = list(dict.fromkeys(raw_exclusions))[:1200]

    return {
        "genre_greats": genre_greats[:14],
        "other_greats": other_greats[:10],
        "goods_in_genre": goods_in_genre[:8],
        "anti_anchors": anti_anchors[:12],
        "passed": passed_not_taste[:20],
        "top_creators": top_creators,
        "notes": summary["notes"],
        "shelf_candidates": shelf_candidates[:14],
        "exclusions": exclusions,
    }


def _fallback_deal(medium: str, genre: str, query: str) -> dict[str, Any]:
    """Deterministic fallback when GEMINI_API_KEY is unset (e.g., unit tests or offline dev)."""
    if medium == "book":
        picks = [
            {
                "title": "The Gone World",
                "creator": "Tom Sweterlitsch",
                "translator": "",
                "release_year": 2018,
                "genres": ["Sci-Fi", "Crime", "Horror"],
                "subgenre": "Time-travel noir",
                "description": "In 1997, NCIS investigator Shannon Moss searches for a Navy SEAL's missing family using classified deep-time travel into unstable futures.",
                "why_it_fits": "Blends procedural crime craft with eerie cosmic sci-fi dread.",
                "vibe_tags": ["Procedural noir", "Cosmic dread", "Taut"],
                "runtime_or_pages": "~380 pp.",
            },
            {
                "title": "The Hot Rock",
                "creator": "Donald E. Westlake",
                "translator": "",
                "release_year": 1970,
                "genres": ["Crime", "Fiction"],
                "subgenre": "Comic heist caper",
                "description": "Career criminal John Dortmunder agrees to steal a priceless emerald — and ends up having to steal it five different times.",
                "why_it_fits": "Razor-sharp comic timing built around meticulous heist mechanics going sideways.",
                "vibe_tags": ["Dry wit", "Clockwork caper", "1970s NYC"],
                "runtime_or_pages": "~250 pp.",
            },
            {
                "title": "The Friends of Eddie Coyle",
                "creator": "George V. Higgins",
                "translator": "",
                "release_year": 1970,
                "genres": ["Crime"],
                "subgenre": "Dialogue crime noir",
                "description": "An aging Boston gunrunner tries to dodge prison by quietly informing while bank robbers close in around him.",
                "why_it_fits": "Unsurpassed naturalistic dialogue and unsentimental working-class noir.",
                "vibe_tags": ["Razor dialogue", "Lean", "70s Boston"],
                "runtime_or_pages": "~185 pp.",
            },
            {
                "title": "Piranesi",
                "creator": "Susanna Clarke",
                "translator": "",
                "release_year": 2020,
                "genres": ["Fantasy", "Fiction"],
                "subgenre": "Labyrinthine mystery",
                "description": "A gentle explorer maps an infinite House of statues and indoor tides, slowly uncovering the unsettling truth about how he arrived.",
                "why_it_fits": "Compact, atmospheric puzzle-box storytelling with immense restraint.",
                "vibe_tags": ["Atmospheric", "Puzzle-box", "Short"],
                "runtime_or_pages": "~245 pp.",
            },
            {
                "title": "Annihilation",
                "creator": "Jeff VanderMeer",
                "translator": "",
                "release_year": 2014,
                "genres": ["Sci-Fi", "Horror"],
                "subgenre": "Ecological weird fiction",
                "description": "A biologist joins the twelfth expedition into a quarantined coastal zone rewriting local nature.",
                "why_it_fits": "Razor-sharp, eerie, and easily finished in one sitting.",
                "vibe_tags": ["Compact", "Uncanny", "Hypnotic"],
                "runtime_or_pages": "~195 pp.",
            },
            {
                "title": "Rogue Male",
                "creator": "Geoffrey Household",
                "translator": "",
                "release_year": 1939,
                "genres": ["Thriller"],
                "subgenre": "Pre-war manhunt thriller",
                "description": "A British sportsman stalks a European dictator for sport, is caught, and flees home to Dorset with assassins on his trail.",
                "why_it_fits": "Taut, stripped-down survival suspense under 200 pages.",
                "vibe_tags": ["Lean", "Tense", "Classic"],
                "runtime_or_pages": "~190 pp.",
            },
        ]
    else:
        picks = [
            {
                "title": "Memories of Murder",
                "creator": "Bong Joon-ho",
                "translator": "",
                "release_year": 2003,
                "genres": ["Drama", "Thriller"],
                "subgenre": "Procedural crime thriller",
                "description": "In 1986 rural South Korea, two local detectives and a Seoul investigator pursue a series of baffling murders with rudimentary forensics.",
                "why_it_fits": "Balances dark procedural tension with sharp human observation and unforgettable atmosphere.",
                "vibe_tags": ["Procedural", "Atmospheric", "Korean classic"],
                "runtime_or_pages": "2h 11m",
            },
            {
                "title": "Thief",
                "creator": "Michael Mann",
                "translator": "",
                "release_year": 1981,
                "genres": ["Action", "Thriller", "Drama"],
                "subgenre": "Neo-noir heist",
                "description": "A disciplined safecracker takes one last high-stakes job for the Chicago mob to buy his way into a quiet life.",
                "why_it_fits": "Obsessive craft detail, neon rain-slick visuals, and zero wasted scenes.",
                "vibe_tags": ["Competence porn", "Neon noir", "1980s"],
                "runtime_or_pages": "2h 03m",
            },
            {
                "title": "Green Room",
                "creator": "Jeremy Saulnier",
                "translator": "",
                "release_year": 2015,
                "genres": ["Horror", "Thriller"],
                "subgenre": "Siege survival thriller",
                "description": "A touring punk band witnesses a crime backstage at a remote Pacific Northwest venue and must outthink the ruthless owner to escape.",
                "why_it_fits": "Lean 95-minute pressure cooker where characters act like real, panicked people.",
                "vibe_tags": ["Relentless", "95 min", "Grounded"],
                "runtime_or_pages": "1h 35m",
            },
            {
                "title": "The Taking of Pelham One Two Three",
                "creator": "Joseph Sargent",
                "translator": "",
                "release_year": 1974,
                "genres": ["Thriller", "Action"],
                "subgenre": "1970s transit heist",
                "description": "Four color-coded gunmen hijack a New York City subway car and demand $1 million within an hour as a cynical transit lieutenant stalls them.",
                "why_it_fits": "Crackling 1970s New York banter paired with ticking-clock procedural suspense.",
                "vibe_tags": ["1970s NYC", "Witty", "Ticking clock"],
                "runtime_or_pages": "1h 44m",
            },
            {
                "title": "Blood Simple",
                "creator": "Joel Coen",
                "translator": "",
                "release_year": 1984,
                "genres": ["Thriller", "Drama"],
                "subgenre": "Texas neo-noir",
                "description": "A jealous bar owner hires a sleazy private detective, setting off a chain of dark comic miscalculations.",
                "why_it_fits": "Tight under-100-minute clockwork suspense with dry wit.",
                "vibe_tags": ["Clockwork plot", "99 min", "Neo-noir"],
                "runtime_or_pages": "1h 39m",
            },
            {
                "title": "The Limey",
                "creator": "Steven Soderbergh",
                "translator": "",
                "release_year": 1999,
                "genres": ["Thriller", "Drama"],
                "subgenre": "Lean revenge noir",
                "description": "An ex-convict flies from London to Los Angeles to investigate his daughter's suspicious death.",
                "why_it_fits": "Crisp 89-minute structure and sharp fractured editing.",
                "vibe_tags": ["89 min", "Spare", "LA noir"],
                "runtime_or_pages": "1h 29m",
            },
        ]
    label = genre or (query[:36] if query else f"{medium.title()} Picks")
    return {
        "trail_title": label,
        "picks": picks,
        "pivot_chips": [
            "Darker & bleaker",
            "Tighter & shorter",
            "Dry humor",
            "1970s–80s era",
            "International",
        ],
    }


def _match_in_index(
    dedupe_idx: dict[str, list[dict[str, Any]]],
    title: str,
    creator: str,
) -> dict[str, Any] | None:
    t_norm = normalize_key(title, strip_article=True)
    matches = dedupe_idx.get(t_norm) or []
    if not matches:
        return None
    if len(matches) == 1 or not creator.strip():
        return matches[0]
    c_tokens = {tok for tok in normalize_key(creator).split() if len(tok) > 1}
    for m in matches:
        r_tokens = {tok for tok in str(m.get("creator_norm") or "").split() if len(tok) > 1}
        if not r_tokens or (c_tokens & r_tokens):
            return m
    return None


def deal_recommendations(
    settings: Settings,
    db: PicksDB,
    user_email: str,
    *,
    medium: str,
    genre: str = "",
    query: str = "",
    refiners: dict[str, Any] | None = None,
    anchor_title: str = "",
    anchor_creator: str = "",
    steer_prompt: str = "",
    excluded_titles: list[str] | None = None,
    verify_external: bool = True,
    use_admin_subscription: bool = False,
    user_id: str = "",
) -> dict[str, Any]:
    """Generate 4 verified, deduplicated, taste-matched recommendations + 5 steering chips."""
    refiners = refiners or {}
    include_shelf = bool(refiners.get("include_shelf", False))
    ctx = build_compact_taste_prompt_context(
        db,
        user_email,
        medium,
        genre_hint=genre,
        include_shelf=include_shelf,
    )
    allowed_genres = DEFAULT_GENRES.get(medium, [])
    session_excluded = [t.strip() for t in (excluded_titles or []) if str(t).strip()]
    all_excluded = list(dict.fromkeys([*session_excluded, *ctx["exclusions"]]))[:1250]
    recent_trail_titles = [
        str(t.get("title") or "").strip()
        for t in db.list_trails(user_email, medium=medium, limit=8)
        if str(t.get("title") or "").strip()
    ]

    prompt_lines = [
        f"Medium: {medium.upper()} (standard genres: {', '.join(allowed_genres)})",
    ]
    if genre:
        prompt_lines.append(f"Selected genre focus: {genre}")
    if query:
        prompt_lines.append(f"User seed / mood prompt: {query}")
    if anchor_title:
        prompt_lines.append(
            f"Anchor ('More like this'): {anchor_title}"
            + (f" by {anchor_creator}" if anchor_creator else "")
        )
    if steer_prompt:
        prompt_lines.append(f"Active steering refinement: {steer_prompt}")
    if recent_trail_titles and not steer_prompt and not anchor_title:
        prompt_lines.append(
            "Recent exploration angles already done (pick a DISTINCT sub-angle, era, or craft lens "
            "and a fresh trail_title that does NOT reuse those phrases): "
            + " | ".join(recent_trail_titles)
        )

    max_length = parse_length_refiner_limit(refiners.get("length"), medium)
    refiner_notes = []
    if refiners.get("length"):
        if max_length is not None:
            unit = "minutes" if medium == "movie" else "pages"
            refiner_notes.append(f"Length/Runtime: {refiners['length']} (STRICTLY <= {max_length} {unit})")
        else:
            refiner_notes.append(f"Length/Runtime: {refiners['length']}")
    if refiners.get("era"):
        refiner_notes.append(f"Era: {refiners['era']}")
    if refiners.get("familiarity"):
        refiner_notes.append(f"Discovery tier: {refiners['familiarity']}")
    if refiners.get("mood"):
        refiner_notes.append(f"Mood: {refiners['mood']}")
    if refiner_notes:
        prompt_lines.append("Active refiners: " + " | ".join(refiner_notes))

    if ctx["notes"]:
        prompt_lines.append(f"\nUser's personal taste notes:\n{ctx['notes']}")
    if ctx["genre_greats"]:
        prompt_lines.append("\nUser's GREAT-rated favorites in this area:\n- " + "\n- ".join(ctx["genre_greats"]))
    if ctx["other_greats"]:
        prompt_lines.append("\nOther GREAT-rated favorites across their library:\n- " + "\n- ".join(ctx["other_greats"]))
    if ctx["goods_in_genre"]:
        prompt_lines.append("\nAlso liked (Good):\n- " + "\n- ".join(ctx["goods_in_genre"]))
    if ctx["top_creators"]:
        prompt_lines.append("\nFavorite creators: " + ", ".join(ctx["top_creators"]))
    if ctx["anti_anchors"]:
        prompt_lines.append("\nAvoid patterns like these Meh/Bad titles:\n- " + "\n- ".join(ctx["anti_anchors"]))
    if ctx["passed"]:
        prompt_lines.append("\nRecently passed on (do not re-suggest):\n- " + "\n- ".join(ctx["passed"]))
    if include_shelf and ctx["shelf_candidates"]:
        prompt_lines.append(
            "\nInclude AT MOST ONE strong match from the user's own unread/unwatched shelf below if it genuinely fits:\n- "
            + "\n- ".join(ctx["shelf_candidates"])
        )
    if all_excluded:
        prompt_lines.append(
            "\nSTRICT EXCLUSIONS (already in user's library or shown in this session — NEVER suggest ANY of these):\n"
            + ", ".join(all_excluded)
        )
    prompt_lines.append(
        "\nReturn 8 diverse, high-craft candidates NOT in the strict exclusions list, plus 5 crisp steering pivot_chips for the next click. "
        "Order the first 4 as a varied hand: 2–3 strong taste matches plus 1–2 unusual/surprising wildcards (e.g. an unexpected era, international cut, genre blend, or left-field cult gem — not a dead-center match, though still respecting their dislikes), and mirror that mix in slots 5–8 as backups. Avoid clustering picks in the same decade or exact micro-trope unless explicitly requested."
    )

    custom_prompt = load_custom_prompt(settings.data_dir)
    sys_prompt = CURATOR_VOICE
    if custom_prompt:
        sys_prompt += f"\n\nAdditional user curation instructions:\n{custom_prompt}"

    def _invoke_deal_llm(prompt_text: str) -> tuple[dict[str, Any] | None, dict[str, int], str, str]:
        if use_admin_subscription and settings.admin_auth_mode != "api_key":
            sub_parsed, sub_usage, sub_model = _unpack_llm_result(
                call_agy_json(
                    settings,
                    user_id=user_id or user_email,
                    model=settings.fast_model,
                    system_instruction=sys_prompt,
                    user_prompt=prompt_text,
                    response_schema=DEAL_SCHEMA,
                    tier="medium",
                    timeout=120,
                )
            )
            if sub_parsed and isinstance(sub_parsed.get("picks"), list):
                return sub_parsed, sub_usage, sub_model, "subscription"
        api_parsed, api_usage, api_model = _unpack_llm_result(
            call_gemini_json(
                settings,
                model=settings.fast_model,
                system_instruction=sys_prompt,
                user_prompt=prompt_text,
                response_schema=DEAL_SCHEMA,
                temperature=0.85,
            )
        )
        if api_parsed and isinstance(api_parsed.get("picks"), list):
            return api_parsed, api_usage, api_model, "api_key"
        return None, {}, "fallback", "fallback"

    base_prompt = "\n".join(prompt_lines)
    parsed, total_usage, model_used, auth_mode = _invoke_deal_llm(base_prompt)
    if not parsed:
        parsed = _fallback_deal(medium, genre, query or steer_prompt or anchor_title)
        total_usage = {}
        model_used = "fallback"
        auth_mode = "fallback"

    logger.info("Picks deal generated via %s (%s)", auth_mode, model_used)

    # Deterministic deduplication & length-cap enforcement against FULL local library + session exclusions
    dedupe_idx = db.build_dedupe_index(user_email, medium)
    session_excl_norm = {normalize_key(t, strip_article=True) for t in session_excluded}
    seen_round: set[str] = set()
    filtered: list[dict[str, Any]] = []
    backup_pool: list[dict[str, Any]] = []
    rejected_titles: list[str] = []
    rejected_length: list[str] = []

    def _collect_candidates(raw_picks: list[Any], *, target_list: list[dict[str, Any]] | None = None, limit: int = 4) -> None:
        dest = filtered if target_list is None else target_list
        for raw in raw_picks or []:
            if not isinstance(raw, dict):
                continue
            title = " ".join(str(raw.get("title") or "").split())[:220]
            creator = " ".join(str(raw.get("creator") or "").split())[:160]
            if not title:
                continue
            t_norm = normalize_key(title, strip_article=True)
            if not t_norm or t_norm in seen_round:
                continue
            if t_norm in session_excl_norm:
                rejected_titles.append(title)
                continue
            raw_len_str = str(raw.get("runtime_or_pages") or "").strip()[:40]
            if max_length is not None:
                parsed_len = parse_length_value(raw_len_str, medium)
                if parsed_len is not None and parsed_len > max_length:
                    rejected_length.append(f"{title} ({raw_len_str})")
                    continue
            existing = _match_in_index(dedupe_idx, title, creator)
            on_shelf = False
            library_id = ""
            existing_status = ""
            if existing is not None:
                if existing["status"] in ("consumed", "passed"):
                    rejected_titles.append(title)
                    continue
                if existing["status"] == "want":
                    if not include_shelf:
                        rejected_titles.append(title)
                        continue
                    on_shelf = True
                    library_id = existing["id"]
                    existing_status = "want"

            seen_round.add(t_norm)
            genres_clean = [str(g).strip()[:50] for g in (raw.get("genres") or []) if str(g).strip()][:3]
            vibe_tags = [str(v).strip()[:40] for v in (raw.get("vibe_tags") or []) if str(v).strip()][:4]
            cand = {
                "medium": medium,
                "title": title,
                "creator": creator,
                "translator": str(raw.get("translator") or "").strip()[:140] if medium == "book" else "",
                "release_year": raw.get("release_year"),
                "genres": genres_clean or ([genre] if genre else []),
                "subgenre": str(raw.get("subgenre") or "").strip()[:100],
                "description": truncate_clean(str(raw.get("description") or ""), 700),
                "why_it_fits": truncate_clean(str(raw.get("why_it_fits") or ""), 500),
                "vibe_tags": vibe_tags,
                "runtime_or_pages": raw_len_str,
                "on_shelf": on_shelf,
                "library_id": library_id,
                "library_status": existing_status,
                "cover_url": existing["cover_url"] if existing and existing.get("cover_url") else "",
                "trailer_url": (
                    persisted_trailer_url(existing["trailer_url"])
                    if existing and existing.get("trailer_url")
                    else ""
                ),
            }
            if len(dest) < limit:
                dest.append(cand)
            else:
                backup_pool.append(cand)

    _collect_candidates(parsed.get("picks") or [])

    # Automatic 1-pass top-up if heavy library deduplication or length filtering left fewer than 4 picks
    if len(filtered) < 4 and auth_mode != "fallback":
        needed = 4 - len(filtered)
        topup_note = [
            f"\nTOP-UP REQUIRED: Your previous batch had fewer than 4 eligible picks. "
            f"Return {max(6, needed * 2)} MORE distinct, deeper-cut {medium}s matching all active constraints.",
        ]
        if filtered:
            topup_note.append("Already picked (do not repeat): " + ", ".join(p["title"] for p in filtered))
        if rejected_titles:
            topup_note.append("Rejected collisions (already in library — NEVER suggest): " + ", ".join(rejected_titles))
        if rejected_length and max_length is not None:
            unit = "minutes" if medium == "movie" else "pages"
            topup_note.append(
                f"Rejected for exceeding length limit (<= {max_length} {unit}): " + ", ".join(rejected_length)
            )
        topup_parsed, topup_usage, topup_model, topup_auth = _invoke_deal_llm(
            base_prompt + "\n" + "\n".join(topup_note)
        )
        if topup_usage:
            total_usage = _sum_usage(total_usage, topup_usage)
        if topup_parsed and isinstance(topup_parsed.get("picks"), list):
            logger.info("Picks top-up generated via %s (%s)", topup_auth, topup_model)
            _collect_candidates(topup_parsed.get("picks") or [])

    verified_picks = verify_candidates_parallel(
        settings,
        medium,
        filtered,
        verify_external=verify_external,
    )
    if max_length is not None:
        verified_picks = [
            p
            for p in verified_picks
            if (plen := parse_length_value(p.get("runtime_or_pages"), medium)) is None or plen <= max_length
        ]
        if len(verified_picks) < 4 and backup_pool:
            extra_verified = verify_candidates_parallel(
                settings,
                medium,
                backup_pool[: 4 - len(verified_picks) + 2],
                verify_external=verify_external,
            )
            for p in extra_verified:
                if len(verified_picks) >= 4:
                    break
                plen = parse_length_value(p.get("runtime_or_pages"), medium)
                if plen is None or plen <= max_length:
                    verified_picks.append(p)
    pivot_chips = [
        str(c).strip()[:44] for c in (parsed.get("pivot_chips") or []) if str(c).strip()
    ][:6]
    if not pivot_chips:
        pivot_chips = ["Darker tone", "Faster pace", "Dry humor", "Older classic", "International"]

    trail_title = str(parsed.get("trail_title") or genre or query or anchor_title or f"{medium.title()} Picks").strip()[:120]
    return {
        "trail_title": trail_title,
        "picks": verified_picks,
        "pivot_chips": pivot_chips,
        "model_used": model_used,
        "auth_mode": auth_mode,
        "usage": total_usage,
    }


def explain_pick_deep_look(
    settings: Settings,
    db: PicksDB,
    user_email: str,
    *,
    medium: str,
    title: str,
    creator: str = "",
    release_year: int | None = None,
    description: str = "",
    use_admin_subscription: bool = False,
    user_id: str = "",
) -> dict[str, Any]:
    """On-demand spoiler-free deeper take tailored to the user's library."""
    ctx = build_compact_taste_prompt_context(db, user_email, medium)
    prompt = (
        f"Title: {title} ({creator or 'Unknown'}, {release_year or 'n/a'}) [{medium}]\n"
        f"Premise: {description}\n\n"
        f"User's Great favorites: {', '.join((ctx['genre_greats'] + ctx['other_greats'])[:10])}\n"
        f"User's dislikes/caveats: {', '.join(ctx['anti_anchors'][:6])}\n"
        f"User taste notes: {ctx['notes'] or 'None'}\n\n"
        "Give a sharp, strictly spoiler-free deep look: craft/voice pitch, pacing & mood, "
        "honest taste alignment + any caveats, and 3 concrete branch angles."
    )
    parsed: dict[str, Any] | None = None
    usage: dict[str, int] = {}
    model_used = ""
    auth_mode = "api_key"
    if use_admin_subscription and settings.admin_auth_mode != "api_key":
        parsed, usage, model_used = _unpack_llm_result(
            call_agy_json(
                settings,
                user_id=user_id or user_email,
                model=settings.deep_model,
                system_instruction=CURATOR_VOICE,
                user_prompt=prompt,
                response_schema=DEEP_LOOK_SCHEMA,
                tier="medium",
                timeout=120,
            )
        )
        if parsed and parsed.get("pitch"):
            auth_mode = "subscription"
        else:
            parsed = None
            usage = {}

    if parsed is None:
        parsed, usage, model_used = _unpack_llm_result(
            call_gemini_json(
                settings,
                model=settings.deep_model,
                system_instruction=CURATOR_VOICE,
                user_prompt=prompt,
                response_schema=DEEP_LOOK_SCHEMA,
                temperature=0.55,
            )
        )
        auth_mode = "api_key"

    desc_norm = " ".join(str(description or "").split()).casefold()
    if not parsed:
        byline = f" by {creator}" if creator else ""
        return {
            "pitch": f"Explore {title}{byline} for its distinctive craft, voice, and sense of place.",
            "pacing_and_mood": "Measured, character-driven tension with strong atmosphere.",
            "taste_alignment": "Selected to align with your highest-rated favorites in this genre.",
            "branch_angles": [
                f"Darker than {title}",
                f"Faster pace than {title}",
                f"Same era as {title}",
            ],
            "model_used": "fallback",
            "auth_mode": "fallback",
            "usage": {},
        }
    pitch = str(parsed.get("pitch") or "").strip()
    if desc_norm and " ".join(pitch.split()).casefold() == desc_norm:
        pitch = ""
    return {
        "pitch": pitch,
        "pacing_and_mood": str(parsed.get("pacing_and_mood") or "").strip(),
        "taste_alignment": str(parsed.get("taste_alignment") or "").strip(),
        "branch_angles": [str(x).strip()[:60] for x in (parsed.get("branch_angles") or []) if str(x).strip()][:4],
        "model_used": model_used,
        "auth_mode": auth_mode,
        "usage": usage,
    }


RESEARCH_ITEM_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "title": {"type": "STRING", "description": "Canonical properly capitalized book or movie title."},
        "creator": {"type": "STRING", "description": "Primary Author (for books) or Director (for movies)."},
        "translator": {"type": "STRING", "description": "Translator name if a translated book, else empty string."},
        "release_year": {"type": "INTEGER", "description": "Original publication or theatrical release year."},
        "genres": {
            "type": "ARRAY",
            "items": {"type": "STRING"},
            "description": "1-3 primary genres chosen strictly from the medium's standard genre list.",
        },
        "subgenre": {"type": "STRING", "description": "Crisp 2-5 word subgenre label."},
        "description": {"type": "STRING", "description": "Tight 1-2 sentence spoiler-free premise."},
        "runtime_or_pages": {
            "type": "STRING",
            "description": "Approximate length (e.g. '~320 pp.' or '1h 58m'), else empty string.",
        },
    },
    "required": [
        "title",
        "creator",
        "translator",
        "release_year",
        "genres",
        "subgenre",
        "description",
        "runtime_or_pages",
    ],
}

RESEARCH_PREVIEW_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "medium": {
            "type": "STRING",
            "enum": ["book", "movie"],
            "description": "Detected or confirmed medium: 'book' or 'movie'.",
        },
        **RESEARCH_ITEM_SCHEMA["properties"],
    },
    "required": ["medium", *RESEARCH_ITEM_SCHEMA["required"]],
}


def _clean_release_year(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        yr = int(str(raw).strip()[:4])
    except ValueError:
        return None
    return yr if 1400 <= yr <= 2100 else None


_QUERY_PAREN_YEAR_RE = re.compile(r"\s*\((18\d{2}|19\d{2}|20\d{2})\)\s*$")
_QUERY_TRAILING_YEAR_RE = re.compile(r"\s+(18\d{2}|19\d{2}|20\d{2})\s*$")
_QUERY_BY_CREATOR_RE = re.compile(r"^(.+?)\s+by\s+(.+)$", re.IGNORECASE)


def _parse_fallback_query_hints(raw_query: str) -> tuple[str, str, int | None]:
    """Extract clean title, optional creator, and optional year from freeform quick-add text."""
    text = " ".join(str(raw_query or "").split()).strip()
    if not text or text.startswith(("http://", "https://")):
        return text[:220], "", None
    year: int | None = None
    m_yr = _QUERY_PAREN_YEAR_RE.search(text) or _QUERY_TRAILING_YEAR_RE.search(text)
    if m_yr:
        candidate_title = text[: m_yr.start()].strip(" ,.-")
        if candidate_title:
            year = _clean_release_year(m_yr.group(1))
            text = candidate_title
    creator = ""
    m_by = _QUERY_BY_CREATOR_RE.match(text)
    if m_by:
        t_part = m_by.group(1).strip(" ,.-")
        c_part = m_by.group(2).strip(" ,.-")
        if t_part and c_part and len(c_part.split()) <= 5:
            text = t_part
            creator = c_part[:160]
    return text[:220], creator, year


def _infer_fallback_medium(raw_query: str, medium_hint: str) -> str:
    if medium_hint in ("book", "movie"):
        return medium_hint
    low = str(raw_query or "").casefold()
    if any(tok in low for tok in ("imdb.com", "letterboxd.com", "themoviedb.org", " movie", " film")):
        return "movie"
    return "book"


def _coerce_raw_genres(raw: Any) -> list[str]:
    if isinstance(raw, str):
        return [g.strip() for g in re.split(r"[,;/|]", raw) if g.strip()]
    if isinstance(raw, (list, tuple, set)):
        return [str(g).strip() for g in raw if str(g).strip()]
    return []


def research_library_item_preview(
    settings: Settings,
    *,
    medium: str = "",
    query: str = "",
    media_bytes: bytes | None = None,
    mime_type: str = "",
    filename: str = "",
    use_admin_subscription: bool = False,
    user_id: str = "",
    verify_external: bool = True,
) -> dict[str, Any]:
    """Identify & research full metadata from text/URL and/or image/PDF without saving."""
    raw_medium = (medium or "").strip().lower()
    medium_hint = raw_medium if raw_medium in ("book", "movie") else ""
    clean_query = " ".join(str(query or "").split())[:2000]
    has_media = media_bytes is not None and len(media_bytes) > 0
    if not has_media and not clean_query:
        raise ExtractionError(
            "Provide a title, URL, text snippet, or cover/poster image to autofill.",
            status_code=400,
        )

    book_genres = ", ".join(DEFAULT_GENRES.get("book", []))
    movie_genres = ", ".join(DEFAULT_GENRES.get("movie", []))
    sys_prompt = (
        "You are an accurate, concise bibliographic and film metadata researcher. "
        "Identify the real published book or released feature film from the user's title, URL, text blurb, "
        "or attached image/screenshot/cover/poster/PDF (handling minor typos, partial titles, or remakes sensibly — "
        "pick the most notable/canonical match unless a year, creator, URL, or image specifies another). "
        "Never invent facts or include spoilers."
    )
    medium_line = (
        f"Preferred medium hint: {medium_hint.upper()} (unless the image or URL clearly depicts the opposite medium, return medium='{medium_hint}')."
        if medium_hint
        else "Medium: Auto-detect whether this is a 'book' or a 'movie'."
    )
    query_line = (
        f"User text / URL: {clean_query}"
        if clean_query
        else "User text / URL: (none — identify the book or movie from the attached image/document)"
    )
    user_prompt = (
        f"{medium_line}\n"
        f"{query_line}\n"
        f"Standard book genres: {book_genres}\n"
        f"Standard movie genres: {movie_genres}\n\n"
        "Return medium ('book' or 'movie'), canonical title, primary author (for books) or director (for movies), "
        "translator (if translated book else empty string), original release year, 1-3 standard genres strictly "
        "from that medium's list, a crisp 2-5 word subgenre, a tight 1-2 sentence spoiler-free premise, and "
        "approximate page count or runtime."
    )

    parsed: dict[str, Any] | None = None
    usage: dict[str, int] = {}
    model_used = ""
    auth_mode = "api_key"

    if has_media:
        parsed = extract_structured_json(
            api_key=settings.gemini_api_key,
            system_prompt=sys_prompt,
            response_schema=RESEARCH_PREVIEW_SCHEMA,
            text=user_prompt,
            media_bytes=media_bytes,
            mime_type=mime_type,
            filename=filename,
            model=settings.fast_model,
            temperature=0.2,
            timeout=45.0,
        )
        model_used = settings.fast_model
        auth_mode = "api_key"
    else:
        if use_admin_subscription and settings.admin_auth_mode != "api_key":
            parsed, usage, model_used = _unpack_llm_result(
                call_agy_json(
                    settings,
                    user_id=user_id,
                    model=settings.fast_model,
                    system_instruction=sys_prompt,
                    user_prompt=user_prompt,
                    response_schema=RESEARCH_PREVIEW_SCHEMA,
                    tier="medium",
                    timeout=90,
                )
            )
            if parsed and parsed.get("title"):
                auth_mode = "subscription"
            else:
                parsed = None
                usage = {}

        if parsed is None and settings.gemini_api_key.strip():
            parsed = extract_structured_json(
                api_key=settings.gemini_api_key,
                system_prompt=sys_prompt,
                response_schema=RESEARCH_PREVIEW_SCHEMA,
                text=user_prompt,
                model=settings.fast_model,
                temperature=0.2,
                timeout=45.0,
            )
            model_used = settings.fast_model
            auth_mode = "api_key"
        elif parsed is None:
            auth_mode = "fallback"
            model_used = "fallback"

    logger.info(
        "Picks research preview via %s (%s) media=%s for %r",
        auth_mode,
        model_used or "fallback",
        has_media,
        clean_query[:80],
    )

    parsed_dict = parsed if isinstance(parsed, dict) else {}
    detected_medium = str(parsed_dict.get("medium") or "").strip().lower()
    resolved_medium = (
        detected_medium
        if detected_medium in ("book", "movie")
        else _infer_fallback_medium(clean_query, medium_hint)
    )

    allowed_genres = DEFAULT_GENRES.get(resolved_medium, [])
    allowed_map = {g.casefold(): g for g in allowed_genres}
    raw_genres = _coerce_raw_genres(parsed_dict.get("genres") or parsed_dict.get("genre"))
    clean_genres: list[str] = []
    for g in raw_genres:
        canon = allowed_map.get(g.casefold(), g)
        if canon not in clean_genres:
            clean_genres.append(canon)
        if len(clean_genres) >= 3:
            break

    fb_title, fb_creator, fb_year = _parse_fallback_query_hints(clean_query)
    raw_creator = (
        parsed_dict.get("creator")
        or parsed_dict.get("author")
        or parsed_dict.get("director")
        or fb_creator
    )
    raw_year = (
        parsed_dict.get("release_year")
        or parsed_dict.get("year")
        or parsed_dict.get("published_year")
        or fb_year
    )
    raw_subgenre = parsed_dict.get("subgenre") or parsed_dict.get("sub_genre") or ""
    raw_desc = (
        parsed_dict.get("description")
        or parsed_dict.get("overview")
        or parsed_dict.get("summary")
        or ""
    )
    raw_length = (
        parsed_dict.get("runtime_or_pages")
        or parsed_dict.get("runtime")
        or parsed_dict.get("pages")
        or ""
    )
    candidate: dict[str, Any] = {
        "medium": resolved_medium,
        "title": " ".join(str(parsed_dict.get("title") or fb_title).split())[:220] or fb_title,
        "creator": " ".join(str(raw_creator or "").split())[:160],
        "translator": str(parsed_dict.get("translator") or "").strip()[:140] if resolved_medium == "book" else "",
        "release_year": _clean_release_year(raw_year),
        "genres": clean_genres,
        "subgenre": str(raw_subgenre).strip()[:100],
        "description": truncate_clean(str(raw_desc), 700),
        "runtime_or_pages": str(raw_length).strip()[:40],
        "cover_url": "",
        "trailer_url": "",
    }
    verified = verify_candidate(
        settings,
        resolved_medium,
        candidate,
        verify_external=verify_external,
        include_overview=True,
    )
    verified["medium"] = resolved_medium
    verified["model_used"] = model_used or "fallback"
    verified["auth_mode"] = auth_mode
    verified["usage"] = usage
    return verified
