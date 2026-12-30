"""Google Places API (New) verification & autocomplete with cost-capped Essentials/Pro field masks and OSM/Nominatim fallback."""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import quote_plus, urljoin, urlparse

import requests
from toolbox_core.url_safe import sanitize_http_url

from app.db import (
    PLACE_CATEGORIES,
    clean_business_status,
    clean_category,
    clean_coord,
    clean_price_level,
    haversine_miles,
    normalize_key,
)

logger = logging.getLogger("radar.places_verify")

PLACES_API_BASE = "https://places.googleapis.com/v1"
NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"
NOMINATIM_REVERSE_URL = "https://nominatim.openstreetmap.org/reverse"
OVERPASS_API_URL = "https://overpass-api.de/api/interpreter"
NOMINATIM_USER_AGENT = "PersonalToolboxRadar/0.1 (self-hosted)"

# Strictly visitable dining, arts/culture, outdoor, venue & browsing types (Google Places API New Table A)
# Deliberately omits commercial errands, offices, banks, clinics, gas stations, and chain utilities.
NEARBY_VISITABLE_TYPES: tuple[str, ...] = (
    "restaurant",
    "cafe",
    "coffee_shop",
    "bakery",
    "bar",
    "ice_cream_shop",
    "tea_house",
    "night_club",
    "comedy_club",
    "museum",
    "art_gallery",
    "performing_arts_theater",
    "movie_theater",
    "concert_hall",
    "cultural_center",
    "library",
    "historical_landmark",
    "tourist_attraction",
    "botanical_garden",
    "zoo",
    "aquarium",
    "park",
    "national_park",
    "state_park",
    "hiking_area",
    "beach",
    "plaza",
    "book_store",
    "market",
)

NEARBY_EXCLUDED_PRIMARY_TYPES: tuple[str, ...] = (
    "atm",
    "bank",
    "gas_station",
    "parking",
    "pharmacy",
    "drugstore",
    "dentist",
    "doctor",
    "hospital",
    "real_estate_agency",
    "insurance_agency",
    "lawyer",
    "accounting",
    "car_dealer",
    "car_repair",
    "car_wash",
    "laundry",
    "storage",
    "supermarket",
    "grocery_store",
    "convenience_store",
    "department_store",
    "hardware_store",
    "electronics_store",
    "cell_phone_store",
    "shopping_mall",
    "hair_care",
    "beauty_salon",
    "gym",
    "post_office",
)

# Strictly Essentials/Pro fields to stay well within Google's free monthly tier
SEARCH_FIELD_MASK = ",".join(
    [
        "places.id",
        "places.displayName",
        "places.formattedAddress",
        "places.addressComponents",
        "places.location",
        "places.googleMapsUri",
        "places.websiteUri",
        "places.businessStatus",
        "places.primaryType",
        "places.primaryTypeDisplayName",
        "places.priceLevel",
    ]
)

DETAILS_FIELD_MASK = ",".join(
    [
        "id",
        "displayName",
        "formattedAddress",
        "addressComponents",
        "location",
        "googleMapsUri",
        "websiteUri",
        "businessStatus",
        "primaryTypeDisplayName",
        "priceLevel",
    ]
)

AUTOCOMPLETE_FIELD_MASK = ",".join(
    [
        "suggestions.placePrediction.placeId",
        "suggestions.placePrediction.text",
        "suggestions.placePrediction.structuredFormat",
    ]
)


def google_maps_search_url(
    *,
    name: str = "",
    address: str = "",
    city: str = "",
    lat: float | None = None,
    lng: float | None = None,
) -> str:
    query = " ".join(part.strip() for part in (name, address or city) if part and part.strip()).strip()[:300]
    if query:
        return f"https://www.google.com/maps/search/?api=1&query={quote_plus(query)}"
    if lat is not None and lng is not None:
        return f"https://www.google.com/maps/search/?api=1&query={lat},{lng}"
    return ""


