from __future__ import annotations

import re
from pathlib import Path

from conftest import STATIC_DIR, make_settings, read_all_static_js


def test_dom_id_parity_between_html_and_app_js() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    js = read_all_static_js()

    html_ids = set(re.findall(r'\bid="([^"]+)"', html))
    js_ids = set(re.findall(r'\$\("([a-zA-Z0-9_-]+)"\)', js))

    missing = sorted(js_ids - html_ids)
    assert not missing, f"static JS references DOM IDs not found in index.html: {missing}"


def test_zero_native_popups_and_zero_manual_theme_toggles() -> None:
    files = [*sorted(STATIC_DIR.rglob("*.js")), STATIC_DIR / "index.html", STATIC_DIR / "styles.css"]
    for path in files:
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(STATIC_DIR)
        if path.suffix == ".js":
            assert not re.search(r"\b(?:window\.)?(?:confirm|prompt|alert)\s*\(", text), f"Native popup in {rel}"
        assert "data-theme" not in text, f"Manual data-theme found in {rel}"
        assert "theme-toggle" not in text, f"Manual theme toggle found in {rel}"


def test_zero_manual_cache_bust_versions_and_deleted_duplicates() -> None:
    assert not (STATIC_DIR / "markdown.js").exists()
    assert not (STATIC_DIR / "sw.js").exists()
    files = [*sorted(STATIC_DIR.rglob("*.js")), STATIC_DIR / "index.html", STATIC_DIR / "styles.css"]
    for path in files:
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(STATIC_DIR)
        assert "?v=" not in text, f"Manual ?v= cache-bust query found in {rel}"


def test_canonical_makita_chassis_topbar_suite_menu_and_layer_app() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")

    for required in (
        "<!-- TOOLBOX_UI_HEAD -->",
        'class="topbar no-print"',
        'class="btn-icon advisor-toggle-btn"',
        '<tb-icon name="robot"',
        '<tb-suite-menu id="suite-menu"></tb-suite-menu>',
        '<tb-toast-host id="toast-host"></tb-toast-host>',
        'id="shortcuts-dialog"',
        'id="scope-filter-bar"',
        'class="btn btn-ai btn-sm"',
        'class="tb-count tab-badge',
    ):
        assert required in html, f"Missing canonical markup: {required}"

    for removed in (
        'id="topbar-granted-pill"',
        'id="portfolio-pill"',
        'id="user-pill"',
        'id="logout-btn"',
        'id="shortcuts-btn"',
        'id="shortcuts-popover"',
        'id="suite-advisor-btn"',
        'id="confirm-dialog"',
        'id="toast-region"',
        "suite-mobile-actions",
    ):
        assert removed not in html, f"Stale markup still present: {removed}"

    assert "@layer app {" in css

    tabs_bar = re.search(r'<div class="tabs-bar"[^>]*>(.*?)</div>', html, re.S)
    assert tabs_bar is not None
    tab_labels = [
        re.sub(
            r"\s+",
            " ",
            re.sub(r"<[^>]+>", "", re.sub(r'<span[^>]*class="[^"]*tb-count[^"]*"[^>]*>.*?</span>\s*</span>', "", m, flags=re.S)),
        ).strip()
        for m in re.findall(r'<button[^>]+role="tab"[^>]*>(.*?)</button>', tabs_bar.group(1), re.S)
    ]
    assert tab_labels == ["Overview", "Organizations", "Grants", "Thesis"]


def test_close_button_svg_and_autofill_modal_contract() -> None:
    from toolbox_core.testing import audit_close_button_glyphs

    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    js = read_all_static_js()

    assert audit_close_button_glyphs(STATIC_DIR) == []
    for dom_id in (
        'id="grant-mode-toggle"',
        'id="grant-autofill-file-chip"',
        'id="grant-autofill-banner"',
        'id="contrib-mode-toggle"',
        'id="contrib-autofill-file-chip"',
        'id="contrib-autofill-banner"',
        'id="org-mode-toggle"',
        'id="org-autofill-file-chip"',
        'id="org-autofill-banner"',
    ):
        assert dom_id in html, f"Missing autofill modal markup: {dom_id}"

    # Verify eager "New Organization" creation on + Add Org click is gone
    assert '"New Organization"' not in js


def test_sw_precaches_all_split_static_modules_and_serves_200(tmp_path: Path) -> None:
    import json

    from fastapi.testclient import TestClient

    from app.main import create_giving_app

    app = create_giving_app(make_settings(tmp_path))
    static_url = app.state.static_url
    client = TestClient(app)

    sw_resp = client.get("/sw.js")
    assert sw_resp.status_code == 200
    sw_js = sw_resp.text

    expected_assets = sorted(
        static_url(p.relative_to(STATIC_DIR).as_posix())
        for p in STATIC_DIR.rglob("*")
        if p.is_file() and p.suffix in {".js", ".css"} and p.name not in {"sw.js", "sw-extra.js"}
    )
    assert len(expected_assets) >= 16, f"Expected split static JS/CSS modules, got {expected_assets}"
    for url in expected_assets:
        assert f'"{url}"' in sw_js, f"/sw.js missing precached static module: {url}"
        asset_resp = client.get(url)
        assert asset_resp.status_code == 200, f"Precached asset failed to serve 200: {url}"

    # Verify every URL listed in self.__TOOLBOX_SW__ (uiAssets + extraPrecache) returns HTTP 200
    sw_cfg_match = re.search(r"self\.__TOOLBOX_SW__\s*=\s*(\{[\s\S]*?\});", sw_js)
    assert sw_cfg_match is not None, "Missing self.__TOOLBOX_SW__ payload in /sw.js"
    sw_cfg = json.loads(sw_cfg_match.group(1))
    assert not any(u.endswith("/sw-extra.js") for u in sw_cfg.get("extraPrecache", []))
    precache_urls = [*sw_cfg.get("uiAssets", []), *sw_cfg.get("extraPrecache", [])]
    assert len(precache_urls) >= len(expected_assets)
    for url in precache_urls:
        resp = client.get(url)
        assert resp.status_code == 200, f"SW precache entry {url} returned {resp.status_code}"


