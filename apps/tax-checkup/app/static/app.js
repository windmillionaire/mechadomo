import {
  attachAutofillPane,
  closeDialog,
  confirmDialog,
  disableAutofill,
  fetchBootstrap,
  flushPendingUndoCommits,
  initAdvisorDrawer,
  initChatAutoScroll,
  initChatComposer,
  initGoogleSignIn,
  initPaneResizer,
  initShortcutsDialog,
  openDialog,
  purgeOnSignOut,
  renderLiveActivity,
  renderMarkdown,
  renderProposalBatchBar,
  renderProposalCard,
  renderTurnFooter,
  sanitizeStreamingProposals,
  showToast,
  showUndoToast,
  syncPendingProposalPlaceholder,
  tbIcon,
} from "toolbox-ui";
import {
  fmtUsd,
  renderBracketStackChart,
  renderBunchingChart,
  renderTaxBreakdownDonut,
} from "./charts.js";

const $ = (id) => document.getElementById(id);

const INCOME_LABELS = {
  w2: "W-2 Wages",
  div_qualified: "Qualified Div",
  div_ordinary: "Ordinary Div",
  interest_treasury: "U.S. Treasury (CA/NY Exempt)",
  interest_bank: "Bank Interest",
  ltcg: "Long-Term Cap Gain",
  stcg: "Short-Term Cap Gain",
  ira_dist: "IRA / Roth Conv",
  other: "Other Income",
};

const DEDUCTION_LABELS = {
  charity_stock: "Charity (Stock / DAF)",
  charity_cash: "Charity (Cash)",
  property_tax: "Property Tax",
  mortgage_interest: "Mortgage Interest",
  state_income_tax: "State Income Tax (SALT)",
  hsa: "HSA (Above-the-Line)",
  other_above_line: "Other Above-the-Line",
  other_itemized: "Other Itemized",
};

const SOURCE_LABELS = {
  auto: "Auto",
  ca: "California",
  ny: "NY / NYC",
  split: "Day-Split",
  trailing_ca: "Trailing CA (Credit)",
};

const PAYMENT_JUR_LABELS = {
  federal: "Federal (IRS)",
  ca: "California (FTB)",
  ny: "New York State",
  nyc: "NYC Local",
};

const PAYMENT_TYPE_LABELS = {
  estimated_q1: "Estimated Q1",
  estimated_q2: "Estimated Q2",
  estimated_q3: "Estimated Q3",
  estimated_q4: "Estimated Q4",
  extension: "Extension",
  balance_due: "Balance Due",
  refund: "Refund (Settlement)",
};

const VALID_TABS = ["overview", "documents", "deductions", "move", "whatif"];

const state = {
  config: null,
  user: null,
  suite: null,
  bootstrap: null,
  taxYear: 2026,
  activeTab: "overview",
  data: null,
  lastExtraction: null,
  editingEntityId: null,
  editingPaymentId: null,
  editingChecklistId: null,
  pendingChatAttachments: [],
  threads: [],
  activeThreadId: "",
  streaming: false,
  _threadsInFlight: null,
};

let googleSignInCtrl = null;
let advisorDrawer = null;
let shortcutsCtrl = null;
const autofillControllers = {};

// ── Helpers & API ────────────────────────────────────────────────────────────

function setCountBadge(el, count) {
  if (!el) return;
  const n = Number(count || 0);
  const inner = el.querySelector("span") || el;
  inner.textContent = String(n);
  el.hidden = n <= 0;
}

async function api(path, opts = {}) {
  const init = {
    credentials: "same-origin",
    headers: { ...(opts.headers || {}) },
    ...opts,
  };
  if (init.body && !(init.body instanceof FormData) && typeof init.body !== "string") {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(init.body);
  }
  const resp = await fetch(path, init);
  if (resp.status === 401) {
    showAuthGate();
    throw new Error("Session expired.");
  }
  const isJson = (resp.headers.get("content-type") || "").includes("application/json");
  const data = isJson ? await resp.json() : await resp.text();
  if (!resp.ok) {
    const detail = (data && data.detail) || `HTTP ${resp.status}`;
    throw new Error(detail);
  }
  return data;
}

function scheduleUndoableDelete(label, deleteUrl, restoreFn) {
  showUndoToast(`Removed "${label}"`, {
    tone: "accent",
    durationMs: 5000,
    undoLabel: "Undo",
    onUndo: () => restoreFn(),
    onCommit: ({ keepalive = false } = {}) => {
      const req = fetch(deleteUrl, {
        method: "DELETE",
        credentials: "same-origin",
        keepalive: true,
      });
      if (!keepalive) {
        req.then(() => loadOverview().catch(() => {})).catch(() => {});
      }
    },
  });
}

// ── Auth & Suite Switcher ────────────────────────────────────────────────────

function showAuthGate(errText = "") {
  $("suite-menu")?.close?.();
  state.user = null;
  state.suite = null;
  state.bootstrap = null;
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  const errEl = $("auth-error");
  if (errText) {
    errEl.textContent = errText;
    errEl.hidden = false;
  } else {
    errEl.hidden = true;
  }
  setupGoogleSignIn();
}

function setupGoogleSignIn() {
  const cfg = state.config || {};
  $("dev-login-wrap").hidden = !cfg.dev_bypass_enabled;
  if (googleSignInCtrl) {
    googleSignInCtrl.destroy();
    googleSignInCtrl = null;
  }
  if (!cfg.google_oauth_client_id) return;

  const tryMount = () => {
    googleSignInCtrl = initGoogleSignIn({
      slot: $("google-signin-slot"),
      clientId: cfg.google_oauth_client_id,
      onCredential: async (credential) => {
        try {
          await api("/api/auth/google", { method: "POST", body: { credential } });
          const bootData = await fetchBootstrap();
          if (bootData.authenticated) {
            applyBootstrap(bootData);
            await enterApp();
          } else {
            showAuthGate("Could not establish session.");
          }
        } catch (err) {
          showAuthGate(err.message);
        }
      },
    });
  };

  if (window.google?.accounts?.id) {
    tryMount();
  } else {
    const poll = window.setInterval(() => {
      if (window.google?.accounts?.id) {
        window.clearInterval(poll);
        if (!$("auth-view").hidden) tryMount();
      }
    }, 150);
    window.setTimeout(() => window.clearInterval(poll), 6000);
  }
}

function applyBootstrap(bootData) {
  state.bootstrap = bootData;
  state.user = bootData.user;
  state.suite = bootData.suite;
  if (bootData.raw?.config) {
    state.config = bootData.raw.config;
  }
  $("suite-menu")?.setSuite?.(bootData.raw || { suite: state.suite, user: state.user }, state.user);
}

// ── Tabs & URL Hash Persistence ──────────────────────────────────────────────

function syncHash() {
  const params = new URLSearchParams();
  params.set("tab", state.activeTab);
  params.set("year", String(state.taxYear));
  const next = `#${params.toString()}`;
  if (location.hash !== next) history.replaceState(null, "", next);
}

