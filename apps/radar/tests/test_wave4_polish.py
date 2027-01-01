"""Unit, API, and Node runtime tests for Wave 4 Radar polish (POLISH-RADAR-1, 2, 3)."""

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
from app.main import create_app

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
        "member_emails": frozenset({"member@example.com"}),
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


def test_polish_radar_1_autocomplete_details_extract_and_manual_create(tmp_path: Path) -> None:
    # 1. With Google Places API key configured
    app_gp = create_app(
        settings=_make_settings(
            tmp_path / "gp",
            google_places_api_key="fake-places-key",
        )
    )
    client_gp = TestClient(app_gp)

    fake_suggestions = [
        {
            "source": "google_places",
            "google_place_id": "ChIJ_peppas",
            "name": "Peppa's Jerk Chicken",
            "subtitle": "Flatbush, Brooklyn, NY",
            "label": "Peppa's Jerk Chicken — Flatbush, Brooklyn, NY",
        }
    ]
    fake_details = {
        "verified": True,
        "verification_source": "google_places",
        "google_place_id": "ChIJ_peppas",
        "name": "Peppa's Jerk Chicken",
        "address": "738 Flatbush Ave, Brooklyn, NY 11226",
        "city": "New York",
        "area": "Brooklyn",
        "neighborhood": "Flatbush",
        "lat": 40.6542,
        "lng": -73.9595,
        "google_maps_url": "https://maps.google.com/?cid=123",
        "website_url": "https://peppas.example.org",
        "business_status": "open",
        "price_level": "$",
        "suggested_category": "Restaurant",
    }

    with patch("app.main.autocomplete_places", return_value=fake_suggestions):
        ac_res = client_gp.get("/api/places/autocomplete", params={"q": "Peppa", "city": "New York"})
    assert ac_res.status_code == 200
    ac_body = ac_res.json()
    assert ac_body["ok"] is True
    assert ac_body["google_places_configured"] is True
    assert ac_body["suggestions"][0]["google_place_id"] == "ChIJ_peppas"

    with patch("app.main.get_place_details", return_value=fake_details):
        det_res = client_gp.get("/api/places/google-details", params={"place_id": "ChIJ_peppas"})
    assert det_res.status_code == 200
    assert det_res.json()["details"]["neighborhood"] == "Flatbush"
    assert det_res.json()["details"]["price_level"] == "$"

    # 2. Without Google Places API key: autocomplete degrades to OSM, google-details returns 503
    app_no_gp = create_app(settings=_make_settings(tmp_path / "nogp", google_places_api_key=""))
    client_no_gp = TestClient(app_no_gp)

    fake_osm = [
        {
            "source": "osm",
            "google_place_id": "",
            "name": "Prospect Park",
            "subtitle": "Brooklyn, New York",
            "label": "Prospect Park, Brooklyn, New York",
            "resolved": {
                "verified": True,
                "verification_source": "osm",
                "name": "Prospect Park",
                "address": "Prospect Park, Brooklyn, NY",
                "city": "New York",
                "area": "Brooklyn",
                "neighborhood": "Park Slope",
                "lat": 40.6602,
                "lng": -73.969,
                "google_maps_url": "https://www.google.com/maps/search/?api=1&query=Prospect+Park",
                "website_url": "",
                "business_status": "unknown",
                "price_level": "",
            },
        }
    ]
    with patch("app.main.autocomplete_places", return_value=fake_osm):
        osm_res = client_no_gp.get("/api/places/autocomplete", params={"q": "Prospect Park"})
    assert osm_res.status_code == 200
    assert osm_res.json()["google_places_configured"] is False
    assert osm_res.json()["suggestions"][0]["resolved"]["neighborhood"] == "Park Slope"
    assert client_no_gp.get("/api/places/google-details", params={"place_id": "ChIJ_any"}).status_code == 503

    # 3. POST /api/extract returns structured fields for review without saving to DB
    fake_extract = (
        {
            "entity_type": "event",
            "name": "Brooklyn Film Series",
            "category": "Film & Theater",
            "venue_name": "Nitehawk Cinema",
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Park Slope",
            "start_date": "2026-07-10",
            "start_time": "19:30",
            "cost_note": "$18",
            "recommended_by": "Maya",
            "description": "Retro 35mm summer screenings.",
            "notes": "Book balcony seats early.",
        },
        {"input_tokens": 50, "output_tokens": 70, "cached_tokens": 0},
    )
    with (
        patch("toolbox_core.gemini_extract.extract_structured_json_with_usage", return_value=fake_extract),
        patch("app.radar_ai.verify_place_candidate", side_effect=lambda c, **_: {**c, "verified": False}),
    ):
        ext_res = client_no_gp.post("/api/extract", json={"text": "Brooklyn Film Series at Nitehawk"})
    assert ext_res.status_code == 200
    ext_fields = ext_res.json()["fields"]
    assert ext_fields["entity_type"] == "event"
    assert ext_fields["name"] == "Brooklyn Film Series"
    assert ext_fields["recommended_by"] == "Maya"
    assert client_no_gp.get("/api/events", params={"window": "all"}).json()["events"] == []

    # 4. Manual create persists pass_reason & last_visited_at with zero external calls
    created_passed = client_no_gp.post(
        "/api/places",
        json={
            "name": "Loud Rooftop Bar",
            "category": "Bar & Nightlife",
            "city": "New York",
            "status": "passed",
            "pass_reason": "Too crowded and pricey",
            "source": "manual",
            "verify": False,
        },
    ).json()["place"]
    assert created_passed["pass_reason"] == "Too crowded and pricey"

    created_visited = client_no_gp.post(
        "/api/places",
        json={
            "name": "Corner Bakery",
            "category": "Cafe & Bakery",
            "city": "New York",
            "status": "visited",
            "rating": "Great",
            "last_visited_at": "2026-05-09",
            "source": "manual",
            "verify": False,
        },
    ).json()["place"]
    assert created_visited["last_visited_at"] == "2026-05-09"

    # 5. HTML shell & SW precache include new Polish surfaces & sources.js
    html = client_no_gp.get("/").text
    for marker in (
        'id="add-manual-pane"',
        'id="add-place-search-input"',
        'role="combobox"',
        'id="add-place-suggestions"',
        'role="listbox"',
        'id="add-extract-btn"',
        'id="events-neighborhood-select"',
        'id="events-rating-pills"',
        'id="events-tag-chips"',
        'id="place-pass-reason-form"',
        'id="edit-pass-reason-input"',
        'id="edit-last-visited-input"',
        'id="discover-sources-index-section"',
        'id="discover-sources-table"',
        'id="mode-events-wrapup"',
        'data-event-detail-status="missed"',
    ):
        assert marker in html, f"Expected {marker} in Radar HTML shell"
    assert 'id="nb-sources-strip"' not in html
    assert 'data-source-filter="place"' not in html
    assert 'data-source-filter="event"' not in html

    sw_text = client_no_gp.get("/sw.js").text
    assert "js/views/sources.js" in sw_text