def test_wave5_card_actions_overflow_menu_and_visual_hygiene_contract() -> None:
    """Verify Wave 5 .tb-card-actions + createOverflowButton rollout & mobile/desktop visual hygiene."""
    import json
    import shutil
    import subprocess

    from toolbox_core.ui import UI_STATIC_DIR

    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    ledger_js = (STATIC_DIR / "js" / "views" / "ledger.js").read_text(encoding="utf-8")
    dossier_js = (STATIC_DIR / "js" / "views" / "org_dossier.js").read_text(encoding="utf-8")
    orgs_js = (STATIC_DIR / "js" / "views" / "orgs.js").read_text(encoding="utf-8")
    thesis_js = (STATIC_DIR / "js" / "views" / "thesis.js").read_text(encoding="utf-8")

    # 1. Contributions table rows, Dossier grant history rows & Draft docket header use shared primitives
    assert "createOverflowButton(" in ledger_js
    assert "createCardActions(" in ledger_js
    assert 'import("toolbox-ui").ActionMenuItem[]' in ledger_js
    assert 'import("toolbox-ui").CardPrimaryAction[]' in ledger_js
    assert "docket-more-btn" in ledger_js
    assert "docket-delete-btn" not in ledger_js
    assert "docket-delete-btn" not in css

    assert "createOverflowButton(" in dossier_js
    assert "createCardActions(" in dossier_js
    assert 'import("toolbox-ui").ActionMenuItem[]' in dossier_js
    assert 'import("toolbox-ui").CardPrimaryAction[]' in dossier_js

    assert "createCardActions(" in orgs_js
    assert 'import("toolbox-ui").CardPrimaryAction[]' in orgs_js

    # 2. Roster & 2-action inline Cause editor stay direct (zero unnecessary overflow)
    for src in (orgs_js, thesis_js):
        assert "createOverflowButton(" not in src
        assert "openActionMenu(" not in src

    # 3. Every icon referenced via `icon:` in migrated files is a valid toolbox-ui icon
    manifest = json.loads((UI_STATIC_DIR / "manifest.json").read_text(encoding="utf-8"))
    allowed_icons = set(manifest["icons"]["allowed"])
    for fname, src in (("ledger.js", ledger_js), ("org_dossier.js", dossier_js), ("orgs.js", orgs_js)):
        for m in re.finditer(r"\bicon:\s*([^,\n}]+)", src):
            for icon_name in re.findall(r'["\']([a-z0-9-]+)["\']', m.group(1)):
                assert icon_name in allowed_icons, f"Invalid action menu icon {icon_name!r} in {fname}"

    # 4. Visual hygiene: zero hover underlines on card titles, zero double-nested stacked borders,
    #    flush compare bar & dossier customizable-select single-line trigger
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert 'class="tb-card-actions compare-bar-actions"' in html
    assert 'class="dossier-jump-trigger"' in html
    assert '<selectedcontent class="dossier-jump-value"></selectedcontent>' in html
    assert ".dossier-jump-select:has(> .dossier-jump-trigger)" in css
    assert ".dossier-jump-value" in css
    assert ".compare-bar-actions" in css
    assert ".table-row-actions-desktop" in css

    org_link_hover = re.search(r"\.org-link:hover\s*\{([^}]*)\}", css)
    assert org_link_hover is not None
    assert "underline" not in org_link_hover.group(1)
    cmp_link_hover = re.search(r"\.compare-org-link:hover\s*\{([^}]*)\}", css)
    assert cmp_link_hover is not None
    assert "underline" not in cmp_link_hover.group(1)
    assert "#subview-contributions > .table-wrapper.stackable" in css
    assert "#subview-checkpoints > .table-wrapper.stackable" in css
    assert "#subview-tax .tb-table-wrapper.stackable" in css
    assert ".card .stackable-compact" in css
    assert ".table-row-actions-mobile" in css
    assert ".table-row-more-desktop" in css

    # 5. Real ESM Node DOM runtime check against live toolbox-ui action_menu.js
    node_bin = shutil.which("node")
    assert node_bin is not None
    ui_entry_uri = (UI_STATIC_DIR / "ui.js").as_uri()
    ledger_uri = (STATIC_DIR / "js" / "views" / "ledger.js").as_uri()
    dossier_uri = (STATIC_DIR / "js" / "views" / "org_dossier.js").as_uri()
    orgs_uri = (STATIC_DIR / "js" / "views" / "orgs.js").as_uri()
    state_uri = (STATIC_DIR / "js" / "state.js").as_uri()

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