def parse_google_address_components(components: list[dict[str, Any]] | None) -> tuple[str, str, str]:
    """Extract (city, area_or_borough, neighborhood) from Google Places addressComponents."""
    if not isinstance(components, list):
        return "", "", ""

    by_type: dict[str, str] = {}
    for comp in components:
        if not isinstance(comp, dict):
            continue
        text = str(comp.get("longText") or comp.get("shortText") or "").strip()
        if not text:
            continue
        for ctype in comp.get("types") or []:
            if isinstance(ctype, str) and ctype not in by_type:
                by_type[ctype] = text

    city = by_type.get("locality") or by_type.get("postal_town") or ""
    sub1 = by_type.get("sublocality_level_1") or ""
    sub2 = by_type.get("sublocality_level_2") or ""
    sub_any = by_type.get("sublocality") or ""
    nb = by_type.get("neighborhood") or ""
    county = by_type.get("administrative_area_level_2") or ""

    area = ""
    neighborhood = nb

    # Borough / district handling (e.g., NYC -> locality=New York, sublocality_level_1=Brooklyn, neighborhood=Crown Heights)
    if sub1 and normalize_key(sub1) != normalize_key(city):
        area = sub1
        if not neighborhood and sub2 and normalize_key(sub2) != normalize_key(area):
            neighborhood = sub2
    elif sub_any and normalize_key(sub_any) != normalize_key(city):
        if neighborhood:
            area = sub_any
        else:
            neighborhood = sub_any
    elif not city and county:
        city = county

    if not neighborhood and sub2:
        neighborhood = sub2
    if normalize_key(neighborhood) == normalize_key(area):
        neighborhood = ""
    if normalize_key(area) == normalize_key(city):
        area = ""

    return city, area, neighborhood


def _normalize_google_place_obj(place: dict[str, Any]) -> dict[str, Any]:
    display = place.get("displayName") or {}
    name = str(display.get("text") or "").strip() if isinstance(display, dict) else str(display).strip()
    formatted_address = str(place.get("formattedAddress") or "").strip()
    city, area, neighborhood = parse_google_address_components(place.get("addressComponents"))
    loc = place.get("location") or {}
    lat = clean_coord(loc.get("latitude"), min_val=-90.0, max_val=90.0) if isinstance(loc, dict) else None
    lng = clean_coord(loc.get("longitude"), min_val=-180.0, max_val=180.0) if isinstance(loc, dict) else None

    primary_type_code = str(place.get("primaryType") or "").strip().lower()
    ptype_obj = place.get("primaryTypeDisplayName") or {}
    primary_type = (
        str(ptype_obj.get("text") or "").strip()
        if isinstance(ptype_obj, dict)
        else str(ptype_obj).strip()
    )

    gpid = str(place.get("id") or "").strip()
    maps_url = sanitize_http_url(place.get("googleMapsUri")) or google_maps_search_url(
        name=name,
        address=formatted_address,
        city=city,
        lat=lat,
        lng=lng,
    )
    website_url = sanitize_http_url(place.get("websiteUri"))
    business_status = clean_business_status(place.get("businessStatus"))
    price_level = clean_price_level(place.get("priceLevel"))

    return {
        "verified": True,
        "verification_source": "google_places",
        "google_place_id": gpid,
        "name": name,
        "address": formatted_address,
        "city": city,
        "area": area,
        "neighborhood": neighborhood,
        "lat": lat,
        "lng": lng,
        "google_maps_url": maps_url,
        "website_url": website_url,
        "business_status": business_status,
        "price_level": price_level,
        "primary_type_code": primary_type_code,
        "primary_type": primary_type,
        "suggested_category": clean_category(primary_type or primary_type_code, PLACE_CATEGORIES, "")
        if (primary_type or primary_type_code)
        else "",
    }


