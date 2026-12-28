"""On-demand Book & YouTube recommendations with Open Library & YouTube Data API v3 verification."""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import quote_plus

import requests

from app.config import Settings
from app.learn_ai import ADULT_VOICE, call_gemini_json

logger = logging.getLogger("learn.recommendations")

OPEN_LIBRARY_SEARCH = "https://openlibrary.org/search.json"
YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"
ISO_DURATION_RE = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$")

BOOKS_AND_QUERIES_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "books": {
            "type": "ARRAY",
            "description": "3 to 4 real, well-regarded books for a college-educated adult (e.g., an accessible gateway read, a classic/definitive work, and a surprising adjacent book). Never invent books.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "title": {"type": "STRING"},
                    "author": {"type": "STRING"},
                    "angle": {"type": "STRING", "description": "Short 2-3 word label (e.g. 'Accessible gateway', 'Definitive classic', 'Deep dive', 'Adjacent angle')."},
                    "why": {"type": "STRING", "description": "1-2 concise sentences explaining specifically why this book fits what was explored."},
                },
                "required": ["title", "author", "angle", "why"],
            },
        },
        "youtube_queries": {
            "type": "ARRAY",
            "description": "3 specific YouTube search queries aimed at substantive lectures, museum talks, documentaries, or great explainers (not clickbait).",
            "items": {"type": "STRING"},
        },
        "youtube_fallback_picks": {
            "type": "ARRAY",
            "description": "3 curated talk/channel/documentary search recommendations used if YouTube Data API is unavailable — NEVER output raw watch?v= IDs, only search queries and real reputable channels/lecturers.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "title": {"type": "STRING", "description": "Descriptive talk/series/documentary topic to watch."},
                    "channel_hint": {"type": "STRING", "description": "Reputable channel, museum, university, or lecturer name (e.g., Smarthistory, YaleCourses, 3Blue1Brown, The Royal Institution)."},
                    "search_query": {"type": "STRING", "description": "Clean YouTube search query to find this video immediately."},
                    "why": {"type": "STRING", "description": "1-2 sentences on why it is worth watching."},
                },
                "required": ["title", "channel_hint", "search_query", "why"],
            },
        },
    },
    "required": ["books", "youtube_queries", "youtube_fallback_picks"],
}

YOUTUBE_PICK_SCHEMA: dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "picks": {
            "type": "ARRAY",
            "description": "Select the 3-4 highest-substance, non-clickbait videos from the candidate list.",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "video_id": {"type": "STRING"},
                    "why": {"type": "STRING", "description": "1 crisp sentence explaining why this specific video is worth watching for this topic."},
                },
                "required": ["video_id", "why"],
            },
        }
    },
    "required": ["picks"],
}


def _format_duration_sec(sec: int) -> str:
    if sec <= 0:
        return ""
    hrs, rem = divmod(sec, 3600)
    mins, s = divmod(rem, 60)
    if hrs:
        return f"{hrs}:{mins:02d}:{s:02d}"
    return f"{mins}:{s:02d}"


def _parse_iso_duration(raw: str | None) -> int:
    m = ISO_DURATION_RE.match((raw or "").strip().upper())
    if not m:
        return 0
    return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60 + int(m.group(3) or 0)


def _google_book_search_url(title: str, author: str = "") -> str:
    q = " ".join(part for part in (title.strip(), author.strip(), "book") if part)
    return f"https://www.google.com/search?q={quote_plus(q)}"


def verify_book_open_library(title: str, author: str, *, timeout: int = 8) -> dict[str, Any]:
    """Verify book metadata (cover & year) via Open Library while linking to a Google search query."""
    search_url = _google_book_search_url(title, author)
    try:
        resp = requests.get(
            OPEN_LIBRARY_SEARCH,
            params={"title": title, "author": author, "limit": 3, "fields": "key,title,author_name,first_publish_year,cover_i"},
            headers={"User-Agent": "PersonalToolboxLearn/0.1"},
            timeout=timeout,
        )
        if resp.status_code != 200:
            return {"verified": False, "url": search_url, "thumbnail_url": "", "year": ""}
        docs = (resp.json() or {}).get("docs") or []
        if not docs:
            return {"verified": False, "url": search_url, "thumbnail_url": "", "year": ""}
        best = docs[0]
        cover_i = best.get("cover_i")
        year = str(best.get("first_publish_year") or "")
        matched_title = str(best.get("title") or title)
        matched_author = ", ".join(best.get("author_name") or [])[:120] or author
        return {
            "verified": True,
            "url": _google_book_search_url(matched_title, matched_author),
            "thumbnail_url": f"https://covers.openlibrary.org/b/id/{cover_i}-M.jpg" if cover_i else "",
            "year": year,
            "matched_title": matched_title,
            "matched_author": matched_author,
        }
    except (requests.RequestException, ValueError) as exc:
        logger.debug("Open Library lookup failed for %r: %s", title, exc)
        return {"verified": False, "url": search_url, "thumbnail_url": "", "year": ""}