class MiniEl {{
  constructor(tag) {{
    this.nodeType = 1;
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.parentNode = null;
    this.attrs = new Map();
    this.dataset = {{}};
    this.style = {{ setProperty(k, v) {{ this[k] = String(v); }} }};
    this.listeners = new Map();
    this._cls = new Set();
    this._text = "";
    this.disabled = false;
    this.hidden = false;
    this.type = "";
    this.title = "";
    this.value = "";
    this.isConnected = true;
    this.classList = {{
      add: (...xs) => xs.forEach((x) => this._cls.add(x)),
      remove: (...xs) => xs.forEach((x) => this._cls.delete(x)),
      contains: (x) => this._cls.has(x),
      toggle: (x, f) => {{
        const on = f === undefined ? !this._cls.has(x) : Boolean(f);
        if (on) this._cls.add(x); else this._cls.delete(x);
        return on;
      }},
    }};
  }}
  get className() {{ return [...this._cls].join(" "); }}
  set className(v) {{ this._cls = new Set(String(v || "").split(/\\s+/).filter(Boolean)); }}
  get textContent() {{ return this._text; }}
  set textContent(v) {{ this._text = String(v ?? ""); this.children = []; }}
  append(...nodes) {{
    for (const n of nodes) {{
      if (typeof n === "string") {{
        const t = new MiniEl("#text");
        t._text = n;
        t.parentNode = this;
        this.children.push(t);
      }} else if (n && typeof n === "object") {{
        n.parentNode = this;
        this.children.push(n);
      }}
    }}
  }}
  replaceChildren(...nodes) {{ this.children = []; this.append(...nodes); }}
  remove() {{
    if (!this.parentNode) return;
    this.parentNode.children = this.parentNode.children.filter((c) => c !== this);
    this.parentNode = null;
  }}
  setAttribute(k, v) {{
    this.attrs.set(k, String(v));
    if (k === "id") this.id = String(v);
  }}
  getAttribute(k) {{ return this.attrs.has(k) ? this.attrs.get(k) : null; }}
  removeAttribute(k) {{ this.attrs.delete(k); }}
  hasAttribute(k) {{ return this.attrs.has(k); }}
  addEventListener(type, fn) {{
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }}
  dispatchClick(detail = 1) {{
    const ev = {{ detail, stopPropagation() {{}}, preventDefault() {{}} }};
    for (const fn of this.listeners.get("click") || []) fn(ev);
  }}
  closest() {{ return null; }}
  contains(node) {{
    if (node === this) return true;
    return this.children.some((c) => c.contains?.(node));
  }}
  getBoundingClientRect() {{ return {{ left: 100, right: 140, top: 100, bottom: 136, width: 40, height: 36 }}; }}
  focus() {{}}
  querySelector(sel) {{ return this.querySelectorAll(sel)[0] || null; }}
  querySelectorAll(sel) {{
    const out = [];
    const parts = sel.split(",").map((s) => s.trim());
    const matchesOne = (el, p) => {{
      if (p.startsWith(".")) return el._cls.has(p.slice(1));
      if (p === "button") return el.tagName === "BUTTON";
      if (p === "a[href]") return el.tagName === "A" && Boolean(el.href);
      return el.tagName === p.toUpperCase();
    }};
    const walk = (node) => {{
      for (const ch of node.children) {{
        if (parts.some((p) => matchesOne(ch, p))) out.push(ch);
        walk(ch);
      }}
    }};
    walk(this);
    return out;
  }}
  allText() {{
    let s = this._text || "";
    for (const ch of this.children) s += " " + ch.allText();
    return s.replace(/\\s+/g, " ").trim();
  }}
}}

class MiniOption extends MiniEl {{
  constructor(text, value) {{ super("option"); this._text = text; this.value = value; }}
}}

const body = new MiniEl("body");
const domById = {{}};
const ensure = (id, tag = "div") => (domById[id] ||= Object.assign(new MiniEl(tag), {{ id }}));
for (const id of [
  "grants-tbody", "contributions-tbody", "checkpoints-tbody", "ledger-scope-note", "panel-ledger",
  "slates-list", "panel-orgs", "orgs-tbody", "org-compare-bar", "org-compare-count",
  "org-compare-chips", "org-compare-clear-btn", "org-compare-open-btn", "org-filters-toggle-btn",
  "auto-assign-causes-btn", "dossier-org-jump", "dossier-prev-btn", "dossier-next-btn",
  "dossier-position-label", "dossier-back-btn", "dossier-not-found-back", "dossier-org-name",
  "dossier-verdict-pill", "dossier-score-pill", "dossier-meta-line", "dossier-flags-row",
  "dossier-reviewed-meta", "dossier-kpi-grid", "dossier-scorecard-host", "dossier-analysis-body",
  "dossier-audit-history-host", "dossier-analysis-sub", "dossier-990-pdf-link",
  "dossier-enrich-990-btn", "dossier-990-summary", "dossier-990-chart-host",
  "dossier-990-table-host", "dossier-grants-sub", "dossier-grants-host", "dossier-docs-list",
]) ensure(id);

const openCompareSpan = new MiniEl("span");
openCompareSpan.textContent = "Compare";
domById["org-compare-open-btn"].append(openCompareSpan);

const jumpTriggerEl = new MiniEl("button");
jumpTriggerEl.className = "dossier-jump-trigger";
const jumpValEl = new MiniEl("selectedcontent");
jumpValEl.className = "dossier-jump-value";
jumpTriggerEl.append(jumpValEl);
domById["dossier-org-jump"].append(jumpTriggerEl);

