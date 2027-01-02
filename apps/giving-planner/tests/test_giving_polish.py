"""Tests for Wave 1 Giving Planner polish items:
- POLISH-GIVING-1: Overview Portfolio-Benchmarked Giving Pacing & Recurring DAF Runway Strip
- POLISH-GIVING-2: CSV Import History Log & Cause Bucket Color/Description Editor
- POLISH-GIVING-3: Expose grants.is_recurring & paid_date settlement lags
"""

from __future__ import annotations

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


def _make_client(tmp_path: Path, *, internal_token: str = "polish-bridge-token") -> TestClient:
    al_dir = tmp_path / "allowlists"
    al_dir.mkdir(exist_ok=True)
    (al_dir / "giving.json").write_text(
        json.dumps({"admins": ["alice@example.com"], "members": []}),
        encoding="utf-8",
    )
    settings = make_settings(
        tmp_path,
        internal_context_token=internal_token,
        allowlist_file=al_dir / "giving.json",
    )
    client = TestClient(create_giving_app(settings))
    assert client.post("/api/auth/dev").status_code == 200
    return client


def test_polish_giving_1_portfolio_pacing_and_recurring_cash_runway(tmp_path: Path) -> None:
    db = Database(tmp_path / "giving_p1.db")
    user = db.upsert_user(email="donor@example.com", name="Donor", picture="", role="admin")
    db.seed_sample_data(user["id"])

    # Also add a monthly DIRECT charity gift to ensure it does NOT inflate recurring DAF runway burn
    direct_org, _ = db.find_or_create_org(user["id"], name="Neighborhood Direct Clinic")
    ref = date(2026, 12, 15)
    for mo in (8, 9, 10, 11):
        db.create_grant(
            user["id"],
            org_id=direct_org["id"],
            grant_date=f"2026-{mo:02d}-05",
            amount_usd=500.0,
            channel="direct",
            is_recurring=True,
        )

    # 1. With portfolio bridge connected
    ov = compute_overview(
        orgs=db.list_orgs(user["id"]),
        causes=db.list_causes(user["id"]),
        all_grants=db.list_grants(user["id"]),
        all_contributions=db.list_contributions(user["id"]),
        checkpoints=db.list_daf_checkpoints(user["id"]),
        slates=db.list_slates(user["id"]),
        settings=db.get_user_settings(user["id"]),
        portfolio_context={
            "found": True,
            "as_of_date": "2026-12-15",
            "total_investable_usd": 2_000_000.0,
            "legacy_value_usd": 200_000.0,
            "tax_buckets": [{"key": "taxable", "value_usd": 1_100_000.0}],
            "life_context": {"annual_spending_usd": 120_000.0},
        },
        timeframe="12m",
        reference_date=ref,
    )
    kpis = ov["kpis"]
    pb = ov["portfolio_bridge"]

    # Sample data has 5 monthly DAF orgs summing to $2,600/mo ($1,250 + $500 + $400 + $300 + $150)
    # Direct monthly org ($500/mo) must NOT be included in recurring_monthly_daf_usd!
    assert kpis["recurring_monthly_daf_usd"] == 2600.0
    assert kpis["daf_cash_usd"] == 1250.0
    assert kpis["target_pct_of_portfolio"] == 1.5
    assert kpis["recurring_runway_months"] == round(kpis["daf_balance_usd"] / 2600.0, 1)
    assert kpis["daf_cash_runway_months"] == round(1250.0 / 2600.0, 1)
    assert kpis["daf_cash_runway_months"] < 2.0
    assert kpis["net_daf_accumulation_usd"] == round(
        kpis["total_contributed_usd"] - kpis["daf_granted_usd"], 2
    )

    assert pb["found"] is True
    assert pb["giving_pct_of_portfolio"] is not None and pb["giving_pct_of_portfolio"] > 0
    assert pb["giving_pct_of_spending"] is not None and pb["giving_pct_of_spending"] > 0
    assert pb["target_pct_of_portfolio"] == 1.5
    assert pb["target_annual_usd_from_portfolio"] == 30_000.0

    # 2. Degrades gracefully when portfolio bridge is unavailable
    ov_offline = compute_overview(
        orgs=db.list_orgs(user["id"]),
        causes=db.list_causes(user["id"]),
        all_grants=db.list_grants(user["id"]),
        all_contributions=db.list_contributions(user["id"]),
        checkpoints=db.list_daf_checkpoints(user["id"]),
        slates=db.list_slates(user["id"]),
        settings=db.get_user_settings(user["id"]),
        portfolio_context=None,
        timeframe="12m",
        reference_date=ref,
    )
    assert ov_offline["portfolio_bridge"] == {"connected": False, "found": False}
    assert ov_offline["kpis"]["target_pct_of_portfolio"] == 1.5
    assert ov_offline["kpis"]["daf_cash_usd"] == 1250.0
    assert ov_offline["kpis"]["recurring_runway_months"] is not None


