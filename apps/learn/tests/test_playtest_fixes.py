"""Regression tests for Learn playtest fixes (X5, X6, X8, 12.66-12.70)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest
from conftest import APP_DIR, STATIC_DIR, read_all_static_js


def test_learn_playtest_static_contracts_x5_x6_x8_and_12_66_to_12_70() -> None:
    """Verify Learn HTML/CSS/JS invariants for X5, X6, X8, and findings 12.66-12.70."""
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    advisor_js = (STATIC_DIR / "js" / "advisor.js").read_text(encoding="utf-8")
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    nav_js = (STATIC_DIR / "js" / "nav.js").read_text(encoding="utf-8")
    share_js = (STATIC_DIR / "js" / "modals" / "share_domains.js").read_text(encoding="utf-8")
    atlas_js = (STATIC_DIR / "js" / "views" / "atlas.js").read_text(encoding="utf-8")
    explore_js = (STATIC_DIR / "js" / "views" / "explore.js").read_text(encoding="utf-8")
    media_js = (STATIC_DIR / "js" / "modals" / "media_artifact.js").read_text(encoding="utf-8")
    recs_js = (STATIC_DIR / "js" / "views" / "recommendations.js").read_text(encoding="utf-8")
    all_js = read_all_static_js(STATIC_DIR)

    # R2-X4: Compact single-row text-only .tb-mobile-bottom-nav (.tb-bnav-label, zero decorative icons / custom overrides)
    mobile_nav = re.search(r'<nav id="mobile-bottom-nav"[\s\S]*?</nav>', html)
    assert mobile_nav is not None
    nav_markup = mobile_nav.group(0)
    assert 'class="tb-mobile-bottom-nav no-print"' in nav_markup
    assert '<span class="tb-bnav-label"><span>Explore</span></span>' in nav_markup
    assert '<span class="tb-bnav-label"><span>Atlas</span></span>' in nav_markup
    assert "<tb-icon" not in nav_markup
    assert "<svg" not in nav_markup
    assert ".bottom-nav-btn" not in css
    assert ".mobile-bottom-nav" not in css

    # Zero inline <svg> chrome glyphs in index.html (<tb-icon> only)
    assert "<svg" not in html

    # X6 & 12.68: AI Guide boot-closed, + New button, robot header icon, thread bar visible,
    # stacked starter cards without custom overrides, solid opaque mobile drawer above bottom nav
    assert 'id="workspace-layout" class="workspace-layout advisor-collapsed"' in html
    assert 'id="toggle-advisor-btn"' in html and 'aria-expanded="false"' in html
    assert '<tb-icon name="robot" size="md"></tb-icon>' in html
    assert 'id="chat-reset-btn" class="btn btn-ghost btn-sm" title="Start a fresh chat thread"><span>+ New</span></button>' in html
    assert '<div id="advisor-prompts" class="advisor-prompts"></div>' in html
    assert ".advisor-prompts" not in css
    assert "defaultOpen: false" in advisor_js
    assert "hideThreadBarWhenSingle: false" in advisor_js
    assert "z-index: var(--z-drawer);" in css
    assert "background: var(--surface);" in css

    # 12.66: Share dialog solid surface, hidden empty Send to section, Sample Workspace graceful disable
    assert 'id="share-sample-note"' in html
    assert 'id="share-recipients-wrap" class="share-field-group" hidden' in html
    assert "dialog#share-dialog" in css
    assert "Disabled in Sample Workspace" in html
    assert "Disabled in Sample Workspace" in share_js
    assert "isSampleWorkspaceActive" in share_js

    # 12.67: Unconfigured Memory proposal graceful disable
    assert "decorateLearnProposalCard" in advisor_js
    assert "Requires Memory app bridge" in advisor_js
    assert "decorateProposalCard: decorateLearnProposalCard" in advisor_js

    # 12.69: Pinned badge never truncates + 5/6-item Lesson actions uses wrapping flex row (no empty 6th box)
    pinned_rule = re.search(r"\.domain-tile-head\s*>\s*\.badge\s*\{[^}]*\}", css)
    assert pinned_rule is not None
    assert "flex-shrink: 0;" in pinned_rule.group(0)
    assert "overflow: visible;" in pinned_rule.group(0)

    actions_rule = re.search(r"\.lesson-actions-grid\s*\{[^}]*\}", css)
    assert actions_rule is not None
    assert "display: flex;" in actions_rule.group(0)
    assert "flex-wrap: wrap;" in actions_rule.group(0)
    assert "grid-template-columns" not in actions_rule.group(0)

    # 12.70: Generate Visual rename, Atlas Domain/Status filter labels, Shelf count reconciliation,
    # Explore click always resets Explore from Lesson reader & Atlas tab stays active for Atlas lessons
    assert "<span>Generate Visual</span>" in html
    assert "Interactive Visual" not in html
    assert 'id="atlas-domain-filter-label">Domain</span>' in html
    assert 'id="atlas-status-filter-label">Status</span>' in html
    assert 'resetExplore: targetTab === "explore"' in app_js
    assert "syncNavTabHighlight" in nav_js
    assert "totalShelf > 0 ? `Shelf (${totalShelf})` : \"Shelf\"" in atlas_js

    # X8: Redundant toasts removed while keeping undo toast, errors, and non-obvious confirmations
    assert 'showToast("Saved to your Shelf."' not in recs_js
    assert 'showToast("Saved to your Shelf."' not in atlas_js
    assert 'showToast("Lesson deleted."' not in atlas_js
    assert 'showToast("Lesson deleted."' not in explore_js
    assert 'showToast("Added deeper sections."' not in explore_js
    assert "Marked finished in Atlas." not in explore_js
    assert 'showToast("Removed illustration."' not in media_js
    assert 'showToast("Interactive visual deleted."' not in media_js
    assert 'showToast("Share revoked."' not in share_js
    assert 'showToast(nextNote ? "Note saved." : "Note cleared."' not in atlas_js
    assert "showUndoToast(" in all_js


def test_learn_playtest_runtime_dom_behaviors_in_node() -> None:
    """Verify 12.66, 12.67, and 12.70 runtime DOM behaviors cleanly in Node."""
    if not shutil.which("node"):
        if os.environ.get("TOOLBOX_CI_STRICT", "").strip().lower() in {"1", "true", "yes"}:
            pytest.fail("Node is required for Learn playtest DOM tests under TOOLBOX_CI_STRICT=1")
        pytest.skip("Node is required for Learn playtest DOM tests")

    repo_root = APP_DIR.parents[1]
    ui_entry_uri = (
        repo_root / "packages" / "toolbox-core" / "toolbox_core" / "ui" / "static" / "ui.js"
    ).as_uri()
    state_uri = (STATIC_DIR / "js" / "state.js").as_uri()
    dom_uri = (STATIC_DIR / "js" / "dom.js").as_uri()
    nav_uri = (STATIC_DIR / "js" / "nav.js").as_uri()
    advisor_uri = (STATIC_DIR / "js" / "advisor.js").as_uri()
    share_uri = (STATIC_DIR / "js" / "modals" / "share_domains.js").as_uri()
    atlas_uri = (STATIC_DIR / "js" / "views" / "atlas.js").as_uri()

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

function makeEl(tagName, id = "") {{
  const attrs = new Map();
  const listeners = new Map();
  const childNodes = [];
  let cls = "";
  let textVal = "";
  const el = {{
    nodeType: 1,
    id,
    tagName: String(tagName).toUpperCase(),
    childNodes,
    dataset: {{}},
    style: {{ setProperty() {{}}, removeProperty() {{}} }},
    hidden: false,
    disabled: false,
    checked: false,
    open: false,
    value: "",
    title: "",
    returnValue: "",
    parentNode: null,
    get parentElement() {{ return el.parentNode; }},
    get children() {{ return childNodes.filter((c) => c && c.nodeType === 1); }},
    get childElementCount() {{ return el.children.length; }},
    get className() {{ return cls; }},
    set className(v) {{ cls = String(v || ""); }},
    get textContent() {{
      if (!childNodes.length) return textVal;
      return childNodes.map((c) => (typeof c === "string" ? c : c.textContent || "")).join("");
    }},
    set textContent(v) {{
      childNodes.length = 0;
      textVal = String(v ?? "");
    }},
    classList: {{
      add(...names) {{
        const s = new Set(cls.split(/\\s+/).filter(Boolean));
        for (const n of names) if (n) s.add(n);
        cls = Array.from(s).join(" ");
      }},
      remove(...names) {{
        const s = new Set(cls.split(/\\s+/).filter(Boolean));
        for (const n of names) s.delete(n);
        cls = Array.from(s).join(" ");
      }},
      toggle(name, force) {{
        const s = new Set(cls.split(/\\s+/).filter(Boolean));
        const next = force === undefined ? !s.has(name) : Boolean(force);
        if (next) s.add(name);
        else s.delete(name);
        cls = Array.from(s).join(" ");
        return next;
      }},
      contains(name) {{ return cls.split(/\\s+/).includes(name); }},
    }},
    setAttribute(k, v) {{ attrs.set(k, String(v)); }},
    setAttributeNS(_ns, k, v) {{ attrs.set(k, String(v)); }},
    getAttribute(k) {{ return attrs.has(k) ? attrs.get(k) : null; }},
    removeAttribute(k) {{ attrs.delete(k); }},
    hasAttribute(k) {{ return attrs.has(k); }},
    append(...nodes) {{
      for (const n of nodes) {{
        if (n === null || n === undefined) continue;
        if (typeof n === "string") childNodes.push({{ nodeType: 3, textContent: n }});
        else {{ n.parentNode = el; childNodes.push(n); }}
      }}
    }},
    insertBefore(node, ref) {{
      const idx = childNodes.indexOf(ref);
      node.parentNode = el;
      if (idx >= 0) childNodes.splice(idx, 0, node);
      else childNodes.push(node);
      return node;
    }},
    replaceChildren(...nodes) {{
      childNodes.length = 0;
      textVal = "";
      el.append(...nodes);
    }},
    remove() {{
      if (el.parentNode) {{
        const arr = el.parentNode.childNodes;
        const i = arr.indexOf(el);
        if (i >= 0) arr.splice(i, 1);
        el.parentNode = null;
      }}
    }},
    addEventListener(type, fn) {{
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    }},
    removeEventListener() {{}},
    showModal() {{ el.open = true; }},
    close() {{ el.open = false; }},
    contains(target) {{
      if (target === el) return true;
      return el.children.some((c) => c.contains?.(target));
    }},
    querySelector(sel) {{ return el.querySelectorAll(sel)[0] || null; }},
    querySelectorAll(sel) {{
      const parts = sel.trim().split(/\\s+/);
      const matchesOne = (node, token) => {{
        if (token.startsWith(".")) return node.classList.contains(token.slice(1));
        return node.tagName === token.toUpperCase();
      }};
      const out = [];
      const walk = (node, ancestors) => {{
        for (const c of node.children || []) {{
          if (parts.length === 1) {{
            if (matchesOne(c, parts[0])) out.push(c);
          }} else if (matchesOne(c, parts[parts.length - 1])) {{
            let pi = parts.length - 2;
            for (let ai = ancestors.length - 1; ai >= 0 && pi >= 0; ai -= 1) {{
              if (matchesOne(ancestors[ai], parts[pi])) pi -= 1;
            }}
            if (pi < 0) out.push(c);
          }}
          walk(c, [...ancestors, c]);
        }}
      }};
      walk(el, []);
      return out;
    }},
    scrollTo() {{}},
    focus() {{}},
  }};
  return el;
}}

const byId = new Map();
const ids = [
  "app-shell", "workspace-main", "panel-explore", "panel-atlas", "explore-home",
  "lesson-loading", "lesson-reader", "topbar-share-btn", "scroll-jump-controls",
  "scroll-top-btn", "scroll-bottom-btn", "atlas-panel-heading", "atlas-summary-sub",
  "atlas-shelf-toggle-btn", "shelf-add-toggle-btn", "atlas-domain-filter-row",
  "atlas-domain-filters", "atlas-search-input", "share-dialog", "share-form",
  "share-dialog-title", "share-target-summary", "share-sample-note", "share-recipients-wrap",
  "share-recipients-list", "share-recipients-empty", "share-note-input",
  "share-include-trail-wrap", "share-include-trail", "share-trail-label", "share-link-box",
  "share-link-input", "share-copy-btn", "share-sent-disclosure", "share-sent-count",
  "share-sent-list", "share-submit-btn", "share-cancel-btn", "artifact-dialog",
];
for (const id of ids) byId.set(id, makeEl(id.includes("dialog") ? "dialog" : "div", id));
byId.get("share-submit-btn").append(makeEl("span"));
byId.get("share-sent-count").append(makeEl("span"));

const exploreTabBtn = makeEl("button");
exploreTabBtn.className = "tab-btn active";
exploreTabBtn.dataset.tab = "explore";
exploreTabBtn.setAttribute("role", "tab");
const atlasTabBtn = makeEl("button");
atlasTabBtn.className = "tab-btn";
atlasTabBtn.dataset.tab = "atlas";
atlasTabBtn.setAttribute("role", "tab");
const navButtons = [exploreTabBtn, atlasTabBtn];

globalThis.document = {{
  getElementById: (id) => byId.get(id) || null,
  createElement: (tag) => makeEl(tag),
  createElementNS: (_ns, tag) => makeEl(tag),
  createTextNode: (t) => ({{ nodeType: 3, textContent: String(t) }}),
  querySelector: () => null,
  querySelectorAll: (sel) => (sel.includes(".tab-btn") ? navButtons : []),
  body: makeEl("body"),
  documentElement: makeEl("html"),
  addEventListener: () => {{}},
  removeEventListener: () => {{}},
}};
globalThis.window = {{
  location: {{ hash: "", pathname: "/", origin: "http://127.0.0.1:8190" }},
  history: {{ pushState() {{}}, replaceState() {{}} }},
  matchMedia: () => ({{ matches: false, addEventListener() {{}}, removeEventListener() {{}} }}),
  addEventListener: () => {{}},
  removeEventListener: () => {{}},
  setTimeout,
  clearTimeout,
}};
globalThis.HTMLDialogElement = class HTMLDialogElement {{}};
Object.defineProperty(globalThis.HTMLDialogElement.prototype, "closedBy", {{ value: "any", configurable: true }});
globalThis.requestAnimationFrame = () => 0;
globalThis.CSS = {{ supports: () => false, escape: (s) => String(s) }};

const {{ state, appHooks }} = await import({json.dumps(state_uri)});
await import({json.dumps(dom_uri)});
const {{ switchTab, syncNavTabHighlight }} = await import({json.dumps(nav_uri)});
const {{ decorateLearnProposalCard }} = await import({json.dumps(advisor_uri)});
const {{ openShareDialog }} = await import({json.dumps(share_uri)});
const {{ syncAtlasShelfToggle }} = await import({json.dumps(atlas_uri)});
const {{ renderProposalCard }} = await import("toolbox-ui");

// 1. 12.67: Unconfigured Memory bridge disables add_card & save_memory_card proposals without 503
state.memoryEnabled = false;
for (const action of ["add_card", "save_memory_card"]) {{
  const card = renderProposalCard(
    {{
      id: "prop_" + action,
      action,
      title: "Save JWST card",
      summary: "Vacuum gaps stop conduction.",
      payload: {{ front: "Q?", back: "A." }},
    }},
    {{ decorateCard: decorateLearnProposalCard }},
  );
  const applyBtn = card.querySelector(".tb-proposal-actions .btn-primary");
  const dismissBtn = card.querySelector(".tb-proposal-actions .btn-ghost");
  const note = card.querySelector(".proposal-bridge-note");
  assert.equal(applyBtn?.disabled, true, `${{action}} Apply button must be disabled when Memory unconfigured`);
  assert.equal(applyBtn?.title, "Requires Memory app bridge");
  assert.equal(dismissBtn?.disabled, false, `${{action}} Dismiss button stays enabled`);
  assert.equal(note?.textContent, "Requires Memory app bridge");
}}

// When Memory bridge IS enabled, Apply stays enabled with no warning caption
state.memoryEnabled = true;
const enabledCard = renderProposalCard(
  {{ id: "prop_ok", action: "add_card", title: "Save card", payload: {{ front: "Q", back: "A" }} }},
  {{ decorateCard: decorateLearnProposalCard }},
);
assert.equal(enabledCard.querySelector(".tb-proposal-actions .btn-primary")?.disabled, false);
assert.equal(enabledCard.querySelector(".proposal-bridge-note"), null);

// 2. 12.66: Share dialog gracefully disables controls in Sample Mode without issuing any fetch
let fetchCalls = 0;
globalThis.fetch = async (url) => {{
  fetchCalls += 1;
  return {{
    ok: true,
    status: 200,
    json: async () => ({{ recipients: [], shares: [] }}),
  }};
}};
state.sampleWorkspace = {{ active: true, scenario: "rich" }};
await openShareDialog({{ lesson: {{ id: "lsn_1", title: "JWST at L2" }} }});
assert.equal(fetchCalls, 0, "Sample Mode share dialog must not hit share endpoints");
assert.equal(byId.get("share-sample-note").hidden, false);
assert.equal(byId.get("share-recipients-wrap").hidden, true);
assert.equal(byId.get("share-recipients-empty").hidden, true);
assert.equal(byId.get("share-submit-btn").disabled, true);
assert.equal(byId.get("share-submit-btn").title, "Disabled in Sample Workspace");
assert.equal(byId.get("share-note-input").disabled, true);

// Non-sample mode with 0 household recipients hides Send to section (no blank gap) & shows compact note
state.sampleWorkspace = null;
await openShareDialog({{ lesson: {{ id: "lsn_1", title: "JWST at L2" }} }});
assert.ok(fetchCalls >= 1);
assert.equal(byId.get("share-sample-note").hidden, true);
assert.equal(byId.get("share-recipients-wrap").hidden, true);
assert.equal(byId.get("share-recipients-empty").hidden, false);
assert.equal(byId.get("share-submit-btn").disabled, false);

// 3. 12.70: Shelf button count and Shelf heading count match identically
state.atlas = {{
  stats: {{ shelf_saved: 2, shelf_done: 2 }},
  shelf: [
    {{ id: "s1", status: "saved" }},
    {{ id: "s2", status: "saved" }},
    {{ id: "s3", status: "done" }},
    {{ id: "s4", status: "done" }},
  ],
}};
state.atlasView = "trails";
syncAtlasShelfToggle();
assert.equal(byId.get("atlas-shelf-toggle-btn").textContent.trim(), "Shelf (4)");
state.atlasView = "shelf";
syncAtlasShelfToggle();
assert.equal(byId.get("atlas-panel-heading").textContent.trim(), "Shelf (4)");

// 4. 12.70: Atlas tab stays active when viewing lesson from Atlas, and clicking Explore resets to Explore home
let showedHome = false;
appHooks.showExploreHome = () => {{
  showedHome = true;
  state.activeLesson = null;
  state.lessonReturnTab = "";
  byId.get("lesson-reader").hidden = true;
  byId.get("explore-home").hidden = false;
}};
state.activeTab = "explore";
state.activeLesson = {{ id: "lsn_1", title: "JWST at L2" }};
state.lessonReturnTab = "atlas";
byId.get("lesson-reader").hidden = false;
syncNavTabHighlight();
assert.equal(atlasTabBtn.classList.contains("active"), true, "Atlas tab stays active for Atlas-opened lesson");
assert.equal(exploreTabBtn.classList.contains("active"), false);

await switchTab("explore", {{ skipHash: true, resetExplore: true }});
assert.equal(showedHome, true, "Clicking Explore while reading a lesson returns to Explore home");
assert.equal(exploreTabBtn.classList.contains("active"), true);
assert.equal(atlasTabBtn.classList.contains("active"), false);
"""

    res = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True)
    assert res.returncode == 0, f"Learn playtest DOM test failed:\n{res.stderr}\n{res.stdout}"
