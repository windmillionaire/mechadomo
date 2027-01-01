"""External verification for Books (Open Library) and Movies (TMDB with zero-key fallback)."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import quote_plus

import requests

from app.config import Settings

logger = logging.getLogger("picks.verify")

OPEN_LIBRARY_SEARCH = "https://openlibrary.org/search.json"
TMDB_API_BASE = "https://api.themoviedb.org/3"
TMDB_POSTER_BASE = "https://image.tmdb.org/t/p/w342"
YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"
WIKIPEDIA_SEARCH = "https://en.wikipedia.org/w/api.php"
USER_AGENT = "PersonalToolboxPicks/0.1"


def google_search_url(medium: str, title: str, creator: str = "") -> str:
    suffix = "book" if medium == "book" else "film"
    q = " ".join(part for part in (title.strip(), creator.strip(), suffix) if part)
    return f"https://www.google.com/search?q={quote_plus(q)}"


def youtube_trailer_search_url(title: str, year: int | None = None) -> str:
    q = " ".join(part for part in (title.strip(), str(year or ""), "official trailer") if part)
    return f"https://www.youtube.com/results?search_query={quote_plus(q)}"


def is_synthetic_trailer_search_url(url: str | None) -> bool:
    """Return True if *url* is a synthetic YouTube search-results page rather than a direct video."""
    clean = str(url or "").strip().lower()
    if not clean:
        return False
    return "youtube.com/results" in clean and "search_query=" in clean


def persisted_trailer_url(url: str | None) -> str:
    """Return *url* only when it is a real trailer URL (never a synthetic YouTube search URL)."""
    clean = str(url or "").strip()
    if not clean or is_synthetic_trailer_search_url(clean):
        return ""
    return clean


def _lookup_youtube_trailer(
    title: str,
    year: int | None = None,
    *,
    youtube_key: str,
    timeout: int = 6,
) -> str:
    """Look up a direct YouTube watch URL via the YouTube Data API."""
    key = youtube_key.strip()
    if not key:
        return ""
    try:
        q_yt = f"{title} {year or ''} official trailer".strip()
        yt_resp = requests.get(
            f"{YOUTUBE_API_BASE}/search",
            params={
                "part": "snippet",
                "type": "video",
                "q": q_yt,
                "maxResults": 1,
                "key": key,
            },
            timeout=timeout,
        )
        if yt_resp.status_code == 200:
            items = (yt_resp.json() or {}).get("items") or []
            vid = str(((items[0].get("id") or {}).get("videoId")) or "") if items else ""
            if vid:
                return f"https://www.youtube.com/watch?v={vid}"
    except (requests.RequestException, ValueError):
        pass
    return ""


def _extract_openlibrary_description(raw: Any) -> str:
    if isinstance(raw, str):
        return " ".join(raw.split())[:600]
    if isinstance(raw, dict):
        val = raw.get("value")
        if isinstance(val, str):
            return " ".join(val.split())[:600]
    return ""


def verify_book_open_library(
    title: str,
    author: str = "",
    *,
    timeout: int = 8,
    include_overview: bool = False,
) -> dict[str, Any]:
    """Verify book metadata (cover, publish year, page count) via Open Library."""
    fallback_url = google_search_url("book", title, author)
    try:
        params: dict[str, Any] = {
            "title": title,
            "limit": 4,
            "fields": "key,title,author_name,first_publish_year,cover_i,number_of_pages_median",
        }
        if author.strip():
            params["author"] = author.strip()
        resp = requests.get(
            OPEN_LIBRARY_SEARCH,
            params=params,
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
        )
        if resp.status_code != 200:
            return {"verified": False, "lookup_url": fallback_url}
        docs = (resp.json() or {}).get("docs") or []
        if not docs and author.strip():
            # Retry title-only in case author formatting differed
            params.pop("author", None)
            resp2 = requests.get(
                OPEN_LIBRARY_SEARCH,
                params=params,
                headers={"User-Agent": USER_AGENT},
                timeout=timeout,
            )
            if resp2.status_code == 200:
                docs = (resp2.json() or {}).get("docs") or []
        if not docs:
            return {"verified": False, "lookup_url": fallback_url}

        # Prefer a doc that has a cover_i and author overlap
        best = docs[0]
        author_low = author.strip().casefold()
        for doc in docs:
            names = " ".join(doc.get("author_name") or []).casefold()
            if doc.get("cover_i") and (not author_low or any(tok in names for tok in author_low.split() if len(tok) > 2)):
                best = doc
                break

        cover_i = best.get("cover_i")
        matched_title = str(best.get("title") or title).strip()
        matched_author = ", ".join(best.get("author_name") or [])[:140] or author
        year = best.get("first_publish_year")
        pages = best.get("number_of_pages_median")
        overview = ""
        work_key = str(best.get("key") or "").strip()
        if include_overview and work_key.startswith("/works/"):
            try:
                work_resp = requests.get(
                    f"https://openlibrary.org{work_key}.json",
                    headers={"User-Agent": USER_AGENT},
                    timeout=min(timeout, 5),
                )
                if work_resp.status_code == 200:
                    overview = _extract_openlibrary_description((work_resp.json() or {}).get("description"))
            except (requests.RequestException, ValueError):
                pass
        return {
            "verified": True,
            "source": "openlibrary",
            "title": matched_title,
            "creator": matched_author,
            "release_year": int(year) if isinstance(year, int) else None,
            "cover_url": f"https://covers.openlibrary.org/b/id/{cover_i}-M.jpg" if cover_i else "",
            "runtime_or_pages": f"~{int(pages)} pp." if isinstance(pages, int) and pages > 0 else "",
            "overview": overview,
            "lookup_url": google_search_url("book", matched_title, matched_author),
        }
    except (requests.RequestException, ValueError) as exc:
        logger.debug("Open Library verification failed for %r: %s", title, exc)
        return {"verified": False, "lookup_url": fallback_url}


def _tmdb_request(
    tmdb_key: str,
    path: str,
    params: dict[str, Any] | None = None,
    *,
    timeout: int = 8,
) -> dict[str, Any] | None:
    key = tmdb_key.strip()
    if not key:
        return None
    req_params = dict(params or {})
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    # Support both TMDB v4 Read Access Token (JWT) and classic v3 API key
    if "." in key or len(key) > 45:
        headers["Authorization"] = f"Bearer {key}"
    else:
        req_params["api_key"] = key
    resp = requests.get(f"{TMDB_API_BASE}{path}", params=req_params, headers=headers, timeout=timeout)
    if resp.status_code != 200:
        return None
    data = resp.json()
    return data if isinstance(data, dict) else None


def verify_movie_tmdb(
    title: str,
    director: str = "",
    year: int | None = None,
    *,
    tmdb_key: str,
    timeout: int = 8,
) -> dict[str, Any]:
    """Verify movie metadata (poster, director, runtime, official YouTube trailer) via TMDB."""
    fallback_url = google_search_url("movie", title, director)
    try:
        search_params: dict[str, Any] = {"query": title, "include_adult": "false", "language": "en-US"}
        if year:
            search_params["year"] = str(year)
        search_data = _tmdb_request(tmdb_key, "/search/movie", search_params, timeout=timeout)
        results = (search_data or {}).get("results") or []
        if not results and year:
            search_params.pop("year", None)
            search_data = _tmdb_request(tmdb_key, "/search/movie", search_params, timeout=timeout)
            results = (search_data or {}).get("results") or []
        if not results:
            return {"verified": False, "lookup_url": fallback_url, "trailer_url": ""}

        # Pick best candidate (prefer matching release year if provided)
        chosen = results[0]
        if year:
            for cand in results[:5]:
                rdate = str(cand.get("release_date") or "")
                if rdate.startswith(str(year)):
                    chosen = cand
                    break

        movie_id = chosen.get("id")
        details = (
            _tmdb_request(
                tmdb_key,
                f"/movie/{movie_id}",
                {"append_to_response": "credits,videos", "language": "en-US"},
                timeout=timeout,
            )
            if movie_id
            else None
        )
        src = details or chosen
        matched_title = str(src.get("title") or title).strip()
        rdate = str(src.get("release_date") or "")
        matched_year = int(rdate[:4]) if len(rdate) >= 4 and rdate[:4].isdigit() else year
        poster_path = str(src.get("poster_path") or "").strip()
        cover_url = f"{TMDB_POSTER_BASE}{poster_path}" if poster_path else ""
        runtime = src.get("runtime")
        runtime_str = ""
        if isinstance(runtime, int) and runtime > 0:
            hrs, mins = divmod(runtime, 60)
            runtime_str = f"{hrs}h {mins:02d}m" if hrs else f"{mins}m"

        # Extract director from credits
        matched_director = director
        crew = ((src.get("credits") or {}).get("crew")) or []
        directors = [str(c.get("name") or "").strip() for c in crew if c.get("job") == "Director" and c.get("name")]
        if directors:
            matched_director = ", ".join(directors[:2])

        # Extract official YouTube trailer (empty string when none found; UI renders search fallback ephemerally)
        trailer_url = ""
        videos = ((src.get("videos") or {}).get("results")) or []
        yt_trailers = [
            v
            for v in videos
            if str(v.get("site") or "").casefold() == "youtube"
            and v.get("key")
            and str(v.get("type") or "").casefold() in {"trailer", "teaser"}
        ]
        yt_trailers.sort(
            key=lambda v: (
                str(v.get("type") or "").casefold() != "trailer",
                not bool(v.get("official")),
            )
        )
        if yt_trailers:
            trailer_url = f"https://www.youtube.com/watch?v={yt_trailers[0]['key']}"

        tmdb_genres = [str(g.get("name") or "").strip() for g in (src.get("genres") or []) if g.get("name")]
        return {
            "verified": True,
            "source": "tmdb",
            "title": matched_title,
            "creator": matched_director,
            "release_year": matched_year,
            "cover_url": cover_url,
            "trailer_url": trailer_url,
            "runtime_or_pages": runtime_str,
            "overview": str(src.get("overview") or "").strip()[:600],
            "tmdb_genres": tmdb_genres,
            "lookup_url": f"https://www.themoviedb.org/movie/{movie_id}" if movie_id else fallback_url,
        }
    except (requests.RequestException, ValueError) as exc:
        logger.debug("TMDB verification failed for %r: %s", title, exc)
        return {"verified": False, "lookup_url": fallback_url, "trailer_url": ""}


def verify_movie_fallback(
    title: str,
    director: str = "",
    year: int | None = None,
    *,
    youtube_key: str = "",
    timeout: int = 6,
) -> dict[str, Any]:
    """Zero-TMDB fallback: checks Wikipedia for film page/poster + optional YouTube trailer lookup."""
    lookup_url = google_search_url("movie", title, director)
    trailer_url = ""
    cover_url = ""
    overview = ""
    verified = False

    try:
        q = f"{title} {year or ''} film".strip()
        resp = requests.get(
            WIKIPEDIA_SEARCH,
            params={
                "action": "query",
                "generator": "search",
                "gsrsearch": q,
                "gsrlimit": 2,
                "prop": "pageimages|info|extracts",
                "inprop": "url",
                "pithumbsize": 340,
                "exintro": 1,
                "explaintext": 1,
                "exsentences": 3,
                "format": "json",
            },
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
        )
        if resp.status_code == 200:
            pages = ((resp.json() or {}).get("query") or {}).get("pages") or {}
            if pages:
                best = sorted(pages.values(), key=lambda p: p.get("index", 99))[0]
                if best.get("fullurl"):
                    lookup_url = str(best["fullurl"])
                    verified = True
                thumb = (best.get("thumbnail") or {}).get("source")
                if thumb:
                    cover_url = str(thumb)
                extract = str(best.get("extract") or "").strip()
                if extract:
                    overview = " ".join(extract.split())[:600]
    except (requests.RequestException, ValueError):
        pass

    if youtube_key.strip():
        trailer_url = _lookup_youtube_trailer(title, year, youtube_key=youtube_key, timeout=timeout)

    return {
        "verified": verified,
        "source": "wikipedia" if verified else "fallback",
        "cover_url": cover_url,
        "trailer_url": trailer_url,
        "overview": overview,
        "lookup_url": lookup_url,
    }


def verify_candidate(
    settings: Settings,
    medium: str,
    candidate: dict[str, Any],
    *,
    verify_external: bool = True,
    include_overview: bool = False,
) -> dict[str, Any]:
    title = str(candidate.get("title") or "").strip()
    creator = str(candidate.get("creator") or "").strip()
    year = candidate.get("release_year")
    try:
        year_int = int(year) if year else None
    except (TypeError, ValueError):
        year_int = None

    enriched = dict(candidate)
    enriched["lookup_url"] = google_search_url(medium, title, creator)
    if medium == "movie":
        enriched["trailer_url"] = persisted_trailer_url(enriched.get("trailer_url"))

    if not verify_external or not title:
        enriched.setdefault("verified", False)
        return enriched

    if medium == "book":
        info = verify_book_open_library(title, creator, include_overview=include_overview)
    elif settings.tmdb_api_key.strip():
        info = verify_movie_tmdb(title, creator, year_int, tmdb_key=settings.tmdb_api_key)
        if not info.get("verified"):
            info = verify_movie_fallback(
                title,
                creator,
                year_int,
                youtube_key=settings.youtube_api_key,
            )
        else:
            matched_title = str(info.get("title") or title)
            matched_creator = str(info.get("creator") or creator)
            matched_year = info.get("release_year") or year_int
            needs_wiki = not info.get("cover_url") or (include_overview and not info.get("overview"))
            needs_trailer = not persisted_trailer_url(info.get("trailer_url"))
            if needs_wiki:
                fb = verify_movie_fallback(
                    matched_title,
                    matched_creator,
                    matched_year,
                    youtube_key=settings.youtube_api_key if needs_trailer else "",
                )
                if not info.get("cover_url") and fb.get("cover_url"):
                    info["cover_url"] = fb["cover_url"]
                if not info.get("overview") and fb.get("overview"):
                    info["overview"] = fb["overview"]
                if needs_trailer and persisted_trailer_url(fb.get("trailer_url")):
                    info["trailer_url"] = fb["trailer_url"]
            elif needs_trailer and settings.youtube_api_key.strip():
                yt_url = _lookup_youtube_trailer(
                    matched_title,
                    matched_year,
                    youtube_key=settings.youtube_api_key,
                )
                if yt_url:
                    info["trailer_url"] = yt_url
    else:
        info = verify_movie_fallback(title, creator, year_int, youtube_key=settings.youtube_api_key)

    enriched["verified"] = bool(info.get("verified"))
    enriched["verify_source"] = str(info.get("source") or "")
    if info.get("cover_url"):
        enriched["cover_url"] = info["cover_url"]
    if info.get("lookup_url"):
        enriched["lookup_url"] = info["lookup_url"]
    real_trailer = persisted_trailer_url(info.get("trailer_url"))
    if real_trailer:
        enriched["trailer_url"] = real_trailer
    if info.get("overview") and not str(enriched.get("description") or "").strip():
        enriched["description"] = str(info["overview"]).strip()
    if info.get("runtime_or_pages") and not enriched.get("runtime_or_pages"):
        enriched["runtime_or_pages"] = info["runtime_or_pages"]
    if info.get("release_year") and not enriched.get("release_year"):
        enriched["release_year"] = info["release_year"]
    if info.get("creator") and not enriched.get("creator"):
        enriched["creator"] = info["creator"]
    return enriched


def verify_candidates_parallel(
    settings: Settings,
    medium: str,
    candidates: list[dict[str, Any]],
    *,
    verify_external: bool = True,
) -> list[dict[str, Any]]:
    if not candidates or not verify_external:
        return [verify_candidate(settings, medium, c, verify_external=False) for c in candidates]
    with ThreadPoolExecutor(max_workers=min(4, len(candidates))) as pool:
        futures = [
            pool.submit(verify_candidate, settings, medium, c, verify_external=True)
            for c in candidates
        ]
        return [f.result() for f in futures]