def test_polish_radar_2_metadata_and_event_filter_facets(tmp_path: Path) -> None:
    client = TestClient(create_app(settings=_make_settings(tmp_path)))

    # Place pass_reason search & PATCH update + last_visited_at PATCH update
    pl = client.post(
        "/api/places",
        json={
            "name": "Velvet Lounge",
            "category": "Bar & Nightlife",
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Williamsburg",
            "status": "passed",
            "pass_reason": "Cover charge too steep",
        },
    ).json()["place"]

    q_match = client.get("/api/places", params={"status": "all", "q": "cover charge"}).json()["places"]
    assert [p["id"] for p in q_match] == [pl["id"]]

    patched = client.patch(
        f"/api/places/{pl['id']}",
        json={"status": "visited", "pass_reason": "", "last_visited_at": "2026-06-03", "rating": "Good"},
    ).json()["place"]
    assert patched["pass_reason"] == ""
    assert patched["last_visited_at"] == "2026-06-03"
    assert patched["rating"] == "Good"

    # Seed diverse events across neighborhoods, tags, and ratings
    ev1 = client.post(
        "/api/events",
        json={
            "title": "Prospect Ceramic Fair",
            "category": "Festival & Market",
            "tags": ["Ceramics", "Outdoor"],
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Prospect Heights",
            "start_date": "2026-05-05",
            "status": "attended",
            "rating": "Great",
            "recommended_by": "Maya",
        },
    ).json()["event"]

    ev2 = client.post(
        "/api/events",
        json={
            "title": "DUMBO Photo Night",
            "category": "Exhibit & Art",
            "tags": ["Photography", "Outdoor"],
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "DUMBO",
            "start_date": "2026-05-20",
            "status": "want",
            "recommended_by": "Eater NY",
        },
    ).json()["event"]

    ev3 = client.post(
        "/api/events",
        json={
            "title": "Cobble Hill Chamber Trio",
            "category": "Concert & Music",
            "tags": ["Classical"],
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Cobble Hill",
            "start_date": "2026-05-02",
            "status": "attended",
            "rating": "Meh",
            "recommended_by": "Maya",
        },
    ).json()["event"]

    facets = client.get("/api/facets").json()
    assert {"Ceramics", "Outdoor", "Photography", "Classical"} <= set(facets["event_tags"])
    assert "DUMBO" in facets["neighborhoods_by_scope"]["new york|brooklyn"]

    by_nb = client.get(
        "/api/events",
        params={"window": "all", "neighborhood": "DUMBO", "today": "2026-05-11"},
    ).json()["events"]
    assert [e["id"] for e in by_nb] == [ev2["id"]]

    by_tag = client.get(
        "/api/events",
        params={"window": "all", "tag": "Outdoor", "today": "2026-05-11"},
    ).json()["events"]
    assert {e["id"] for e in by_tag} == {ev1["id"], ev2["id"]}

    by_rating = client.get(
        "/api/events",
        params={"window": "all", "rating": "Great", "today": "2026-05-11"},
    ).json()["events"]
    assert [e["id"] for e in by_rating] == [ev1["id"]]

    combined = client.get(
        "/api/events",
        params={"window": "all", "neighborhood": "Cobble Hill", "tag": "Classical", "rating": "Meh", "today": "2026-05-11"},
    ).json()["events"]
    assert [e["id"] for e in combined] == [ev3["id"]]