function readHash({ resetDefaults = false } = {}) {
  const raw = location.hash.replace(/^#/, "");
  const params = new URLSearchParams(raw);
  const tab = params.get("tab");
  const yr = Number(params.get("year"));
  if (tab && VALID_TABS.includes(tab)) {
    state.activeTab = tab;
  } else if (resetDefaults) {
    state.activeTab = "overview";
  }
  if (yr >= 2024 && yr <= 2030) {
    state.taxYear = yr;
  }
}

function setActiveTab(tab, { updateHash = true } = {}) {
  if (!VALID_TABS.includes(tab)) tab = "overview";
  state.activeTab = tab;
  for (const t of VALID_TABS) {
    const btn = $(`tab-btn-${t}`);
    const panel = $(`panel-${t}`);
    const active = t === tab;
    if (btn) {
      btn.setAttribute("aria-selected", active ? "true" : "false");
      if (active && window.matchMedia("(max-width: 960px)").matches) {
        btn.scrollIntoView({ inline: "center", block: "nearest" });
      }
    }
    if (panel) panel.hidden = !active;
  }
  if (updateHash) syncHash();
}

// ── Data Loading, Skeletons & Rendering ──────────────────────────────────────

function renderKpiSkeleton() {
  const grid = $("kpi-grid");
  if (!grid || state.data) return;
  grid.replaceChildren();
  for (let i = 0; i < 4; i += 1) {
    const card = document.createElement("div");
    card.className = "kpi-card tb-skeleton";
    card.setAttribute("aria-busy", "true");
    const h = document.createElement("h4");
    h.textContent = "Loading Metric";
    const p1 = document.createElement("p");
    p1.textContent = "$000,000";
    const p2 = document.createElement("p");
    p2.textContent = "Calculating Federal + CA + NY/NYC estimate";
    card.append(h, p1, p2);
    grid.append(card);
  }
}

async function loadOverview() {
  if (!state.data) renderKpiSkeleton();
  const data = await api(`/api/overview?tax_year=${state.taxYear}`);
  state.data = data;
  renderAll();
}

function renderAll() {
  const d = state.data;
  if (!d) return;
  const comp = d.computation;
  const summ = comp.summary;
  const fed = comp.federal;
  const ca = comp.california;
  const ny = comp.new_york;
  const pied = ny.pied_a_terre;
  const ded = comp.deductions;

  const yrSel = $("tax-year-select");
  yrSel.replaceChildren();
  for (const yr of d.available_years || [2027, 2026, 2025]) {
    const opt = document.createElement("option");
    opt.value = String(yr);
    opt.textContent = yr === 2027 ? "2027 (CA → NYC)" : String(yr);
    if (yr === state.taxYear) opt.selected = true;
    yrSel.append(opt);
  }

  $("overview-year-heading").textContent = `${state.taxYear} Tax Overview`;
  $("overview-status-sub").textContent = `Est. Total Tax ${fmtUsd(summ.grand_total_tax_incl_pied_usd)} (${summ.combined_effective_rate_pct.toFixed(1)}% effective)`;
  $("sample-banner").hidden = !d.is_sample_data;
  $("empty-state-card").hidden = d.has_any_income;
  $("projected-pill").hidden = !comp.rules_projected;
  $("download-ics-btn").href = `/api/reminders.ics?tax_year=${state.taxYear}`;
  $("checklist-ics-btn").href = `/api/reminders.ics?tax_year=${state.taxYear}`;
  $("export-json-btn").href = `/api/export?format=json&tax_year=${state.taxYear}`;

  const pendingDocs = (d.documents || []).filter((doc) => doc.status === "expected").length;
  setCountBadge($("docs-pending-badge"), pendingDocs);

  const moveAlertCount = (comp.alerts || []).filter((a) => a.severity === "warn" || a.severity === "danger").length;
  setCountBadge($("move-alerts-badge"), moveAlertCount);

  // 1. KPI Grid
  const kpiGrid = $("kpi-grid");
  kpiGrid.replaceChildren();
  const bal = summ.total_balance_due_usd;
  const balText = bal > 0 ? `Owe ${fmtUsd(bal)}` : `Refund ${fmtUsd(Math.abs(bal))}`;
  const kpis = [
    {
      label: "Federal AGI",
      value: fmtUsd(comp.income.fed_agi_usd),
      sub: `Taxable ${fmtUsd(fed.taxable_income_usd)} · Treasury saved ${fmtUsd(comp.income.treasury_state_tax_saved_usd)} state tax`,
    },
    {
      label: "Est. Income Tax (Fed + State)",
      value: fmtUsd(summ.total_income_tax_usd),
      sub: `Fed ${fmtUsd(fed.total_tax_usd)} · CA ${fmtUsd(ca.total_tax_usd)} · NY/NYC ${fmtUsd(ny.total_tax_usd)}`,
    },
    {
      label: "Marginal / Effective Rate",
      value: `${summ.combined_marginal_ord_pct.toFixed(1)}% / ${summ.combined_effective_rate_pct.toFixed(1)}%`,
      sub: `LTCG marginal ${summ.combined_marginal_ltcg_pct.toFixed(1)}% (incl. NIIT + state)`,
    },
    {
      label: pied.applicable && !pied.is_exempt ? "Balance Due (+ NYC Surcharge)" : "Est. Balance Due / Refund",
      value: balText,
      sub: pied.applicable
        ? (pied.is_exempt
          ? `NYC Pied-à-Terre Exempt (saves ${fmtUsd(pied.annual_avoided_usd)}/yr)`
          : `Plus ${fmtUsd(pied.calendar_year_owed_usd)} cal-${state.taxYear} (${fmtUsd(pied.annual_owed_usd)}/yr) NYC surcharge`)
        : `Paid/Withheld ${fmtUsd(summ.total_paid_usd)} · Safe Harbor ${comp.safe_harbor.federal.met ? "Met" : "Short"}`,
      cls: bal > 2500 ? "text-warm" : bal <= 0 ? "text-ok" : "",
    },
  ];
  for (const k of kpis) {
    const card = document.createElement("div");
    card.className = "kpi-card";
    const lbl = document.createElement("div");
    lbl.className = "kpi-label";
    lbl.textContent = k.label;
    const val = document.createElement("div");
    val.className = `kpi-value num ${k.cls || ""}`;
    val.textContent = k.value;
    const sub = document.createElement("div");
    sub.className = "kpi-sub";
    sub.textContent = k.sub;
    card.append(lbl, val, sub);
    kpiGrid.append(card);
  }

  // 2. Alerts
  const alerts = comp.alerts || [];
  $("alerts-card").hidden = alerts.length === 0;
  const aList = $("alerts-list");
  aList.replaceChildren();
  for (const a of alerts) {
    const row = document.createElement("div");
    row.className = `alert-row alert-${a.severity}`;
    const body = document.createElement("div");
    const t = document.createElement("strong");
    t.textContent = a.title;
    const p = document.createElement("div");
    p.className = "meta-inline";
    p.textContent = a.detail;
    body.append(t, p);
    const pill = document.createElement("span");
    pill.className = `pill ${a.severity === "danger" ? "pill-danger" : a.severity === "warn" ? "pill-warn" : "pill-accent"}`;
    pill.textContent = a.severity === "danger" ? "Action" : a.severity === "warn" ? "Watch" : "Note";
    row.append(body, pill);
    aList.append(row);
  }

  // 3. Charts & Year-over-Year Comparison
  $("bracket-sub").textContent = fed.next_bracket_headroom_usd !== null
    ? `${fmtUsd(fed.next_bracket_headroom_usd)} ordinary headroom before next federal bracket · SALT cap ${fmtUsd(ded.effective_salt_cap_usd)}`
    : "Top 37% federal bracket · 35% itemized cap active";
  const jurParts = [ca.form, ny.form].filter((x) => x && x !== "None");
  if (pied.applicable) jurParts.push(pied.is_exempt ? "NYC Surcharge Exempt" : "+ NYC Surcharge");
  $("jurisdiction-sub").textContent = jurParts.join(" · ") || "Federal Form 1040";
  renderBracketStackChart($("bracket-chart"), comp);
  renderTaxBreakdownDonut($("donut-chart"), comp);
  renderOverviewYoyCard(d);

  // 4-9. Tables & Panels
  renderIncomeTable(d.income_items || []);
  renderBridgesGrid(d.bridges || {});
  renderDocumentsTable(d.documents || []);
  renderDeductionComparison(ded);
  renderBunchingChart($("bunching-chart"), d.bunching);
  renderDeductionsTable(d.deduction_items || []);
  hydrateProfileForm(d.profile, comp);
  renderSafeHarborAndPayments(comp, d.tax_payments || []);
  renderSideEntities(d.side_entities || [], d.bridges?.spending);
  renderMoveChecklist(d.move_checklist || []);
  renderSavedScenarios(d.scenarios || []);
  renderFilingPacket(d);
}

function renderOverviewYoyCard(d) {
  const yoy = d.yoy_diff;
  const priorYr = d.tax_year - 1;
  $("yoy-overview-title").textContent = `${priorYr} vs. ${d.tax_year} Year-over-Year Comparison`;
  const pill = $("yoy-mode-pill");
  const aiBtn = $("ask-advisor-yoy-btn");
  const emptyEl = $("yoy-overview-empty");
  const wrapEl = $("yoy-overview-table-wrap");
  const tbody = $("yoy-overview-tbody");

  if (!yoy || !(yoy.rows || []).length) {
    pill.hidden = true;
    aiBtn.hidden = true;
    emptyEl.hidden = false;
    wrapEl.hidden = true;
    $("yoy-overview-sub").textContent = `Drop your filed ${priorYr} Form 1040 / CA 540 PDF to compare every line side-by-side and auto-seed ${d.tax_year} safe harbor.`;
    return;
  }

  pill.hidden = false;
  pill.className = `pill ${yoy.mode === "full" ? "pill-ok" : "pill-warn"}`;
  pill.textContent = yoy.mode === "full" ? "Full Return Loaded" : "Summary Only";
  aiBtn.hidden = false;
  emptyEl.hidden = true;
  wrapEl.hidden = false;
  $("yoy-overview-sub").textContent = yoy.mode === "full"
    ? `Full line-by-line delta comparing ${priorYr} return vs. ${d.tax_year} projection.`
    : `Using ${priorYr} safe-harbor totals. Drop your ${priorYr} Form 1040 PDF for full income & deduction line deltas.`;
  $("yoy-col-prior").textContent = String(priorYr);
  $("yoy-col-curr").textContent = String(d.tax_year);

  tbody.replaceChildren();
  for (const row of yoy.rows) {
    const tr = document.createElement("tr");
    const isTotal = row.key === "total_tax" || row.key === "fed_agi";
    const th = document.createElement("th");
    th.scope = "row";
    if (isTotal) th.className = "strong";
    th.textContent = row.label;

    const fmtVal = (v) => (row.unit === "pct" ? `${Number(v).toFixed(2)}%` : fmtUsd(v));
    const tdP = document.createElement("td");
    tdP.dataset.label = String(priorYr);
    tdP.className = "num muted";
    tdP.textContent = fmtVal(row.prior);

    const tdC = document.createElement("td");
    tdC.dataset.label = String(d.tax_year);
    tdC.className = `num${isTotal ? " strong" : ""}`;
    tdC.textContent = fmtVal(row.current);

    const tdD = document.createElement("td");
    tdD.dataset.label = "Change";
    const sign = row.delta > 0 ? "+" : "";
    const pctStr = row.pct !== null && row.unit !== "pct" ? ` (${row.pct > 0 ? "+" : ""}${row.pct}%)` : "";
    const deltaText = row.unit === "pct" ? `${sign}${Number(row.delta).toFixed(2)} pp` : `${sign}${fmtUsd(row.delta)}${pctStr}`;
    const isTaxLine = ["fed_tax", "ca_tax", "ny_tax", "pied", "total_tax", "eff_rate"].includes(row.key);
    const cls = row.delta === 0 ? "muted" : (isTaxLine ? (row.delta > 0 ? "text-warm" : "text-ok") : "");
    tdD.className = `num strong ${cls}`;
    tdD.textContent = deltaText;

    tr.append(th, tdP, tdC, tdD);
    tbody.append(tr);
  }
}

function renderIncomeTable(items) {
  const tbody = $("income-tbody");
  tbody.replaceChildren();
  if (!items.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 6;
    td.className = "muted";
    td.textContent = "No income items recorded for this tax year yet.";
    tr.append(td);
    tbody.append(tr);
    return;
  }
  for (const item of items) {
    const tr = document.createElement("tr");
    const th = document.createElement("th");
    th.scope = "row";
    const strong = document.createElement("div");
    strong.className = "strong";
    strong.textContent = item.label;
    th.append(strong);
    if (item.payer || item.memo) {
      const m = document.createElement("div");
      m.className = "meta-inline";
      m.textContent = [item.payer, item.event_date, item.memo].filter(Boolean).join(" · ");
      th.append(m);
    }

    const tdCat = document.createElement("td");
    tdCat.dataset.label = "Category";
    const badge = document.createElement("span");
    badge.className = item.category === "interest_treasury" ? "pill pill-ok" : "badge";
    badge.textContent = INCOME_LABELS[item.category] || item.category;
    tdCat.append(badge);

    const tdSrc = document.createElement("td");
    tdSrc.dataset.label = "State Source";
    tdSrc.textContent = SOURCE_LABELS[item.state_source] || item.state_source;

    const tdAmt = document.createElement("td");
    tdAmt.dataset.label = "Amount";
    tdAmt.className = "num strong";
    tdAmt.textContent = fmtUsd(item.amount_usd);

    const stWh = (item.ca_withheld_usd || 0) + (item.ny_withheld_usd || 0) + (item.nyc_withheld_usd || 0);
    const tdWh = document.createElement("td");
    tdWh.dataset.label = "Withheld";
    tdWh.className = "num muted";
    tdWh.textContent = `${fmtUsd(item.fed_withheld_usd)} / ${fmtUsd(stWh)}`;

    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Actions";
    const acts = document.createElement("div");
    acts.className = "row-actions";
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-danger";
    delBtn.append(tbIcon("close"));
    delBtn.setAttribute("aria-label", `Remove ${item.label}`);
    delBtn.addEventListener("click", () => {
      const snapshot = [...state.data.income_items];
      state.data.income_items = snapshot.filter((x) => x.id !== item.id);
      renderIncomeTable(state.data.income_items);
      scheduleUndoableDelete(
        item.label,
        `/api/income/${item.id}`,
        () => {
          state.data.income_items = snapshot;
          renderIncomeTable(snapshot);
        },
      );
    });
    acts.append(delBtn);
    tdAct.append(acts);

    tr.append(th, tdCat, tdSrc, tdAmt, tdWh, tdAct);
    tbody.append(tr);
  }
}

function renderBridgesGrid(bridges) {
  const grid = $("bridges-grid");
  grid.replaceChildren();
  const defs = [
    { key: "giving", title: "Giving Planner", detail: (b) => `Deductible giving ${fmtUsd(b.total_deductible_giving_usd)} (DAF stock ${fmtUsd(b.daf_stock_contributions_fmv_usd)}, direct ${fmtUsd(b.direct_charitable_grants_usd)})` },
    { key: "spending", title: "Spending Tracker", detail: (b) => `Taxes paid ${fmtUsd(b.tax_paid_usd)} · LLC inflows ${fmtUsd(b.llc?.gross_inflows_usd)} / expenses ${fmtUsd(b.llc?.gross_expenses_usd)}` },
    { key: "portfolio", title: "Portfolio Planner", detail: (b) => `Investable ${fmtUsd(b.total_investable_usd)} · Legacy low-basis sleeve ${fmtUsd(b.legacy_value_usd)}` },
  ];
  for (const def of defs) {
    const b = bridges[def.key] || {};
    const card = document.createElement("div");
    card.className = "sub-card";
    const head = document.createElement("div");
    head.className = "row-inline";
    head.style.justifyContent = "space-between";
    const title = document.createElement("strong");
    title.textContent = def.title;
    const pill = document.createElement("span");
    pill.className = `pill ${b.found ? "pill-ok" : b.configured ? "pill-warn" : "badge-quiet"}`;
    pill.textContent = b.found ? "Connected" : b.configured ? "No Data / Offline" : "Unconfigured";
    head.append(title, pill);
    const body = document.createElement("div");
    body.className = "meta-inline";
    body.textContent = b.found ? def.detail(b) : (b.reason || "Pair bridge token in .env via ./setup.sh");
    card.append(head, body);
    grid.append(card);
  }
}

function renderDocumentsTable(docs) {
  const tbody = $("docs-tbody");
  tbody.replaceChildren();
  if (!docs.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 5;
    td.className = "muted";
    td.textContent = "No forms tracked yet. Drop a PDF above or add expected W-2 / 1099 forms.";
    tr.append(td);
    tbody.append(tr);
    return;
  }
  const nextStatus = { expected: "received", received: "verified", verified: "expected" };
  for (const doc of docs) {
    const tr = document.createElement("tr");
    const th = document.createElement("th");
    th.scope = "row";
    const title = document.createElement("div");
    title.className = "strong";
    title.textContent = `${doc.form_type} — ${doc.issuer}`;
    th.append(title);
    if (doc.account_mask) {
      const m = document.createElement("div");
      m.className = "meta-inline";
      m.textContent = `Account ${doc.account_mask}`;
      th.append(m);
    }

    const tdSt = document.createElement("td");
    tdSt.dataset.label = "Status";
    const pill = document.createElement("span");
    pill.className = `pill ${doc.status === "verified" ? "pill-ok" : doc.status === "received" ? "pill-accent" : "pill-warn"}`;
    pill.textContent = doc.status.charAt(0).toUpperCase() + doc.status.slice(1);
    tdSt.append(pill);

    const tdDt = document.createElement("td");
    tdDt.dataset.label = "Received";
    tdDt.className = "num muted";
    tdDt.textContent = doc.received_date || "—";

    const tdNotes = document.createElement("td");
    tdNotes.dataset.label = "Notes";
    const red = doc.pii_redactions || {};
    const redParts = Object.entries(red).map(([k, v]) => `${v} ${k}`);
    tdNotes.textContent = [doc.notes, redParts.length ? `Redacted: ${redParts.join(", ")}` : ""].filter(Boolean).join(" · ") || "—";

    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Actions";
    const acts = document.createElement("div");
    acts.className = "row-actions";
    const cycBtn = document.createElement("button");
    cycBtn.type = "button";
    cycBtn.className = "btn btn-secondary btn-sm";
    const cycSpan = document.createElement("span");
    cycSpan.textContent = doc.status === "expected" ? "Mark Received" : doc.status === "received" ? "Verify" : "Reset";
    cycBtn.append(cycSpan);
    cycBtn.addEventListener("click", async () => {
      const target = nextStatus[doc.status] || "received";
      await api(`/api/documents/${doc.id}`, {
        method: "PATCH",
        body: { status: target, received_date: target === "expected" ? "" : (doc.received_date || new Date().toISOString().slice(0, 10)) },
      });
      await loadOverview();
    });
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-danger";
    delBtn.append(tbIcon("close"));
    delBtn.setAttribute("aria-label", `Remove ${doc.form_type}`);
    delBtn.addEventListener("click", async () => {
      await api(`/api/documents/${doc.id}`, { method: "DELETE" });
      await loadOverview();
    });
    acts.append(cycBtn, delBtn);
    tdAct.append(acts);

    tr.append(th, tdSt, tdDt, tdNotes, tdAct);
    tbody.append(tr);
  }
}

function renderDeductionComparison(ded) {
  const grid = $("deduction-compare-grid");
  grid.replaceChildren();
  const cols = [
    {
      title: "Federal (Form 1040)",
      mode: ded.fed_uses_itemized ? "Itemizing" : "Standard",
      used: ded.fed_deduction_used_usd,
      lines: [
        `SALT Allowed: ${fmtUsd(ded.allowed_salt_usd)} / ${fmtUsd(ded.raw_salt_usd)} (cap ${fmtUsd(ded.effective_salt_cap_usd)})`,
        `Mortgage Interest: ${fmtUsd(ded.mortgage_interest)}`,
        `Charitable Allowed: ${fmtUsd(ded.fed_charity_deductible_usd)} (0.5% floor: -${fmtUsd(ded.charity_floor_usd)})`,
        ded.fed_itemized_35_cap_cut_usd > 0 ? `35% Top-Bracket Cap Reduction: -${fmtUsd(ded.fed_itemized_35_cap_cut_usd)}` : `Advantage over Std: ${fmtUsd(ded.fed_itemized_advantage_usd)}`,
      ],
    },
    {
      title: "California (Schedule CA)",
      mode: ded.ca_uses_itemized ? "Itemizing" : "Standard",
      used: ded.ca_uses_itemized ? ded.ca_itemized_net_usd : ded.ca_standard_usd,
      lines: [
        `Uncapped Property Tax + Mortgage + Charity (no 0.5% floor): ${fmtUsd(ded.ca_itemized_raw_usd)}`,
        `CA High-Income 6% Reduction: -${fmtUsd(ded.ca_itemized_cut_usd)}`,
        `Net CA Itemized: ${fmtUsd(ded.ca_itemized_net_usd)} vs. Std ${fmtUsd(ded.ca_standard_usd)}`,
      ],
    },
    {
      title: "New York (Form IT-196)",
      mode: ded.ny_uses_itemized ? "Itemizing" : "Standard",
      used: ded.ny_uses_itemized ? ded.ny_itemized_net_usd : ded.ny_standard_usd,
      lines: [
        `Uncapped Property Tax + Mortgage + Charity: ${fmtUsd(ded.ny_itemized_raw_usd)}`,
        `NY IT-196 High-Income Clawback: -${fmtUsd(ded.ny_itemized_cut_usd)}`,
        `Net NY Itemized: ${fmtUsd(ded.ny_itemized_net_usd)} vs. Std ${fmtUsd(ded.ny_standard_usd)}`,
      ],
    },
  ];
  for (const c of cols) {
    const box = document.createElement("div");
    box.className = "sub-card";
    const head = document.createElement("div");
    head.className = "row-inline";
    head.style.justifyContent = "space-between";
    const t = document.createElement("strong");
    t.textContent = c.title;
    const pill = document.createElement("span");
    pill.className = `pill ${c.mode === "Itemizing" ? "pill-ok" : "badge-quiet"}`;
    pill.textContent = `${c.mode} ${fmtUsd(c.used)}`;
    head.append(t, pill);
    box.append(head);
    for (const line of c.lines) {
      const p = document.createElement("div");
      p.className = "meta-inline";
      p.textContent = line;
      box.append(p);
    }
    grid.append(box);
  }
}

function renderDeductionsTable(items) {
  const tbody = $("deductions-tbody");
  tbody.replaceChildren();
  if (!items.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 5;
    td.className = "muted";
    td.textContent = "No deductions logged yet.";
    tr.append(td);
    tbody.append(tr);
    return;
  }
  for (const item of items) {
    const tr = document.createElement("tr");
    const th = document.createElement("th");
    th.scope = "row";
    const s = document.createElement("div");
    s.className = "strong";
    s.textContent = item.label;
    th.append(s);
    const meta = [item.recipient, item.cost_basis_usd !== null ? `Basis ${fmtUsd(item.cost_basis_usd)}` : "", item.memo].filter(Boolean).join(" · ");
    if (meta) {
      const m = document.createElement("div");
      m.className = "meta-inline";
      m.textContent = meta;
      th.append(m);
    }

    const tdCat = document.createElement("td");
    tdCat.dataset.label = "Category";
    const b = document.createElement("span");
    b.className = "badge";
    b.textContent = DEDUCTION_LABELS[item.category] || item.category;
    tdCat.append(b);

    const tdRec = document.createElement("td");
    tdRec.dataset.label = "Receipt";
    const isCharLarge = (item.category === "charity_cash" || item.category === "charity_stock") && item.amount_usd >= 250;
    const rBtn = document.createElement("button");
    rBtn.type = "button";
    rBtn.className = `pill ${item.receipt_verified ? "pill-ok" : isCharLarge ? "pill-warn" : "badge-quiet"}`;
    rBtn.style.cursor = "pointer";
    if (item.receipt_verified) {
      const sp = document.createElement("span");
      sp.textContent = "Verified";
      rBtn.append(tbIcon("check", "sm"), sp);
    } else {
      const sp = document.createElement("span");
      sp.textContent = isCharLarge ? "Needs Receipt" : "Unchecked";
      rBtn.append(sp);
    }
    rBtn.addEventListener("click", async () => {
      await api(`/api/deductions/${item.id}`, { method: "PATCH", body: { receipt_verified: !item.receipt_verified } });
      await loadOverview();
    });
    tdRec.append(rBtn);

    const tdAmt = document.createElement("td");
    tdAmt.dataset.label = "Amount";
    tdAmt.className = "num strong";
    tdAmt.textContent = fmtUsd(item.amount_usd);

    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Actions";
    const acts = document.createElement("div");
    acts.className = "row-actions";
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-danger";
    delBtn.append(tbIcon("close"));
    delBtn.setAttribute("aria-label", `Remove ${item.label}`);
    delBtn.addEventListener("click", () => {
      const snap = [...state.data.deduction_items];
      state.data.deduction_items = snap.filter((x) => x.id !== item.id);
      renderDeductionsTable(state.data.deduction_items);
      scheduleUndoableDelete(
        item.label,
        `/api/deductions/${item.id}`,
        () => {
          state.data.deduction_items = snap;
          renderDeductionsTable(snap);
        },
      );
    });
    acts.append(delBtn);
    tdAct.append(acts);

    tr.append(th, tdCat, tdRec, tdAmt, tdAct);
    tbody.append(tr);
  }
}

function hydrateProfileForm(prof, comp) {
  $("prof-status").value = prof.filing_status || "single";
  $("prof-residency").value = prof.residency_mode || "ca_full";
  $("prof-move-date").value = prof.move_date || "";
  $("prof-nyc-resident").checked = Boolean(prof.nyc_resident);
  $("prof-ca-days").value = String(prof.ca_days || 0);
  $("prof-ny-days").value = String(prof.ny_days || 0);
  $("prof-prior-agi").value = String(prof.prior_year_fed_agi || 0);
  $("prof-prior-fed").value = String(prof.prior_year_fed_tax || 0);
  $("prof-prior-ca").value = String(prof.prior_year_ca_tax || 0);
  $("prof-prior-ny").value = String(prof.prior_year_ny_tax || 0);
  $("prof-cap-cf").value = String(prof.capital_loss_carryforward_usd || 0);
  $("prof-char-cf").value = String(prof.charitable_carryforward_usd || 0);
  $("prof-pied-enabled").checked = Boolean(prof.nyc_pied_a_terre_enabled);
  $("prof-pied-class").value = prof.nyc_property_class || "class2_condo_coop";
  $("prof-pied-val").value = String(prof.nyc_dof_market_value_usd || 0);
  $("prof-pied-exempt").value = prof.nyc_exempt_reason || "none";
  $("prof-notes").value = prof.tax_notes || "";

  const pied = comp.new_york.pied_a_terre;
  const pill = $("pied-status-pill");
  const line = $("pied-summary-line");
  if (!pied.enabled) {
    pill.className = "pill badge-quiet";
    pill.textContent = "Disabled";
    line.textContent = "Enable if you own an NYC condo/co-op (≥$1M DOF) or Class 1 home (≥$5M DOF) before establishing NYC primary residency.";
  } else if (!pied.applicable) {
    pill.className = "pill pill-ok";
    pill.textContent = "Below Threshold";
    line.textContent = `DOF market value (${fmtUsd(pied.dof_market_value_usd)}) is below the ${fmtUsd(pied.threshold_usd)} surcharge threshold (or pre-July 2026).`;
  } else if (pied.is_exempt) {
    pill.className = "pill pill-ok";
    pill.textContent = `Exempt (Saves ${fmtUsd(pied.annual_avoided_usd)}/yr)`;
    line.textContent = `Exempt via ${pied.exempt_reason.replaceAll("_", " ")}. Without exemption, ${pied.rate_pct}% on ${fmtUsd(pied.dof_market_value_usd)} would cost ${fmtUsd(pied.annual_avoided_usd)}/yr.`;
  } else {
    pill.className = "pill pill-warn";
    pill.textContent = `${fmtUsd(pied.annual_owed_usd)}/yr (${pied.rate_pct}%)`;
    line.textContent = `Active surcharge: ${fmtUsd(pied.calendar_year_owed_usd)} for calendar ${state.taxYear} (${fmtUsd(pied.annual_owed_usd)}/yr full run-rate). Moving to NYC as your primary residence drops this to $0.`;
  }
}

function renderSafeHarborAndPayments(comp, payments) {
  const grid = $("safe-harbor-grid");
  grid.replaceChildren();
  const refundMap = {
    federal: comp.federal?.refunds_received_usd || 0,
    ca: comp.california?.refunds_received_usd || 0,
    ny: comp.new_york?.refunds_received_usd || 0,
  };
  for (const [key, label] of [["federal", "Federal"], ["ca", "California"], ["ny", "NY / NYC"]]) {
    const sh = comp.safe_harbor[key];
    const box = document.createElement("div");
    box.className = "sub-card";
    const head = document.createElement("div");
    head.className = "row-inline";
    head.style.justifyContent = "space-between";
    const t = document.createElement("strong");
    t.textContent = label;
    const pill = document.createElement("span");
    pill.className = `pill ${sh.met ? "pill-ok" : "pill-warn"}`;
    pill.textContent = sh.met ? "Safe Harbor Met" : `Short ${fmtUsd(sh.shortfall_usd)}`;
    head.append(t, pill);
    const meta = document.createElement("div");
    meta.className = "meta-inline num";
    const refNote = refundMap[key] > 0 ? ` · Refund ${fmtUsd(refundMap[key])}` : "";
    meta.textContent = `Paid ${fmtUsd(sh.paid_usd)} / Req ${fmtUsd(sh.required_usd)}${refNote}`;
    box.append(head, meta);
    grid.append(box);
  }

  const tbody = $("payments-tbody");
  tbody.replaceChildren();
  if (!payments.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 5;
    td.className = "muted";
    td.textContent = "No estimated payments logged yet (W-2 withholding is counted automatically). Sync Spending Tracker or click Log Payment to autofill from an IRS/FTB screenshot or text.";
    tr.append(td);
    tbody.append(tr);
    return;
  }
  for (const p of payments) {
    const tr = document.createElement("tr");
    const th = document.createElement("th");
    th.scope = "row";
    const jurEl = document.createElement("div");
    jurEl.className = "strong";
    jurEl.textContent = PAYMENT_JUR_LABELS[p.jurisdiction] || p.jurisdiction.toUpperCase();
    th.append(jurEl);
    if (p.memo) {
      const m = document.createElement("div");
      m.className = "meta-inline";
      m.textContent = p.memo;
      th.append(m);
    }

    const tdT = document.createElement("td");
    tdT.dataset.label = "Type";
    const typeBadge = document.createElement("span");
    typeBadge.className = p.payment_type === "refund" ? "pill badge-quiet" : "badge";
    typeBadge.textContent = PAYMENT_TYPE_LABELS[p.payment_type] || p.payment_type.replaceAll("_", " ");
    tdT.append(typeBadge);

    const tdD = document.createElement("td");
    tdD.dataset.label = "Date";
    tdD.className = "num muted";
    tdD.textContent = p.pay_date || "—";

    const tdA = document.createElement("td");
    tdA.dataset.label = "Amount";
    tdA.className = `num strong${p.payment_type === "refund" ? " muted" : ""}`;
    tdA.textContent = fmtUsd(p.amount_usd);

    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Actions";
    const acts = document.createElement("div");
    acts.className = "row-actions";
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-secondary btn-sm";
    const editSpan = document.createElement("span");
    editSpan.textContent = "Edit";
    editBtn.append(editSpan);
    editBtn.addEventListener("click", () => openPaymentModal(p));
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-danger";
    delBtn.append(tbIcon("close"));
    delBtn.setAttribute("aria-label", "Remove payment");
    delBtn.addEventListener("click", async () => {
      await api(`/api/payments/${p.id}`, { method: "DELETE" });
      await loadOverview();
    });
    acts.append(editBtn, delBtn);
    tdAct.append(acts);
    tr.append(th, tdT, tdD, tdA, tdAct);
    tbody.append(tr);
  }
}

function renderSideEntities(entities, spendingBridge) {
  const list = $("entities-list");
  list.replaceChildren();
  const spLlc = spendingBridge?.found ? spendingBridge.llc : null;
  const spLabel = spendingBridge?.found ? (spendingBridge.llc_label || "LLC") : "";
  if (!entities.length) {
    const p = document.createElement("p");
    p.className = "muted";
    if (spLlc && (spLlc.tx_count > 0 || spLlc.has_llc_account || (spLabel && spLabel.toLowerCase() !== "llc"))) {
      p.textContent = `Detected "${spLabel}" in Spending Tracker (${fmtUsd(spLlc.gross_inflows_usd)} inflows · ${fmtUsd(spLlc.gross_expenses_usd)} expenses · ${spLlc.tx_count} tx). Click Sync from Spending to import it automatically, or Add LLC.`;
    } else {
      p.textContent = "No LLC or side entity added yet. Click Sync from Spending to pull your Spending Tracker LLC automatically, or click Add LLC.";
    }
    list.append(p);
    return;
  }
  for (const ent of entities) {
    const effRev = Math.max(ent.gross_revenue_usd || 0, spLlc?.gross_inflows_usd || 0);
    const fedClean = ent.entity_type === "single_member_llc" && effRev === 0;
    const caActive = ent.ca_nexus && !["cancelled", "na"].includes(ent.ca_568_status);

    const card = document.createElement("div");
    card.className = `alert-row ${caActive || !fedClean ? "alert-warn" : ""}`;
    const left = document.createElement("div");
    const head = document.createElement("div");
    head.className = "row-inline";
    const strong = document.createElement("strong");
    strong.textContent = `${ent.name} (${ent.formation_state})`;
    const fedPill = document.createElement("span");
    fedPill.className = `pill ${fedClean ? "pill-ok" : "pill-warn"}`;
    fedPill.textContent = fedClean ? "Fed 1040: Excluded ($0 Gross)" : `Gross Receipts ${fmtUsd(effRev)}`;
    const caPill = document.createElement("span");
    caPill.className = `pill ${caActive ? "pill-warn" : "pill-ok"}`;
    caPill.textContent = caActive ? `CA 568: ${ent.ca_568_status} ($800)` : "CA Exit Clean";
    head.append(strong, fedPill, caPill);

    const sub = document.createElement("div");
    sub.className = "meta-inline";
    sub.textContent = `Expenses: ${fmtUsd(ent.expenses_usd)} · NY IT-204-LL: ${ent.ny_nexus && effRev > 0 ? "$25 fee" : "$0 (no NY source income)"}${ent.renewal_due_date ? ` · Cutoff ${ent.renewal_due_date}` : ""}`;
    left.append(head, sub);
    if (ent.notes) {
      const n = document.createElement("div");
      n.className = "meta-inline";
      n.textContent = ent.notes;
      left.append(n);
    }

    const acts = document.createElement("div");
    acts.className = "row-actions";
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-secondary btn-sm";
    const editSpan = document.createElement("span");
    editSpan.textContent = "Edit";
    editBtn.append(editSpan);
    editBtn.addEventListener("click", () => openEntityModal(ent));
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-danger";
    delBtn.append(tbIcon("close"));
    delBtn.setAttribute("aria-label", `Remove ${ent.name}`);
    delBtn.addEventListener("click", async () => {
      const ok = await confirmDialog({
        title: "Delete Side Entity",
        message: `Remove ${ent.name} from Tax Checkup?`,
        confirmLabel: "Delete",
        danger: true,
      });
      if (ok) {
        await api(`/api/entities/${ent.id}`, { method: "DELETE" });
        await loadOverview();
      }
    });
    acts.append(editBtn, delBtn);
    card.append(left, acts);
    list.append(card);
  }
}

function renderMoveChecklist(steps) {
  const doneCount = steps.filter((s) => s.completed).length;
  const datedCount = steps.filter((s) => !s.completed && s.due_date).length;
  $("checklist-progress").textContent =
    `${doneCount} of ${steps.length} completed` +
    (datedCount ? ` · ${datedCount} upcoming dated deadline${datedCount === 1 ? "" : "s"} (included in .ics export)` : " · Ask the AI Advisor to add or schedule deadlines");
  const list = $("move-checklist-list");
  list.replaceChildren();
  if (!steps.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No action items yet. Click Add Task or ask the AI Advisor to schedule tax & move deadlines.";
    list.append(p);
    return;
  }
  const todayStr = new Date().toISOString().slice(0, 10);
  const soonDate = new Date(Date.now() + 14 * 86400 * 1000).toISOString().slice(0, 10);

  for (const s of steps) {
    const row = document.createElement("div");
    row.className = `checklist-row${s.completed ? " is-done" : ""}`;
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = Boolean(s.completed);
    cb.id = `chk-${s.id}`;
    cb.addEventListener("change", async () => {
      await api(`/api/move-checklist/${s.id}`, {
        method: "PATCH",
        body: { completed: cb.checked, completed_date: cb.checked ? new Date().toISOString().slice(0, 10) : "" },
      });
      await loadOverview();
    });
    const body = document.createElement("div");
    body.style.flex = "1";
    body.style.minWidth = "0";
    const head = document.createElement("div");
    head.className = "checklist-head";
    const lbl = document.createElement("label");
    lbl.htmlFor = cb.id;
    lbl.className = "strong checklist-title";
    lbl.style.cursor = "pointer";
    lbl.textContent = s.title;
    head.append(lbl);
    if (s.due_date && !s.completed) {
      const duePill = document.createElement("span");
      const isOverdue = s.due_date < todayStr;
      const isSoon = !isOverdue && s.due_date <= soonDate;
      duePill.className = `pill num ${isOverdue ? "pill-danger" : isSoon ? "pill-warn" : "pill-accent"}`;
      duePill.textContent = `${isOverdue ? "Overdue" : "Due"} ${s.due_date}`;
      head.append(duePill);
    } else if (s.completed && s.completed_date) {
      const donePill = document.createElement("span");
      donePill.className = "pill pill-ok num";
      donePill.textContent = `Done ${s.completed_date}`;
      head.append(donePill);
    }
    body.append(head);
    const metaParts = [s.detail, s.notes ? `Note: ${s.notes}` : ""].filter(Boolean);
    if (metaParts.length) {
      const det = document.createElement("div");
      det.className = "meta-inline";
      det.textContent = metaParts.join(" · ");
      body.append(det);
    }

    const acts = document.createElement("div");
    acts.className = "row-actions";
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-secondary btn-sm";
    const editSpan = document.createElement("span");
    editSpan.textContent = "Edit";
    editBtn.append(editSpan);
    editBtn.addEventListener("click", () => openChecklistModal(s));
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-danger";
    delBtn.append(tbIcon("close"));
    delBtn.setAttribute("aria-label", `Remove ${s.title}`);
    delBtn.addEventListener("click", () => {
      const snap = [...(state.data.move_checklist || [])];
      state.data.move_checklist = snap.filter((x) => x.id !== s.id);
      renderMoveChecklist(state.data.move_checklist);
      scheduleUndoableDelete(
        s.title,
        `/api/move-checklist/${s.id}`,
        () => {
          state.data.move_checklist = snap;
          renderMoveChecklist(snap);
        },
      );
    });
    acts.append(editBtn, delBtn);

    row.append(cb, body, acts);
    list.append(row);
  }
}

function renderSavedScenarios(scenarios) {
  const list = $("saved-scenarios-list");
  list.replaceChildren();
  if (!scenarios.length) return;
  const h = document.createElement("div");
  h.className = "kpi-label";
  h.textContent = "Saved Scenarios";
  list.append(h);
  for (const sc of scenarios) {
    const row = document.createElement("div");
    row.className = "alert-row";
    const left = document.createElement("div");
    const t = document.createElement("strong");
    t.textContent = sc.name;
    const d = sc.deltas || {};
    const m = document.createElement("div");
    m.className = "meta-inline num";
    m.textContent = `Total Tax Δ ${d.total_tax_usd >= 0 ? "+" : ""}${fmtUsd(d.total_tax_usd)} (Fed ${fmtUsd(d.federal_tax_usd)} · CA ${fmtUsd(d.ca_tax_usd)} · NY/NYC ${fmtUsd(d.ny_nyc_tax_usd)})${sc.notes ? ` — ${sc.notes}` : ""}`;
    left.append(t, m);
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-danger";
    delBtn.append(tbIcon("close"));
    delBtn.setAttribute("aria-label", `Delete scenario ${sc.name}`);
    delBtn.addEventListener("click", async () => {
      await api(`/api/scenarios/${sc.id}`, { method: "DELETE" });
      await loadOverview();
    });
    row.append(left, delBtn);
    list.append(row);
  }
}

function renderFilingPacket(d) {
  const yoy = d.yoy_diff;
  const yoyEl = $("yoy-diff-strip");
  if (yoy) {
    yoyEl.hidden = false;
    yoyEl.replaceChildren();
    const strong = document.createElement("strong");
    strong.textContent = `Year-over-Year Delta (${yoy.prior_year} → ${d.tax_year})`;
    const line = document.createElement("div");
    line.className = "meta-inline num";
    line.textContent = `Fed AGI ${yoy.fed_agi_delta_usd >= 0 ? "+" : ""}${fmtUsd(yoy.fed_agi_delta_usd)} · Fed Tax ${fmtUsd(yoy.fed_tax_delta_usd)} · CA ${fmtUsd(yoy.ca_tax_delta_usd)} · NY/NYC ${fmtUsd(yoy.ny_tax_delta_usd)} · NYC Pied-à-Terre ${fmtUsd(yoy.pied_delta_usd)} · Net Total ${yoy.total_tax_delta_usd >= 0 ? "+" : ""}${fmtUsd(yoy.total_tax_delta_usd)}`;
    yoyEl.append(strong, line);
  } else {
    yoyEl.hidden = true;
  }

  const comp = d.computation;
  const inc = comp.income;
  const ded = comp.deductions;
  const fed = comp.federal;
  const ca = comp.california;
  const ny = comp.new_york;
  const pied = ny.pied_a_terre;

  const body = $("filing-packet-body");
  body.replaceChildren();

  const sections = [
    {
      title: `Federal Form 1040 (${d.tax_year} · ${comp.filing_status.toUpperCase()})`,
      rows: [
        ["Line 1a — W-2 Wages", fmtUsd(inc.w2)],
        ["Line 2b — Taxable Interest (Bank + Treasury)", fmtUsd(inc.interest_bank + inc.interest_treasury)],
        ["  U.S. Treasury Interest (State-Exempt)", fmtUsd(inc.interest_treasury)],
        ["Line 3a / 3b — Qualified / Total Dividends", `${fmtUsd(inc.div_qualified)} / ${fmtUsd(inc.div_qualified + inc.div_ordinary)}`],
        ["Line 7 — Net Capital Gain / (Loss)", fmtUsd(inc.net_capital_gain_or_loss_usd)],
        ["Line 11 — Adjusted Gross Income (AGI)", fmtUsd(inc.fed_agi_usd)],
        [`Line 12 — ${ded.fed_uses_itemized ? "Itemized (Sch. A)" : "Standard"} Deduction`, fmtUsd(ded.fed_deduction_used_usd)],
        ["  SALT Allowed / Charity Allowed", `${fmtUsd(ded.allowed_salt_usd)} / ${fmtUsd(ded.fed_charity_deductible_usd)}`],
        ["Line 15 — Taxable Income", fmtUsd(fed.taxable_income_usd)],
        ["Line 24 — Total Federal Tax (incl. NIIT/Addl Med)", fmtUsd(fed.total_tax_usd)],
        ["Total Withheld + Estimated Paid", fmtUsd(fed.paid_total_usd)],
        ["Estimated Federal Balance Due / (Refund)", fmtUsd(fed.balance_due_usd)],
      ],
    },
    {
      title: `State & Local Packet (${ca.form} · ${ny.form})`,
      rows: [
        ["CA AGI (Worldwide, excl. Treasury Int.)", fmtUsd(ca.agi_worldwide_usd)],
        ["CA Source Ratio / CA Tax", `${(ca.source_ratio * 100).toFixed(1)}% → ${fmtUsd(ca.total_tax_usd)}`],
        ["CA Balance Due / (Refund)", fmtUsd(ca.balance_due_usd)],
        ["CA SDI Payroll (Info, 1.3% uncapped)", fmtUsd(ca.sdi_payroll_info_usd)],
        ["NY AGI (Worldwide, excl. Treasury Int.)", fmtUsd(ny.agi_worldwide_usd)],
        ["NY State Tax (after Resident Credit)", fmtUsd(ny.state_tax_usd)],
        ["NYC Resident Income Tax", fmtUsd(ny.nyc_tax_usd)],
        ["NY / NYC Balance Due / (Refund)", fmtUsd(ny.balance_due_usd)],
        ["NYC Pied-à-Terre Surcharge (Cal. Year)", pied.is_exempt ? `Exempt ($0 — saves ${fmtUsd(pied.annual_avoided_usd)}/yr)` : fmtUsd(pied.calendar_year_owed_usd)],
        ["Next-Year Carryforwards (Cap Loss / Charity)", `${fmtUsd(inc.next_capital_loss_cf_usd)} / ${fmtUsd(ded.next_charity_cf_usd)}`],
      ],
    },
  ];

  for (const sec of sections) {
    const card = document.createElement("div");
    card.className = "sub-card";
    const h = document.createElement("strong");
    h.textContent = sec.title;
    card.append(h);
    for (const [k, v] of sec.rows) {
      const r = document.createElement("div");
      r.className = "row-inline";
      r.style.justifyContent = "space-between";
      r.style.borderBottom = "1px solid var(--border)";
      r.style.padding = "0.28rem 0";
      const kl = document.createElement("span");
      kl.className = "muted";
      kl.textContent = k;
      const vl = document.createElement("span");
      vl.className = "num strong";
      vl.textContent = v;
      r.append(kl, vl);
      card.append(r);
    }
    body.append(card);
  }
}

// ── Modals & Shared Autofill Controllers ─────────────────────────────────────

function openChecklistModal(step = null) {
  state.editingChecklistId = step ? step.id : null;
  $("checklist-dialog-title").textContent = step ? "Edit Action Item" : "Add Action Item";
  $("chk-title").value = step?.title || "";
  $("chk-due").value = step?.due_date || "";
  $("chk-cat").value = step?.category || "tax_deadline";
  $("chk-detail").value = step?.detail || "";
  $("chk-notes").value = step?.notes || "";
  openDialog($("checklist-dialog"));
}

function buildDocExtractRequest(entryKind) {
  return ({ text, file, signal }) => {
    const fd = new FormData();
    if (file) fd.append("file", file);
    if (text) fd.append("text", text);
    fd.append("tax_year", String(state.taxYear));
    fd.append("preview_only", "true");
    fd.append("entry_kind", entryKind);
    return {
      method: "POST",
      credentials: "same-origin",
      body: fd,
      signal,
    };
  };
}

function wireAutofillModals() {
  autofillControllers.income = attachAutofillPane($("income-dialog"), {
    endpoint: "/api/documents/extract",
    buildRequest: buildDocExtractRequest("income"),
    onExtracted: (res, { setStatus }) => {
      const ext = res.extraction || {};
      const list = Array.isArray(ext.suggested_income) ? ext.suggested_income : [];
      if (!list.length) {
        throw new Error(ext.notes || "No income lines detected — try a clearer W-2/1099 snippet or switch to Manual.");
      }
      const item = list[0];
      const filled = [];
      const catSel = $("inc-cat");
      if (item.category && Array.from(catSel.options).some((o) => o.value === item.category)) {
        catSel.value = item.category;
        filled.push(catSel);
      }
      if (item.label) {
        $("inc-label").value = item.label;
        filled.push($("inc-label"));
      }
      const payer = item.payer || ext.issuer || "";
      if (payer) {
        $("inc-payer").value = payer;
        filled.push($("inc-payer"));
      }
      if (item.amount_usd !== undefined && item.amount_usd !== null) {
        $("inc-amount").value = String(item.amount_usd);
        filled.push($("inc-amount"));
      }
      const srcSel = $("inc-state-src");
      if (item.state_source && Array.from(srcSel.options).some((o) => o.value === item.state_source)) {
        srcSel.value = item.state_source;
        filled.push(srcSel);
      } else {
        srcSel.value = "auto";
      }
      $("inc-date").value = item.event_date || "";
      if (item.event_date) filled.push($("inc-date"));
      $("inc-fed-wh").value = String(item.fed_withheld_usd ?? 0);
      $("inc-ca-wh").value = String(item.ca_withheld_usd ?? 0);
      $("inc-ny-wh").value = String(item.ny_withheld_usd ?? 0);
      $("inc-nyc-wh").value = String(item.nyc_withheld_usd ?? 0);
      if (Number(item.fed_withheld_usd || 0) > 0) filled.push($("inc-fed-wh"));
      if (Number(item.ca_withheld_usd || 0) > 0) filled.push($("inc-ca-wh"));
      if (Number(item.ny_withheld_usd || 0) > 0) filled.push($("inc-ny-wh"));
      if (Number(item.nyc_withheld_usd || 0) > 0) filled.push($("inc-nyc-wh"));
      const memo = item.memo || ext.notes || "";
      $("inc-memo").value = memo;
      if (memo) filled.push($("inc-memo"));

      const piiCount = Object.values(ext.pii_redactions || {}).reduce((acc, n) => acc + Number(n || 0), 0);
      const piiSuffix = piiCount > 0 ? " (PII scrubbed locally)" : "";
      const banner = list.length > 1
        ? `Autofilled 1st of ${list.length} income lines${piiSuffix} — review & save`
        : `Autofilled${piiSuffix} — review & save`;
      setStatus(banner, { tone: "ok" });
      return filled;
    },
  });

  autofillControllers.deduction = attachAutofillPane($("deduction-dialog"), {
    endpoint: "/api/documents/extract",
    buildRequest: buildDocExtractRequest("deduction"),
    onExtracted: (res, { setStatus }) => {
      const ext = res.extraction || {};
      const list = Array.isArray(ext.suggested_deductions) ? ext.suggested_deductions : [];
      if (!list.length) {
        throw new Error(ext.notes || "No deduction details detected — try a clearer receipt/1098 or switch to Manual.");
      }
      const item = list[0];
      const filled = [];
      const catSel = $("ded-cat");
      if (item.category && Array.from(catSel.options).some((o) => o.value === item.category)) {
        catSel.value = item.category;
        filled.push(catSel);
      }
      if (item.label) {
        $("ded-label").value = item.label;
        filled.push($("ded-label"));
      }
      const recipient = item.recipient || ext.issuer || "";
      if (recipient) {
        $("ded-recipient").value = recipient;
        filled.push($("ded-recipient"));
      }
      if (item.amount_usd !== undefined && item.amount_usd !== null) {
        $("ded-amount").value = String(item.amount_usd);
        filled.push($("ded-amount"));
      }
      if (item.cost_basis_usd !== undefined && item.cost_basis_usd !== null) {
        $("ded-basis").value = String(item.cost_basis_usd);
        filled.push($("ded-basis"));
      } else {
        $("ded-basis").value = "";
      }
      $("ded-date").value = item.event_date || "";
      if (item.event_date) filled.push($("ded-date"));
      $("ded-verified").checked = item.receipt_verified !== false;
      const memo = item.memo || ext.notes || "";
      $("ded-memo").value = memo;
      if (memo) filled.push($("ded-memo"));

      const piiCount = Object.values(ext.pii_redactions || {}).reduce((acc, n) => acc + Number(n || 0), 0);
      const piiSuffix = piiCount > 0 ? " (PII scrubbed locally)" : "";
      const banner = list.length > 1
        ? `Autofilled 1st of ${list.length} deductions${piiSuffix} — review & save`
        : `Autofilled${piiSuffix} — review & save`;
      setStatus(banner, { tone: "ok" });
      return filled;
    },
  });

  autofillControllers.payment = attachAutofillPane($("payment-dialog"), {
    endpoint: "/api/documents/extract",
    buildRequest: buildDocExtractRequest("payment"),
    onExtracted: (res, { setStatus }) => {
      const ext = res.extraction || {};
      const list = Array.isArray(ext.suggested_payments) ? ext.suggested_payments : [];
      if (!list.length) {
        throw new Error(ext.notes || "No payment confirmation detected — try clearer text/screenshot or switch to Manual.");
      }
      const item = list[0];
      const filled = [];
      const yr = String(item.tax_year || ext.tax_year || state.taxYear);
      const yrSel = $("pay-year");
      if (!Array.from(yrSel.options).some((o) => o.value === yr)) {
        const opt = document.createElement("option");
        opt.value = yr;
        opt.textContent = `${yr} Tax Year`;
        yrSel.prepend(opt);
      }
      yrSel.value = yr;
      filled.push(yrSel);
      const jurSel = $("pay-jur");
      if (item.jurisdiction && Array.from(jurSel.options).some((o) => o.value === item.jurisdiction)) {
        jurSel.value = item.jurisdiction;
        filled.push(jurSel);
      }
      const typeSel = $("pay-type");
      if (item.payment_type && Array.from(typeSel.options).some((o) => o.value === item.payment_type)) {
        typeSel.value = item.payment_type;
        filled.push(typeSel);
      }
      $("pay-date").value = item.pay_date || "";
      if (item.pay_date) filled.push($("pay-date"));
      if (item.amount_usd !== undefined && item.amount_usd !== null) {
        $("pay-amount").value = String(item.amount_usd);
        filled.push($("pay-amount"));
      }
      const memo = item.memo || ext.notes || "";
      $("pay-memo").value = memo;
      if (memo) filled.push($("pay-memo"));

      const banner = list.length > 1
        ? `Autofilled 1st of ${list.length} detected payments — review & save`
        : "Autofilled — review & save";
      setStatus(banner, { tone: "ok" });
      return filled;
    },
  });

  autofillControllers.entity = attachAutofillPane($("entity-dialog"), {
    endpoint: "/api/entities/extract",
    onExtracted: (res, { setStatus }) => {
      const f = res.fields || {};
      const filled = [];
      if (f.name) {
        $("ent-name").value = f.name;
        filled.push($("ent-name"));
      }
      const typeSel = $("ent-type");
      if (f.entity_type && Array.from(typeSel.options).some((o) => o.value === f.entity_type)) {
        typeSel.value = f.entity_type;
        filled.push(typeSel);
      }
      if (f.formation_state) {
        $("ent-state").value = f.formation_state;
        filled.push($("ent-state"));
      }
      const trSel = $("ent-treatment");
      if (f.tax_treatment && Array.from(trSel.options).some((o) => o.value === f.tax_treatment)) {
        trSel.value = f.tax_treatment;
        filled.push(trSel);
      }
      if (f.gross_revenue_usd !== undefined && f.gross_revenue_usd !== null) {
        $("ent-gross").value = String(f.gross_revenue_usd);
        filled.push($("ent-gross"));
      }
      if (f.expenses_usd !== undefined && f.expenses_usd !== null) {
        $("ent-exp").value = String(f.expenses_usd);
        filled.push($("ent-exp"));
      }
      const caSel = $("ent-ca568");
      if (f.ca_568_status && Array.from(caSel.options).some((o) => o.value === f.ca_568_status)) {
        caSel.value = f.ca_568_status;
        filled.push(caSel);
      }
      if (f.renewal_due_date) {
        $("ent-renewal").value = f.renewal_due_date;
        filled.push($("ent-renewal"));
      }
      if (typeof f.ca_nexus === "boolean") $("ent-ca-nexus").checked = f.ca_nexus;
      if (typeof f.ny_nexus === "boolean") $("ent-ny-nexus").checked = f.ny_nexus;
      if (f.notes) {
        $("ent-notes").value = f.notes;
        filled.push($("ent-notes"));
      }
      const warn = Array.isArray(res.warnings) && res.warnings.length ? ` (${res.warnings[0]})` : "";
      setStatus(`Autofilled side entity fields${warn} — review & save.`, { tone: "ok" });
      return filled;
    },
  });

  // Ctrl/Cmd+Enter inside any Autofill textarea triggers extraction immediately
  for (const [textId, key] of [
    ["inc-autofill-text", "income"],
    ["ded-autofill-text", "deduction"],
    ["pay-autofill-text", "payment"],
    ["ent-autofill-text", "entity"],
  ]) {
    $(textId)?.addEventListener("keydown", (e) => {
      if (e.isComposing || e.keyCode === 229) return;
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        autofillControllers[key]?.runExtract?.();
      }
    });
  }
}

