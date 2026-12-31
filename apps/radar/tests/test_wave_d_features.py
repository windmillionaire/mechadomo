"""Unit, API, and Node runtime tests for Wave D Radar features (RADAR-1, RADAR-2, RADAR-3)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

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


def test_now_dispatch_deadlines_nearby_events_and_walkable_pairing(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    client = TestClient(app)

    # Venue & surrounding places in Prospect Heights (~40.6712, -73.9636)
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
            "status": "visited",
            "rating": "Great",
        },
    ).json()["place"]

    close_want = client.post(
        "/api/places",
        json={
            "name": "Saffron & Salt",
            "category": "Restaurant",
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Prospect Heights",
            "lat": 40.6730,
            "lng": -73.9655,
            "price_level": "$$",
            "status": "want",
        },
    ).json()["place"]

    close_great = client.post(
        "/api/places",
        json={
            "name": "Bramble Bakehouse",
            "category": "Cafe & Bakery",
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Prospect Heights",
            "lat": 40.6742,
            "lng": -73.9612,
            "price_level": "$",
            "status": "visited",
            "rating": "Great",
        },
    ).json()["place"]

    client.post(
        "/api/places",
        json={
            "name": "Far Away Ramen",
            "category": "Restaurant",
            "city": "New York",
            "area": "Manhattan",
            "neighborhood": "East Village",
            "lat": 40.7265,
            "lng": -73.9815,
            "status": "want",
        },
    )

    # 1. Urgent RSVP deadline on want event (3 days away from 2026-05-11)
    urgent_rsvp = client.post(
        "/api/events",
        json={
            "title": "Evening Chamber Jazz",
            "category": "Concert & Music",
            "venue_name": "Harbor Hall",
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Prospect Heights",
            "lat": 40.6725,
            "lng": -73.9645,
            "start_date": "2026-05-23",
            "start_time": "19:30",
            "end_time": "22:00",
            "ticket_deadline": "2026-05-14",
            "status": "want",
        },
    ).json()["event"]

    # 2. Already ticketed event with ticket_deadline in 2 days -> NOT deadline_soon
    ticketed_ev = client.post(
        "/api/events",
        json={
            "title": "Already Ticketed Concert",
            "category": "Concert & Music",
            "venue_name": "Harbor Hall",
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Prospect Heights",
            "lat": 40.6725,
            "lng": -73.9645,
            "start_date": "2026-05-20",
            "ticket_deadline": "2026-05-13",
            "status": "ticketed",
        },
    ).json()["event"]

    # 3. Multi-day closing-soon exhibit linked to Brooklyn Museum (inherits museum coords)
    closing_ev = client.post(
        "/api/events",
        json={
            "title": "Prospect Print Biennial",
            "category": "Exhibit & Art",
            "venue_name": "Brooklyn Museum",
            "city": "New York",
            "start_date": "2026-04-01",
            "end_date": "2026-05-17",
            "start_time": "11:00",
            "end_time": "18:00",
            "recurrence_note": "Wed-Sun",
            "status": "want",
        },
    ).json()["event"]
    assert closing_ev["place_id"] == museum["id"]
    assert closing_ev["lat"] == museum["lat"]
    assert closing_ev["lng"] == museum["lng"]

    # 4. Distant event (Tokyo) should not show in Brooklyn nearby_events
    client.post(
        "/api/events",
        json={
            "title": "Tokyo Design Week",
            "category": "Exhibit & Art",
            "city": "Tokyo",
            "lat": 35.68,
            "lng": 139.70,
            "start_date": "2026-05-18",
            "ticket_deadline": "2026-05-30",
            "status": "want",
        },
    )

    now = client.get(
        "/api/now",
        params={"today": "2026-05-11", "lat": 40.6720, "lng": -73.9640, "radius_miles": 2.0},
    ).json()

    # ticket_deadlines includes only urgent want event <= 7 days
    assert [e["id"] for e in now["ticket_deadlines"]] == [urgent_rsvp["id"]]
    assert now["ticket_deadlines"][0]["deadline_soon"] is True
    assert now["ticket_deadlines"][0]["days_until_deadline"] == 3

    # ticketed event is NOT flagged deadline_soon
    coming_by_id = {e["id"]: e for e in now["coming_up"]}
    assert coming_by_id[ticketed_ev["id"]]["deadline_soon"] is False
    assert coming_by_id[ticketed_ev["id"]]["days_until_deadline"] == 2

    # closing_soon surfaces exhibit
    assert [e["id"] for e in now["closing_soon"]] == [closing_ev["id"]]

    # nearby_events includes local Brooklyn events with distance_miles, excludes Tokyo
    nearby_ev_ids = {e["id"] for e in now["nearby_events"]}
    assert {urgent_rsvp["id"], ticketed_ev["id"], closing_ev["id"]} <= nearby_ev_ids
    assert all(e["city"] == "New York" and isinstance(e["distance_miles"], float) for e in now["nearby_events"])

    # GET /api/events with lat/lng returns distance_miles on linked-place events too
    events_with_dist = client.get(
        "/api/events",
        params={"today": "2026-05-11", "window": "active", "lat": 40.6720, "lng": -73.9640},
    ).json()["events"]
    ev_dist_map = {e["id"]: e for e in events_with_dist}
    assert isinstance(ev_dist_map[closing_ev["id"]]["distance_miles"], float)
    assert ev_dist_map[closing_ev["id"]]["distance_miles"] < 0.2

    # Walkable places lookup around Brooklyn Museum excludes Manhattan East Village
    walkable = client.get(
        "/api/places",
        params={"status": "all", "lat": 40.6712, "lng": -73.9636, "radius_miles": 0.65},
    ).json()["places"]
    walkable_ids = [p["id"] for p in walkable]
    assert close_want["id"] in walkable_ids
    assert close_great["id"] in walkable_ids
    assert all(p["neighborhood"] == "Prospect Heights" for p in walkable)

    # Shell HTML & SW precache include RADAR-1/2/3 surfaces and neighborhoods.js
    html = client.get("/").text
    for marker in (
        'data-places-view="neighborhoods"',
        'id="map-toggle-events-btn"',
        'id="map-toggle-gps-btn"',
        'id="map-bounds-filter-btn"',
        'id="map-sync-list"',
        'id="map-mobile-pin-sheet"',
        'id="now-nearby-events-section"',
        'id="event-detail-walkable-section"',
        'id="places-neighborhoods-wrap"',
        'id="radar-pocket-sheet"',
        "tb-print-sheet",
        "tb-print-cols-2-fold",
    ):
        assert marker in html, f"Expected {marker} in Radar HTML shell"

    sw_text = client.get("/sw.js").text
    assert "js/views/neighborhoods.js" in sw_text


def test_radar_wave_d_frontend_runtime_in_node() -> None:
    if not shutil.which("node"):
        if os.environ.get("TOOLBOX_CI_STRICT", "").strip().lower() in {"1", "true", "yes"}:
            pytest.fail("Node is required for Radar Wave D runtime tests under TOOLBOX_CI_STRICT=1")
        pytest.skip("Node is required for Radar Wave D runtime tests")

    dates_uri = (APP_DIR / "app" / "static" / "js" / "dates.js").as_uri()
    dom_uri = (APP_DIR / "app" / "static" / "js" / "dom.js").as_uri()
    state_uri = (APP_DIR / "app" / "static" / "js" / "state.js").as_uri()
    places_uri = (APP_DIR / "app" / "static" / "js" / "views" / "places.js").as_uri()
    now_uri = (APP_DIR / "app" / "static" / "js" / "views" / "now.js").as_uri()
    events_uri = (APP_DIR / "app" / "static" / "js" / "views" / "events.js").as_uri()
    nb_uri = (APP_DIR / "app" / "static" / "js" / "views" / "neighborhoods.js").as_uri()
    ev_detail_uri = (APP_DIR / "app" / "static" / "js" / "modals" / "event_detail.js").as_uri()
    pl_detail_uri = (APP_DIR / "app" / "static" / "js" / "modals" / "place_detail.js").as_uri()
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
    checked: false,
    hidden: false,
    disabled: false,
    open: false,
    href: "",
    target: "",
    rel: "",
    dataset: {{}},
    children: [],
    parentElement: null,
    parentNode: null,
    style: {{ setProperty() {{}}, removeProperty() {{}} }},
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
          n.parentNode = el;
          n.parentElement = el;
        }}
        el.children.push(n);
      }}
    }},
    replaceChildren(...nodes) {{
      el.children = [];
      el.append(...nodes);
    }},
    remove() {{}},
    addEventListener(type, fn) {{
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    }},
    removeEventListener(type, fn) {{
      if (!listeners.has(type)) return;
      listeners.set(type, listeners.get(type).filter((f) => f !== fn));
    }},
    click() {{
      for (const fn of listeners.get("click") || []) fn({{ target: el, currentTarget: el, stopPropagation() {{}}, preventDefault() {{}} }});
    }},
    dispatchChange() {{
      for (const fn of listeners.get("change") || []) fn({{ target: el, currentTarget: el }});
    }},
    contains(node) {{
      if (node === el) return true;
      return el.children.some((c) => typeof c === "object" && c && c.contains?.(node));
    }},
    scrollIntoView() {{}},
    showModal() {{ el.open = true; }},
    close() {{ el.open = false; }},
    querySelector(sel) {{
      return el.querySelectorAll(sel)[0] || null;
    }},
    querySelectorAll(sel) {{
      const out = [];
      const walk = (node) => {{
        for (const c of node.children || []) {{
          if (!c || typeof c !== "object") continue;
          let match = false;
          if (sel.startsWith(".")) match = String(c.className || "").split(/\\s+/).includes(sel.slice(1));
          else if (sel.startsWith("[data-map-key=")) {{
            const wanted = sel.slice(15, -2);
            match = c.dataset?.mapKey === wanted;
          }} else if (sel === "input[type=checkbox]") {{
            match = c.tagName === "INPUT" && c.type === "checkbox";
          }} else if (sel === "button") {{
            match = c.tagName === "BUTTON";
          }}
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
const ids = [
  "workspace-main",
  "now-location-prompt-text",
  "now-nearby-heading",
  "pill-places-want-count",
  "pill-places-visited-count",
  "pill-places-passed-count",
  "places-subheading",
  "events-subheading",
  "count-wrapup",
  "count-saved",
  "now-location-prompt",
  "now-nearby-section",
  "now-locate-label",
  "now-nearby-list",
  "now-nearby-meta",
  "now-nearby-events-section",
  "now-nearby-events-meta",
  "now-nearby-events-list",
  "now-recent-places-list",
  "now-wrapup-section",
  "now-wrapup-list",
  "now-closing-section",
  "now-closing-meta",
  "now-closing-list",
  "now-upcoming-section",
  "now-upcoming-meta",
  "now-upcoming-list",
  "places-map-wrap",
  "places-map-container",
  "map-toggle-events-btn",
  "map-toggle-events-label",
  "map-toggle-gps-btn",
  "map-toggle-gps-label",
  "map-bounds-filter-btn",
  "map-bounds-status",
  "map-mobile-pin-sheet",
  "map-list-count-label",
  "map-reset-area-btn",
  "map-sync-list",
  "places-neighborhoods-wrap",
  "places-list",
  "places-status-toggle",
  "nb-selected-summary",
  "nb-selected-hint",
  "nb-clear-selection-btn",
  "nb-open-sheet-btn",
  "nb-open-sheet-label",
  "neighborhoods-index-pane",
  "neighborhoods-pocket-pane",
  "nb-back-to-index-btn",
  "nb-opt-favorites",
  "nb-opt-events",
  "nb-print-sheet-btn",
  "radar-pocket-sheet",
  "radar-pocket-title",
  "radar-pocket-meta",
  "radar-pocket-columns",
  "event-detail-dialog",
  "event-detail-title",
  "event-detail-sub",
  "event-detail-meta",
  "event-detail-links",
  "event-detail-rating-row",
  "event-notes-display",
  "event-notes-form",
  "event-notes-input",
  "event-notes-toggle-label",
  "event-detail-share-btn",
  "event-detail-edit-btn",
  "event-detail-delete-btn",
  "event-detail-walkable-section",
  "event-walkable-count",
  "event-walkable-list",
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
];
for (const id of ids) byId.set(id, makeEl("div", id));
byId.get("radar-pocket-sheet").parentElement = byId.get("neighborhoods-pocket-pane");
byId.get("neighborhoods-pocket-pane").parentElement = byId.get("places-neighborhoods-wrap");

const winListeners = new Map();
let printCount = 0;
let printedBodyAttr = "";

const docBody = makeEl("body");
globalThis.document = {{
  title: "Radar",
  body: docBody,
  documentElement: makeEl("html"),
  getElementById: (id) => byId.get(id) ?? null,
  createElement: (tag) => makeEl(tag),
  createElementNS: (_ns, tag) => makeEl(tag),
  createTextNode: (t) => String(t),
  querySelector: (sel) => {{
    if (sel.startsWith("#")) return byId.get(sel.slice(1)) ?? null;
    return null;
  }},
  querySelectorAll: () => [],
  addEventListener: () => {{}},
  removeEventListener: () => {{}},
}};

globalThis.window = {{
  location: {{ origin: "http://127.0.0.1:8210" }},
  matchMedia: () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }}),
  addEventListener: (type, fn) => {{
    if (!winListeners.has(type)) winListeners.set(type, []);
    winListeners.get(type).push(fn);
  }},
  removeEventListener: (type, fn) => {{
    if (!winListeners.has(type)) return;
    winListeners.set(type, winListeners.get(type).filter((f) => f !== fn));
  }},
  requestAnimationFrame: (fn) => {{ fn(); return 1; }},
  cancelAnimationFrame: () => {{}},
  setTimeout: () => 1,
  clearTimeout: () => {{}},
  print: () => {{
    printCount += 1;
    printedBodyAttr = docBody.getAttribute("data-tb-printing-section") || "";
    for (const fn of [...(winListeners.get("afterprint") || [])]) fn();
  }},
}};
globalThis.requestAnimationFrame = (fn) => {{ fn(); return 1; }};
globalThis.cancelAnimationFrame = () => {{}};
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};
globalThis.CSS = {{ supports: () => false, escape: (s) => String(s) }};

const {{ formatTimeRange12h, formatEventDateLabel, getEventDeadlineInfo, daysBetweenPlainDates }} = await import({json.dumps(dates_uri)});
const {{ estimateWalkMinutes, getCategoryPinCode }} = await import({json.dumps(dom_uri)});
const {{ state, appHooks }} = await import({json.dumps(state_uri)});
const {{ getMappedItems, filterItemsByBounds, getPinStyleMeta, renderPlacesMap, wirePlacesViewEvents }} = await import({json.dumps(places_uri)});
const {{ buildUrgentDispatchEvents, renderNowTab }} = await import({json.dumps(now_uri)});
const {{ buildEventCard }} = await import({json.dumps(events_uri)});
const {{ groupNeighborhoods, balancePocketColumns, renderNeighborhoodsView, wireNeighborhoodsViewEvents }} = await import({json.dumps(nb_uri)});
const {{ filterWalkablePlaces, openEventDetailDialog }} = await import({json.dumps(ev_detail_uri)});
const {{ openPlaceDetailDialog }} = await import({json.dumps(pl_detail_uri)});

// ── 1. RADAR-2 Dates, Deadlines, Dispatch & Walkable Pairing ──
assert.equal(formatTimeRange12h("19:30", "22:00"), "7:30\\u201310:00 PM");
assert.equal(formatTimeRange12h("11:00", "18:00"), "11:00 AM\\u20136:00 PM");
assert.equal(formatTimeRange12h("19:30", ""), "7:30 PM");
assert.equal(daysBetweenPlainDates("2026-05-11", "2026-05-14"), 3);

const schedLabel = formatEventDateLabel({{
  start_date: "2026-05-03",
  end_date: "2026-10-25",
  start_time: "10:00",
  end_time: "16:00",
  recurrence_note: "Sundays Apr-Oct",
}});
assert.match(schedLabel, /10:00 AM\\u20134:00 PM/);
assert.match(schedLabel, /Sundays Apr-Oct/);

const dlUrgent = getEventDeadlineInfo({{ status: "want", ticket_deadline: "2026-05-14", is_past: false }}, "2026-05-11");
assert.equal(dlUrgent.urgent, true);
assert.equal(dlUrgent.daysLeft, 3);
const dlTicketed = getEventDeadlineInfo({{ status: "ticketed", ticket_deadline: "2026-05-14", is_past: false }}, "2026-05-11");
assert.equal(dlTicketed.urgent, false);

const urgentList = buildUrgentDispatchEvents({{
  today: "2026-05-11",
  ticket_deadlines: [{{ id: "e1", title: "Jazz", status: "want", ticket_deadline: "2026-05-13", days_until_deadline: 2, deadline_soon: true, closing_soon: true, days_until_end: 5 }}],
  closing_soon: [
    {{ id: "e1", title: "Jazz", status: "want", closing_soon: true, days_until_end: 5 }},
    {{ id: "e2", title: "Print Biennial", status: "want", closing_soon: true, days_until_end: 4 }},
  ],
  coming_up: [{{ id: "e3", title: "Book Market", status: "want", start_date: "2026-05-20" }}],
}}, "2026-05-11");
assert.deepEqual(urgentList.map((e) => e.id), ["e1", "e2"]);

// Now Tab surfaces nearby_events and deduplicates urgent events from Upcoming
state.nearMe = {{ lat: 40.672, lng: -73.964, radiusMiles: 5, autoChecked: true }};
state.nowData = {{
  today: "2026-05-11",
  counts: {{ places_want: 2, places_visited: 1, places_passed: 0, events_active: 2, events_ticketed: 0, needs_wrapup: 0 }},
  nearby_places: [{{ id: "p1", name: "Saffron & Salt", status: "want", category: "Restaurant", distance_miles: 0.2 }}],
  nearby_events: [{{ id: "e2", title: "Prospect Print Biennial", status: "want", closing_soon: true, days_until_end: 4, distance_miles: 0.4, lat: 40.671, lng: -73.963 }}],
  recent_want_places: [],
  ticket_deadlines: [{{ id: "e1", title: "Chamber Jazz", status: "want", ticket_deadline: "2026-05-14", days_until_deadline: 3, deadline_soon: true, lat: 40.672, lng: -73.964 }}],
  closing_soon: [{{ id: "e2", title: "Prospect Print Biennial", status: "want", closing_soon: true, days_until_end: 4 }}],
  coming_up: [
    {{ id: "e1", title: "Chamber Jazz", status: "want", ticket_deadline: "2026-05-14", days_until_deadline: 3, deadline_soon: true }},
    {{ id: "e3", title: "Book Market", status: "want", start_date: "2026-05-24" }},
  ],
  needs_wrapup: [],
}};
renderNowTab();
assert.equal(byId.get("now-nearby-events-section").hidden, false);
assert.match(byId.get("now-nearby-events-list").allText(), /Prospect Print Biennial/);
assert.equal(byId.get("now-closing-section").hidden, false);
assert.match(byId.get("now-closing-list").allText(), /RSVP by/);
assert.match(byId.get("now-upcoming-list").allText(), /Book Market/);
assert.doesNotMatch(byId.get("now-upcoming-list").allText(), /Chamber Jazz/);

// buildEventCard renders distance even when linked_place is set
const evCard = buildEventCard({{
  id: "e_linked",
  title: "Gallery Show",
  status: "want",
  start_date: "2026-05-20",
  linked_place: {{ id: "p_m", name: "Brooklyn Museum" }},
  neighborhood: "Prospect Heights",
  distance_miles: 0.4,
}});
assert.match(evCard.allText(), /0\\.4 mi/);

// Walkable filtering + walk-minute estimation
assert.equal(estimateWalkMinutes(0.18), 4);
assert.equal(estimateWalkMinutes(0.56), 11);
const walkableSample = [
  {{ id: "p_venue", name: "Museum", status: "visited", rating: "Great", distance_miles: 0.0 }},
  {{ id: "p_want", name: "Saffron", status: "want", distance_miles: 0.18 }},
  {{ id: "p_great", name: "Bramble", status: "visited", rating: "Great", distance_miles: 0.34 }},
  {{ id: "p_bad", name: "Bad Spot", status: "visited", rating: "Bad", distance_miles: 0.2 }},
  {{ id: "p_passed", name: "Skipped", status: "passed", distance_miles: 0.1 }},
  {{ id: "p_closed", name: "Shuttered", status: "want", business_status: "permanently_closed", distance_miles: 0.12 }},
  {{ id: "p_far", name: "Cinder", status: "want", distance_miles: 0.56 }},
];
assert.deepEqual(
  filterWalkablePlaces(walkableSample, {{ filter: "all", maxMiles: 0.65, excludePlaceId: "p_venue" }}).map((p) => p.id),
  ["p_want", "p_great", "p_bad", "p_far"],
);
assert.deepEqual(
  filterWalkablePlaces(walkableSample, {{ filter: "visited", maxMiles: 0.35, excludePlaceId: "p_venue" }}).map((p) => p.id),
  ["p_great"],
);

// Event Detail fetches walkable places & Place Detail linkedEvents are clickable buttons
let openedEventFromPlace = "";
appHooks.openEventDetailDialog = (id) => {{ openedEventFromPlace = id; }};
globalThis.fetch = async (url) => {{
  if (url === "/api/events/ev_1") {{
    return Response.json({{
      ok: true,
      event: {{ id: "ev_1", title: "Jazz Night", status: "want", lat: 40.672, lng: -73.964, place_id: "p_venue" }},
    }});
  }}
  if (url.startsWith("/api/places?status=all&lat=40.672")) {{
    return Response.json({{ ok: true, places: walkableSample }});
  }}
  if (url === "/api/places/p_venue") {{
    return Response.json({{
      ok: true,
      place: {{ id: "p_venue", name: "Brooklyn Museum", status: "visited", visits: [] }},
      events: [{{ id: "ev_1", title: "Jazz Night", status: "want", start_date: "2026-05-23" }}],
    }});
  }}
  return Response.json({{ ok: false }}, {{ status: 404 }});
}};

await openEventDetailDialog("ev_1");
await new Promise((r) => setTimeout(r, 10));
assert.equal(byId.get("event-detail-walkable-section").hidden, false);
assert.match(byId.get("event-walkable-list").allText(), /Saffron/);
assert.match(byId.get("event-walkable-list").allText(), /4 min/);

await openPlaceDetailDialog("p_venue");
const linkedBtns = byId.get("place-detail-events-list").querySelectorAll("button");
assert.equal(linkedBtns.length, 1);
linkedBtns[0].click();
assert.equal(openedEventFromPlace, "ev_1");

// ── 2. RADAR-1 Synchronized Split Map-List, Pin Taxonomy & Bounds Filter ──
assert.equal(getCategoryPinCode("Restaurant"), "R");
assert.equal(getCategoryPinCode("Cafe & Bakery"), "C");
assert.equal(getCategoryPinCode("Exhibit & Art", "event"), "E");
assert.equal(getPinStyleMeta({{ kind: "place", status: "want", category: "Restaurant" }}).variant, "want");
assert.equal(getPinStyleMeta({{ kind: "place", status: "visited", rating: "Great", category: "Cafe & Bakery" }}).variant, "great");
assert.equal(getPinStyleMeta({{ kind: "place", status: "visited", rating: "Good", category: "Bar & Nightlife" }}).variant, "visited");
assert.equal(getPinStyleMeta({{ kind: "event", status: "want", urgent: true }}).variant, "event");

const mapPlaces = [
  {{ id: "p1", name: "Saffron & Salt", category: "Restaurant", status: "want", city: "New York", area: "Brooklyn", neighborhood: "Prospect Heights", lat: 40.673, lng: -73.965 }},
  {{ id: "p2", name: "Harbor Espresso", category: "Cafe & Bakery", status: "visited", rating: "Great", city: "New York", area: "Brooklyn", neighborhood: "Cobble Hill", lat: 40.686, lng: -73.996 }},
];
const mapEvents = [
  {{ id: "e1", title: "Print Biennial", category: "Exhibit & Art", status: "want", city: "New York", area: "Brooklyn", neighborhood: "Prospect Heights", lat: 40.671, lng: -73.963, closing_soon: true, days_until_end: 4 }},
];
assert.equal(getMappedItems(mapPlaces, mapEvents, {{ showEvents: true }}).length, 3);
assert.equal(getMappedItems(mapPlaces, mapEvents, {{ showEvents: false }}).length, 2);

const phBounds = {{
  contains([lat, lng]) {{ return lat >= 40.665 && lat <= 40.68 && lng >= -73.975 && lng <= -73.955; }},
}};
const mappedAll = getMappedItems(mapPlaces, mapEvents, {{ showEvents: true }});
assert.deepEqual(filterItemsByBounds(mappedAll, phBounds).map((x) => x.key), ["place:p1", "event:e1"]);

// Mock Leaflet runtime check for pan -> bounds filter pill -> filter -> reset
const mapEventsReg = new Map();
const createdMarkers = [];
let circleCount = 0;
globalThis.window.L = {{
  map() {{
    return {{
      on(ev, fn) {{ mapEventsReg.set(ev, fn); }},
      fitBounds() {{}},
      setView() {{}},
      panTo() {{}},
      invalidateSize() {{}},
      getBounds: () => phBounds,
      remove() {{}},
    }};
  }},
  tileLayer() {{ return {{ addTo() {{ return this; }} }}; }},
  layerGroup() {{
    return {{
      addTo() {{ return this; }},
      clearLayers() {{}},
    }};
  }},
  divIcon(opts) {{ return opts; }},
  marker(latlng, opts) {{
    const el = makeEl("div");
    const m = {{
      latlng,
      opts,
      _click: null,
      addTo() {{ createdMarkers.push(m); return m; }},
      getElement: () => el,
      setZIndexOffset() {{}},
      on(ev, fn) {{ if (ev === "click") m._click = fn; }},
    }};
    return m;
  }},
  circle() {{ circleCount += 1; return {{ addTo() {{ return this; }} }}; }},
  circleMarker() {{ return {{ addTo() {{ return this; }} }}; }},
}};

state.places = mapPlaces;
state.activeEvents = mapEvents;
state.placeFilters = {{ status: "all", city: "", area: "", neighborhood: "", category: "", rating: "", tag: "", q: "" }};
state.mapUi = {{ showEvents: true, showGps: true, selectedKey: "", boundsFiltered: false }};
wirePlacesViewEvents();
renderPlacesMap();

assert.equal(createdMarkers.length, 3);
assert.equal(circleCount, 1);
assert.equal(byId.get("map-sync-list").children.length, 3);

// Simulate user drag after programmatic fit settles
await new Promise((r) => setTimeout(r, 650));
mapEventsReg.get("dragend")();
assert.equal(byId.get("map-bounds-filter-btn").hidden, false);

byId.get("map-bounds-filter-btn").click();
assert.equal(state.mapUi.boundsFiltered, true);
assert.equal(byId.get("map-sync-list").children.length, 2);
assert.equal(byId.get("map-reset-area-btn").hidden, false);

// Clicking a dimmed pin restores full list & selects it in mobile preview sheet
createdMarkers[1]._click();
assert.equal(state.mapUi.boundsFiltered, false);
assert.equal(state.mapUi.selectedKey, "place:p2");
assert.match(byId.get("map-mobile-pin-sheet").allText(), /Harbor Espresso/);

// ── 3. RADAR-3 Neighborhood Gazetteer & Printable Pocket Outing Sheet (CORE-1) ──
const gazPlaces = [
  {{ id: "p1", name: "Saffron & Salt", category: "Restaurant", price_level: "$$", status: "want", city: "New York", area: "Brooklyn", neighborhood: "Prospect Heights", address: "618 Vanderbilt Ave", recommended_by: "Maya", notes: "Flatbread" }},
  {{ id: "p2", name: "Bramble Bakehouse", category: "Cafe & Bakery", price_level: "$", status: "visited", rating: "Great", city: "New York", area: "Brooklyn", neighborhood: "Prospect Heights", address: "412 Underhill Ave" }},
  {{ id: "p3", name: "Shuttered", category: "Restaurant", status: "want", business_status: "permanently_closed", city: "New York", area: "Brooklyn", neighborhood: "Prospect Heights" }},
  {{ id: "p4", name: "Skipped", category: "Restaurant", status: "passed", city: "New York", area: "Brooklyn", neighborhood: "Prospect Heights" }},
  {{ id: "p5", name: "Orchard Dumpling", category: "Restaurant", price_level: "$", status: "want", city: "New York", area: "Manhattan", neighborhood: "Lower East Side", address: "112 Orchard St" }},
];
const grouped = groupNeighborhoods(gazPlaces, mapEvents, {{ homeArea: "Brooklyn" }});
assert.equal(grouped.length, 2);
assert.equal(grouped[0].area, "Brooklyn");
assert.equal(grouped[0].neighborhoods[0].displayNb, "Prospect Heights");
assert.equal(grouped[0].neighborhoods[0].wantCount, 2);
assert.equal(grouped[0].neighborhoods[0].greatCount, 1);
assert.equal(grouped[0].neighborhoods[0].eventCount, 1);

const bal2 = balancePocketColumns(
  [grouped[0].neighborhoods[0], grouped[1].neighborhoods[0]],
  {{ includeFavorites: true, includeEvents: true }},
);
assert.equal(bal2.left.length, 1);
assert.equal(bal2.right.length, 1);
assert.equal(bal2.totalSpots, 3); // Saffron + Bramble + Orchard (Shuttered excluded!)
assert.equal(bal2.totalEvents, 1);

const balNoFav = balancePocketColumns([grouped[0].neighborhoods[0]], {{ includeFavorites: false, includeEvents: false }});
assert.equal(balNoFav.totalSpots, 1);
assert.equal(balNoFav.totalEvents, 0);

// Render Neighborhoods view, check autofill attrs on checkboxes, preview sheet & printSection()
state.gazetteerPlaces = gazPlaces;
state.activeEvents = mapEvents;
state.gazetteer = {{ selectedKeys: [], sheetOpen: false, includeFavorites: true, includeEvents: true }};
wireNeighborhoodsViewEvents();
renderNeighborhoodsView();

const cbs = byId.get("neighborhoods-index-pane").querySelectorAll("input[type=checkbox]");
assert.equal(cbs.length, 2);
for (const cb of cbs) {{
  assert.equal(cb.getAttribute("autocomplete"), "off");
  assert.equal(cb.getAttribute("data-1p-ignore"), "true");
  assert.equal(cb.getAttribute("data-lpignore"), "true");
  assert.equal(cb.getAttribute("data-bwignore"), "true");
  assert.equal(cb.getAttribute("data-form-type"), "other");
}}

// Select both neighborhoods and preview sheet
cbs[0].checked = true;
cbs[0].dispatchChange();
cbs[1].checked = true;
cbs[1].dispatchChange();
assert.equal(state.gazetteer.selectedKeys.length, 2);
assert.equal(byId.get("nb-open-sheet-btn").disabled, false);

byId.get("nb-open-sheet-btn").click();
assert.equal(byId.get("neighborhoods-pocket-pane").hidden, false);
assert.match(byId.get("radar-pocket-title").textContent, /Prospect Heights & Lower East Side/);
assert.match(byId.get("radar-pocket-columns").allText(), /Saffron & Salt/);
assert.match(byId.get("radar-pocket-columns").allText(), /Print Biennial/);

// Print invokes CORE-1 printSection() and restores body attribute afterprint
byId.get("nb-print-sheet-btn").click();
assert.equal(printCount, 1);
assert.equal(printedBodyAttr, "true");
assert.equal(docBody.getAttribute("data-tb-printing-section"), null);
"""

    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"Radar Wave D runtime test failed:\n{res.stderr}\n{res.stdout}"