def test_polish_radar_3_source_hit_rate_index_and_isolation(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    client = TestClient(app)

    # Maya: 2 Great places + 1 Good event => 3/3 = 100% hit rate, 67% great rate
    client.post(
        "/api/places",
        json={"name": "Peppa's", "city": "New York", "status": "visited", "rating": "Great", "recommended_by": "Maya"},
    )
    client.post(
        "/api/places",
        json={"name": "Olmsted", "city": "New York", "status": "visited", "rating": "Great", "recommended_by": "maya"},
    )
    client.post(
        "/api/places",
        json={"name": "Next Spot", "city": "New York", "status": "want", "recommended_by": "Maya"},
    )
    client.post(
        "/api/events",
        json={"title": "Jazz Trio", "city": "New York", "status": "attended", "rating": "Good", "recommended_by": "Maya"},
    )

    # Eater NY: 1 Great + 1 Meh + 1 Bad => 1/3 = 33% hit rate (case-merged with "eater ny")
    client.post(
        "/api/places",
        json={"name": "Bistro A", "city": "New York", "status": "visited", "rating": "Great", "recommended_by": "Eater NY"},
    )
    client.post(
        "/api/places",
        json={"name": "Hype Spot B", "city": "New York", "status": "visited", "rating": "Meh", "recommended_by": "eater ny"},
    )
    client.post(
        "/api/places",
        json={"name": "Tourist Trap C", "city": "New York", "status": "visited", "rating": "Bad", "recommended_by": "Eater NY"},
    )

    # Unrated Friend: 2 want places, 0 rated -> hit_rate_pct None, sorted after rated
    client.post(
        "/api/places",
        json={"name": "Bakery X", "city": "New York", "status": "want", "recommended_by": "Sam"},
    )
    client.post(
        "/api/places",
        json={"name": "Cafe Y", "city": "New York", "status": "want", "recommended_by": "Sam"},
    )

    taste = client.get("/api/taste").json()
    sources = taste["source_hit_rates"]
    assert [s["source"] for s in sources] == ["Maya", "Eater NY", "Sam"]

    maya = sources[0]
    assert maya["total_saved"] == 4
    assert maya["places_count"] == 3
    assert maya["events_count"] == 1
    assert maya["want_count"] == 1
    assert maya["rated_count"] == 3
    assert maya["great_count"] == 2
    assert maya["good_count"] == 1
    assert maya["hit_count"] == 3
    assert maya["hit_rate_pct"] == 100
    assert maya["great_rate_pct"] == 67
    assert maya["places_great"] == 2
    assert maya["events_good"] == 1
    assert maya["sample_hits"][:2] == ["Olmsted", "Peppa's"]

    eater = sources[1]
    assert eater["rated_count"] == 3
    assert eater["great_count"] == 1
    assert eater["meh_count"] == 1
    assert eater["bad_count"] == 1
    assert eater["hit_rate_pct"] == 33

    sam = sources[2]
    assert sam["rated_count"] == 0
    assert sam["hit_rate_pct"] is None
    assert sam["want_count"] == 2

    # Exact normalized recommended_by query filtering on /api/places and /api/events
    maya_places = client.get("/api/places", params={"status": "all", "recommended_by": "MAYA"}).json()["places"]
    assert len(maya_places) == 3
    assert client.get("/api/places", params={"status": "all", "recommended_by": "May"}).json()["places"] == []

    maya_events = client.get("/api/events", params={"window": "all", "recommended_by": "maya"}).json()["events"]
    assert [e["title"] for e in maya_events] == ["Jazz Trio"]

    # Export includes source_hit_rates
    exported = client.get("/api/export?format=json").json()
    assert len(exported["taste_summary"]["source_hit_rates"]) == 3

    # Per-user isolation
    mem_client = TestClient(create_app(settings=_make_settings(tmp_path, dev_bypass_email="member@example.com")))
    assert mem_client.get("/api/taste").json()["source_hit_rates"] == []


def test_polish_radar_frontend_runtime_in_node() -> None:
    if not shutil.which("node"):
        if os.environ.get("TOOLBOX_CI_STRICT", "").strip().lower() in {"1", "true", "yes"}:
            pytest.fail("Node is required for Radar Wave 4 runtime tests under TOOLBOX_CI_STRICT=1")
        pytest.skip("Node is required for Radar Wave 4 runtime tests")

    state_uri = (APP_DIR / "app" / "static" / "js" / "state.js").as_uri()
    api_uri = (APP_DIR / "app" / "static" / "js" / "api.js").as_uri()
    facets_uri = (APP_DIR / "app" / "static" / "js" / "facets.js").as_uri()
    add_uri = (APP_DIR / "app" / "static" / "js" / "modals" / "add.js").as_uri()
    edit_uri = (APP_DIR / "app" / "static" / "js" / "modals" / "edit.js").as_uri()
    pl_detail_uri = (APP_DIR / "app" / "static" / "js" / "modals" / "place_detail.js").as_uri()
    places_uri = (APP_DIR / "app" / "static" / "js" / "views" / "places.js").as_uri()
    sources_uri = (APP_DIR / "app" / "static" / "js" / "views" / "sources.js").as_uri()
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
  const listeners = new Map();
  const el = {{
    id,
    tagName: tag.toUpperCase(),
    className: "",
    textContent: "",
    value: "",
    type: "",
    placeholder: "",
    checked: false,
    hidden: false,
    disabled: false,
    open: false,
    scope: "",
    href: "",
    target: "",
    rel: "",
    returnValue: "",
    dataset: {{}},
    children: [],
    parentElement: null,
    parentNode: null,
    focused: false,
    style: {{
      _props: new Map(),
      setProperty(k, v) {{ this._props.set(k, v); }},
      getPropertyValue(k) {{ return this._props.get(k) || ""; }},
      removeProperty(k) {{ this._props.delete(k); }},
    }},
    classList: {{
      _set: new Set(),
      add(...cs) {{ for (const c of cs) this._set.add(c); }},
      remove(...cs) {{ for (const c of cs) this._set.delete(c); }},
      contains(c) {{ return this._set.has(c); }},
      toggle(c, f) {{
        if (f === undefined) {{
          if (this._set.has(c)) this._set.delete(c);
          else this._set.add(c);
        }} else if (f) this._set.add(c);
        else this._set.delete(c);
      }},
    }},
    get rows() {{ return el.children.filter((c) => c?.tagName === "TR"); }},
    get cells() {{ return el.children.filter((c) => c?.tagName === "TH" || c?.tagName === "TD"); }},
    get tHead() {{ return el.children.find((c) => c?.tagName === "THEAD") || null; }},
    get tBodies() {{ return el.children.filter((c) => c?.tagName === "TBODY"); }},
    setAttribute(k, v) {{
      attrs.set(k, String(v));
      if (k.startsWith("data-")) {{
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        el.dataset[camel] = String(v);
      }}
    }},
    setAttributeNS(_ns, k, v) {{ attrs.set(k, String(v)); }},
    getAttribute(k) {{ return attrs.get(k) ?? null; }},
    hasAttribute(k) {{ return attrs.has(k); }},
    removeAttribute(k) {{ attrs.delete(k); }},
    append(...nodes) {{
      for (const n of nodes) {{
        if (n && typeof n === "object") {{
          if (n.parentNode && n.parentNode !== el) {{
            n.parentNode.children = n.parentNode.children.filter((c) => c !== n);
          }}
          n.parentNode = el;
          n.parentElement = el;
        }}
        if (el.children.includes(n)) {{
          el.children = el.children.filter((c) => c !== n);
        }}
        el.children.push(n);
      }}
    }},
    prepend(...nodes) {{
      for (const n of [...nodes].reverse()) {{
        if (n && typeof n === "object") {{
          n.parentNode = el;
          n.parentElement = el;
        }}
        el.children.unshift(n);
      }}
    }},
    replaceChildren(...nodes) {{
      el.children = [];
      el.append(...nodes);
    }},
    remove() {{
      if (el.parentNode) {{
        el.parentNode.children = el.parentNode.children.filter((c) => c !== el);
      }}
    }},
    reset() {{}},
    focus() {{ el.focused = true; globalThis.document.activeElement = el; }},
    click() {{
      const ev = {{ target: el, currentTarget: el, defaultPrevented: false, stopPropagation() {{}}, preventDefault() {{ this.defaultPrevented = true; }} }};
      for (const fn of listeners.get("click") || []) fn(ev);
    }},
    dispatch(type, extra = {{}}) {{
      const ev = {{ target: el, currentTarget: el, defaultPrevented: false, stopPropagation() {{}}, preventDefault() {{ this.defaultPrevented = true; }}, ...extra }};
      for (const fn of listeners.get(type) || []) fn(ev);
      return ev;
    }},
    requestSubmit() {{ el.dispatch("submit"); }},
    addEventListener(type, fn) {{
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    }},
    removeEventListener(type, fn) {{
      if (!listeners.has(type)) return;
      listeners.set(type, listeners.get(type).filter((f) => f !== fn));
    }},
    contains(node) {{
      if (node === el) return true;
      return el.children.some((c) => typeof c === "object" && c && c.contains?.(node));
    }},
    closest(sel) {{
      let cur = el;
      while (cur) {{
        if (sel === "th" && cur.tagName === "TH") return cur;
        if (sel.includes(".tb-sort-btn") && (cur.classList?.contains("tb-sort-btn") || String(cur.className).includes("tb-sort-btn"))) return cur;
        cur = cur.parentElement;
      }}
      return null;
    }},
    scrollIntoView() {{}},
    showModal() {{ el.open = true; }},
    close() {{ el.open = false; el.dispatch("close"); }},
    querySelector(sel) {{ return el.querySelectorAll(sel)[0] || null; }},
    querySelectorAll(sel) {{
      const out = [];
      const walk = (node) => {{
        for (const c of node.children || []) {{
          if (!c || typeof c !== "object") continue;
          let match = false;
          if (sel === '[role="option"]') match = c.getAttribute("role") === "option";
          else if (sel.includes(".tb-sort-btn")) match = String(c.className || "").includes("tb-sort-btn");
          else if (sel.startsWith(".")) match = String(c.className || "").split(/\\s+/).includes(sel.slice(1));
          else if (sel === "button") match = c.tagName === "BUTTON";
          else if (sel === "span") match = c.tagName === "SPAN";
          else if (sel === "tb-icon" || sel === "svg") match = c.tagName === sel.toUpperCase();
          if (match) out.push(c);
          walk(c);
        }}
      }};
      walk(el);
      return out;
    }},
    allText() {{
      return [el.textContent, ...el.children.map((c) => (typeof c === "string" ? c : c?.allText?.() || ""))].join(" ").trim();
    }},
  }};
  return el;
}}