globalThis.HTMLElement = MiniEl;
globalThis.Element = MiniEl;
globalThis.Node = MiniEl;
globalThis.Option = MiniOption;
globalThis.window = {{
  innerWidth: 1280,
  innerHeight: 800,
  location: {{ pathname: "/", hash: "" }},
  history: {{ pushState() {{}}, replaceState() {{}} }},
  localStorage: {{ getItem: () => null, setItem() {{}} }},
  matchMedia: () => ({{ matches: false, addEventListener() {{}} }}),
  addEventListener() {{}},
  setTimeout: (fn) => 1,
  clearTimeout() {{}},
  requestAnimationFrame: (fn) => (fn(), 1),
  cancelAnimationFrame() {{}},
}};
globalThis.document = {{
  title: "Giving Planner",
  body,
  documentElement: new MiniEl("html"),
  getElementById: (id) => domById[id] || null,
  createElement: (tag) => new MiniEl(tag),
  createElementNS: (_ns, tag) => new MiniEl(tag),
  querySelector: (sel) => (sel.startsWith("#") ? body.children.find((c) => c.id === sel.slice(1)) || null : null),
  querySelectorAll: () => [],
  addEventListener() {{}},
}};

const {{ state, appHooks }} = await import({json.dumps(state_uri)});
const {{ renderLedgerTables, renderSlates }} = await import({json.dumps(ledger_uri)});
const {{ renderOrgDossier }} = await import({json.dumps(dossier_uri)});
const {{ renderOrgsTable }} = await import({json.dumps(orgs_uri)});

let editedContrib = null;
let editedGrant = null;
let editedSlate = null;
let auditedOrg = null;
appHooks.openContribModal = (c) => {{ editedContrib = c; }};
appHooks.openGrantModal = (g) => {{ editedGrant = g; }};
appHooks.openSlateModal = (s) => {{ editedSlate = s; }};
appHooks.promptOrgAiAudit = (o) => {{ auditedOrg = o; }};

state.overview = {{
  timeframe_label: "Trailing 12M",
  active_months: 12,
  settings: {{ daf_provider: "Schwab Charitable" }},
  kpis: {{ daf_balance_usd: 25000, total_contributed_usd: 10000, daf_granted_usd: 5000 }},
  cause_allocation: [{{ id: "c1", name: "Global Health", target_pct: 100, actual_usd: 5000, actual_pct: 100, color: "#4a6318" }}],
  organizations: [
    {{ id: "org_1", name: "GiveDirectly", verdict: "core", avg_score: 4.8, ein_formatted: "27-1661997", cause_bucket_id: "c1", cause_name: "Global Health", cause_color: "#4a6318" }},
    {{ id: "org_2", name: "Clear Fund", verdict: "core", avg_score: 4.6, ein_formatted: "20-8625442", cause_bucket_id: "c1", cause_name: "Global Health", cause_color: "#4a6318" }},
  ],
  checkpoints: [{{ id: "ck_1", as_of_date: "2026-12-01", source: "manual", balance_usd: 25000, holdings: [], notes: "Q4" }}],
  slates: [
    {{
      id: "sl_draft",
      title: "Q4 Rebalance",
      status: "draft",
      target_budget_usd: 5000,
      notes: "",
      items: [{{ id: "it_1", org_id: "org_1", org_name: "GiveDirectly", amount_usd: 2000, cause_bucket_id: "c1", submitted_grant_id: "" }}],
    }},
    {{
      id: "sl_done",
      title: "Q1 Executed",
      status: "executed",
      target_budget_usd: 2000,
      notes: "",
      items: [{{ id: "it_2", org_id: "org_1", org_name: "GiveDirectly", amount_usd: 2000, cause_bucket_id: "c1", submitted_grant_id: "gr_9" }}],
    }},
  ],
}};
state.contributions = [
  {{ id: "c_1", contrib_date: "2026-06-01", asset_kind: "stock", symbol: "VTI", shares: 10, fmv_usd: 3000, cost_basis_usd: 1500, avoided_gain_usd: 1500 }},
];

// 1. DAF Contributions row: desktop overflow trigger + mobile flush .tb-card-actions ([Edit | trash], no ...)
renderLedgerTables();
const contribRow = domById["contributions-tbody"].children[0];
const contribMore = contribRow.querySelector(".table-row-more-desktop");
const contribCardActs = contribRow.querySelector(".table-row-actions-mobile");
assert.ok(contribMore && contribMore.classList.contains("tb-row-more-btn"));
assert.ok(contribCardActs && contribCardActs.classList.contains("tb-card-actions"));
assert.equal(contribCardActs.querySelector(".tb-card-act-more"), null, "2-action contribution card must not render ...");
const contribBtns = contribCardActs.querySelectorAll(".tb-card-act");
assert.equal(contribBtns.length, 2);
assert.equal(contribBtns[0].allText(), "Edit");
assert.equal(contribBtns[1].classList.contains("is-danger"), true);
assert.equal(contribBtns[1].classList.contains("is-icon-only"), true);

// Clicking desktop ... opens singleton #tb-action-menu with Edit + danger Delete
contribMore.dispatchClick(1);
const menu = body.children.find((c) => c.id === "tb-action-menu");
assert.ok(menu, "openActionMenu must mount #tb-action-menu");
const menuItems = menu.querySelectorAll(".tb-action-menu-item");
assert.deepEqual(menuItems.map((m) => m.allText()), ["Edit", "Delete"]);
assert.equal(menuItems[1].classList.contains("is-danger"), true);
menuItems[0].dispatchClick(1);
assert.equal(editedContrib?.id, "c_1");

