"""Gemini discovery, live Search-grounded event search & multimodal Autofill pipelines for Radar."""

from __future__ import annotations

import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlparse

import requests
from toolbox_core.gemini_extract import (
    GEMINI_API_BASE,
    ExtractionError,
    extract_structured_json_with_usage,
)
from toolbox_core.overrides import load_custom_prompt

from app.config import Settings
from app.db import (
    EVENT_CATEGORIES,
    PLACE_CATEGORIES,
    RadarDB,
    clean_category,
    clean_hhmm_time,
    clean_iso_date,
    clean_price_level,
    clean_tags,
    normalize_key,
    sanitize_http_url,
    today_iso_utc,
)
from app.places_verify import (
    verify_place_candidate,
    verify_place_candidates_parallel,
)

logger = logging.getLogger("radar.ai")

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)
_GROUNDING_REDIRECT_HOST = "vertexaisearch.cloud.google.com"


def _is_grounding_redirect_url(url: str) -> bool:
    clean = str(url or "").strip()
    if not clean:
        return False
    try:
        parsed = urlparse(clean)
        return (parsed.hostname or "").lower() == _GROUNDING_REDIRECT_HOST
    except Exception:
        return False


def resolve_grounding_redirect_url(
    url: str,
    *,
    timeout: float = 4.0,
    session: Any = None,
) -> str:
    """Resolve an ephemeral Gemini grounding redirect URL to its canonical public http(s) destination.

    Strictly only contacts ``vertexaisearch.cloud.google.com`` (SSRF-safe). Returns ``""`` if resolution
    fails or returns a non-public / still-vertex URL so broken 404 proxy links never reach the UI.
    """
    clean = sanitize_http_url(url)
    if not clean:
        return ""
    if not _is_grounding_redirect_url(clean):
        return clean

    parsed = urlparse(clean)
    if parsed.scheme != "https" or not parsed.path.startswith("/grounding-api-redirect/"):
        return ""

    getter = getattr(session, "get", requests.get) if session is not None else requests.get
    try:
        resp = getter(
            clean,
            headers={"User-Agent": "PersonalToolboxRadar/0.1 (self-hosted)"},
            allow_redirects=False,
            timeout=timeout,
        )
        loc = (
            (resp.headers.get("Location") or resp.headers.get("location") or "").strip()
            if hasattr(resp, "headers")
            else ""
        )
        if resp.status_code in {301, 302, 303, 307, 308} and loc:
            dest = sanitize_http_url(loc)
            if dest and not _is_grounding_redirect_url(dest):
                return dest
    except Exception as exc:
        logger.debug("Grounding redirect resolution skipped: %s", exc)
    return ""


def _resolve_grounding_urls_parallel(
    urls: list[str],
    *,
    session: Any = None,
) -> dict[str, str]:
    unique = [u for u in dict.fromkeys(urls) if u]
    if not unique:
        return {}
    to_resolve = [u for u in unique if _is_grounding_redirect_url(u)]
    mapping: dict[str, str] = {u: u for u in unique if not _is_grounding_redirect_url(u)}
    if not to_resolve:
        return mapping
    if session is not None or len(to_resolve) == 1:
        for u in to_resolve:
            mapping[u] = resolve_grounding_redirect_url(u, session=session)
        return mapping
    with ThreadPoolExecutor(max_workers=min(6, len(to_resolve))) as pool:
        futs = {u: pool.submit(resolve_grounding_redirect_url, u) for u in to_resolve}
        for u, fut in futs.items():
            try:
                mapping[u] = fut.result(timeout=5.0)
            except Exception:
                mapping[u] = ""
    return mapping


def _match_source_url_for_event(title: str, venue: str, sources: list[dict[str, str]]) -> str:
    """Best-effort match from resolved grounding sources when Gemini omitted or proxied an event's URL."""
    if not sources:
        return ""
    tokens = {
        tok
        for tok in re.findall(r"[a-z0-9]{4,}", f"{title} {venue}".lower())
        if tok not in {"show", "exhibit", "event", "concert", "tickets", "york", "brooklyn", "manhattan"}
    }
    if not tokens:
        return ""
    best_url = ""
    best_score = 0
    for src in sources:
        hay = f"{src.get('title', '')} {src.get('url', '')}".lower()
        score = sum(1 for tok in tokens if tok in hay)
        if score > best_score:
            best_score = score
            best_url = src.get("url", "")
    return best_url if best_score >= 2 else ""