const byId = new Map();
const idTags = [
  ["workspace-main", "main"],
  ["add-dialog", "dialog"],
  ["add-form", "form"],
  ["add-source-input", "input"],
  ["add-kind-input", "input"],
  ["add-status-input", "input"],
  ["add-rating-input", "input"],
  ["add-manual-kind-input", "input"],
  ["add-manual-google-place-id", "input"],
  ["add-manual-lat", "input"],
  ["add-manual-lng", "input"],
  ["add-manual-business-status", "input"],
  ["add-manual-rating", "input"],
  ["add-source-toggle", "div"],
  ["add-status", "p"],
  ["add-autofill-pane", "div"],
  ["add-kind-toggle", "div"],
  ["add-text", "textarea"],
  ["add-file", "input"],
  ["add-browse-btn", "button"],
  ["add-chip-slot", "div"],
  ["add-status-toggle", "div"],
  ["add-status-want-label", "span"],
  ["add-status-done-label", "span"],
  ["add-rating-picker", "div"],
  ["add-manual-pane", "div"],
  ["add-manual-kind-toggle", "div"],
  ["add-place-ac-wrap", "div"],
  ["add-place-search-label", "span"],
  ["add-place-search-input", "input"],
  ["add-place-ac-spinner", "progress"],
  ["add-place-search-clear", "button"],
  ["add-place-search-hint", "div"],
  ["add-place-suggestions", "div"],
  ["add-manual-name-label", "span"],
  ["add-manual-name", "input"],
  ["add-manual-category", "select"],
  ["add-manual-status", "select"],
  ["add-manual-rating-wrap", "div"],
  ["add-manual-rating-picker", "div"],
  ["add-manual-pass-reason-wrap", "label"],
  ["add-manual-pass-reason", "input"],
  ["add-manual-last-visited-wrap", "label"],
  ["add-manual-last-visited", "input"],
  ["add-manual-event-venue-block", "div"],
  ["add-manual-venue", "input"],
  ["add-manual-place-link", "select"],
  ["add-manual-event-dates-block", "div"],
  ["add-manual-start-date", "input"],
  ["add-manual-end-date", "input"],
  ["add-manual-start-time", "input"],
  ["add-manual-end-time", "input"],
  ["add-manual-ticket-deadline", "input"],
  ["add-manual-cost", "input"],
  ["add-manual-recurrence", "input"],
  ["add-manual-city", "input"],
  ["add-manual-area", "input"],
  ["add-manual-neighborhood", "input"],
  ["add-manual-address", "input"],
  ["add-manual-tags", "input"],
  ["add-manual-rec-by", "input"],
  ["add-manual-notes", "textarea"],
  ["add-manual-more-details", "details"],
  ["add-manual-place-extra-block", "div"],
  ["add-manual-price", "select"],
  ["add-manual-website", "input"],
  ["add-manual-maps-url", "input"],
  ["add-manual-event-links-block", "div"],
  ["add-manual-ticket-url", "input"],
  ["add-manual-info-url", "input"],
  ["add-manual-description", "textarea"],
  ["add-location-pane", "div"],
  ["nearby-chooser-sub", "div"],
  ["nearby-chooser-filters", "div"],
  ["nearby-widen-btn", "button"],
  ["nearby-widen-label", "span"],
  ["nearby-refresh-gps-btn", "button"],
  ["nearby-chooser-list", "div"],
  ["add-cancel-btn", "button"],
  ["add-extract-btn", "button"],
  ["add-submit-btn", "button"],
  ["add-submit-icon", "tb-icon"],
  ["add-submit-label", "span"],
  ["edit-dialog", "dialog"],
  ["edit-form", "form"],
  ["edit-dialog-title", "h2"],
  ["edit-id", "input"],
  ["edit-entity-type", "input"],
  ["edit-name-label", "span"],
  ["edit-name-input", "input"],
  ["edit-category-select", "select"],
  ["edit-status-select", "select"],
  ["edit-place-status-meta", "div"],
  ["edit-pass-reason-wrap", "label"],
  ["edit-pass-reason-input", "input"],
  ["edit-last-visited-wrap", "label"],
  ["edit-last-visited-input", "input"],
  ["edit-event-venue-block", "div"],
  ["edit-event-dates-block", "div"],
  ["edit-place-extra-block", "div"],
  ["edit-city-input", "input"],
  ["edit-area-input", "input"],
  ["edit-neighborhood-input", "input"],
  ["edit-address-input", "input"],
  ["edit-price-select", "select"],
  ["edit-website-input", "input"],
  ["edit-maps-url-input", "input"],
  ["edit-google-place-id", "input"],
  ["edit-lat", "input"],
  ["edit-lng", "input"],
  ["edit-business-status", "input"],
  ["edit-rating", "input"],
  ["edit-rating-picker", "div"],
  ["edit-tags-input", "input"],
  ["edit-rec-by-input", "input"],
  ["edit-description-input", "textarea"],
  ["edit-notes-input", "textarea"],
  ["edit-save-btn", "button"],
  ["place-detail-dialog", "dialog"],
  ["place-detail-title", "h2"],
  ["place-detail-sub", "div"],
  ["place-detail-meta", "div"],
  ["place-detail-links", "div"],
  ["place-detail-rating-row", "div"],
  ["place-pass-reason-form", "form"],
  ["place-pass-reason-input", "input"],
  ["place-notes-display", "p"],
  ["place-notes-form", "form"],
  ["place-notes-input", "textarea"],
  ["place-notes-toggle-label", "span"],
  ["place-detail-events-section", "div"],
  ["place-detail-events-list", "div"],
  ["place-detail-visit-count", "span"],
  ["place-visit-form", "form"],
  ["visit-date-input", "input"],
  ["visit-notes-input", "input"],
  ["place-visits-list", "div"],
  ["place-detail-share-btn", "button"],
  ["place-detail-edit-btn", "button"],
  ["place-detail-delete-btn", "button"],
  ["place-detail-verify-btn", "button"],
  ["place-notes-toggle-btn", "button"],
  ["place-notes-cancel-btn", "button"],
  ["visit-toggle-btn", "button"],
  ["visit-cancel-btn", "button"],
  ["places-city-select", "select"],
  ["places-area-select", "select"],
  ["places-neighborhood-select", "select"],
  ["places-category-select", "select"],
  ["places-rating-pills", "div"],
  ["places-tag-chips", "div"],
  ["places-filters-toggle-btn", "button"],
  ["places-filters-badge", "span"],
  ["places-filters-footer", "div"],
  ["places-active-source-bar", "div"],
  ["events-city-select", "select"],
  ["events-area-select", "select"],
  ["events-neighborhood-select", "select"],
  ["events-category-select", "select"],
  ["events-rating-pills", "div"],
  ["events-tag-chips", "div"],
  ["events-filters-toggle-btn", "button"],
  ["events-filters-badge", "span"],
  ["events-filters-footer", "div"],
  ["events-active-source-bar", "div"],
  ["discover-sources-index-section", "section"],
  ["discover-sources-index-meta", "span"],
  ["discover-sources-filter-bar", "div"],
  ["discover-sources-table-wrap", "div"],
  ["discover-sources-table", "table"],
  ["discover-sources-tbody", "tbody"],
  ["discover-sources-empty", "div"],
];
for (const [id, tag] of idTags) byId.set(id, makeEl(tag, id));
byId.get("add-cancel-btn").append(makeEl("span"));
byId.get("add-place-ac-wrap").append(byId.get("add-place-search-input"), byId.get("add-place-suggestions"));

