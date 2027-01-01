"""Wave 1 (Finance Suite Consolidation) tests for Giving Planner (GIVING-0 through GIVING-6)."""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
import subprocess
from datetime import date
from pathlib import Path

from conftest import STATIC_DIR, make_settings, read_all_static_js
from fastapi.testclient import TestClient

from app.analytics import compute_overview
from app.db import Database
from app.main import create_giving_app
from app.prompts import build_advisor_prompt, export_advisor_workspace
from app.routes import deps as routes_deps
from app.routes import schemas as routes_schemas


def _make_client(tmp_path: Path) -> TestClient:
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir(exist_ok=True)
    (al_dir / "giving.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": []}),
        encoding="utf-8",
    )
    settings = make_settings(tmp_path, allowlist_file=al_dir / "giving.json")
    client = TestClient(create_giving_app(settings))
    assert client.post("/api/auth/dev").status_code == 200
    return client


def test_giving0_direct_only_and_daf_invariant_analytics_and_prompt(tmp_path: Path) -> None:
    db = Database(tmp_path / "giving0.db")
    user = db.upsert_user(email="direct@example.com", name="Direct Donor", picture="", role="admin")
    org_a, _ = db.find_or_create_org(user["id"], name="Community Health Clinic", ein="123456789")
    org_b, _ = db.find_or_create_org(user["id"], name="Local Pantry", ein="987654321")

    # 1. Pure direct giver: 3 direct grants (2 >= $250, 1 confirmed CWA, 1 missing CWA) + 1 employer match
    db.create_grant(
        user["id"],
        org_id=org_a["id"],
        grant_date="2026-06-01",
        amount_usd=600.0,
        channel="direct",
        cwa_received=True,
    )
    db.create_grant(
        user["id"],
        org_id=org_b["id"],
        grant_date="2026-07-01",
        amount_usd=300.0,
        channel="direct",
        cwa_received=False,
    )
    db.create_grant(
        user["id"],
        org_id=org_b["id"],
        grant_date="2026-08-01",
        amount_usd=100.0,
        channel="direct",
        cwa_received=False,
    )
    db.create_grant(
        user["id"],
        org_id=org_a["id"],
        grant_date="2026-08-15",
        amount_usd=250.0,
        channel="employer_match",
    )

    ref = date(2026, 12, 15)
    ov_direct = compute_overview(
        orgs=db.list_orgs(user["id"]),
        causes=db.list_causes(user["id"]),
        all_grants=db.list_grants(user["id"]),
        all_contributions=db.list_contributions(user["id"]),
        checkpoints=db.list_daf_checkpoints(user["id"]),
        slates=db.list_slates(user["id"]),
        settings=db.get_user_settings(user["id"]),
        timeframe="full_year",
        year=2026,
        reference_date=ref,
    )
    assert ov_direct["has_daf_activity"] is False
    kpis = ov_direct["kpis"]
    assert kpis["has_daf_activity"] is False
    assert kpis["total_granted_usd"] == 1250.0
    assert kpis["direct_granted_usd"] == 1000.0
    assert kpis["direct_deductible_usd"] == 1000.0
    assert kpis["direct_est_deduction_savings_usd"] == 370.0
    assert kpis["direct_cwa_required_count"] == 2
    assert kpis["direct_cwa_confirmed_count"] == 1
    assert kpis["direct_cwa_missing_count"] == 1
    assert kpis["employer_match_granted_usd"] == 250.0
    assert all(a["kind"] != "daf_pacing" for a in ov_direct["attention_items"])

    # Advisor prompt adapts cleanly for pure Direct giver and omits stale channel=
    prompt_direct = build_advisor_prompt(
        user_message="How am I tracking?",
        overview=ov_direct,
        causes=db.list_causes(user["id"]),
        settings=db.get_user_settings(user["id"]),
        portfolio_context=None,
        client_context={"active_tab": "ledger", "active_subview": "grants", "selected_org_id": org_a["id"]},
    )
    assert "channel=" not in prompt_direct
    assert "Direct Deductible Giving" in prompt_direct
    assert "Receipts / CWA" in prompt_direct
    assert "ledger/grants" in prompt_direct
    assert f"focused org_id={org_a['id']}" in prompt_direct

    # 2. Add DAF contribution + DAF balance + DAF grant; verify channel="direct" NEVER corrupts DAF metrics!
    db.create_contribution(user["id"], contrib_date="2026-03-01", fmv_usd=20000.0, asset_kind="stock", symbol="VTI")
    db.upsert_daf_checkpoint(user["id"], as_of_date="2026-12-01", balance_usd=15000.0)
    db.create_grant(user["id"], org_id=org_a["id"], grant_date="2026-05-01", amount_usd=16000.0, channel="daf")

    ov_filtered = compute_overview(
        orgs=db.list_orgs(user["id"]),
        causes=db.list_causes(user["id"]),
        all_grants=db.list_grants(user["id"]),
        all_contributions=db.list_contributions(user["id"]),
        checkpoints=db.list_daf_checkpoints(user["id"]),
        slates=db.list_slates(user["id"]),
        settings=db.get_user_settings(user["id"]),
        timeframe="full_year",
        year=2026,
        channel="direct",
        reference_date=ref,
    )
    assert ov_filtered["has_daf_activity"] is True
    fk = ov_filtered["kpis"]
    assert fk["has_daf_activity"] is True
    assert fk["daf_granted_usd"] == 16000.0
    assert fk["payout_ratio_pct"] == 80.0
    assert fk["net_daf_accumulation_usd"] == 4000.0
    # 80% payout >= 75% threshold -> must NOT emit false daf_pacing radar alert!
    assert all(a["kind"] != "daf_pacing" for a in ov_filtered["attention_items"])

    # 3. Prior-year DAF activity still sets has_daf_activity=True even in an empty current-year window
    ov_next_yr = compute_overview(
        orgs=db.list_orgs(user["id"]),
        causes=db.list_causes(user["id"]),
        all_grants=db.list_grants(user["id"]),
        all_contributions=db.list_contributions(user["id"]),
        checkpoints=db.list_daf_checkpoints(user["id"]),
        slates=db.list_slates(user["id"]),
        settings=db.get_user_settings(user["id"]),
        timeframe="full_year",
        year=2027,
        reference_date=date(2027, 2, 1),
    )
    assert ov_next_yr["has_daf_activity"] is True