CAPTURE_EXTRACT_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "entity_type": {
            "type": "STRING",
            "description": "'place' for a restaurant, bar, cafe, museum, park, shop, or permanent venue; 'event' for a time-bound show, exhibit run, concert, screening, festival, talk, or pop-up.",
        },
        "name": {"type": "STRING", "description": "Place name (for places) or Event title (for events)."},
        "category": {"type": "STRING", "description": "Best matching Radar category."},
        "tags": {
            "type": "ARRAY",
            "items": {"type": "STRING"},
            "description": "Up to 6 concise cuisine, genre, or vibe tags.",
        },
        "venue_name": {"type": "STRING", "description": "For events, the venue name if known; empty for places."},
        "city": {"type": "STRING", "description": "City name."},
        "area": {"type": "STRING", "description": "Optional borough or major district (e.g., Brooklyn, Queens, Eastside)."},
        "neighborhood": {"type": "STRING", "description": "Specific neighborhood (e.g., Crown Heights, LES)."},
        "address": {"type": "STRING", "description": "Street address if mentioned."},
        "price_level": {"type": "STRING", "description": "For places: $, $$, $$$, $$$$, or empty."},
        "start_date": {"type": "STRING", "description": "For events: YYYY-MM-DD start date or empty."},
        "end_date": {"type": "STRING", "description": "For multi-day events/exhibits: YYYY-MM-DD end date or empty."},
        "start_time": {"type": "STRING", "description": "For events: HH:MM 24-hour start time or empty."},
        "end_time": {"type": "STRING", "description": "For events: HH:MM 24-hour end time or empty."},
        "recurrence_note": {"type": "STRING", "description": "For recurring/seasonal events, concise text like 'Sundays Apr-Oct'."},
        "ticket_deadline": {"type": "STRING", "description": "YYYY-MM-DD RSVP/ticket deadline if mentioned."},
        "ticket_url": {"type": "STRING", "description": "Ticket/RSVP http(s) URL if present."},
        "info_url": {"type": "STRING", "description": "Event or website http(s) URL if present."},
        "cost_note": {"type": "STRING", "description": "For events: Free, $25, Members free, etc."},
        "recommended_by": {"type": "STRING", "description": "Person, friend, publication, or source mentioned."},
        "description": {
            "type": "STRING",
            "description": "Crisp 1-2 sentence concrete description of what this place or event is known for (cuisine/style, vibe, standout offerings or exhibition theme). Write this even when only a name or Maps link is provided; keep it factual and concise.",
        },
        "notes": {
            "type": "STRING",
            "description": "User-supplied personal notes, dish tips, or reminders mentioned in the input; empty string if none were provided.",
        },
    },
    "required": ["entity_type", "name", "category", "tags", "city", "area", "neighborhood", "description", "notes"],
}

PLACE_DISCOVER_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "round_title": {
            "type": "STRING",
            "description": "Short 2-6 word vivid title for this discovery batch (e.g. 'Brooklyn Jamaican Counter Spots').",
        },
        "places": {
            "type": "ARRAY",
            "description": "8 real, currently operating, distinct places matching the request and NOT in the exclusion list.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "name": {"type": "STRING"},
                    "category": {"type": "STRING"},
                    "tags": {"type": "ARRAY", "items": {"type": "STRING"}},
                    "city": {"type": "STRING"},
                    "area": {"type": "STRING"},
                    "neighborhood": {"type": "STRING"},
                    "address": {"type": "STRING"},
                    "price_level": {"type": "STRING"},
                    "description": {"type": "STRING", "description": "Crisp 1-2 sentence concrete description."},
                    "why_it_fits": {"type": "STRING", "description": "1-2 specific sentences connecting to user's taste or query."},
                    "vibe_tags": {"type": "ARRAY", "items": {"type": "STRING"}},
                },
                "required": [
                    "name",
                    "category",
                    "tags",
                    "city",
                    "area",
                    "neighborhood",
                    "description",
                    "why_it_fits",
                    "vibe_tags",
                ],
            },
        },
        "refinement_chips": {
            "type": "ARRAY",
            "items": {"type": "STRING"},
            "description": "4-5 crisp follow-up refinement chips (e.g. 'More casual', 'Late night', 'Sit-down', 'Hidden gems').",
        },
    },
    "required": ["round_title", "places", "refinement_chips"],
}


