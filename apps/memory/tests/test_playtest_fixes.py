"""Regression tests for Memory playtest fixes (15.81–15.88, X5, X6, X8)."""

from __future__ import annotations

import re
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

APP_ROOT = Path(__file__).resolve().parents[1]
STATIC_DIR = APP_ROOT / "app" / "static"


def test_memory_html_css_playtest_contracts() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    advisor_js = (STATIC_DIR / "js" / "advisor.js").read_text(encoding="utf-8")
    card_dialog_js = (STATIC_DIR / "js" / "modals" / "card_dialog.js").read_text(encoding="utf-8")
    decks_js = (STATIC_DIR / "js" / "views" / "decks.js").read_text(encoding="utf-8")
    review_js = (STATIC_DIR / "js" / "views" / "review.js").read_text(encoding="utf-8")
    offline_js = (STATIC_DIR / "js" / "offline.js").read_text(encoding="utf-8")

    # 15.88 (landmarks): Strictly one <main> landmark in the DOM
    assert len(re.findall(r"<main\b", html)) == 1
    assert '<div id="auth-view" class="auth-gate" hidden>' in html
    assert '<main class="workspace-main" id="main-workspace">' in html

    # 15.81 (mobile suite menu stacking): Main pane & health card stay below topbar/popover
    assert ".workspace-main {" in css
    assert "isolation: isolate;" in css
    assert ".deck-health-card {" in css
    assert ".suite-popover {" in css
    assert "backdrop-filter: none;" in css

    # R2-X4 / 15.88: Compact single-row text-only .tb-mobile-bottom-nav (zero decorative icons) with Review & Decks badges
    mobile_nav = re.search(r'<nav id="mobile-bottom-nav"[^>]*>([\s\S]*?)</nav>', html)
    assert mobile_nav is not None
    nav_body = mobile_nav.group(1)
    assert "<tb-icon" not in nav_body
    assert 'id="mobile-due-badge" class="tb-count"' in nav_body
    assert 'id="mobile-decks-badge" class="tb-count"' in nav_body
    assert nav_body.count('class="tb-bnav-label"') == 2
    assert 'id="tab-due-badge" class="tb-count"' in html
    assert "tb-count-accent" not in html
    assert ".bottom-nav-btn" not in css

    # X6: Memory Coach boots closed, keeps thread bar visible, header has robot icon + "+ New"
    assert 'id="workspace-layout" class="workspace-layout advisor-collapsed"' in html
    assert 'id="advisor-toggle-btn"' in html
    assert 'aria-expanded="false"' in html
    assert "<span>+ New</span>" in html
    assert '<tb-icon name="robot" size="md"></tb-icon>' in html
    assert "defaultOpen: false" in advisor_js
    assert "hideThreadBarWhenSingle: false" in advisor_js
    assert "coach-starter-btn" in advisor_js

    # 15.86: Deck card footer fills cleanly without empty bordered spacer cell
    assert ".deck-card .tb-card-act:not(.tb-card-act-more)" in css
    assert ".deck-card .tb-card-act:not(.tb-card-act-more):has(+ .tb-card-act-more)" in css
    assert ".deck-card .tb-card-act-more" in css

    # 15.87: Empty Decks placeholder spans full CSS grid width
    assert ".decks-grid > .empty-state" in css
    assert "grid-column: 1 / -1;" in css

    # 15.88: Mobile deck filter chips wrap cleanly without hard-clipping
    mobile_block = css.split("@media (max-width: 640px)", 1)[1]
    assert "flex-wrap: nowrap" not in mobile_block
    assert "flex-wrap: wrap;" in mobile_block

    # X8: Toast audit — redundant success toasts removed; errors & offline sync preserved
    assert 'showToast("Card updated.' not in card_dialog_js
    assert "showToast(`Saved card to" not in card_dialog_js
    assert "showToast(`Saved ${cards.length} cards" not in card_dialog_js
    assert 'showToast("Deck deleted."' not in decks_js
    assert 'showToast("Card deleted."' not in decks_js
    assert "showToast(`Updated deck" not in decks_js
    assert "showToast(`Created deck" not in decks_js
    assert 'showToast("Card updated."' not in decks_js
    assert 'showToast("Rating undone."' not in review_js
    assert 'tone: "danger"' in card_dialog_js
    assert 'tone: "danger"' in decks_js
    assert 'tone: "danger"' in review_js
    assert "Synced ${totalSynced} offline review" in offline_js


