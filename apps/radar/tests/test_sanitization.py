"""Server & client URL sanitization regression tests for Radar."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.db import RadarDB
from app.main import create_app
from app.places_verify import (
    _normalize_google_place_obj,
    search_nearby_visitable_places,
    verify_place_candidate,
)

APP_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_DIR.parents[1]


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
        "member_emails": frozenset(),
        "allowlist_file": None,
        "wake_origin": "",
        "base_domain": "",
        "dev_bypass_email": "admin@example.com",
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

    def json(self) -> Any:
        return self._payload


class _DummySession:
    def __init__(self, *, post_payload: Any = None, get_payload: Any = None) -> None:
        self._post_payload = post_payload
        self._get_payload = get_payload

    def post(self, *_args: Any, **_kwargs: Any) -> _DummyResp:
        return _DummyResp(self._post_payload)

    def get(self, *_args: Any, **_kwargs: Any) -> _DummyResp:
        return _DummyResp(self._get_payload)


def test_places_verify_sanitizes_google_and_osm_urls() -> None:
    # Google Places payload with javascript: and data: URIs
    norm = _normalize_google_place_obj(
        {
            "id": "gpid_xss",
            "displayName": {"text": "Corner Coffee"},
            "formattedAddress": "123 Main St, Brooklyn, NY",
            "googleMapsUri": "javascript:alert(1)",
            "websiteUri": "data:text/html,<script>alert(1)</script>",
            "location": {"latitude": 40.67, "longitude": -73.96},
        }
    )
    assert norm["website_url"] == ""
    assert norm["google_maps_url"].startswith("https://www.google.com/maps/search/?api=1&query=")

    # verify_place_candidate strips unsafe URLs even when candidate passed them in and stays unverified
    unverified = verify_place_candidate(
        {
            "name": "Mystery Spot",
            "city": "New York",
            "website_url": "javascript:alert(2)",
            "google_maps_url": "data:text/html,evil",
        },
        api_key="",
        session=_DummySession(get_payload=[]),
    )
    assert unverified["website_url"] == ""
    assert unverified["google_maps_url"].startswith("https://www.google.com/maps/search/?api=1&query=")

    # Overpass OSM fallback strips malicious website tags and falls back to safe contact:website
    osm_payload = {
        "elements": [
            {
                "lat": 40.671,
                "lon": -73.963,
                "tags": {
                    "name": "Unsafe Cafe",
                    "amenity": "cafe",
                    "website": "javascript:alert(1)",
                },
            },
            {
                "lat": 40.672,
                "lon": -73.964,
                "tags": {
                    "name": "Fallback Cafe",
                    "amenity": "cafe",
                    "website": "data:text/html,<svg onload=alert(1)>",
                    "contact:website": "https://fallback-cafe.example.org/menu",
                },
            },
            {
                "lat": 40.673,
                "lon": -73.965,
                "tags": {
                    "name": "Authority Confusion Cafe",
                    "amenity": "cafe",
                    "website": "https://evil.example\\@good.example/",
                },
            },
        ]
    }
    spots, source = search_nearby_visitable_places(
        40.671,
        -73.963,
        api_key="",
        session=_DummySession(post_payload=osm_payload),
    )
    assert source == "osm"
    by_name = {s["name"]: s for s in spots}
    assert by_name["Unsafe Cafe"]["website_url"] == ""
    assert by_name["Fallback Cafe"]["website_url"] == "https://fallback-cafe.example.org/menu"
    assert by_name["Authority Confusion Cafe"]["website_url"] == ""
    for spot in spots:
        assert spot["google_maps_url"].startswith("https://www.google.com/maps/search/")


def test_radar_route_boundaries_strip_unsafe_urls_to_empty(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings)
    client = TestClient(app)

    # 1. POST /api/places & PATCH /api/places/{id}
    created = client.post(
        "/api/places",
        json={
            "name": "Unsafe Place",
            "city": "New York",
            "website_url": "javascript:alert(1)",
            "google_maps_url": "data:text/html,<script>alert(1)</script>",
        },
    )
    assert created.status_code == 200
    place = created.json()["place"]
    assert place["website_url"] == ""
    assert place["google_maps_url"] == ""

    patched = client.patch(
        f"/api/places/{place['id']}",
        json={
            "website_url": "javascript:alert(2)",
            "google_maps_url": "file:///etc/passwd",
        },
    )
    assert patched.status_code == 200
    assert patched.json()["place"]["website_url"] == ""
    assert patched.json()["place"]["google_maps_url"] == ""

    # Valid https URLs are accepted
    ok_patch = client.patch(
        f"/api/places/{place['id']}",
        json={
            "website_url": "https://safe-place.example.org",
            "google_maps_url": "https://maps.google.com/?cid=123",
        },
    )
    assert ok_patch.status_code == 200
    assert ok_patch.json()["place"]["website_url"] == "https://safe-place.example.org"
    assert ok_patch.json()["place"]["google_maps_url"] == "https://maps.google.com/?cid=123"

    # 2. POST /api/places/{id}/verify & GET /api/places/nearby strip unsafe hook URLs
    bad_verify = {
        "verified": True,
        "verification_source": "google_places",
        "website_url": "javascript:alert(3)",
        "google_maps_url": "data:text/html,bad",
    }
    with patch("app.main.verify_place_candidate", return_value=bad_verify):
        vres = client.post(f"/api/places/{place['id']}/verify")
    assert vres.status_code == 200
    assert vres.json()["place"]["website_url"] == "https://safe-place.example.org"
    assert vres.json()["place"]["google_maps_url"] == "https://maps.google.com/?cid=123"

    bad_spots = [
        {
            "name": "Nearby Evil",
            "city": "New York",
            "website_url": "javascript:alert(4)",
            "google_maps_url": "data:text/html,nope",
        }
    ]
    with patch("app.main.search_nearby_visitable_places", return_value=(bad_spots, "osm")):
        nres = client.get("/api/places/nearby", params={"lat": 40.67, "lng": -73.96})
    assert nres.status_code == 200
    assert nres.json()["places"][0]["website_url"] == ""
    assert nres.json()["places"][0]["google_maps_url"] == ""

    # 3. POST /api/events, PATCH /api/events/{id}, and save-venue
    ev_created = client.post(
        "/api/events",
        json={
            "title": "Gallery Opening",
            "venue_name": "Safe Venue",
            "city": "New York",
            "start_date": "2026-07-01",
            "ticket_url": "javascript:alert(5)",
            "info_url": "data:text/html,<script>x</script>",
        },
    )
    assert ev_created.status_code == 200
    ev = ev_created.json()["event"]
    assert ev["ticket_url"] == ""
    assert ev["info_url"] == ""

    ev_patched = client.patch(
        f"/api/events/{ev['id']}",
        json={
            "ticket_url": "vbscript:alert(6)",
            "info_url": "javascript:void(0)",
        },
    )
    assert ev_patched.status_code == 200
    assert ev_patched.json()["event"]["ticket_url"] == ""
    assert ev_patched.json()["event"]["info_url"] == ""

    with patch(
        "app.main.verify_place_candidate",
        return_value={
            "name": "Safe Venue",
            "city": "New York",
            "google_maps_url": "javascript:alert(7)",
            "website_url": "data:text/html,bad",
            "verified": True,
        },
    ):
        sv = client.post(f"/api/events/{ev['id']}/save-venue")
    assert sv.status_code == 200
    assert sv.json()["place"]["google_maps_url"] == ""
    assert sv.json()["place"]["website_url"] == ""

    # 4. POST /api/discover strips unsafe website_url/google_maps_url/ticket_url/info_url/event_url/source_url & sources
    fake_discover_events = {
        "ok": True,
        "kind": "event",
        "live_web": True,
        "title": "Test Events",
        "saved_matches": [],
        "items": [
            {
                "title": "Unsafe Event",
                "ticket_url": "javascript:alert(1)",
                "info_url": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/token",
                "event_url": "data:text/html,boom",
                "source_url": "javascript:alert(2)",
            },
            {
                "title": "Safe Event",
                "ticket_url": "https://tickets.example.org/show",
                "info_url": "https://museum.example.org/show",
                "event_url": "https://museum.example.org/event",
                "source_url": "https://museum.example.org/source",
            },
        ],
        "sources": [
            {"title": "Bad JS", "url": "javascript:alert(1)"},
            {"title": "Bad Vertex", "url": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/abc"},
            {"title": "Good Source", "url": "https://museum.example.org/show"},
        ],
        "refinement_chips": [],
    }
    with patch("app.main.discover_events", return_value=fake_discover_events):
        dres = client.post("/api/discover", json={"kind": "event", "query": "art", "live_web": True})
    assert dres.status_code == 200
    djson = dres.json()
    assert djson["items"][0]["ticket_url"] == ""
    assert djson["items"][0]["info_url"] == ""
    assert djson["items"][0]["event_url"] == ""
    assert djson["items"][0]["source_url"] == ""
    assert djson["items"][1]["ticket_url"] == "https://tickets.example.org/show"
    assert djson["items"][1]["event_url"] == "https://museum.example.org/event"
    assert djson["sources"] == [{"title": "Good Source", "url": "https://museum.example.org/show"}]

    fake_discover_places = {
        "ok": True,
        "kind": "place",
        "title": "Test Places",
        "items": [
            {
                "name": "Bad Place",
                "website_url": "data:text/html,<script>1</script>",
                "google_maps_url": "javascript:alert(1)",
                "source_url": "javascript:alert(2)",
            }
        ],
        "refinement_chips": [],
    }
    with patch("app.main.discover_places", return_value=fake_discover_places):
        pres = client.post("/api/discover", json={"kind": "place", "query": "coffee"})
    assert pres.status_code == 200
    pitem = pres.json()["items"][0]
    assert pitem["website_url"] == ""
    assert pitem["google_maps_url"] == ""
    assert pitem["source_url"] == ""

    # 5. Defense-in-depth on legacy dirty DB rows at GET & ICS response boundaries
    db = RadarDB(settings.db_path)
    with db.connect() as conn:
        conn.execute(
            "UPDATE places SET website_url = ?, google_maps_url = ? WHERE id = ?",
            ("javascript:alert(9)", "data:text/html,dirty", place["id"]),
        )
        conn.execute(
            "UPDATE events SET ticket_url = ?, info_url = ? WHERE id = ?",
            ("javascript:alert(10)", "data:text/html,dirty2", ev["id"]),
        )

    got_place = client.get(f"/api/places/{place['id']}").json()["place"]
    assert got_place["website_url"] == ""
    assert got_place["google_maps_url"] == ""

    got_event = client.get(f"/api/events/{ev['id']}").json()["event"]
    assert got_event["ticket_url"] == ""
    assert got_event["info_url"] == ""

    ics_resp = client.get(f"/api/events/{ev['id']}/ics")
    assert ics_resp.status_code == 200
    assert "javascript:" not in ics_resp.text.lower()
    assert "data:text/html" not in ics_resp.text.lower()


def test_radar_client_url_sanitization_in_node() -> None:
    if not shutil.which("node"):
        if os.environ.get("TOOLBOX_CI_STRICT", "").strip().lower() in {"1", "true", "yes"}:
            pytest.fail("Node is required for Radar client sanitization tests under TOOLBOX_CI_STRICT=1")
        pytest.skip("Node is required for Radar client sanitization tests")

    dom_uri = (APP_DIR / "app" / "static" / "js" / "dom.js").as_uri()
    discover_uri = (APP_DIR / "app" / "static" / "js" / "views" / "discover.js").as_uri()
    place_detail_uri = (APP_DIR / "app" / "static" / "js" / "modals" / "place_detail.js").as_uri()
    advisor_uri = (APP_DIR / "app" / "static" / "js" / "advisor.js").as_uri()
    state_uri = (APP_DIR / "app" / "static" / "js" / "state.js").as_uri()
    ui_entry_uri = (
        REPO_ROOT / "packages" / "toolbox-core" / "toolbox_core" / "ui" / "static" / "ui.js"
    ).as_uri()
    loader_src = (
        "export async function resolve(specifier, context, nextResolve) {"
        f'  if (specifier === "toolbox-ui") return {{ shortCircuit: true, url: {json.dumps(ui_entry_uri)} }};'
        "  return nextResolve(specifier, context);"
        "}"
    )
    loader_url = "data:text/javascript," + loader_src.replace("%", "%25").replace("#", "%23")

    script = f"""