def build_capture_extract_prompt(
    home_city: str = "",
    home_area: str = "",
    today_iso: str = "",
    entity_hint: str = "auto",
) -> str:
    eff_today = today_iso or today_iso_utc()
    home_hint = ""
    if home_city:
        loc = f"{home_area}, {home_city}" if home_area else home_city
        home_hint = f"- User's default Home Metro (use when city is implied/omitted): {loc}\n"
    kind_hint = ""
    if entity_hint in {"place", "event"}:
        kind_hint = f"- User explicitly selected entity_type='{entity_hint}' — treat this item as a `{entity_hint}`.\n"
    return (
        "You extract structured Place or Event details for Radar, a personal places & events app.\n"
        f"- Today's date is {eff_today}. Resolve relative dates like 'this Friday' or 'next month' against {eff_today}.\n"
        f"{home_hint}"
        f"{kind_hint}"
        f"- Valid Place categories: {', '.join(PLACE_CATEGORIES)}.\n"
        f"- Valid Event categories: {', '.join(EVENT_CATEGORIES)}.\n"
        "- Decide accurately whether the input describes a permanent `place` (restaurant, cafe, bar, museum, park, shop, venue) "
        "or a time-bound `event` (concert, exhibit run, screening, pop-up, festival, talk).\n"
        "- For metros with boroughs/districts (e.g. NYC), split `city` ('New York'), `area` ('Brooklyn'), and `neighborhood` ('Crown Heights').\n"
        "- Capture `recommended_by` if the input mentions a friend, newsletter, or publication.\n"
        "- Always write a concise, factual 1-2 sentence `description` summarizing what the place or event is known for "
        "(cuisine/style, atmosphere, standout offerings, or exhibit/show focus) using your knowledge plus any details in the input or image.\n"
        "- Put only user-provided tips or personal reminders in `notes` (leave `notes` empty if the input is just a name or link).\n"
        "- Never invent URLs or dates not supported by the input."
    )


def postprocess_capture_extract(
    raw: dict[str, Any],
    *,
    settings: Settings,
    home_city: str = "",
    entity_hint: str = "auto",
) -> dict[str, Any]:
    hint_clean = str(entity_hint or "auto").strip().lower()
    if hint_clean in {"place", "event"}:
        entity_type = hint_clean
    else:
        entity_type = "event" if str(raw.get("entity_type") or "").strip().lower() == "event" else "place"
    name = str(raw.get("name") or "").strip()[:200]
    city = str(raw.get("city") or home_city or "").strip()[:80]
    area = str(raw.get("area") or "").strip()[:80]
    neighborhood = str(raw.get("neighborhood") or "").strip()[:80]
    address = str(raw.get("address") or "").strip()[:260]
    tags = clean_tags(raw.get("tags"))
    warnings: list[str] = []

    fields: dict[str, Any] = {
        "entity_type": entity_type,
        "name": name,
        "category": clean_category(
            raw.get("category"),
            EVENT_CATEGORIES if entity_type == "event" else PLACE_CATEGORIES,
            "Exhibit & Art" if entity_type == "event" else "Restaurant",
        ),
        "tags": ", ".join(tags),
        "tags_list": tags,
        "venue_name": str(raw.get("venue_name") or "").strip()[:180],
        "city": city,
        "area": area,
        "neighborhood": neighborhood,
        "address": address,
        "price_level": clean_price_level(raw.get("price_level")),
        "start_date": clean_iso_date(raw.get("start_date")),
        "end_date": clean_iso_date(raw.get("end_date")),
        "start_time": clean_hhmm_time(raw.get("start_time")),
        "end_time": clean_hhmm_time(raw.get("end_time")),
        "recurrence_note": str(raw.get("recurrence_note") or "").strip()[:140],
        "ticket_deadline": clean_iso_date(raw.get("ticket_deadline")),
        "ticket_url": sanitize_http_url(raw.get("ticket_url")),
        "info_url": sanitize_http_url(raw.get("info_url")),
        "cost_note": str(raw.get("cost_note") or "").strip()[:80],
        "recommended_by": str(raw.get("recommended_by") or "").strip()[:120],
        "description": str(raw.get("description") or "").strip()[:1000],
        "notes": str(raw.get("notes") or "").strip()[:2000],
        "lat": None,
        "lng": None,
        "google_place_id": "",
        "google_maps_url": "",
        "website_url": "",
        "business_status": "unknown",
    }

    # Resolve canonical address / neighborhood / coordinates via Google Places (or OSM fallback)
    lookup_name = name if entity_type == "place" else fields["venue_name"]
    if lookup_name:
        verified = verify_place_candidate(
            {
                "name": lookup_name,
                "city": city,
                "area": area,
                "neighborhood": neighborhood,
                "address": address,
            },
            api_key=settings.google_places_api_key,
        )
        if verified.get("verified"):
            if entity_type == "place":
                if verified.get("google_place_id"):
                    fields["google_place_id"] = verified["google_place_id"]
                if verified.get("google_maps_url"):
                    fields["google_maps_url"] = verified["google_maps_url"]
                if verified.get("website_url"):
                    fields["website_url"] = verified["website_url"]
                if verified.get("price_level") and not fields["price_level"]:
                    fields["price_level"] = verified["price_level"]
                if verified.get("business_status"):
                    fields["business_status"] = verified["business_status"]
            if verified.get("address"):
                fields["address"] = verified["address"]
            if verified.get("city"):
                fields["city"] = verified["city"]
            if verified.get("area"):
                fields["area"] = verified["area"]
            if verified.get("neighborhood"):
                fields["neighborhood"] = verified["neighborhood"]
            if verified.get("lat") is not None:
                fields["lat"] = verified["lat"]
            if verified.get("lng") is not None:
                fields["lng"] = verified["lng"]
        if verified.get("verification_warning"):
            warnings.append(str(verified["verification_warning"]))

    return {"fields": fields, "warnings": warnings}


