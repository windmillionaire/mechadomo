"""Server & client URL sanitization defense-in-depth tests for Picks."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import make_settings
from fastapi.testclient import TestClient

from app.db import PicksDB
from app.main import create_app

APP_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_DIR.parents[1]


def test_picks_server_rejects_and_strips_unsafe_urls(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, dev_bypass_email="admin@example.com")
    client = TestClient(create_app(settings=settings))

    for bad_url in ("javascript:alert(1)", "data:text/html,<script>alert(1)</script>"):
        r1 = client.post(
            "/api/library",
            json={"medium": "movie", "title": "Unsafe Cover", "cover_url": bad_url},
        )
        assert r1.status_code == 400
        r2 = client.post(
            "/api/library",
            json={"medium": "movie", "title": "Unsafe Trailer", "trailer_url": bad_url},
        )
        assert r2.status_code == 400

    csv_text = (
        "Name,Director,Release Year,Trailer,Watched\n"
        "Data Trailer Film,Director,2024,data:text/html,<svg onload=alert(1)>,false\n"
    )
    imp = client.post("/api/library/import-csv", json={"medium": "movie", "csv_text": csv_text})
    assert imp.status_code == 200
    items = client.get("/api/library?medium=movie").json()["items"]
    imported = next(i for i in items if i["title"] == "Data Trailer Film")
    assert imported["trailer_url"] == ""

    db = PicksDB(settings.db_path)
    db.update_item_sync_state(
        "admin@example.com",
        imported["id"],
        status="synced",
        external_id="sync_1",
        external_url="data:text/html,evil",
    )
    refetched = db.get_item("admin@example.com", imported["id"])
    assert refetched is not None
    assert refetched["external_url"] == ""


def test_picks_client_url_sanitization_in_node() -> None:
    if not shutil.which("node"):
        if os.environ.get("TOOLBOX_CI_STRICT", "").strip().lower() in {"1", "true", "yes"}:
            pytest.fail("Node is required for Picks client sanitization tests under TOOLBOX_CI_STRICT=1")
        pytest.skip("Node is required for Picks client sanitization tests")

    explore_uri = (APP_DIR / "app" / "static" / "js" / "views" / "explore.js").as_uri()
    library_uri = (APP_DIR / "app" / "static" / "js" / "views" / "library.js").as_uri()
    settings_uri = (APP_DIR / "app" / "static" / "js" / "views" / "settings.js").as_uri()
    items_uri = (APP_DIR / "app" / "static" / "js" / "modals" / "items.js").as_uri()
    dom_uri = (APP_DIR / "app" / "static" / "js" / "dom.js").as_uri()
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
    src: "",
    href: "",
    alt: "",
    loading: "",
    target: "",
    rel: "",
    hidden: false,
    disabled: false,
    open: false,
    dataset: {{}},
    showModal() {{ el.open = true; }},
    close() {{ el.open = false; }},
    hasAttribute(k) {{ return attrs.has(k); }},
    children: [],
    get childElementCount() {{ return el.children.length; }},
    querySelector() {{ return null; }},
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
    addEventListener() {{}},
    removeEventListener() {{}},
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
    findByClass(cls) {{
      const out = [];
      const walk = (n) => {{
        if (!n || typeof n !== "object") return;
        if (String(n.className || "").split(/\\s+/).includes(cls)) out.push(n);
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
  "desktop-want-badge",
  "mobile-want-badge",
  "pill-want-count",
  "pill-consumed-count",
  "pill-passed-count",
  "shelf-subheading",
  "panel-shelf",
  "shelf-list",
  "nightstand-section",
  "nightstand-grid",
  "nightstand-heading",
  "nightstand-cap-badge",
  "nightstand-hint",
  "draw-section",
  "draw-grid",
  "draw-short-label",
  "backlog-header",
  "backlog-heading",
  "backlog-count",
  "panel-explore",
  "explore-home",
  "trail-view",
  "explore-loading",
  "explore-loading-title",
  "explore-loading-sub",
  "picks-grid",
  "trail-title",
  "trail-meta",
  "trail-breadcrumbs",
  "trail-refiners",
  "trail-branch-rail",
  "pivot-chips",
  "genres-grid",
  "recent-trails-section",
  "recent-trails-list",
  "sync-dialog",
  "sync-dialog-title",
  "sync-dialog-body",
  "sync-status-badge",
  "sync-meta-rows",
  "sync-pending-list",
  "sync-pull-btn",
  "sync-full-pull-btn",
  "sync-flush-btn",
  "sync-feedback-msg",
  "item-detail-dialog",
  "item-detail-kicker",
  "item-detail-content",
  "item-detail-foot",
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
  location: {{ origin: "http://127.0.0.1:8200" }},
  matchMedia: () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }}),
  addEventListener: () => {{}},
  removeEventListener: () => {{}},
  requestAnimationFrame: (fn) => {{ fn(); return 1; }},
  cancelAnimationFrame: () => {{}},
  setTimeout: () => 1,
  clearTimeout: () => {{}},
}};
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};
globalThis.CSS = {{ supports: () => false }};
globalThis.HTMLDialogElement = class HTMLDialogElement {{}};

const {{ buildPickCard, computeTrailBranchGroups, refineExploration, renderProgramNotesContent, renderTrailView, startExploration }} = await import({json.dumps(explore_uri)});
const {{ renderShelfList, sortLibraryItems, updateCountsUi }} = await import({json.dumps(library_uri)});
const {{ renderSyncBadges }} = await import({json.dumps(settings_uri)});
const {{ clearEnrichCache, itemNeedsEnrich, openItemDetailDialog }} = await import({json.dumps(items_uri)});
const {{ parseLengthRefinerLimit, parseLengthValue }} = await import({json.dumps(dom_uri)});
const {{ appHooks, state }} = await import({json.dumps(state_uri)});

// 1. explore.js blocks unsafe cover_url and trailer_url (falling back to safe ephemeral search links)
const badCard = buildPickCard({{
  medium: "movie",
  title: "Injected Film",
  creator: "Someone",
  cover_url: "javascript:alert(1)",
  trailer_url: "data:text/html,<script>alert(2)</script>",
  genres: ["Drama"],
}});
assert.equal(badCard.findAllByTag("img").length, 0, "Unsafe cover_url must fall back to placeholder");
assert.equal(badCard.findByClass("pick-cover-placeholder").length, 1);
const badLinks = badCard.findAllByTag("a");
assert.equal(badLinks.length, 2, "Movie card renders safe ephemeral Search Trailer + Google links");
assert.ok(badLinks[0].href.startsWith("https://www.youtube.com/results?search_query="));
assert.ok(badLinks[0].findAllByTag("span")[0].textContent === "Search Trailer");
assert.ok(badLinks[1].href.startsWith("https://www.google.com/search?q="));

const protoRelCard = buildPickCard({{
  medium: "movie",
  title: "Protocol Relative",
  cover_url: "//evil.example/poster.jpg",
  trailer_url: "vbscript:evil()",
}});
assert.equal(protoRelCard.findAllByTag("img").length, 0);
const protoRelLinks = protoRelCard.findAllByTag("a");
assert.equal(protoRelLinks.length, 2);
assert.ok(protoRelLinks[0].href.startsWith("https://www.youtube.com/results?search_query="));
assert.ok(protoRelLinks[1].href.startsWith("https://www.google.com/search?q="));

// Book card with unsafe cover renders only Google link (never a trailer link)
const badBookCard = buildPickCard({{
  medium: "book",
  title: "Injected Book",
  cover_url: "javascript:alert(1)",
}});
assert.equal(badBookCard.findAllByTag("img").length, 0);
assert.equal(badBookCard.findAllByTag("a").length, 1);
assert.ok(badBookCard.findAllByTag("a")[0].href.startsWith("https://www.google.com/search?q="));

// 2. explore.js preserves valid https cover_url and real watch?v= trailer_url alongside Google search link
const goodCard = buildPickCard({{
  medium: "movie",
  title: "Past Lives",
  creator: "Celine Song",
  cover_url: "https://image.tmdb.org/t/p/w342/poster.jpg",
  trailer_url: "https://www.youtube.com/watch?v=kA244xewjcI",
}});
const imgs = goodCard.findAllByTag("img");
assert.equal(imgs.length, 1);
assert.equal(imgs[0].src, "https://image.tmdb.org/t/p/w342/poster.jpg");
const links = goodCard.findAllByTag("a");
assert.equal(links.length, 2);
assert.equal(links[0].href, "https://www.youtube.com/watch?v=kA244xewjcI");
assert.equal(links[0].findAllByTag("span")[0].textContent, "Trailer");
assert.ok(links[1].href.startsWith("https://www.google.com/search?q="));

// 3. library.js validates external_url before rendering Synced anchor
state.shelfStatus = "consumed";
state.shelfItems = [
  {{
    id: "item_bad_js",
    medium: "movie",
    title: "Evil Synced JS",
    status: "consumed",
    external_sync_status: "synced",
    external_url: "javascript:alert(1)",
  }},
  {{
    id: "item_bad_data",
    medium: "movie",
    title: "Evil Synced Data",
    status: "consumed",
    external_sync_status: "synced",
    external_url: "data:text/html,boom",
  }},
  {{
    id: "item_good",
    medium: "movie",
    title: "Safe Synced",
    status: "consumed",
    external_sync_status: "synced",
    external_url: "https://letterboxd.com/film/past-lives/",
  }},
];
renderShelfList();
const shelfList = byId.get("shelf-list");
const cards = shelfList.children;
assert.equal(cards.length, 3);
assert.equal(cards[0].findAllByTag("a").length, 0, "javascript: external_url must not render anchor");
assert.ok(cards[0].findAllByTag("span").some((s) => s.textContent === "Synced"));
assert.equal(cards[1].findAllByTag("a").length, 0, "data: external_url must not render anchor");
assert.ok(cards[1].findAllByTag("span").some((s) => s.textContent === "Synced"));
const goodLinks = cards[2].findAllByTag("a");
assert.equal(goodLinks.length, 1);
assert.equal(goodLinks[0].href, "https://letterboxd.com/film/past-lives/");

// 4. PICKS-1: Nightstand cover sanitization, inline Finish & Rate autofill attributes, parseLengthValue & CORE-2 sortLibraryItems
assert.equal(parseLengthValue("~245 pp.", "book"), 245);
assert.equal(parseLengthValue("2h 03m", "movie"), 123);
assert.equal(parseLengthValue("95 min", "movie"), 95);
assert.equal(parseLengthValue("", "book"), null);

const sortedShort = sortLibraryItems(
  [
    {{ id: "a", title: "Long", medium: "book", runtime_or_pages: "400 pp.", release_year: 2020 }},
    {{ id: "b", title: "Missing", medium: "book", runtime_or_pages: "", release_year: null }},
    {{ id: "c", title: "Short", medium: "book", runtime_or_pages: "116 pp.", release_year: 1970 }},
  ],
  "shortest",
  "book",
);
assert.deepEqual(sortedShort.map((x) => x.id), ["c", "a", "b"]);

state.medium = "book";
state.shelfStatus = "want";
state.stackCap = 3;
state.stackItems = [
  {{
    id: "st_bad",
    medium: "book",
    title: "Evil Stack Cover",
    status: "want",
    stack_rank: 1,
    in_progress: true,
    cover_url: "javascript:alert(1)",
    genres: ["Crime"],
  }},
];
state.shelfItems = [
  ...state.stackItems,
  {{
    id: "bk_good",
    medium: "book",
    title: "Safe Backlog Cover",
    status: "want",
    stack_rank: null,
    in_progress: false,
    cover_url: "https://covers.openlibrary.org/b/id/123-M.jpg",
    runtime_or_pages: "185 pp.",
    genres: ["Crime"],
  }},
];
state.unpinnedWantPool = [state.shelfItems[1]];
state.finishingItemId = "st_bad";
renderShelfList();

const stackGrid = byId.get("nightstand-grid");
assert.equal(stackGrid.findAllByTag("img").length, 0, "Unsafe stack cover_url must not render <img>");
const finishDrawers = stackGrid.findByClass("finish-slip");
assert.equal(finishDrawers.length, 1);
assert.equal(finishDrawers[0].findAllByTag("input").length, 0, "1-tap finish drawer has no note input");
assert.equal(finishDrawers[0].findByClass("finish-rate-btn").length, 4, "1-tap finish drawer renders 4 rating buttons");
assert.equal(byId.get("shelf-list").findAllByTag("img").length, 1, "Safe backlog cover_url renders thumbnail");

// 5. PICKS-2: Program Notes <details> structure + computeTrailBranchGroups sibling fork rail
const pnDetails = goodCard.findAllByTag("details");
assert.equal(pnDetails.length, 1);
assert.ok(pnDetails[0].className.includes("tb-disclosure"));
const pnSummary = pnDetails[0].findAllByTag("summary")[0];
assert.equal(pnSummary.findAllByTag("h1").length + pnSummary.findAllByTag("h2").length + pnSummary.findAllByTag("h3").length, 0);

const pnBody = makeEl("div");
const forkedAngles = [];
renderProgramNotesContent(
  pnBody,
  {{
    pitch: "Spare dialogue-driven crime.",
    pacing_and_mood: "Brisk 185-page winter dread.",
    taste_alignment: "Strong match; minimal twist plotting.",
    branch_angles: ["Dialogue-only 70s crime", "Bleaker winter noir"],
  }},
  {{ title: "The Friends of Eddie Coyle", creator: "George V. Higgins" }},
  (angle) => forkedAngles.push(angle),
);
const angleBtns = pnBody.findByClass("pn-branch-chip");
assert.equal(angleBtns.length, 2);
assert.equal(pnBody.findByClass("pn-caveat").length, 1);

const sRoot = {{ id: "s1", parent_step_id: "", label: "Crime" }};
const sNoir = {{ id: "s2", parent_step_id: "s1", label: "1970s Noir" }};
const sCaper = {{ id: "s3", parent_step_id: "s1", label: "Dry-Wit Capers" }};
assert.equal(computeTrailBranchGroups([sRoot, sNoir], sNoir).length, 0, "Linear tip hides branch rail");
const steppedBack = computeTrailBranchGroups([sRoot, sNoir], sRoot);
assert.equal(steppedBack.length, 1, "Stepping back to ancestor shows explored child branch");
const forked = computeTrailBranchGroups([sRoot, sNoir, sCaper], sNoir);
assert.equal(forked.length, 1);
assert.equal(forked[0].parentLabel, "Crime");
assert.deepEqual(forked[0].branches.map((b) => b.id), ["s2", "s3"]);
assert.equal(forked[0].activeBranchId, "s2");

// 6. PICKS-2: Active Library search or genre filter hides Nightstand Stack & Draw 3 with zero duplicate pinned cards
state.medium = "book";
state.shelfStatus = "want";
state.finishingItemId = "";
state.shelfSearch = "";
state.shelfGenre = "";
renderShelfList();
assert.equal(byId.get("nightstand-section").hidden, false);
assert.equal(byId.get("draw-section").hidden, false);

state.shelfSearch = "Evil";
renderShelfList();
assert.equal(byId.get("nightstand-section").hidden, true, "Search hides Nightstand Stack");
assert.equal(byId.get("draw-section").hidden, true, "Search hides Draw 3");
assert.equal(byId.get("backlog-heading").textContent, "Matching Up Next");

state.shelfSearch = "";
state.shelfGenre = "Crime";
renderShelfList();
assert.equal(byId.get("nightstand-section").hidden, true, "Genre filter hides Nightstand Stack");
assert.equal(byId.get("draw-section").hidden, true, "Genre filter hides Draw 3");
state.shelfGenre = "";

// 7. PICKS-3 & PICKS-4: refineExploration omits Explore Home refiners; startExploration honors explicit medium
const recordedFetches = [];
globalThis.fetch = async (url, opts = {{}}) => {{
  const body = opts.body ? JSON.parse(opts.body) : null;
  recordedFetches.push({{ url: String(url), method: opts.method || "GET", body }});
  if (String(url) === "/api/explore/refine") {{
    return {{
      ok: true,
      status: 200,
      text: async () => JSON.stringify({{
        trail: {{ id: "trl_1", medium: "book", title: "Saved Classic", refiners: {{ era: "Classic (pre-1990)" }}, steps: [{{ id: "stp_2", parent_step_id: "stp_1", label: "Reroll", picks: [], pivot_chips: [] }}] }},
        active_step: {{ id: "stp_2" }},
      }}),
    }};
  }}
  if (String(url) === "/api/explore/start") {{
    return {{
      ok: true,
      status: 200,
      text: async () => JSON.stringify({{
        trail: {{ id: "trl_movie", medium: body.medium, title: "70s Thrillers", refiners: {{}}, steps: [{{ id: "stp_m1", parent_step_id: "", label: "70s Thrillers", picks: [], pivot_chips: [] }}] }},
        active_step: {{ id: "stp_m1" }},
      }}),
    }};
  }}
  if (String(url).startsWith("/api/taste")) {{
    return {{
      ok: true,
      status: 200,
      text: async () => JSON.stringify({{ taste: {{ counts: {{ want: 0, consumed: 0, passed: 0 }}, genres: [] }}, trails: [], sync: null }}),
    }};
  }}
  if (String(url).startsWith("/api/trails")) {{
    return {{ ok: true, status: 200, text: async () => JSON.stringify({{ trails: [] }}) }};
  }}
  if (String(url).includes("/enrich")) {{
    return {{
      ok: true,
      status: 200,
      text: async () => JSON.stringify({{
        enriched: false,
        item: {{ id: "itm_unenrich", medium: "book", title: "Obscure Zine", status: "want" }},
      }}),
    }};
  }}
  return {{ ok: true, status: 200, text: async () => "{{}}" }};
}};

state.medium = "book";
state.refiners.era = "Recent (2015+)";
state.activeTrail = {{ id: "trl_1", medium: "book", title: "Saved Classic", refiners: {{ era: "Classic (pre-1990)" }}, steps: [{{ id: "stp_1", parent_step_id: "", label: "Start", picks: [], pivot_chips: [] }}] }};
state.activeStepId = "stp_1";
await refineExploration({{ reroll: true }});
const refineCall = recordedFetches.find((f) => f.url === "/api/explore/refine");
assert.ok(refineCall, "Expected refine POST call");
assert.equal("refiners" in refineCall.body, false, "refineExploration must not send Explore Home state.refiners");

let mediumUiApplied = 0;
let promptsRendered = 0;
appHooks.applyMediumUi = () => {{ mediumUiApplied += 1; }};
appHooks.renderAdvisorPrompts = () => {{ promptsRendered += 1; }};
await startExploration({{ medium: "movie", query: "70s paranoid thrillers" }});
assert.equal(state.medium, "movie", "startExploration auto-switches medium when proposal medium differs");
assert.equal(mediumUiApplied, 1);
assert.equal(promptsRendered, 1);
const startCall = recordedFetches.find((f) => f.url === "/api/explore/start");
assert.equal(startCall.body.medium, "movie");

// 8. PICKS-6: In-session enrich cache avoids repeated /enrich fetches on un-enrichable items
clearEnrichCache();
const unenrichItem = {{ id: "itm_unenrich", medium: "book", title: "Obscure Zine", status: "want" }};
assert.equal(itemNeedsEnrich(unenrichItem), true);
openItemDetailDialog(unenrichItem);
await new Promise((resolve) => setTimeout(resolve, 20));
const enrichCalls1 = recordedFetches.filter((f) => f.url.includes("/enrich")).length;
assert.equal(enrichCalls1, 1);
assert.equal(itemNeedsEnrich(unenrichItem), false, "Attempted item is cached in-session");
openItemDetailDialog(unenrichItem);
await new Promise((resolve) => setTimeout(resolve, 20));
const enrichCalls2 = recordedFetches.filter((f) => f.url.includes("/enrich")).length;
assert.equal(enrichCalls2, 1, "Second open does not re-trigger /enrich");

// 9. PICKS-1: External Sync dialog badge rendering (unconfigured + configured)
state.sync = {{ configured: false }};
renderSyncBadges();
assert.equal(byId.get("sync-status-badge").textContent, "Not configured");
assert.equal(byId.get("sync-pull-btn").hidden, true);

state.sync = {{ configured: true, ready: true, name: "Sync Bridge", pending_count: 1, error_count: 0, pending_items: [{{ title: "Thief", rating: "Great", status: "pending" }}] }};
renderSyncBadges();
assert.equal(byId.get("sync-dialog-title").textContent, "Sync Bridge");
assert.equal(byId.get("sync-status-badge").textContent, "1 pending");
assert.equal(byId.get("sync-pull-btn").hidden, false);
assert.equal(byId.get("sync-flush-btn").hidden, false);
assert.equal(byId.get("sync-pending-list").hidden, false);

// 10. Playtest fixes: Under 2h client filter, Program Notes synopsis dedupe, All Passed badge, mobile count sync, Open Slot copy
assert.equal(parseLengthRefinerLimit("Under 2h", "movie"), 120);
assert.equal(parseLengthRefinerLimit("Short & tight", "movie"), 120);
assert.equal(parseLengthRefinerLimit("Short & tight", "book"), 250);

state.medium = "movie";
state.activeTrail = {{
  id: "trl_u2h",
  medium: "movie",
  title: "Paranoid Thrillers",
  refiners: {{ length: "Under 2h" }},
  steps: [
    {{
      id: "stp_u2h",
      parent_step_id: "",
      label: "Spare & Nocturnal",
      pivot_chips: [],
      picks: [
        {{ medium: "movie", title: "Le Samouraï", creator: "Jean-Pierre Melville", runtime_or_pages: "1h 45m" }},
        {{ medium: "movie", title: "Burning", creator: "Lee Chang-dong", runtime_or_pages: "2h 28m" }},
      ],
    }},
  ],
}};
state.activeStepId = "stp_u2h";
renderTrailView();
const renderedTitles = byId.get("picks-grid").findByClass("pick-title").map((n) => n.textContent);
assert.deepEqual(renderedTitles, ["Le Samouraï"], "Under 2h refiner must filter out Burning (2h 28m)");

// Program Notes omits pitch when it duplicates pick.description verbatim and returns false when nothing distinct remains
const dupBody = makeEl("div");
const hasDup = renderProgramNotesContent(
  dupBody,
  {{ pitch: "Same exact synopsis.", pacing_and_mood: "", taste_alignment: "", branch_angles: [] }},
  {{ title: "Test Film", description: "Same exact synopsis." }},
);
assert.equal(hasDup, false, "Pure synopsis duplicate yields empty Program Notes");
assert.equal(dupBody.children.length, 0);

// Library All tab displays quiet Passed badge on passed items; Open Slot references Explore instead of Draw 3
state.medium = "book";
state.shelfStatus = "all";
state.stackItems = [];
state.shelfItems = [
  {{ id: "p1", medium: "book", title: "The Midnight Library", status: "passed", pass_reason: "Not for me" }},
];
renderShelfList();
const passedBadges = byId.get("shelf-list").findByClass("badge-quiet");
assert.equal(passedBadges.length, 1);
assert.equal(passedBadges[0].textContent, "Passed");

state.shelfStatus = "want";
state.stackCap = 3;
state.stackItems = [{{ id: "w1", medium: "book", title: "Queued Book", status: "want", stack_rank: 1, in_progress: false }}];
state.shelfItems = [...state.stackItems];
state.unpinnedWantPool = [];
renderShelfList();
const openSlotTexts = byId.get("nightstand-grid").findAllByTag("p").map((n) => n.textContent);
assert.ok(openSlotTexts.includes("Pin from Suggestions or Up Next below."));

// Desktop and mobile want count badges stay in sync
state.taste = {{ total: 6, counts: {{ want: 2, consumed: 3, passed: 1 }} }};
updateCountsUi();
assert.equal(byId.get("desktop-want-badge").hidden, false);
assert.equal(byId.get("mobile-want-badge").hidden, false);
assert.equal(byId.get("mobile-want-badge").textContent, "2");
"""

    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"Picks client sanitization test failed:\n{res.stderr}\n{res.stdout}"