// Build sortable thead for discover-sources-table
const srcTable = byId.get("discover-sources-table");
const thead = makeEl("thead");
const headRow = makeEl("tr");
for (const [key, type, lbl] of [
  ["source", "text", "Source"],
  ["hit_rate", "number", "Hit Rate"],
  ["great_count", "number", "Outcomes"],
  ["rated_count", "number", "Rated"],
]) {{
  const th = makeEl("th");
  th.dataset.sortKey = key;
  th.dataset.sortType = type;
  const btn = makeEl("button");
  btn.className = "tb-sort-btn";
  btn.dataset.sortKey = key;
  btn.textContent = lbl;
  th.append(btn);
  headRow.append(th);
}}
thead.append(headRow);
srcTable.append(thead, byId.get("discover-sources-tbody"));

// Filter chips for discover-sources-filter-bar (All | Rated, synced to state.mode)
const srcFilterBar = byId.get("discover-sources-filter-bar");
for (const fKey of ["all", "rated"]) {{
  const b = makeEl("button");
  b.dataset.sourceFilter = fKey;
  srcFilterBar.append(b);
}}

globalThis.document = {{
  activeElement: null,
  body: makeEl("body"),
  documentElement: makeEl("html"),
  getElementById: (id) => byId.get(id) ?? null,
  createElement: (tag) => makeEl(tag),
  createElementNS: (_ns, tag) => makeEl(tag),
  createTextNode: (t) => String(t),
  querySelector: (sel) => (sel.startsWith("#") ? byId.get(sel.slice(1)) ?? null : null),
  querySelectorAll: (sel) => {{
    if (sel === "#discover-sources-filter-bar button") return srcFilterBar.children;
    return [];
  }},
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
}};
globalThis.HTMLDialogElement = class HTMLDialogElement {{}};
globalThis.HTMLDialogElement.prototype.closedBy = "any";
globalThis.Element = class Element {{}};
globalThis.requestAnimationFrame = (fn) => {{ fn(); return 1; }};
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};
globalThis.CSS = {{ supports: () => false }};

const {{ state, appHooks }} = await import({json.dumps(state_uri)});
const {{ loadEvents }} = await import({json.dumps(api_uri)});
const {{ renderFacetSelects }} = await import({json.dumps(facets_uri)});
const {{
  buildAutocompleteQueryParams,
  mapDetailsToManualFields,
  openAddDialog,
  initAddDialog,
  runAutocompleteQuery,
  selectAutocompleteSuggestion,
  runExtractToManual,
}} = await import({json.dumps(add_uri)});
const {{ openEditDialog }} = await import({json.dumps(edit_uri)});
const {{ initPlaceDetailDialog, openPlaceDetailDialog }} = await import({json.dumps(pl_detail_uri)});
const {{ buildPlaceCard }} = await import({json.dumps(places_uri)});
const {{
  computeScopedSourceRow,
  filterSourceHitRateRows,
  formatOutcomeSummary,
  initSourceHitRateTable,
  renderSourceHitRateIndex,
}} = await import({json.dumps(sources_uri)});