def autocomplete_places(
    query: str,
    *,
    api_key: str = "",
    city_hint: str = "",
    lat: float | None = None,
    lng: float | None = None,
    timeout: float = 6.0,
    session: Any = None,
) -> list[dict[str, Any]]:
    """Return lightweight place autocomplete suggestions (Google Places API New or OSM Nominatim fallback)."""
    q = str(query or "").strip()
    if len(q) < 2:
        return []

    clean_key = (api_key or "").strip()
    poster = getattr(session, "post", requests.post) if session is not None else requests.post
    getter = getattr(session, "get", requests.get) if session is not None else requests.get

    if clean_key:
        body: dict[str, Any] = {"input": f"{q}, {city_hint}" if city_hint and city_hint.lower() not in q.lower() else q}
        if lat is not None and lng is not None:
            body["locationBias"] = {
                "circle": {
                    "center": {"latitude": float(lat), "longitude": float(lng)},
                    "radius": 25000.0,
                }
            }
        try:
            resp = poster(
                f"{PLACES_API_BASE}/places:autocomplete",
                headers={
                    "X-Goog-Api-Key": clean_key,
                    "X-Goog-FieldMask": AUTOCOMPLETE_FIELD_MASK,
                    "Content-Type": "application/json",
                },
                json=body,
                timeout=timeout,
            )
            if resp.ok:
                data = resp.json()
                out: list[dict[str, Any]] = []
                for item in data.get("suggestions") or []:
                    pred = item.get("placePrediction") if isinstance(item, dict) else None
                    if not isinstance(pred, dict):
                        continue
                    gpid = str(pred.get("placeId") or "").strip()
                    sf = pred.get("structuredFormat") or {}
                    main_txt = str((sf.get("mainText") or {}).get("text") or "").strip()
                    sec_txt = str((sf.get("secondaryText") or {}).get("text") or "").strip()
                    full_txt = str((pred.get("text") or {}).get("text") or "").strip()
                    if not main_txt and full_txt:
                        main_txt = full_txt
                    if main_txt:
                        out.append(
                            {
                                "source": "google_places",
                                "google_place_id": gpid,
                                "name": main_txt,
                                "subtitle": sec_txt,
                                "label": full_txt or (f"{main_txt} — {sec_txt}" if sec_txt else main_txt),
                            }
                        )
                return out[:6]
            logger.warning("Google Places autocomplete returned HTTP %s", resp.status_code)
        except Exception as exc:
            logger.warning("Google Places autocomplete failed: %s", exc)

    # Zero-key OpenStreetMap Nominatim fallback
    nom_q = f"{q}, {city_hint}" if city_hint and city_hint.lower() not in q.lower() else q
    try:
        resp = getter(
            NOMINATIM_SEARCH_URL,
            params={"q": nom_q, "format": "jsonv2", "addressdetails": 1, "limit": 5},
            headers={"User-Agent": NOMINATIM_USER_AGENT},
            timeout=timeout,
        )
        if resp.ok:
            rows = resp.json()
            if isinstance(rows, list):
                out = []
                for row in rows[:5]:
                    if not isinstance(row, dict):
                        continue
                    parsed = _normalize_nominatim_row(row)
                    out.append(
                        {
                            "source": "osm",
                            "google_place_id": "",
                            "name": parsed["name"] or q,
                            "subtitle": parsed["address"],
                            "label": row.get("display_name") or parsed["name"],
                            "resolved": parsed,
                        }
                    )
                return out
    except Exception as exc:
        logger.debug("Nominatim autocomplete fallback failed: %s", exc)
    return []


def get_place_details(
    google_place_id: str,
    *,
    api_key: str,
    timeout: float = 8.0,
    session: Any = None,
) -> dict[str, Any] | None:
    """Fetch canonical Essentials/Pro place details for a Google Place ID."""
    gpid = str(google_place_id or "").strip()
    clean_key = (api_key or "").strip()
    if not gpid or not clean_key:
        return None
    getter = session.get if session is not None else requests.get
    try:
        resp = getter(
            f"{PLACES_API_BASE}/places/{quote_plus(gpid)}",
            headers={
                "X-Goog-Api-Key": clean_key,
                "X-Goog-FieldMask": DETAILS_FIELD_MASK,
            },
            timeout=timeout,
        )
        if resp.ok:
            body = resp.json()
            if isinstance(body, dict):
                return _normalize_google_place_obj(body)
        logger.warning("Google Places details returned HTTP %s for %s", resp.status_code, gpid)
    except Exception as exc:
        logger.warning("Google Places details request failed: %s", exc)
    return None