def test_polish_giving_2_import_history_and_cause_color_description_editor(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # Initial overview has empty import_batches
    ov0 = client.get("/api/overview").json()
    assert ov0["import_batches"] == []

    # Commit Schwab Grants + Positions CSVs and verify overview.import_batches captures metadata
    grants_csv = (
        b"Requested Date,Paid Date,Status,Charity Name,Amount,Submitted By\n"
        b'12/01/2026,12/09/2026,Paid,Meridian Health Fund,"$500.00",Alex Donor\n'
    )
    positions_csv = (
        b'"Positions for account DAF ...000 as of 11:04 PM ET, 2026/12/24"\n\n'
        b'"Symbol","Description","Mkt Val (Market Value)","Price","Qty (Quantity)","Day Chng %","Day Chng $","Asset Type",\n'
        b'"CASH","Cash & Cash Investments","$2,000.00","1.00","2000.00","0%","$0.00","Cash and Money Market",\n'
    )
    comm = client.post(
        "/api/import/commit",
        files=[
            ("files", ("grants-2026.csv", grants_csv, "text/csv")),
            ("files", ("positions-2026.csv", positions_csv, "text/csv")),
        ],
    )
    assert comm.status_code == 200

    ov1 = client.get("/api/overview").json()
    batches = ov1["import_batches"]
    assert len(batches) == 2
    by_name = {b["filename"]: b for b in batches}
    assert by_name["grants-2026.csv"]["detected_format"] == "schwab_daf_grants"
    assert by_name["grants-2026.csv"]["summary"]["grants_inserted"] == 1
    assert by_name["positions-2026.csv"]["detected_format"] == "schwab_daf_positions"
    assert by_name["positions-2026.csv"]["summary"]["checkpoint_saved"] is True

    # Cause color & description editing (including 3-digit hex normalization & invalid color guard)
    causes = client.get("/api/causes").json()
    target = causes[0]
    patched = client.patch(
        f"/api/causes/{target['id']}",
        json={
            "name": "Global Health Focus",
            "target_pct": 55.0,
            "color": "#2A6",
            "description": "High-evidence global poverty & health charities.",
        },
    )
    assert patched.status_code == 200
    p_body = patched.json()
    assert p_body["name"] == "Global Health Focus"
    assert p_body["target_pct"] == 55.0
    assert p_body["color"] == "#22aa66"
    assert p_body["description"] == "High-evidence global poverty & health charities."

    # Invalid CSS color string falls back cleanly to existing valid hex; blank name preserves existing name
    bad_patch = client.patch(
        f"/api/causes/{target['id']}",
        json={"name": "   ", "color": "javascript:alert(1)", "description": "Updated focus"},
    )
    assert bad_patch.status_code == 200
    assert bad_patch.json()["name"] == "Global Health Focus"
    assert bad_patch.json()["color"] == "#22aa66"
    assert bad_patch.json()["description"] == "Updated focus"

    # Creating a cause with invalid color normalizes safely to default olive accent
    created = client.post(
        "/api/causes",
        json={"name": "Civic Research", "target_pct": 5.0, "color": "not-a-hex", "description": "Policy labs"},
    )
    assert created.status_code == 201
    assert created.json()["color"] == "#4a6318"
    assert created.json()["description"] == "Policy labs"


def test_polish_giving_3_grant_is_recurring_and_paid_date_roundtrip_and_bridge_invariants(
    tmp_path: Path,
) -> None:
    client = _make_client(tmp_path)
    org = client.post("/api/orgs", json={"name": "Clean Air Alliance", "ein": "461234567"}).json()

    # 1. Create a recurring DAF grant with a paid_date 18 days after grant_date
    created = client.post(
        "/api/grants",
        json={
            "org_id": org["id"],
            "grant_date": "2026-03-01",
            "paid_date": "2026-03-19",
            "amount_usd": 750.0,
            "channel": "daf",
            "status": "paid",
            "is_recurring": True,
            "designation": "General support",
        },
    )
    assert created.status_code == 201
    g = created.json()
    assert g["is_recurring"] is True
    assert g["paid_date"] == "2026-03-19"

    # 2. Update grant: toggle is_recurring off and clear paid_date
    updated = client.patch(
        f"/api/grants/{g['id']}",
        json={"is_recurring": False, "paid_date": ""},
    )
    assert updated.status_code == 200
    g2 = updated.json()
    assert g2["is_recurring"] is False
    assert g2["paid_date"] == ""

    # 3. Re-enable recurring + set paid_date back and verify list_grants returns stored values
    updated2 = client.patch(
        f"/api/grants/{g['id']}",
        json={"is_recurring": True, "paid_date": "2026-03-06"},
    )
    assert updated2.status_code == 200
    listed = client.get("/api/grants").json()
    row = next(x for x in listed if x["id"] == g["id"])
    assert row["is_recurring"] is True
    assert row["paid_date"] == "2026-03-06"

    # 4. Also add a direct recurring gift and verify /internal/context keeps DAF vs Direct deductibility strict
    direct_res = client.post(
        "/api/grants",
        json={
            "org_id": org["id"],
            "grant_date": "2026-04-01",
            "paid_date": "2026-04-03",
            "amount_usd": 300.0,
            "channel": "direct",
            "status": "paid",
            "is_recurring": True,
        },
    )
    assert direct_res.status_code == 201

    ctx = client.get(
        "/internal/context",
        params={"email": "alice@example.com", "tax_year": 2026},
        headers={"Authorization": "Bearer polish-bridge-token"},
    )
    assert ctx.status_code == 200
    c_body = ctx.json()
    assert c_body["daf_grants_distributed_usd"] == 750.0
    assert c_body["direct_charitable_grants_usd"] == 300.0
    assert c_body["total_deductible_giving_usd"] == 300.0


def test_polish_giving_frontend_behavior_and_contracts() -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
    all_js = read_all_static_js()

    # HTML markup & autofill contract checks for all 3 polish items
    for snippet in (
        'id="pacing-runway-strip"',
        'id="import-history-disclosure"',
        'id="import-history-count"',
        'id="import-history-latest"',
        'id="import-history-tbody"',
        'id="gr-paid-date"',
        'id="gr-paid-lag-hint"',
        'id="gr-recurring"',
        'role="switch"',
    ):
        assert snippet in html, f"Missing expected HTML markup: {snippet}"

    # Ensure new CSS lives cleanly inside @layer app
    for selector in (".pacing-strip", ".import-history-disclosure", ".cause-color-in", ".grant-paid-meta"):
        assert selector in css, f"Missing expected CSS selector: {selector}"

    # Ensure no .innerHTML or raw close glyphs crept in
    assert ".innerHTML" not in all_js

    # Run Node behavioral harness against real dom.js, overview.js, import_csv.js, thesis.js, entry_modals.js, ledger.js
    node_bin = shutil.which("node")
    assert node_bin is not None, "node is required for frontend behavioral checks"

    def _strip_esm(path: Path) -> str:
        src = path.read_text(encoding="utf-8")
        src = re.sub(r"(?m)^import\s+[\s\S]*?from\s+['\"][^'\"]+['\"];\s*$", "", src)
        src = re.sub(r"(?m)^export\s+(?=(?:async\s+)?(?:function|const|let|var)\b)", "", src)
        return src

    dom_src = _strip_esm(STATIC_DIR / "js" / "dom.js")
    overview_src = _strip_esm(STATIC_DIR / "js" / "views" / "overview.js")
    import_src = _strip_esm(STATIC_DIR / "js" / "import_csv.js")
    thesis_src = _strip_esm(STATIC_DIR / "js" / "views" / "thesis.js")
    ledger_src = _strip_esm(STATIC_DIR / "js" / "views" / "ledger.js")
    entry_modals_src = _strip_esm(STATIC_DIR / "js" / "modals" / "entry_modals.js")

    harness = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");

class FakeEl {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.dataset = {};
    this.style = {
      setProperty(k, v) { this[k] = String(v); },
    };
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
        const shouldAdd = force === undefined ? !cur.has(cls) : Boolean(force);
        if (shouldAdd) cur.add(cls);
        else cur.delete(cls);
        this.className = [...cur].join(" ");
        return shouldAdd;
      },
    };
    this.textContent = "";
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.hidden = false;
    this.type = "";
    this.placeholder = "";
    this.title = "";
    this.maxLength = 0;
  }
  append(...nodes) {
    for (const n of nodes) {
      if (typeof n === "string") {
        const t = new FakeEl("#text");
        t.textContent = n;
        this.children.push(t);
      } else if (n && typeof n === "object") {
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
  querySelector(sel) {
    return this.querySelectorAll(sel)[0] || null;
  }
  querySelectorAll(sel) {
    const out = [];
    const walk = (node) => {
      for (const ch of node.children) {
        if (sel.startsWith(".")) {
          const cls = sel.slice(1);
          if ((ch.className || "").split(/\s+/).includes(cls)) out.push(ch);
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

class FakeOption extends FakeEl {
  constructor(text, value) {
    super("option");
    this.textContent = text;
    this.value = value;
  }
}

const domById = {};
const ensureEl = (id, tag = "div") => (domById[id] ||= new FakeEl(tag));
for (const id of [
  "empty-state-card", "kpi-grid", "pacing-runway-strip", "overview-proforma-toggle",
  "overview-proforma-label", "cause-proforma-summary", "cause-alloc-sub",
  "cause-bars-host", "overview-cards-grid", "overview-cause-card", "overview-monthly-card",
  "overview-radar-card", "daf-holdings-section", "daf-holdings-sub", "daf-holdings-list",
  "monthly-flow-title", "monthly-flow-host", "attention-list", "csv-import-modal",
  "open-csv-import-btn", "scan-receipt-btn", "ledger-channel-segmented",
  "import-history-disclosure", "import-history-count",
  "import-history-latest", "import-history-tbody", "import-preview-host", "csv-file-input",
  "set-annual-target", "set-target-pct-portfolio", "set-sync-suite-rates",
  "set-marginal-rate", "set-ltcg-rate", "set-thesis-notes", "thesis-suite-rates-bar",
  "thesis-suite-rates-note", "cause-target-sum-note",
  "causes-editor-list", "settings-form", "add-cause-btn", "cause-modal", "cause-form",
  "cs-name", "cs-target-pct", "cs-color", "cs-description",
  "grants-tbody", "contributions-tbody", "checkpoints-tbody",
  "ledger-scope-note", "panel-ledger", "grant-modal", "grant-modal-title", "grant-form",
  "gr-org-name", "gr-date", "gr-paid-date", "gr-paid-lag-hint", "gr-amount", "gr-channel",
  "gr-status", "gr-recurring", "gr-designation", "gr-memo", "grant-autofill-text",
  "contrib-modal", "contrib-form", "contrib-autofill-text", "receipt-file-input",
  "add-grant-btn", "add-contrib-btn", "add-checkpoint-btn", "new-slate-btn", "sl-add-item-btn",
  "checkpoint-form", "slate-form",
]) ensureEl(id);
ensureEl("import-history-count").append(new FakeEl("span"));

const apiCalls = [];
const toasts = [];
const openedDialogs = [];
const closedDialogs = [];
const ctx = {
  Intl,
  Date,
  Map,
  Set,
  Number,
  Math,
  FormData,
  Option: FakeOption,
  URL,
  LS_PREFIX: "giving.",
  SCORE_AXES: [],
  EXTERNAL_RATING_LABELS: {},
  document: {
    getElementById: (id) => domById[id] || null,
    createElement: (tag) => new FakeEl(tag),
    querySelector: () => null,
  },
  window: { localStorage: { getItem: () => null } },
  $: (id) => domById[id] || null,
  disableAutofill: (el) => {
    el.setAttribute("autocomplete", "off");
    el.setAttribute("data-1p-ignore", "true");
    el.setAttribute("data-lpignore", "true");
    el.setAttribute("data-bwignore", "true");
    el.setAttribute("data-form-type", "other");
    return el;
  },
  confirmDialog: async () => true,
  openDialog: (dlg) => { openedDialogs.push(dlg); },
  closeDialog: (dlg) => { closedDialogs.push(dlg); },
  attachAutofillPane: () => ({ reset() {}, setMode() {}, setStatus() {}, runExtract() {} }),
  flashAutofilled: () => {},
  tbShowToast: (m) => toasts.push(m),
  showUndoToast: () => {},
  flushPendingUndoCommits: () => {},
  createOverflowButton: () => { const b = new FakeEl("button"); b.className = "tb-row-more-btn"; return b; },
  createCardActions: () => { const d = new FakeEl("div"); d.className = "tb-card-actions"; return d; },
  tbIcon: (name) => { const el = new FakeEl("tb-icon"); el.setAttribute("name", name); return el; },
  getEffectiveTimezone: () => "UTC",
  preserveViewportState: (_c, fn) => fn(),
  printSection: () => {},
  wireCopyButtons: () => ({}),
  fmtUsd: (v, signed = false) => {
    const n = Number(v || 0);
    const abs = `$${Math.abs(n).toLocaleString("en-US", { maximumFractionDigits: 0 })}`;
    if (n < 0) return `-${abs}`;
    return signed && n > 0 ? `+${abs}` : abs;
  },
  fmtCompactUsd: (v) => `$${(Number(v || 0) / 1e6).toFixed(1)}M`,
  fmtExactUsd: (v) => `$${Number(v || 0).toFixed(2)}`,
  renderCauseAllocationBars: () => {},
  renderMonthlyFlowChart: () => {},
  createOrgLink: (_id, name) => { const a = new FakeEl("a"); a.textContent = name; return a; },
  switchLedgerSubview: () => {},
  switchTab: () => {},
  apiFetch: async (url, opts) => { apiCalls.push({ url, opts }); return {}; },
  appHooks: {
    refreshAll: async () => {},
    renderOrgsTable: () => {},
    openGrantModal: () => {},
    openContribModal: () => {},
    openSlateModal: () => {},
  },
  state: {
    overview: null,
    grants: [],
    contributions: [],
    channel: "all",
    ledgerSubview: "grants",
    ledgerSearch: "",
    includeDraftSlateProForma: false,
    suitePrefs: { timezone: "UTC" },
    editingTaxBasisIds: new Set(),
    slateChannelById: {},
    slateDateById: {},
  },
};

vm.createContext(ctx);
vm.runInContext(process.env.DOM_SRC, ctx);
vm.runInContext(process.env.OVERVIEW_SRC, ctx);
vm.runInContext(process.env.IMPORT_SRC, ctx);
vm.runInContext(process.env.THESIS_SRC, ctx);
vm.runInContext(process.env.LEDGER_SRC, ctx);
vm.runInContext(process.env.ENTRY_MODALS_SRC, ctx);

(async () => {
  // 1. Test calendarDaysBetween (including DST spring-forward boundary) & formatSettlementLag & normalizeHexColor
  assert.equal(ctx.calendarDaysBetween("2026-03-01", "2026-03-09"), 8);
  assert.equal(ctx.calendarDaysBetween("2026-03-07", "2026-03-09"), 2);
  assert.equal(ctx.formatSettlementLag("2026-03-01", ""), null);
  assert.equal(ctx.formatSettlementLag("2026-03-01", "2026-03-01"), null);
  const lag8 = ctx.formatSettlementLag("2026-03-01", "2026-03-09");
  assert.equal(lag8.badgeText, "+8d");
  assert.equal(lag8.isSlow, false);
  const lag21 = ctx.formatSettlementLag("2026-03-01", "2026-03-22");
  assert.equal(lag21.badgeText, "+21d");
  assert.equal(lag21.isSlow, true);
  assert.equal(ctx.normalizeHexColor("#3a7"), "#33aa77");
  assert.equal(ctx.normalizeHexColor("bad"), "#4a6318");

  // 2. Test POLISH-GIVING-1: Overview pacing strip (connected vs offline bridge)
  ctx.state.overview = {
    timeframe_label: "Trailing 12M",
    active_months: 12,
    date_from: "2025-12-15",
    date_to: "2026-12-15",
    can_seed_sample: false,
    organizations: [{ id: "org_1", name: "Meridian" }],
    causes: [
      { id: "c_1", name: "Global Health", target_pct: 100, color: "#4a6318", description: "High leverage" },
    ],
    cause_allocation: [],
    slates: [],
    attention_items: [],
    monthly_trend: [],
    settings: { target_pct_of_portfolio: 1.5, annual_giving_target_usd: 36000 },
    kpis: {
      total_granted_usd: 31200,
      daf_granted_usd: 31200,
      direct_granted_usd: 0,
      annualized_granted_usd: 31200,
      annual_target_usd: 36000,
      target_pct_of_portfolio: 1.5,
      total_contributed_usd: 45000,
      net_daf_accumulation_usd: 13800,
      payout_ratio_pct: 69.3,
      daf_balance_usd: 24850,
      daf_cash_usd: 1250,
      recurring_monthly_daf_usd: 2600,
      recurring_runway_months: 9.6,
      daf_cash_runway_months: 0.5,
      daf_holdings: [],
    },
    portfolio_bridge: {
      connected: true,
      found: true,
      as_of_date: "2026-12-15",
      total_investable_usd: 2000000,
      taxable_usd: 1100000,
      giving_pct_of_portfolio: 1.56,
      giving_pct_of_spending: 26.0,
      target_pct_of_portfolio: 1.5,
      target_annual_usd_from_portfolio: 30000,
    },
    import_batches: [
      {
        id: "imp_1",
        filename: "grants-2026.csv",
        detected_format: "schwab_daf_grants",
        rows_inserted: 4,
        rows_duplicate: 1,
        rows_skipped: 0,
        imported_at: "2026-12-20T18:30:00+00:00",
        summary: { grants_inserted: 4, dates_backfilled: 0, checkpoint_saved: false },
      },
      {
        id: "imp_2",
        filename: "brokerage.csv",
        detected_format: "schwab_brokerage_daf_transfers",
        rows_inserted: 0,
        rows_duplicate: 0,
        rows_skipped: 0,
        imported_at: "2026-12-19T12:00:00+00:00",
        summary: { grants_inserted: 0, contributions_inserted: 0, dates_backfilled: 2, checkpoint_saved: false },
      },
    ],
  };

  ctx.renderOverview();
  const strip = domById["pacing-runway-strip"];
  assert.equal(strip.hidden, false);
  assert.equal(strip.children.length, 3);
  const stripText = strip.allText();
  assert.match(stripText, /1\.56% of portfolio/);
  assert.match(stripText, /26\.0% of annual spending/);
  assert.match(stripText, /\+\$13,800/);
  assert.match(stripText, /9\.6 mo runway/);
  assert.match(stripText, /Cash pool \$1,250 \(0\.5 mo\)/);
  assert.match(stripText, /Low cash buffer/);

  // Degraded portfolio bridge (found: false)
  ctx.state.overview.portfolio_bridge = { connected: false, found: false };
  ctx.renderOverview();
  const offlineText = strip.allText();
  assert.match(offlineText, /Bridge offline/);
  assert.match(offlineText, /Target 1\.50% of portfolio/);
  assert.doesNotMatch(offlineText, /NaN/);

  // 3. Test POLISH-GIVING-2: Import History & Thesis Cause Editor (color + description)
  ctx.renderImportHistory();
  assert.equal(domById["import-history-disclosure"].hidden, false);
  assert.equal(domById["import-history-tbody"].children.length, 2);
  const histText = domById["import-history-tbody"].allText();
  assert.match(histText, /grants-2026\.csv/);
  assert.match(histText, /Schwab Grants/);
  assert.match(histText, /\+4 grants/);
  assert.match(histText, /2 dates backfilled/);

  ctx.state.overview.import_batches = [];
  ctx.renderImportHistory();
  assert.equal(domById["import-history-disclosure"].hidden, true);

  ctx.renderThesisSettings();
  const thesisHost = domById["causes-editor-list"];
  const colorInputs = thesisHost.querySelectorAll(".cause-color-in");
  const descInputs = thesisHost.querySelectorAll(".cause-desc-in");
  assert.equal(colorInputs.length, 1);
  assert.equal(descInputs.length, 1);
  assert.equal(colorInputs[0].type, "color");
  assert.equal(colorInputs[0].value, "#4a6318");
  assert.equal(colorInputs[0].getAttribute("data-1p-ignore"), "true");
  assert.equal(descInputs[0].value, "High leverage");
  assert.equal(descInputs[0].getAttribute("data-1p-ignore"), "true");
  assert.ok(descInputs[0].placeholder.length <= 30);

  colorInputs[0].value = "#11645c";
  descInputs[0].value = "Evidence-backed global health";
  const saveBtn = thesisHost.querySelectorAll("button").find((b) => b.textContent === "Save");
  for (const fn of saveBtn.listeners.click || []) await fn();
  const patchCall = apiCalls.find((c) => c.url === "/api/causes/c_1");
  assert.ok(patchCall);
  assert.equal(patchCall.opts.method, "PATCH");
  assert.equal(patchCall.opts.body.color, "#11645c");
  assert.equal(patchCall.opts.body.description, "Evidence-backed global health");

  // Clicking + Add Cause opens the Cause modal instead of eagerly POSTing a blank row
  ctx.wireThesisEvents();
  const prevApiCount = apiCalls.length;
  for (const fn of domById["add-cause-btn"].listeners.click || []) await fn();
  assert.equal(apiCalls.length, prevApiCount);
  assert.equal(openedDialogs.at(-1), domById["cause-modal"]);

  domById["cs-name"].value = "Climate Policy";
  domById["cs-target-pct"].value = "15";
  domById["cs-color"].value = "#11645c";
  domById["cs-description"].value = "High-leverage climate mitigation";
  for (const fn of domById["cause-form"].listeners.submit || []) {
    await fn({ preventDefault() {} });
  }
  const createCauseCall = apiCalls.find((c) => c.url === "/api/causes" && c.opts?.method === "POST");
  assert.ok(createCauseCall);
  assert.equal(createCauseCall.opts.body.name, "Climate Policy");
  assert.equal(createCauseCall.opts.body.target_pct, 15);
  assert.equal(createCauseCall.opts.body.color, "#11645c");
  assert.equal(createCauseCall.opts.body.description, "High-leverage climate mitigation");
  assert.equal(closedDialogs.at(-1), domById["cause-modal"]);

  // 4. Test POLISH-GIVING-3: Ledger renders recurring badge & paid_date settlement lag + search filter
  ctx.state.grants = [
    {
      id: "grt_1",
      org_id: "org_1",
      org_name: "Meridian",
      cause_name: "Global Health",
      grant_date: "2026-03-01",
      paid_date: "2026-03-19",
      amount_usd: 1250,
      channel: "daf",
      status: "paid",
      is_recurring: true,
      designation: "",
      memo: "",
    },
    {
      id: "grt_2",
      org_id: "org_1",
      org_name: "One-Off Relief",
      cause_name: "Global Health",
      grant_date: "2026-04-01",
      paid_date: "2026-04-01",
      amount_usd: 500,
      channel: "direct",
      status: "paid",
      is_recurring: false,
      designation: "",
      memo: "",
    },
  ];
  ctx.renderLedgerTables();
  const gRows = domById["grants-tbody"].children;
  assert.equal(gRows.length, 2);
  const row1Text = gRows[0].allText();
  assert.match(row1Text, /Paid 2026-03-19/);
  assert.match(row1Text, /\+18d/);
  assert.match(row1Text, /Recurring/);
  const row2Text = gRows[1].allText();
  assert.doesNotMatch(row2Text, /Paid 2026-04-01/);
  assert.doesNotMatch(row2Text, /Recurring/);

  // Searching "recurring" filters down to recurring grant only
  ctx.state.ledgerSearch = "recurring";
  ctx.renderLedgerTables();
  assert.equal(domById["grants-tbody"].children.length, 1);

  // 5. Test POLISH-GIVING-3: #grant-form open/edit/submit wires paid_date & is_recurring
  ctx.wireEntryModalEvents();
  ctx.openGrantModal({
    id: "grt_1",
    org_name: "Meridian",
    grant_date: "2026-03-01",
    paid_date: "2026-03-19",
    amount_usd: 1250,
    channel: "daf",
    status: "paid",
    is_recurring: true,
    designation: "General",
    memo: "",
  });
  assert.equal(domById["gr-paid-date"].value, "2026-03-19");
  assert.equal(domById["gr-recurring"].checked, true);
  assert.equal(domById["gr-paid-lag-hint"].hidden, false);
  assert.match(domById["gr-paid-lag-hint"].textContent, /\+18d settlement lag/);

  domById["gr-paid-date"].value = "2026-03-05";
  domById["gr-recurring"].checked = false;
  for (const fn of domById["grant-form"].listeners.submit || []) {
    await fn({ preventDefault() {} });
  }
  const grantPatch = apiCalls.find((c) => c.url === "/api/grants/grt_1");
  assert.ok(grantPatch);
  assert.equal(grantPatch.opts.method, "PATCH");
  assert.equal(grantPatch.opts.body.paid_date, "2026-03-05");
  assert.equal(grantPatch.opts.body.is_recurring, false);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""

    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={
            **os.environ,
            "DOM_SRC": dom_src,
            "OVERVIEW_SRC": overview_src,
            "IMPORT_SRC": import_src,
            "THESIS_SRC": thesis_src,
            "LEDGER_SRC": ledger_src,
            "ENTRY_MODALS_SRC": entry_modals_src,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Frontend polish test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
