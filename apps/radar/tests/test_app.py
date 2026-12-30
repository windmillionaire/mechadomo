"""Comprehensive contract, persistence, Google Places, discovery, proposal & bridge tests for Radar."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from toolbox_core.testing import assert_toolbox_app_contract, assert_ux_and_autofill_hygiene

from app.config import Settings
from app.ics_export import generate_event_ics
from app.main import create_app
from app.places_verify import (
    DETAILS_FIELD_MASK,
    NEARBY_EXCLUDED_PRIMARY_TYPES,
    NEARBY_VISITABLE_TYPES,
    SEARCH_FIELD_MASK,
    autocomplete_places,
    expand_google_maps_short_links,
    parse_google_address_components,
    reverse_geocode_area,
    search_nearby_visitable_places,
    verify_place_candidate,
)
from app.radar_ai import resolve_grounding_redirect_url

APP_DIR = Path(__file__).resolve().parents[1]


def _make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    cfg: dict[str, Any] = {
        "app_key": "radar",
        "app_name": "Radar",
        "tagline": "Test Radar workspace",
        "origin": "http://127.0.0.1:8210",
        "port": 8210,
        "app_secret_key": "a" * 64,
        "google_oauth_client_id": "test-client.apps.googleusercontent.com",
        "admin_emails": frozenset({"admin@example.com"}),
        "member_emails": frozenset({"member@example.com"}),
        "allowlist_file": None,
        "wake_origin": "",
        "base_domain": "",
        "dev_bypass_email": "",
        "data_dir": tmp_path / "data",
        "db_path": tmp_path / "data" / "radar.db",
        "activity_file": tmp_path / "data" / ".last-active",
        "gemini_api_key": "fake-gemini-key-for-tests",
        "google_places_api_key": "",
        "internal_context_token": "bridge-secret-token-for-tests",
    }
    cfg.update(overrides)
    return Settings(**cfg)


class _DummyResp:
    def __init__(self, payload: Any, *, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code
        self.ok = 200 <= status_code < 300
        self.text = json.dumps(payload) if not isinstance(payload, str) else payload

    def json(self) -> Any:
        return self._payload


# ── 19-Point Personal Toolbox Contract ───────────────────────────────────────


def test_toolbox_app_contract() -> None:
    assert_ux_and_autofill_hygiene(APP_DIR)
    assert_toolbox_app_contract(
        APP_DIR,
        app_key="radar",
        strict_ui_chassis=True,
        require_advisor=True,
        require_pwa=True,
        require_feedback=True,
        allow_manual_v=False,
        strict_auth_csrf=True,
        strict_sqlite_chassis=True,
        strict_advisor_chassis=True,
        strict_multipart_uploads=True,
        strict_runtime_security=True,
        strict_settings_contract=True,
    )


# ── Shell, Auth Boundaries, Share Target & Per-User Isolation ────────────────


def test_healthz_chassis_pwa_and_auth_boundary(tmp_path: Path) -> None:
    client = TestClient(create_app(settings=_make_settings(tmp_path)))
    hz = client.get("/healthz")
    assert hz.status_code == 200 and hz.json()["ok"] is True and hz.json()["app"] == "radar"

    pub = client.get("/api/public-config").json()
    assert pub["app_key"] == "radar" and pub["dev_bypass_active"] is False

    for protected in ("/api/bootstrap", "/api/me", "/api/now", "/api/places", "/api/events"):
        assert client.get(protected).status_code == 401
    for doc_path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(doc_path).status_code == 404

    html = client.get("/")
    assert html.status_code == 200
    assert "/_toolbox/ui/v/" in html.text
    assert "leaflet@1.9.4" in html.text
    assert html.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
    csp = html.headers.get("Content-Security-Policy") or ""
    assert "https://cdn.jsdelivr.net" in csp
    assert "https://*.tile.openstreetmap.org" in csp
    assert "'sha256-" in csp
    assert '<link rel="modulepreload"' in html.text

    manifest = client.get("/manifest.json").json()
    assert manifest["name"] == "Radar"
    st = manifest["share_target"]
    assert st["action"] == "/share-target"
    assert st["method"] == "POST"
    assert st["enctype"] == "multipart/form-data"
    assert st["params"]["url"] == "url"
    assert st["params"]["files"][0]["name"] == "media"

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert 'req.method === "POST" && url.pathname === "/share-target"' in sw.text
    assert "radar-pending-shares-v1" in sw.text
    assert "extraKeepCaches = [SHARE_CACHE]" in sw.text

    sw_match = re.search(r"self\.__TOOLBOX_SW__\s*=\s*(\{[\s\S]*?\});", sw.text)
    assert sw_match is not None
    sw_cfg = json.loads(sw_match.group(1))
    assert sw_cfg["enablePush"] is True
    assert sw_cfg["pushDefaultUrl"] == "/#tab=now"
    extra_precache = sw_cfg["extraPrecache"]
    static_root = APP_DIR / "app" / "static"
    assert not any(u.endswith("/sw-extra.js") for u in extra_precache)
    for asset in sorted(static_root.rglob("*")):
        if asset.is_file() and asset.suffix in {".js", ".css"} and asset.name not in {"sw.js", "sw-extra.js"}:
            rel = asset.relative_to(static_root).as_posix()
            assert any(u.endswith("/" + rel) for u in extra_precache), f"{rel} missing from /sw.js extraPrecache"
    for precached_url in extra_precache:
        assert client.get(precached_url).status_code == 200, f"Precached asset failed: {precached_url}"

    post_fb = client.post("/share-target", follow_redirects=False)
    assert post_fb.status_code == 303 and "share_error=sw_not_ready" in post_fb.headers["location"]
    get_fb = client.get("/share-target", follow_redirects=False)
    assert get_fb.status_code == 303 and get_fb.headers["location"] == "/"


def test_google_auth_and_per_user_isolation(tmp_path: Path) -> None:
    def _fake_verifier(cred: str, _cid: str) -> dict[str, str]:
        if cred == "tok-admin":
            return {"email": "admin@example.com", "name": "Admin"}
        if cred == "tok-member":
            return {"email": "member@example.com", "name": "Member"}
        return {"email": "stranger@example.com", "name": "Stranger"}

    app = create_app(settings=_make_settings(tmp_path), google_verifier=_fake_verifier)
    c_admin = TestClient(app)
    c_member = TestClient(app)
    c_stranger = TestClient(app)

    assert c_stranger.post("/api/auth/google", json={"credential": "tok-stranger"}).status_code == 403
    assert c_admin.post("/api/auth/google", json={"credential": "tok-admin"}).status_code == 200
    assert c_member.post("/api/auth/google", json={"credential": "tok-member"}).status_code == 200

    p = c_admin.post(
        "/api/places",
        json={"name": "Peppa's Jerk Chicken", "city": "New York", "area": "Brooklyn", "neighborhood": "Flatbush"},
    ).json()["place"]
    assert len(c_admin.get("/api/places").json()["places"]) == 1
    assert c_member.get("/api/places").json()["places"] == []
    assert c_member.get(f"/api/places/{p['id']}").status_code == 404


# ── Places CRUD, 3-Level Geo, Near Me, Ratings & Repeat Visits ───────────────


def test_places_geo_near_me_and_visit_log(tmp_path: Path) -> None:
    client = TestClient(create_app(settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com")))

    # Save Home Metro & Taste preferences
    pref_res = client.patch(
        "/api/preferences",
        json={
            "home_city": "New York",
            "home_area": "Brooklyn",
            "favorite_areas": ["Flatbush", "Prospect Heights"],
            "taste_notes": "Love no-frills Caribbean spots and indie cinemas.",
        },
    ).json()
    assert pref_res["ok"] is True
    assert pref_res["preferences"]["home_city"] == "New York"

    # Create two places in Brooklyn + one in Tokyo
    p1 = client.post(
        "/api/places",
        json={
            "name": "Peppa's Jerk Chicken",
            "category": "Restaurant",
            "tags": ["Jamaican", "Casual"],
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Flatbush",
            "lat": 40.6542,
            "lng": -73.9595,
            "price_level": "$",
            "recommended_by": "Alex",
        },
    ).json()["place"]

    p2 = client.post(
        "/api/places",
        json={
            "name": "Olmsted",
            "category": "Restaurant",
            "tags": ["Seasonal", "Date night"],
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Prospect Heights",
            "lat": 40.6771,
            "lng": -73.9687,
            "price_level": "$$$",
        },
    ).json()["place"]

    client.post(
        "/api/places",
        json={
            "name": "Fuunji",
            "category": "Restaurant",
            "tags": ["Ramen"],
            "city": "Tokyo",
            "area": "Shinjuku",
            "neighborhood": "Yoyogi",
            "lat": 35.6878,
            "lng": 139.6994,
        },
    )

    # 3-level geography filters
    assert len(client.get("/api/places", params={"city": "New York", "area": "Brooklyn"}).json()["places"]) == 2
    nb_only = client.get("/api/places", params={"city": "New York", "area": "Brooklyn", "neighborhood": "Flatbush"}).json()["places"]
    assert [p["name"] for p in nb_only] == ["Peppa's Jerk Chicken"]
    assert len(client.get("/api/places", params={"tag": "Jamaican"}).json()["places"]) == 1

    # Near Me distance sorting near Prospect Heights (Olmsted should be closer than Peppa's; Tokyo excluded by radius)
    near = client.get(
        "/api/places",
        params={"lat": 40.6775, "lng": -73.9685, "radius_miles": 5.0},
    ).json()["places"]
    assert [p["id"] for p in near] == [p2["id"], p1["id"]]
    assert near[0]["distance_miles"] < near[1]["distance_miles"]

    # Repeat visits + Picks rating
    v1 = client.post(
        f"/api/places/{p1['id']}/visits",
        json={"visited_on": "2026-04-10", "notes": "Jerk chicken + festival", "rating": "Great"},
    ).json()
    assert v1["place"]["status"] == "visited"
    assert v1["place"]["rating"] == "Great"
    assert v1["place"]["visit_count"] == 1

    v2 = client.post(
        f"/api/places/{p1['id']}/visits",
        json={"visited_on": "2026-05-02", "notes": "Oxtail was incredible"},
    ).json()
    assert v2["place"]["visit_count"] == 2
    assert v2["place"]["last_visited_at"] == "2026-05-02"
    assert len(v2["place"]["visits"]) == 2

    # Delete one visit
    after_del = client.delete(f"/api/places/{p1['id']}/visits/{v1['visit']['id']}").json()["place"]
    assert after_del["visit_count"] == 1
    assert len(after_del["visits"]) == 1


# ── Events Lifecycle, Closing Soon, Wrap-Up, Venue Linking & .ics ────────────


def test_events_runs_wrapup_venue_linking_and_ics(tmp_path: Path) -> None:
    client = TestClient(create_app(settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com")))

    # Create a saved Place (Brooklyn Museum)
    museum = client.post(
        "/api/places",
        json={
            "name": "Brooklyn Museum",
            "category": "Museum & Art",
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Prospect Heights",
            "lat": 40.6712,
            "lng": -73.9636,
        },
    ).json()["place"]

    # Multi-day exhibit auto-links to Brooklyn Museum by venue name and flags closing_soon
    exhibit = client.post(
        "/api/events",
        json={
            "title": "Caribbean Modernism",
            "category": "Exhibit & Art",
            "venue_name": "Brooklyn Museum",
            "city": "New York",
            "start_date": "2026-03-01",
            "end_date": "2026-05-10",
            "cost_note": "$20 suggested",
        },
    ).json()["event"]
    assert exhibit["place_id"] == museum["id"]
    assert exhibit["linked_place"]["name"] == "Brooklyn Museum"

    # Past event triggers needs_wrapup on /api/now
    past_ev = client.post(
        "/api/events",
        json={
            "title": "Late Night Jazz Set",
            "category": "Concert & Music",
            "venue_name": "Small Basement Club",
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Crown Heights",
            "start_date": "2026-04-20",
            "start_time": "21:00",
        },
    ).json()["event"]
    assert past_ev["place_id"] == ""

    # Check Now dashboard as of 2026-05-01
    now_data = client.get("/api/now", params={"today": "2026-05-01"}).json()
    assert [e["id"] for e in now_data["closing_soon"]] == [exhibit["id"]]
    assert [e["id"] for e in now_data["needs_wrapup"]] == [past_ev["id"]]

    # 1-click Save Venue from standalone event
    with patch("app.main.verify_place_candidate", side_effect=lambda c, **_: {**c, "verified": False}):
        sv = client.post(f"/api/events/{past_ev['id']}/save-venue").json()
    assert sv["ok"] is True
    assert sv["place"]["name"] == "Small Basement Club"
    assert sv["event"]["place_id"] == sv["place"]["id"]

    # Wrap-up event as Attended + Great removes it from needs_wrapup
    client.patch(
        f"/api/events/{past_ev['id']}",
        json={"status": "attended", "rating": "Great", "wrapup_dismissed": True},
    )
    now_after = client.get("/api/now", params={"today": "2026-05-01"}).json()
    assert now_after["needs_wrapup"] == []

    # RFC 5545 .ics export for both multi-day VALUE=DATE and single-day timed event
    ics_multi = client.get(f"/api/events/{exhibit['id']}/ics")
    assert ics_multi.status_code == 200
    assert "text/calendar" in ics_multi.headers["content-type"]
    assert "DTSTART;VALUE=DATE:20260301" in ics_multi.text
    assert "DTEND;VALUE=DATE:20260511" in ics_multi.text  # RFC 5545 exclusive DTEND

    ics_timed = generate_event_ics(past_ev)
    assert "DTSTART:20260420T210000" in ics_timed
    assert "DTEND:20260420T230000" in ics_timed


# ── Google Places API (New) Field Masks, Address Parsing & OSM Fallback ──────


def test_google_places_verification_and_field_masks() -> None:
    city, area, nb = parse_google_address_components(
        [
            {"longText": "Crown Heights", "types": ["neighborhood", "political"]},
            {"longText": "Brooklyn", "types": ["sublocality_level_1", "sublocality", "political"]},
            {"longText": "New York", "types": ["locality", "political"]},
        ]
    )
    assert (city, area, nb) == ("New York", "Brooklyn", "Crown Heights")

    captured_headers: dict[str, str] = {}

    class _MockSession:
        def post(self, url: str, headers: dict[str, str], json: dict[str, Any], timeout: float) -> _DummyResp:
            captured_headers.update(headers)
            if "places:autocomplete" in url:
                return _DummyResp(
                    {
                        "suggestions": [
                            {
                                "placePrediction": {
                                    "placeId": "ChIJ123",
                                    "structuredFormat": {
                                        "mainText": {"text": "Peppa's Jerk Chicken"},
                                        "secondaryText": {"text": "Flatbush, Brooklyn, NY"},
                                    },
                                }
                            }
                        ]
                    }
                )
            return _DummyResp(
                {
                    "places": [
                        {
                            "id": "ChIJ123",
                            "displayName": {"text": "Peppa's Jerk Chicken"},
                            "formattedAddress": "738 Flatbush Ave, Brooklyn, NY 11226",
                            "addressComponents": [
                                {"longText": "Flatbush", "types": ["neighborhood"]},
                                {"longText": "Brooklyn", "types": ["sublocality_level_1"]},
                                {"longText": "New York", "types": ["locality"]},
                            ],
                            "location": {"latitude": 40.6542, "longitude": -73.9595},
                            "googleMapsUri": "https://maps.google.com/?cid=123",
                            "businessStatus": "OPERATIONAL",
                            "priceLevel": "PRICE_LEVEL_INEXPENSIVE",
                            "primaryTypeDisplayName": {"text": "Caribbean Restaurant"},
                        }
                    ]
                }
            )

    sess = _MockSession()
    sug = autocomplete_places("Peppa", api_key="fake-places-key", city_hint="New York", session=sess)
    assert len(sug) == 1 and sug[0]["google_place_id"] == "ChIJ123"

    verified = verify_place_candidate(
        {"name": "Peppa's Jerk Chicken", "city": "New York", "area": "Brooklyn"},
        api_key="fake-places-key",
        session=sess,
    )
    assert verified["verified"] is True
    assert verified["verification_source"] == "google_places"
    assert verified["area"] == "Brooklyn"
    assert verified["neighborhood"] == "Flatbush"
    assert verified["price_level"] == "$"
    assert verified["business_status"] == "open"
    assert captured_headers.get("X-Goog-FieldMask") == SEARCH_FIELD_MASK
    assert "reviews" not in DETAILS_FIELD_MASK  # Stay strictly in Essentials/Pro tier


# ── Discover Places & Saved-First + Grounded Live Web Events ─────────────────


def test_discover_places_filters_closed_and_dedupes(tmp_path: Path) -> None:
    client = TestClient(
        create_app(
            settings=_make_settings(
                tmp_path,
                dev_bypass_email="admin@example.com",
                google_places_api_key="fake-places-key",
            )
        )
    )
    # Already visited spot should be excluded from discovery
    client.post("/api/places", json={"name": "Already Visited Spot", "city": "New York", "status": "visited", "rating": "Great"})

    fake_gemini = (
        {
            "round_title": "Brooklyn Jamaican Counter Spots",
            "places": [
                {
                    "name": "Already Visited Spot",
                    "category": "Restaurant",
                    "tags": ["Jamaican"],
                    "city": "New York",
                    "area": "Brooklyn",
                    "neighborhood": "Flatbush",
                    "description": "Duplicate test",
                    "why_it_fits": "Duplicate",
                    "vibe_tags": ["Casual"],
                },
                {
                    "name": "Shuttered Spot",
                    "category": "Restaurant",
                    "tags": ["Jamaican"],
                    "city": "New York",
                    "area": "Brooklyn",
                    "neighborhood": "Flatbush",
                    "description": "Closed test",
                    "why_it_fits": "Closed",
                    "vibe_tags": ["Casual"],
                },
                {
                    "name": "Fisherman's Cove",
                    "category": "Restaurant",
                    "tags": ["Jamaican", "Takeout"],
                    "city": "New York",
                    "area": "Brooklyn",
                    "neighborhood": "Crown Heights",
                    "description": "Dependable jerk chicken and patties.",
                    "why_it_fits": "Matches your Great Caribbean counter anchors.",
                    "vibe_tags": ["No-frills", "Spicy"],
                },
            ],
            "refinement_chips": ["Sit-down dinner", "Closer to Flatbush"],
        },
        {"input_tokens": 100, "output_tokens": 150, "cached_tokens": 0},
    )

    def _fake_verify_batch(cands: list[dict[str, Any]], **_kwargs: Any) -> list[dict[str, Any]]:
        out = []
        for c in cands:
            if c["name"] == "Shuttered Spot":
                out.append({**c, "verified": True, "business_status": "permanently_closed"})
            else:
                out.append(
                    {
                        **c,
                        "verified": True,
                        "verification_source": "google_places",
                        "google_place_id": "gpid_fc",
                        "business_status": "open",
                        "lat": 40.669,
                        "lng": -73.942,
                    }
                )
        return out

    with (
        patch("app.radar_ai.extract_structured_json_with_usage", return_value=fake_gemini),
        patch("app.radar_ai.verify_place_candidates_parallel", side_effect=_fake_verify_batch),
    ):
        res = client.post(
            "/api/discover",
            json={"kind": "place", "query": "Good Jamaican restaurants in Brooklyn", "area": "Brooklyn"},
        ).json()

    assert res["ok"] is True
    assert [i["name"] for i in res["items"]] == ["Fisherman's Cove"]
    assert res["refinement_chips"] == ["Sit-down dinner", "Closer to Flatbush"]
    assert len(client.get("/api/discover/history", params={"kind": "place"}).json()["history"]) == 1


def test_discover_events_saved_first_and_live_web_grounding(tmp_path: Path) -> None:
    client = TestClient(create_app(settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com")))
    client.post(
        "/api/events",
        json={
            "title": "Prospect Park Jazz Night",
            "category": "Concert & Music",
            "city": "New York",
            "area": "Brooklyn",
            "start_date": "2026-06-15",
        },
    )

    # Saved-first mode makes zero Gemini web calls
    saved_only = client.post(
        "/api/discover",
        json={"kind": "event", "query": "Jazz", "live_web": False, "today": "2026-06-01"},
    ).json()
    assert saved_only["live_web"] is False
    assert [e["title"] for e in saved_only["saved_matches"]] == ["Prospect Park Jazz Night"]
    assert saved_only["items"] == []

    # Explicit live web mode uses Gemini Search grounding
    fake_grounded = (
        {
            "round_title": "Brooklyn June Jazz",
            "events": [
                {
                    "title": "Summer Jazz at Fort Greene",
                    "category": "Concert & Music",
                    "tags": ["Jazz", "Free"],
                    "venue_name": "Fort Greene Park",
                    "city": "New York",
                    "area": "Brooklyn",
                    "neighborhood": "Fort Greene",
                    "start_date": "2026-06-21",
                    "cost_note": "Free",
                    "info_url": "https://example.org/jazz",
                    "description": "Outdoor quartet set.",
                    "why_it_fits": "Fits your love for outdoor jazz.",
                }
            ],
            "refinement_chips": ["Late night sets"],
        },
        [{"title": "Fort Greene Park Events", "url": "https://example.org/jazz"}],
        {"input_tokens": 120, "output_tokens": 180, "cached_tokens": 0},
    )
    with patch("app.radar_ai._call_gemini_search_grounded_json", return_value=fake_grounded):
        live = client.post(
            "/api/discover",
            json={"kind": "event", "query": "Jazz", "location": "Brooklyn", "today": "2026-06-01"},
        ).json()
    assert live["live_web"] is True
    assert len(live["saved_matches"]) == 1
    assert [e["title"] for e in live["items"]] == ["Summer Jazz at Fort Greene"]
    assert live["sources"][0]["url"] == "https://example.org/jazz"

    # Grounding redirect resolver unwraps vertex proxy links and drops 404s
    class _MockGroundingSession:
        def get(self, url: str, **_kwargs: Any) -> Any:
            class _R:
                def __init__(self, status_code: int, loc: str = "") -> None:
                    self.status_code = status_code
                    self.headers = {"Location": loc} if loc else {}

            if "good-token" in url:
                return _R(302, "https://www.alminerech.com/exhibitions/james-turrell")
            return _R(404)

    resolved_good = resolve_grounding_redirect_url(
        "https://vertexaisearch.cloud.google.com/grounding-api-redirect/good-token",
        session=_MockGroundingSession(),
    )
    assert resolved_good == "https://www.alminerech.com/exhibitions/james-turrell"
    resolved_bad = resolve_grounding_redirect_url(
        "https://vertexaisearch.cloud.google.com/grounding-api-redirect/expired-token",
        session=_MockGroundingSession(),
    )
    assert resolved_bad == ""


# ── AI Scout Streaming, Post-Stream Proposal Verification & 10s Undo ─────────


def test_advisor_stream_post_verification_apply_and_10s_undo(tmp_path: Path) -> None:
    app = create_app(
        settings=_make_settings(
            tmp_path,
            dev_bypass_email="admin@example.com",
            google_places_api_key="fake-places-key",
        )
    )
    seen: dict[str, Any] = {}

    async def _fake_stream_turn(**kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        seen.update(kwargs)
        yield {"type": "text_delta", "text": "Try Peppa's in Flatbush!"}
        yield {
            "type": "done",
            "clean_text": "Try Peppa's in Flatbush!",
            "proposals": [
                {
                    "id": "prop_peppas",
                    "title": "Save Peppa's Jerk Chicken",
                    "action": "save_place",
                    "summary": "Save Peppa's Jerk Chicken to Want to Go.",
                    "payload": {
                        "name": "Peppa's Jerk Chicken",
                        "category": "Restaurant",
                        "tags": ["Jamaican"],
                        "city": "New York",
                        "area": "Brooklyn",
                        "neighborhood": "Flatbush",
                    },
                }
            ],
            "steps": [],
            "model": "gemini-helium",
        }

    app.state.runner.stream_turn = _fake_stream_turn
    client = TestClient(app)

    def _fake_verify(cands: list[dict[str, Any]], **_kwargs: Any) -> list[dict[str, Any]]:
        return [
            {
                **cands[0],
                "verified": True,
                "verification_source": "google_places",
                "google_place_id": "gpid_peppas",
                "address": "738 Flatbush Ave, Brooklyn, NY",
                "lat": 40.6542,
                "lng": -73.9595,
                "google_maps_url": "https://maps.google.com/?cid=peppas",
                "business_status": "open",
            }
        ]

    with patch("app.proposals.verify_place_candidates_parallel", side_effect=_fake_verify):
        stream_resp = client.post("/api/advisor/stream", json={"message": "Good Jamaican food in Brooklyn?"})

    assert stream_resp.status_code == 200
    assert "gpid_peppas" in stream_resp.text
    assert "Verifying proposed places with Google Places" in stream_resp.text
    assert seen["user_id"] == "admin@example.com"
    assert (Path(seen["workspace_dir"]) / "radar_context.json").is_file()

    # Apply the auto-verified proposal
    applied = client.post("/api/advisor/apply-proposal", json={"proposal_id": "prop_peppas"}).json()
    assert applied["ok"] is True and applied["undoable"] is True
    saved_places = client.get("/api/places").json()["places"]
    assert len(saved_places) == 1
    assert saved_places[0]["google_place_id"] == "gpid_peppas"

    # Undo within 10s removes it cleanly
    undone = client.post("/api/advisor/proposals/prop_peppas/undo", json={}).json()
    assert undone["ok"] is True
    assert client.get("/api/places").json()["places"] == []


def test_advisor_missing_thread_404_creates_zero_phantom_rows(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com"))
    client = TestClient(app)

    assert app.state.db.list_threads("admin@example.com") == []
    assert client.get("/api/advisor/threads/thr_missing/messages").status_code == 404
    assert client.get("/api/advisor/threads/thr_missing").status_code == 404
    assert app.state.db.list_threads("admin@example.com") == []


# ── Loopback Internal Bridge (/internal/context) ─────────────────────────────


def test_internal_context_bridge_security_and_envelope(tmp_path: Path) -> None:
    client = TestClient(create_app(settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com")))
    client.post("/api/places", json={"name": "Spot A", "city": "New York", "area": "Brooklyn", "status": "want"})
    client.post(
        "/api/events",
        json={"title": "Show B", "city": "New York", "start_date": "2026-07-04", "status": "ticketed"},
    )

    # Missing or bad token rejected
    assert client.get("/internal/context", params={"email": "admin@example.com"}).status_code == 403
    assert (
        client.get(
            "/internal/context",
            params={"email": "admin@example.com"},
            headers={"X-Internal-Context-Token": "wrong"},
        ).status_code
        == 403
    )
    # Proxied header rejected even with valid token
    assert (
        client.get(
            "/internal/context",
            params={"email": "admin@example.com"},
            headers={"X-Internal-Context-Token": "bridge-secret-token-for-tests", "X-Forwarded-For": "1.2.3.4"},
        ).status_code
        == 403
    )

    # Valid loopback bridge request returns canonical v1 envelope
    ok_res = client.get(
        "/internal/context",
        params={"email": "admin@example.com", "today": "2026-07-01"},
        headers={"X-Internal-Context-Token": "bridge-secret-token-for-tests"},
    )
    assert ok_res.status_code == 200
    env = ok_res.json()
    assert env["schema_version"] == 1
    assert env["app_key"] == "radar"
    assert env["found"] is True
    assert len(env["data"]["upcoming_events"]) == 1
    assert "New York" in env["data"]["places_by_city"]

    # Unknown user returns found=False
    unknown = client.get(
        "/internal/context",
        params={"email": "nobody@example.com"},
        headers={"X-Internal-Context-Token": "bridge-secret-token-for-tests"},
    ).json()
    assert unknown["found"] is False


# ── Mobile Precise Nearby Visitable Chooser ──────────────────────────────────


def test_nearby_visitable_places_filters_commercial_and_annotates_saved(tmp_path: Path) -> None:
    captured: dict[str, Any] = {}

    class _MockNearbySession:
        def post(self, url: str, headers: dict[str, str], json: dict[str, Any], timeout: float) -> _DummyResp:
            captured["url"] = url
            captured["headers"] = headers
            captured["body"] = json
            return _DummyResp(
                {
                    "places": [
                        {
                            "id": "gpid_bank",
                            "displayName": {"text": "Mega Commercial Bank"},
                            "formattedAddress": "100 Flatbush Ave",
                            "location": {"latitude": 40.65421, "longitude": -73.95951},
                            "businessStatus": "OPERATIONAL",
                            "primaryType": "bank",
                            "primaryTypeDisplayName": {"text": "Bank"},
                        },
                        {
                            "id": "gpid_closed",
                            "displayName": {"text": "Closed Cafe"},
                            "formattedAddress": "102 Flatbush Ave",
                            "location": {"latitude": 40.65422, "longitude": -73.95952},
                            "businessStatus": "CLOSED_PERMANENTLY",
                            "primaryType": "cafe",
                            "primaryTypeDisplayName": {"text": "Cafe"},
                        },
                        {
                            "id": "gpid_peppas",
                            "displayName": {"text": "Peppa's Jerk Chicken"},
                            "formattedAddress": "738 Flatbush Ave, Brooklyn, NY",
                            "addressComponents": [
                                {"longText": "Flatbush", "types": ["neighborhood"]},
                                {"longText": "Brooklyn", "types": ["sublocality_level_1"]},
                                {"longText": "New York", "types": ["locality"]},
                            ],
                            "location": {"latitude": 40.65425, "longitude": -73.95955},
                            "businessStatus": "OPERATIONAL",
                            "primaryType": "restaurant",
                            "primaryTypeDisplayName": {"text": "Caribbean Restaurant"},
                            "priceLevel": "PRICE_LEVEL_INEXPENSIVE",
                        },
                        {
                            "id": "gpid_park",
                            "displayName": {"text": "Prospect Park"},
                            "formattedAddress": "Brooklyn, NY",
                            "location": {"latitude": 40.6552, "longitude": -73.9610},
                            "businessStatus": "OPERATIONAL",
                            "primaryType": "park",
                            "primaryTypeDisplayName": {"text": "Park"},
                        },
                    ]
                }
            )

    spots, source = search_nearby_visitable_places(
        40.6542,
        -73.9595,
        radius_m=150,
        api_key="fake-places-key",
        session=_MockNearbySession(),
    )
    assert source == "google_places"
    assert "places:searchNearby" in captured["url"]
    assert captured["body"]["rankPreference"] == "DISTANCE"
    assert "restaurant" in captured["body"]["includedTypes"]
    assert "museum" in captured["body"]["includedTypes"]
    assert "park" in captured["body"]["includedTypes"]
    assert set(captured["body"]["includedTypes"]) == set(NEARBY_VISITABLE_TYPES)
    assert set(captured["body"]["excludedPrimaryTypes"]) == set(NEARBY_EXCLUDED_PRIMARY_TYPES)
    assert "bank" in NEARBY_EXCLUDED_PRIMARY_TYPES
    assert [s["name"] for s in spots] == ["Peppa's Jerk Chicken", "Prospect Park"]
    assert spots[0]["distance_meters"] < spots[1]["distance_meters"]

    # Endpoint cross-references already-saved places cleanly
    client = TestClient(
        create_app(
            settings=_make_settings(
                tmp_path,
                dev_bypass_email="admin@example.com",
                google_places_api_key="fake-places-key",
            )
        )
    )
    saved = client.post(
        "/api/places",
        json={
            "name": "Peppa's Jerk Chicken",
            "google_place_id": "gpid_peppas",
            "city": "New York",
            "status": "visited",
            "rating": "Great",
        },
    ).json()["place"]

    with patch("app.main.search_nearby_visitable_places", return_value=(spots, "google_places")):
        res = client.get("/api/places/nearby", params={"lat": 40.6542, "lng": -73.9595}).json()
    assert res["ok"] is True
    assert res["radius_m"] == 75.0
    assert res["places"][0]["already_saved"] is True
    assert res["places"][0]["saved_place_id"] == saved["id"]
    assert res["places"][0]["saved_rating"] == "Great"
    assert res["places"][1]["already_saved"] is False

    # UI shell uses topbar mode switch, single + Add modal (with mobile My Location), Edit modal, Option B Discover area chips + Location modal
    html = client.get("/").text
    assert 'id="mode-switch"' in html
    assert 'id="add-dialog"' in html
    assert 'id="add-source-toggle"' in html
    assert 'id="add-file"' in html
    assert 'id="edit-dialog"' in html
    assert 'id="discover-area-chips"' in html
    assert 'id="location-dialog"' in html
    assert 'id="place-notes-toggle-btn"' in html
    assert 'id="visit-toggle-btn"' in html
    assert 'id="event-detail-dialog"' in html
    assert 'id="event-notes-toggle-btn"' in html
    assert 'id="edit-description-input"' in html
    assert 'id="discover-hero-sub"' not in html
    assert 'id="discover-category-select"' not in html
    assert 'id="discover-categories-section"' not in html
    assert 'id="quick-capture-card"' not in html
    assert 'id="capture-dialog"' not in html
    assert 'id="near-me-radius"' not in html
    assert 'id="discover-live-web"' not in html
    assert 'id="taste-dialog"' not in html
    assert 'id="topbar-taste-btn"' not in html

    # Zero-cost reverse-geocode resolves neighborhood + borough cleanly for Choose Location modal
    class _MockRevSession:
        def get(self, _url: str, **_kwargs: Any) -> _DummyResp:
            return _DummyResp(
                {
                    "address": {
                        "neighbourhood": "Flatbush",
                        "borough": "Brooklyn",
                        "city": "New York",
                        "state": "New York",
                    }
                }
            )

    resolved = reverse_geocode_area(40.6542, -73.9595, session=_MockRevSession())
    assert resolved["label"] == "Flatbush, Brooklyn"
    assert resolved["city"] == "New York"
    with patch("app.main.reverse_geocode_area", return_value=resolved):
        rg = client.get("/api/places/reverse-geocode", params={"lat": 40.6542, "lng": -73.9595}).json()
    assert rg["ok"] is True and rg["label"] == "Flatbush, Brooklyn"


# ── One-Step Multimodal Quick-Add & Zero-API-Cost 5-Mile Now Dashboard ──────


def test_quick_add_multimodal_and_now_5mi_default(tmp_path: Path) -> None:
    client = TestClient(create_app(settings=_make_settings(tmp_path, dev_bypass_email="admin@example.com")))

    fake_place_extract = (
        {
            "entity_type": "place",
            "name": "Peppa's Jerk Chicken",
            "category": "Restaurant",
            "tags": ["Jamaican", "Casual"],
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Flatbush",
            "description": "No-frills Flatbush counter famous for smoky jerk chicken, oxtail, and sweet festival.",
            "notes": "Order jerk chicken with rice & peas",
        },
        {"input_tokens": 80, "output_tokens": 90, "cached_tokens": 0},
    )
    fake_verified = {
        "name": "Peppa's Jerk Chicken",
        "city": "New York",
        "area": "Brooklyn",
        "neighborhood": "Flatbush",
        "address": "738 Flatbush Ave, Brooklyn, NY",
        "lat": 40.6542,
        "lng": -73.9595,
        "google_place_id": "gpid_peppas",
        "business_status": "open",
        "verified": True,
        "verification_source": "google_places",
    }

    png_1x1 = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00"
        b"\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    with (
        patch("app.main.extract_structured_json_with_usage", autospec=True, return_value=fake_place_extract),
        patch("app.radar_ai.verify_place_candidate", return_value=fake_verified),
    ):
        qa_place = client.post(
            "/api/quick-add",
            data={"entity_hint": "auto", "status": "visited", "rating": "Great", "query": "Peppa's Flatbush"},
            files={"file": ("flyer.png", png_1x1, "image/png")},
        )
    assert qa_place.status_code == 200
    qp_data = qa_place.json()
    assert qp_data["ok"] is True
    assert qp_data["entity_type"] == "place"
    assert qp_data["place"]["name"] == "Peppa's Jerk Chicken"
    assert qp_data["place"]["status"] == "visited"
    assert qp_data["place"]["rating"] == "Great"
    assert "smoky jerk chicken" in qp_data["place"]["description"]
    assert qp_data["place"]["visit_count"] == 0
    assert qp_data["place"]["visits"] == []
    assert qp_data["place"]["last_visited_at"] == ""

    # Add a Want-to-Go place within 5 miles and a far-away Tokyo place
    want_close = client.post(
        "/api/places",
        json={
            "name": "Olmsted",
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Prospect Heights",
            "lat": 40.6771,
            "lng": -73.9687,
            "status": "want",
        },
    ).json()["place"]
    client.post(
        "/api/places",
        json={
            "name": "Fuunji",
            "city": "Tokyo",
            "lat": 35.6878,
            "lng": 139.6994,
            "status": "want",
        },
    )

    # /api/now defaults to 5-mile local SQLite Haversine filter (zero external API calls) + recent_want_places
    now_res = client.get("/api/now", params={"lat": 40.6775, "lng": -73.9685, "today": "2026-06-01"}).json()
    nearby_names = [p["name"] for p in now_res["nearby_places"]]
    assert nearby_names == ["Olmsted", "Peppa's Jerk Chicken"]
    assert "Fuunji" not in nearby_names
    assert any(p["id"] == want_close["id"] for p in now_res["recent_want_places"])

    # Quick-add for an Event auto-maps visited -> attended
    fake_event_extract = (
        {
            "entity_type": "event",
            "name": "Brooklyn Jazz Showcase",
            "category": "Concert & Music",
            "venue_name": "Prospect Park Bandshell",
            "city": "New York",
            "area": "Brooklyn",
            "start_date": "2026-06-18",
        },
        {"input_tokens": 70, "output_tokens": 80, "cached_tokens": 0},
    )
    with patch("app.main.extract_structured_json_with_usage", autospec=True, return_value=fake_event_extract):
        qa_ev = client.post(
            "/api/quick-add",
            json={"entity_hint": "event", "status": "visited", "rating": "Good", "query": "Brooklyn Jazz Showcase"},
        )
    assert qa_ev.status_code == 200
    ev_data = qa_ev.json()
    assert ev_data["entity_type"] == "event"
    assert ev_data["event"]["status"] == "attended"
    assert ev_data["event"]["rating"] == "Good"

    # Google Maps short link resolver expands maps.app.goo.gl safely and skips non-Google hosts
    class _MockRedirectResp:
        def __init__(self, status_code: int, location: str = "") -> None:
            self.status_code = status_code
            self.headers = {"Location": location} if location else {}

    class _MockRedirectSession:
        def get(self, url: str, **_kwargs: Any) -> _MockRedirectResp:
            if "maps.app.goo.gl/abc" in url:
                return _MockRedirectResp(302, "https://www.google.com/maps/place/Peppa%27s+Jerk+Chicken/@40.6542,-73.9595")
            return _MockRedirectResp(200)

    expanded = expand_google_maps_short_links(
        "Check this out https://maps.app.goo.gl/abc",
        session=_MockRedirectSession(),
    )
    assert "Peppa%27s+Jerk+Chicken" in expanded
    untouched = expand_google_maps_short_links("https://evil.example.com/maps", session=_MockRedirectSession())
    assert untouched == "https://evil.example.com/maps"


def test_extract_usage_budget_recording_and_oversized_upload_413(tmp_path: Path) -> None:
    settings = _make_settings(
        tmp_path,
        dev_bypass_email="admin@example.com",
        app_monthly_token_limit=500,
    )
    app = create_app(settings=settings)
    client = TestClient(app)

    fake_extract = (
        {
            "entity_type": "place",
            "name": "Balthazar",
            "category": "Restaurant",
            "city": "New York",
            "area": "Manhattan",
            "neighborhood": "SoHo",
        },
        {"input_tokens": 300, "output_tokens": 250, "cached_tokens": 0, "total_tokens": 550},
    )
    with patch("toolbox_core.gemini_extract.extract_structured_json_with_usage", return_value=fake_extract) as mock_ext:
        first = client.post("/api/extract", json={"text": "Balthazar in SoHo"})
        assert first.status_code == 200
        assert mock_ext.call_count == 1

        # Usage was recorded; second call exceeds app_monthly_token_limit (550 >= 500) -> 429 before calling Gemini!
        usage = app.state.db.get_monthly_usage("admin@example.com")
        assert usage["total_tokens"] == 550

        blocked = client.post("/api/extract", json={"text": "Another spot"})
        assert blocked.status_code == 429
        assert mock_ext.call_count == 1

    # Oversized multipart upload to /api/quick-add returns 413 cleanly
    oversized = client.post(
        "/api/quick-add",
        headers={
            "Content-Type": "multipart/form-data; boundary=----tbcap",
            "Content-Length": str(100 * 1024 * 1024),
        },
        content=b"",
    )
    assert oversized.status_code == 413


# ── Unified Settings, Suite Sync, Default Radius, Full Export & Web Push ─────


def test_unified_settings_suite_sync_radius_usage_and_export(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, dev_bypass_email="admin@example.com")
    app = create_app(settings=settings)
    seen_stream: dict[str, Any] = {}

    async def _fake_stream(**kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        seen_stream.update(kwargs)
        yield {"type": "done", "clean_text": "Scouted.", "proposals": [], "steps": [], "model": kwargs.get("model", "")}

    app.state.runner.stream_turn = _fake_stream
    client = TestClient(app)

    # 1. GET /api/suite/settings exposes schema, ai_notes, push, bridge, usage, export, admin
    st = client.get("/api/suite/settings")
    assert st.status_code == 200
    data = st.json()
    assert data["app"]["key"] == "radar"
    assert [f["key"] for f in data["app"]["schema"]] == ["default_radius_miles"]
    assert data["app"]["values"]["default_radius_miles"] == 5
    assert data["app"]["ai_notes"]["supported"] is True
    assert data["push"]["supported"] is True
    assert data["push"]["slots"][0]["id"] == "daily"
    assert data["push"]["slots"][0]["label"] == "Radar Events & Deadlines"
    assert data["push"]["slots"][0]["supports_skip_if_done"] is False
    assert data["push"]["slots"][0]["url"] == "/#tab=now"
    assert data["bridges"]["provides"] == [{"name": "radar_context", "active": True}]
    assert data["data_actions"]["exports"][0]["url"] == "/api/export?format=json"
    assert data["data_actions"]["print"] is True
    assert data["usage"]["supported"] is True
    assert data["admin"]["custom_prompt"]["editable"] is True

    # 2. Tier-1 Suite settings update syncs home_city & home_area into Radar + forwards ai_tier & suite_ai_notes
    patch_suite = client.patch(
        "/api/suite/settings",
        json={
            "home_city": "Seattle",
            "home_area": "Capitol Hill",
            "timezone_mode": "pinned",
            "timezone": "America/Los_Angeles",
            "ai_tier": "fast",
            "suite_ai_notes": "Prefer walkable neighborhoods.",
        },
    )
    assert patch_suite.status_code == 200
    boot = client.get("/api/bootstrap").json()
    assert boot["suite_prefs"]["home_city"] == "Seattle"
    assert boot["preferences"]["home_city"] == "Seattle"
    assert boot["preferences"]["home_area"] == "Capitol Hill"
    assert client.get("/api/facets").json()["home_city"] == "Seattle"

    # Mirror reverse direction: PATCH /api/preferences updates suite_prefs too
    client.patch("/api/preferences", json={"home_city": "Portland", "home_area": "Alberta"})
    assert app.state.suite_prefs_db.get_prefs("admin@example.com")["home_city"] == "Portland"
    assert app.state.suite_prefs_db.get_prefs("admin@example.com")["home_area"] == "Alberta"

    # Fallback when Radar user_preferences is blank for a separate user
    app.state.suite_prefs_db.update_prefs("member@example.com", {"home_city": "Boston", "home_area": "Back Bay"})
    mem_prefs = app.state.db.get_preferences("member@example.com")
    assert mem_prefs["home_city"] == "Boston" and mem_prefs["home_area"] == "Back Bay"

    # 3. App settings update persists default_radius_miles & taste_notes and affects /api/now default radius
    patch_app = client.patch(
        "/api/suite/app-settings",
        json={
            "values": {"default_radius_miles": 1.0},
            "ai_notes": "Love espresso bars and indie bookshops.",
        },
    )
    assert patch_app.status_code == 200
    assert patch_app.json()["values"]["default_radius_miles"] == 1
    assert patch_app.json()["ai_notes"] == "Love espresso bars and indie bookshops."
    assert client.get("/api/bootstrap").json()["preferences"]["default_radius_miles"] == 1.0
    assert client.get("/api/bootstrap").json()["preferences"]["taste_notes"] == "Love espresso bars and indie bookshops."

    # Place 0.1 mi away vs place ~2.0 mi away -> default /api/now (no radius_miles param) respects 1.0 mi setting!
    client.post(
        "/api/places",
        json={"name": "Close Cafe", "city": "Portland", "lat": 45.5589, "lng": -122.6485, "status": "want"},
    )
    client.post(
        "/api/places",
        json={"name": "Farther Spot", "city": "Portland", "lat": 45.5231, "lng": -122.6765, "status": "want"},
    )
    now_default = client.get("/api/now", params={"lat": 45.5590, "lng": -122.6486}).json()
    assert [p["name"] for p in now_default["nearby_places"]] == ["Close Cafe"]

    # 4. Advisor receives suite_ai_notes and fast tier without crashing proxy
    sr = client.post("/api/advisor/stream", json={"message": "What's nearby?"})
    assert sr.status_code == 200
    assert seen_stream.get("user_suite_notes") == "Prefer walkable neighborhoods."
    assert "helium" in str(seen_stream.get("model") or "")

    # 5. Usage endpoint & admin custom prompt boundary
    app.state.db.record_usage("admin@example.com", workflow="discover_places", model="gemini-helium", input_tokens=200, output_tokens=100)
    u_admin = client.get("/api/usage")
    assert u_admin.status_code == 200
    assert u_admin.json()["me"]["total_tokens"] == 300
    assert u_admin.json()["app"]["by_user"][0]["email"] == "admin@example.com"
    assert client.get("/api/usage?format=csv").status_code == 200
    assert client.put("/api/suite/admin/custom-prompt", json={"content": "Prefer local spots."}).status_code == 200

    mem_client = TestClient(create_app(settings=_make_settings(tmp_path, dev_bypass_email="member@example.com")))
    assert mem_client.get("/api/suite/settings").json()["admin"] is None
    assert mem_client.get("/api/usage").json()["app"] is None
    assert mem_client.get("/api/usage?format=csv").status_code == 403
    assert mem_client.put("/api/suite/admin/custom-prompt", json={"content": "nope"}).status_code == 403

    # 6. Full JSON export includes places (with visits), events, preferences & taste_summary
    place_id = client.get("/api/places").json()["places"][0]["id"]
    client.post(f"/api/places/{place_id}/visits", json={"visited_on": "2026-06-10", "notes": "Great espresso", "rating": "Great"})
    client.post("/api/events", json={"title": "Summer Print Fair", "start_date": "2026-07-12", "city": "Portland"})

    exp = client.get("/api/export?format=json")
    assert exp.status_code == 200
    assert 'filename="radar-export.json"' in (exp.headers.get("content-disposition") or "")
    exp_body = exp.json()
    assert exp_body["user_email"] == "admin@example.com"
    assert exp_body["preferences"]["taste_notes"] == "Love espresso bars and indie bookshops."
    assert len(exp_body["places"]) == 2
    assert any(p.get("visits") for p in exp_body["places"])
    assert len(exp_body["events"]) == 1
    assert "taste_summary" in exp_body
    assert client.get("/api/export?format=xml").status_code == 400


def test_radar_web_push_subscribe_daily_summary_and_suite_resync(tmp_path: Path) -> None:
    from datetime import UTC, datetime, timedelta

    sync_calls: list[dict[str, Any]] = []
    summary_calls: list[dict[str, Any]] = []
    test_calls: list[dict[str, Any]] = []

    class _FakePushClient:
        configured = True

        def sync_subscription(self, **kwargs: Any) -> dict[str, Any]:
            sync_calls.append(kwargs)
            return {"ok": True}

        def delete_subscription(self, **_kwargs: Any) -> None:
            return None

        def list_active_sub_ids(self, **_kwargs: Any) -> set[str] | None:
            return None

        def update_daily_summary_safe(self, **kwargs: Any) -> bool:
            summary_calls.append(kwargs)
            return True

        def send_test(self, **kwargs: Any) -> dict[str, Any]:
            test_calls.append(kwargs)
            return {"ok": True, "results": []}

    settings = _make_settings(
        tmp_path,
        dev_bypass_email="admin@example.com",
        push_api_token="fake-push-token",
        vapid_public_key="fake-vapid-pub",
    )
    app = create_app(settings=settings, push_client=_FakePushClient())
    with TestClient(app) as client:
        # Subscribe device
        sub = client.post(
            "/api/push/subscribe",
            json={
                "endpoint": "https://push.example.test/sub/abc123",
                "p256dh": "key_p256dh",
                "auth": "key_auth",
                "device_label": "Desktop Browser",
            },
            headers={"X-Timezone": "America/New_York"},
        )
        assert sub.status_code == 200
        assert sub.json()["synced"] is True
        assert len(sync_calls) == 1
        assert sync_calls[0]["timezone"] == "America/New_York"
        assert sync_calls[0]["reminders"][0]["id"] == "daily"
        assert sync_calls[0]["reminders"][0]["skip_if_done"] is False
        assert sync_calls[0]["reminders"][0]["url"] == "/#tab=now"

        # Add an event with a ticket deadline tomorrow -> triggers coalesced daily-summary update!
        today_dt = datetime.now(UTC).date()
        tomorrow_iso = (today_dt + timedelta(days=1)).isoformat()
        next_week_iso = (today_dt + timedelta(days=6)).isoformat()
        ev = client.post(
            "/api/events",
            json={
                "title": "Rooftop Film Night",
                "start_date": next_week_iso,
                "ticket_deadline": tomorrow_iso,
                "status": "want",
            },
            headers={"X-Timezone": "UTC"},
        )
        assert ev.status_code == 200
        app.state.push_dispatcher.flush(timeout=5.0)
        assert len(summary_calls) >= 1
        assert summary_calls[-1]["slot"] == "daily"
        assert "Rooftop Film Night" in summary_calls[-1]["body"]

        # Suite settings change (pinned TZ + quiet hours) resyncs Worker KV immediately
        patch_suite = client.patch(
            "/api/suite/settings",
            json={
                "timezone_mode": "pinned",
                "timezone": "America/Chicago",
                "quiet_hours_start": "22:00",
                "quiet_hours_end": "07:00",
            },
        )
        assert patch_suite.status_code == 200
        assert len(sync_calls) == 2
        assert sync_calls[-1]["timezone"] == "America/Chicago"
        assert sync_calls[-1]["quiet_hours_start"] == "22:00"
        assert sync_calls[-1]["quiet_hours_end"] == "07:00"

        # Test push delivers live summary payload
        t_res = client.post("/api/push/test", json={})
        assert t_res.status_code == 200
        assert len(test_calls) == 1
        assert test_calls[0]["title"] == "Radar Events & Deadlines"
        assert "Rooftop Film Night" in test_calls[0]["body"]
        assert test_calls[0]["url"] == "/#tab=now"