def _search_youtube_candidates(
    api_key: str,
    queries: list[str],
    *,
    timeout: int = 10,
) -> list[dict[str, Any]]:
    """Query YouTube Data API v3 for real video candidates with duration & thumbnails."""
    seen_ids: list[str] = []
    seen_set: set[str] = set()
    for q in queries[:3]:
        clean = q.strip()
        if not clean:
            continue
        try:
            resp = requests.get(
                f"{YOUTUBE_API_BASE}/search",
                params={
                    "part": "snippet",
                    "type": "video",
                    "q": clean,
                    "maxResults": 4,
                    "relevanceLanguage": "en",
                    "safeSearch": "moderate",
                    "key": api_key,
                },
                timeout=timeout,
            )
            if resp.status_code != 200:
                continue
            for item in (resp.json() or {}).get("items") or []:
                vid = str(((item.get("id") or {}).get("videoId")) or "").strip()
                if vid and vid not in seen_set:
                    seen_set.add(vid)
                    seen_ids.append(vid)
        except (requests.RequestException, ValueError):
            continue

    if not seen_ids:
        return []

    try:
        v_resp = requests.get(
            f"{YOUTUBE_API_BASE}/videos",
            params={
                "part": "snippet,contentDetails,statistics",
                "id": ",".join(seen_ids[:12]),
                "key": api_key,
            },
            timeout=timeout,
        )
        if v_resp.status_code != 200:
            return []
        out: list[dict[str, Any]] = []
        for item in (v_resp.json() or {}).get("items") or []:
            vid = str(item.get("id") or "").strip()
            snip = item.get("snippet") or {}
            cd = item.get("contentDetails") or {}
            stats = item.get("statistics") or {}
            dur_sec = _parse_iso_duration(cd.get("duration"))
            # Skip ultra-short clips (< 90s)
            if dur_sec and dur_sec < 90:
                continue
            thumbs = snip.get("thumbnails") or {}
            thumb_url = (
                (thumbs.get("medium") or {}).get("url")
                or (thumbs.get("high") or {}).get("url")
                or (thumbs.get("default") or {}).get("url")
                or ""
            )
            out.append(
                {
                    "video_id": vid,
                    "title": str(snip.get("title") or "").strip()[:180],
                    "channel": str(snip.get("channelTitle") or "").strip()[:120],
                    "duration": _format_duration_sec(dur_sec),
                    "duration_sec": dur_sec,
                    "view_count": int(stats.get("viewCount") or 0),
                    "thumbnail_url": str(thumb_url),
                    "url": f"https://www.youtube.com/watch?v={vid}",
                }
            )
        return out
    except (requests.RequestException, ValueError):
        return []