def _normalize_nominatim_row(row: dict[str, Any]) -> dict[str, Any]:
    raw_addr = row.get("address")
    addr: dict[str, Any] = raw_addr if isinstance(raw_addr, dict) else {}
    city = str(addr.get("city") or addr.get("town") or addr.get("village") or addr.get("municipality") or "").strip()
    borough = str(addr.get("borough") or addr.get("city_district") or "").strip()
    nb = str(addr.get("neighbourhood") or addr.get("suburb") or addr.get("quarter") or "").strip()
    if normalize_key(nb) == normalize_key(borough):
        nb = ""
    if normalize_key(borough) == normalize_key(city):
        borough = ""
    lat = clean_coord(row.get("lat"), min_val=-90.0, max_val=90.0)
    lng = clean_coord(row.get("lon"), min_val=-180.0, max_val=180.0)
    name = str(row.get("name") or "").strip()
    display = str(row.get("display_name") or "").strip()
    if not name and display:
        name = display.split(",")[0].strip()
    return {
        "verified": True,
        "verification_source": "osm",
        "google_place_id": "",
        "name": name,
        "address": display[:260],
        "city": city,
        "area": borough,
        "neighborhood": nb,
        "lat": lat,
        "lng": lng,
        "google_maps_url": sanitize_http_url(
            google_maps_search_url(name=name, address=display[:140], city=city, lat=lat, lng=lng)
        ),
        "website_url": "",
        "business_status": "unknown",
        "price_level": "",
        "primary_type": str(row.get("type") or "").strip(),
        "suggested_category": "",
    }


def _name_roughly_matches(query_name: str, candidate_name: str) -> bool:
    qn = normalize_key(query_name)
    cn = normalize_key(candidate_name)
    if not qn or not cn:
        return True
    if qn in cn or cn in qn:
        return True
    q_tokens = {t for t in qn.split() if len(t) > 2}
    c_tokens = {t for t in cn.split() if len(t) > 2}
    if not q_tokens or not c_tokens:
        return False
    return bool(q_tokens & c_tokens)