def _matches_raw_location(item: dict[str, Any], raw_loc: str) -> bool:
    """Return True if a saved place/event matches a freeform Discover location string."""
    loc_norm = normalize_key(raw_loc)
    if not loc_norm:
        return True
    city_norm = normalize_key(str(item.get("city") or ""))
    area_norm = normalize_key(str(item.get("area") or ""))
    nb_norm = normalize_key(str(item.get("neighborhood") or ""))
    addr_norm = normalize_key(str(item.get("address") or ""))
    item_loc_hay = " ".join(part for part in (nb_norm, area_norm, city_norm, addr_norm) if part)
    if not item_loc_hay:
        return False
    if loc_norm in item_loc_hay:
        return True
    segments = [normalize_key(seg) for seg in raw_loc.split(",") if normalize_key(seg)]
    if not segments:
        return True
    if segments[0] not in item_loc_hay:
        return False
    if len(segments) >= 2 and len(segments[1]) > 2:
        if segments[1] not in item_loc_hay and segments[0] != city_norm:
            return False
    return True


def discover_places(
    *,
    settings: Settings,
    db: RadarDB,
    user_email: str,
    query: str = "",
    location: str = "",
    city: str = "",
    area: str = "",
    neighborhood: str = "",
    category: str = "",
    surprise: bool = False,
    include_saved: bool = False,
    exclude_names: list[str] | None = None,
    session: Any = None,
) -> dict[str, Any]:
    """Taste-grounded place discovery with Google Places verification & deterministic deduplication."""
    taste = db.build_taste_summary(user_email)
    prefs = taste["preferences"]
    raw_loc = (location or "").strip()
    eff_city = (city or ("" if raw_loc else prefs.get("home_city") or "")).strip()
    eff_area = (
        area
        or (
            ""
            if (city and city.lower() != (prefs.get("home_city") or "").lower()) or raw_loc
            else prefs.get("home_area") or ""
        )
    ).strip()
    eff_nb = (neighborhood or "").strip()
    eff_cat = (category or "").strip()
    eff_query = (query or "").strip()

    all_saved = db.list_places(user_email)
    excluded_gpids = {p["google_place_id"] for p in all_saved if p["google_place_id"] and (not include_saved or p["status"] != "want")}
    excluded_keys = {
        normalize_key(p["name"])
        for p in all_saved
        if (not include_saved or p["status"] != "want")
    }
    for ex in exclude_names or []:
        k = normalize_key(ex)
        if k:
            excluded_keys.add(k)

    saved_want_matches: list[dict[str, Any]] = []
    if include_saved:
        for p in all_saved:
            if p["status"] != "want":
                continue
            if eff_city and normalize_key(p["city"]) != normalize_key(eff_city):
                continue
            if eff_area and normalize_key(p["area"]) != normalize_key(eff_area):
                continue
            if eff_nb and normalize_key(p["neighborhood"]) != normalize_key(eff_nb):
                continue
            if raw_loc and not _matches_raw_location(p, raw_loc):
                continue
            if eff_cat and p["category"].lower() != eff_cat.lower():
                continue
            if eff_query:
                hay = f"{p['name']} {p['category']} {' '.join(p['tags'])} {p['neighborhood']} {p['area']} {p['notes']}".casefold()
                q_words = [w for w in normalize_key(eff_query).split() if len(w) > 2]
                if q_words and not any(w in hay for w in q_words):
                    continue
            saved_want_matches.append({**p, "from_saved": True, "verified": True, "why_it_fits": "Already on your Want-to-Go list."})

    custom_prompt = load_custom_prompt(settings.data_dir)
    system_prompt = (
        "You are an opinionated, hyper-local scout recommending real places for Radar.\n"
        "- Every recommendation MUST be a real, currently operating place — NEVER invent names or addresses.\n"
        "- Use the user's Great-rated places and taste_notes as a compass (and respect Meh/Bad/Passed anti-anchors), "
        "mixing bullseye hits with 1-2 surprising or neighborhood deep-cut gems.\n"
        f"- Valid categories: {', '.join(PLACE_CATEGORIES)}.\n"
        "- Split city, optional area/borough (e.g. Brooklyn), and neighborhood accurately.\n"
        "- Never recommend anything in the excluded_places list.\n"
        "- Keep `description` and `why_it_fits` crisp, concrete, and free of generic clichés."
    )
    if custom_prompt:
        system_prompt += f"\n\nCustom user instructions:\n{custom_prompt}"

    loc_label = raw_loc or ", ".join(p for p in (eff_nb, eff_area, eff_city) if p) or "the user's home metro"
    user_payload = {
        "request": {
            "query": eff_query or ("Surprise me with standout spots I haven't tried yet" if surprise else f"Great {eff_cat or 'places'} to check out"),
            "location": loc_label,
            "city": eff_city,
            "area": eff_area,
            "neighborhood": eff_nb,
            "category": eff_cat,
            "surprise_me": surprise,
        },
        "taste_profile": {
            "taste_notes": prefs.get("taste_notes", ""),
            "favorite_tags": taste.get("favorite_tags", []),
            "great_anchors": [
                {"name": p["name"], "category": p["category"], "tags": p["tags"], "neighborhood": p["neighborhood"]}
                for p in taste.get("great_places", [])[:12]
            ],
            "anti_anchors": [
                {"name": p["name"], "rating": p["rating"], "status": p["status"]}
                for p in taste.get("anti_places", [])[:12]
            ],
        },
        "excluded_places": sorted(
            {p["name"] for p in all_saved if (not include_saved or p["status"] != "want")}
            | set(exclude_names or [])
        )[:120],
    }

    parsed, usage = extract_structured_json_with_usage(
        api_key=settings.gemini_api_key,
        system_prompt=system_prompt,
        response_schema=PLACE_DISCOVER_SCHEMA,
        text=json.dumps(user_payload, ensure_ascii=False),
        model=settings.fast_model,
        temperature=0.7 if surprise else 0.45,
        thinking_level="LOW",
        session=session,
    )
    if usage:
        db.record_usage(
            user_email,
            workflow="discover_places",
            model=settings.fast_model,
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            cached_tokens=usage.get("cached_tokens", 0),
        )

    raw_places_val = parsed.get("places")
    raw_candidates: list[Any] = raw_places_val if isinstance(raw_places_val, list) else []
    cleaned_candidates: list[dict[str, Any]] = []
    for cand in raw_candidates[:10]:
        if not isinstance(cand, dict):
            continue
        name = str(cand.get("name") or "").strip()
        if not name or normalize_key(name) in excluded_keys:
            continue
        cleaned_candidates.append(
            {
                "name": name,
                "category": clean_category(cand.get("category"), PLACE_CATEGORIES, eff_cat or "Restaurant"),
                "tags": clean_tags(cand.get("tags")),
                "vibe_tags": clean_tags(cand.get("vibe_tags"), max_items=4),
                "city": str(cand.get("city") or eff_city).strip(),
                "area": str(cand.get("area") or eff_area).strip(),
                "neighborhood": str(cand.get("neighborhood") or eff_nb).strip(),
                "address": str(cand.get("address") or "").strip(),
                "price_level": clean_price_level(cand.get("price_level")),
                "description": str(cand.get("description") or "").strip(),
                "why_it_fits": str(cand.get("why_it_fits") or "").strip(),
            }
        )

    verified_candidates = verify_place_candidates_parallel(
        cleaned_candidates,
        api_key=settings.google_places_api_key,
    )

    final_places: list[dict[str, Any]] = []
    seen_batch: set[str] = set()
    for item in verified_candidates:
        if item.get("business_status") == "permanently_closed":
            continue
        gpid = str(item.get("google_place_id") or "").strip()
        nkey = normalize_key(item.get("name", ""))
        if (gpid and gpid in excluded_gpids) or (nkey in excluded_keys) or (nkey in seen_batch):
            continue
        seen_batch.add(nkey)
        item["from_saved"] = False
        final_places.append(item)
        if len(final_places) >= 6:
            break

    # Prepend up to 2 saved matches if resurface toggle was enabled
    combined = [*saved_want_matches[:2], *final_places[:6]]
    chips = [str(c).strip()[:44] for c in (parsed.get("refinement_chips") or []) if str(c).strip()][:5]
    round_title = str(parsed.get("round_title") or eff_query or f"Places in {loc_label}").strip()[:120]

    history_city = eff_city or (raw_loc if not eff_area and not eff_nb else "")
    saved_run = db.save_discover_run(
        user_email,
        kind="place",
        title=round_title,
        query=eff_query,
        city=history_city,
        area=eff_area,
        neighborhood=eff_nb,
        category=eff_cat,
        items=combined,
        refinement_chips=chips,
    )
    return {
        "ok": True,
        "kind": "place",
        "run_id": saved_run["id"],
        "title": round_title,
        "items": combined,
        "refinement_chips": chips,
        "google_places_used": settings.google_places_configured,
    }