// 2. Grant Slate Docket headers: draft uses inline Fill Gaps + Record Remaining + ...; executed uses direct trash (no ...)
renderSlates();
const [draftCard, doneCard] = domById["slates-list"].children;
const draftHeadActs = draftCard.querySelector(".docket-head-actions");
const draftMore = draftHeadActs.querySelector(".docket-more-btn");
assert.ok(draftMore && draftMore.classList.contains("tb-row-more-btn"));
assert.match(draftHeadActs.allText(), /Fill Gaps/);
assert.match(draftHeadActs.allText(), /Record Remaining/);
assert.doesNotMatch(draftHeadActs.allText(), /\\bEdit\\b/);
draftMore.dispatchClick(1);
const slateMenuItems = menu.querySelectorAll(".tb-action-menu-item");
assert.deepEqual(slateMenuItems.map((m) => m.allText()), ["Edit Slate", "Delete Slate"]);
slateMenuItems[0].dispatchClick(1);
assert.equal(editedSlate?.id, "sl_draft");

const doneHeadActs = doneCard.querySelector(".docket-head-actions");
assert.equal(doneHeadActs.querySelector(".tb-row-more-btn"), null, "Executed slate (1 action) must not render ...");

// 3. Org Dossier Grant History rows & customizable-select trigger preservation
renderOrgDossier({{
  id: "org_1",
  name: "GiveDirectly",
  verdict: "core",
  grants: [{{ id: "gr_1", grant_date: "2026-04-01", channel: "daf", amount_usd: 2500, designation: "General" }}],
  filings_990: [],
  audits: [],
  documents: [],
}});
renderOrgDossier({{
  id: "org_2",
  name: "Clear Fund",
  verdict: "core",
  grants: [{{ id: "gr_1", grant_date: "2026-04-01", channel: "daf", amount_usd: 2500, designation: "General" }}],
  filings_990: [],
  audits: [],
  documents: [],
}});
const jumpChildren = domById["dossier-org-jump"].children;
assert.equal(jumpChildren[0], jumpTriggerEl, "renderOrgDossier must preserve .dossier-jump-trigger in place");
assert.equal(jumpChildren.filter((c) => c.tagName === "OPTION").length, 2);

const dossierRow = domById["dossier-grants-host"].querySelector("tbody").children[0];
const dossierMore = dossierRow.querySelector(".table-row-more-desktop");
const dossierCardActs = dossierRow.querySelector(".table-row-actions-mobile");
assert.ok(dossierMore && dossierMore.classList.contains("tb-row-more-btn"));
assert.ok(dossierCardActs && dossierCardActs.classList.contains("tb-card-actions"));
assert.equal(dossierCardActs.querySelector(".tb-card-act-more"), null, "2-action grant card must not render ...");
const dossierBtns = dossierCardActs.querySelectorAll(".tb-card-act");
assert.equal(dossierBtns.length, 2);
assert.equal(dossierBtns[0].allText(), "Edit");
assert.equal(dossierBtns[1].classList.contains("is-danger"), true);
assert.equal(dossierBtns[1].classList.contains("is-icon-only"), true);
dossierMore.dispatchClick(1);
const grantMenuItems = menu.querySelectorAll(".tb-action-menu-item");
assert.deepEqual(grantMenuItems.map((m) => m.allText()), ["Edit", "Delete"]);
grantMenuItems[0].dispatchClick(1);
assert.equal(editedGrant?.id, "gr_1");

// 4. Organizations Roster rows: desktop checkbox + inline Audit; mobile flush .tb-card-actions ([Compare/Selected | Audit])
renderOrgsTable();
const [orgRow1, orgRow2] = domById["orgs-tbody"].children;
assert.ok(orgRow1.querySelector(".table-row-actions-desktop"));
const orgCardActs1 = orgRow1.querySelector(".table-row-actions-mobile");
assert.ok(orgCardActs1 && orgCardActs1.classList.contains("tb-card-actions"));
assert.equal(orgCardActs1.querySelector(".tb-card-act-more"), null, "2-action org card must not render ...");
const [cmpAct1, auditAct1] = orgCardActs1.querySelectorAll(".tb-card-act");
assert.equal(cmpAct1.allText(), "Compare");
assert.equal(cmpAct1.getAttribute("aria-pressed"), "false");
assert.equal(auditAct1.allText(), "Audit");
assert.equal(auditAct1.classList.contains("is-ai"), true);

cmpAct1.dispatchClick(1);
assert.deepEqual(state.compareOrgIds, ["org_1"]);
assert.equal(cmpAct1.allText(), "Selected");
assert.equal(cmpAct1.classList.contains("is-active"), true);
assert.equal(cmpAct1.getAttribute("aria-pressed"), "true");
assert.equal(domById["org-compare-bar"].hidden, false);
assert.equal(domById["org-compare-open-btn"].disabled, true);
assert.equal(domById["org-compare-open-btn"].allText(), "Compare");

const cmpAct2 = orgRow2.querySelector(".org-card-compare-act");
cmpAct2.dispatchClick(1);
assert.deepEqual(state.compareOrgIds, ["org_1", "org_2"]);
assert.equal(domById["org-compare-open-btn"].disabled, false);
assert.equal(domById["org-compare-open-btn"].allText(), "Compare (2)");