import assert from "node:assert/strict";
import {{ register }} from "node:module";

register({json.dumps(loader_url)});

function makeEl(tag = "div", id = "") {{
  const attrs = new Map();
  const el = {{
    id,
    tagName: tag.toUpperCase(),
    className: "",
    textContent: "",
    value: "",
    href: "",
    target: "",
    rel: "",
    hidden: false,
    disabled: false,
    open: false,
    dataset: {{}},
    children: [],
    style: {{ setProperty() {{}}, removeProperty() {{}} }},
    classList: {{
      _set: new Set(),
      add(c) {{ this._set.add(c); }},
      remove(c) {{ this._set.delete(c); }},
      contains(c) {{ return this._set.has(c); }},
      toggle(c, f) {{ if (f === undefined) {{ if (this._set.has(c)) this._set.delete(c); else this._set.add(c); }} else if (f) this._set.add(c); else this._set.delete(c); }},
    }},
    setAttribute(k, v) {{ attrs.set(k, String(v)); }},
    setAttributeNS(_ns, k, v) {{ attrs.set(k, String(v)); }},
    getAttribute(k) {{ return attrs.get(k) ?? null; }},
    removeAttribute(k) {{ attrs.delete(k); }},
    append(...nodes) {{
      for (const n of nodes) {{
        if (n && typeof n === "object") n.parentNode = el;
        el.children.push(n);
      }}
    }},
    replaceChildren(...nodes) {{
      el.children = [];
      el.append(...nodes);
    }},
    remove() {{}},
    addEventListener() {{}},
    removeEventListener() {{}},
    showModal() {{ el.open = true; }},
    close() {{ el.open = false; }},
    findAllByTag(t) {{
      const out = [];
      const target = t.toUpperCase();
      const walk = (n) => {{
        if (!n || typeof n !== "object") return;
        if (n.tagName === target) out.push(n);
        for (const c of n.children || []) walk(c);
      }};
      walk(el);
      return out;
    }},
  }};
  return el;
}}