function openPaymentModal(pay = null) {
  state.editingPaymentId = pay ? pay.id : null;
  $("payment-dialog-title").textContent = pay ? "Edit Tax Payment" : "Log Tax Payment";
  const yr = String(pay?.tax_year || state.taxYear);
  const yrSel = $("pay-year");
  if (!Array.from(yrSel.options).some((o) => o.value === yr)) {
    const opt = document.createElement("option");
    opt.value = yr;
    opt.textContent = `${yr} Tax Year`;
    yrSel.prepend(opt);
  }
  yrSel.value = yr;
  $("pay-jur").value = pay?.jurisdiction || "federal";
  $("pay-type").value = pay?.payment_type || "estimated_q1";
  $("pay-date").value = pay?.pay_date || "";
  $("pay-amount").value = pay ? String(pay.amount_usd) : "";
  $("pay-memo").value = pay?.memo || "";
  autofillControllers.payment?.reset();
  autofillControllers.payment?.open({ mode: pay ? "manual" : "autofill" });
  const focusEl = pay ? $("pay-amount") : $("pay-autofill-text");
  requestAnimationFrame(() => focusEl?.focus());
}

function openEntityModal(ent = null) {
  state.editingEntityId = ent ? ent.id : null;
  $("entity-dialog-title").textContent = ent ? `Edit ${ent.name}` : "Add Side Entity / Hobby LLC";
  $("ent-name").value = ent?.name || "";
  $("ent-type").value = ent?.entity_type || "single_member_llc";
  $("ent-state").value = ent?.formation_state || "CA";
  $("ent-treatment").value = ent?.tax_treatment || "hobby_unreported";
  $("ent-gross").value = String(ent?.gross_revenue_usd ?? 0);
  $("ent-exp").value = String(ent?.expenses_usd ?? 0);
  $("ent-ca568").value = ent?.ca_568_status || "pending";
  $("ent-renewal").value = ent?.renewal_due_date || "";
  $("ent-ca-nexus").checked = ent ? Boolean(ent.ca_nexus) : true;
  $("ent-ny-nexus").checked = ent ? Boolean(ent.ny_nexus) : false;
  $("ent-notes").value = ent?.notes || "";
  autofillControllers.entity?.reset();
  autofillControllers.entity?.open({ mode: ent ? "manual" : "autofill" });
  const focusEl = ent ? $("ent-name") : $("ent-autofill-text");
  requestAnimationFrame(() => focusEl?.focus());
}

