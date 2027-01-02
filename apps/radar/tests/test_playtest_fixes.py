"""Regression tests for Radar playtest findings (X5, X6, X8, 10.56–10.59)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

APP_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_DIR.parents[1]
STATIC_DIR = APP_DIR / "app" / "static"


def test_playtest_html_css_and_toast_contracts() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    advisor_js = (STATIC_DIR / "js" / "advisor.js").read_text(encoding="utf-8")
    nb_js = (STATIC_DIR / "js" / "views" / "neighborhoods.js").read_text(encoding="utf-8")
    sources_js = (STATIC_DIR / "js" / "views" / "sources.js").read_text(encoding="utf-8")

    # 10.59: Strictly ONE <main> landmark in DOM; auth gate uses <div>
    assert len(re.findall(r"<main\b", html)) == 1
    assert '<div id="auth-view" class="auth-gate" hidden>' in html

    # R2-X4: Compact single-row text-only .tb-mobile-bottom-nav (zero decorative icons) with synced Saved count badge
    mobile_nav = re.search(r'<nav id="mobile-bottom-nav"[^>]*>(.*?)</nav>', html, re.S)
    assert mobile_nav is not None
    assert "<tb-icon" not in mobile_nav.group(1)
    assert 'class="tb-bnav-label"' in mobile_nav.group(1)
    assert 'id="mobile-saved-count"' in mobile_nav.group(1)
    assert 'setCountBadge($("mobile-saved-count")' in app_js
    assert ".mobile-bottom-nav.tb-mobile-bottom-nav" not in css
    assert ".mobile-nav-btn" not in css

    # X6: Boot closed, + New button, visible thread bar on single thread, stacked starter cards
    assert 'id="workspace-layout" class="workspace-layout advisor-collapsed"' in html
    assert 'aria-expanded="false"' in html
    assert 'id="chat-reset-btn"' in html and "<span>+ New</span>" in html
    assert 'id="advisor-prompts" class="advisor-prompts"' in html
    assert 'advisor-prompts tb-chip-bar' not in html
    assert ".advisor-prompts" not in css
    assert "hideThreadBarWhenSingle: false" in advisor_js

    # 10.56: Mobile status filter chips wrap cleanly
    assert "flex-wrap: nowrap" not in css.split("@media (max-width: 440px)")[1]
    assert ".status-pills {\n      flex-wrap: wrap;" in css

    # 10.57: No duplicate Sheet button, no undefined aria-label
    assert "nb.label" not in nb_js
    assert "nb.displayNb" in nb_js
    assert "nb-solo-sheet-btn" not in nb_js
    assert ".nb-solo-sheet-btn" not in css

    # 10.58: Outcomes text left-aligned without .tb-table-wrapper .num right-align override
    assert 'source-outcomes-text num' not in sources_js
    assert "align-items: flex-start;" in css

    # 10.59: Clean labels, neutral placeholders, deduplicated shortcuts, notes icon IDs
    assert "Rating (Picks Scale)" not in html
    assert 'aria-label="Picks rating"' not in html
    for nyc_placeholder in (
        'placeholder="Brooklyn"',
        'placeholder="Flatbush"',
        'placeholder="New York"',
        'placeholder="Brooklyn Museum"',
        'placeholder="e.g. Brooklyn Museum"',
    ):
        assert nyc_placeholder not in html
    assert app_js.count("Toggle AI Scout drawer") == 1
    assert 'id="place-notes-toggle-icon"' in html
    assert 'id="event-notes-toggle-icon"' in html

    # X8: Noisy/redundant success & status-narration toasts removed
    all_js = "\n".join(p.read_text(encoding="utf-8") for p in sorted((STATIC_DIR / "js").rglob("*.js")))
    for noisy in (
        'showToast(`Added "${name}".`',
        'showToast(`Updated "${name}".`',
        'showToast(`Deleted "${place.name}".`',
        'showToast(`Deleted "${ev.title}".`',
        'showToast("Saved pass reason."',
        '"Refreshed place details."',
        'showToast(`Location set to ${label}.`',
        'showToast(`Passed on "${item.name}".`',
        'showToast(`Marked "${ev.title}" as Missed.`',
    ):
        assert noisy not in all_js, f"Redundant toast still present: {noisy}"


def test_playtest_frontend_runtime_in_node() -> None:
    if not shutil.which("node"):
        if os.environ.get("TOOLBOX_CI_STRICT", "").strip().lower() in {"1", "true", "yes"}:
            pytest.fail("Node is required for Radar playtest runtime tests under TOOLBOX_CI_STRICT=1")
        pytest.skip("Node is required for Radar playtest runtime tests")

    state_uri = (STATIC_DIR / "js" / "state.js").as_uri()
    advisor_uri = (STATIC_DIR / "js" / "advisor.js").as_uri()
    now_uri = (STATIC_DIR / "js" / "views" / "now.js").as_uri()
    places_uri = (STATIC_DIR / "js" / "views" / "places.js").as_uri()
    nb_uri = (STATIC_DIR / "js" / "views" / "neighborhoods.js").as_uri()
    sources_uri = (STATIC_DIR / "js" / "views" / "sources.js").as_uri()
    pl_detail_uri = (STATIC_DIR / "js" / "modals" / "place_detail.js").as_uri()
    ev_detail_uri = (STATIC_DIR / "js" / "modals" / "event_detail.js").as_uri()
    edit_uri = (STATIC_DIR / "js" / "modals" / "edit.js").as_uri()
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
    scope: "",
    returnValue: "",
    dataset: {{}},
    children: [],
    parentElement: null,
    parentNode: null,
    onclick: null,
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
      const ev = {{ target: el, currentTarget: el, stopPropagation() {{}}, preventDefault() {{}} }};
      if (typeof el.onclick === "function") el.onclick(ev);
      for (const fn of listeners.get("click") || []) fn(ev);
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
          else if (sel === "tb-icon") match = c.tagName === "TB-ICON";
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
  ["workspace-main", "main"],
  ["app-shell", "div"],
  ["workspace-layout", "div"],
  ["advisor-pane", "aside"],
  ["advisor-resizer", "div"],
  ["advisor-scrim", "div"],
  ["toggle-advisor-btn", "button"],
  ["chat-close-btn", "button"],
  ["chat-reset-btn", "button"],
  ["advisor-thread-bar", "div"],
  ["chat-thread-select", "select"],
  ["chat-delete-thread-btn", "button"],
  ["advisor-messages", "div"],
  ["advisor-prompts", "div"],
  ["advisor-form", "form"],
  ["advisor-input", "textarea"],
  ["advisor-send-btn", "button"],
  ["advisor-cancel-btn", "button"],
  ["now-location-prompt-text", "p"],
  ["now-nearby-heading", "h2"],
  ["pill-places-want-count", "span"],
  ["pill-places-visited-count", "span"],
  ["pill-places-passed-count", "span"],
  ["places-subheading", "p"],
  ["events-subheading", "p"],
  ["count-wrapup", "span"],
  ["mobile-count-wrapup", "span"],
  ["mode-events-wrapup", "span"],
  ["count-saved", "span"],
  ["mobile-saved-count", "span"],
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
  ["places-list", "div"],
  ["saved-places-view", "div"],
  ["places-neighborhoods-wrap", "div"],
  ["nb-sheet-bar", "div"],
  ["nb-selected-summary", "strong"],
  ["nb-selected-hint", "span"],
  ["nb-open-sheet-btn", "button"],
  ["nb-open-sheet-label", "span"],
  ["nb-clear-selection-btn", "button"],
  ["neighborhoods-index-pane", "div"],
  ["neighborhoods-pocket-pane", "div"],
  ["discover-sources-index-section", "section"],
  ["discover-sources-index-meta", "span"],
  ["discover-sources-table-wrap", "div"],
  ["discover-sources-tbody", "tbody"],
  ["discover-sources-empty", "div"],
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
  ["place-notes-toggle-btn", "button"],
  ["place-notes-toggle-icon", "tb-icon"],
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
  ["event-detail-dialog", "dialog"],
  ["event-detail-title", "h2"],
  ["event-detail-sub", "div"],
  ["event-detail-meta", "div"],
  ["event-detail-links", "div"],
  ["event-detail-rating-row", "div"],
  ["event-notes-display", "p"],
  ["event-notes-form", "form"],
  ["event-notes-input", "textarea"],
  ["event-notes-toggle-btn", "button"],
  ["event-notes-toggle-icon", "tb-icon"],
  ["event-notes-toggle-label", "span"],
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
];
for (const [id, tag] of idTags) byId.set(id, makeEl(tag, id));
byId.get("count-wrapup").append(makeEl("span"));
byId.get("mobile-count-wrapup").append(makeEl("span"));
byId.get("mode-events-wrapup").append(makeEl("span"));
byId.get("place-notes-toggle-icon").setAttribute("name", "plus");
byId.get("event-notes-toggle-icon").setAttribute("name", "plus");

globalThis.document = {{
  body: makeEl("body"),
  documentElement: makeEl("html"),
  getElementById: (id) => byId.get(id) ?? null,
  createElement: (tag) => makeEl(tag),
  createElementNS: (_ns, tag) => makeEl(tag),
  createTextNode: (t) => String(t),
  querySelector: (sel) => (sel.startsWith("#") ? byId.get(sel.slice(1)) ?? null : null),
  querySelectorAll: () => [],
  addEventListener: () => {{}},
  removeEventListener: () => {{}},
}};
globalThis.window = {{
  innerWidth: 1280,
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
const {{ initAdvisor, ensureAdvisorLoaded }} = await import({json.dumps(advisor_uri)});
const {{ renderNowTab }} = await import({json.dumps(now_uri)});
const {{ renderPlacesList }} = await import({json.dumps(places_uri)});
const {{ renderNeighborhoodsView }} = await import({json.dumps(nb_uri)});
const {{ renderSourceHitRateIndex }} = await import({json.dumps(sources_uri)});
const {{ openPlaceDetailDialog }} = await import({json.dumps(pl_detail_uri)});
const {{ openEventDetailDialog }} = await import({json.dumps(ev_detail_uri)});
const {{ initEditDialog, openEditDialog }} = await import({json.dumps(edit_uri)});

// ── 10.57: Neighborhoods card has valid aria-label & single Sheet trigger ──
state.gazetteerPlaces = [
  {{ id: "p1", name: "Coava Coffee", category: "Cafe & Bakery", status: "want", city: "Portland", area: "Southeast", neighborhood: "Buckman" }},
];
state.activeEvents = [];
renderNeighborhoodsView();
const nbCard = byId.get("neighborhoods-index-pane").querySelector(".nb-card");
const nbActions = nbCard.querySelector(".tb-card-actions");
assert.equal(nbActions.getAttribute("aria-label"), "Actions for Buckman");
assert.doesNotMatch(nbActions.getAttribute("aria-label") || "", /undefined/);
const footerBtnTexts = nbActions.querySelectorAll("button").map((b) => b.allText());
assert.deepEqual(footerBtnTexts, ["List", "Map"]);

// ── 10.58: Outcomes text cell does not carry right-aligning .num class ──
state.mode = "place";
state.sourceIndexFilter = "all";
state.tasteSummary = {{
  source_hit_rates: [
    {{
      source: "Maya",
      source_key: "maya",
      total_saved: 2,
      places_count: 2,
      events_count: 0,
      want_count: 0,
      passed_count: 0,
      places_want: 0,
      places_passed: 0,
      rated_count: 2,
      great_count: 2,
      good_count: 0,
      meh_count: 0,
      bad_count: 0,
      places_great: 2,
      places_good: 0,
      places_meh: 0,
      places_bad: 0,
      hit_count: 2,
      hit_rate_pct: 100,
      great_rate_pct: 100,
      sample_hits: ["Coava Coffee"],
      places_sample_hits: ["Coava Coffee"],
      events_sample_hits: [],
    }},
  ],
}};
renderSourceHitRateIndex();
const outSpan = byId.get("discover-sources-tbody").querySelector(".source-outcomes-text");
assert.ok(outSpan);
assert.equal(outSpan.className, "source-outcomes-text");

// ── 10.59: Saved subheading reconciles Saved 11 vs 1 passed ──
state.mode = "place";
state.nowData = {{
  today: "2026-05-11",
  counts: {{ places_want: 6, places_visited: 5, places_passed: 1, events_active: 3, events_ticketed: 1, needs_wrapup: 2 }},
  nearby_places: [],
  nearby_events: [],
  recent_want_places: [],
  ticket_deadlines: [],
  closing_soon: [],
  coming_up: [],
  needs_wrapup: [],
}};
renderNowTab();
assert.equal(byId.get("places-subheading").textContent, "11 saved (6 want to go, 5 visited) · 1 passed");
// Wrapup mobile badge also stays hidden in Places mode & appears in Events mode
assert.equal(byId.get("mobile-count-wrapup").hidden, true);
state.mode = "event";
renderNowTab();
assert.equal(byId.get("mobile-count-wrapup").hidden, false);
assert.equal(byId.get("mobile-count-wrapup").allText(), "2");

// ── 10.59: Empty Saved tab shows crisp empty message + Add Place CTA when unfiltered ──
let openedAddKind = "";
appHooks.openAddDialog = (opts) => {{ openedAddKind = opts?.kindHint || ""; }};
state.places = [];
state.placeFilters = {{ status: "want", city: "", area: "", neighborhood: "", category: "", rating: "", tag: "", recommended_by: "", q: "" }};
renderPlacesList();
assert.doesNotMatch(byId.get("places-list").allText(), /No matching places/);
const addCta = byId.get("places-list").querySelector("button");
assert.ok(addCta, "Unfiltered empty Saved Places must render an Add Place CTA button");
assert.match(addCta.allText(), /Add Place/);
addCta.click();
assert.equal(openedAddKind, "place");

state.placeFilters.q = "ramen";
renderPlacesList();
assert.match(byId.get("places-list").allText(), /No matching places\\./);
assert.equal(byId.get("places-list").querySelector("button"), null);

// ── 10.59: Edit Notes uses edit icon when notes exist; Cancel Edit leaves Detail open & Save refreshes Detail ──
let placeRecord = {{ id: "p_1", name: "Coava Coffee", category: "Cafe & Bakery", status: "want", notes: "Order pour-over", visits: [] }};
let eventRecord = {{ id: "e_1", title: "Night Market", category: "Festival & Market", status: "want", notes: "" }};

globalThis.fetch = async (url, opts = {{}}) => {{
  const u = String(url);
  if (u === "/api/places/p_1" && (!opts.method || opts.method === "GET")) {{
    return Response.json({{ ok: true, place: placeRecord, events: [] }});
  }}
  if (u === "/api/places/p_1" && opts.method === "PATCH") {{
    const body = JSON.parse(opts.body);
    placeRecord = {{ ...placeRecord, ...body }};
    return Response.json({{ ok: true, place: placeRecord }});
  }}
  if (u === "/api/events/e_1") {{
    return Response.json({{ ok: true, event: eventRecord }});
  }}
  if (u === "/api/advisor/threads") {{
    return Response.json({{ threads: [{{ id: "t-1", title: "AI Scout" }}] }});
  }}
  if (u === "/api/advisor/threads/t-1/messages") {{
    return Response.json({{ messages: [] }});
  }}
  return Response.json({{ ok: true }});
}};

appHooks.openEditDialog = openEditDialog;
appHooks.openPlaceDetailDialog = openPlaceDetailDialog;
appHooks.refreshAllData = async () => {{}};
initEditDialog();

await openPlaceDetailDialog("p_1");
assert.equal(byId.get("place-notes-toggle-label").textContent, "Edit Notes");
assert.equal(byId.get("place-notes-toggle-icon").getAttribute("name"), "edit");

await openEventDetailDialog("e_1");
assert.equal(byId.get("event-notes-toggle-label").textContent, "Add Notes");
assert.equal(byId.get("event-notes-toggle-icon").getAttribute("name"), "plus");

// Click Edit inside Place Detail -> both dialogs open; canceling Edit leaves Place Detail open
assert.equal(byId.get("place-detail-dialog").open, true);
byId.get("place-detail-edit-btn").click();
assert.equal(byId.get("edit-dialog").open, true);
assert.equal(byId.get("place-detail-dialog").open, true);
byId.get("edit-dialog").close();
assert.equal(byId.get("edit-dialog").open, false);
assert.equal(byId.get("place-detail-dialog").open, true);

// Saving Edit closes Edit and refreshes open Place Detail with updated name
byId.get("place-detail-edit-btn").click();
byId.get("edit-name-input").value = "Coava Coffee Roasters";
byId.get("edit-form").dispatch("submit");
await new Promise((r) => setTimeout(r, 20));
assert.equal(byId.get("edit-dialog").open, false);
assert.equal(byId.get("place-detail-dialog").open, true);
assert.equal(byId.get("place-detail-title").textContent, "Coava Coffee Roasters");

// ── X6: Thread bar stays visible even with a single thread ──
initAdvisor();
await ensureAdvisorLoaded();
assert.equal(byId.get("advisor-thread-bar").hidden, false);
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"Radar playtest frontend runtime test failed:\n{res.stderr}\n{res.stdout}"