def verify_place_candidate(
    candidate: dict[str, Any],
    *,
    api_key: str = "",
    timeout: float = 8.0,
    session: Any = None,
) -> dict[str, Any]:
    """Verify & enrich a single place candidate via Google Places API (New), falling back to OSM/Nominatim."""
    enriched = dict(candidate)
    if "google_maps_url" in enriched:
        enriched["google_maps_url"] = sanitize_http_url(enriched.get("google_maps_url"))
    if "website_url" in enriched:
        enriched["website_url"] = sanitize_http_url(enriched.get("website_url"))
    name = str(enriched.get("name") or "").strip()
    city = str(enriched.get("city") or "").strip()
    area = str(enriched.get("area") or "").strip()
    neighborhood = str(enriched.get("neighborhood") or "").strip()
    address = str(enriched.get("address") or "").strip()
    gpid = str(enriched.get("google_place_id") or "").strip()

    if not name and not gpid:
        enriched.setdefault("verified", False)
        enriched.setdefault("verification_source", "unverified")
        return enriched

    clean_key = (api_key or "").strip()
    poster = getattr(session, "post", requests.post) if session is not None else requests.post
    getter = getattr(session, "get", requests.get) if session is not None else requests.get

    resolved: dict[str, Any] | None = None

    if clean_key:
        if gpid:
            resolved = get_place_details(gpid, api_key=clean_key, timeout=timeout, session=session)
        if resolved is None and name:
            query_parts = [p for p in (name, neighborhood, area, city, address if not (neighborhood or area or city) else "") if p]
            text_query = ", ".join(query_parts)
            try:
                resp = poster(
                    f"{PLACES_API_BASE}/places:searchText",
                    headers={
                        "X-Goog-Api-Key": clean_key,
                        "X-Goog-FieldMask": SEARCH_FIELD_MASK,
                        "Content-Type": "application/json",
                    },
                    json={"textQuery": text_query, "maxResultCount": 3},
                    timeout=timeout,
                )
                if resp.ok:
                    places = (resp.json() or {}).get("places") or []
                    for item in places:
                        if not isinstance(item, dict):
                            continue
                        norm = _normalize_google_place_obj(item)
                        if _name_roughly_matches(name, norm["name"]):
                            resolved = norm
                            break
                    if resolved is None and places and isinstance(places[0], dict):
                        # Accept top result only if query was specific enough (has address/neighborhood)
                        first = _normalize_google_place_obj(places[0])
                        if _name_roughly_matches(name, first["name"]):
                            resolved = first
                else:
                    logger.warning("Google Places searchText HTTP %s for %r", resp.status_code, text_query)
            except Exception as exc:
                logger.warning("Google Places searchText failed for %r: %s", text_query, exc)

    # Zero-key fallback: Nominatim geocoding (when Google Places key isn't configured)
    if resolved is None and not clean_key and name:
        q_parts = [p for p in (name, neighborhood or area, city) if p]
        nom_query = ", ".join(q_parts)
        try:
            resp = getter(
                NOMINATIM_SEARCH_URL,
                params={"q": nom_query, "format": "jsonv2", "addressdetails": 1, "limit": 2},
                headers={"User-Agent": NOMINATIM_USER_AGENT},
                timeout=timeout,
            )
            if resp.ok:
                rows = resp.json()
                if isinstance(rows, list) and rows and isinstance(rows[0], dict):
                    resolved = _normalize_nominatim_row(rows[0])
        except Exception as exc:
            logger.debug("Nominatim verification fallback failed for %r: %s", nom_query, exc)

    if resolved is not None:
        if resolved.get("google_place_id"):
            enriched["google_place_id"] = resolved["google_place_id"]
        if resolved.get("name") and resolved["verification_source"] == "google_places":
            enriched["name"] = resolved["name"]
        if resolved.get("address"):
            enriched["address"] = resolved["address"]
        if resolved.get("city"):
            enriched["city"] = resolved["city"]
        if resolved.get("area"):
            enriched["area"] = resolved["area"]
        if resolved.get("neighborhood"):
            enriched["neighborhood"] = resolved["neighborhood"]
        if resolved.get("lat") is not None:
            enriched["lat"] = resolved["lat"]
        if resolved.get("lng") is not None:
            enriched["lng"] = resolved["lng"]
        resolved_maps = sanitize_http_url(resolved.get("google_maps_url"))
        if resolved_maps:
            enriched["google_maps_url"] = resolved_maps
        resolved_web = sanitize_http_url(resolved.get("website_url"))
        if resolved_web and not enriched.get("website_url"):
            enriched["website_url"] = resolved_web
        if resolved.get("price_level"):
            enriched["price_level"] = resolved["price_level"]
        if resolved.get("business_status") and resolved["business_status"] != "unknown":
            enriched["business_status"] = resolved["business_status"]
        if resolved.get("suggested_category") and not enriched.get("category"):
            enriched["category"] = resolved["suggested_category"]
        enriched["verified"] = True
        enriched["verification_source"] = resolved["verification_source"]
        if resolved.get("business_status") == "permanently_closed":
            enriched["verification_warning"] = "Google Places reports this location as permanently closed."
        elif resolved.get("business_status") == "temporarily_closed":
            enriched["verification_warning"] = "Google Places reports this location as temporarily closed."
    else:
        enriched["verified"] = False
        enriched["verification_source"] = "unverified"
        if not enriched.get("google_maps_url"):
            enriched["google_maps_url"] = sanitize_http_url(
                google_maps_search_url(
                    name=name,
                    address=address,
                    city=city or area,
                    lat=clean_coord(enriched.get("lat"), min_val=-90.0, max_val=90.0),
                    lng=clean_coord(enriched.get("lng"), min_val=-180.0, max_val=180.0),
                )
            )
        if clean_key:
            enriched["verification_warning"] = "Could not verify this spot in Google Places — double-check before visiting."

    return enriched


def verify_place_candidates_parallel(
    candidates: list[dict[str, Any]],
    *,
    api_key: str = "",
    max_workers: int = 5,
    timeout: float = 8.0,
) -> list[dict[str, Any]]:
    if not candidates:
        return []
    workers = max(1, min(len(candidates), max_workers))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(verify_place_candidate, cand, api_key=api_key, timeout=timeout)
            for cand in candidates
        ]
        return [fut.result() for fut in futures]