async function handleDocumentUpload(file) {
  if (!file) return;
  const st = $("extract-status");
  st.textContent = `Extracting & scrubbing PII from ${file.name}…`;
  st.hidden = false;
  const fd = new FormData();
  fd.append("file", file);
  fd.append("tax_year", String(state.taxYear));
  try {
    const res = await api("/api/documents/extract", { method: "POST", body: fd });
    state.lastExtraction = res.extraction;
    st.textContent = `Parsed ${res.extraction.form_type} (${res.extraction.extractor_mode}) — raw file purged.`;
    renderExtractionPreview(res.extraction);
    await loadOverview();
  } catch (err) {
    st.textContent = `Extraction error: ${err.message}`;
    showToast(err.message, { tone: "danger" });
  }
}

function renderExtractionPreview(ext) {
  const card = $("extract-review-card");
  card.hidden = false;
  $("extract-review-title").textContent = `${ext.form_type} — ${ext.issuer}`;
  const reds = Object.entries(ext.pii_redactions || {}).map(([k, v]) => `${v} ${k}`);
  $("extract-redactions-meta").textContent =
    `Mode: ${ext.extractor_mode} · Raw file purged` +
    (reds.length ? ` · PII scrubbed locally: ${reds.join(", ")}` : " · Zero raw PII detected");

  const isPriorReturn = ["Prior-1040", "CA-540", "NY-IT-201"].includes(ext.form_type) || Boolean(ext.prior_return_summary);
  const priorPanel = $("extract-prior-panel");
  priorPanel.hidden = !isPriorReturn;

  const importBtnSpan = $("extract-import-btn").querySelector("span") || $("extract-import-btn");
  if (isPriorReturn) {
    const prs = ext.prior_return_summary || {};
    const yr = String(prs.return_year || ext.tax_year || (state.taxYear - 1));
    const yrSel = $("ext-return-year");
    if (!Array.from(yrSel.options).some((o) => o.value === yr)) {
      const opt = document.createElement("option");
      opt.value = yr;
      opt.textContent = yr;
      yrSel.prepend(opt);
    }
    yrSel.value = yr;
    $("ext-fed-agi").value = prs.fed_agi_usd ?? "";
    $("ext-fed-tax").value = prs.fed_total_tax_usd ?? "";
    $("ext-ca-tax").value = prs.ca_total_tax_usd ?? "";
    $("ext-ny-tax").value = prs.ny_total_tax_usd ?? "";
    $("ext-cap-cf").value = prs.capital_loss_carryforward_usd ?? 0;
    $("ext-char-cf").value = prs.charitable_carryforward_usd ?? 0;
    const stateOnly = ["CA-540", "NY-IT-201"].includes(ext.form_type) && !(ext.suggested_income || []).length;
    $("ext-replace-year").checked = !stateOnly;
    $("ext-seed-next").checked = true;
    importBtnSpan.textContent = `Import ${yr} Return & Seed ${Number(yr) + 1}`;
  } else {
    importBtnSpan.textContent = "Import Suggested Lines";
  }

  const body = $("extract-review-body");
  body.replaceChildren();
  const inc = ext.suggested_income || [];
  const deds = ext.suggested_deductions || [];
  const pays = ext.suggested_payments || [];
  if (!inc.length && !deds.length && !pays.length && !isPriorReturn) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = ext.notes || "Form logged in checklist. No numeric boxes auto-detected — add lines manually if needed.";
    body.append(p);
    $("extract-import-btn").hidden = true;
    return;
  }
  $("extract-import-btn").hidden = false;
  for (const i of inc) {
    const div = document.createElement("div");
    div.className = "meta-inline num";
    div.textContent = `+ Income [${INCOME_LABELS[i.category] || i.category}] ${i.label}: ${fmtUsd(i.amount_usd)}`;
    body.append(div);
  }
  for (const d of deds) {
    const div = document.createElement("div");
    div.className = "meta-inline num";
    div.textContent = `+ Deduction [${DEDUCTION_LABELS[d.category] || d.category}] ${d.label}: ${fmtUsd(d.amount_usd)}`;
    body.append(div);
  }
  for (const p of pays) {
    const div = document.createElement("div");
    div.className = "meta-inline num";
    const pYr = p.tax_year || ext.tax_year || state.taxYear;
    const pJur = PAYMENT_JUR_LABELS[p.jurisdiction] || String(p.jurisdiction || "").toUpperCase();
    const pType = PAYMENT_TYPE_LABELS[p.payment_type] || p.payment_type || "Estimated";
    div.textContent = `+ Payment [${pYr} · ${pJur} · ${pType}] ${fmtUsd(p.amount_usd)}${p.pay_date ? ` on ${p.pay_date}` : ""}${p.memo ? ` — ${p.memo}` : ""}`;
    body.append(div);
  }
}