// ── 1. POLISH-RADAR-1: Direct Autocomplete, Details, Extract & Manual Entry ──
const acParams = buildAutocompleteQueryParams("Peppa", {{ homeCity: "New York", lat: 40.67, lng: -73.96 }});
assert.equal(acParams.get("q"), "Peppa");
assert.equal(acParams.get("city"), "New York");
assert.equal(acParams.get("lat"), "40.67");

const mappedSafe = mapDetailsToManualFields({{
  name: "Peppa's",
  website_url: "javascript:alert(1)",
  google_maps_url: "https://maps.google.com/?cid=1",
  lat: 40.6542,
  lng: -73.9595,
}});
assert.equal(mappedSafe.website_url, "");
assert.equal(mappedSafe.google_maps_url, "https://maps.google.com/?cid=1");

initAddDialog();

// Without GEMINI_API_KEY, openAddDialog defaults to Manual mode
state.capabilities = {{ gemini_configured: false, google_places_configured: false }};
openAddDialog();
assert.equal(byId.get("add-source-input").value, "manual");
assert.equal(byId.get("add-manual-pane").hidden, false);
assert.equal(byId.get("add-autofill-pane").hidden, true);
assert.equal(byId.get("add-place-search-hint").hidden, false);
assert.match(byId.get("add-place-search-hint").textContent, /OpenStreetMap/);

// Race guard check on autocomplete: stale slow query must NOT overwrite faster newer query
let resolveSlowAc;
const seenUrls = [];
globalThis.fetch = async (url, opts = {{}}) => {{
  seenUrls.push(String(url));
  if (String(url).includes("/api/places/autocomplete") && String(url).includes("q=Slow")) {{
    return new Promise((resolve) => {{
      resolveSlowAc = () =>
        resolve(
          Response.json({{
            ok: true,
            google_places_configured: true,
            suggestions: [{{ source: "google_places", google_place_id: "g_stale", name: "Stale Place", subtitle: "Old" }}],
          }}),
        );
    }});
  }}
  if (String(url).includes("/api/places/autocomplete") && String(url).includes("q=Fresh")) {{
    return Response.json({{
      ok: true,
      google_places_configured: true,
      suggestions: [
        {{ source: "google_places", google_place_id: "g_fresh", name: "Fresh Bakery", subtitle: "Brooklyn, NY" }},
        {{ source: "osm", google_place_id: "", name: "OSM Park", subtitle: "Park Slope", resolved: {{ name: "OSM Park", city: "New York", area: "Brooklyn", neighborhood: "Park Slope", address: "1 Park Way" }} }},
      ],
    }});
  }}
  if (String(url).includes("/api/places/google-details")) {{
    return Response.json({{
      ok: true,
      details: {{
        name: "Fresh Bakery",
        suggested_category: "Cafe & Bakery",
        address: "123 Vanderbilt Ave",
        city: "New York",
        area: "Brooklyn",
        neighborhood: "Prospect Heights",
        price_level: "$$",
        lat: 40.678,
        lng: -73.968,
        google_place_id: "g_fresh",
        business_status: "open",
      }},
    }});
  }}
  if (String(url) === "/api/extract") {{
    return Response.json({{
      ok: true,
      fields: {{
        entity_type: "place",
        name: "Extracted Bistro",
        category: "Restaurant",
        city: "New York",
        area: "Brooklyn",
        neighborhood: "Cobble Hill",
        recommended_by: "Maya",
        notes: "Order the roast chicken",
      }},
      warnings: [],
    }});
  }}
  if (String(url) === "/api/places" && opts.method === "POST") {{
    const body = JSON.parse(opts.body);
    return Response.json({{ ok: true, place: {{ id: "plc_new", ...body }} }});
  }}
  if (String(url).startsWith("/api/events?")) {{
    return Response.json({{ ok: true, events: [] }});
  }}
  if (String(url) === "/api/places/p_passed") {{
    return Response.json({{
      ok: true,
      place: {{
        id: "p_passed",
        name: "Noisy Spot",
        category: "Bar & Nightlife",
        status: "passed",
        pass_reason: "Too loud inside",
        last_visited_at: "2026-04-12",
        recommended_by: "Eater NY",
        visits: [],
      }},
      events: [],
    }});
  }}
  return Response.json({{ ok: true }});
}};

const pSlow = runAutocompleteQuery("Slow");
const pFresh = runAutocompleteQuery("Fresh");
await pFresh;
resolveSlowAc();
await pSlow;

const optBtns = byId.get("add-place-suggestions").querySelectorAll('[role="option"]');
assert.equal(optBtns.length, 2);
assert.match(optBtns[0].allText(), /Fresh Bakery/);
assert.equal(byId.get("add-place-search-input").getAttribute("aria-expanded"), "true");

// Keyboard navigation: Enter with >=2 suggestions & no highlighted item prevents form submit & selects first;
// ArrowDown highlights option 0, Escape closes dropdown without closing dialog;
// Enter when dropdown is closed triggers immediate search without submitting form.
const acInput = byId.get("add-place-search-input");
const enterOpenEv = acInput.dispatch("keydown", {{ key: "Enter", isComposing: false }});
assert.equal(enterOpenEv.defaultPrevented, true);
await new Promise((r) => setTimeout(r, 10));
assert.equal(byId.get("add-manual-name").value, "Fresh Bakery");
assert.equal(byId.get("add-manual-neighborhood").value, "Prospect Heights");
assert.equal(byId.get("add-manual-google-place-id").value, "g_fresh");
assert.equal(byId.get("add-manual-more-details").open, true);

// Enter while dropdown is closed triggers immediate autocomplete query without submitting add-form
acInput.value = "Fresh";
const acCallsBeforeEnter = seenUrls.filter((u) => u.includes("/api/places/autocomplete")).length;
const enterClosedEv = acInput.dispatch("keydown", {{ key: "Enter", isComposing: false }});
assert.equal(enterClosedEv.defaultPrevented, true);
await new Promise((r) => setTimeout(r, 15));
assert.equal(
  seenUrls.filter((u) => u.includes("/api/places/autocomplete")).length,
  acCallsBeforeEnter + 1,
);
assert.equal(byId.get("add-place-suggestions").hidden, false);