const byId = new Map();
for (const id of [
  "discover-home",
  "discover-results-view",
  "discover-pivot-bar",
  "discover-refinement-chips",
  "discover-results-grid",
  "discover-saved-events-section",
  "discover-saved-events-list",
  "discover-sources-wrap",
  "discover-sources-list",
  "discover-results-title",
  "place-detail-dialog",
  "place-detail-title",
  "place-detail-sub",
  "place-detail-meta",
  "place-detail-links",
  "place-detail-rating-row",
  "place-notes-display",
  "place-notes-form",
  "place-notes-input",
  "place-notes-toggle-label",
  "place-detail-events-section",
  "place-detail-events-list",
  "place-detail-visit-count",
  "place-visit-form",
  "visit-date-input",
  "visit-notes-input",
  "place-visits-list",
  "place-detail-edit-btn",
  "place-detail-delete-btn",
  "advisor-messages",
]) {{
  byId.set(id, makeEl("div", id));
}}

globalThis.document = {{
  getElementById: (id) => byId.get(id) ?? null,
  createElement: (tag) => makeEl(tag),
  createElementNS: (_ns, tag) => makeEl(tag),
  createTextNode: (t) => String(t),
  querySelector: () => null,
  querySelectorAll: () => [],
  body: makeEl("body"),
  documentElement: makeEl("html"),
  addEventListener: () => {{}},
  removeEventListener: () => {{}},
}};
globalThis.window = {{
  location: {{ origin: "http://127.0.0.1:8210" }},
  matchMedia: () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }}),
  addEventListener: () => {{}},
  removeEventListener: () => {{}},
  requestAnimationFrame: (fn) => {{ fn(); return 1; }},
  cancelAnimationFrame: () => {{}},
  setTimeout: () => 1,
  clearTimeout: () => {{}},
  setInterval: () => 1,
  clearInterval: () => {{}},
}};
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};
globalThis.CSS = {{ supports: () => false }};