// ── AI Tax Advisor (Attachments, Threads, Canonical SSE & 5-State Proposals) ─

function renderPendingChatAttachments() {
  const wrap = $("advisor-pending-attachments");
  if (!wrap) return;
  wrap.replaceChildren();
  wrap.hidden = state.pendingChatAttachments.length === 0;
  for (const att of state.pendingChatAttachments) {
    const chip = document.createElement("span");
    chip.className = "file-chip";
    const thumb = document.createElement("img");
    thumb.className = "file-chip-thumb";
    thumb.src = att.url;
    thumb.alt = "";
    const lbl = document.createElement("span");
    lbl.className = "file-chip-name";
    lbl.textContent = att.filename;
    lbl.title = att.filename;
    const rm = document.createElement("button");
    rm.type = "button";
    rm.className = "btn-chip-close btn-icon-danger";
    rm.append(tbIcon("close", "sm"));
    rm.setAttribute("aria-label", `Remove ${att.filename}`);
    rm.addEventListener("click", () => {
      state.pendingChatAttachments = state.pendingChatAttachments.filter((a) => a.filename !== att.filename);
      renderPendingChatAttachments();
      fetch(`/api/chat/attachments/${encodeURIComponent(att.filename)}`, {
        method: "DELETE",
        credentials: "same-origin",
      }).catch(() => {});
    });
    chip.append(thumb, lbl, rm);
    wrap.append(chip);
  }
}