def _call_gemini_search_grounded_json(
    *,
    api_key: str,
    system_prompt: str,
    user_prompt: str,
    model: str,
    timeout: float = 45.0,
    session: Any = None,
) -> tuple[dict[str, Any], list[dict[str, str]], dict[str, int]]:
    """Call Gemini REST generateContent with Google Search grounding (`tools: [{google_search: {}}]`)."""
    clean_key = (api_key or "").strip()
    if not clean_key:
        raise ExtractionError("GEMINI_API_KEY is not configured on the server.", status_code=503)

    payload: dict[str, Any] = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "tools": [{"google_search": {}}],
        "generationConfig": {"temperature": 0.35},
    }
    url = f"{GEMINI_API_BASE}/{model}:generateContent"
    poster = session.post if session is not None else requests.post
    try:
        resp = poster(
            url,
            headers={"x-goog-api-key": clean_key, "Content-Type": "application/json"},
            json=payload,
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise ExtractionError("Could not reach Gemini API for live event search.", status_code=503) from exc

    if not resp.ok:
        raise ExtractionError(f"Gemini live search failed (HTTP {resp.status_code}).", status_code=502)

    body = resp.json()
    candidates = body.get("candidates") or []
    cand = candidates[0] if candidates and isinstance(candidates[0], dict) else {}
    parts = ((cand.get("content") or {}).get("parts") or []) if isinstance(cand, dict) else []
    raw_text = ""
    for part in parts:
        if isinstance(part, dict) and not part.get("thought") and isinstance(part.get("text"), str):
            raw_text += part["text"]

    # Extract grounding metadata URLs and resolve ephemeral vertex redirect links to real canonical URLs
    raw_sources: list[dict[str, str]] = []
    gmeta = cand.get("groundingMetadata") if isinstance(cand, dict) else None
    if isinstance(gmeta, dict):
        seen_urls: set[str] = set()
        for chunk in gmeta.get("groundingChunks") or []:
            web = chunk.get("web") if isinstance(chunk, dict) else None
            if not isinstance(web, dict):
                continue
            u = sanitize_http_url(web.get("uri"))
            t = str(web.get("title") or "").strip()[:120]
            if u and u not in seen_urls:
                seen_urls.add(u)
                raw_sources.append({"title": t or u, "url": u})

    resolved_map = _resolve_grounding_urls_parallel([s["url"] for s in raw_sources[:12]], session=session)
    sources: list[dict[str, str]] = []
    seen_resolved: set[str] = set()
    for s in raw_sources[:12]:
        final_u = resolved_map.get(s["url"], "")
        if final_u and final_u not in seen_resolved:
            seen_resolved.add(final_u)
            sources.append({"title": s["title"] or final_u, "url": final_u})

    # Parse JSON object from grounded reply
    parsed: dict[str, Any] = {}
    match = _JSON_FENCE_RE.search(raw_text)
    candidate_json = match.group(1) if match else raw_text.strip()
    if not match:
        first_brace = candidate_json.find("{")
        last_brace = candidate_json.rfind("}")
        if first_brace != -1 and last_brace > first_brace:
            candidate_json = candidate_json[first_brace : last_brace + 1]
    try:
        obj = json.loads(candidate_json)
        if isinstance(obj, dict):
            parsed = obj
    except ValueError as exc:
        raise ExtractionError("Could not parse structured JSON from live event search.", status_code=502) from exc

    meta = body.get("usageMetadata") if isinstance(body.get("usageMetadata"), dict) else {}
    usage = {
        "input_tokens": int(meta.get("promptTokenCount") or 0),
        "output_tokens": int(meta.get("candidatesTokenCount") or 0),
        "cached_tokens": int(meta.get("cachedContentTokenCount") or 0),
    }
    return parsed, sources[:10], usage


def discover_events(
    *,
    settings: Settings,
    db: RadarDB,
    user_email: str,
    query: str = "",
    location: str = "",
    city: str = "",
    area: str = "",
    neighborhood: str = "",
    category: str = "",
    window: str = "active",
    month: str = "",
    surprise: bool = False,
    exclude_names: list[str] | None = None,
    today_iso: str = "",
    session: Any = None,
) -> dict[str, Any]:
    """Google-Search-grounded public event discovery paired with matching saved events."""
    taste = db.build_taste_summary(user_email)
    prefs = taste["preferences"]
    eff_today = today_iso or today_iso_utc()
    raw_loc = (location or "").strip()
    eff_city = (city or ("" if raw_loc else prefs.get("home_city") or "")).strip()
    eff_area = (
        area
        or (
            ""
            if (city and city.lower() != (prefs.get("home_city") or "").lower()) or raw_loc
            else prefs.get("home_area") or ""
        )
    ).strip()
    eff_nb = (neighborhood or "").strip()
    eff_cat = (category or "").strip()
    eff_query = (query or "").strip()

    saved_matches = db.list_events(
        user_email,
        window=window if window in {"active", "this_week", "this_month", "next_month", "closing_soon"} else "active",
        month=month,
        city=eff_city if city else "",
        area=area.strip(),
        neighborhood=eff_nb,
        category=eff_cat,
        q=eff_query,
        today_iso=eff_today,
    )
    if raw_loc:
        saved_matches = [ev for ev in saved_matches if _matches_raw_location(ev, raw_loc)]

    loc_label = raw_loc or ", ".join(p for p in (eff_nb, eff_area, eff_city) if p) or "the user's city"
    timeframe = month or (window.replace("_", " ") if window and window != "active" else "the next 30-45 days")
    system_prompt = (
        "You are a local culture & events scout with live Google Search access.\n"
        f"- Today's date is {eff_today}. Only include REAL upcoming or currently running events verified via web search.\n"
        "- Never fabricate dates, venues, or URLs. For `info_url` and `ticket_url`, ONLY output direct canonical public URLs "
        "(venue site, museum page, Eventbrite, Dice, etc.) — NEVER output `vertexaisearch.cloud.google.com` or `grounding-api-redirect` URLs; leave empty if unsure.\n"
        "- Never recommend anything in the `excluded_titles` list.\n"
        f"- Valid categories: {', '.join(EVENT_CATEGORIES)}.\n"
        "- Return ONLY a valid JSON object (fenced with ```json) with keys:\n"
        "  `round_title` (string), `events` (array of up to 6 objects with keys: `title`, `category`, `tags`, `venue_name`, "
        "`city`, `area`, `neighborhood`, `start_date` YYYY-MM-DD, `end_date` YYYY-MM-DD or '', `start_time` HH:MM or '', "
        "`cost_note`, `info_url`, `ticket_url`, `description`, `why_it_fits`), and `refinement_chips` (array of 4 short strings)."
    )
    excluded_titles = sorted(
        {e["title"] for e in saved_matches[:25]} | {str(n).strip() for n in (exclude_names or []) if str(n).strip()}
    )[:60]
    user_prompt = json.dumps(
        {
            "today": eff_today,
            "location": loc_label,
            "timeframe": timeframe,
            "category": eff_cat,
            "surprise_me": surprise,
            "query": eff_query
            or (
                f"Surprise me with standout under-the-radar upcoming events, exhibits, concerts, or pop-ups in {loc_label}"
                if surprise
                else f"Standout upcoming events, exhibits, concerts, and pop-ups in {loc_label}"
            ),
            "taste_notes": prefs.get("taste_notes", ""),
            "great_events": [e["title"] for e in taste.get("great_events", [])[:8]],
            "excluded_titles": excluded_titles,
        },
        ensure_ascii=False,
    )

    parsed, sources, usage = _call_gemini_search_grounded_json(
        api_key=settings.gemini_api_key,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        model=settings.fast_model,
        session=session,
    )
    if usage:
        db.record_usage(
            user_email,
            workflow="discover_events_web",
            model=settings.fast_model,
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            cached_tokens=usage.get("cached_tokens", 0),
        )

    saved_keys = {normalize_key(e["title"]) for e in db.list_events(user_email, window="all", today_iso=eff_today)}
    for ex in exclude_names or []:
        ek = normalize_key(ex)
        if ek:
            saved_keys.add(ek)
    raw_events_val = parsed.get("events")
    raw_events: list[Any] = raw_events_val if isinstance(raw_events_val, list) else []
    ev_urls_to_resolve = [
        sanitize_http_url(ev.get(k))
        for ev in raw_events[:8]
        if isinstance(ev, dict)
        for k in ("info_url", "ticket_url")
    ]
    ev_resolved_map = _resolve_grounding_urls_parallel([u for u in ev_urls_to_resolve if u], session=session)

    live_events: list[dict[str, Any]] = []
    for ev in raw_events[:8]:
        if not isinstance(ev, dict):
            continue
        title = str(ev.get("title") or "").strip()[:200]
        if not title or normalize_key(title) in saved_keys:
            continue
        venue_name = str(ev.get("venue_name") or "").strip()[:180]
        raw_info = sanitize_http_url(ev.get("info_url"))
        raw_ticket = sanitize_http_url(ev.get("ticket_url"))
        info_url = ev_resolved_map.get(raw_info, "") if raw_info else ""
        ticket_url = ev_resolved_map.get(raw_ticket, "") if raw_ticket else ""
        if not info_url and not ticket_url:
            info_url = _match_source_url_for_event(title, venue_name, sources)
        live_events.append(
            {
                "title": title,
                "category": clean_category(ev.get("category"), EVENT_CATEGORIES, eff_cat or "Exhibit & Art"),
                "tags": clean_tags(ev.get("tags")),
                "venue_name": venue_name,
                "city": str(ev.get("city") or eff_city).strip()[:80],
                "area": str(ev.get("area") or eff_area).strip()[:80],
                "neighborhood": str(ev.get("neighborhood") or eff_nb).strip()[:80],
                "start_date": clean_iso_date(ev.get("start_date")),
                "end_date": clean_iso_date(ev.get("end_date")),
                "start_time": clean_hhmm_time(ev.get("start_time")),
                "cost_note": str(ev.get("cost_note") or "").strip()[:80],
                "info_url": info_url,
                "ticket_url": ticket_url,
                "description": str(ev.get("description") or "").strip(),
                "why_it_fits": str(ev.get("why_it_fits") or "").strip(),
                "verified_web": bool(info_url or ticket_url or sources),
            }
        )
        if len(live_events) >= 6:
            break

    round_title = str(parsed.get("round_title") or eff_query or f"Events in {loc_label}").strip()[:120]
    chips = [str(c).strip()[:44] for c in (parsed.get("refinement_chips") or []) if str(c).strip()][:5]
    history_city = eff_city or (raw_loc if not eff_area and not eff_nb else "")
    saved_run = db.save_discover_run(
        user_email,
        kind="event",
        title=round_title,
        query=eff_query,
        city=history_city,
        area=eff_area,
        neighborhood=eff_nb,
        category=eff_cat,
        items=live_events,
        refinement_chips=chips,
    )
    return {
        "ok": True,
        "kind": "event",
        "live_web": True,
        "run_id": saved_run["id"],
        "title": round_title,
        "saved_matches": saved_matches,
        "items": live_events,
        "refinement_chips": chips,
        "sources": sources,
    }