acInput.dispatch("keydown", {{ key: "ArrowDown", isComposing: false }});
assert.equal(acInput.getAttribute("aria-activedescendant"), "add-ac-opt-0");
const escEv = acInput.dispatch("keydown", {{ key: "Escape", isComposing: false }});
assert.equal(escEv.defaultPrevented, true);
assert.equal(byId.get("add-place-suggestions").hidden, true);
assert.equal(byId.get("add-dialog").open, true);

// Selecting OSM suggestion populates directly without google-details call
const detailsCallsBefore = seenUrls.filter((u) => u.includes("google-details")).length;
await selectAutocompleteSuggestion({{
  source: "osm",
  google_place_id: "",
  name: "OSM Park",
  resolved: {{ name: "OSM Park", city: "New York", area: "Brooklyn", neighborhood: "Park Slope", address: "1 Park Way" }},
}});
assert.equal(seenUrls.filter((u) => u.includes("google-details")).length, detailsCallsBefore);
assert.equal(byId.get("add-manual-name").value, "OSM Park");
assert.equal(byId.get("add-manual-neighborhood").value, "Park Slope");

// Extract & Review calls POST /api/extract and populates Manual pane
state.capabilities = {{ gemini_configured: true, google_places_configured: true }};
openAddDialog();
assert.equal(byId.get("add-source-input").value, "autofill");
byId.get("add-text").value = "Extracted Bistro in Cobble Hill via Maya";
await runExtractToManual();
assert.equal(byId.get("add-source-input").value, "manual");
assert.equal(byId.get("add-manual-name").value, "Extracted Bistro");
assert.equal(byId.get("add-manual-rec-by").value, "Maya");
assert.equal(byId.get("add-manual-notes").value, "Order the roast chicken");

// Manual submit validates empty name with aria-invalid="true", then submits POST /api/places with pass_reason
byId.get("add-manual-name").value = "";
byId.get("add-form").dispatch("submit");
await new Promise((r) => setTimeout(r, 10));
assert.equal(byId.get("add-manual-name").getAttribute("aria-invalid"), "true");

byId.get("add-manual-name").value = "Manual Spot";
byId.get("add-manual-name").dispatch("input");
assert.equal(byId.get("add-manual-name").getAttribute("aria-invalid"), null);
byId.get("add-manual-status").value = "passed";
byId.get("add-manual-pass-reason").value = "Too noisy";
let postedPlaceBody = null;
const origFetch = globalThis.fetch;
globalThis.fetch = async (url, opts = {{}}) => {{
  if (String(url) === "/api/places" && opts.method === "POST") {{
    postedPlaceBody = JSON.parse(opts.body);
  }}
  return origFetch(url, opts);
}};
byId.get("add-form").dispatch("submit");
await new Promise((r) => setTimeout(r, 20));
assert.ok(postedPlaceBody, "Expected manual place POST");
assert.equal(postedPlaceBody.name, "Manual Spot");
assert.equal(postedPlaceBody.status, "passed");
assert.equal(postedPlaceBody.pass_reason, "Too noisy");
assert.equal(postedPlaceBody.verify, false);
globalThis.fetch = origFetch;

// ── 2. POLISH-RADAR-2: pass_reason, last_visited_at & Event Filter Facets ──
const card = buildPlaceCard({{
  id: "p_passed",
  name: "Noisy Spot",
  category: "Bar & Nightlife",
  status: "passed",
  pass_reason: "Too loud inside",
  last_visited_at: "2026-04-12",
  recommended_by: "Eater NY",
}});
assert.match(card.allText(), /Pass reason: Too loud inside/);
assert.match(card.allText(), /Last visited/);
assert.match(card.allText(), /Eater NY/);

initPlaceDetailDialog();
await openPlaceDetailDialog("p_passed");
assert.match(byId.get("place-detail-sub").textContent, /Last visited/);
assert.match(byId.get("place-detail-meta").allText(), /Pass reason: Too loud inside/);
assert.equal(byId.get("place-pass-reason-form").hidden, false);
assert.equal(byId.get("place-pass-reason-input").value, "Too loud inside");

// Failed pass-reason PATCH is caught cleanly with no unhandled rejection
let unhandledRejection = null;
const onUnhandled = (err) => {{ unhandledRejection = err; }};
process.on("unhandledRejection", onUnhandled);
const prevFetchForPassErr = globalThis.fetch;
globalThis.fetch = async (url, opts = {{}}) => {{
  if (String(url).includes("/api/places/p_passed") && opts.method === "PATCH") {{
    return Response.json({{ detail: "Simulated save failure" }}, {{ status: 500 }});
  }}
  return prevFetchForPassErr(url, opts);
}};
byId.get("place-pass-reason-form").dispatch("submit");
await new Promise((r) => setTimeout(r, 20));
process.off("unhandledRejection", onUnhandled);
globalThis.fetch = prevFetchForPassErr;
assert.equal(unhandledRejection, null, "Pass reason submit error must be caught cleanly");

openEditDialog({{
  editPlace: {{
    id: "p_passed",
    name: "Noisy Spot",
    status: "passed",
    pass_reason: "Too loud inside",
    last_visited_at: "2026-04-12",
  }},
}});
assert.equal(byId.get("edit-pass-reason-input").value, "Too loud inside");
assert.equal(byId.get("edit-last-visited-input").value, "2026-04-12");
assert.equal(byId.get("edit-pass-reason-wrap").hidden, false);
assert.equal(byId.get("edit-last-visited-wrap").hidden, false);

// Event filter facets (neighborhood, event_tags, rating) + loadEvents query params
state.facets = {{
  cities: ["New York"],
  areas_by_city: {{ "New York": ["Brooklyn"] }},
  neighborhoods_by_scope: {{ "new york|brooklyn": ["DUMBO", "Prospect Heights"] }},
  place_tags: ["Jamaican"],
  event_tags: ["Ceramics", "Outdoor"],
}};
state.eventFilters = {{
  window: "active",
  month: "",
  city: "New York",
  area: "Brooklyn",
  neighborhood: "DUMBO",
  category: "",
  status: "all",
  rating: "Great",
  tag: "Outdoor",
  recommended_by: "Maya",
  q: "",
}};
renderFacetSelects();
assert.equal(byId.get("events-neighborhood-select").value, "DUMBO");
assert.equal(byId.get("events-tag-chips").hidden, false);
assert.equal(byId.get("events-rating-pills").children.length, 4);
assert.equal(byId.get("events-active-source-bar").hidden, false);
assert.match(byId.get("events-active-source-bar").allText(), /Via: Maya/);