async function uploadChatAttachments(fileList) {
  const rawFiles = Array.from(fileList || []).filter(Boolean);
  if (!rawFiles.length) return;

  const images = [];
  let sawPdf = false;
  for (let i = 0; i < rawFiles.length; i += 1) {
    const f = rawFiles[i];
    const name = String(f.name || "");
    const type = String(f.type || "").toLowerCase();
    if (type === "application/pdf" || /\.pdf$/i.test(name)) {
      sawPdf = true;
      continue;
    }
    if (!type.startsWith("image/") && !/\.(?:png|jpe?g|webp|gif|heic|heif)$/i.test(name)) {
      continue;
    }
    const genericRe = /^(?:image|photo|img|screenshot|blob|pasted[-_ ]?(?:image|screenshot)?)[-_ ]*\d*$/i;
    const stem = name.replace(/\.[^.]+$/, "");
    let finalFile = f;
    if (!name || genericRe.test(stem)) {
      const ext = type === "image/jpeg" ? "jpg" : type === "image/webp" ? "webp" : type === "image/gif" ? "gif" : "png";
      const ts = new Date().toISOString().replace(/[-:T.Z]/g, "").slice(0, 14);
      finalFile = new File([f], `pasted-screenshot-${ts}${i > 0 ? `-${i + 1}` : ""}.${ext}`, { type: type || "image/png" });
    }
    images.push(finalFile);
  }

  if (sawPdf && !images.length) {
    showToast("Drop PDFs in the Documents tab so SSNs & account numbers are scrubbed locally first.");
    return;
  }
  if (!images.length) {
    showToast("Paste or attach an image screenshot (PNG, JPEG, WebP, GIF).", { tone: "danger" });
    return;
  }
  if (state.pendingChatAttachments.length + images.length > 8) {
    showToast("Attach up to 8 screenshots per message.", { tone: "danger" });
    return;
  }

  const st = $("advisor-status");
  if (st) st.textContent = `Uploading ${images.length} image${images.length === 1 ? "" : "s"}…`;
  try {
    const fd = new FormData();
    for (const img of images) fd.append("files", img, img.name);
    const res = await api("/api/chat/attachments", { method: "POST", body: fd });
    for (const att of res.attachments || []) {
      if (!state.pendingChatAttachments.some((x) => x.filename === att.filename)) {
        state.pendingChatAttachments.push({ filename: att.filename, url: att.url });
      }
    }
    renderPendingChatAttachments();
    if (sawPdf) {
      showToast("Attached screenshot(s). Drop PDFs in Documents for local PII scrubbing.");
    }
    $("advisor-input")?.focus();
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  } finally {
    if (st && !state.streaming) st.textContent = "";
  }
}

async function loadAdvisorThreads() {
  if (state._threadsInFlight) return state._threadsInFlight;
  state._threadsInFlight = (async () => {
    try {
      const res = await api("/api/chat/threads");
      state.threads = res.threads || [];
      if (!state.activeThreadId || !state.threads.some((t) => t.id === state.activeThreadId)) {
        state.activeThreadId = state.threads[0]?.id || "";
      }
      renderThreadSelect();
      if (state.activeThreadId) await loadActiveThreadMessages();
    } finally {
      state._threadsInFlight = null;
    }
  })();
  return state._threadsInFlight;
}

function renderThreadSelect() {
  const sel = $("chat-thread-select");
  sel.replaceChildren();
  for (const t of state.threads) {
    const opt = document.createElement("option");
    opt.value = t.id;
    opt.textContent = t.title || "Tax Advisor";
    if (t.id === state.activeThreadId) opt.selected = true;
    sel.append(opt);
  }
  $("chat-delete-thread-btn").hidden = state.threads.length <= 1;
}

async function loadActiveThreadMessages() {
  if (!state.activeThreadId) return;
  const res = await api(`/api/chat/threads/${state.activeThreadId}`);
  renderAdvisorMessages(res.messages || []);
}

function renderAdvisorMessages(messages) {
  const box = $("advisor-messages");
  box.replaceChildren();
  if (!messages.length) {
    const empty = document.createElement("div");
    empty.className = "advisor-empty";
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "Ask exact Federal + CA + NY/NYC tax questions. Only PII-free structured numbers are shared with the sandbox.";
    const qp = document.createElement("div");
    qp.className = "quick-prompts";
    const prompts = [
      "Should I bunch 3 years of DAF stock donations in 2026 (CA) or wait until 2027 (NYC)?",
      "Check my 2026 SALT $505k phase-down cliff and 0.5% charitable floor impact.",
      "Walk through my CA → NYC move checklist, NYC Pied-à-Terre exemption, and CA Form 568 LLC exit.",
      "How much LTCG can I realize before moving to NYC vs. after?",
    ];
    for (const text of prompts) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "quick-prompt-btn";
      b.textContent = text;
      b.addEventListener("click", () => sendAdvisorMessage(text));
      qp.append(b);
    }
    empty.append(p, qp);
    box.append(empty);
    return;
  }

  let lastUserMsg = "";
  for (let i = 0; i < messages.length; i += 1) {
    const msg = messages[i];
    if (msg.role === "user" && msg.content) lastUserMsg = msg.content;
    const isLastAssistant = msg.role === "assistant" && i === messages.length - 1;
    box.append(buildMessageEl(msg, { retryText: isLastAssistant ? lastUserMsg : "" }));
  }
  box.scrollTop = box.scrollHeight;
}

function buildToolTraceDetails(steps, { open = false } = {}) {
  const det = document.createElement("details");
  det.className = "tb-tool-trace";
  if (open) det.open = true;
  const sum = document.createElement("summary");
  sum.textContent = `Checked ${steps.length} tool step${steps.length === 1 ? "" : "s"}`;
  const body = document.createElement("div");
  body.className = "tb-tool-body";
  for (const s of steps) {
    const line = document.createElement("div");
    line.textContent = `${s.tool || "tool"}${s.detail ? `: ${s.detail}` : ""}`;
    body.append(line);
  }
  det.append(sum, body);
  return det;
}

function buildMessageEl(msg, { retryText = "" } = {}) {
  const wrap = document.createElement("div");
  wrap.className = `chat-msg ${msg.role === "user" ? "chat-msg-user" : "chat-msg-assistant"}`;

  if (msg.role === "user") {
    if (Array.isArray(msg.attachments) && msg.attachments.length) {
      const attWrap = document.createElement("div");
      attWrap.className = "msg-attachments";
      for (const name of msg.attachments) {
        const url = `/api/chat/attachments/${encodeURIComponent(name)}`;
        const link = document.createElement("a");
        link.className = "msg-attachment-link";
        link.href = url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.title = `Open ${name}`;
        const img = document.createElement("img");
        img.className = "msg-attachment-thumb";
        img.src = url;
        img.alt = name;
        link.append(img);
        attWrap.append(link);
      }
      wrap.append(attWrap);
    }
    if (msg.content) {
      const p = document.createElement("div");
      p.textContent = msg.content;
      wrap.append(p);
    }
    return wrap;
  }

  if (msg.steps?.length) {
    wrap.append(buildToolTraceDetails(msg.steps, { open: false }));
  }

  const body = document.createElement("div");
  body.className = "chat-md";
  const sanitized = sanitizeStreamingProposals(msg.content || "", "tax-proposal", { isFinal: true });
  renderMarkdown(body, sanitized.text);
  wrap.append(body);

  for (const rawBad of sanitized.malformedBlocks || []) {
    wrap.append(renderProposalCard({ state: "malformed", malformedRaw: rawBad }));
  }

  if (msg.proposals?.length) {
    wrap.append(buildProposalsStack(msg.proposals));
  }

  const modelLabel = [msg.model, msg.duration_seconds ? `${Number(msg.duration_seconds).toFixed(1)}s` : ""]
    .filter(Boolean)
    .join(" · ");
  wrap.append(
    renderTurnFooter({
      text: sanitized.text,
      model: modelLabel,
      onRetry: retryText ? () => sendAdvisorMessage(retryText) : null,
    }),
  );

  return wrap;
}

function buildProposalsStack(proposals) {
  const stack = document.createElement("div");
  stack.className = "proposals-stack";
  const pending = proposals.filter((p) => (p.status || "pending") === "pending");

  if (pending.length > 1) {
    const batchBar = renderProposalBatchBar(pending.length, {
      onApplyAll: async () => {
        try {
          const res = await api("/api/advisor/proposals/batch-apply", {
            method: "POST",
            body: {
              proposal_ids: pending.map((p) => p.id),
              tax_year: state.taxYear,
            },
          });
          await loadOverview().catch(() => {});
          await loadActiveThreadMessages().catch(() => {});
          const appliedCount = res.count || (res.applied || []).length;
          const failCount = (res.failed || []).length;
          if (failCount === 0) {
            showToast(`Applied ${appliedCount} proposal${appliedCount === 1 ? "" : "s"}.`, { tone: "ok" });
          } else {
            showToast(`Applied ${appliedCount} of ${pending.length} (${failCount} failed).`, { tone: "danger" });
          }
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      },
      onDismissAll: async () => {
        try {
          await api("/api/advisor/proposals/dismiss", {
            method: "POST",
            body: { proposal_ids: pending.map((p) => p.id) },
          });
          await loadActiveThreadMessages();
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      },
    });
    stack.append(batchBar);
  }

  for (const prop of proposals) {
    const card = renderProposalCard(prop, {
      undoWindowMs: 10000,
      onApply: async (p) => {
        const res = await api("/api/advisor/apply-proposal", {
          method: "POST",
          body: { proposal_id: p.id, tax_year: state.taxYear },
        });
        if (res.proposal) Object.assign(p, res.proposal);
        await loadOverview();
        showToast(res.detail || res.summary || "Applied proposal.", { tone: "ok" });
      },
      onDismiss: async (p) => {
        const res = await api("/api/advisor/proposals/dismiss", {
          method: "POST",
          body: { proposal_id: p.id },
        });
        if (res.proposal) Object.assign(p, res.proposal);
      },
      onUndo: async (p) => {
        const res = await api(`/api/advisor/proposals/${p.id}/undo?tax_year=${state.taxYear}`, {
          method: "POST",
        });
        if (res.proposal) Object.assign(p, res.proposal);
        await loadOverview();
        showToast(res.detail || res.summary || "Undid proposal.", { tone: "ok" });
      },
    });
    stack.append(card);
  }
  return stack;
}

async function openAdvisorWithPrompt(promptText) {
  advisorDrawer?.setOpen(true);
  await loadAdvisorThreads();
  await sendAdvisorMessage(promptText);
}

async function sendAdvisorMessage(overrideText = "") {
  if (state.streaming) return;
  const input = $("advisor-input");
  const text = (overrideText || input.value).trim();
  const sentAttachments = overrideText ? [] : state.pendingChatAttachments.map((a) => a.filename);
  if (!text && !sentAttachments.length) return;
  if (!overrideText) {
    input.value = "";
    state.pendingChatAttachments = [];
    renderPendingChatAttachments();
  }

  state.streaming = true;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").hidden = false;
  $("advisor-status").textContent = "Running…";

  const box = $("advisor-messages");
  box.querySelector(".advisor-empty")?.remove();
  box.append(buildMessageEl({ role: "user", content: text, attachments: sentAttachments }));

  const liveEl = document.createElement("div");
  liveEl.className = "chat-msg chat-msg-assistant";
  const liveAct = document.createElement("div");
  const liveTraceSlot = document.createElement("div");
  const liveBody = document.createElement("div");
  liveBody.className = "chat-md";
  liveEl.append(liveAct, liveTraceSlot, liveBody);
  box.append(liveEl);

  const autoScroll = initChatAutoScroll(box);
  autoScroll.scrollToBottom(true);

  const startedAt = performance.now();
  let activityHandle = renderLiveActivity(liveAct, {
    text: "Analyzing tax state…",
    startedAt,
    active: true,
  });

  const liveSteps = [];
  let traceDetails = null;
  let proseStarted = false;
  let lastRender = 0;
  let pendingRender = null;
  let latestRaw = "";

  const updateTrace = () => {
    if (!liveSteps.length) return;
    if (!traceDetails) {
      traceDetails = buildToolTraceDetails(liveSteps, { open: !proseStarted });
      liveTraceSlot.replaceChildren(traceDetails);
    } else {
      const sum = traceDetails.querySelector("summary");
      if (sum) sum.textContent = `Checked ${liveSteps.length} tool step${liveSteps.length === 1 ? "" : "s"}`;
      const body = traceDetails.querySelector(".tb-tool-body");
      if (body) {
        body.replaceChildren();
        for (const s of liveSteps) {
          const line = document.createElement("div");
          line.textContent = `${s.tool || "tool"}${s.detail ? `: ${s.detail}` : ""}`;
          body.append(line);
        }
      }
    }
  };

  const paintLive = () => {
    const sanitized = sanitizeStreamingProposals(latestRaw, "tax-proposal", { isFinal: false });
    if (sanitized.text.trim() && !proseStarted) {
      proseStarted = true;
      // Auto-collapse live tool trace once assistant prose begins arriving
      if (traceDetails && traceDetails.open) traceDetails.open = false;
    }
    renderMarkdown(liveBody, sanitized.text);
    syncPendingProposalPlaceholder(liveEl, sanitized);
    autoScroll.scrollToBottom();
  };

  try {
    const resp = await fetch("/api/chat/stream", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: text,
        thread_id: state.activeThreadId,
        tax_year: state.taxYear,
        attachments: sentAttachments,
        context: { active_tab: state.activeTab },
      }),
    });
    if (!resp.ok) {
      const errData = await resp.json().catch(() => ({}));
      throw new Error(errData.detail || `HTTP ${resp.status}`);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const parts = buf.split("\n\n");
      buf = parts.pop() || "";
      for (const chunk of parts) {
        const lines = chunk.split("\n");
        let evType = "";
        let dataStr = "";
        for (const l of lines) {
          if (l.startsWith("event:")) evType = l.slice(6).trim();
          else if (l.startsWith("data:")) dataStr += l.slice(5).trim();
        }
        if (!dataStr) continue;
        const payload = JSON.parse(dataStr);

        if ((evType === "status" || evType === "meta") && payload.thread_id) {
          state.activeThreadId = payload.thread_id;
          if (payload.status === "cancelled") {
            throw new Error("Advisor turn cancelled.");
          }
        } else if (evType === "tool_start" || evType === "tool_end" || evType === "step") {
          const step = payload.step || payload;
          const idx = typeof step.index === "number" ? step.index : liveSteps.length;
          liveSteps[idx] = step;
          updateTrace();
          const toolLabel = `${step.tool || "tool"}${step.detail ? `: ${String(step.detail).slice(0, 56)}` : ""}`;
          activityHandle = renderLiveActivity(liveAct, { text: toolLabel, startedAt, active: true });
          autoScroll.scrollToBottom();
        } else if (evType === "proposal_building") {
          syncPendingProposalPlaceholder(liveEl, {
            buildingProposal: Boolean(payload.building),
            pendingCount: Number(payload.count || 1),
            titles: Array.isArray(payload.titles) ? payload.titles : [],
          });
          autoScroll.scrollToBottom();
        } else if (evType === "text_delta" || evType === "delta") {
          if (evType === "text_delta") {
            latestRaw += String(payload.text || "");
          } else {
            latestRaw = String(payload.content || "");
          }
          const now = performance.now();
          if (now - lastRender >= 65) {
            lastRender = now;
            paintLive();
          } else if (!pendingRender) {
            pendingRender = window.setTimeout(() => {
              pendingRender = null;
              lastRender = performance.now();
              paintLive();
            }, 65);
          }
        } else if (evType === "error") {
          throw new Error(payload.error || payload.message || "Advisor turn failed.");
        } else if (evType === "done") {
          if (pendingRender) {
            window.clearTimeout(pendingRender);
            pendingRender = null;
          }
          activityHandle.stop();
          const finalMsg = payload.message || {
            role: "assistant",
            content: payload.clean_text || payload.content || latestRaw,
            model: payload.model || "",
            duration_seconds: payload.duration_seconds || 0,
            steps: liveSteps,
            proposals: payload.proposals || [],
          };
          liveEl.replaceWith(buildMessageEl(finalMsg, { retryText: text }));
          await loadAdvisorThreads();
        }
      }
    }
  } catch (err) {
    activityHandle.stop();
    liveEl.replaceChildren();
    const p = document.createElement("p");
    p.className = "text-danger";
    p.textContent = err.message;
    liveEl.append(p);
  } finally {
    activityHandle.stop();
    renderLiveActivity(liveAct, { active: false });
    if (pendingRender) window.clearTimeout(pendingRender);
    autoScroll.destroy();
    state.streaming = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
    $("advisor-status").textContent = "";
  }
}