def test_giving5_is_recurring_runway_fallback_and_grants_csv_export(tmp_path: Path) -> None:
    db = Database(tmp_path / "giving5.db")
    user = db.upsert_user(email="rec@example.com", name="Rec Donor", picture="", role="admin")
    org_new, _ = db.find_or_create_org(user["id"], name="New Monthly Charity")
    org_two, _ = db.find_or_create_org(user["id"], name="Two Cycle Charity")
    org_qtr, _ = db.find_or_create_org(user["id"], name="Quarterly Charity")
    org_dir, _ = db.find_or_create_org(user["id"], name="Direct Recurring Charity")

    ref = date(2026, 12, 15)
    db.upsert_daf_checkpoint(user["id"], as_of_date="2026-12-15", balance_usd=9000.0)

    # Single recent DAF grant marked is_recurring=True -> must count in recurring_monthly_daf_usd!
    db.create_grant(
        user["id"],
        org_id=org_new["id"],
        grant_date="2026-12-01",
        paid_date="2026-12-05",
        amount_usd=600.0,
        channel="daf",
        is_recurring=True,
    )
    # Two spaced DAF grants marked is_recurring=True (still < 3 cycles) -> latest amount ($400) counts
    db.create_grant(
        user["id"],
        org_id=org_two["id"],
        grant_date="2026-10-05",
        amount_usd=300.0,
        channel="daf",
        is_recurring=True,
    )
    db.create_grant(
        user["id"],
        org_id=org_two["id"],
        grant_date="2026-11-05",
        amount_usd=400.0,
        channel="daf",
        is_recurring=True,
    )
    # Quarterly DAF grants (90 days apart) -> must NOT be falsely treated as monthly burn
    db.create_grant(
        user["id"],
        org_id=org_qtr["id"],
        grant_date="2026-06-01",
        amount_usd=2000.0,
        channel="daf",
        is_recurring=True,
    )
    db.create_grant(
        user["id"],
        org_id=org_qtr["id"],
        grant_date="2026-09-01",
        amount_usd=2000.0,
        channel="daf",
        is_recurring=True,
    )
    # Direct recurring grant -> must NOT pollute DAF runway
    db.create_grant(
        user["id"],
        org_id=org_dir["id"],
        grant_date="2026-12-02",
        amount_usd=500.0,
        channel="direct",
        is_recurring=True,
    )

    grants = db.list_grants(user["id"])
    ov = compute_overview(
        orgs=db.list_orgs(user["id"]),
        causes=db.list_causes(user["id"]),
        all_grants=grants,
        all_contributions=[],
        checkpoints=db.list_daf_checkpoints(user["id"]),
        slates=[],
        settings=db.get_user_settings(user["id"]),
        timeframe="12m",
        reference_date=ref,
    )
    # $600 (org_new) + $400 (org_two latest) = $1,000/mo -> 9.0 months runway on $9,000 DAF balance
    assert ov["kpis"]["recurring_monthly_daf_usd"] == 1000.0
    assert ov["kpis"]["recurring_runway_months"] == 9.0

    # Advisor workspace grants.csv exposes paid_date and is_recurring columns
    ws_dir = tmp_path / "advisor_ws"
    export_advisor_workspace(
        workspace_dir=ws_dir,
        overview=ov,
        grants=grants,
        contributions=[],
        orgs=ov["organizations"],
        causes=db.list_causes(user["id"]),
        slates=[],
        settings=db.get_user_settings(user["id"]),
        org_docs=[],
        portfolio_context=None,
    )
    with (ws_dir / "grants.csv").open("r", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert "paid_date" in rows[0]
    assert "is_recurring" in rows[0]
    new_row = next(r for r in rows if r["org_name"] == "New Monthly Charity")
    assert new_row["paid_date"] == "2026-12-05"
    assert new_row["is_recurring"] == "1"


def test_giving6_checkpoints_untruncated_and_dead_symbols_pruned(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    # Create 12 monthly DAF balance checkpoints -> overview must return ALL 12 (no [:10] truncation!)
    for mo in range(1, 13):
        resp = client.post(
            "/api/daf-checkpoints",
            json={"as_of_date": f"2026-{mo:02d}-28", "balance_usd": 10000.0 + mo * 500.0, "notes": f"Month {mo}"},
        )
        assert resp.status_code == 201
    ov = client.get("/api/overview").json()
    assert len(ov["checkpoints"]) == 12

    # Confirm unused Pydantic models & deps helpers were pruned cleanly
    for removed_schema in (
        "GoogleAuthRequest",
        "AdvisorMessageRequest",
        "ApplyProposalPayload",
        "BatchApplyProposalsPayload",
        "DismissProposalsPayload",
    ):
        assert not hasattr(routes_schemas, removed_schema), f"Unused schema still present: {removed_schema}"

    for removed_dep in (
        "get_runner",
        "get_signer",
        "get_proposal_registry",
        "get_bridge_hub",
        "touch_app_activity",
        "set_session_cookie",
        "bootstrap_for_user",
    ):
        assert not hasattr(routes_deps, removed_dep), f"Unused dep helper still present: {removed_dep}"


def test_wave1_frontend_contracts_and_behaviors() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    all_js = read_all_static_js()
    entry_modals_js = (STATIC_DIR / "js" / "modals" / "entry_modals.js").read_text(encoding="utf-8")

    # GIVING-0 hygiene & structure
    assert "Tax Checkup" not in html
    assert "Tax Checkup" not in all_js
    assert 'id="channel-segmented"' not in html
    assert 'id="ledger-channel-segmented"' in html
    assert 'data-channel="employer_match"' in html

    # GIVING-1: Dossier Edit Profile button + stripped #org-modal
    assert 'id="dossier-edit-profile-btn"' in html
    for removed in (
        'id="org-modal-pane-analysis"',
        'id="org-modal-scorecard-host"',
        'id="org-audit-history"',
        'id="org-990-card"',
        'id="org-docs-card"',
        'id="org-modal-ai-audit-btn"',
        'id="org-modal-open-page-link"',
    ):
        assert removed not in html, f"Legacy #org-modal element still present: {removed}"

    # GIVING-2: Thesis strategy fields + Sync Suite Tax Rates switch (no duplicated plumbing fields)
    assert 'id="set-sync-suite-rates"' in html
    assert 'id="set-daf-provider"' not in html
    assert 'id="set-review-cadence"' not in html
    assert 'id="apply-suite-rates-btn"' not in html

    # GIVING-3: Subview switcher at top of #panel-ledger + #csv-import-modal + no mobile display:none trap
    assert "ledger-importer-card" not in html
    assert "ledger-importer-card" not in css
    assert 'id="csv-import-modal"' in html
    assert 'id="open-csv-import-btn"' in html
    assert html.index('id="ledger-subview-segmented"') < html.index('id="csv-dropzone"')

    # GIVING-4: Cause Mix Donut removed
    assert 'id="cause-donut-host"' not in html
    assert "renderCauseDonut" not in all_js

    # GIVING-5: Dead receipt fields removed from entry_modals.js
    assert "ext.paid_date" not in entry_modals_js
    assert "ext.is_recurring" not in entry_modals_js

    # Behavioral Node harness for GIVING-0 (DAF vs Direct Overview + Grants channel filter), GIVING-1, GIVING-2, GIVING-6
    node_bin = shutil.which("node")
    assert node_bin is not None

    def _strip_esm(path: Path) -> str:
        src = path.read_text(encoding="utf-8")
        src = re.sub(r"(?m)^import\s+[\s\S]*?from\s+['\"][^'\"]+['\"];\s*$", "", src)
        src = re.sub(r"(?m)^export\s+(?:const|let)\s+", "var ", src)
        src = re.sub(r"(?m)^export\s+(?=(?:async\s+)?(?:function|var)\b)", "", src)
        return src

    harness = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");

class FakeEl {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.dataset = {};
    this.style = { setProperty(k, v) { this[k] = String(v); } };
    this.attrs = {};
    this.listeners = {};
    this.className = "";
    this.classList = {
      add: (...cls) => {
        const cur = new Set(this.className.split(/\s+/).filter(Boolean));
        cls.forEach((c) => cur.add(c));
        this.className = [...cur].join(" ");
      },
      remove: (...cls) => {
        const cur = new Set(this.className.split(/\s+/).filter(Boolean));
        cls.forEach((c) => cur.delete(c));
        this.className = [...cur].join(" ");
      },
      toggle: (cls, force) => {
        const cur = new Set(this.className.split(/\s+/).filter(Boolean));
        const add = force === undefined ? !cur.has(cls) : Boolean(force);
        if (add) cur.add(cls);
        else cur.delete(cls);
        this.className = [...cur].join(" ");
        return add;
      },
      contains: (cls) => this.className.split(/\s+/).includes(cls),
    };
    this.textContent = "";
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this.open = false;
    this.placeholder = "";
    this.title = "";
  }
  append(...nodes) {
    for (const n of nodes) {
      if (typeof n === "string") {
        const t = new FakeEl("#text");
        t.textContent = n;
        this.children.push(t);
      } else if (n && typeof n === "object") {
        this.children = this.children.filter((x) => x !== n);
        this.children.push(n);
      }
    }
  }
  replaceChildren(...nodes) {
    this.children = [];
    this.append(...nodes);
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  querySelectorAll(sel) {
    const out = [];
    const walk = (node) => {
      for (const ch of node.children) {
        if (sel.startsWith(".")) {
          if ((ch.className || "").split(/\s+/).includes(sel.slice(1))) out.push(ch);
        } else if (ch.tagName === sel.toUpperCase()) {
          out.push(ch);
        }
        walk(ch);
      }
    };
    walk(this);
    return out;
  }
  allText() {
    let s = this.textContent || "";
    for (const ch of this.children) s += " " + ch.allText();
    return s.replace(/\s+/g, " ").trim();
  }
}

const domById = {};
const ensureEl = (id, tag = "div") => (domById[id] ||= new FakeEl(tag));
for (const id of [
  "scope-filter-bar", "timeframe-select", "year-select", "custom-from-input", "custom-to-input",
  "panel-overview", "panel-orgs", "panel-ledger", "panel-thesis", "panel-org-detail", "panel-org-compare",
  "subview-grants", "subview-contributions", "subview-slates", "subview-checkpoints", "subview-tax",
  "add-grant-btn", "add-contrib-btn", "add-checkpoint-btn", "new-slate-btn",
  "ledger-channel-segmented", "open-csv-import-btn", "scan-receipt-btn", "ledger-search-input", "ledger-scope-note",
  "empty-state-card", "kpi-grid", "pacing-disclosure", "pacing-summary-text", "pacing-summary-badge",
  "pacing-runway-strip", "overview-proforma-toggle", "overview-proforma-label", "cause-proforma-summary",
  "cause-alloc-sub", "cause-bars-host", "overview-cards-grid", "overview-cause-card",
  "daf-holdings-section", "daf-holdings-sub", "daf-holdings-list", "overview-monthly-card",
  "monthly-flow-title", "monthly-flow-host", "overview-radar-card", "attention-list",
  "set-annual-target", "set-target-pct-portfolio", "set-marginal-rate", "set-ltcg-rate",
  "set-thesis-notes", "set-sync-suite-rates", "thesis-suite-rates-note", "cause-target-sum-note",
  "causes-editor-list", "settings-form", "add-cause-btn", "cause-modal", "cause-form",
  "cs-name", "cs-target-pct", "cs-color", "cs-description",
  "org-modal", "org-modal-title", "org-modal-sub", "org-modal-tabs", "org-modal-pane-profile",
  "org-modal-pane-scorecard", "org-modal-delete-btn", "org-modal-done-btn", "org-modal-save-audit-btn",
  "org-modal-close-btn", "org-profile-form", "org-profile-submit-btn", "org-audit-form",
  "org-ed-name", "org-ed-ein", "org-ed-cause", "org-ed-status", "org-ed-website", "org-ed-enrich-btn",
  "org-propublica-search-btn", "propublica-picker", "org-autofill-text",
  "audit-reviewed-at", "audit-verdict", "audit-evidence", "audit-cost-eff", "audit-room",
  "audit-transparency", "audit-alignment", "audit-rationale", "audit-live-avg",
  "audit-add-rating-btn", "audit-external-ratings-host",
  "advisor-resizer", "workspace-layout", "advisor-pane", "advisor-scrim", "toggle-advisor-btn",
  "chat-close-btn", "app-shell", "advisor-messages", "advisor-form", "advisor-input",
  "chat-send-btn", "chat-cancel-btn", "advisor-status", "chat-thread-select",
  "chat-new-btn", "chat-delete-thread-btn",
]) ensureEl(id);

const monthlyChartCalls = [];
const apiCalls = [];
const closedDialogs = [];
const openedDialogs = [];
let advisorCtrlOpts = null;

const ctx = {
  Intl, Date, Map, Set, Number, Math, URLSearchParams,
  window: {
    location: { pathname: "/", hash: "" },
    history: { pushState() {}, replaceState() {} },
    localStorage: { getItem: () => null },
    matchMedia: () => ({ matches: false }),
  },
  document: {
    title: "Giving Planner",
    getElementById: (id) => domById[id] || null,
    createElement: (tag) => new FakeEl(tag),
    querySelector: () => null,
    querySelectorAll: () => [],
  },
  $: (id) => domById[id] || null,
  tzHeaders: () => ({}),
  lsGet: () => "0",
  initPaneResizer: () => {},
  initAdvisorDrawer: () => ({ setOpen() {} }),
  createAdvisorController: (opts) => { advisorCtrlOpts = opts; return { ensureLoaded() {}, isStreaming: () => false }; },
  scrollIntoViewSafe: () => {},
  swapPanel: (_c, fn) => fn(),
  attachAutofillPane: () => ({ reset() {}, setMode() {}, setStatus() {}, runExtract() {} }),
  openDialog: (d) => { d.open = true; openedDialogs.push(d); },
  closeDialog: (d) => { d.open = false; closedDialogs.push(d); },
  openModal: (d) => { d.open = true; openedDialogs.push(d); },
  flashAutofilled: () => {},
  getEffectiveTimezone: () => "UTC",
  disableAutofill: (el) => el,
  applyNoAutofill: (el) => el,
  confirmAction: async () => true,
  confirmDialog: async () => true,
  resetAutofillCtrl: () => {},
  showToast: () => {},
  tbShowToast: () => {},
  showUndoToast: () => {},
  flushPendingUndoCommits: () => {},
  normalizeHexColor: (v) => v || "#4a6318",
  isModifiedLinkClick: () => false,
  tbIcon: (name) => { const el = new FakeEl("tb-icon"); el.setAttribute("name", name); return el; },
  fmtUsd: (v, signed = false) => {
    const n = Number(v || 0);
    const abs = `$${Math.abs(n).toLocaleString("en-US", { maximumFractionDigits: 0 })}`;
    if (n < 0) return `-${abs}`;
    return signed && n > 0 ? `+${abs}` : abs;
  },
  fmtCompactUsd: (v) => `$${(Number(v || 0) / 1000).toFixed(0)}k`,
  fmtExactUsd: (v) => `$${Number(v || 0).toFixed(2)}`,
  renderCauseAllocationBars: () => {},
  renderMonthlyFlowChart: (_host, _trend, opts) => { monthlyChartCalls.push(opts); },
  enrichSingleOrg: () => {},
  apiFetch: async (url, opts) => {
    apiCalls.push({ url, opts });
    if (url === "/api/orgs/org_1") {
      return {
        id: "org_1", name: "Meridian", ein: "123456789", ein_formatted: "12-3456789",
        status: "active", verdict: "keep", grants: [], latest_audit: null,
      };
    }
    return {};
  },
};

vm.createContext(ctx);
vm.runInContext(process.env.STATE_SRC, ctx);
vm.runInContext(process.env.ROUTING_SRC, ctx);
vm.runInContext(process.env.OVERVIEW_SRC, ctx);
vm.runInContext(process.env.THESIS_SRC, ctx);
vm.runInContext(process.env.ORG_MODAL_SRC, ctx);
vm.runInContext(process.env.ADVISOR_SRC, ctx);

(async () => {
  // 1. GIVING-6 & GIVING-0 routing: search hidden on checkpoints, dynamic placeholder, channel filter only on grants
  ctx.state.activeTab = "ledger";
  ctx.switchLedgerSubview("grants", { updateHash: false });
  assert.equal(domById["ledger-search-input"].hidden, false);
  assert.equal(domById["ledger-search-input"].placeholder, "Filter grants…");
  assert.equal(domById["ledger-channel-segmented"].hidden, false);
  assert.equal(domById["open-csv-import-btn"].hidden, false);

  ctx.switchLedgerSubview("contributions", { updateHash: false });
  assert.equal(domById["ledger-search-input"].hidden, false);
  assert.equal(domById["ledger-search-input"].placeholder, "Filter contributions…");
  assert.equal(domById["ledger-channel-segmented"].hidden, true);
  assert.equal(domById["open-csv-import-btn"].hidden, false);

  ctx.switchLedgerSubview("checkpoints", { updateHash: false });
  assert.equal(domById["ledger-search-input"].hidden, true);
  assert.equal(domById["ledger-channel-segmented"].hidden, true);
  assert.equal(domById["open-csv-import-btn"].hidden, false);

  ctx.switchLedgerSubview("slates", { updateHash: false });
  assert.equal(domById["ledger-search-input"].hidden, true);
  assert.equal(domById["ledger-channel-segmented"].hidden, true);
  assert.equal(domById["open-csv-import-btn"].hidden, true);

  // Hash ch= ignored on Overview, honored on Grants -> Ledger (including employer_match)
  ctx.window.location.hash = "#ch=direct";
  ctx.applyHashState({ resetDefaults: true });
  assert.equal(ctx.state.activeTab, "overview");
  assert.equal(ctx.state.channel, "all");

  ctx.window.location.hash = "#tab=ledger&ch=employer_match";
  ctx.applyHashState({ resetDefaults: true });
  assert.equal(ctx.state.activeTab, "ledger");
  assert.equal(ctx.state.ledgerSubview, "grants");
  assert.equal(ctx.state.channel, "employer_match");

  // 2. GIVING-0 & GIVING-4: Direct-only Overview adaptation
  ctx.state.overview = {
    timeframe_label: "Trailing 12M",
    active_months: 12,
    has_daf_activity: false,
    can_seed_sample: false,
    organizations: [{ id: "org_1", name: "Clinic" }],
    causes: [],
    cause_allocation: [],
    slates: [],
    attention_items: [],
    monthly_trend: [{ month: "2026-06", granted_usd: 1000, contributed_usd: 0 }],
    settings: { annual_giving_target_usd: 2000, target_pct_of_portfolio: 0 },
    kpis: {
      has_daf_activity: false,
      total_granted_usd: 1250,
      daf_granted_usd: 0,
      direct_granted_usd: 1000,
      direct_deductible_usd: 1000,
      direct_est_deduction_savings_usd: 370,
      direct_cwa_required_count: 2,
      direct_cwa_confirmed_count: 1,
      direct_cwa_missing_count: 1,
      employer_match_granted_usd: 250,
      annualized_granted_usd: 1250,
      annual_target_usd: 2000,
      grant_count: 4,
      org_count_granted: 2,
      total_contributed_usd: 0,
      daf_holdings: [],
      total_active_orgs: 2,
      reviewed_active_count: 1,
      overdue_orgs_count: 0,
      unreviewed_active_count: 1,
    },
    portfolio_bridge: { connected: false, found: false },
  };
  ctx.renderOverview();
  const kpiDirectText = domById["kpi-grid"].allText();
  assert.match(kpiDirectText, /\$1,000 Direct · \$250 Match/);
  assert.match(kpiDirectText, /Deductible Giving/);
  assert.match(kpiDirectText, /Est\. tax savings \$370/);
  assert.match(kpiDirectText, /Receipts \/ CWA \(≥\$250\)/);
  assert.match(kpiDirectText, /1 \/ 2 Confirmed/);
  assert.match(kpiDirectText, /1 direct gift ≥\$250 missing receipt/);
  assert.doesNotMatch(kpiDirectText, /DAF Contributed/);

  assert.equal(domById["pacing-runway-strip"].children.length, 2);
  assert.equal(domById["pacing-runway-strip"].classList.contains("pacing-strip-direct"), true);
  assert.match(domById["pacing-runway-strip"].allText(), /Direct Giving Pace/);
  assert.doesNotMatch(domById["pacing-runway-strip"].allText(), /Net DAF Flow/);
  assert.equal(domById["daf-holdings-section"].hidden, true);
  assert.equal(domById["monthly-flow-title"].textContent, "Monthly Grants");
  assert.equal(monthlyChartCalls.at(-1).hasDaf, false);
  assert.equal(domById["overview-cards-grid"].classList.contains("no-daf-holdings"), true);
  assert.deepEqual(
    domById["overview-cards-grid"].children,
    [domById["overview-cause-card"], domById["overview-radar-card"], domById["overview-monthly-card"], domById["daf-holdings-section"]],
  );

  // 3. DAF-aware Overview with holdings -> balanced 2x2 grid & channel breakdown
  ctx.state.overview.has_daf_activity = true;
  ctx.state.overview.kpis.has_daf_activity = true;
  ctx.state.overview.kpis.daf_granted_usd = 5000;
  ctx.state.overview.kpis.total_granted_usd = 6250;
  ctx.state.overview.kpis.total_contributed_usd = 8000;
  ctx.state.overview.kpis.daf_balance_usd = 12000;
  ctx.state.overview.kpis.daf_balance_as_of = "2026-12-01";
  ctx.state.overview.kpis.daf_cash_usd = 1500;
  ctx.state.overview.kpis.daf_holdings = [{ symbol: "SCBP1", description: "INDEX", market_value_usd: 10500 }];
  ctx.renderOverview();
  const kpiDafText = domById["kpi-grid"].allText();
  assert.match(kpiDafText, /\$5,000 DAF · \$1,000 Direct · \$250 Match/);
  assert.match(kpiDafText, /DAF Contributed \(FMV\)/);
  assert.match(kpiDafText, /DAF Balance/);
  assert.equal(domById["daf-holdings-section"].hidden, false);
  assert.equal(domById["monthly-flow-title"].textContent, "Monthly DAF Inflows vs. Grants");
  assert.equal(monthlyChartCalls.at(-1).hasDaf, true);
  assert.equal(domById["overview-cards-grid"].classList.contains("no-daf-holdings"), false);
  assert.deepEqual(
    domById["overview-cards-grid"].children,
    [domById["overview-cause-card"], domById["daf-holdings-section"], domById["overview-monthly-card"], domById["overview-radar-card"]],
  );

  // 4. GIVING-2: Thesis sync switch toggles cleanly
  ctx.state.overview.settings = {
    annual_giving_target_usd: 10000,
    target_pct_of_portfolio: 1.0,
    marginal_fed_state_rate_pct: 42.0,
    ltcg_rate_pct: 23.8,
    sync_suite_tax_rates: true,
    tax_rates_source: "suite",
    thesis_notes: "High impact",
  };
  ctx.state.overview.suite_finance_defaults = { marginal_tax_rate_pct: 42.0, ltcg_rate_pct: 23.8 };
  ctx.wireThesisEvents();
  ctx.renderThesisSettings();
  assert.equal(domById["set-sync-suite-rates"].checked, true);

  // Diverging manual rate unchecks sync switch live
  domById["set-marginal-rate"].value = "35";
  for (const fn of domById["set-marginal-rate"].listeners.input || []) fn();
  assert.equal(domById["set-sync-suite-rates"].checked, false);

  // Turning sync switch ON patches sync_suite_tax_rates: true
  domById["set-sync-suite-rates"].checked = true;
  for (const fn of domById["set-sync-suite-rates"].listeners.change || []) {
    await fn({ target: domById["set-sync-suite-rates"] });
  }
  const syncCall = apiCalls.find((c) => c.url === "/api/settings" && c.opts?.body?.sync_suite_tax_rates === true);
  assert.ok(syncCall);

  // 5. GIVING-1: Streamlined #org-modal opens to profile or scorecard and closes on save
  ctx.wireOrgModalEvents();
  await ctx.openOrgModal("org_1", { tab: "profile" });
  assert.equal(ctx.state.orgModalTab, "profile");
  assert.equal(domById["org-modal-pane-profile"].hidden, false);
  assert.equal(domById["org-modal-pane-scorecard"].hidden, true);
  assert.equal(domById["org-modal"].open, true);

  for (const fn of domById["org-profile-form"].listeners.submit || []) {
    await fn({ preventDefault() {} });
  }
  assert.ok(apiCalls.some((c) => c.url === "/api/orgs/org_1" && c.opts?.method === "PATCH"));
  assert.equal(domById["org-modal"].open, false);

  await ctx.openOrgModal("org_1", { tab: "scorecard" });
  assert.equal(ctx.state.orgModalTab, "scorecard");
  assert.equal(domById["org-modal-pane-scorecard"].hidden, false);
  assert.equal(domById["org-modal-save-audit-btn"].hidden, false);
  for (const fn of domById["org-audit-form"].listeners.submit || []) {
    await fn({ preventDefault() {} });
  }
  assert.ok(apiCalls.some((c) => c.url === "/api/orgs/org_1/audits" && c.opts?.method === "POST"));
  assert.equal(domById["org-modal"].open, false);

  // 6. GIVING-0 & GIVING-6: Advisor omits channel, forwards selected_org_id/active_subview, adapts QUICK_PROMPTS[3]
  ctx.initAdvisorShell();
  assert.ok(advisorCtrlOpts);
  ctx.state.activeTab = "orgs";
  ctx.state.selectedOrgId = "org_1";
  ctx.state.channel = "direct";
  const reqDossier = advisorCtrlOpts.getRequestBody({ message: "Audit this org", threadId: "thr_1", extraCtx: {} });
  assert.equal("channel" in reqDossier, false);
  assert.equal(reqDossier.client_context.selected_org_id, "org_1");
  assert.equal(reqDossier.client_context.active_tab, "orgs");

  ctx.state.activeTab = "ledger";
  ctx.state.ledgerSubview = "grants";
  ctx.state.selectedOrgId = "";
  const reqLedger = advisorCtrlOpts.getRequestBody({ message: "Summarize", threadId: "thr_1", extraCtx: {} });
  assert.equal(reqLedger.client_context.active_subview, "grants");
  assert.equal("selected_org_id" in reqLedger.client_context, false);

  // Empty-state quick prompts adapt when !has_daf_activity
  ctx.state.overview.has_daf_activity = false;
  ctx.state.overview.kpis.has_daf_activity = false;
  const directEmpty = advisorCtrlOpts.renderEmptyState();
  assert.match(directEmpty.allText(), /direct giving slate/i);
  assert.doesNotMatch(directEmpty.allText(), /idle DAF cash/i);

  ctx.state.overview.has_daf_activity = true;
  ctx.state.overview.kpis.has_daf_activity = true;
  const dafEmpty = advisorCtrlOpts.renderEmptyState();
  assert.match(dafEmpty.allText(), /idle DAF cash/i);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={
            **os.environ,
            "STATE_SRC": _strip_esm(STATIC_DIR / "js" / "state.js"),
            "ROUTING_SRC": _strip_esm(STATIC_DIR / "js" / "routing.js"),
            "OVERVIEW_SRC": _strip_esm(STATIC_DIR / "js" / "views" / "overview.js"),
            "THESIS_SRC": _strip_esm(STATIC_DIR / "js" / "views" / "thesis.js"),
            "ORG_MODAL_SRC": _strip_esm(STATIC_DIR / "js" / "modals" / "org_modal.js"),
            "ADVISOR_SRC": _strip_esm(STATIC_DIR / "js" / "advisor.js"),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Wave 1 frontend test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