def test_bootstrap_gemini_configured_capability_and_503_preserved(
    memory_settings: Settings,
) -> None:
    # Empty GEMINI_API_KEY -> capabilities.gemini_configured is False, direct API endpoints return 503
    no_key_settings = replace(memory_settings, gemini_api_key="")
    client = TestClient(create_app(settings=no_key_settings), base_url="http://127.0.0.1:8220")
    assert client.post("/api/auth/dev").status_code == 200
    boot = client.get("/api/bootstrap").json()
    assert boot["capabilities"]["gemini_configured"] is False

    # Create a card with TTS dialect and verify direct API calls still return 503
    card = client.post(
        "/api/cards",
        json={"deck": "Spanish (MX)", "front": "Hola", "back": "Hello", "tts_dialect": "es-MX"},
    ).json()["card"]
    assert client.get(f"/api/tts/card/{card['id']}").status_code == 503
    assert client.post(f"/api/cards/{card['id']}/rewrite-leech").status_code == 503

    # Whitespace-only API key is still treated as unconfigured
    ws_settings = replace(memory_settings, gemini_api_key="   ")
    client_ws = TestClient(create_app(settings=ws_settings), base_url="http://127.0.0.1:8220")
    assert client_ws.post("/api/auth/dev").status_code == 200
    assert client_ws.get("/api/bootstrap").json()["capabilities"]["gemini_configured"] is False

    # Non-empty API key reports gemini_configured: True
    client_keyed = TestClient(create_app(settings=memory_settings), base_url="http://127.0.0.1:8220")
    assert client_keyed.post("/api/auth/dev").status_code == 200
    assert client_keyed.get("/api/bootstrap").json()["capabilities"]["gemini_configured"] is True