def _osm_tags_to_category(tags: dict[str, Any]) -> tuple[str, str]:
    amenity = str(tags.get("amenity") or "").strip().lower()
    tourism = str(tags.get("tourism") or "").strip().lower()
    leisure = str(tags.get("leisure") or "").strip().lower()
    shop = str(tags.get("shop") or "").strip().lower()
    cuisine = str(tags.get("cuisine") or "").replace("_", " ").replace(";", ", ").strip()

    if amenity in {"restaurant", "fast_food", "food_court"}:
        return "Restaurant", cuisine.title() if cuisine else "Restaurant"
    if amenity in {"cafe", "ice_cream"} or shop in {"bakery", "pastry", "coffee", "tea"}:
        return "Cafe & Bakery", (amenity or shop).replace("_", " ").title()
    if amenity in {"bar", "pub", "biergarten", "nightclub"}:
        return "Bar & Nightlife", amenity.replace("_", " ").title()
    if tourism in {"museum", "gallery", "artwork"} or amenity == "arts_centre":
        return "Museum & Art", (tourism or amenity).replace("_", " ").title()
    if leisure in {"park", "garden", "nature_reserve", "beach_resort"} or tourism == "viewpoint":
        return "Park & Outdoors", (leisure or tourism).replace("_", " ").title()
    if amenity in {"theatre", "cinema", "music_venue", "concert_hall"}:
        return "Venue & Theater", amenity.replace("_", " ").title()
    if shop in {"books", "music", "vinyl"} or amenity == "marketplace":
        return "Shop & Market", (shop or amenity).replace("_", " ").title()
    if amenity == "library" or tourism in {"attraction", "zoo", "aquarium"}:
        return "Museum & Art", (tourism or amenity).replace("_", " ").title()
    return "Other", (amenity or tourism or leisure or shop).replace("_", " ").title()


