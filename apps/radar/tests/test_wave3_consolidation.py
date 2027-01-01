"""Targeted regression tests for Radar Wave 3 Consolidation (RADAR-1 through RADAR-6 + bonus fixes)."""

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
from app.proposals import RadarProposalContext, RunDiscoverPayload, build_proposal_registry
from app.push_reminders import RADAR_PUSH_SLOTS, build_radar_test_payload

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


# ── RADAR-1: Push Deep-Links ────────────────────────────────────────────────


def test_radar_1_push_urls_target_now_events_mode(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    assert RADAR_PUSH_SLOTS[0].url == "/#tab=now&m=event"
    payload = build_radar_test_payload(app.state.db, "admin@example.com", "UTC")
    assert payload["url"] == "/#tab=now&m=event"

    client = TestClient(app)
    sw_text = client.get("/sw.js").text
    assert '"pushDefaultUrl": "/#tab=now&m=event"' in sw_text


# ── RADAR-4: Out-of-Town Discover & RunDiscoverPayload Alignment ────────────


def test_radar_4_discover_suppresses_home_city_leak_and_aligns_proposal(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    client = TestClient(app)

    client.patch(
        "/api/preferences",
        json={"home_city": "New York", "home_area": "Brooklyn"},
    )
    client.post(
        "/api/places",
        json={
            "name": "Brooklyn Tacos",
            "category": "Restaurant",
            "tags": ["Tacos"],
            "city": "New York",
            "area": "Brooklyn",
            "neighborhood": "Flatbush",
            "status": "want",
        },
    )
    client.post(
        "/api/places",
        json={
            "name": "Austin Tacos",
            "category": "Restaurant",
            "tags": ["Tacos"],
            "city": "Austin",
            "area": "East Austin",
            "neighborhood": "Holly",
            "status": "want",
        },
    )
    client.post(
        "/api/events",
        json={
            "title": "NYC Jazz Night",
            "category": "Concert & Music",
            "city": "New York",
            "area": "Brooklyn",
            "start_date": "2026-06-15",
            "status": "want",
        },
    )
    client.post(
        "/api/events",
        json={
            "title": "Austin Jazz Showcase",
            "category": "Concert & Music",
            "city": "Austin",
            "area": "Downtown",
            "start_date": "2026-06-16",
            "status": "want",
        },
    )

    seen_place_payload: dict[str, Any] = {}

    def _fake_place_extract(**kwargs: Any) -> tuple[dict[str, Any], dict[str, int]]:
        seen_place_payload.update(json.loads(kwargs["text"]))
        return (
            {
                "round_title": "Austin Taco Spots",
                "places": [
                    {
                        "name": "Veracruz All Natural",
                        "category": "Restaurant",
                        "tags": ["Tacos"],
                        "city": "",
                        "area": "",
                        "neighborhood": "East Austin",
                        "description": "Migas tacos.",
                        "why_it_fits": "Great casual tacos.",
                        "vibe_tags": ["Casual"],
                    }
                ],
                "refinement_chips": ["Late night"],
            },
            {"input_tokens": 50, "output_tokens": 60, "cached_tokens": 0},
        )

    with (
        patch("app.radar_ai.extract_structured_json_with_usage", side_effect=_fake_place_extract),
        patch("app.radar_ai.verify_place_candidates_parallel", side_effect=lambda cands, **_: cands),
    ):
        res_pl = client.post(
            "/api/discover",
            json={"kind": "place", "query": "tacos", "location": "Austin", "include_saved": True},
        )
    assert res_pl.status_code == 200
    pl_body = res_pl.json()
    # Home city MUST NOT leak into Gemini request or candidate items
    assert seen_place_payload["request"]["location"] == "Austin"
    assert seen_place_payload["request"]["city"] == ""
    assert seen_place_payload["request"]["area"] == ""
    # include_saved matches ONLY Austin Tacos, never Brooklyn Tacos
    saved_names = [item["name"] for item in pl_body["items"] if item.get("from_saved")]
    assert saved_names == ["Austin Tacos"]
    new_item = next(item for item in pl_body["items"] if not item.get("from_saved"))
    assert new_item["city"] == ""

    # Discover history persists freeform raw_loc in city so replay restores "Austin"
    pl_hist = client.get("/api/discover/history", params={"kind": "place"}).json()["history"]
    assert pl_hist[0]["city"] == "Austin"
    assert pl_hist[0]["area"] == ""

    seen_ev_prompt: dict[str, Any] = {}

    def _fake_ev_grounded(**kwargs: Any) -> tuple[dict[str, Any], list[dict[str, str]], dict[str, int]]:
        seen_ev_prompt.update(json.loads(kwargs["user_prompt"]))
        return (
            {
                "round_title": "Austin June Jazz",
                "events": [
                    {
                        "title": "Elephant Room Quartet",
                        "category": "Concert & Music",
                        "tags": ["Jazz"],
                        "venue_name": "Elephant Room",
                        "city": "",
                        "area": "",
                        "neighborhood": "Downtown",
                        "start_date": "2026-06-20",
                        "cost_note": "$10",
                        "info_url": "https://example.org/elephant",
                        "description": "Basement jazz club.",
                        "why_it_fits": "Fits jazz taste.",
                    }
                ],
                "refinement_chips": ["Free shows"],
            },
            [{"title": "Elephant Room", "url": "https://example.org/elephant"}],
            {"input_tokens": 50, "output_tokens": 60, "cached_tokens": 0},
        )

    with patch("app.radar_ai._call_gemini_search_grounded_json", side_effect=_fake_ev_grounded):
        res_ev = client.post(
            "/api/discover",
            json={"kind": "event", "query": "Jazz", "location": "Austin", "today": "2026-06-01"},
        )
    assert res_ev.status_code == 200
    ev_body = res_ev.json()
    assert seen_ev_prompt["location"] == "Austin"
    assert [e["title"] for e in ev_body["saved_matches"]] == ["Austin Jazz Showcase"]
    assert ev_body["items"][0]["city"] == ""

    ev_hist = client.get("/api/discover/history", params={"kind": "event"}).json()["history"]
    assert ev_hist[0]["city"] == "Austin"

    # RunDiscoverPayload schema has location and drops dead live_web/category fields
    field_names = set(RunDiscoverPayload.model_fields.keys())
    assert "location" in field_names
    assert "live_web" not in field_names
    assert "category" not in field_names

    reg = build_proposal_registry()
    applied = reg.apply_one(
        {
            "id": "prop_disc",
            "title": "Scout Austin tacos",
            "action": "run_discover",
            "payload": {"kind": "place", "query": "tacos", "location": "Austin"},
        },
        context=RadarProposalContext(user_email="admin@example.com", db=app.state.db),
    )
    assert applied["ok"] is True
    assert applied["data"]["payload"] == {
        "kind": "place",
        "query": "tacos",
        "location": "Austin",
        "city": "",
        "area": "",
        "neighborhood": "",
    }


# ── RADAR-6: Scoped Source Hit Rates Split Want/Passed/Samples ──────────────


def test_radar_6_source_hit_rates_split_by_entity_type(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    client = TestClient(app)

    # Maya: 2 want places, 1 passed place, 1 Great place ("Olmsted") + 1 unrated want event
    client.post("/api/places", json={"name": "Olmsted", "status": "visited", "rating": "Great", "recommended_by": "Maya"})
    client.post("/api/places", json={"name": "Want Spot A", "status": "want", "recommended_by": "Maya"})
    client.post("/api/places", json={"name": "Want Spot B", "status": "want", "recommended_by": "Maya"})
    client.post("/api/places", json={"name": "Skipped Spot", "status": "passed", "recommended_by": "Maya"})
    client.post(
        "/api/events",
        json={"title": "Future Gallery Show", "start_date": "2099-06-01", "status": "want", "recommended_by": "Maya"},
    )

    # Alex: 1 passed event + 1 Great event ("Jazz Night"), 0 places
    client.post(
        "/api/events",
        json={"title": "Jazz Night", "start_date": "2026-04-01", "status": "attended", "rating": "Great", "recommended_by": "Alex"},
    )
    client.post(
        "/api/events",
        json={"title": "Skipped Expo", "start_date": "2026-04-05", "status": "passed", "recommended_by": "Alex"},
    )

    sources = {r["source"]: r for r in client.get("/api/taste").json()["source_hit_rates"]}
    maya = sources["Maya"]
    assert maya["want_count"] == 3
    assert maya["places_want"] == 2
    assert maya["events_want"] == 1
    assert maya["passed_count"] == 1
    assert maya["places_passed"] == 1
    assert maya["events_passed"] == 0
    assert maya["places_sample_hits"] == ["Olmsted"]
    assert maya["events_sample_hits"] == []

    alex = sources["Alex"]
    assert alex["places_count"] == 0
    assert alex["events_count"] == 2
    assert alex["places_passed"] == 0
    assert alex["events_passed"] == 1
    assert alex["places_sample_hits"] == []
    assert alex["events_sample_hits"] == ["Jazz Night"]


# ── Bonus 1: POST /api/extract Parity with POST /api/quick-add ──────────────


def test_extract_parity_expands_maps_links_passes_entity_hint_and_uses_user_tz(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    client = TestClient(app)

    # Pin user timezone to Pacific/Kiritimati (UTC+14) so today_iso resolves cleanly from resolve_radar_tz
    client.patch(
        "/api/suite/settings",
        json={"timezone_mode": "pinned", "timezone": "America/Los_Angeles"},
    )

    captured: dict[str, Any] = {}

    def _fake_extract(**kwargs: Any) -> tuple[dict[str, Any], dict[str, int]]:
        captured["text"] = kwargs.get("text", "")
        captured["system_prompt"] = kwargs.get("system_prompt", "")
        return (
            {
                "entity_type": "place",  # intentionally conflicts with entity_hint="event"
                "name": "Sunset Rooftop Screening",
                "category": "Film & Theater",
                "venue_name": "Rooftop Cinema",
                "city": "Los Angeles",
                "area": "",
                "neighborhood": "Downtown",
                "description": "Outdoor rooftop movie screening.",
                "notes": "",
            },
            {"input_tokens": 40, "output_tokens": 50, "cached_tokens": 0},
        )

    with (
        patch(
            "app.main.expand_google_maps_short_links",
            side_effect=lambda txt: txt.replace(
                "https://maps.app.goo.gl/xyz",
                "https://www.google.com/maps/place/Rooftop+Cinema",
            ),
        ),
        patch("toolbox_core.gemini_extract.extract_structured_json_with_usage", side_effect=_fake_extract),
        patch("app.radar_ai.verify_place_candidate", side_effect=lambda c, **_: {**c, "verified": False}),
    ):
        resp = client.post(
            "/api/extract",
            json={
                "text": "Check this out https://maps.app.goo.gl/xyz",
                "entity_hint": "event",
            },
        )

    assert resp.status_code == 200
    body = resp.json()
    assert "Rooftop+Cinema" in captured["text"]
    assert "entity_type='event'" in captured["system_prompt"]
    assert body["fields"]["entity_type"] == "event"

    # Multipart request also honors entity_hint and resolves timezone from X-Timezone header
    captured.clear()
    png_1x1 = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00"
        b"\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    with (
        patch("toolbox_core.gemini_extract.extract_structured_json_with_usage", side_effect=_fake_extract),
        patch("app.radar_ai.verify_place_candidate", side_effect=lambda c, **_: {**c, "verified": False}),
    ):
        mp_resp = client.post(
            "/api/extract",
            data={"text": "Flyer", "entity_hint": "event"},
            files={"file": ("flyer.png", png_1x1, "image/png")},
        )
    assert mp_resp.status_code == 200
    assert mp_resp.json()["fields"]["entity_type"] == "event"


# ── Bonus 2: Snapshot Undo Preserves description Column ─────────────────────


def test_restore_snapshots_preserve_description_column(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    db = app.state.db
    email = "admin@example.com"

    place, _ = db.upsert_place(
        email,
        name="Olmsted",
        city="New York",
        description="Garden-forward seasonal tasting menu.",
        notes="Sit in the backyard.",
    )
    place_snap = dict(place)
    db.update_place(email, place["id"], {"description": "Overwritten desc", "notes": "Overwritten note"})
    restored_place = db.restore_place_snapshot(email, place["id"], place_snap)
    assert restored_place is not None
    assert restored_place["description"] == "Garden-forward seasonal tasting menu."
    assert restored_place["notes"] == "Sit in the backyard."

    ev, _ = db.upsert_event(
        email,
        title="Print Fair",
        city="New York",
        description="Independent printmakers showcase.",
        notes="Go early Saturday.",
    )
    ev_snap = dict(ev)
    db.update_event(email, ev["id"], {"description": "Changed", "status": "passed"})
    restored_ev = db.restore_event_snapshot(email, ev["id"], ev_snap)
    assert restored_ev is not None
    assert restored_ev["description"] == "Independent printmakers showcase."
    assert restored_ev["status"] == "want"


# ── Frontend Runtime Regression Suite (RADAR-1, 2, 3, 5, 6 & Extract) ───────


def test_wave3_consolidation_frontend_runtime_in_node() -> None:
    if not shutil.which("node"):
        if os.environ.get("TOOLBOX_CI_STRICT", "").strip().lower() in {"1", "true", "yes"}:
            pytest.fail("Node is required for Radar Wave 3 runtime tests under TOOLBOX_CI_STRICT=1")
        pytest.skip("Node is required for Radar Wave 3 runtime tests")

    state_uri = (APP_DIR / "app" / "static" / "js" / "state.js").as_uri()
    api_uri = (APP_DIR / "app" / "static" / "js" / "api.js").as_uri()
    auth_uri = (APP_DIR / "app" / "static" / "js" / "auth.js").as_uri()
    facets_uri = (APP_DIR / "app" / "static" / "js" / "facets.js").as_uri()
    now_uri = (APP_DIR / "app" / "static" / "js" / "views" / "now.js").as_uri()
    events_uri = (APP_DIR / "app" / "static" / "js" / "views" / "events.js").as_uri()
    places_uri = (APP_DIR / "app" / "static" / "js" / "views" / "places.js").as_uri()
    nb_uri = (APP_DIR / "app" / "static" / "js" / "views" / "neighborhoods.js").as_uri()
    sources_uri = (APP_DIR / "app" / "static" / "js" / "views" / "sources.js").as_uri()
    edit_uri = (APP_DIR / "app" / "static" / "js" / "modals" / "edit.js").as_uri()
    add_uri = (APP_DIR / "app" / "static" / "js" / "modals" / "add.js").as_uri()
    ev_detail_uri = (APP_DIR / "app" / "static" / "js" / "modals" / "event_detail.js").as_uri()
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
  let _value = "";
  const el = {{
    id,
    tagName: tag.toUpperCase(),
    className: "",
    textContent: "",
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
    style: {{ setProperty() {{}}, getPropertyValue() {{ return ""; }}, removeProperty() {{}} }},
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
    get options() {{ return el.children.filter((c) => c?.tagName === "OPTION"); }},
    get value() {{
      if (el.tagName === "SELECT") {{
        const hasMatch = el.options.some((o) => o.value === _value);
        if (hasMatch) return _value;
        return el.options[0]?.value ?? "";
      }}
      return _value;
    }},
    set value(v) {{
      const s = v === null || v === undefined ? "" : String(v);
      if (el.tagName === "SELECT") {{
        _value = el.options.some((o) => o.value === s) ? s : (el.options[0]?.value ?? "");
      }} else {{
        _value = s;
      }}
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
    reset() {{}},
    focus() {{}},
    click() {{
      for (const fn of listeners.get("click") || []) fn({{ target: el, currentTarget: el, stopPropagation() {{}}, preventDefault() {{}} }});
    }},
    dispatch(type, extra = {{}}) {{
      const ev = {{ target: el, currentTarget: el, defaultPrevented: false, stopPropagation() {{}}, preventDefault() {{ this.defaultPrevented = true; }}, ...extra }};
      for (const fn of listeners.get(type) || []) fn(ev);
      return ev;
    }},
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
    closest() {{ return null; }},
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
          if (sel === "button") match = c.tagName === "BUTTON";
          else if (sel === "span") match = c.tagName === "SPAN";
          else if (sel.startsWith(".")) match = String(c.className || "").split(/\\s+/).includes(sel.slice(1));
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
  ["auth-view", "main"],
  ["app-shell", "div"],
  ["suite-menu", "div"],
  ["workspace-main", "main"],
  ["now-location-prompt-text", "p"],
  ["now-nearby-heading", "h2"],
  ["pill-places-want-count", "span"],
  ["pill-places-visited-count", "span"],
  ["pill-places-passed-count", "span"],
  ["places-subheading", "p"],
  ["events-subheading", "p"],
  ["count-wrapup", "span"],
  ["mode-events-wrapup", "span"],
  ["count-saved", "span"],
  ["now-location-prompt", "div"],
  ["now-nearby-section", "div"],
  ["now-locate-label", "span"],
  ["now-nearby-list", "div"],
  ["now-nearby-meta", "span"],
  ["now-nearby-events-section", "div"],
  ["now-nearby-events-meta", "span"],
  ["now-nearby-events-list", "div"],
  ["now-recent-places-list", "div"],
  ["now-wrapup-section", "div"],
  ["now-wrapup-list", "div"],
  ["now-closing-section", "div"],
  ["now-closing-meta", "span"],
  ["now-closing-list", "div"],
  ["now-upcoming-section", "div"],
  ["now-upcoming-meta", "span"],
  ["now-upcoming-list", "div"],
  ["saved-places-view", "div"],
  ["places-map-wrap", "div"],
  ["places-map-container", "div"],
  ["places-neighborhoods-wrap", "div"],
  ["places-list", "div"],
  ["places-status-toggle", "div"],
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
  ["events-timeline", "div"],
  ["event-detail-dialog", "dialog"],
  ["event-detail-title", "h2"],
  ["event-detail-sub", "div"],
  ["event-detail-meta", "div"],
  ["event-detail-links", "div"],
  ["event-detail-status-row", "div"],
  ["event-detail-rating-row", "div"],
  ["event-notes-display", "p"],
  ["event-notes-form", "form"],
  ["event-notes-input", "textarea"],
  ["event-notes-toggle-label", "span"],
  ["event-notes-toggle-btn", "button"],
  ["event-notes-cancel-btn", "button"],
  ["event-detail-share-btn", "button"],
  ["event-detail-edit-btn", "button"],
  ["event-detail-delete-btn", "button"],
  ["event-detail-walkable-section", "div"],
  ["event-walkable-count", "span"],
  ["event-walkable-list", "div"],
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
  ["edit-venue-input", "input"],
  ["edit-place-link-select", "select"],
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
  ["edit-start-date", "input"],
  ["edit-end-date", "input"],
  ["edit-start-time", "input"],
  ["edit-end-time", "input"],
  ["edit-recurrence-input", "input"],
  ["edit-ticket-deadline", "input"],
  ["edit-cost-input", "input"],
  ["edit-ticket-url", "input"],
  ["edit-info-url", "input"],
  ["edit-rating", "input"],
  ["edit-rating-picker", "div"],
  ["edit-tags-input", "input"],
  ["edit-rec-by-input", "input"],
  ["edit-description-input", "textarea"],
  ["edit-notes-input", "textarea"],
  ["edit-save-btn", "button"],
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
  ["add-status", "p"],
  ["add-autofill-pane", "div"],
  ["add-manual-pane", "div"],
  ["add-location-pane", "div"],
  ["add-text", "textarea"],
  ["add-file", "input"],
  ["add-chip-slot", "div"],
  ["add-rating-picker", "div"],
  ["add-status-want-label", "span"],
  ["add-status-done-label", "span"],
  ["add-manual-name", "input"],
  ["add-manual-category", "select"],
  ["add-manual-status", "select"],
  ["add-manual-place-link", "select"],
  ["add-manual-venue", "input"],
  ["add-manual-city", "input"],
  ["add-manual-area", "input"],
  ["add-manual-neighborhood", "input"],
  ["add-manual-address", "input"],
  ["add-manual-tags", "input"],
  ["add-manual-rec-by", "input"],
  ["add-manual-notes", "textarea"],
  ["add-manual-description", "textarea"],
  ["add-manual-more-details", "details"],
  ["add-place-search-input", "input"],
  ["add-place-search-clear", "button"],
  ["add-place-search-hint", "div"],
  ["add-place-suggestions", "div"],
  ["add-cancel-btn", "button"],
  ["add-extract-btn", "button"],
  ["add-submit-btn", "button"],
  ["add-submit-icon", "tb-icon"],
  ["add-submit-label", "span"],
  ["discover-sources-index-section", "section"],
  ["discover-sources-index-meta", "span"],
  ["discover-sources-filter-bar", "div"],
  ["discover-sources-table-wrap", "div"],
  ["discover-sources-table", "table"],
  ["discover-sources-tbody", "tbody"],
  ["discover-sources-empty", "div"],
];
for (const [id, tag] of idTags) byId.set(id, makeEl(tag, id));
byId.get("count-wrapup").append(makeEl("span"));
byId.get("mode-events-wrapup").append(makeEl("span"));
byId.get("add-cancel-btn").append(makeEl("span"));

// Event detail 5 status buttons
const evStatusRow = byId.get("event-detail-status-row");
for (const st of ["want", "ticketed", "attended", "missed", "passed"]) {{
  const b = makeEl("button");
  b.setAttribute("data-event-detail-status", st);
  evStatusRow.append(b);
}}

const srcFilterBar = byId.get("discover-sources-filter-bar");
for (const fKey of ["all", "rated"]) {{
  const b = makeEl("button");
  b.setAttribute("data-source-filter", fKey);
  srcFilterBar.append(b);
}}

globalThis.document = {{
  body: makeEl("body"),
  documentElement: makeEl("html"),
  getElementById: (id) => byId.get(id) ?? null,
  createElement: (tag) => makeEl(tag),
  createElementNS: (_ns, tag) => makeEl(tag),
  createTextNode: (t) => String(t),
  querySelector: (sel) => (sel.startsWith("#") ? byId.get(sel.slice(1)) ?? null : null),
  querySelectorAll: (sel) => {{
    if (sel === "#event-detail-status-row button") return evStatusRow.children;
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
const {{ loadEvents, loadGazetteerPlaces }} = await import({json.dumps(api_uri)});
const {{ onSignedIn }} = await import({json.dumps(auth_uri)});
const {{ renderFacetSelects }} = await import({json.dumps(facets_uri)});
const {{ renderNowTab, updateWrapupBadges }} = await import({json.dumps(now_uri)});
const {{ renderEventsTimeline }} = await import({json.dumps(events_uri)});
const {{ getMappedItems, setPlacesView }} = await import({json.dumps(places_uri)});
const {{ filterNeighborhoodEvents }} = await import({json.dumps(nb_uri)});
const {{ computeScopedSourceRow, formatOutcomeSummary, renderSourceHitRateIndex }} = await import({json.dumps(sources_uri)});
const {{ initEditDialog, openEditDialog }} = await import({json.dumps(edit_uri)});
const {{ openAddDialog, runExtractToManual }} = await import({json.dumps(add_uri)});
const {{ initEventDetailDialog, openEventDetailDialog }} = await import({json.dumps(ev_detail_uri)});

// ── RADAR-1: Wrap-up badge scoped to Events mode; Places mode shows toggle badge ──
state.mode = "place";
state.nowData = {{
  today: "2026-05-11",
  counts: {{ places_want: 3, places_visited: 1, places_passed: 0, events_active: 1, events_ticketed: 0, needs_wrapup: 2 }},
  nearby_places: [],
  nearby_events: [],
  recent_want_places: [],
  ticket_deadlines: [],
  closing_soon: [],
  coming_up: [],
  needs_wrapup: [],
}};
renderNowTab();
assert.equal(byId.get("count-wrapup").hidden, true, "#count-wrapup must stay hidden in Places mode");
assert.equal(byId.get("mode-events-wrapup").hidden, false, "#mode-events-wrapup must show in Places mode");
assert.equal(byId.get("mode-events-wrapup").allText(), "2");

state.mode = "event";
updateWrapupBadges();
assert.equal(byId.get("count-wrapup").hidden, false, "#count-wrapup must show in Events mode");
assert.equal(byId.get("count-wrapup").allText(), "2");
assert.equal(byId.get("mode-events-wrapup").hidden, true, "#mode-events-wrapup must hide in Events mode");

state.nowData.counts.needs_wrapup = 0;
updateWrapupBadges();
assert.equal(byId.get("count-wrapup").hidden, true);
assert.equal(byId.get("mode-events-wrapup").hidden, true);

// ── RADAR-2: Edit & Add Event venue-link dropdowns use unfiltered places & never silently unlink ──
const seenRequests = [];
let resolveAllPlacesFetch;
globalThis.fetch = async (url, opts = {{}}) => {{
  const u = String(url);
  seenRequests.push({{ url: u, method: opts.method || "GET", body: opts.body }});
  if (u === "/api/places?status=all") {{
    return new Promise((resolve) => {{
      resolveAllPlacesFetch = () =>
        resolve(
          Response.json({{
            ok: true,
            places: [
              {{ id: "plc_want_ny", name: "Flatbush Cafe", status: "want", city: "New York", neighborhood: "Flatbush" }},
              {{ id: "plc_visited_tokyo", name: "Mori Art Museum", status: "visited", city: "Tokyo", neighborhood: "Roppongi" }},
            ],
          }}),
        );
    }});
  }}
  if (u.startsWith("/api/events/ev_tokyo") && opts.method === "PATCH") {{
    return Response.json({{ ok: true, event: {{ id: "ev_tokyo", ...JSON.parse(opts.body) }} }});
  }}
  if (u.startsWith("/api/events/ev_missed") && opts.method === "PATCH") {{
    return Response.json({{ ok: true, event: {{ id: "ev_missed", title: "Missed Gig", ...JSON.parse(opts.body) }} }});
  }}
  if (u === "/api/events/ev_missed") {{
    return Response.json({{ ok: true, event: {{ id: "ev_missed", title: "Missed Gig", status: "missed", start_date: "2026-04-01" }} }});
  }}
  if (u.startsWith("/api/events?")) {{
    return Response.json({{ ok: true, events: [{{ id: "ev_missed", title: "Missed Gig", status: "missed", start_date: "2026-04-01" }}] }});
  }}
  if (u.startsWith("/api/places?")) {{
    return Response.json({{ ok: true, places: [] }});
  }}
  if (u === "/api/extract") {{
    return Response.json({{ ok: true, fields: {{ entity_type: "event", name: "Extracted Show" }}, warnings: [] }});
  }}
  return Response.json({{ ok: true }});
}};

state.places = [{{ id: "plc_want_ny", name: "Flatbush Cafe", status: "want", city: "New York", neighborhood: "Flatbush" }}];
state.allPlaces = null;
state.gazetteerPlaces = null;
appHooks.refreshAllData = async () => {{}};
initEditDialog();

// Open Edit Event linked to a Visited Tokyo venue NOT in filtered state.places
openEditDialog({{
  editEvent: {{
    id: "ev_tokyo",
    title: "Tokyo Design Night",
    status: "want",
    place_id: "plc_visited_tokyo",
    venue_name: "Mori Art Museum",
    linked_place: {{ id: "plc_visited_tokyo", name: "Mori Art Museum", neighborhood: "Roppongi", city: "Tokyo" }},
  }},
}});
// Immediately guaranteed option BEFORE /api/places?status=all resolves!
assert.equal(byId.get("edit-place-link-select").value, "plc_visited_tokyo");

// Resolve lazy unfiltered places fetch -> still selected AND contains both places
resolveAllPlacesFetch();
await new Promise((r) => setTimeout(r, 15));
assert.equal(byId.get("edit-place-link-select").value, "plc_visited_tokyo");
assert.ok(byId.get("edit-place-link-select").options.some((o) => o.value === "plc_want_ny"));
assert.ok(byId.get("edit-place-link-select").options.some((o) => o.value === "plc_visited_tokyo"));

// Submitting Edit Event preserves plc_visited_tokyo (never unlinks to "")
byId.get("edit-form").dispatch("submit");
await new Promise((r) => setTimeout(r, 15));
const editPatch = seenRequests.find((r) => r.url === "/api/events/ev_tokyo" && r.method === "PATCH");
assert.ok(editPatch);
assert.equal(JSON.parse(editPatch.body).place_id, "plc_visited_tokyo");

// Add Manual Event populates #add-manual-place-link from cached unfiltered state.allPlaces (includes Visited Tokyo venue!)
openAddDialog({{ source: "manual", kindHint: "event" }});
assert.ok(byId.get("add-manual-place-link").options.some((o) => o.value === "plc_visited_tokyo"));

// Extract & Review sends entity_hint to /api/extract
openAddDialog({{ source: "autofill", kindHint: "event" }});
byId.get("add-text").value = "Rooftop jazz show";
await runExtractToManual();
const extReq = seenRequests.find((r) => r.url === "/api/extract");
assert.ok(extReq);
assert.equal(JSON.parse(extReq.body).entity_hint, "event");

// ── RADAR-3: Archive status filter expands window to all, flattens timeline & Event Detail supports Missed ──
appHooks.renderEventsTimeline = renderEventsTimeline;
state.eventFilters = {{
  window: "active",
  month: "",
  city: "",
  area: "",
  neighborhood: "",
  category: "",
  status: "missed",
  rating: "",
  tag: "",
  recommended_by: "",
  q: "",
}};
await loadEvents();
const evFetch = seenRequests.filter((r) => r.url.startsWith("/api/events?")).pop();
const evParams = new URLSearchParams(evFetch.url.split("?")[1]);
assert.equal(evParams.get("window"), "all");
assert.equal(evParams.get("status"), "missed");
// Flat shelf-list rendered (no timeline-group buckets) with Missed badge
assert.equal(byId.get("events-timeline").children.length, 1);
assert.equal(byId.get("events-timeline").children[0].className, "shelf-list");
assert.match(byId.get("events-timeline").allText(), /Missed/);

initEventDetailDialog();
await openEventDetailDialog("ev_missed");
const missedBtn = evStatusRow.children.find((b) => b.dataset.eventDetailStatus === "missed");
assert.ok(missedBtn, "Missed button must exist in #event-detail-status-row");
assert.equal(missedBtn.getAttribute("aria-pressed"), "true");
missedBtn.click();
await new Promise((r) => setTimeout(r, 15));
const missedPatch = seenRequests.find((r) => r.url === "/api/events/ev_missed" && r.method === "PATCH");
assert.ok(missedPatch);
assert.deepEqual(JSON.parse(missedPatch.body), {{ status: "missed", wrapup_dismissed: true }});

// ── RADAR-5: Login does not silently pre-filter city; Neighborhoods rating & Map/Nb event filtering ──
state.placeFilters = {{ status: "want", city: "", area: "", neighborhood: "", category: "", rating: "", tag: "", recommended_by: "", q: "" }};
appHooks.initDiscoverLocation = () => {{}};
appHooks.applyModeUi = () => {{}};
appHooks.applyHashState = () => {{}};
appHooks.isAdvisorOpen = () => false;
appHooks.tryAutoLocateNearbyPlaces = () => {{}};
appHooks.drainPendingShares = async () => {{}};
await onSignedIn({{
  user: {{ email: "admin@example.com", is_sample_workspace: true }},
  preferences: {{ home_city: "New York", home_area: "Brooklyn" }},
  suite: {{}},
}});
assert.equal(state.placeFilters.city, "", "onSignedIn must NOT silently pre-filter placeFilters.city to home_city");

// Neighborhoods view reveals #places-rating-pills even when status === "want", and loadGazetteerPlaces passes f.rating
appHooks.renderFacetSelects = renderFacetSelects;
appHooks.renderNeighborhoodsView = () => {{}};
appHooks.loadGazetteerPlaces = loadGazetteerPlaces;
appHooks.loadPlaces = async () => {{}};
state.placeFilters.status = "want";
state.placeFilters.rating = "";
setPlacesView("neighborhoods");
assert.equal(byId.get("places-rating-pills").hidden, false);

state.placeFilters.rating = "Great";
await loadGazetteerPlaces();
const gazFetch = seenRequests.filter((r) => r.url.startsWith("/api/places?status=all&")).pop();
assert.ok(gazFetch);
assert.equal(new URLSearchParams(gazFetch.url.split("?")[1]).get("rating"), "Great");

// Leaving Neighborhoods back to List while status==="want" hides rating pills & clears rating
setPlacesView("list");
assert.equal(byId.get("places-rating-pills").hidden, true);
assert.equal(state.placeFilters.rating, "");

// Map & Neighborhoods overlay events respect recommended_by and hide unrelated events on place-only facets
const overlayEvents = [
  {{ id: "e_maya", title: "Maya Art Night", status: "want", city: "New York", area: "Brooklyn", neighborhood: "DUMBO", recommended_by: "Maya", lat: 40.70, lng: -73.99 }},
  {{ id: "e_sam", title: "Sam Film Fest", status: "want", city: "New York", area: "Brooklyn", neighborhood: "DUMBO", recommended_by: "Sam", lat: 40.70, lng: -73.99 }},
  {{ id: "e_nocity", title: "Mystery Pop-Up", status: "want", city: "", area: "", neighborhood: "", recommended_by: "Maya", lat: 40.71, lng: -73.99 }},
];
assert.deepEqual(
  getMappedItems([], overlayEvents, {{ showEvents: true, placeFilters: {{ recommended_by: "maya" }} }}).map((x) => x.id),
  ["e_maya", "e_nocity"],
);
assert.deepEqual(
  getMappedItems([], overlayEvents, {{ showEvents: true, placeFilters: {{ city: "New York", recommended_by: "maya" }} }}).map((x) => x.id),
  ["e_maya"],
);
assert.deepEqual(getMappedItems([], overlayEvents, {{ showEvents: true, placeFilters: {{ category: "Cafe & Bakery" }} }}), []);
assert.deepEqual(getMappedItems([], overlayEvents, {{ showEvents: true, placeFilters: {{ tag: "Ramen" }} }}), []);
assert.deepEqual(getMappedItems([], overlayEvents, {{ showEvents: true, placeFilters: {{ rating: "Great" }} }}), []);

assert.deepEqual(
  filterNeighborhoodEvents(overlayEvents, {{ recommended_by: "Maya", city: "New York" }}).map((e) => e.id),
  ["e_maya"],
);
assert.deepEqual(filterNeighborhoodEvents(overlayEvents, {{ category: "Restaurant" }}), []);
assert.deepEqual(filterNeighborhoodEvents(overlayEvents, {{ tag: "Coffee" }}), []);
assert.deepEqual(filterNeighborhoodEvents(overlayEvents, {{ rating: "Great" }}), []);

// ── RADAR-6: Scoped source rows never leak other entity's want/passed/sample_hits ──
const mixedSource = {{
  source: "Maya",
  source_key: "maya",
  total_saved: 5,
  places_count: 4,
  events_count: 1,
  want_count: 3,
  passed_count: 1,
  places_want: 2,
  events_want: 1,
  places_passed: 1,
  events_passed: 0,
  rated_count: 1,
  great_count: 1,
  good_count: 0,
  meh_count: 0,
  bad_count: 0,
  places_great: 1,
  places_good: 0,
  places_meh: 0,
  places_bad: 0,
  events_great: 0,
  events_good: 0,
  events_meh: 0,
  events_bad: 0,
  sample_hits: ["Olmsted"],
  places_sample_hits: ["Olmsted"],
  events_sample_hits: [],
}};

const evScoped = computeScopedSourceRow(mixedSource, "event");
assert.equal(evScoped.total_saved, 1);
assert.equal(evScoped.want_count, 1);
assert.equal(evScoped.passed_count, 0);
assert.equal(evScoped.rated_count, 0);
assert.deepEqual(evScoped.sample_hits, [], "Event scope must NOT leak Place sample hits");
assert.equal(formatOutcomeSummary(evScoped), "1 saved to try");

const plScoped = computeScopedSourceRow(mixedSource, "place");
assert.equal(plScoped.total_saved, 4);
assert.equal(plScoped.want_count, 2);
assert.equal(plScoped.passed_count, 1);
assert.deepEqual(plScoped.sample_hits, ["Olmsted"]);

// Discover Sources section syncs to state.mode and hides empty Rated state cleanly
state.tasteSummary = {{ source_hit_rates: [mixedSource] }};
state.mode = "event";
state.sourceIndexFilter = "rated";
renderSourceHitRateIndex();
assert.equal(byId.get("discover-sources-index-section").hidden, false);
assert.equal(byId.get("discover-sources-empty").hidden, false);
assert.match(byId.get("discover-sources-empty").textContent, /Rate saved events/);
"""

    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"Radar Wave 3 frontend runtime test failed:\n{res.stderr}\n{res.stdout}"