auditAct1.dispatchClick(1);
assert.equal(auditedOrg?.id, "org_1");
"""

    proc = subprocess.run(
        [node_bin, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Wave 5 DOM runtime test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


def test_playtest_fixes_and_toast_audit_regressions() -> None:
    """Verify playtest regression fixes (X1, X6, 6.36–6.40, X8) across HTML/CSS/JS and Node DOM runtime."""
    import json
    import shutil
    import subprocess

    from toolbox_core.ui import UI_STATIC_DIR

    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    routing_js = (STATIC_DIR / "js" / "routing.js").read_text(encoding="utf-8")
    advisor_js = (STATIC_DIR / "js" / "advisor.js").read_text(encoding="utf-8")
    all_js = read_all_static_js()

    # X1 / 6.34: Primary tab bar strictly scoped to #tabs-bar .tab-btn[data-tab]
    assert 'id="tabs-bar"' in html
    assert '#tabs-bar .tab-btn[data-tab]' in app_js
    assert '#tabs-bar .tab-btn[data-tab]' in routing_js

    # X6: Advisor boots closed with stacked .tb-starter-card prompts and robot/+ New header
    assert 'id="workspace-layout" class="workspace-layout advisor-collapsed"' in html
    assert 'aria-expanded="false"' in html
    assert "defaultOpen: false" in advisor_js
    assert "tb-starter-card" in advisor_js

    # 6.36: app.js keydown guard avoids cancelling ? after initShortcutsDialog opens #shortcuts-dialog
    assert "if (e.defaultPrevented) return;" in app_js

    # 6.37 / 6.38: Mobile compare selectors, sub-nav without static right fade, Thesis & Overview grid fixes
    assert ".compare-page-matrix .tb-compare-pair-bar > select" in css
    assert ".ledger-subview-wrap::after" not in css
    assert "align-items: start;" in css
    assert ".cause-edit-foot" in css

    # X8: Redundant save/narration toasts removed while keeping errors, undo, and CSV import summary
    for removed_toast in (
        "Loaded synthetic sample giving portfolio.",
        "Cleared sample data.",
        "Updated grant.",
        "Recorded grant.",
        "Updated DAF contribution.",
        "Logged DAF contribution.",
        "Saved DAF balance checkpoint.",
        "Saved Grant Slate.",
        "Saved organization profile.",
        "Saved effectiveness audit scorecard.",
        "Organization deleted.",
        "Saved Giving Policy & targets.",
        "Rebalanced remaining docket lines toward underweight causes.",
    ):
        assert removed_toast not in all_js, f"Redundant toast still present: {removed_toast}"
    assert "showUndoToast(" in all_js
    assert "Imported ${parts.join(" in all_js

    node_bin = shutil.which("node")
    assert node_bin is not None
    ui_entry_uri = (UI_STATIC_DIR / "ui.js").as_uri()
    charts_uri = (STATIC_DIR / "charts.js").as_uri()
    state_uri = (STATIC_DIR / "js" / "state.js").as_uri()
    routing_uri = (STATIC_DIR / "js" / "routing.js").as_uri()
    ledger_uri = (STATIC_DIR / "js" / "views" / "ledger.js").as_uri()
    overview_uri = (STATIC_DIR / "js" / "views" / "overview.js").as_uri()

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

class MiniEl {{
  constructor(tag) {{
    this.nodeType = 1;
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.parentNode = null;
    this.attrs = new Map();
    this.dataset = {{}};
    this.style = {{ setProperty(k, v) {{ this[k] = String(v); }} }};
    this.listeners = new Map();
    this._cls = new Set();
    this._text = "";
    this.disabled = false;
    this.hidden = false;
    this.type = "";
    this.title = "";
    this.value = "";
    this.placeholder = "";
    this.isConnected = true;
    this.classList = {{
      add: (...xs) => xs.forEach((x) => this._cls.add(x)),
      remove: (...xs) => xs.forEach((x) => this._cls.delete(x)),
      contains: (x) => this._cls.has(x),
      toggle: (x, f) => {{
        const on = f === undefined ? !this._cls.has(x) : Boolean(f);
        if (on) this._cls.add(x); else this._cls.delete(x);
        return on;
      }},
    }};
  }}
  get className() {{ return [...this._cls].join(" "); }}
  set className(v) {{ this._cls = new Set(String(v || "").split(/\\s+/).filter(Boolean)); }}
  get textContent() {{ return this._text; }}
  set textContent(v) {{ this._text = String(v ?? ""); this.children = []; }}
  append(...nodes) {{
    for (const n of nodes) {{
      if (typeof n === "string") {{
        const t = new MiniEl("#text");
        t._text = n;
        t.parentNode = this;
        this.children.push(t);
      }} else if (n && typeof n === "object") {{
        n.parentNode = this;
        this.children.push(n);
      }}
    }}
  }}
  replaceChildren(...nodes) {{ this.children = []; this.append(...nodes); }}
  remove() {{
    if (!this.parentNode) return;
    this.parentNode.children = this.parentNode.children.filter((c) => c !== this);
    this.parentNode = null;
  }}
  setAttribute(k, v) {{ this.attrs.set(k, String(v)); if (k === "id") this.id = String(v); }}
  getAttribute(k) {{ return this.attrs.has(k) ? this.attrs.get(k) : null; }}
  removeAttribute(k) {{ this.attrs.delete(k); }}
  hasAttribute(k) {{ return this.attrs.has(k); }}
  addEventListener(type, fn) {{
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }}
  dispatchClick(detail = 1) {{
    const ev = {{ detail, stopPropagation() {{}}, preventDefault() {{}} }};
    for (const fn of this.listeners.get("click") || []) fn(ev);
  }}
  closest() {{ return null; }}
  contains(node) {{ return node === this || this.children.some((c) => c.contains?.(node)); }}
  getBoundingClientRect() {{ return {{ left: 100, right: 140, top: 100, bottom: 136, width: 40, height: 36 }}; }}
  focus() {{}}
  querySelector(sel) {{ return this.querySelectorAll(sel)[0] || null; }}
  querySelectorAll(sel) {{
    const out = [];
    const parts = sel.split(",").map((s) => s.trim());
    const matchesOne = (el, p) => {{
      if (p.startsWith(".")) return el._cls.has(p.slice(1));
      return el.tagName === p.toUpperCase();
    }};
    const walk = (node) => {{
      for (const ch of node.children) {{
        if (parts.some((p) => matchesOne(ch, p))) out.push(ch);
        walk(ch);
      }}
    }};
    walk(this);
    return out;
  }}
  allText() {{
    let s = this._text || "";
    for (const ch of this.children) s += " " + ch.allText();
    return s.replace(/\\s+/g, " ").trim();
  }}
}}

class MiniOption extends MiniEl {{
  constructor(text, value) {{ super("option"); this._text = text; this.value = value; }}
}}

const body = new MiniEl("body");
const domById = {{}};
const ensure = (id, tag = "div") => (domById[id] ||= Object.assign(new MiniEl(tag), {{ id }}));
for (const id of [
  "scope-filter-bar", "panel-overview", "panel-orgs", "panel-ledger", "panel-thesis",
  "panel-org-detail", "panel-org-compare",
  "subview-grants", "subview-contributions", "subview-slates", "subview-checkpoints", "subview-tax",
  "add-grant-btn", "add-contrib-btn", "add-checkpoint-btn", "new-slate-btn",
  "ledger-channel-segmented", "open-csv-import-btn", "scan-receipt-btn",
  "ledger-search-input", "ledger-scope-note",
  "grants-tbody", "contributions-tbody", "checkpoints-tbody",
  "tax-year-select", "tax-export-csv-btn", "tax-print-heading", "tax-print-meta", "tax-sponsor-sub",
  "tax-k-deductible", "tax-k-deductible-sub", "tax-k-stock-fmv", "tax-k-stock-sub",
  "tax-k-avoided-gain", "tax-k-ltcg-saved", "tax-k-daf-grants", "tax-k-daf-grants-sub",
  "tax-noncash-badge", "tax-readiness-pill", "tax-checklist-rows", "tax-lots-tbody", "tax-direct-tbody",
  "empty-state-card", "kpi-grid", "pacing-disclosure", "pacing-summary-text", "pacing-summary-badge",
  "pacing-runway-strip", "overview-proforma-toggle", "overview-proforma-label", "cause-proforma-summary",
  "cause-alloc-sub", "cause-bars-host", "overview-cards-grid", "overview-cause-card",
  "daf-holdings-section", "daf-holdings-sub", "daf-holdings-list", "overview-monthly-card",
  "monthly-flow-title", "monthly-flow-host", "overview-radar-card", "attention-list",
]) ensure(id);

globalThis.HTMLElement = MiniEl;
globalThis.Element = MiniEl;
globalThis.Node = MiniEl;
globalThis.Option = MiniOption;
globalThis.window = {{
  innerWidth: 1280,
  innerHeight: 800,
  location: {{ pathname: "/", hash: "" }},
  history: {{ pushState() {{}}, replaceState() {{}} }},
  localStorage: {{ getItem: () => null, setItem() {{}} }},
  matchMedia: () => ({{ matches: false, addEventListener() {{}} }}),
  addEventListener() {{}},
  setTimeout: () => 1,
  clearTimeout() {{}},
  requestAnimationFrame: (fn) => (fn(), 1),
  cancelAnimationFrame() {{}},
}};
globalThis.document = {{
  title: "Giving Planner",
  body,
  documentElement: new MiniEl("html"),
  getElementById: (id) => domById[id] || null,
  createElement: (tag) => new MiniEl(tag),
  createElementNS: (_ns, tag) => new MiniEl(tag),
  querySelector: (sel) => (sel.startsWith("#") ? body.children.find((c) => c.id === sel.slice(1)) || null : null),
  querySelectorAll: () => [],
  addEventListener() {{}},
}};

const {{ fmtUsd }} = await import({json.dumps(charts_uri)});
const {{ state, appHooks }} = await import({json.dumps(state_uri)});
const {{ switchTab, switchLedgerSubview }} = await import({json.dumps(routing_uri)});
const {{ renderLedgerScopeNote, renderLedgerTables, renderTaxSheet }} = await import({json.dumps(ledger_uri)});
const {{ renderOverview }} = await import({json.dumps(overview_uri)});

appHooks.renderLedgerScopeNote = renderLedgerScopeNote;
let editedGrant = null;
appHooks.openGrantModal = (g) => {{ editedGrant = g; }};

// 1. Currency precision consistency (6.40): never mix $21,000 and $0.00
assert.equal(fmtUsd(21000), "$21,000");
assert.equal(fmtUsd(0), "$0");
assert.equal(fmtUsd(500), "$500");

// 2. X1: switchTab ignores invalid/undefined tab keys (cannot blank <main> or corrupt state)
switchTab("overview", {{ updateHash: false }});
assert.equal(state.activeTab, "overview");
assert.equal(domById["panel-overview"].hidden, false);
switchTab(undefined, {{ updateHash: false }});
switchTab("settings", {{ updateHash: false }});
assert.equal(state.activeTab, "overview");
assert.equal(domById["panel-overview"].hidden, false);

// 3. 6.39 & 6.40: Grants Ledger has .tnum date header + Edit/Delete overflow, and Contributions swaps summary note
state.overview = {{
  timeframe_label: "Trailing 12M",
  date_from: "2026-01-01",
  date_to: "2026-12-31",
  active_months: 12,
  available_years: [2027, 2026],
  has_daf_activity: true,
  can_seed_sample: false,
  settings: {{ daf_provider: "Schwab Charitable", ltcg_rate_pct: 23.8 }},
  kpis: {{ total_active_orgs: 0, reviewed_active_count: 0, overdue_orgs_count: 0, unreviewed_active_count: 0 }},
  organizations: [],
  causes: [],
  cause_allocation: [],
  monthly_trend: [],
  attention_items: [],
  checkpoints: [{{ id: "ck1", as_of_date: "2026-12-01", source: "manual", balance_usd: 15000, holdings: [] }}],
  slates: [],
}};
state.grants = [
  {{ id: "gr_10", org_id: "o1", org_name: "GiveDirectly", cause_name: "Global Health", grant_date: "2026-05-01", amount_usd: 1200, channel: "daf", status: "paid" }},
];
state.contributions = [
  {{ id: "cn_1", contrib_date: "2026-03-01", asset_kind: "stock", symbol: "VTI", shares: 10, fmv_usd: 3000, cost_basis_usd: 1000, avoided_gain_usd: 2000 }},
  {{ id: "cn_2", contrib_date: "2026-04-01", asset_kind: "cash", symbol: "", shares: null, fmv_usd: 500, cost_basis_usd: null, avoided_gain_usd: null }},
];

switchTab("ledger", {{ updateHash: false }});
switchLedgerSubview("grants", {{ updateHash: false }});
renderLedgerTables();
assert.match(domById["ledger-scope-note"].textContent, /1 grant$/);
const gRow = domById["grants-tbody"].children[0];
assert.equal(gRow.children[0].className, "tnum", "Grants Date cell must use .tnum (left-aligned)");
const gMore = gRow.querySelector(".table-row-more-desktop");
const gCardActs = gRow.querySelector(".table-row-actions-mobile");
assert.ok(gMore && gMore.classList.contains("tb-row-more-btn"));
assert.ok(gCardActs && gCardActs.classList.contains("tb-card-actions"));
gMore.dispatchClick(1);
const menu = body.children.find((c) => c.id === "tb-action-menu");
const gMenuItems = menu.querySelectorAll(".tb-action-menu-item");
assert.deepEqual(gMenuItems.map((m) => m.allText()), ["Edit", "Delete"]);
gMenuItems[0].dispatchClick(1);
assert.equal(editedGrant?.id, "gr_10");

// Switching to Contributions immediately swaps summary note from grants -> DAF contributions
switchLedgerSubview("contributions", {{ updateHash: false }});
assert.equal(domById["ledger-scope-note"].hidden, false);
assert.match(domById["ledger-scope-note"].textContent, /2 DAF contributions/);
assert.doesNotMatch(domById["ledger-scope-note"].textContent, /grant/);
assert.equal(domById["ledger-search-input"].placeholder, "Filter transfers…");
assert.ok(domById["ledger-search-input"].placeholder.length <= 30);

// Switching to Balances / Tax Sheet hides the Grants/Contributions scope note
switchLedgerSubview("checkpoints", {{ updateHash: false }});
assert.equal(domById["ledger-scope-note"].hidden, true);
assert.equal(domById["checkpoints-tbody"].children[0].children[0].className, "tnum");
switchLedgerSubview("tax", {{ updateHash: false }});
assert.equal(domById["ledger-scope-note"].hidden, true);

// 4. 6.40: Empty state Overview (0 orgs) must not claim recipients are freshly audited
renderOverview();
assert.doesNotMatch(domById["attention-list"].allText(), /freshly audited/i);
assert.doesNotMatch(domById["kpi-grid"].allText(), /All active recipients up to date/i);

// 5. 6.40: Empty Tax Year 2027 must NOT show CPA-Ready or green Ready checks
state.taxYear = "2027";
state.taxSheetGrants = [];
state.taxSheetContribs = [];
renderTaxSheet();
assert.equal(domById["tax-readiness-pill"].textContent, "No activity");
assert.equal(domById["tax-readiness-pill"].className, "tb-badge");
assert.doesNotMatch(domById["tax-checklist-rows"].allText(), /Ready/);
assert.equal(domById["tax-k-deductible"].textContent, "$0");
assert.equal(domById["tax-k-deductible-sub"].textContent, "$0 DAF inflow + $0 direct");
"""

    proc = subprocess.run(
        [node_bin, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Playtest regression test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"


def test_round2_mobile_dossier_header_and_cadence_tile() -> None:
    """Round 2 #12: Mobile Dossier selector spans full width cleanly and CADENCE KPI tile uses compact responsive typography."""
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    m = re.search(r"@media\s*\(max-width:\s*640px\)\s*\{\s*\.dossier-stepper\s*\{([^}]*)\}", css)
    assert m is not None, "Expected @media (max-width: 640px) .dossier-stepper layout rule"
    assert "display: grid;" in m.group(1)
    assert "grid-template-columns: repeat(2, minmax(0, 1fr));" in m.group(1)
    assert "grid-column: 1 / -1;" in css
    assert "#dossier-kpi-grid .kpi-value" in css
    assert "clamp(0.92rem," in css