def test_memory_frontend_behaviors_via_node() -> None:
    """Exercise 15.83, 15.84, 15.85, 15.88 behavioral logic directly in Node ESM."""
    script = r"""
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";

const STATIC_DIR = __STATIC_DIR__;

class FakeClassList {
  constructor(owner) { this._owner = owner; this._set = new Set(); }
  add(...names) { for (const n of names) if (n) this._set.add(n); }
  remove(...names) { for (const n of names) this._set.delete(n); }
  toggle(name, force) {
    const on = force === undefined ? !this._set.has(name) : Boolean(force);
    if (on) this._set.add(name); else this._set.delete(name);
    return on;
  }
  contains(name) { return this._set.has(name); }
  toString() { return Array.from(this._set).join(" "); }
}

class FakeEl {
  constructor(tag = "div") {
    this.tagName = String(tag).toUpperCase();
    this.id = "";
    this.hidden = false;
    this.disabled = false;
    this.title = "";
    this.value = "";
    this.checked = false;
    this.type = "";
    this.href = "";
    this.target = "";
    this.rel = "";
    this.src = "";
    this.alt = "";
    this.style = { setProperty() {} };
    this.dataset = {};
    this.attrs = {};
    this.children = [];
    this.listeners = {};
    this._text = "";
    this.classList = new FakeClassList(this);
  }
  get className() { return this.classList.toString(); }
  set className(v) {
    this.classList = new FakeClassList(this);
    for (const tok of String(v || "").split(/\s+/).filter(Boolean)) this.classList.add(tok);
  }
  get textContent() {
    if (this.children.length === 0) return this._text;
    return this.children.map((c) => (typeof c === "string" ? c : c.textContent)).join("");
  }
  set textContent(v) {
    this.children = [];
    this._text = String(v ?? "");
  }
  get childElementCount() { return this.children.filter((c) => c instanceof FakeEl).length; }
  get lastElementChild() {
    const els = this.children.filter((c) => c instanceof FakeEl);
    return els[els.length - 1] || null;
  }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === "id") this.id = String(v); }
  getAttribute(k) { return Object.hasOwn(this.attrs, k) ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  append(...nodes) {
    for (const n of nodes) {
      if (n === null || n === undefined) continue;
      if (typeof n === "string") {
        const t = new FakeEl("#text");
        t._text = n;
        this.children.push(t);
      } else {
        this.children.push(n);
      }
    }
  }
  replaceChildren(...nodes) { this.children = []; this._text = ""; this.append(...nodes); }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
  dispatchEvent(ev) { for (const fn of this.listeners[ev.type] || []) fn(ev); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  querySelectorAll(sel) {
    const out = [];
    const match = (el) => {
      if (sel === "span") return el.tagName === "SPAN";
      if (sel === "button") return el.tagName === "BUTTON";
      if (sel === "p") return el.tagName === "P";
      if (sel.startsWith("[data-card-audio")) {
        if (sel === "[data-card-audio]") return Boolean(el.dataset.cardAudio);
        const m = sel.match(/\[data-card-audio="([^"]+)"\]/);
        return m ? el.dataset.cardAudio === m[1] : false;
      }
      if (sel.startsWith(".")) return el.classList.contains(sel.slice(1));
      return false;
    };
    const walk = (node) => {
      for (const c of node.children || []) {
        if (!(c instanceof FakeEl)) continue;
        if (match(c)) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
}

const byId = new Map();
function reg(id, tag = "div", withSpan = false) {
  const el = new FakeEl(tag);
  el.id = id;
  if (withSpan) el.append(new FakeEl("span"));
  byId.set(id, el);
  return el;
}

reg("tab-due-badge", "span", true);
reg("mobile-due-badge", "span", true);
reg("tab-decks-badge", "span", true);
reg("mobile-decks-badge", "span", true);
reg("cards-leech-count", "span", true);
reg("kpi-due", "strong");
reg("kpi-reviewed", "strong");
reg("kpi-streak", "strong");
reg("review-undo-btn", "button");
reg("review-deck-chips", "div");
reg("review-card-host", "div");
reg("review-empty", "div");
reg("review-empty-title", "h2");
reg("review-empty-sub", "p");
reg("practice-upcoming-btn", "button");
reg("review-insights-host", "div");
reg("decks-grid", "div");
reg("decks-insights-host", "div");
reg("cards-list", "div");
reg("cards-count-label", "span");
reg("cards-deck-filter", "select");
reg("deck-tts-select", "select");
reg("card-tts-select", "select");
reg("advisor-status", "span");
reg("advisor-messages", "div");
reg("advisor-form", "form");
reg("advisor-input", "textarea");
reg("chat-send-btn", "button");
reg("chat-cancel-btn", "button");
reg("chat-thread-select", "select");
reg("advisor-thread-bar", "div");
reg("chat-reset-btn", "button");
reg("chat-delete-thread-btn", "button");
reg("advisor-prompts", "div");
reg("workspace-layout", "div");
reg("advisor-pane", "aside");
reg("advisor-scrim", "div");
reg("advisor-toggle-btn", "button");
reg("chat-close-btn", "button");
reg("advisor-resizer", "div");
reg("app-view", "div");
reg("offline-pill", "span");

globalThis.document = {
  getElementById: (id) => byId.get(id) || null,
  createElement: (tag) => new FakeEl(tag),
  createTextNode: (txt) => { const e = new FakeEl("#text"); e._text = String(txt); return e; },
  createDocumentFragment: () => new FakeEl("#frag"),
  createTreeWalker: () => ({ nextNode: () => null }),
};
globalThis.NodeFilter = { SHOW_TEXT: 4 };
globalThis.HTMLElement = FakeEl;
globalThis.window = {
  location: { hash: "#tab=review&deck=dck_stale", pathname: "/", search: "" },
  history: {
    replaceState(_s, _t, url) { globalThis.window.location.hash = url; },
  },
  setTimeout,
  clearTimeout,
};

// Stage temp copies rewriting "toolbox-ui" to a lightweight stub so we import real Memory modules
const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "mem-test-"));
const stubPath = path.join(tmp, "toolbox-ui.mjs");
fs.writeFileSync(
  stubPath,
  `
export const toasts = [];
let _advisorOpts = null;
export function showToast(msg, opts = {}) { toasts.push({ msg, opts }); }
export function tbIcon(name) { const el = document.createElement("tb-icon"); el.setAttribute("name", name); return el; }
export function safeHttpUrl(u) { return String(u || "").startsWith("http") ? String(u) : ""; }
export function swapPanel(_el, fn) { fn(); }
export function createQueryEpoch() {
  let seq = 0;
  return {
    next() {
      const id = ++seq;
      return { signal: undefined, isCurrent: () => id === seq };
    },
  };
}
export function getTimezoneHeaders() { return {}; }
export function renderInlineMarkdown(el, text) { el.textContent = String(text || ""); }
export function renderMarkdown(el, text) { el.textContent = String(text || ""); }
export function createOfflineQueue() {
  return {
    setUserScope() {},
    async list() { return []; },
    async enqueue() {},
    async remove() {},
  };
}
export async function checkServerAwake() { return true; }
export function closeDialog() {}
export function openDialog() {}
export async function confirmDialog() { return true; }
export function createCardActions({ primary = [], overflow = [] } = {}) {
  const bar = document.createElement("div");
  bar.className = "tb-card-actions";
  for (const act of primary) {
    const btn = document.createElement("button");
    btn.className = "tb-card-act";
    btn.textContent = act.label || "";
    btn.disabled = Boolean(act.disabled);
    if (act.title) btn.title = act.title;
    if (act.onClick && !act.disabled) btn.addEventListener("click", act.onClick);
    bar.append(btn);
  }
  if (overflow.length) {
    const m = document.createElement("button");
    m.className = "tb-card-act tb-card-act-more";
    bar.append(m);
  }
  return bar;
}
export function initPaneResizer() { return { destroy() {} }; }
export function initAdvisorDrawer(opts) { return { opts, isOpen: () => false, setOpen() {} }; }
export function createAdvisorController(opts) {
  _advisorOpts = opts;
  const renderEmpty = () => {
    opts.onContextRefresh?.();
    const node = opts.renderEmptyState?.();
    if (node && opts.messagesEl) opts.messagesEl.replaceChildren(node);
  };
  renderEmpty();
  return {
    isStreaming: () => false,
    loadThreads: async () => [],
    refreshPrompts: renderEmpty,
  };
}
`,
);

function copyTree(srcDir, dstDir) {
  fs.mkdirSync(dstDir, { recursive: true });
  for (const entry of fs.readdirSync(srcDir, { withFileTypes: true })) {
    const sp = path.join(srcDir, entry.name);
    const dp = path.join(dstDir, entry.name);
    if (entry.isDirectory()) {
      copyTree(sp, dp);
    } else if (entry.name.endsWith(".js")) {
      const relStub = path.relative(dstDir, stubPath).replaceAll(path.sep, "/");
      const raw = fs.readFileSync(sp, "utf-8");
      fs.writeFileSync(dp, raw.replaceAll('"toolbox-ui"', JSON.stringify(relStub)));
    }
  }
}

try {
  copyTree(path.join(STATIC_DIR, "js"), path.join(tmp, "js"));
  const { state, actions } = await import(pathToFileURL(path.join(tmp, "js/state.js")).href);
  const { initMemoryAdvisor } = await import(pathToFileURL(path.join(tmp, "js/advisor.js")).href);
  const { loadReviewQueue, renderReviewStage, playCurrentCardAudio } = await import(
    pathToFileURL(path.join(tmp, "js/views/review.js")).href
  );
  const { loadDecksAndCards, renderCardsList } = await import(
    pathToFileURL(path.join(tmp, "js/views/decks.js")).href
  );

  let hashSyncCalls = 0;
  actions.syncUrlHash = () => {
    hashSyncCalls += 1;
    const p = new URLSearchParams();
    p.set("tab", state.activeTab);
    if (state.reviewDeckFilter) p.set("deck", state.reviewDeckFilter);
    window.history.replaceState(null, "", `#${p.toString()}`);
  };
  initMemoryAdvisor();

  const decksRich = [
    { id: "dck_es", name: "Spanish (MX)", due_total: 2, active_cards: 2, total_cards: 2, leech_count: 0 },
    { id: "dck_lin", name: "Linear Algebra", due_total: 1, active_cards: 1, total_cards: 1, leech_count: 1 },
    { id: "dck_ppl", name: "People & Names", due_total: 0, active_cards: 1, total_cards: 1, leech_count: 0 },
    { id: "dck_ast", name: "Astrophysics", due_total: 1, active_cards: 1, total_cards: 1, leech_count: 0 },
  ];
  const ttsCard = {
    id: "crd_es_1",
    deck_id: "dck_es",
    deck: "Spanish (MX)",
    card_type: "basic",
    front: "Hola",
    back: "Hello",
    effective_tts_dialect: "es-MX",
    audio_first: true,
    is_leech: false,
  };
  const leechCard = {
    id: "crd_lin_1",
    deck_id: "dck_lin",
    deck: "Linear Algebra",
    card_type: "cloze",
    front: "det(A) != 0",
    back: "Invertible",
    is_leech: true,
    lapses: 3,
    suspended: false,
    tags: [],
  };

  let fetchedUrls = [];
  let deckDueAfterAdd = false;
  globalThis.fetch = async (url) => {
    const s = String(url);
    fetchedUrls.push(s);
    if (s.startsWith("/api/review/queue")) {
      const u = new URL(s, "http://localhost");
      const did = u.searchParams.get("deck_id") || "";
      const cards = did === "dck_stale" || did === "dck_ppl" ? [] : [ttsCard];
      return {
        ok: true,
        status: 200,
        json: async () => ({
          cards,
          due_total: 4,
          queue_due_count: cards.length,
          total_cards: 5,
          reviewed_today: 0,
          streak_days: 1,
          decks: decksRich,
        }),
      };
    }
    if (s.startsWith("/api/review/insights")) {
      const u = new URL(s, "http://localhost");
      const did = u.searchParams.get("deck_id") || "";
      return {
        ok: true,
        status: 200,
        json: async () => ({
          forecast: [{ day_offset: 0, count: did === "dck_ppl" ? 0 : 4, overdue: 0 }],
          leitner_boxes: { "1": 1 },
          counts: {
            total: did === "dck_ppl" ? 1 : 5,
            active: did === "dck_ppl" ? 1 : 5,
            paused: 0,
            needs_care: did === "dck_ppl" ? 0 : 1,
          },
          recall_30d: { total: 1, recalled: 1, rate_pct: 100 },
          median_stability_days: 5,
        }),
      };
    }
    if (s.startsWith("/api/decks")) {
      const list = deckDueAfterAdd
        ? decksRich.map((d) => (d.id === "dck_ast" ? { ...d, due_total: 2, active_cards: 2, total_cards: 2 } : d))
        : decksRich;
      return { ok: true, status: 200, json: async () => ({ decks: list }) };
    }
    if (s.startsWith("/api/cards")) {
      return { ok: true, status: 200, json: async () => ({ cards: [leechCard] }) };
    }
    throw new Error(`Unexpected fetch: ${s}`);
  };

  // 15.84 + 15.85: Boot with stale #deck=dck_stale & geminiConfigured=false
  state.geminiConfigured = false;
  state.reviewDeckFilter = "dck_stale";
  await loadReviewQueue();
  assert.equal(state.reviewDeckFilter, "", "stale deck filter cleared");
  assert.equal(window.location.hash, "#tab=review", "stale #deck hash stripped");
  assert.ok(hashSyncCalls >= 1);
  assert.equal(state.reviewQueue.length, 1, "re-fetched valid All Decks review queue");

  // 15.85: Listen & Slow disabled with calm tooltip, and keyboard R/S does not fire /api/tts
  const audioBtns = byId.get("review-card-host").querySelectorAll("[data-card-audio]");
  assert.equal(audioBtns.length, 2);
  for (const b of audioBtns) {
    assert.equal(b.disabled, true);
    assert.equal(b.title, "Requires Gemini API key");
  }
  const fetchCountBeforeKey = fetchedUrls.length;
  playCurrentCardAudio("normal");
  playCurrentCardAudio("slow");
  assert.equal(fetchedUrls.length, fetchCountBeforeKey, "R/S shortcut must not call /api/tts when unconfigured");

  // 15.88: People & Names "All caught up" uses deck active count (1), not workspace-wide (5)
  state.reviewDeckFilter = "dck_ppl";
  await loadReviewQueue();
  assert.equal(byId.get("review-empty-title").textContent, "All caught up");
  assert.equal(byId.get("review-empty-sub").textContent, "0 reviewed today · 1 active card.");
  assert.equal(byId.get("practice-upcoming-btn").hidden, false);

  // 15.83 + X5 + 15.85 (Decks): Adding a due card syncs Review desktop/mobile badges + Decks badges + Memory Coach
  state.reviewDeckFilter = "";
  deckDueAfterAdd = true;
  await loadDecksAndCards();
  assert.equal(byId.get("tab-due-badge").textContent, "5");
  assert.equal(byId.get("mobile-due-badge").textContent, "5");
  assert.equal(byId.get("tab-decks-badge").textContent, "4");
  assert.equal(byId.get("mobile-decks-badge").textContent, "4");
  assert.ok(
    byId.get("advisor-messages").textContent.includes("5 due today"),
    "Memory Coach empty-state due count synced to 5 due today",
  );

  // 15.85 (Leech Rewrite disabled without Gemini API key)
  const rewriteBtn = byId
    .get("cards-list")
    .querySelectorAll("button")
    .find((b) => b.textContent.includes("Rewrite"));
  assert.ok(rewriteBtn);
  assert.equal(rewriteBtn.disabled, true);
  assert.equal(rewriteBtn.title, "Requires Gemini API key");

  // 15.88: Empty Cards copy — unfiltered vs filtered
  state.allCards = [];
  state.cardsSearch = "";
  state.cardsLeechOnly = false;
  renderCardsList();
  assert.equal(byId.get("cards-list").querySelector("p").textContent, "No cards in this deck yet.");
  assert.equal(byId.get("cards-list").querySelector("button").textContent, "Add card");

  state.cardsSearch = "nonexistent";
  renderCardsList();
  assert.equal(byId.get("cards-list").querySelector("p").textContent, "No cards match this filter.");
  assert.equal(byId.get("cards-list").querySelector("button"), null);

  // 15.85 positive check: when geminiConfigured=true, Listen/Slow & Rewrite are enabled
  state.geminiConfigured = true;
  state.reviewQueue = [ttsCard];
  state.reviewIndex = 0;
  renderReviewStage();
  for (const b of byId.get("review-card-host").querySelectorAll("[data-card-audio]")) {
    assert.equal(b.disabled, false);
  }
  state.allCards = [leechCard];
  renderCardsList();
  const enabledRewrite = byId
    .get("cards-list")
    .querySelectorAll("button")
    .find((b) => b.textContent.includes("Rewrite"));
  assert.equal(enabledRewrite.disabled, false);
} finally {
  fs.rmSync(tmp, { recursive: true, force: true });
}
""".replace("__STATIC_DIR__", repr(str(STATIC_DIR)))

    res = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, f"Node test failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"


def test_memory_sample_empty_and_rich_roundtrip(memory_client: tuple[TestClient, Any]) -> None:
    """Confirm rich -> empty -> rich seeding issues fresh deck IDs cleanly."""
    client, _app = memory_client
    r1 = client.post("/api/sample-workspace/enter", json={"scenario": "rich", "role": "member"})
    assert r1.status_code == 200
    decks_1 = {d["id"] for d in client.get("/api/decks").json()["decks"]}
    assert len(decks_1) == 4

    assert client.post("/api/sample-workspace/enter", json={"scenario": "empty", "role": "member"}).status_code == 200
    assert client.get("/api/decks").json()["decks"] == []

    assert client.post("/api/sample-workspace/enter", json={"scenario": "rich", "role": "member"}).status_code == 200
    decks_2 = {d["id"] for d in client.get("/api/decks").json()["decks"]}
    assert len(decks_2) == 4
    assert decks_1.isdisjoint(decks_2)