def search_nearby_visitable_places(
    lat: float,
    lng: float,
    *,
    radius_m: float = 75.0,
    api_key: str = "",
    max_results: int = 12,
    timeout: float = 8.0,
    session: Any = None,
) -> tuple[list[dict[str, Any]], str]:
    """Find closest visitable (non-commercial-errand) places around precise GPS coordinates.

    Uses Google Places API (New) ``places:searchNearby`` ranked by ``DISTANCE`` with strict
    ``includedTypes`` + ``excludedPrimaryTypes`` and Essentials/Pro field masks, falling back
    to an OSM Overpass query filtered to dining/culture/parks/venues/bookshops when no key is set.
    """
    c_lat = clean_coord(lat, min_val=-90.0, max_val=90.0)
    c_lng = clean_coord(lng, min_val=-180.0, max_val=180.0)
    if c_lat is None or c_lng is None:
        return [], "invalid"

    radius = max(30.0, min(float(radius_m), 1500.0))
    limit = max(1, min(int(max_results), 20))
    clean_key = (api_key or "").strip()
    poster = getattr(session, "post", requests.post) if session is not None else requests.post
    excluded_set = set(NEARBY_EXCLUDED_PRIMARY_TYPES)

    if clean_key:
        body = {
            "includedTypes": list(NEARBY_VISITABLE_TYPES),
            "excludedPrimaryTypes": list(NEARBY_EXCLUDED_PRIMARY_TYPES),
            "maxResultCount": limit,
            "rankPreference": "DISTANCE",
            "locationRestriction": {
                "circle": {
                    "center": {"latitude": c_lat, "longitude": c_lng},
                    "radius": radius,
                }
            },
        }
        try:
            resp = poster(
                f"{PLACES_API_BASE}/places:searchNearby",
                headers={
                    "X-Goog-Api-Key": clean_key,
                    "X-Goog-FieldMask": SEARCH_FIELD_MASK,
                    "Content-Type": "application/json",
                },
                json=body,
                timeout=timeout,
            )
            if resp.ok:
                raw_places = (resp.json() or {}).get("places") or []
                results: list[dict[str, Any]] = []
                for item in raw_places:
                    if not isinstance(item, dict):
                        continue
                    norm = _normalize_google_place_obj(item)
                    if not norm["name"]:
                        continue
                    if norm["business_status"] == "permanently_closed":
                        continue
                    if norm.get("primary_type_code") in excluded_set:
                        continue
                    dist_mi = (
                        haversine_miles(c_lat, c_lng, float(norm["lat"]), float(norm["lng"]))
                        if (norm["lat"] is not None and norm["lng"] is not None)
                        else None
                    )
                    norm["distance_miles"] = dist_mi
                    norm["distance_meters"] = int(round(dist_mi * 1609.344)) if dist_mi is not None else None
                    norm["category"] = norm["suggested_category"] or "Other"
                    results.append(norm)
                results.sort(
                    key=lambda r: (
                        r.get("distance_meters") is None,
                        r.get("distance_meters") if r.get("distance_meters") is not None else 999999,
                    )
                )
                return results[:limit], "google_places"
            logger.warning("Google Places searchNearby returned HTTP %s", resp.status_code)
        except Exception as exc:
            logger.warning("Google Places searchNearby failed: %s", exc)

    # Zero-key OpenStreetMap Overpass fallback filtered strictly to visitable POIs
    r_int = int(round(radius))
    overpass_ql = (
        f"[out:json][timeout:8];("
        f'nwr["name"]["amenity"~"^(restaurant|cafe|bar|pub|ice_cream|theatre|cinema|arts_centre|library|marketplace|music_venue)$"](around:{r_int},{c_lat},{c_lng});'
        f'nwr["name"]["tourism"~"^(museum|gallery|attraction|viewpoint|zoo|aquarium)$"](around:{r_int},{c_lat},{c_lng});'
        f'nwr["name"]["leisure"~"^(park|garden|nature_reserve|beach_resort)$"](around:{r_int},{c_lat},{c_lng});'
        f'nwr["name"]["shop"~"^(books|bakery|pastry|coffee|tea|music|vinyl)$"](around:{r_int},{c_lat},{c_lng});'
        f");out center {limit * 2};"
    )
    try:
        resp = poster(
            OVERPASS_API_URL,
            data={"data": overpass_ql},
            headers={"User-Agent": NOMINATIM_USER_AGENT},
            timeout=timeout,
        )
        if resp.ok:
            elements = (resp.json() or {}).get("elements") or []
            results = []
            seen: set[str] = set()
            for el in elements:
                if not isinstance(el, dict):
                    continue
                tags = el.get("tags") if isinstance(el.get("tags"), dict) else {}
                name = str(tags.get("name") or "").strip()
                if not name:
                    continue
                nk = normalize_key(name)
                if nk in seen:
                    continue
                seen.add(nk)

                center = el.get("center") if isinstance(el.get("center"), dict) else {}
                elat = clean_coord(el.get("lat") if el.get("lat") is not None else center.get("lat"), min_val=-90.0, max_val=90.0)
                elng = clean_coord(el.get("lon") if el.get("lon") is not None else center.get("lon"), min_val=-180.0, max_val=180.0)
                dist_mi = (
                    haversine_miles(c_lat, c_lng, float(elat), float(elng))
                    if (elat is not None and elng is not None)
                    else None
                )
                cat, ptype = _osm_tags_to_category(tags)
                street = " ".join(p for p in (tags.get("addr:housenumber"), tags.get("addr:street")) if p).strip()
                city = str(tags.get("addr:city") or "").strip()
                suburb = str(tags.get("addr:suburb") or tags.get("addr:neighbourhood") or "").strip()
                addr = ", ".join(p for p in (street, suburb, city) if p)
                results.append(
                    {
                        "verified": True,
                        "verification_source": "osm",
                        "google_place_id": "",
                        "name": name,
                        "category": cat,
                        "suggested_category": cat,
                        "primary_type": ptype,
                        "address": addr,
                        "city": city,
                        "area": "",
                        "neighborhood": suburb,
                        "lat": elat,
                        "lng": elng,
                        "google_maps_url": sanitize_http_url(
                            google_maps_search_url(name=name, address=addr, city=city, lat=elat, lng=elng)
                        ),
                        "website_url": sanitize_http_url(tags.get("website"))
                        or sanitize_http_url(tags.get("contact:website")),
                        "price_level": "",
                        "business_status": "open",
                        "distance_miles": dist_mi,
                        "distance_meters": int(round(dist_mi * 1609.344)) if dist_mi is not None else None,
                    }
                )
            results.sort(
                key=lambda r: (
                    r.get("distance_meters") is None,
                    r.get("distance_meters") if r.get("distance_meters") is not None else 999999,
                )
            )
            return results[:limit], "osm"
    except Exception as exc:
        logger.debug("Overpass nearby fallback failed: %s", exc)

    return [], "unavailable"