const {{ safeExternalEventUrl, googleMapsFallbackUrl }} = await import({json.dumps(dom_uri)});
const {{ renderDiscoverResult }} = await import({json.dumps(discover_uri)});
const {{ openPlaceDetailDialog }} = await import({json.dumps(place_detail_uri)});
const {{ renderAdvisorMessages }} = await import({json.dumps(advisor_uri)});
const {{ state }} = await import({json.dumps(state_uri)});

// 1. dom.js helpers
assert.equal(safeExternalEventUrl("javascript:alert(1)"), "");
assert.equal(safeExternalEventUrl("data:text/html,<script>alert(1)</script>"), "");
assert.equal(safeExternalEventUrl("//evil.example/path"), "");
assert.equal(safeExternalEventUrl("https://vertexaisearch.cloud.google.com/grounding-api-redirect/tok"), "");
assert.equal(safeExternalEventUrl("https://sub.vertexaisearch.cloud.google.com/x"), "");
assert.equal(safeExternalEventUrl("https://example.org/tickets"), "https://example.org/tickets");

// googleMapsFallbackUrl NEVER returns raw unsafe google_maps_url
assert.equal(
  googleMapsFallbackUrl({{ google_maps_url: "javascript:alert(1)", name: "Cafe", city: "NYC" }}),
  "https://www.google.com/maps/search/?api=1&query=Cafe%20NYC",
);
assert.equal(googleMapsFallbackUrl({{ google_maps_url: "javascript:alert(1)" }}), "");
assert.equal(
  googleMapsFallbackUrl({{ google_maps_url: "data:text/html,evil" }}),
  "",
);
assert.equal(
  googleMapsFallbackUrl({{ google_maps_url: "https://maps.google.com/?cid=42" }}),
  "https://maps.google.com/?cid=42",
);