// ── Event Wiring & Boot ──────────────────────────────────────────────────────

function bindEvents() {
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      await api("/api/auth/dev-login", { method: "POST", body: {} });
      const bootData = await fetchBootstrap();
      if (bootData.authenticated) {
        applyBootstrap(bootData);
        await enterApp();
      } else {
        showAuthGate("Dev login failed.");
      }
    } catch (err) {
      showAuthGate(err.message);
    }
  });

  const suiteMenu = $("suite-menu");
  suiteMenu?.addEventListener("tb-shortcuts", () => shortcutsCtrl?.open?.());
  suiteMenu?.addEventListener("tb-logout", async () => {
    flushPendingUndoCommits({ keepalive: true });
    state.pendingChatAttachments = [];
    renderPendingChatAttachments();
    await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" }).catch(() => {});
    await purgeOnSignOut({ dataCachePrefix: "tax-data-" });
    showAuthGate();
  });

  $("tax-year-select").addEventListener("change", async (e) => {
    state.taxYear = Number(e.target.value) || 2026;
    syncHash();
    await loadOverview();
  });

  for (const t of VALID_TABS) {
    $(`tab-btn-${t}`)?.addEventListener("click", () => setActiveTab(t));
  }

  // Sync Bridges
  const runSync = async (source = "all") => {
    try {
      const res = await api("/api/bridges/sync", { method: "POST", body: { tax_year: state.taxYear, source } });
      state.data = res.state;
      renderAll();
      const s = res.summary;
      const prevNote = s.prior_year_spending_payments ? ` (+${s.prior_year_spending_payments} in ${state.taxYear - 1})` : "";
      const llcNote = s.llc_synced ? ", LLC synced" : "";
      showToast(`Synced Suite: ${s.giving_items} giving, ${s.spending_payments} payments${prevNote}${llcNote}, ${s.expected_docs_added} expected forms.`, { tone: "ok" });
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  };
  $("sync-bridges-btn").addEventListener("click", () => runSync("all"));
  $("sync-bridges-card-btn").addEventListener("click", () => runSync("all"));
  $("sync-giving-btn").addEventListener("click", () => runSync("giving"));
  $("sync-llc-btn").addEventListener("click", () => runSync("spending"));

  // Sample Seed / Clear
  $("seed-demo-btn").addEventListener("click", async () => {
    state.data = await api("/api/demo/seed", { method: "POST" });
    state.taxYear = 2026;
    syncHash();
    renderAll();
    showToast("Loaded 2026 (CA) + 2027 (CA → NYC) synthetic sample data.", { tone: "ok" });
  });
  $("clear-sample-btn").addEventListener("click", async () => {
    const ok = await confirmDialog({
      title: "Clear Sample Data",
      message: "Remove synthetic sample items while keeping any real data you entered?",
      confirmLabel: "Clear Sample",
      danger: true,
    });
    if (ok) {
      state.data = await api("/api/data/clear", { method: "POST", body: { scope: "sample" } });
      renderAll();
      showToast("Sample data cleared.");
    }
  });

  // Wire shared [Robot Autofill | Manual] modal controllers (Income, Deduction, Payment, Side Entity)
  wireAutofillModals();

  // Income Modal
  const openIncome = () => {
    $("income-form").reset();
    autofillControllers.income?.reset();
    autofillControllers.income?.open({ mode: "autofill" });
    requestAnimationFrame(() => $("inc-autofill-text")?.focus());
  };
  $("add-income-btn").addEventListener("click", openIncome);
  $("empty-add-income-btn").addEventListener("click", openIncome);
  $("income-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await api("/api/income", {
      method: "POST",
      body: {
        tax_year: state.taxYear,
        category: $("inc-cat").value,
        label: $("inc-label").value.trim(),
        payer: $("inc-payer").value.trim(),
        amount_usd: Number($("inc-amount").value || 0),
        state_source: $("inc-state-src").value,
        event_date: $("inc-date").value,
        fed_withheld_usd: Number($("inc-fed-wh").value || 0),
        ca_withheld_usd: Number($("inc-ca-wh").value || 0),
        ny_withheld_usd: Number($("inc-ny-wh").value || 0),
        nyc_withheld_usd: Number($("inc-nyc-wh").value || 0),
        memo: $("inc-memo").value.trim(),
      },
    });
    closeDialog($("income-dialog"));
    await loadOverview();
    showToast("Income item saved.", { tone: "ok" });
  });

  // Deduction Modal
  $("add-deduction-btn").addEventListener("click", () => {
    $("deduction-form").reset();
    autofillControllers.deduction?.reset();
    autofillControllers.deduction?.open({ mode: "autofill" });
    requestAnimationFrame(() => $("ded-autofill-text")?.focus());
  });
  $("deduction-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const basisRaw = $("ded-basis").value;
    await api("/api/deductions", {
      method: "POST",
      body: {
        tax_year: state.taxYear,
        category: $("ded-cat").value,
        label: $("ded-label").value.trim(),
        recipient: $("ded-recipient").value.trim(),
        amount_usd: Number($("ded-amount").value || 0),
        cost_basis_usd: basisRaw === "" ? null : Number(basisRaw),
        event_date: $("ded-date").value,
        receipt_verified: $("ded-verified").checked,
        memo: $("ded-memo").value.trim(),
      },
    });
    closeDialog($("deduction-dialog"));
    await loadOverview();
    showToast("Deduction saved.", { tone: "ok" });
  });

  // Payment Modal (Add + Edit / Reassign Year)
  $("add-payment-btn").addEventListener("click", () => openPaymentModal(null));
  $("payment-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const targetYr = Number($("pay-year").value || state.taxYear);
    const payload = {
      tax_year: targetYr,
      jurisdiction: $("pay-jur").value,
      payment_type: $("pay-type").value,
      pay_date: $("pay-date").value,
      amount_usd: Number($("pay-amount").value || 0),
      memo: $("pay-memo").value.trim(),
    };
    if (state.editingPaymentId) {
      const res = await api(`/api/payments/${state.editingPaymentId}?active_tax_year=${state.taxYear}`, {
        method: "PATCH",
        body: payload,
      });
      state.data = res.state;
      renderAll();
      closeDialog($("payment-dialog"));
      showToast(targetYr !== state.taxYear ? `Payment moved to ${targetYr}.` : "Tax payment updated.", { tone: "ok" });
    } else {
      await api("/api/payments", { method: "POST", body: payload });
      closeDialog($("payment-dialog"));
      await loadOverview();
      showToast(targetYr !== state.taxYear ? `Tax payment logged under ${targetYr}.` : "Tax payment logged.", { tone: "ok" });
    }
  });

  // Expected Document Modal + Dropzone
  $("add-doc-btn").addEventListener("click", () => {
    $("doc-form").reset();
    openDialog($("doc-dialog"));
  });
  $("doc-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await api("/api/documents", {
      method: "POST",
      body: {
        tax_year: state.taxYear,
        form_type: $("doc-type").value,
        issuer: $("doc-issuer").value.trim(),
        account_mask: $("doc-mask").value.trim(),
        status: "expected",
        notes: $("doc-notes").value.trim(),
      },
    });
    closeDialog($("doc-dialog"));
    await loadOverview();
  });

  const dz = $("doc-dropzone");
  dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("drag-over"); });
  dz.addEventListener("dragleave", () => dz.classList.remove("drag-over"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("drag-over");
    const file = e.dataTransfer?.files?.[0];
    if (file) handleDocumentUpload(file);
  });
  $("doc-file-input").addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (file) handleDocumentUpload(file);
  });
  $("extract-dismiss-btn").addEventListener("click", () => {
    $("extract-review-card").hidden = true;
    state.lastExtraction = null;
  });
  $("extract-import-btn").addEventListener("click", async () => {
    const ext = state.lastExtraction;
    if (!ext) return;
    const isPriorReturn = ["Prior-1040", "CA-540", "NY-IT-201"].includes(ext.form_type) || Boolean(ext.prior_return_summary);
    if (isPriorReturn) {
      const numOrNull = (id) => ($(id).value === "" ? null : Number($(id).value));
      const retYr = Number($("ext-return-year").value || (state.taxYear - 1));
      const res = await api("/api/documents/import-prior-return", {
        method: "POST",
        body: {
          return_year: retYr,
          active_tax_year: state.taxYear,
          form_type: ext.form_type,
          filing_status: ext.prior_return_summary?.filing_status || null,
          replace_existing_year_items: $("ext-replace-year").checked,
          seed_next_year_safe_harbor: $("ext-seed-next").checked,
          prior_return_summary: {
            ...(ext.prior_return_summary || {}),
            return_year: retYr,
            fed_agi_usd: numOrNull("ext-fed-agi"),
            fed_total_tax_usd: numOrNull("ext-fed-tax"),
            ca_total_tax_usd: numOrNull("ext-ca-tax"),
            ny_total_tax_usd: numOrNull("ext-ny-tax"),
            capital_loss_carryforward_usd: Number($("ext-cap-cf").value || 0),
            charitable_carryforward_usd: Number($("ext-char-cf").value || 0),
          },
          suggested_income: ext.suggested_income || [],
          suggested_deductions: ext.suggested_deductions || [],
          suggested_payments: ext.suggested_payments || [],
        },
      });
      $("extract-review-card").hidden = true;
      state.lastExtraction = null;
      state.data = res.state;
      renderAll();
      const imp = res.imported;
      showToast(
        `Imported ${imp.return_year} return (${imp.income_added} income, ${imp.deductions_added} deductions)` +
        (imp.seeded_next_year ? ` and seeded ${imp.seeded_next_year} safe harbor.` : "."),
        { tone: "ok" },
      );
      return;
    }

    let incAdded = 0;
    let dedAdded = 0;
    let payAdded = 0;
    const payYears = new Set();
    for (const i of ext.suggested_income || []) {
      await api("/api/income", { method: "POST", body: { tax_year: state.taxYear, ...i } });
      incAdded += 1;
    }
    for (const d of ext.suggested_deductions || []) {
      await api("/api/deductions", { method: "POST", body: { tax_year: state.taxYear, ...d } });
      dedAdded += 1;
    }
    for (const p of ext.suggested_payments || []) {
      const pYr = Number(p.tax_year || ext.tax_year || state.taxYear);
      await api("/api/payments", { method: "POST", body: { ...p, tax_year: pYr } });
      payAdded += 1;
      payYears.add(pYr);
    }
    $("extract-review-card").hidden = true;
    state.lastExtraction = null;
    await loadOverview();
    const parts = [];
    if (incAdded) parts.push(`${incAdded} income`);
    if (dedAdded) parts.push(`${dedAdded} deduction`);
    if (payAdded) parts.push(`${payAdded} payment${payAdded === 1 ? "" : "s"} (${Array.from(payYears).sort().join(", ")})`);
    showToast(parts.length ? `Imported ${parts.join(", ")}.` : "Imported extracted form lines.", { tone: "ok" });
  });

  // Profile Save
  $("profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    state.data = await api(`/api/profile/${state.taxYear}`, {
      method: "PATCH",
      body: {
        filing_status: $("prof-status").value,
        residency_mode: $("prof-residency").value,
        move_date: $("prof-move-date").value,
        nyc_resident: $("prof-nyc-resident").checked,
        ca_days: Number($("prof-ca-days").value || 0),
        ny_days: Number($("prof-ny-days").value || 0),
        prior_year_fed_agi: Number($("prof-prior-agi").value || 0),
        prior_year_fed_tax: Number($("prof-prior-fed").value || 0),
        prior_year_ca_tax: Number($("prof-prior-ca").value || 0),
        prior_year_ny_tax: Number($("prof-prior-ny").value || 0),
        capital_loss_carryforward_usd: Number($("prof-cap-cf").value || 0),
        charitable_carryforward_usd: Number($("prof-char-cf").value || 0),
        nyc_pied_a_terre_enabled: $("prof-pied-enabled").checked,
        nyc_property_class: $("prof-pied-class").value,
        nyc_dof_market_value_usd: Number($("prof-pied-val").value || 0),
        nyc_exempt_reason: $("prof-pied-exempt").value,
        tax_notes: $("prof-notes").value,
      },
    });
    renderAll();
    showToast("Tax profile updated.", { tone: "ok" });
  });

  // Checklist Modal
  $("add-checklist-btn").addEventListener("click", () => openChecklistModal(null));
  $("checklist-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      title: $("chk-title").value.trim(),
      due_date: $("chk-due").value,
      category: $("chk-cat").value,
      detail: $("chk-detail").value.trim(),
      notes: $("chk-notes").value.trim(),
    };
    if (state.editingChecklistId) {
      await api(`/api/move-checklist/${state.editingChecklistId}`, { method: "PATCH", body: payload });
      showToast("Checklist task updated.", { tone: "ok" });
    } else {
      await api("/api/move-checklist", { method: "POST", body: payload });
      showToast("Checklist task added.", { tone: "ok" });
    }
    closeDialog($("checklist-dialog"));
    await loadOverview();
  });

  // Side Entity Modal
  $("add-entity-btn").addEventListener("click", () => openEntityModal(null));
  $("entity-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = {
      name: $("ent-name").value.trim(),
      entity_type: $("ent-type").value,
      formation_state: $("ent-state").value.trim() || "CA",
      tax_treatment: $("ent-treatment").value,
      gross_revenue_usd: Number($("ent-gross").value || 0),
      expenses_usd: Number($("ent-exp").value || 0),
      ca_568_status: $("ent-ca568").value,
      renewal_due_date: $("ent-renewal").value,
      ca_nexus: $("ent-ca-nexus").checked,
      ny_nexus: $("ent-ny-nexus").checked,
      notes: $("ent-notes").value.trim(),
    };
    if (state.editingEntityId) {
      await api(`/api/entities/${state.editingEntityId}`, { method: "PATCH", body });
    } else {
      await api("/api/entities", { method: "POST", body });
    }
    closeDialog($("entity-dialog"));
    await loadOverview();
    showToast("Side entity saved.", { tone: "ok" });
  });

  // DAF Bunching Simulator
  $("bunching-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const res = await api("/api/bunching", {
      method: "POST",
      body: {
        tax_year: state.taxYear,
        annual_giving_usd: Number($("bunch-annual-input").value || 0),
        bunch_years: Number($("bunch-years-select").value || 3),
        stock_basis_ratio: Number($("bunch-basis-input").value || 25) / 100,
      },
    });
    renderBunchingChart($("bunching-chart"), res);
  });

  // What-If Simulator
  const collectWhatIfParams = () => ({
    tax_year: state.taxYear,
    extra_ltcg_usd: Number($("wi-ltcg").value || 0),
    extra_ltcg_source: $("wi-ltcg-src").value,
    roth_conversion_usd: Number($("wi-roth").value || 0),
    extra_daf_stock_usd: Number($("wi-daf").value || 0),
    residency_mode: $("wi-residency").value || null,
    nyc_exempt_reason: $("wi-pied-exempt").value || null,
  });

  $("whatif-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const res = await api("/api/what-if", { method: "POST", body: collectWhatIfParams() });
    const out = $("whatif-results");
    out.hidden = false;
    out.replaceChildren();
    const d = res.deltas;
    const cards = [
      ["Total Tax Delta", `${d.total_tax_usd >= 0 ? "+" : ""}${fmtUsd(d.total_tax_usd)}`, d.incremental_effective_rate_pct !== null ? `Incremental eff. rate: ${d.incremental_effective_rate_pct}%` : "Incl. Fed + CA + NY/NYC + Pied-à-Terre"],
      ["Federal / CA Delta", `${fmtUsd(d.federal_tax_usd)} / ${fmtUsd(d.ca_tax_usd)}`, `New Fed AGI: ${fmtUsd(res.scenario.income.fed_agi_usd)}`],
      ["NY+NYC / Pied-à-Terre Δ", `${fmtUsd(d.ny_nyc_tax_usd)} / ${fmtUsd(d.nyc_pied_a_terre_usd)}`, `New Total Tax: ${fmtUsd(res.scenario.summary.grand_total_tax_incl_pied_usd)}`],
    ];
    for (const [label, val, sub] of cards) {
      const c = document.createElement("div");
      c.className = "sub-card";
      const l = document.createElement("div");
      l.className = "kpi-label";
      l.textContent = label;
      const v = document.createElement("div");
      v.className = "kpi-value num";
      v.textContent = val;
      const s = document.createElement("div");
      s.className = "meta-inline";
      s.textContent = sub;
      c.append(l, v, s);
      out.append(c);
    }
  });

  $("save-scenario-btn").addEventListener("click", async () => {
    const params = collectWhatIfParams();
    const name = `What-If (${params.extra_ltcg_usd ? `LTCG ${fmtUsd(params.extra_ltcg_usd)} ` : ""}${params.extra_daf_stock_usd ? `DAF ${fmtUsd(params.extra_daf_stock_usd)} ` : ""}${params.residency_mode || state.taxYear})`.trim();
    await api("/api/scenarios", { method: "POST", body: { tax_year: state.taxYear, name, params } });
    await loadOverview();
    showToast("Scenario saved.", { tone: "ok" });
  });

  $("print-packet-btn").addEventListener("click", () => window.print());

  // AI Quick Triggers & YoY jump
  $("goto-import-prior-btn").addEventListener("click", () => {
    setActiveTab("documents");
    $("doc-dropzone")?.scrollIntoView({ behavior: "smooth", block: "center" });
  });
  $("ask-advisor-yoy-btn").addEventListener("click", () => openAdvisorWithPrompt(`Walk through my ${state.taxYear - 1} vs. ${state.taxYear} year-over-year tax comparison line by line and explain the biggest drivers of change (AGI, SALT cap, charitable floor, state/NYC shifts).`));
  $("ask-advisor-alerts-btn").addEventListener("click", () => openAdvisorWithPrompt("Review all active tax guardrails and alerts for this year and recommend the highest-value next actions."));
  $("ask-advisor-bunch-btn").addEventListener("click", () => openAdvisorWithPrompt("Compare bunching 3 years of appreciated stock into my DAF in California vs. after moving to NYC, factoring in the 2026 0.5% AGI floor and NY IT-196 clawbacks."));
  $("ask-advisor-whatif-btn").addEventListener("click", () => openAdvisorWithPrompt("Analyze whether I should realize capital gains or do a Roth conversion before vs. after moving from California to NYC."));

  // Advisor Controls & Shared Composer (IME guard + HTML table paste before image paste)
  $("chat-new-btn").addEventListener("click", async () => {
    const res = await api("/api/chat/threads", { method: "POST" });
    state.activeThreadId = res.thread.id;
    await loadAdvisorThreads();
  });
  $("chat-thread-select").addEventListener("change", async (e) => {
    state.activeThreadId = e.target.value;
    await loadActiveThreadMessages();
  });
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    const ok = await confirmDialog({
      title: "Delete Thread",
      message: "Delete this advisor conversation permanently?",
      confirmLabel: "Delete",
      danger: true,
    });
    if (ok) {
      await api(`/api/chat/threads/${state.activeThreadId}`, { method: "DELETE" });
      state.activeThreadId = "";
      await loadAdvisorThreads();
    }
  });
  $("chat-cancel-btn").addEventListener("click", () => api("/api/chat/cancel", { method: "POST" }).catch(() => {}));

  const chatIn = $("advisor-input");
  disableAutofill(chatIn);
  initChatComposer({
    textarea: chatIn,
    form: $("advisor-form"),
    onSubmit: () => sendAdvisorMessage(),
    onPasteFiles: (files) => uploadChatAttachments(files),
    onTablePaste: (md) => {
      const start = chatIn.selectionStart ?? chatIn.value.length;
      const end = chatIn.selectionEnd ?? start;
      const before = chatIn.value.slice(0, start);
      const prefix = start > 0 && !before.endsWith("\n") ? "\n" : "";
      const insert = `${prefix}${md}\n`;
      chatIn.value = before + insert + chatIn.value.slice(end);
      const pos = start + insert.length;
      chatIn.setSelectionRange(pos, pos);
      chatIn.dispatchEvent(new Event("input", { bubbles: true }));
      showToast("Formatted pasted table as Markdown");
    },
  });

  $("chat-attach-btn").addEventListener("click", () => $("chat-file-input").click());
  $("chat-file-input").addEventListener("change", async (e) => {
    const files = e.target.files;
    await uploadChatAttachments(files);
    e.target.value = "";
  });

  // Also accept screenshot paste anywhere in the advisor pane outside textarea
  $("advisor-pane").addEventListener("paste", (e) => {
    if (e.target === chatIn || e.defaultPrevented) return;
    const items = Array.from(e.clipboardData?.items || []);
    const files = items.filter((it) => it.kind === "file").map((it) => it.getAsFile()).filter(Boolean);
    if (files.length > 0) {
      e.preventDefault();
      uploadChatAttachments(files);
    }
  });

  let advisorDragDepth = 0;
  const advPane = $("advisor-pane");
  const advForm = $("advisor-form");
  advPane.addEventListener("dragenter", (e) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    e.preventDefault();
    advisorDragDepth += 1;
    advForm.classList.add("drag-over");
  });
  advPane.addEventListener("dragover", (e) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    e.preventDefault();
    advForm.classList.add("drag-over");
  });
  advPane.addEventListener("dragleave", () => {
    advisorDragDepth = Math.max(0, advisorDragDepth - 1);
    if (advisorDragDepth === 0) advForm.classList.remove("drag-over");
  });
  advPane.addEventListener("drop", async (e) => {
    if (!e.dataTransfer?.files?.length) return;
    e.preventDefault();
    advisorDragDepth = 0;
    advForm.classList.remove("drag-over");
    await uploadChatAttachments(e.dataTransfer.files);
  });

  // Hash navigation & 1–5 tab shortcuts (Drawer & ? shortcuts handled by toolbox-ui!)
  window.addEventListener("hashchange", async () => {
    const prevYr = state.taxYear;
    readHash({ resetDefaults: true });
    setActiveTab(state.activeTab, { updateHash: false });
    if (state.taxYear !== prevYr && state.user) await loadOverview();
  });

  document.addEventListener("keydown", (e) => {
    if ($("app-shell")?.hidden) return;
    if (document.querySelector("dialog:modal")) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const tag = (e.target?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable) return;
    if (["1", "2", "3", "4", "5"].includes(e.key)) {
      setActiveTab(VALID_TABS[Number(e.key) - 1]);
    }
  });
}