def reverse_geocode_area(
    lat: float,
    lng: float,
    *,
    timeout: float = 5.0,
    session: Any = None,
) -> dict[str, str]:
    """Resolve (lat, lng) into a human-friendly area label via zero-cost OSM Nominatim reverse geocoding."""
    c_lat = clean_coord(lat, min_val=-90.0, max_val=90.0)
    c_lng = clean_coord(lng, min_val=-180.0, max_val=180.0)
    if c_lat is None or c_lng is None:
        return {"label": "", "city": "", "area": "", "neighborhood": ""}

    getter = getattr(session, "get", requests.get) if session is not None else requests.get
    try:
        resp = getter(
            NOMINATIM_REVERSE_URL,
            params={
                "format": "jsonv2",
                "lat": f"{c_lat:.6f}",
                "lon": f"{c_lng:.6f}",
                "zoom": "14",
                "addressdetails": "1",
            },
            headers={"User-Agent": NOMINATIM_USER_AGENT},
            timeout=timeout,
        )
        if not resp.ok:
            return {"label": "", "city": "", "area": "", "neighborhood": ""}
        raw_data = resp.json()
        data: dict[str, Any] = raw_data if isinstance(raw_data, dict) else {}
        raw_addr = data.get("address")
        addr: dict[str, Any] = raw_addr if isinstance(raw_addr, dict) else {}
        neighborhood = str(addr.get("neighbourhood") or addr.get("quarter") or "").strip()
        area = str(addr.get("borough") or addr.get("city_district") or addr.get("suburb") or "").strip()
        city = str(
            addr.get("city") or addr.get("town") or addr.get("village") or addr.get("municipality") or ""
        ).strip()
        state = str(addr.get("state") or "").strip()

        if normalize_key(area) == normalize_key(city):
            area = ""
        if normalize_key(neighborhood) in {normalize_key(area), normalize_key(city)}:
            neighborhood = ""

        if neighborhood and area:
            label = f"{neighborhood}, {area}"
        elif area and city:
            label = f"{area}, {city}"
        elif neighborhood and city:
            label = f"{neighborhood}, {city}"
        elif city and state:
            label = f"{city}, {state}"
        else:
            label = city or area or neighborhood

        return {
            "label": label,
            "city": city,
            "area": area,
            "neighborhood": neighborhood,
        }
    except Exception as exc:
        logger.debug("Nominatim reverse geocode failed: %s", exc)
        return {"label": "", "city": "", "area": "", "neighborhood": ""}


_MAPS_SHORT_URL_RE = re.compile(r"https://(?:maps\.app\.goo\.gl|goo\.gl/maps)/[^\s<>\"']+", re.IGNORECASE)
_ALLOWED_MAPS_REDIRECT_HOSTS = frozenset({"maps.app.goo.gl", "goo.gl", "maps.google.com", "www.google.com"})


def expand_google_maps_short_links(
    text: str,
    *,
    timeout: float = 4.0,
    session: Any = None,
) -> str:
    """Resolve Google Maps short links (maps.app.goo.gl / goo.gl/maps) to their full /maps/place/... URLs.

    Strictly allowlists Google Maps hosts on every hop to prevent SSRF.
    """
    raw = str(text or "")
    matches = _MAPS_SHORT_URL_RE.findall(raw)
    if not matches:
        return raw

    getter = getattr(session, "get", requests.get) if session is not None else requests.get
    resolved_notes: list[str] = []
    seen: set[str] = set()

    for short_url in matches[:2]:
        clean_url = short_url.rstrip(".,);]")
        if clean_url in seen:
            continue
        seen.add(clean_url)
        current = clean_url
        try:
            for _ in range(4):
                parsed = urlparse(current)
                if parsed.scheme != "https" or (parsed.hostname or "").lower() not in _ALLOWED_MAPS_REDIRECT_HOSTS:
                    break
                resp = getter(
                    current,
                    headers={"User-Agent": NOMINATIM_USER_AGENT},
                    allow_redirects=False,
                    timeout=timeout,
                )
                loc = (resp.headers.get("Location") or resp.headers.get("location") or "").strip() if hasattr(resp, "headers") else ""
                if resp.status_code in {301, 302, 303, 307, 308} and loc:
                    nxt = urljoin(current, loc)
                    nxt_parsed = urlparse(nxt)
                    if nxt_parsed.scheme == "https" and (nxt_parsed.hostname or "").lower() in _ALLOWED_MAPS_REDIRECT_HOSTS:
                        current = nxt
                        continue
                break
        except Exception as exc:
            logger.debug("Google Maps short link expansion skipped for %s: %s", clean_url, exc)
            continue

        if current != clean_url and current not in raw:
            resolved_notes.append(f"Resolved Google Maps URL: {current}")

    if not resolved_notes:
        return raw
    return f"{raw}\n" + "\n".join(resolved_notes)