def test_round2_picks_fixes_and_stale_trail_404_fallback() -> None:
    """Round 2 #28, #30 & R2-X4: stale trail 404 silently falls back to Explore Home, single <main>, Suggestions copy, text-only mobile bottom nav."""
    html = (APP_DIR / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert '<section id="auth-view" class="auth-gate" hidden>' in html
    assert html.count("<main") == 1

    # R2-X4: mobile bottom nav is text-only with zero decorative <tb-icon> elements
    m = html.split('id="mobile-bottom-nav"', 1)[1].split("</nav>", 1)[0]
    assert "<tb-icon" not in m
    assert "Suggestions" in m
    assert "Library" in m

    if not shutil.which("node"):
        pytest.skip("Node is required for Picks stale trail 404 test")

    explore_uri = (APP_DIR / "app" / "static" / "js" / "views" / "explore.js").as_uri()
    state_uri = (APP_DIR / "app" / "static" / "js" / "state.js").as_uri()
    api_uri = (APP_DIR / "app" / "static" / "js" / "api.js").as_uri()

    script = f"""
import assert from "node:assert/strict";
import module from "node:module";

const toasts = [];
const mockToolboxUi = `
export function showToast(msg, opts) {{ globalThis.__recordedToasts.push({{ msg, opts }}); }}
export function getTimezoneHeaders() {{ return {{}}; }}
export function getEffectiveTimezone() {{ return "UTC"; }}
export function closeActionMenu() {{}}
export function confirmDialog() {{ return Promise.resolve(false); }}
export function createCardActions() {{ return globalThis.document.createElement("div"); }}
export function openActionMenu() {{}}
export function preserveViewportState(_s, fn) {{ fn?.(); }}
export function safeHttpUrl(u) {{ return String(u || ""); }}
export function tbIcon() {{ return globalThis.document.createElement("span"); }}
`;
globalThis.__recordedToasts = toasts;

module.registerHooks({{
  resolve(specifier, context, nextResolve) {{
    if (specifier === "toolbox-ui") {{
      return {{ url: "data:text/javascript," + encodeURIComponent(mockToolboxUi), shortCircuit: true }};
    }}
    return nextResolve(specifier, context);
  }},
}});

function makeEl(tag = "div", id = "") {{
  return {{
    id,
    tagName: tag.toUpperCase(),
    className: "",
    textContent: "",
    hidden: false,
    children: [],
    dataset: {{}},
    style: {{}},
    setAttribute() {{}},
    append(...nodes) {{ this.children.push(...nodes); }},
    replaceChildren(...nodes) {{ this.children = [...nodes]; }},
    addEventListener() {{}},
  }};
}}
const byId = new Map();
for (const id of [
  "explore-home", "trail-view", "explore-loading", "genres-grid",
  "recent-trails-section", "recent-trails-list",
]) {{
  byId.set(id, makeEl("div", id));
}}
globalThis.document = {{
  getElementById: (id) => byId.get(id) ?? null,
  createElement: (tag) => makeEl(tag),
  querySelector: () => null,
}};
globalThis.localStorage = {{ getItem: () => null, setItem: () => {{}} }};
globalThis.fetch = async (url) => {{
  if (String(url).includes("/api/trails/trl_deleted")) {{
    return {{ ok: false, status: 404, text: async () => JSON.stringify({{ detail: "Trail not found." }}) }};
  }}
  if (String(url).includes("/api/taste")) {{
    return {{ ok: true, status: 200, text: async () => JSON.stringify({{ taste: {{ genres: [] }}, trails: [], sync: {{}} }}) }};
  }}
  return {{ ok: true, status: 200, text: async () => "{{}}" }};
}};

const {{ openTrail }} = await import({json.dumps(explore_uri)});
const {{ refreshAllData }} = await import({json.dumps(api_uri)});
const {{ appHooks, state }} = await import({json.dumps(state_uri)});

let hashSyncCalls = [];
appHooks.syncHash = (opts) => hashSyncCalls.push(opts);

// 1. Stale #trail=trl_deleted on boot/Empty state switch clears trail & hash silently with ZERO toast
state.activeTrail = {{ id: "trl_deleted", steps: [] }};
state.activeStepId = "stp_1";
state.trails = [];
await openTrail("trl_deleted", "stp_1", {{ updateHash: false, silentNotFound: true }});
assert.equal(state.activeTrail, null);
assert.equal(state.activeStepId, "");
assert.equal(byId.get("explore-home").hidden, false);
assert.equal(byId.get("trail-view").hidden, true);
assert.deepEqual(hashSyncCalls, [{{ push: false }}]);
assert.equal(toasts.length, 0, "Stale 404 trail must NOT emit a red error toast");

// 2. refreshAllData clears an activeTrail that no longer exists in the refreshed trails list
hashSyncCalls = [];
state.activeTrail = {{ id: "trl_vanished", steps: [] }};
state.activeStepId = "stp_2";
appHooks.renderExploreView = () => {{}};
await refreshAllData();
assert.equal(state.activeTrail, null);
assert.equal(state.activeStepId, "");
assert.deepEqual(hashSyncCalls, [{{ push: false }}]);
console.log("ROUND2_PICKS_OK");
"""
    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"Round 2 Picks test failed:\n{res.stderr}\n{res.stdout}"
    assert "ROUND2_PICKS_OK" in res.stdout