async function enterApp() {
  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  readHash({ resetDefaults: false });
  setActiveTab(state.activeTab, { updateHash: true });
  await loadOverview();
  if (advisorDrawer?.isOpen()) await loadAdvisorThreads();
}

async function boot() {
  initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    cssVar: "--advisor-width",
    storageKey: "tax.advisorWidthPx",
    minPx: 340,
    maxRatio: 0.72,
    minMainPx: 360,
    defaultWidth: 500,
  });

  advisorDrawer = initAdvisorDrawer({
    layout: $("workspace-layout"),
    pane: $("advisor-pane"),
    scrim: $("advisor-scrim"),
    toggleBtn: $("toggle-advisor-btn"),
    closeBtn: $("chat-close-btn"),
    appShell: $("app-shell"),
    storageKeyOpen: "tax.advisorOpen",
    breakpointPx: 960,
    onOpen: () => {
      loadAdvisorThreads().catch(() => {});
      $("advisor-input")?.focus();
    },
  });

  shortcutsCtrl = initShortcutsDialog({
    appShell: $("app-shell"),
    shortcuts: [
      { keys: ["Ctrl/Cmd", "."], description: "Toggle AI Advisor (or press a)" },
      { keys: ["1", "–", "5"], description: "Switch Tax Checkup sections" },
      { keys: ["?"], description: "Toggle keyboard shortcuts" },
      { keys: ["Esc"], description: "Close drawer or dialog" },
    ],
  });

  bindEvents();

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  try {
    state.config = await api("/api/public-config");
  } catch {
    state.config = {};
  }

  const bootData = await fetchBootstrap();
  if (bootData.authenticated) {
    applyBootstrap(bootData);
    await enterApp();
  } else {
    showAuthGate();
  }
}

boot();
