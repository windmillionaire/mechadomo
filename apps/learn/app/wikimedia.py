"""Wikimedia Commons real-world reference image search and local disk caching."""

from __future__ import annotations

import logging
import re
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import requests

logger = logging.getLogger("learn.wikimedia")

COMMONS_API_URL = "https://commons.wikimedia.org/w/api.php"
ALLOWED_UPLOAD_HOST = "upload.wikimedia.org"
USER_AGENT = "PersonalToolboxLearn/0.1 (self-hosted educational reader; contact: local-admin)"
ALLOWED_MIMES: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")
MAX_IMAGE_BYTES = 8 * 1024 * 1024


def _strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    cleaned = _HTML_TAG_RE.sub(" ", str(raw))
    return _SPACE_RE.sub(" ", cleaned).strip()


def _is_allowed_wikimedia_upload_url(raw_url: str | None) -> bool:
    url = (raw_url or "").strip()
    if not url:
        return False
    parsed = urlsplit(url)
    return (
        parsed.scheme == "https"
        and (parsed.hostname or "").lower() == ALLOWED_UPLOAD_HOST
        and parsed.port is None
        and not parsed.username
        and not parsed.password
    )


def search_wikimedia_image(query: str, *, timeout: int = 10) -> dict[str, Any] | None:
    """Search Wikimedia Commons for a clean, real-world raster reference image + attribution."""
    clean_q = (query or "").strip()
    if not clean_q:
        return None
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrnamespace": "6",  # File: namespace
        "gsrsearch": clean_q,
        "gsrlimit": "6",
        "prop": "imageinfo",
        "iiprop": "url|mime|size|extmetadata",
        "iiurlwidth": "1200",
    }
    try:
        resp = requests.get(
            COMMONS_API_URL,
            params=params,
            headers={"User-Agent": USER_AGENT},
            timeout=timeout,
        )
        if resp.status_code != 200:
            return None
        payload = resp.json()
    except (requests.RequestException, ValueError) as exc:
        logger.debug("Wikimedia search failed for %r: %s", clean_q, exc)
        return None

    pages = (payload.get("query") or {}).get("pages") or {}
    if not isinstance(pages, dict):
        return None

    # Sort by Wikimedia search index so top match wins
    ordered = sorted(pages.values(), key=lambda p: int(p.get("index", 999)))
    for page in ordered:
        infos = page.get("imageinfo") or []
        if not infos:
            continue
        info = infos[0]
        mime = str(info.get("mime") or "").lower()
        if mime not in ALLOWED_MIMES:
            continue
        width = int(info.get("width") or 0)
        height = int(info.get("height") or 0)
        if width < 300 or height < 200:
            continue
        thumb_url = str(info.get("thumburl") or info.get("url") or "").strip()
        if not _is_allowed_wikimedia_upload_url(thumb_url):
            continue

        meta = info.get("extmetadata") or {}
        artist = _strip_html((meta.get("Artist") or {}).get("value"))[:120]
        license_name = _strip_html((meta.get("LicenseShortName") or {}).get("value"))[:60]
        desc = _strip_html((meta.get("ImageDescription") or {}).get("value"))[:260]
        raw_title = str(page.get("title") or clean_q)
        display_title = re.sub(r"^File:", "", raw_title, flags=re.IGNORECASE)
        display_title = re.sub(r"\.[a-zA-Z0-9]{2,5}$", "", display_title).replace("_", " ").strip()

        attr_parts = [p for p in [artist, license_name, "Wikimedia Commons"] if p]
        return {
            "title": display_title[:180] or clean_q,
            "caption": desc or display_title[:220],
            "attribution": " · ".join(attr_parts)[:280],
            "source_url": str(info.get("descriptionurl") or thumb_url)[:480],
            "download_url": thumb_url,
            "mime_type": "image/jpeg" if mime == "image/jpg" else mime,
            "ext": ALLOWED_MIMES[mime],
        }
    return None


def fetch_and_cache_wikimedia_media(
    query: str,
    media_dir: Path,
    *,
    timeout: int = 12,
) -> dict[str, Any] | None:
    """Search Wikimedia Commons and save the image thumbnail locally into media_dir."""
    hit = search_wikimedia_image(query, timeout=timeout)
    if not hit:
        return None
    download_url = str(hit.get("download_url") or "").strip()
    if not _is_allowed_wikimedia_upload_url(download_url):
        return None
    try:
        resp: requests.Response | None = None
        current_url = download_url
        for _ in range(3):
            resp = requests.get(
                current_url,
                headers={"User-Agent": USER_AGENT},
                timeout=timeout,
                stream=True,
                allow_redirects=False,
            )
            if resp.status_code in {301, 302, 303, 307, 308}:
                location = (resp.headers.get("location") or "").strip()
                resp.close()
                if not location:
                    return None
                next_url = urljoin(current_url, location)
                if not _is_allowed_wikimedia_upload_url(next_url):
                    logger.warning("Blocked Wikimedia redirect to untrusted host: %s", next_url)
                    return None
                current_url = next_url
                continue
            break
        if resp is None or resp.status_code != 200:
            if resp is not None:
                resp.close()
            return None
        try:
            chunks: list[bytes] = []
            total = 0
            for chunk in resp.iter_content(chunk_size=65536):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_IMAGE_BYTES:
                    return None
                chunks.append(chunk)
            content = b"".join(chunks)
        finally:
            resp.close()
        if len(content) < 512:
            return None
    except requests.RequestException as exc:
        logger.debug("Wikimedia download failed for %r: %s", query, exc)
        return None

    media_dir.mkdir(parents=True, exist_ok=True)
    filename = f"wiki_{uuid.uuid4().hex[:10]}{hit['ext']}"
    (media_dir / filename).write_bytes(content)
    return {
        "source": "wikimedia",
        "title": hit["title"],
        "caption": hit["caption"],
        "attribution": hit["attribution"],
        "source_url": hit["source_url"],
        "filename": filename,
        "mime_type": hit["mime_type"],
    }