await loadEvents();
const lastEvUrl = seenUrls.filter((u) => u.startsWith("/api/events?")).pop();
assert.ok(lastEvUrl, "Expected loadEvents() fetch");
const parsedEvParams = new URLSearchParams(lastEvUrl.split("?")[1]);
assert.equal(parsedEvParams.get("neighborhood"), "DUMBO");
assert.equal(parsedEvParams.get("tag"), "Outdoor");
assert.equal(parsedEvParams.get("rating"), "Great");
assert.equal(parsedEvParams.get("recommended_by"), "Maya");
assert.equal(parsedEvParams.get("window"), "all");

// ── 3. POLISH-RADAR-3: Recommended-By Source Hit-Rate Index ──
const sampleSources = [
  {{
    source: "Maya",
    source_key: "maya",
    total_saved: 4,
    places_count: 3,
    events_count: 1,
    want_count: 1,
    passed_count: 0,
    places_want: 1,
    events_want: 0,
    places_passed: 0,
    events_passed: 0,
    rated_count: 3,
    great_count: 2,
    good_count: 1,
    meh_count: 0,
    bad_count: 0,
    hit_count: 3,
    hit_rate_pct: 100,
    great_rate_pct: 67,
    sample_hits: ["Olmsted", "Peppa's", "Jazz Trio"],
    places_sample_hits: ["Olmsted", "Peppa's"],
    events_sample_hits: ["Jazz Trio"],
    places_great: 2,
    places_good: 0,
    places_meh: 0,
    places_bad: 0,
    events_great: 0,
    events_good: 1,
    events_meh: 0,
    events_bad: 0,
  }},
  {{
    source: "Eater NY",
    source_key: "eater ny",
    total_saved: 3,
    places_count: 3,
    events_count: 0,
    want_count: 0,
    passed_count: 0,
    places_want: 0,
    events_want: 0,
    places_passed: 0,
    events_passed: 0,
    rated_count: 3,
    great_count: 1,
    good_count: 0,
    meh_count: 1,
    bad_count: 1,
    hit_count: 1,
    hit_rate_pct: 33,
    great_rate_pct: 33,
    sample_hits: ["Bistro A"],
    places_sample_hits: ["Bistro A"],
    events_sample_hits: [],
    places_great: 1,
    places_good: 0,
    places_meh: 1,
    places_bad: 1,
    events_great: 0,
    events_good: 0,
    events_meh: 0,
    events_bad: 0,
  }},
  {{
    source: "Sam",
    source_key: "sam",
    total_saved: 2,
    places_count: 2,
    events_count: 0,
    want_count: 2,
    passed_count: 0,
    places_want: 2,
    events_want: 0,
    places_passed: 0,
    events_passed: 0,
    rated_count: 0,
    great_count: 0,
    good_count: 0,
    meh_count: 0,
    bad_count: 0,
    hit_count: 0,
    hit_rate_pct: null,
    great_rate_pct: null,
    sample_hits: [],
    places_sample_hits: [],
    events_sample_hits: [],
    places_great: 0,
    places_good: 0,
    places_meh: 0,
    places_bad: 0,
    events_great: 0,
    events_good: 0,
    events_meh: 0,
    events_bad: 0,
  }},
];

assert.equal(computeScopedSourceRow(sampleSources[0], "place").great_count, 2);
assert.equal(computeScopedSourceRow(sampleSources[0], "event").good_count, 1);
assert.deepEqual(computeScopedSourceRow(sampleSources[0], "event").sample_hits, ["Jazz Trio"]);
assert.equal(computeScopedSourceRow(sampleSources[0], "event").want_count, 0);
assert.equal(filterSourceHitRateRows(sampleSources, "rated").length, 2);
assert.equal(filterSourceHitRateRows(sampleSources, "event").length, 1);
assert.equal(formatOutcomeSummary(computeScopedSourceRow(sampleSources[0], "all")), "2 Great · 1 Good");
assert.equal(formatOutcomeSummary(computeScopedSourceRow(sampleSources[2], "all")), "2 saved to try");

state.mode = "place";
state.tasteSummary = {{ source_hit_rates: sampleSources }};
state.sourceIndexFilter = "all";
initSourceHitRateTable();
renderSourceHitRateIndex();
assert.equal(byId.get("discover-sources-index-section").hidden, false);
assert.equal(byId.get("discover-sources-tbody").children.length, 3);
assert.match(byId.get("discover-sources-tbody").allText(), /100%/);
assert.match(byId.get("discover-sources-tbody").allText(), /33%/);

// Sortable header click updates aria-sort & reorders tbody rows via wireSortableTable()
const sourceColBtn = headRow.children[0].children[0];
sourceColBtn.closest = (sel) => (sel === "th" ? headRow.children[0] : sourceColBtn);
const origElem = globalThis.Element;
globalThis.Element = Object;
thead.dispatch("click", {{ target: sourceColBtn }});
globalThis.Element = origElem;
assert.equal(headRow.children[0].getAttribute("aria-sort"), "ascending");
assert.equal(byId.get("discover-sources-tbody").children[0].children[0].dataset.sortValue, "Eater NY");

// Clicking a source button filters Saved Places by recommended_by
let lastTab = "";
appHooks.setMode = (m) => {{ state.mode = m; }};
appHooks.setActiveTab = (t) => {{ lastTab = t; }};
appHooks.setPlacesView = () => {{}};
appHooks.renderFacetSelects = () => {{}};
appHooks.loadPlaces = async () => {{}};
const firstSrcBtn = byId.get("discover-sources-tbody").children[0].querySelector("button");
firstSrcBtn.click();
assert.equal(state.placeFilters.recommended_by, "Eater NY");
assert.equal(lastTab, "saved");

// Events mode scopes Discover Sources table to Event sources without leaking Place sample hits
state.mode = "event";
state.sourceIndexFilter = "all";
renderSourceHitRateIndex();
assert.equal(byId.get("discover-sources-index-section").hidden, false);
assert.equal(byId.get("discover-sources-tbody").children.length, 1);
assert.match(byId.get("discover-sources-tbody").allText(), /Jazz Trio/);
assert.doesNotMatch(byId.get("discover-sources-tbody").allText(), /Olmsted/);
"""

    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"Radar Wave 4 frontend runtime test failed:\n{res.stderr}\n{res.stdout}"