// 2. views/discover.js place cards sanitize maps & website URLs
state.discoverResult = {{
  ok: true,
  kind: "place",
  title: "Spots",
  refinement_chips: [],
  items: [
    {{
      name: "Malicious Spot",
      city: "New York",
      google_maps_url: "javascript:alert(1)",
      website_url: "javascript:alert(2)",
      verified: true,
    }},
    {{
      name: "Safe Spot",
      city: "New York",
      google_maps_url: "https://maps.google.com/?cid=99",
      website_url: "https://safe.example.org/",
      verified: true,
    }},
  ],
}};
renderDiscoverResult();
const discoverAnchors = byId.get("discover-results-grid").findAllByTag("a");
assert.ok(discoverAnchors.length >= 2);
for (const a of discoverAnchors) {{
  assert.match(a.href, /^https?:\\/\\//, `Unsafe discover href rendered: ${{a.href}}`);
}}
// Malicious website link was omitted; safe website link was included
assert.equal(discoverAnchors.filter((a) => a.href === "https://safe.example.org/").length, 1);
assert.equal(discoverAnchors.length, 3); // 1 fallback Maps + 1 safe Maps + 1 safe Website

// 3. modals/place_detail.js sanitizes maps & website URLs
globalThis.fetch = async () =>
  Response.json({{
    ok: true,
    place: {{
      id: "pl_1",
      name: "Detail Spot",
      city: "Brooklyn",
      google_maps_url: "data:text/html,<script>1</script>",
      website_url: "javascript:alert(3)",
      status: "want",
      rating: "",
      visits: [],
    }},
    events: [],
  }});
await openPlaceDetailDialog("pl_1");
const detailAnchors = byId.get("place-detail-links").findAllByTag("a");
assert.equal(detailAnchors.length, 1);
assert.equal(detailAnchors[0].href, "https://www.google.com/maps/search/?api=1&query=Detail%20Spot%20Brooklyn");

// 4. advisor.js sanitizes proposal verification google_maps_url
state.advisorMessages = [
  {{
    role: "assistant",
    content: "Check these out.",
    proposals: [
      {{
        id: "p_bad",
        action: "save_place",
        title: "Bad Verify Link",
        status: "pending",
        verification: {{ verified: true, source: "google_places", google_maps_url: "javascript:alert(4)" }},
      }},
      {{
        id: "p_good",
        action: "save_place",
        title: "Good Verify Link",
        status: "pending",
        verification: {{ verified: true, source: "google_places", google_maps_url: "https://maps.google.com/?cid=7" }},
      }},
    ],
  }},
];
renderAdvisorMessages();
const advisorAnchors = byId.get("advisor-messages").findAllByTag("a");
assert.equal(advisorAnchors.length, 1);
assert.equal(advisorAnchors[0].href, "https://maps.google.com/?cid=7");
"""

    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"Radar client sanitization test failed:\n{res.stderr}\n{res.stdout}"