def generate_recommendations(
    settings: Settings,
    *,
    scope_label: str,
    context_summary: str,
    domain_key: str = "general",
    domain_name: str = "General",
    verify_external: bool = True,
) -> tuple[dict[str, Any], dict[str, int], str]:
    """Curate verified Books (Open Library) & YouTube videos (YouTube API v3 or clean search fallback)."""
    prompt = (
        f"Exploration scope: {scope_label} ({domain_name})\n"
        f"What the reader explored:\n{context_summary[:2500]}\n\n"
        "Recommend:\n"
        "1. 3-4 genuinely outstanding, real books for a college-educated adult (mix an accessible gateway read, "
        "a classic/definitive work, and an adjacent/surprising read).\n"
        "2. 3 high-signal YouTube search queries to find substantive lectures, museum breakdowns, or documentaries.\n"
        "3. 3 curated talk/channel search picks (NEVER invent watch?v= IDs)."
    )
    total_usage = {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0, "total_tokens": 0}
    parsed, u1, model_used = call_gemini_json(
        settings,
        model=settings.lesson_model,
        system_instruction=ADULT_VOICE,
        user_prompt=prompt,
        response_schema=BOOKS_AND_QUERIES_SCHEMA,
        thinking_level="MEDIUM",
        temperature=0.55,
        timeout=60,
    )
    for k in total_usage:
        total_usage[k] += int(u1.get(k, 0))

    books_out: list[dict[str, Any]] = []
    videos_out: list[dict[str, Any]] = []

    if parsed:
        for b in (parsed.get("books") or [])[:4]:
            if not isinstance(b, dict):
                continue
            title = str(b.get("title") or "").strip()
            author = str(b.get("author") or "").strip()
            if not title:
                continue
            ol = (
                verify_book_open_library(title, author)
                if verify_external
                else {
                    "verified": False,
                    "url": _google_book_search_url(title, author),
                    "thumbnail_url": "",
                    "year": "",
                }
            )
            final_title = ol.get("matched_title") or title
            final_author = ol.get("matched_author") or author
            books_out.append(
                {
                    "kind": "book",
                    "title": final_title,
                    "creator": final_author,
                    "angle": str(b.get("angle") or "Recommended read").strip()[:50],
                    "why": str(b.get("why") or "").strip()[:360],
                    "url": _google_book_search_url(final_title, final_author),
                    "thumbnail_url": ol.get("thumbnail_url") or "",
                    "year": ol.get("year") or "",
                    "verified": bool(ol.get("verified")),
                    "domain_key": domain_key,
                    "domain_name": domain_name,
                }
            )

        yt_queries = [str(q).strip() for q in (parsed.get("youtube_queries") or []) if str(q).strip()]
        yt_key = (settings.youtube_api_key or "").strip()
        if yt_key and yt_queries and verify_external:
            candidates = _search_youtube_candidates(yt_key, yt_queries)
            if candidates:
                cand_lines = [
                    f"- {c['video_id']} | {c['title']} ({c['channel']}, {c['duration'] or 'n/a'})"
                    for c in candidates
                ]
                pick_prompt = (
                    f"Scope: {scope_label}\nContext: {context_summary[:900]}\n\n"
                    "Real YouTube candidates:\n"
                    + "\n".join(cand_lines)
                    + "\n\nPick the 3-4 strongest, most substantive videos for a college-educated adult."
                )
                picked, u2, _ = call_gemini_json(
                    settings,
                    model=settings.fast_model,
                    system_instruction=ADULT_VOICE,
                    user_prompt=pick_prompt,
                    response_schema=YOUTUBE_PICK_SCHEMA,
                    thinking_level="MEDIUM",
                    temperature=0.3,
                    timeout=35,
                )
                for k in total_usage:
                    total_usage[k] += int(u2.get(k, 0))
                by_id = {c["video_id"]: c for c in candidates}
                if picked and isinstance(picked.get("picks"), list):
                    for item in picked["picks"][:4]:
                        vid = str((item or {}).get("video_id") or "").strip()
                        cand = by_id.get(vid)
                        if not cand:
                            continue
                        videos_out.append(
                            {
                                "kind": "video",
                                "video_id": vid,
                                "title": cand["title"],
                                "creator": cand["channel"],
                                "duration": cand["duration"],
                                "why": str(item.get("why") or "").strip()[:320],
                                "url": cand["url"],
                                "thumbnail_url": cand["thumbnail_url"],
                                "verified": True,
                                "domain_key": domain_key,
                                "domain_name": domain_name,
                            }
                        )
                if not videos_out:
                    for cand in candidates[:3]:
                        videos_out.append(
                            {
                                "kind": "video",
                                "video_id": cand["video_id"],
                                "title": cand["title"],
                                "creator": cand["channel"],
                                "duration": cand["duration"],
                                "why": f"Verified lecture/explainer from {cand['channel']}.",
                                "url": cand["url"],
                                "thumbnail_url": cand["thumbnail_url"],
                                "verified": True,
                                "domain_key": domain_key,
                                "domain_name": domain_name,
                            }
                        )

        if not videos_out:
            for v in (parsed.get("youtube_fallback_picks") or [])[:4]:
                if not isinstance(v, dict):
                    continue
                vtitle = str(v.get("title") or "").strip()
                sq = str(v.get("search_query") or vtitle).strip()
                if not vtitle:
                    continue
                videos_out.append(
                    {
                        "kind": "video",
                        "video_id": "",
                        "title": vtitle,
                        "creator": str(v.get("channel_hint") or "YouTube search").strip()[:120],
                        "duration": "",
                        "why": str(v.get("why") or "").strip()[:320],
                        "url": f"https://www.youtube.com/results?search_query={quote_plus(sq)}",
                        "thumbnail_url": "",
                        "verified": False,
                        "domain_key": domain_key,
                        "domain_name": domain_name,
                    }
                )

    if not books_out and not videos_out:
        q_enc = quote_plus(scope_label)
        books_out = [
            {
                "kind": "book",
                "title": f"Explore books on {scope_label}",
                "creator": "Google Search",
                "angle": "Book search",
                "why": "Browse top-rated books and reviews on this subject.",
                "url": _google_book_search_url(f"best books on {scope_label}"),
                "thumbnail_url": "",
                "year": "",
                "verified": False,
                "domain_key": domain_key,
                "domain_name": domain_name,
            }
        ]
        videos_out = [
            {
                "kind": "video",
                "video_id": "",
                "title": f"Lectures & explainers on {scope_label}",
                "creator": "YouTube search",
                "duration": "",
                "why": "Browse lectures, museum talks, and documentaries on YouTube.",
                "url": f"https://www.youtube.com/results?search_query={q_enc}+lecture+explainer",
                "thumbnail_url": "",
                "verified": False,
                "domain_key": domain_key,
                "domain_name": domain_name,
            }
        ]
        model_used = "fallback"

    return {"books": books_out, "videos": videos_out}, total_usage, model_used or "fallback"
