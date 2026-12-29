import {
  fmtCompactUsd,
  fmtExactUsd,
  fmtUsd,
  renderCauseAllocationBars,
  renderCauseDonut,
  renderMonthlyFlowChart,
  renderOrg990MiniChart,
} from "./charts.js";
import {
  ariaNotify,
  attachAutofillPane,
  attachBackdropDismiss,
  closeDialog,
  confirmDialog,
  copyText,
  disableAutofill,
  fetchBootstrap,
  flashAutofilled,
  flushPendingUndoCommits,
  focusIfFinePointer,
  initAdvisorDrawer,
  initChatAutoScroll,
  initChatComposer,
  initGoogleSignIn as tbInitGoogleSignIn,
  initPaneResizer,
  initShortcutsDialog,
  openDialog,
  preserveViewportState,
  purgeOnSignOut,
  renderLiveActivity,
  renderMarkdown,
  renderProposalBatchBar,
  renderProposalCard,
  renderTurnFooter,
  sanitizeStreamingProposals,
  scrollIntoViewSafe,
  showToast as tbShowToast,
  showUndoToast,
  swapPanel,
  syncPendingProposalPlaceholder,
  tbIcon,
} from "toolbox-ui";

const LS_PREFIX = "giving.";
const PROPS_FENCE = "giving-proposal";
const mobileMedia = window.matchMedia("(max-width: 960px)");

const _ABBREV_END_RE = /\b(?:U\.S|U\.K|Dr|Mr|Mrs|Ms|St|vs|etc|e\.g|i\.e|Inc|Corp|Ltd|No|FY)$/i;

function _splitTrailingSentence(text) {
  const re = /\.\s+(?=[A-Z*])/g;
  let m;
  while ((m = re.exec(text)) !== null) {
    const before = text.slice(0, m.index);
    if (_ABBREV_END_RE.test(before)) continue;
    return [text.slice(0, m.index + 1).trim(), text.slice(m.index + m[0].length).trim()];
  }
  return [text.trim(), ""];
}

function _expandInlineNumberedList(para) {
  const firstMatch = /(?:^|[\s:—–-])\(1\)\s+/.exec(para);
  if (!firstMatch) return para;
  const marker1Idx = firstMatch.index + firstMatch[0].indexOf("(1)");
  const secondCheck = /(?:^|[\s;,—–-])\(2\)\s+/.exec(para.slice(marker1Idx + 3));
  if (!secondCheck) return para;

  const lead = para.slice(0, marker1Idx).trim();
  const body = para.slice(marker1Idx);

  const items = [];
  let cursor = 0;
  let expected = 1;
  let usedSemicolons = false;

  while (expected <= 12) {
    const curRe = new RegExp(`^\\(${expected}\\)\\s+`);
    const curM = curRe.exec(body.slice(cursor));
    if (!curM) break;
    const itemStart = cursor + curM[0].length;
    const nextRe = new RegExp(`(?:^|[\\s;,—–-])\\(${expected + 1}\\)\\s+`);
    const nextM = nextRe.exec(body.slice(itemStart));
    if (!nextM) {
      items.push(body.slice(itemStart).trim());
      break;
    }
    const rawSlice = body.slice(itemStart, itemStart + nextM.index + nextM[0].indexOf(`(${expected + 1})`));
    if (/;\s*(?:and|or)?\s*$/i.test(rawSlice)) usedSemicolons = true;
    const cleaned = rawSlice
      .replace(/[;,]\s*(?:and|or)\s*$/i, "")
      .replace(/[;,]\s*$/, "")
      .trim();
    items.push(cleaned);
    cursor = itemStart + nextM.index + nextM[0].indexOf(`(${expected + 1})`);
    expected += 1;
  }

  if (items.length < 2) return para;

  let trailing = "";
  if (usedSemicolons) {
    const [lastItem, after] = _splitTrailingSentence(items[items.length - 1]);
    items[items.length - 1] = lastItem;
    trailing = after;
  }

  const out = [];
  if (lead) out.push(lead);
  out.push(items.map((it, idx) => `${idx + 1}. ${it}`).join("\n"));
  if (trailing) out.push(trailing);
  return out.join("\n\n");
}

function formatAuditMarkdown(source) {
  const normalized = String(source || "").replace(/\r\n/g, "\n").trim();
  if (!normalized) return "";

  const lines = normalized.split("\n");
  const blocks = [];
  let buf = [];
  let inCode = false;

  const flushBuf = () => {
    if (!buf.length) return;
    blocks.push({ isCode: inCode, text: buf.join("\n") });
    buf = [];
  };

  for (const line of lines) {
    if (line.trimStart().startsWith("```")) {
      if (inCode) {
        buf.push(line);
        flushBuf();
        inCode = false;
      } else {
        flushBuf();
        inCode = true;
        buf.push(line);
      }
      continue;
    }
    if (inCode) {
      buf.push(line);
      continue;
    }
    if (!line.trim()) {
      flushBuf();
      continue;
    }
    buf.push(line);
  }
  flushBuf();

  const formatted = [];
  for (const b of blocks) {
    if (b.isCode) {
      formatted.push(b.text);
      continue;
    }
    const firstLine = b.text.trimStart();
    if (
      /^#{1,6}\s+/.test(firstLine) ||
      /^>/.test(firstLine) ||
      /^\s*([-*]|\d+\.)\s+/.test(firstLine) ||
      firstLine.includes("|")
    ) {
      formatted.push(b.text);
      continue;
    }
    const withBreaks = b.text
      .replace(/\n(?=\*\*[^*\n]{2,72}(?::\*\*|\*\*:))/g, "\n\n")
      .replace(/([.!?)\]"'])\s+(?=\*\*[^*\n]{2,72}(?::\*\*|\*\*:))/g, "$1\n\n");

    const subParas = withBreaks.split(/\n{2,}/);
    for (const sp of subParas) {
      formatted.push(_expandInlineNumberedList(sp.trim()));
    }
  }
  return formatted.filter(Boolean).join("\n\n");
}

const QUICK_PROMPTS = [
  "Look at the organizations I've donated to, tailor my cause buckets & target weights (pruning unused defaults if appropriate), and assign every unassigned organization to the right cause bucket.",
  "Audit my overdue or unreviewed organizations using Form 990 reserves and independent charity evaluations (GiveWell, GWWC, Charity Navigator). Flag any orgs I should reconsider.",
  "Compare my largest legacy recipient against 3 higher-leverage alternatives in the same cause area and propose candidates.",
  "Draft a DAF grant slate to close my underweight cause gaps and deploy idle DAF cash.",
];

const state = {
  boot: {},
  user: null,
  suite: null,
  overview: null,
  grants: [],
  contributions: [],
  activeTab: "overview",
  ledgerSubview: "grants",
  timeframe: "12m",
  year: "",
  channel: "all",
  customFrom: "",
  customTo: "",
  orgFilter: "all",
  orgCauseFilter: "",
  orgSearch: "",
  ledgerSearch: "",
  advisorOpen: false,
  advisorThreads: [],
  activeThreadId: "",
  activeThread: null,
  streaming: false,
  selectedOrgId: "",
  selectedOrgDetail: null,
  activeOrgId: "",
  orgModalTab: "analysis",
  editingGrantId: "",
  editingContribId: "",
  editingSlateId: "",
  pendingOrgNotes: "",
  pendingImportFiles: [],
  pendingImportPreviews: [],
  pendingImportColumnMap: null,
};

let _advisorThreadsInFlight = null;
let _gsiCtrl = null;
let _advisorDrawer = null;
let _paneResizer = null;
let _chatAutoScroll = null;
let _shortcutsCtrl = null;
let _lastUserPrompt = "";
let _dossierLoadSeq = 0;
let _importPreviewSeq = 0;

const $ = (id) => document.getElementById(id);
const applyNoAutofill = disableAutofill;

function lsGet(key, fallback = null) {
  try {
    const v = window.localStorage.getItem(`${LS_PREFIX}${key}`);
    return v === null ? fallback : v;
  } catch {
    return fallback;
  }
}

function lsSet(key, value) {
  try {
    window.localStorage.setItem(`${LS_PREFIX}${key}`, String(value));
  } catch {
    // ignore
  }
}

function announce(text) {
  ariaNotify(text);
}

// ── API Helper ───────────────────────────────────────────────────────────────

async function apiFetch(url, opts = {}) {
  const fetchOpts = { credentials: "same-origin", ...opts };
  if (fetchOpts.body && !(fetchOpts.body instanceof FormData) && typeof fetchOpts.body === "object") {
    fetchOpts.headers = { "Content-Type": "application/json", ...(fetchOpts.headers || {}) };
    fetchOpts.body = JSON.stringify(fetchOpts.body);
  }
  const resp = await fetch(url, fetchOpts);
  if (resp.status === 401) {
    showAuthGate();
    throw new Error("Session expired. Please sign in again.");
  }
  let data = null;
  const ct = resp.headers.get("content-type") || "";
  if (ct.includes("application/json")) {
    data = await resp.json();
  } else {
    data = await resp.text();
  }
  if (!resp.ok) {
    const detail = (data && typeof data === "object" && data.detail) || `Request failed (${resp.status})`;
    throw new Error(String(detail));
  }
  return data;
}

// ── Shared Dialogs, Confirm & D8-A 5s Undo Toasts ───────────────────────────

const openModal = openDialog;

function confirmAction({ title = "Confirm Action", message = "", confirmLabel = "Confirm", danger = true } = {}) {
  return confirmDialog({ title, message, confirmLabel, danger });
}

function showToast(msgOrOpts, opts = {}) {
  if (typeof msgOrOpts === "object" && msgOrOpts !== null) {
    const toneMap = { danger: "danger", ok: "ok", warm: "warm", accent: "accent" };
    return tbShowToast(msgOrOpts.message || "", {
      tone: toneMap[msgOrOpts.tone] || "accent",
      durationMs: msgOrOpts.durationMs || 4500,
    });
  }
  return tbShowToast(String(msgOrOpts || ""), opts);
}

function scheduleUndoableDelete(_key, { label, url, onOptimisticRemove, onRestore }) {
  onOptimisticRemove();
  showUndoToast(`Deleted ${label}.`, {
    durationMs: 5000,
    keepaliveUrl: url,
    keepaliveMethod: "DELETE",
    onUndo: () => {
      onRestore();
    },
  });
}

function flushAllPendingDeletes() {
  flushPendingUndoCommits({ keepalive: true });
}

// ── Auth & Live Dark-Mode Google Sign-In ─────────────────────────────────────

function initGoogleSignIn() {
  const cid = state.boot.google_oauth_client_id;
  const slot = $("google-signin-slot");
  if (!slot || !cid) return;
  if (!window.google?.accounts?.id) {
    window.setTimeout(initGoogleSignIn, 250);
    return;
  }
  if (!_gsiCtrl) {
    _gsiCtrl = tbInitGoogleSignIn({
      slot,
      clientId: cid,
      width: 320,
      onCredential: async (credential) => {
        try {
          $("auth-error").hidden = true;
          const data = await apiFetch("/api/auth/google", {
            method: "POST",
            body: { credential },
          });
          await onAuthenticated(data);
        } catch (err) {
          $("auth-error").textContent = err.message;
          $("auth-error").hidden = false;
        }
      },
    });
  } else {
    _gsiCtrl.render();
  }
}

function showAuthGate() {
  flushAllPendingDeletes();
  clearPendingImport();
  state.user = null;
  state.suite = null;
  $("suite-menu")?.close?.();
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  $("dev-login-wrap").hidden = !state.boot.dev_bypass_enabled;
  initGoogleSignIn();
}

async function onAuthenticated(authData) {
  state.user = authData.user;
  state.suite = authData.suite || null;
  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  $("suite-menu")?.setSuite?.(authData, state.user);
  applyHashState({ resetDefaults: false });
  restoreAdvisorState();
  await refreshAll();
}

// ── URL Routing (/orgs/<id> + Hash Filters) & Tabs ───────────────────────────

function safeExternalUrl(raw) {
  if (!raw) return null;
  try {
    const parsed = new URL(String(raw).trim());
    if (parsed.protocol === "https:" || parsed.protocol === "http:") {
      return parsed.href;
    }
  } catch {
    return null;
  }
  return null;
}

function isModifiedLinkClick(e) {
  return Boolean(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0);
}

function buildFilterHashParams({ includeTab = true } = {}) {
  const params = new URLSearchParams();
  if (includeTab && state.activeTab !== "overview") params.set("tab", state.activeTab);
  if (state.timeframe !== "12m") params.set("tf", state.timeframe);
  if (state.timeframe === "full_year" && state.year) params.set("yr", state.year);
  if (state.channel !== "all") params.set("ch", state.channel);
  return params.toString();
}

function orgDossierUrl(orgId) {
  const hash = buildFilterHashParams({ includeTab: false });
  return `/orgs/${encodeURIComponent(orgId)}${hash ? `#${hash}` : ""}`;
}

function createOrgLink(orgId, label, { className = "org-link", ariaLabel = "" } = {}) {
  const a = document.createElement("a");
  a.className = className;
  a.href = orgDossierUrl(orgId);
  a.textContent = label;
  if (ariaLabel) a.setAttribute("aria-label", ariaLabel);
  a.addEventListener("click", (e) => {
    if (isModifiedLinkClick(e)) return;
    e.preventDefault();
    openOrgDossier(orgId, { pushHistory: true });
  });
  return a;
}

function syncHashState({ push = false } = {}) {
  const basePath = state.selectedOrgId ? `/orgs/${encodeURIComponent(state.selectedOrgId)}` : "/";
  const hashStr = buildFilterHashParams({ includeTab: !state.selectedOrgId });
  const nextUrl = `${basePath}${hashStr ? `#${hashStr}` : ""}`;
  const currentUrl = `${window.location.pathname}${window.location.hash}`;
  if (currentUrl !== nextUrl) {
    if (push) window.history.pushState(null, "", nextUrl);
    else window.history.replaceState(null, "", nextUrl);
  }
}

function applyHashState({ resetDefaults = true } = {}) {
  const raw = window.location.hash.replace(/^#/, "");
  const params = new URLSearchParams(raw);
  const pathMatch = window.location.pathname.match(/^\/orgs\/([^/]+)\/?$/);
  const pathOrgId = pathMatch ? decodeURIComponent(pathMatch[1]) : "";
  const hashOrgId = params.get("org") || "";
  const routeOrgId = pathOrgId || hashOrgId;

  if (resetDefaults) {
    state.activeTab = "overview";
    state.timeframe = "12m";
    state.year = "";
    state.channel = "all";
    state.selectedOrgId = "";
    state.selectedOrgDetail = null;
  }

  const t = params.get("tab");
  if (t && ["overview", "orgs", "ledger", "thesis"].includes(t)) state.activeTab = t;
  const tf = params.get("tf");
  if (tf && ["12m", "ytd", "full_year", "3y", "all", "custom"].includes(tf)) state.timeframe = tf;
  if (params.get("yr")) state.year = params.get("yr");
  const ch = params.get("ch");
  if (ch && ["all", "daf", "direct"].includes(ch)) state.channel = ch;

  if (routeOrgId) {
    state.selectedOrgId = routeOrgId;
    state.activeOrgId = routeOrgId;
    state.activeTab = "orgs";
  } else {
    state.selectedOrgId = "";
    state.selectedOrgDetail = null;
  }

  $("timeframe-select").value = state.timeframe;
  updateTimeframeInputsVisibility();
  updateChannelButtons();
  switchTab(state.activeTab, { updateHash: false, clearOrg: !state.selectedOrgId });
  if (hashOrgId && !pathOrgId) {
    syncHashState({ push: false });
  }
}

function switchTab(tabKey, { updateHash = true, clearOrg = true, pushHistory = false } = {}) {
  const wasViewingOrg = Boolean(state.selectedOrgId);
  if (clearOrg && state.selectedOrgId) {
    state.selectedOrgId = "";
    state.selectedOrgDetail = null;
    document.title = "Giving Planner";
  }
  state.activeTab = tabKey;
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    const active = btn.dataset.tab === tabKey;
    btn.setAttribute("aria-selected", active ? "true" : "false");
    if (active && mobileMedia.matches) {
      scrollIntoViewSafe(btn, { inline: "center", block: "nearest", behavior: "smooth" });
    }
  });
  const showDossier = Boolean(state.selectedOrgId);
  swapPanel(document.querySelector(".workspace-main, .main-pane"), () => {
    ["overview", "orgs", "ledger", "thesis"].forEach((k) => {
      $(`panel-${k}`).hidden = showDossier || k !== tabKey;
    });
    $("panel-org-detail").hidden = !showDossier;
  });
  const scopeBar = $("scope-filter-bar");
  if (scopeBar) {
    scopeBar.hidden = showDossier || !(tabKey === "overview" || tabKey === "ledger");
  }
  if (updateHash) syncHashState({ push: pushHistory || wasViewingOrg });
}

function switchLedgerSubview(subKey) {
  state.ledgerSubview = subKey;
  document.querySelectorAll("#ledger-subview-segmented button").forEach((b) => {
    b.setAttribute("aria-pressed", b.dataset.subview === subKey ? "true" : "false");
  });
  ["grants", "contributions", "slates", "checkpoints"].forEach((k) => {
    $(`subview-${k}`).hidden = k !== subKey;
  });
  $("new-slate-btn").hidden = subKey !== "slates";
}

function updateTimeframeInputsVisibility() {
  $("year-select").hidden = state.timeframe !== "full_year";
  const isCustom = state.timeframe === "custom";
  $("custom-from-input").hidden = !isCustom;
  $("custom-to-input").hidden = !isCustom;
}

function updateChannelButtons() {
  document.querySelectorAll("#channel-segmented button").forEach((b) => {
    b.setAttribute("aria-pressed", b.dataset.channel === state.channel ? "true" : "false");
  });
}

// ── Data Loading & Rendering ─────────────────────────────────────────────────

async function refreshAll() {
  const qs = new URLSearchParams({ timeframe: state.timeframe, channel: state.channel });
  if (state.timeframe === "full_year" && state.year) qs.set("year", state.year);
  if (state.timeframe === "custom" && state.customFrom && state.customTo) {
    qs.set("custom_from", state.customFrom);
    qs.set("custom_to", state.customTo);
  }
  const [overview, grants, contributions] = await Promise.all([
    apiFetch(`/api/overview?${qs.toString()}`),
    apiFetch("/api/grants"),
    apiFetch("/api/contributions"),
  ]);
  state.overview = overview;
  state.grants = grants;
  state.contributions = contributions;

  renderTopbarAndYears();
  renderOverview();
  renderOrgsTable();
  renderLedgerTables();
  renderSlates();
  renderThesisSettings();
  populateDatalistsAndSelects();
  if (state.selectedOrgId) {
    await loadAndRenderOrgDossier(state.selectedOrgId);
  }
}

function renderTopbarAndYears() {
  const ov = state.overview;
  if (!ov) return;
  const kpis = ov.kpis || {};
  $("sample-banner").hidden = !ov.is_sample_data;

  // Populate calendar years dropdown
  const yrSel = $("year-select");
  yrSel.replaceChildren();
  for (const yr of ov.available_years || []) {
    const opt = document.createElement("option");
    opt.value = String(yr);
    opt.textContent = String(yr);
    yrSel.append(opt);
  }
  if (!state.year && ov.available_years?.length) state.year = String(ov.available_years[0]);
  yrSel.value = state.year;

  // Tab counters (.tb-count with inner <span> for optical centering)
  const attnCount = Number(kpis.overdue_orgs_count || 0) + Number(kpis.unreviewed_active_count || 0);
  const orgBadge = $("orgs-attention-badge");
  (orgBadge.querySelector("span") || orgBadge).textContent = String(attnCount);
  orgBadge.hidden = attnCount === 0;

  const draftSlates = (ov.slates || []).filter((s) => s.status === "draft").length;
  const slBadge = $("slates-count-badge");
  (slBadge.querySelector("span") || slBadge).textContent = String(draftSlates);
  slBadge.hidden = draftSlates === 0;
}

function renderOverview() {
  const ov = state.overview;
  if (!ov) return;
  const kpis = ov.kpis || {};
  const hasAny =
    (ov.organizations?.length || 0) > 0 ||
    state.grants.length > 0 ||
    state.contributions.length > 0;
  $("empty-state-card").hidden = hasAny || !ov.can_seed_sample;
  $("settings-seed-sample-btn").disabled = !ov.can_seed_sample;

  const grid = $("kpi-grid");
  grid.replaceChildren();

  const targetNote =
    kpis.annual_target_usd > 0
      ? `Annualized ${fmtUsd(kpis.annualized_granted_usd)} vs ${fmtUsd(kpis.annual_target_usd)} target`
      : `${kpis.org_count_granted || 0} orgs · ${kpis.grant_count || 0} grants · top-3 ${kpis.top3_concentration_pct || 0}%`;

  const taxSub =
    kpis.avoided_gain_usd > 0
      ? `Est. tax leverage ${fmtUsd(kpis.est_total_tax_leverage_usd)} (${fmtUsd(kpis.avoided_gain_usd)} gain avoided)`
      : `Est. deduction value ${fmtUsd(kpis.est_deduction_savings_usd)} · ${kpis.contrib_count || 0} transfer(s)`;

  const dafVal = kpis.daf_balance_usd !== null && kpis.daf_balance_usd !== undefined ? fmtUsd(kpis.daf_balance_usd) : "—";
  const payoutStr =
    kpis.payout_ratio_pct !== null && kpis.payout_ratio_pct !== undefined
      ? `Payout ratio ${kpis.payout_ratio_pct.toFixed(0)}%`
      : "Import Positions CSV or log balance";
  const dafSub = kpis.daf_balance_as_of ? `As of ${kpis.daf_balance_as_of} · ${payoutStr}` : payoutStr;

  const auditTotal = Number(kpis.total_active_orgs || 0);
  const auditFresh = Number(kpis.reviewed_active_count || 0);
  const auditDue = Number(kpis.overdue_orgs_count || 0) + Number(kpis.unreviewed_active_count || 0);

  const cards = [
    { label: `Granted (${ov.timeframe_label})`, value: fmtUsd(kpis.total_granted_usd), sub: targetNote },
    { label: "DAF Contributed (FMV)", value: fmtUsd(kpis.total_contributed_usd), sub: taxSub },
    { label: "DAF Balance & Pacing", value: dafVal, sub: dafSub },
    {
      label: "Audit Freshness",
      value: auditTotal ? `${auditFresh} / ${auditTotal} Fresh` : "No Orgs",
      sub: auditDue > 0 ? `${auditDue} active org(s) due or unreviewed` : "All active recipients up to date",
    },
  ];

  for (const c of cards) {
    const el = document.createElement("div");
    el.className = "kpi-card";
    const lbl = document.createElement("div");
    lbl.className = "kpi-label";
    lbl.textContent = c.label;
    const val = document.createElement("div");
    val.className = "kpi-value num";
    val.textContent = c.value;
    const sub = document.createElement("div");
    sub.className = "kpi-sub";
    sub.textContent = c.sub;
    el.append(lbl, val, sub);
    grid.append(el);
  }

  $("cause-alloc-sub").textContent =
    ov.target_pct_sum && Math.abs(ov.target_pct_sum - 100) > 0.5
      ? `Cause targets currently sum to ${ov.target_pct_sum.toFixed(1)}% (adjust in Thesis & Settings).`
      : "Vertical ticks mark target weights. Click any cause to filter your organizations.";

  renderCauseAllocationBars($("cause-bars-host"), ov.cause_allocation, (causeId) => {
    state.orgCauseFilter = causeId;
    $("org-cause-filter").value = causeId;
    switchTab("orgs");
    renderOrgsTable();
  });

  renderCauseDonut($("cause-donut-host"), ov.cause_allocation);

  // Latest DAF holdings from Schwab Positions CSV
  const holdings = kpis.daf_holdings || [];
  const hSection = $("daf-holdings-section");
  const hList = $("daf-holdings-list");
  hList.replaceChildren();
  if (holdings.length) {
    hSection.hidden = false;
    for (const h of holdings) {
      const row = document.createElement("div");
      row.className = "holding-row";
      const left = document.createElement("div");
      const symSp = document.createElement("span");
      symSp.className = "strong";
      symSp.textContent = h.symbol || "";
      const descSp = document.createElement("span");
      descSp.className = "muted";
      descSp.textContent = h.description || "";
      left.append(symSp, " ", descSp);
      const right = document.createElement("div");
      right.className = "num strong";
      right.textContent = fmtExactUsd(h.market_value_usd);
      row.append(left, right);
      hList.append(row);
    }
  } else {
    hSection.hidden = true;
  }

  renderMonthlyFlowChart($("monthly-flow-host"), ov.monthly_trend, {
    undatedCount: kpis.estimated_date_contribs,
    undatedUsd: kpis.estimated_date_contribs_usd,
    onFixDates: () => {
      switchTab("ledger");
      switchLedgerSubview("contributions");
    },
  });

  // Attention Radar
  const attnHost = $("attention-list");
  attnHost.replaceChildren();
  const items = ov.attention_items || [];
  if (!items.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "All active recipients are freshly audited with healthy 990 signals.";
    attnHost.append(p);
  } else {
    for (const item of items) {
      const row = document.createElement("div");
      row.className = "attention-row";
      const left = document.createElement("div");
      const title = document.createElement("div");
      title.className = "row-inline";
      const pill = document.createElement("span");
      pill.className = `pill ${item.severity === "danger" ? "pill-danger" : "pill-warn"}`;
      pill.textContent = item.severity === "danger" ? "Action" : "Review";
      if (item.org_id) {
        title.append(pill, createOrgLink(item.org_id, item.org_name));
      } else {
        const nm = document.createElement("strong");
        nm.textContent = item.org_name;
        title.append(pill, nm);
      }
      const flags = document.createElement("div");
      flags.className = "meta-inline";
      flags.textContent = (item.flags || []).join(" · ");
      left.append(title, flags);

      row.append(left);
      if (item.org_id) {
        const btn = createOrgLink(item.org_id, "Inspect", {
          className: "btn btn-sm",
          ariaLabel: `Inspect ${item.org_name}`,
        });
        row.append(btn);
      } else if (item.kind === "estimated_dates") {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "btn btn-sm";
        btn.textContent = "Fix Dates";
        btn.addEventListener("click", () => {
          switchTab("ledger");
          switchLedgerSubview("contributions");
        });
        row.append(btn);
      }
      attnHost.append(row);
    }
  }
}

function verdictPillClass(verdict) {
  if (verdict === "core") return "pill-accent";
  if (verdict === "keep") return "pill-ok";
  if (verdict === "watch") return "pill-warn";
  if (verdict === "trim" || verdict === "sunset") return "pill-danger";
  return "pill-muted";
}

function verdictLabel(verdict) {
  return {
    core: "Core",
    keep: "Keep",
    watch: "Watch",
    trim: "Trim",
    sunset: "Sunset",
    unreviewed: "Unreviewed",
  }[verdict] || "Unreviewed";
}

function getFilteredOrgs() {
  const orgs = state.overview?.organizations || [];
  const q = state.orgSearch.trim().toLowerCase();
  return orgs.filter((o) => {
    if (state.orgFilter === "audited" && !o.latest_audit && (!o.verdict || o.verdict === "unreviewed")) return false;
    if (state.orgFilter === "needs_audit" && !["overdue", "unreviewed", "due_soon"].includes(o.freshness)) return false;
    if (state.orgFilter === "active" && o.status !== "active") return false;
    if (state.orgFilter === "candidate" && o.status !== "candidate") return false;
    if (state.orgFilter === "watch_sunset" && !["watch", "trim", "sunset"].includes(o.verdict)) return false;
    if (state.orgCauseFilter === "unassigned" && o.cause_bucket_id) return false;
    if (state.orgCauseFilter && state.orgCauseFilter !== "unassigned" && o.cause_bucket_id !== state.orgCauseFilter) return false;
    if (q) {
      const hay = `${o.name} ${o.ein || ""} ${o.ein_formatted || ""} ${o.cause_name || ""} ${o.city || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function renderOrgsTable() {
  preserveViewportState(
    document.querySelector(".workspace-main, .main-pane"),
    _renderOrgsTableInner,
    { focusContainer: $("panel-orgs") },
  );
}

function _renderOrgsTableInner() {
  const tbody = $("orgs-tbody");
  tbody.replaceChildren();
  const orgs = state.overview?.organizations || [];
  const unassignedCount = orgs.filter((o) => !o.cause_bucket_id && o.status !== "sunset").length;
  const autoAssignBtn = $("auto-assign-causes-btn");
  if (autoAssignBtn) {
    autoAssignBtn.hidden = unassignedCount === 0;
    const lbl = autoAssignBtn.querySelector("span");
    const nextText = `Auto-Assign ${unassignedCount} Causes`;
    if (lbl) lbl.textContent = nextText;
    else autoAssignBtn.replaceChildren(tbIcon("robot"), Object.assign(document.createElement("span"), { textContent: nextText }));
  }
  const filtered = getFilteredOrgs();

  if (!filtered.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 7;
    td.className = "muted";
    td.textContent = orgs.length ? "No organizations match the current filter." : "No organizations yet. Import your Schwab Grant History CSV or add one manually.";
    tr.append(td);
    tbody.append(tr);
    return;
  }

  for (const o of filtered) {
    const tr = document.createElement("tr");

    // Th: Organization (real /orgs/<id> URL link — supports Cmd/middle-click in new tab)
    const th = document.createElement("th");
    th.scope = "row";
    const nmLink = createOrgLink(o.id, o.name);
    const sub = document.createElement("div");
    sub.className = "meta-inline num";
    const loc = [o.city, o.state].filter(Boolean).join(", ");
    sub.textContent = [o.ein_formatted ? `EIN ${o.ein_formatted}` : "No EIN", loc].filter(Boolean).join(" · ");
    th.append(nmLink, sub);

    // Cause
    const tdCause = document.createElement("td");
    tdCause.dataset.label = "Cause";
    if (o.cause_name) {
      const wrap = document.createElement("span");
      wrap.className = "swatch-label";
      const sw = document.createElement("span");
      sw.className = "swatch";
      sw.style.background = o.cause_color || "var(--accent)";
      const sp = document.createElement("span");
      sp.textContent = o.cause_name;
      wrap.append(sw, sp);
      tdCause.append(wrap);
    } else {
      const un = document.createElement("span");
      un.className = "muted";
      un.textContent = "Unassigned";
      tdCause.append(un);
    }

    // Trailing 12M
    const tdAmt = document.createElement("td");
    tdAmt.dataset.label = "Trailing 12M";
    tdAmt.className = "num";
    const aMain = document.createElement("div");
    aMain.className = "strong";
    aMain.textContent = fmtUsd(o.trailing_12m_usd);
    const aSub = document.createElement("div");
    aSub.className = "meta-inline";
    aSub.textContent = `All-time ${fmtUsd(o.all_time_granted_usd)}`;
    tdAmt.append(aMain, aSub);

    // Cadence
    const tdCad = document.createElement("td");
    tdCad.dataset.label = "Cadence";
    const cadMain = document.createElement("div");
    cadMain.textContent = o.cadence_label || "—";
    const cadSub = document.createElement("div");
    cadSub.className = "meta-inline num";
    cadSub.textContent = o.last_grant_date ? `Last ${o.last_grant_date}` : "No grants yet";
    tdCad.append(cadMain, cadSub);

    // 990 Snapshot
    const td990 = document.createElement("td");
    td990.dataset.label = "Form 990";
    if (o.latest_990) {
      const f = o.latest_990;
      const line1 = document.createElement("div");
      line1.className = "num";
      line1.textContent = `FY${f.tax_year}: ${fmtCompactUsd(f.total_revenue_usd)} rev`;
      const line2 = document.createElement("div");
      line2.className = "meta-inline num";
      const parts = [];
      if (f.months_reserves !== null && f.months_reserves !== undefined) {
        parts.push(`${f.months_reserves} mo reserves`);
      }
      if (o.program_expense_pct !== null && o.program_expense_pct !== undefined) {
        parts.push(`${o.program_expense_pct}% prog`);
      }
      line2.textContent = parts.join(" · ") || `Form ${f.form_type}`;
      td990.append(line1, line2);
      if (f.months_reserves !== null && Number(f.months_reserves) >= 36) {
        const flag = document.createElement("span");
        flag.className = "pill pill-warn";
        flag.style.marginTop = "0.2rem";
        flag.textContent = "High Reserves";
        td990.append(flag);
      }
    } else {
      const eBtn = document.createElement("button");
      eBtn.type = "button";
      eBtn.className = "btn btn-sm";
      eBtn.textContent = "Lookup 990";
      eBtn.addEventListener("click", () => enrichSingleOrg(o.id, eBtn));
      td990.append(eBtn);
    }

    // Verdict & Audit
    const tdAud = document.createElement("td");
    tdAud.dataset.label = "Verdict";
    const rowTop = document.createElement("div");
    rowTop.className = "row-inline";
    const vPill = document.createElement("span");
    vPill.className = `pill ${verdictPillClass(o.verdict)}`;
    vPill.textContent = verdictLabel(o.verdict);
    rowTop.append(vPill);
    if (o.avg_score !== null && o.avg_score !== undefined) {
      const sPill = document.createElement("span");
      sPill.className = "pill pill-muted num";
      sPill.textContent = `${o.avg_score.toFixed(1)}/5`;
      rowTop.append(sPill);
    }
    const fSub = document.createElement("div");
    fSub.className = "meta-inline";
    if (o.freshness === "overdue") {
      fSub.classList.add("text-warm");
      fSub.textContent = `Overdue · reviewed ${o.last_reviewed_at}`;
    } else if (o.last_reviewed_at) {
      fSub.textContent = `Reviewed ${o.last_reviewed_at}`;
    } else {
      fSub.textContent = o.status === "candidate" ? "Candidate org" : "Never audited";
    }
    tdAud.append(rowTop, fSub);

    // Actions
    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Actions";
    tdAct.className = "num";
    const acts = document.createElement("div");
    acts.className = "row-actions";
    const reviewLink = createOrgLink(o.id, "Review", {
      className: "btn btn-sm",
      ariaLabel: `Review ${o.name}`,
    });
    const aiBtn = document.createElement("button");
    aiBtn.type = "button";
    aiBtn.className = "btn btn-ai btn-sm";
    const aiLbl = document.createElement("span");
    aiLbl.textContent = "AI Check";
    aiBtn.append(tbIcon("robot"), aiLbl);
    aiBtn.setAttribute("aria-label", `AI Check ${o.name}`);
    aiBtn.addEventListener("click", () => promptOrgAiAudit(o));
    acts.append(reviewLink, aiBtn);
    tdAct.append(acts);

    tr.append(th, tdCause, tdAmt, tdCad, td990, tdAud, tdAct);
    tbody.append(tr);
  }
}

function renderLedgerTables() {
  preserveViewportState(
    document.querySelector(".workspace-main, .main-pane"),
    _renderLedgerTablesInner,
    { focusContainer: $("panel-ledger") },
  );
}

function _renderLedgerTablesInner() {
  const q = state.ledgerSearch.trim().toLowerCase();

  // Grants Ledger
  const gBody = $("grants-tbody");
  gBody.replaceChildren();
  const filteredGrants = state.grants.filter((g) => {
    if (!q) return true;
    return `${g.org_name} ${g.cause_name || ""} ${g.designation || ""} ${g.memo || ""} ${g.grant_date}`.toLowerCase().includes(q);
  });

  if (!filteredGrants.length) {
    const tr = document.createElement("tr");
    const tdEmpty = document.createElement("td");
    tdEmpty.colSpan = 6;
    tdEmpty.className = "muted";
    tdEmpty.textContent = 'No grants recorded yet. Drop your Schwab Grant History CSV above or click "+ Grant".';
    tr.append(tdEmpty);
    gBody.append(tr);
  } else {
    for (const g of filteredGrants.slice(0, 250)) {
      const tr = document.createElement("tr");
      const th = document.createElement("th");
      th.scope = "row";
      th.className = "num";
      th.textContent = g.grant_date;

      const tdOrg = document.createElement("td");
      tdOrg.dataset.label = "Organization";
      tdOrg.append(createOrgLink(g.org_id, g.org_name));
      if (g.designation || g.memo) {
        const m = document.createElement("div");
        m.className = "meta-inline";
        m.textContent = [g.designation, g.memo].filter(Boolean).join(" · ");
        tdOrg.append(m);
      }

      const tdCause = document.createElement("td");
      tdCause.dataset.label = "Cause";
      tdCause.textContent = g.cause_name || "Unassigned";

      const tdCh = document.createElement("td");
      tdCh.dataset.label = "Channel";
      const chLbl = { daf: "DAF", direct: "Direct", employer_match: "Match" }[g.channel] || g.channel;
      const stLbl = g.status ? g.status.charAt(0).toUpperCase() + g.status.slice(1) : "Approved";
      const chBadge = document.createElement("span");
      chBadge.className = "badge";
      chBadge.textContent = chLbl || "";
      const stSpan = document.createElement("span");
      stSpan.className = "meta-inline";
      stSpan.textContent = stLbl;
      tdCh.append(chBadge, " ", stSpan);

      const tdAmt = document.createElement("td");
      tdAmt.dataset.label = "Amount";
      tdAmt.className = "num strong";
      tdAmt.textContent = fmtExactUsd(g.amount_usd);

      const tdAct = document.createElement("td");
      tdAct.dataset.label = "Actions";
      tdAct.className = "num";
      const acts = document.createElement("div");
      acts.className = "row-actions";
      const edBtn = document.createElement("button");
      edBtn.type = "button";
      edBtn.className = "btn btn-sm";
      edBtn.textContent = "Edit";
      edBtn.addEventListener("click", () => openGrantModal(g));
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
      delBtn.setAttribute("aria-label", `Delete grant to ${g.org_name}`);
      delBtn.append(tbIcon("close"));
      delBtn.addEventListener("click", () => {
        const snapshot = [...state.grants];
        scheduleUndoableDelete(`grant:${g.id}`, {
          label: `${fmtUsd(g.amount_usd)} grant to ${g.org_name}`,
          url: `/api/grants/${g.id}`,
          onOptimisticRemove: () => {
            state.grants = state.grants.filter((x) => x.id !== g.id);
            renderLedgerTables();
          },
          onRestore: () => {
            state.grants = snapshot;
            renderLedgerTables();
          },
        });
      });
      acts.append(edBtn, delBtn);
      tdAct.append(acts);

      tr.append(th, tdOrg, tdCause, tdCh, tdAmt, tdAct);
      gBody.append(tr);
    }
  }

  // Contributions Ledger
  const cBody = $("contributions-tbody");
  cBody.replaceChildren();
  const filteredContribs = state.contributions.filter((c) => {
    if (!q) return true;
    return `${c.symbol || ""} ${c.asset_description || ""} ${c.contrib_date} ${c.memo || ""}`.toLowerCase().includes(q);
  });

  if (!filteredContribs.length) {
    const tr = document.createElement("tr");
    const tdEmpty = document.createElement("td");
    tdEmpty.colSpan = 6;
    tdEmpty.className = "muted";
    tdEmpty.textContent = 'No DAF contributions logged yet. Drop your Schwab Contribution History CSV above or click "+ DAF Transfer".';
    tr.append(tdEmpty);
    cBody.append(tr);
  } else {
    for (const c of filteredContribs) {
      const tr = document.createElement("tr");
      const th = document.createElement("th");
      th.scope = "row";
      th.className = "num";
      if (c.date_estimated) {
        const wrap = document.createElement("div");
        wrap.className = "row-inline";
        wrap.style.flexWrap = "nowrap";
        const dIn = applyNoAutofill(document.createElement("input"));
        dIn.type = "date";
        dIn.className = "select-sm num";
        dIn.value = c.contrib_date;
        dIn.setAttribute("aria-label", `Set exact transfer date for ${c.symbol || "contribution"}`);
        dIn.title = "Schwab exported 01/01/2001 placeholder date — pick exact date to save immediately";
        dIn.addEventListener("change", async () => {
          if (!dIn.value) return;
          await apiFetch(`/api/contributions/${c.id}`, {
            method: "PATCH",
            body: { contrib_date: dIn.value, date_estimated: false },
          });
          showToast({ message: `Updated contribution date to ${dIn.value}.` });
          await refreshAll();
        });
        const badge = document.createElement("span");
        badge.className = "pill pill-warn";
        badge.textContent = "Est.";
        wrap.append(dIn, badge);
        th.append(wrap);
      } else {
        th.textContent = c.contrib_date;
      }

      const tdAsset = document.createElement("td");
      tdAsset.dataset.label = "Asset";
      const sym = c.symbol || (c.asset_kind === "cash" ? "CASH" : "Security");
      const symDiv = document.createElement("div");
      symDiv.className = "strong";
      symDiv.textContent = sym;
      const descDiv = document.createElement("div");
      descDiv.className = "meta-inline";
      descDiv.textContent = c.asset_description || c.asset_source || c.asset_kind || "";
      tdAsset.append(symDiv, descDiv);

      const tdSh = document.createElement("td");
      tdSh.dataset.label = "Shares";
      tdSh.className = "num";
      tdSh.textContent = c.shares !== null && c.shares !== undefined ? Number(c.shares).toLocaleString("en-US", { maximumFractionDigits: 4 }) : "—";

      const tdFmv = document.createElement("td");
      tdFmv.dataset.label = "FMV";
      tdFmv.className = "num strong";
      tdFmv.textContent = fmtExactUsd(c.fmv_usd);

      const tdBasis = document.createElement("td");
      tdBasis.dataset.label = "Basis / Gain";
      tdBasis.className = "num";
      if (c.cost_basis_usd !== null && c.cost_basis_usd !== undefined) {
        const bDiv = document.createElement("div");
        bDiv.textContent = `${fmtUsd(c.cost_basis_usd)} basis`;
        const gDiv = document.createElement("div");
        gDiv.className = "meta-inline text-ok";
        gDiv.textContent = `+${fmtUsd(c.avoided_gain_usd)} avoided`;
        tdBasis.append(bDiv, gDiv);
      } else {
        const noBasis = document.createElement("span");
        noBasis.className = "muted";
        noBasis.textContent = "Basis not set";
        tdBasis.append(noBasis);
      }

      const tdAct = document.createElement("td");
      tdAct.dataset.label = "Actions";
      tdAct.className = "num";
      const acts = document.createElement("div");
      acts.className = "row-actions";
      const edBtn = document.createElement("button");
      edBtn.type = "button";
      edBtn.className = "btn btn-sm";
      edBtn.textContent = "Edit";
      edBtn.addEventListener("click", () => openContribModal(c));
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
      delBtn.setAttribute("aria-label", "Delete contribution");
      delBtn.append(tbIcon("close"));
      delBtn.addEventListener("click", () => {
        const snapshot = [...state.contributions];
        scheduleUndoableDelete(`contrib:${c.id}`, {
          label: `${fmtUsd(c.fmv_usd)} ${sym} contribution`,
          url: `/api/contributions/${c.id}`,
          onOptimisticRemove: () => {
            state.contributions = state.contributions.filter((x) => x.id !== c.id);
            renderLedgerTables();
          },
          onRestore: () => {
            state.contributions = snapshot;
            renderLedgerTables();
          },
        });
      });
      acts.append(edBtn, delBtn);
      tdAct.append(acts);

      tr.append(th, tdAsset, tdSh, tdFmv, tdBasis, tdAct);
      cBody.append(tr);
    }
  }

  // DAF Checkpoints Ledger
  const ckBody = $("checkpoints-tbody");
  ckBody.replaceChildren();
  const ckpts = state.overview?.checkpoints || [];
  if (!ckpts.length) {
    const tr = document.createElement("tr");
    const tdEmpty = document.createElement("td");
    tdEmpty.colSpan = 5;
    tdEmpty.className = "muted";
    tdEmpty.textContent = 'No balance snapshots yet. Drop a Schwab DAF Positions CSV or click "+ Balance".';
    tr.append(tdEmpty);
    ckBody.append(tr);
  } else {
    for (const ck of ckpts) {
      const tr = document.createElement("tr");
      const th = document.createElement("th");
      th.scope = "row";
      th.className = "num";
      th.textContent = ck.as_of_date;

      const tdSrc = document.createElement("td");
      tdSrc.dataset.label = "Source";
      const srcBadge = document.createElement("span");
      srcBadge.className = "badge";
      srcBadge.textContent = ck.source === "csv" ? "Positions CSV" : "Manual";
      tdSrc.append(srcBadge);

      const tdNote = document.createElement("td");
      tdNote.dataset.label = "Holdings";
      const hSummary = (ck.holdings || []).map((h) => `${h.symbol}: ${fmtUsd(h.market_value_usd)}`).join(" · ");
      tdNote.textContent = hSummary || ck.notes || "—";

      const tdBal = document.createElement("td");
      tdBal.dataset.label = "Balance";
      tdBal.className = "num strong";
      tdBal.textContent = fmtExactUsd(ck.balance_usd);

      const tdAct = document.createElement("td");
      tdAct.dataset.label = "Actions";
      tdAct.className = "num";
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
      delBtn.setAttribute("aria-label", "Delete balance checkpoint");
      delBtn.append(tbIcon("close"));
      delBtn.addEventListener("click", async () => {
        const ok = await confirmAction({
          title: "Delete Checkpoint",
          message: `Remove the ${ck.as_of_date} DAF balance snapshot (${fmtExactUsd(ck.balance_usd)})?`,
          confirmLabel: "Delete",
        });
        if (!ok) return;
        await apiFetch(`/api/daf-checkpoints/${ck.id}`, { method: "DELETE" });
        await refreshAll();
      });
      tdAct.append(delBtn);
      tr.append(th, tdSrc, tdNote, tdBal, tdAct);
      ckBody.append(tr);
    }
  }
}

function renderSlates() {
  const host = $("slates-list");
  host.replaceChildren();
  const slates = state.overview?.slates || [];
  if (!slates.length) {
    const div = document.createElement("div");
    div.className = "card";
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = 'No Grant Slates yet. Click "+ New Grant Slate" or ask the AI Giving Advisor to draft a balanced DAF grant batch.';
    div.append(p);
    host.append(div);
    return;
  }

  for (const s of slates) {
    const card = document.createElement("div");
    card.className = "slate-card";

    const head = document.createElement("div");
    head.className = "card-head";
    const left = document.createElement("div");
    const titleRow = document.createElement("div");
    titleRow.className = "row-inline";
    const titleStrong = document.createElement("strong");
    titleStrong.textContent = s.title || "";
    const statusPill = document.createElement("span");
    statusPill.className = `pill ${s.status === "executed" ? "pill-ok" : "pill-accent"}`;
    statusPill.textContent = s.status === "executed" ? "Executed" : "Draft";
    const amtPill = document.createElement("span");
    amtPill.className = "pill pill-muted num";
    amtPill.textContent = `${fmtUsd(s.total_planned_usd)} planned${s.target_budget_usd ? ` / ${fmtUsd(s.target_budget_usd)} budget` : ""}`;
    titleRow.append(titleStrong, statusPill, amtPill);
    left.append(titleRow);
    if (s.notes) {
      const notesDiv = document.createElement("div");
      notesDiv.className = "meta-inline";
      notesDiv.textContent = s.notes;
      left.append(notesDiv);
    }
    const acts = document.createElement("div");
    acts.className = "row-inline";
    if (s.status !== "executed") {
      const execBtn = document.createElement("button");
      execBtn.type = "button";
      execBtn.className = "btn btn-primary btn-sm";
      execBtn.textContent = "Record All as Grants";
      execBtn.addEventListener("click", async () => {
        const ok = await confirmAction({
          title: "Record Slate as Grants",
          message: `Record all remaining items in "${s.title}" (${fmtUsd(s.total_planned_usd)}) into your Grants Ledger?`,
          confirmLabel: "Record Grants",
          danger: false,
        });
        if (!ok) return;
        await apiFetch(`/api/slates/${s.id}/execute`, { method: "POST", body: { channel: "daf" } });
        showToast({ message: `Recorded grants from "${s.title}".` });
        await refreshAll();
      });
      const edBtn = document.createElement("button");
      edBtn.type = "button";
      edBtn.className = "btn btn-sm";
      edBtn.textContent = "Edit";
      edBtn.addEventListener("click", () => openSlateModal(s));
      acts.append(edBtn, execBtn);
    }
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
    delBtn.setAttribute("aria-label", `Delete slate ${s.title}`);
    delBtn.append(tbIcon("close"));
    delBtn.addEventListener("click", async () => {
      const ok = await confirmAction({
        title: "Delete Grant Slate",
        message: `Delete grant slate "${s.title}"? (Already recorded grants remain in your ledger.)`,
        confirmLabel: "Delete",
      });
      if (!ok) return;
      await apiFetch(`/api/slates/${s.id}`, { method: "DELETE" });
      await refreshAll();
    });
    acts.append(delBtn);
    head.append(left, acts);
    card.append(head);

    if (s.items?.length) {
      const ul = document.createElement("div");
      ul.style.cssText = "display:flex;flex-direction:column;gap:0.35rem;";
      for (const it of s.items) {
        const row = document.createElement("div");
        row.className = "holding-row";
        const info = document.createElement("div");
        if (it.org_id) {
          info.append(createOrgLink(it.org_id, it.org_name));
        } else {
          const sp = document.createElement("span");
          sp.className = "strong";
          sp.textContent = it.org_name;
          info.append(sp);
        }
        if (it.cause_name) {
          const cs = document.createElement("span");
          cs.className = "meta-inline";
          cs.textContent = ` · ${it.cause_name}`;
          info.append(cs);
        }
        if (it.rationale) {
          const rt = document.createElement("div");
          rt.className = "meta-inline";
          rt.textContent = it.rationale;
          info.append(rt);
        }
        const right = document.createElement("div");
        right.className = "row-inline num";
        if (it.submitted_grant_id) {
          const rec = document.createElement("span");
          rec.className = "pill pill-ok";
          rec.textContent = "Recorded";
          right.append(rec);
        }
        const amtEl = document.createElement("strong");
        amtEl.textContent = fmtUsd(it.amount_usd);
        right.append(amtEl);
        row.append(info, right);
        ul.append(row);
      }
      card.append(ul);
    }
    host.append(card);
  }
}

function renderThesisSettings() {
  const s = state.overview?.settings;
  if (!s) return;
  $("set-daf-provider").value = s.daf_provider || "";
  $("set-annual-target").value = s.annual_giving_target_usd || "";
  $("set-review-cadence").value = s.review_cadence_months || 12;
  $("set-marginal-rate").value = s.marginal_fed_state_rate_pct ?? 37;
  $("set-ltcg-rate").value = s.ltcg_rate_pct ?? 23.8;
  $("set-thesis-notes").value = s.thesis_notes || "";

  const causes = state.overview?.causes || [];
  const sum = causes.reduce((acc, c) => acc + Number(c.target_pct || 0), 0);
  const note = $("cause-target-sum-note");
  note.textContent = `Target total: ${sum.toFixed(1)}%${Math.abs(sum - 100) > 0.5 ? " (adjust so targets add up to 100%)" : " ✓"}`;
  note.className = Math.abs(sum - 100) > 0.5 ? "card-sub text-warm" : "card-sub text-ok";

  const host = $("causes-editor-list");
  host.replaceChildren();
  for (const c of causes) {
    const row = document.createElement("div");
    row.className = "cause-edit-row";

    const nameIn = applyNoAutofill(document.createElement("input"));
    nameIn.type = "text";
    nameIn.className = "cause-name-in";
    nameIn.value = c.name;
    nameIn.setAttribute("aria-label", `Cause name for ${c.name}`);

    const pctIn = applyNoAutofill(document.createElement("input"));
    pctIn.type = "number";
    pctIn.min = "0";
    pctIn.max = "100";
    pctIn.step = "1";
    pctIn.value = String(c.target_pct ?? 0);
    pctIn.className = "cause-pct-in num";
    pctIn.style.textAlign = "right";
    pctIn.setAttribute("aria-label", `Target percent for ${c.name}`);

    const pctLbl = document.createElement("span");
    pctLbl.className = "muted";
    pctLbl.textContent = "%";

    const saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.className = "btn btn-sm";
    saveBtn.textContent = "Save";
    saveBtn.addEventListener("click", async () => {
      await apiFetch(`/api/causes/${c.id}`, {
        method: "PATCH",
        body: { name: nameIn.value.trim(), target_pct: Number(pctIn.value || 0) },
      });
      showToast({ message: `Saved cause "${nameIn.value.trim()}".` });
      await refreshAll();
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
    delBtn.setAttribute("aria-label", `Delete cause ${c.name}`);
    delBtn.append(tbIcon("close"));
    delBtn.addEventListener("click", async () => {
      const ok = await confirmAction({
        title: "Delete Cause Bucket",
        message: `Delete "${c.name}"? Organizations in this bucket will become Unassigned.`,
        confirmLabel: "Delete",
      });
      if (!ok) return;
      await apiFetch(`/api/causes/${c.id}`, { method: "DELETE" });
      await refreshAll();
    });

    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = c.color || "var(--accent)";
    sw.style.marginTop = "0";

    row.append(sw, nameIn, pctIn, pctLbl, saveBtn, delBtn);
    host.append(row);
  }
}

function populateDatalistsAndSelects() {
  const causes = state.overview?.causes || [];
  const orgs = state.overview?.organizations || [];

  const cf = $("org-cause-filter");
  const curCf = cf.value;
  cf.replaceChildren(new Option("All Causes", ""), new Option("Unassigned", "unassigned"));
  for (const c of causes) cf.append(new Option(c.name, c.id));
  cf.value = curCf;

  const orgCause = $("org-ed-cause");
  orgCause.replaceChildren(new Option("— Unassigned —", ""));
  for (const c of causes) orgCause.append(new Option(c.name, c.id));

  const dl = $("orgs-datalist");
  dl.replaceChildren();
  for (const o of orgs) {
    const opt = document.createElement("option");
    opt.value = o.name;
    dl.append(opt);
  }
}

// ── Multi-File Schwab CSV Dropzone Preview & Commit ──────────────────────────

function buildImportFormData(files, columnMap = null) {
  const fd = new FormData();
  for (const f of files || []) fd.append("files", f);
  if (columnMap && typeof columnMap === "object" && Object.keys(columnMap).length) {
    fd.append("column_map", JSON.stringify(columnMap));
  }
  return fd;
}

function clearPendingImport() {
  _importPreviewSeq += 1;
  state.pendingImportFiles = [];
  state.pendingImportPreviews = [];
  state.pendingImportColumnMap = null;
  const host = $("import-preview-host");
  if (host) {
    host.replaceChildren();
    host.hidden = true;
  }
  const input = $("csv-file-input");
  if (input) input.value = "";
}

async function previewCsvFiles(fileList, columnMap = null) {
  const files = Array.from(fileList || []).filter((f) => f && f.size > 0);
  if (!files.length) return;
  const normalizedMap =
    columnMap && typeof columnMap === "object" && Object.keys(columnMap).length ? { ...columnMap } : null;
  const seq = ++_importPreviewSeq;
  state.pendingImportFiles = files;
  state.pendingImportPreviews = [];
  state.pendingImportColumnMap = normalizedMap;
  const fd = buildImportFormData(files, normalizedMap);

  const host = $("import-preview-host");
  host.hidden = false;
  const inspectingP = document.createElement("p");
  inspectingP.className = "muted";
  inspectingP.textContent = `Inspecting ${files.length} CSV file(s) locally…`;
  host.replaceChildren(inspectingP);
  try {
    const res = await apiFetch("/api/import/preview", { method: "POST", body: fd });
    if (seq !== _importPreviewSeq) return;
    state.pendingImportPreviews = res.files || [];
    renderImportPreview();
  } catch (err) {
    if (seq !== _importPreviewSeq) return;
    state.pendingImportPreviews = [];
    const errP = document.createElement("p");
    errP.className = "text-danger";
    errP.textContent = err.message || "Failed to inspect CSV files.";
    host.replaceChildren(errP);
  }
}

function renderImportPreview() {
  const host = $("import-preview-host");
  host.replaceChildren();
  const previews = state.pendingImportPreviews;
  if (!previews.length) {
    host.hidden = true;
    return;
  }
  host.hidden = false;

  const stack = document.createElement("div");
  stack.style.cssText = "display:flex;flex-direction:column;gap:0.65rem;";
  let anyCommitable = false;
  let anyNeedsMapping = false;

  previews.forEach((p) => {
    const card = document.createElement("div");
    card.className = "preview-file-card";

    if (p.error) {
      const fnDiv = document.createElement("div");
      fnDiv.className = "strong";
      fnDiv.textContent = p.filename || "";
      const errDiv = document.createElement("div");
      errDiv.className = "text-danger";
      errDiv.textContent = p.error || "";
      card.append(fnDiv, errDiv);
      stack.append(card);
      return;
    }

    const stats = [];
    if (p.new_grants_count || p.duplicate_grants_count) {
      stats.push(`${p.new_grants_count} new grant(s) (${p.duplicate_grants_count} dup skipped)`);
    }
    if (p.backfill_dates_count) {
      stats.push(`${p.backfill_dates_count} exact date(s) will backfill existing DAF rows`);
    }
    if (p.new_contributions_count || p.duplicate_contributions_count) {
      stats.push(`${p.new_contributions_count} new contribution(s) (${p.duplicate_contributions_count} dup skipped)`);
    }
    if (p.checkpoint) {
      stats.push(`DAF balance snapshot ${fmtExactUsd(p.checkpoint.balance_usd)} as of ${p.checkpoint.as_of_date}`);
    }
    if (p.needs_mapping) {
      anyNeedsMapping = true;
    } else if (p.new_grants_count > 0 || p.new_contributions_count > 0 || p.backfill_dates_count > 0 || p.checkpoint) {
      anyCommitable = true;
    }

    const header = document.createElement("div");
    header.className = "row-inline";
    const fnStrong = document.createElement("strong");
    fnStrong.textContent = p.filename || "";
    const fmtPill = document.createElement("span");
    fmtPill.className = "pill pill-accent";
    fmtPill.textContent = p.detected_format || "";
    const statsSpan = document.createElement("span");
    statsSpan.className = "meta-inline";
    statsSpan.textContent = stats.join(" · ") || "No new rows detected";
    header.append(fnStrong, " ", fmtPill, " ", statsSpan);
    card.append(header);

    if (p.discovered_orgs?.length) {
      const orgsDiv = document.createElement("div");
      orgsDiv.className = "meta-inline";
      orgsDiv.textContent = `New organizations discovered (${p.discovered_orgs.length}): ${p.discovered_orgs.slice(0, 8).join(", ")}${p.discovered_orgs.length > 8 ? "…" : ""}`;
      card.append(orgsDiv);
    }

    for (const w of p.warnings || []) {
      const wd = document.createElement("div");
      wd.className = "meta-inline text-warm";
      wd.textContent = w;
      card.append(wd);
    }

    // Fallback interactive column mapper when dialect is unrecognized or already mapped
    const isMapped = p.detected_format === "mapped_csv";
    const hasParsedRows =
      p.new_grants_count > 0 ||
      p.duplicate_grants_count > 0 ||
      p.new_contributions_count > 0 ||
      p.duplicate_contributions_count > 0;
    if ((p.needs_mapping || isMapped) && p.headers?.length) {
      const renderMapper = () => {
        const mapWrap = document.createElement("div");
        mapWrap.className = "form-grid";
        const savedMap = state.pendingImportColumnMap || {};
        const makeSel = (labelTxt, idKey) => {
          const f = document.createElement("div");
          f.className = "field";
          const l = document.createElement("label");
          l.textContent = labelTxt;
          const s = document.createElement("select");
          s.dataset.mapKey = idKey;
          s.setAttribute("aria-label", labelTxt);
          s.append(new Option("— Skip —", ""));
          for (const h of p.headers) s.append(new Option(h, h));
          if (savedMap[idKey] && p.headers.includes(savedMap[idKey])) {
            s.value = savedMap[idKey];
          }
          f.append(l, s);
          return f;
        };
        mapWrap.append(
          makeSel("Date Column", "date"),
          makeSel("Charity / Organization Column", "organization"),
          makeSel("Amount Column", "amount"),
          makeSel("EIN Column (optional)", "ein"),
        );
        const applyMapBtn = document.createElement("button");
        applyMapBtn.type = "button";
        applyMapBtn.className = "btn btn-sm";
        applyMapBtn.textContent = "Preview with Column Map";
        applyMapBtn.addEventListener("click", () => {
          const cmap = { entry_kind: "grant" };
          mapWrap.querySelectorAll("select").forEach((s) => {
            if (s.value) cmap[s.dataset.mapKey] = s.value;
          });
          if (!cmap.date || !cmap.organization || !cmap.amount) {
            showToast({ message: "Select Date, Organization, and Amount columns first.", tone: "danger" });
            return;
          }
          previewCsvFiles(state.pendingImportFiles, cmap);
        });
        card.append(mapWrap, applyMapBtn);
      };

      if (p.needs_mapping || !hasParsedRows) {
        renderMapper();
      } else {
        const remapBtn = document.createElement("button");
        remapBtn.type = "button";
        remapBtn.className = "btn btn-sm";
        remapBtn.textContent = "Change Column Map";
        remapBtn.addEventListener("click", () => {
          remapBtn.remove();
          renderMapper();
        });
        card.append(remapBtn);
      }
    }

    stack.append(card);
  });

  const bar = document.createElement("div");
  bar.className = "row-inline";
  bar.style.justifyContent = "flex-end";

  const cancelBtn = document.createElement("button");
  cancelBtn.type = "button";
  cancelBtn.className = "btn btn-sm";
  cancelBtn.textContent = "Cancel";
  cancelBtn.addEventListener("click", () => {
    clearPendingImport();
  });

  const commitBtn = document.createElement("button");
  commitBtn.type = "button";
  commitBtn.className = "btn btn-primary btn-sm";
  commitBtn.textContent = "Import Selected Files";
  commitBtn.disabled = !anyCommitable || anyNeedsMapping;
  commitBtn.addEventListener("click", async () => {
    commitBtn.disabled = true;
    commitBtn.textContent = "Importing…";
    try {
      const fd = buildImportFormData(state.pendingImportFiles, state.pendingImportColumnMap);
      const res = await apiFetch("/api/import/commit", { method: "POST", body: fd });
      const totG = (res.files || []).reduce((s, r) => s + (r.grants_inserted || 0), 0);
      const totC = (res.files || []).reduce((s, r) => s + (r.contributions_inserted || 0), 0);
      const totBf = (res.files || []).reduce((s, r) => s + (r.dates_backfilled || 0), 0);
      const ckptCnt = (res.files || []).filter((r) => r.checkpoint_saved).length;
      const parts = [];
      if (totG) parts.push(`${totG} grant(s)`);
      if (totC) parts.push(`${totC} contribution(s)`);
      if (totBf) parts.push(`${totBf} date(s) backfilled`);
      if (ckptCnt) parts.push(`${ckptCnt} balance snapshot`);
      showToast({ message: `Imported ${parts.join(", ") || "files"} successfully.` });
      clearPendingImport();
      await refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
      commitBtn.disabled = false;
      commitBtn.textContent = "Import Selected Files";
    }
  });

  bar.append(cancelBtn, commitBtn);
  stack.append(bar);
  host.append(stack);
}

// ── Shared Effectiveness Scorecard, Markdown Audit & Dossier Renderers ───────

const SCORE_AXES = [
  { key: "score_evidence", label: "Evidence & Outcomes" },
  { key: "score_cost_effectiveness", label: "Cost-Effectiveness" },
  { key: "score_room_for_funding", label: "Room for Funding" },
  { key: "score_transparency", label: "Transparency & 990" },
  { key: "score_alignment", label: "Values Alignment" },
];

function computeAuditAverage(audit) {
  if (!audit) return null;
  const vals = SCORE_AXES.map((a) => audit[a.key]).filter((v) => v !== null && v !== undefined && !Number.isNaN(Number(v)));
  if (!vals.length) return null;
  return vals.reduce((sum, v) => sum + Number(v), 0) / vals.length;
}

const EXTERNAL_RATING_LABELS = {
  givewell: "GiveWell",
  gwwc: "GWWC",
  giving_what_we_can: "Giving What We Can",
  charity_navigator: "Charity Navigator",
  candid: "Candid / GuideStar",
  guidestar: "GuideStar",
  founders_pledge: "Founders Pledge",
  animal_charity_evaluators: "Animal Charity Evaluators",
};

function formatExternalRatingKey(rawKey) {
  const norm = String(rawKey || "").trim().toLowerCase().replace(/\s+/g, "_");
  if (EXTERNAL_RATING_LABELS[norm]) return EXTERNAL_RATING_LABELS[norm];
  return String(rawKey || "")
    .replace(/_/g, " ")
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

function scoreToneClass(score) {
  const n = Number(score);
  if (n >= 4) return "tone-ok";
  if (n <= 2) return "tone-danger";
  return "tone-warn";
}

function renderScorecardBlock(container, audit) {
  container.replaceChildren();
  if (!audit) return;

  const hasScores = SCORE_AXES.some((a) => audit[a.key] !== null && audit[a.key] !== undefined);
  const extRatings = Object.entries(audit.external_ratings || {}).filter(
    ([, val]) => val !== null && val !== undefined && String(val).trim() !== "",
  );
  if (!hasScores && !extRatings.length) return;

  const wrap = document.createElement("div");
  wrap.className = "scorecard-wrap";

  if (hasScores) {
    const grid = document.createElement("div");
    grid.className = "scorecard-bars-grid";
    for (const axis of SCORE_AXES) {
      const raw = audit[axis.key];
      const hasVal = raw !== null && raw !== undefined && !Number.isNaN(Number(raw));
      const numVal = hasVal ? Math.max(0, Math.min(5, Number(raw))) : 0;

      const meter = document.createElement("div");
      meter.className = "score-meter";
      const head = document.createElement("div");
      head.className = "score-meter-head";
      const lbl = document.createElement("span");
      lbl.className = "score-meter-label";
      lbl.textContent = axis.label;
      const val = document.createElement("span");
      val.className = "score-meter-val num";
      val.textContent = hasVal ? `${numVal} / 5` : "—";
      head.append(lbl, val);

      const track = document.createElement("div");
      track.className = "score-meter-track";
      const fill = document.createElement("div");
      fill.className = `score-meter-fill${hasVal ? ` ${scoreToneClass(numVal)}` : ""}`;
      fill.style.width = hasVal ? `${(numVal / 5) * 100}%` : "0%";
      track.append(fill);

      meter.append(head, track);
      grid.append(meter);
    }
    wrap.append(grid);
  }

  if (extRatings.length) {
    const strip = document.createElement("div");
    strip.className = "external-ratings-strip";
    for (const [k, v] of extRatings) {
      const item = document.createElement("span");
      item.className = "external-rating-item";
      const kEl = document.createElement("span");
      kEl.className = "external-rating-key";
      kEl.textContent = `${formatExternalRatingKey(k)}:`;
      const vEl = document.createElement("span");
      vEl.textContent = String(v);
      item.append(kEl, vEl);
      strip.append(item);
    }
    wrap.append(strip);
  }

  container.append(wrap);
}

function renderAuditEntryCard(audit, { showScores = true } = {}) {
  const card = document.createElement("div");
  card.className = "audit-entry-card";

  const head = document.createElement("div");
  head.className = "audit-entry-head";
  const left = document.createElement("div");
  left.className = "row-inline";
  const vPill = document.createElement("span");
  vPill.className = `pill ${verdictPillClass(audit.verdict)}`;
  vPill.textContent = verdictLabel(audit.verdict);
  left.append(vPill);

  const avg = computeAuditAverage(audit);
  if (avg !== null) {
    const sPill = document.createElement("span");
    sPill.className = "pill pill-muted num";
    sPill.textContent = `${avg.toFixed(1)}/5`;
    left.append(sPill);
  }

  const meta = document.createElement("span");
  meta.className = "meta-inline num";
  meta.style.marginTop = "0";
  meta.textContent = `${audit.reviewed_at || ""}${audit.created_by ? ` · by ${audit.created_by}` : ""}`;
  head.append(left, meta);
  card.append(head);

  if (showScores) {
    const parts = SCORE_AXES.filter((a) => audit[a.key] !== null && audit[a.key] !== undefined).map(
      (a) => `${a.label.split(" ")[0]} ${audit[a.key]}/5`,
    );
    if (parts.length) {
      const line = document.createElement("div");
      line.className = "audit-mini-scores num";
      line.textContent = parts.join(" · ");
      card.append(line);
    }
  }

  const extEntries = Object.entries(audit.external_ratings || {}).filter(
    ([, val]) => val !== null && val !== undefined && String(val).trim() !== "",
  );
  if (extEntries.length && showScores) {
    const strip = document.createElement("div");
    strip.className = "external-ratings-strip";
    strip.style.paddingTop = "0";
    strip.style.borderTop = "none";
    for (const [k, v] of extEntries) {
      const item = document.createElement("span");
      item.className = "external-rating-item";
      const kEl = document.createElement("span");
      kEl.className = "external-rating-key";
      kEl.textContent = `${formatExternalRatingKey(k)}:`;
      const vEl = document.createElement("span");
      vEl.textContent = String(v);
      item.append(kEl, vEl);
      strip.append(item);
    }
    card.append(strip);
  }

  const prose = document.createElement("div");
  prose.className = "audit-prose";
  const formatted = formatAuditMarkdown(audit.rationale_md || "");
  if (formatted) {
    renderMarkdown(prose, formatted);
  } else {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No written rationale recorded for this audit.";
    prose.append(p);
  }
  card.append(prose);
  return card;
}

function getDossierStepperContext(orgId) {
  const filtered = getFilteredOrgs();
  const all = state.overview?.organizations || [];
  const useFiltered = filtered.some((o) => o.id === orgId);
  const list = useFiltered ? filtered : all;
  const idx = list.findIndex((o) => o.id === orgId);
  const filterLabels = {
    all: "All",
    audited: "Audited",
    needs_audit: "Needs Audit",
    active: "Active",
    candidate: "Candidates",
    watch_sunset: "Watch / Trim / Sunset",
  };
  const scopeLabel = useFiltered && state.orgFilter !== "all" ? filterLabels[state.orgFilter] || "Filtered" : "";
  return { list, idx, scopeLabel };
}

function stepOrgDossier(delta) {
  if (!state.selectedOrgId) return;
  const { list, idx } = getDossierStepperContext(state.selectedOrgId);
  if (idx < 0 || list.length <= 1) return;
  const nextIdx = idx + delta;
  if (nextIdx < 0 || nextIdx >= list.length) return;
  openOrgDossier(list[nextIdx].id, { pushHistory: true });
}

async function openOrgDossier(orgId, { pushHistory = true } = {}) {
  if (!orgId) return;
  const sameOrg = state.selectedOrgId === orgId;
  state.selectedOrgId = orgId;
  state.activeOrgId = orgId;
  state.activeTab = "orgs";
  switchTab("orgs", { updateHash: false, clearOrg: false });
  syncHashState({ push: pushHistory && !sameOrg });
  const mainPane = $("workspace-main");
  if (mainPane) mainPane.scrollTop = 0;
  await loadAndRenderOrgDossier(orgId);
}

async function loadAndRenderOrgDossier(orgId) {
  const seq = ++_dossierLoadSeq;
  try {
    const org = await apiFetch(`/api/orgs/${encodeURIComponent(orgId)}`);
    if (seq !== _dossierLoadSeq || state.selectedOrgId !== orgId) return;
    state.selectedOrgDetail = org;
    $("dossier-not-found").hidden = true;
    $("dossier-content").hidden = false;
    renderOrgDossier(org);
  } catch {
    if (seq !== _dossierLoadSeq || state.selectedOrgId !== orgId) return;
    state.selectedOrgDetail = null;
    $("dossier-content").hidden = true;
    $("dossier-not-found").hidden = false;
    document.title = "Organization Not Found — Giving Planner";
  }
}

function renderOrg990Table(container, filings) {
  container.replaceChildren();
  const rows = [...(filings || [])].sort((a, b) => Number(b.tax_year) - Number(a.tax_year));
  if (!rows.length) return;

  const wrap = document.createElement("div");
  wrap.className = "table-wrapper stackable-compact";
  wrap.tabIndex = 0;
  wrap.setAttribute("role", "region");
  wrap.setAttribute("aria-label", "IRS Form 990 yearly filings");

  const table = document.createElement("table");
  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  for (const [label, isNum] of [
    ["Tax Year", false],
    ["Revenue", true],
    ["Expenses", true],
    ["Net Assets", true],
    ["Reserves", true],
    ["Filing", true],
  ]) {
    const thCol = document.createElement("th");
    thCol.scope = "col";
    if (isNum) thCol.className = "num";
    thCol.textContent = label;
    headRow.append(thCol);
  }
  thead.append(headRow);
  table.append(thead);
  const tbody = document.createElement("tbody");

  for (const f of rows) {
    const tr = document.createElement("tr");
    const th = document.createElement("th");
    th.scope = "row";
    th.className = "num";
    th.textContent = `FY${f.tax_year}`;
    const fSub = document.createElement("div");
    fSub.className = "meta-inline";
    fSub.textContent = `Form ${f.form_type || "990"}`;
    th.append(fSub);

    const tdRev = document.createElement("td");
    tdRev.dataset.label = "Revenue";
    tdRev.className = "num";
    tdRev.textContent = fmtCompactUsd(f.total_revenue_usd);

    const tdExp = document.createElement("td");
    tdExp.dataset.label = "Expenses";
    tdExp.className = "num";
    tdExp.textContent = fmtCompactUsd(f.total_expenses_usd);
    if (f.program_expenses_usd !== null && f.program_expenses_usd !== undefined && Number(f.total_expenses_usd) > 0) {
      const pSub = document.createElement("div");
      pSub.className = "meta-inline";
      pSub.textContent = `${((Number(f.program_expenses_usd) / Number(f.total_expenses_usd)) * 100).toFixed(1)}% prog`;
      tdExp.append(pSub);
    }

    const tdNet = document.createElement("td");
    tdNet.dataset.label = "Net Assets";
    tdNet.className = "num";
    tdNet.textContent = fmtCompactUsd(f.net_assets_end_usd);

    const tdRes = document.createElement("td");
    tdRes.dataset.label = "Reserves";
    tdRes.className = "num";
    if (f.months_reserves !== null && f.months_reserves !== undefined) {
      tdRes.textContent = `${f.months_reserves} mo`;
      if (Number(f.months_reserves) >= 36) tdRes.classList.add("text-warm", "strong");
    } else {
      tdRes.textContent = "—";
    }

    const tdPdf = document.createElement("td");
    tdPdf.dataset.label = "Filing";
    tdPdf.className = "num";
    const pdfHref = safeExternalUrl(f.pdf_url);
    if (pdfHref) {
      const a = document.createElement("a");
      a.className = "btn btn-sm";
      a.href = pdfHref;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      const pdfLabel = document.createElement("span");
      pdfLabel.textContent = "PDF";
      a.append(pdfLabel, tbIcon("external", "sm"));
      a.setAttribute("aria-label", `Open FY${f.tax_year} Form 990 PDF`);
      tdPdf.append(a);
    } else {
      const dash = document.createElement("span");
      dash.className = "muted";
      dash.textContent = "—";
      tdPdf.append(dash);
    }

    tr.append(th, tdRev, tdExp, tdNet, tdRes, tdPdf);
    tbody.append(tr);
  }

  table.append(tbody);
  wrap.append(table);
  container.append(wrap);
}

function renderOrgGrantsTable(container, org) {
  container.replaceChildren();
  const grants = org.grants || [];
  if (!grants.length) {
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = "No grants recorded to this organization yet.";
    container.append(p);
    return;
  }

  const wrap = document.createElement("div");
  wrap.className = "table-wrapper stackable-compact dossier-grants-wrap";
  wrap.tabIndex = 0;
  wrap.setAttribute("role", "region");
  wrap.setAttribute("aria-label", `Grants to ${org.name}`);

  const table = document.createElement("table");
  const thead = document.createElement("thead");
  const headRow = document.createElement("tr");
  for (const [label, isNum] of [
    ["Date", false],
    ["Channel & Notes", false],
    ["Amount", true],
    ["Edit", true],
  ]) {
    const thCol = document.createElement("th");
    thCol.scope = "col";
    if (isNum) thCol.className = "num";
    thCol.textContent = label;
    headRow.append(thCol);
  }
  thead.append(headRow);
  table.append(thead);
  const tbody = document.createElement("tbody");

  for (const g of grants) {
    const tr = document.createElement("tr");
    const th = document.createElement("th");
    th.scope = "row";
    th.className = "num";
    th.textContent = g.grant_date;

    const tdInfo = document.createElement("td");
    tdInfo.dataset.label = "Channel";
    const chLbl = { daf: "DAF", direct: "Direct", employer_match: "Match" }[g.channel] || g.channel;
    const badge = document.createElement("span");
    badge.className = "badge";
    badge.textContent = chLbl;
    tdInfo.append(badge);
    const notes = [g.designation, g.memo].filter(Boolean).join(" · ");
    if (notes) {
      const m = document.createElement("div");
      m.className = "meta-inline";
      m.textContent = notes;
      tdInfo.append(m);
    }

    const tdAmt = document.createElement("td");
    tdAmt.dataset.label = "Amount";
    tdAmt.className = "num strong";
    tdAmt.textContent = fmtExactUsd(g.amount_usd);

    const tdAct = document.createElement("td");
    tdAct.dataset.label = "Edit";
    tdAct.className = "num";
    const edBtn = document.createElement("button");
    edBtn.type = "button";
    edBtn.className = "btn btn-sm";
    edBtn.textContent = "Edit";
    edBtn.setAttribute("aria-label", `Edit ${g.grant_date} grant`);
    edBtn.addEventListener("click", () => openGrantModal({ ...g, org_name: org.name }));
    tdAct.append(edBtn);

    tr.append(th, tdInfo, tdAmt, tdAct);
    tbody.append(tr);
  }

  table.append(tbody);
  wrap.append(table);
  container.append(wrap);
}

function renderOrgDocumentsList(container, org, { onAfterDelete }) {
  container.replaceChildren();
  const docs = org.documents || [];
  if (!docs.length) {
    container.textContent = "No annual reports or 990 PDFs uploaded yet.";
    return;
  }
  for (const d of docs) {
    const row = document.createElement("div");
    row.className = "holding-row";
    const left = document.createElement("span");
    left.textContent = `${d.filename} (${Math.round((d.text_length || 0) / 1000)}k chars extracted)`;
    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
    delBtn.setAttribute("aria-label", `Delete document ${d.filename}`);
    delBtn.append(tbIcon("close"));
    delBtn.addEventListener("click", async () => {
      await apiFetch(`/api/orgs/${org.id}/documents/${d.id}`, { method: "DELETE" });
      await onAfterDelete();
    });
    row.append(left, delBtn);
    container.append(row);
  }
}

function renderOrgDossier(org) {
  const ovOrg = (state.overview?.organizations || []).find((o) => o.id === org.id) || {};
  const merged = { ...ovOrg, ...org };
  document.title = `${merged.name} — Giving Planner`;

  // Stepper & quick-jump select
  const { list, idx, scopeLabel } = getDossierStepperContext(merged.id);
  const jumpSel = $("dossier-org-jump");
  jumpSel.replaceChildren();
  for (const o of list) {
    const vTxt = verdictLabel(o.verdict);
    const scTxt = o.avg_score !== null && o.avg_score !== undefined ? ` ${o.avg_score.toFixed(1)}/5` : "";
    jumpSel.append(new Option(`${o.name} — ${vTxt}${scTxt}`, o.id));
  }
  if (idx >= 0) jumpSel.value = merged.id;
  $("dossier-prev-btn").disabled = idx <= 0;
  $("dossier-next-btn").disabled = idx < 0 || idx >= list.length - 1;
  $("dossier-position-label").textContent =
    idx >= 0 ? `${idx + 1} of ${list.length}${scopeLabel ? ` · ${scopeLabel}` : ""}` : "";

  const backHref = `/${buildFilterHashParams({ includeTab: true }) ? `#${buildFilterHashParams({ includeTab: true })}` : "#tab=orgs"}`;
  $("dossier-back-btn").href = backHref;
  $("dossier-not-found-back").href = backHref;

  // Hero Header
  $("dossier-org-name").textContent = merged.name;
  const vPill = $("dossier-verdict-pill");
  vPill.className = `pill ${verdictPillClass(merged.verdict)}`;
  vPill.textContent = verdictLabel(merged.verdict);

  const avgScore = merged.avg_score ?? computeAuditAverage(merged.latest_audit);
  const sPill = $("dossier-score-pill");
  if (avgScore !== null && avgScore !== undefined) {
    sPill.textContent = `${Number(avgScore).toFixed(1)} / 5`;
    sPill.hidden = false;
  } else {
    sPill.hidden = true;
  }

  // Meta line: cause swatch, status, EIN + ProPublica link, city/state, NTEE, website
  const metaLine = $("dossier-meta-line");
  metaLine.replaceChildren();
  if (merged.cause_name) {
    const causeBtn = document.createElement("button");
    causeBtn.type = "button";
    causeBtn.className = "badge";
    causeBtn.style.cursor = "pointer";
    causeBtn.title = `Filter organizations in ${merged.cause_name}`;
    const wrap = document.createElement("span");
    wrap.className = "swatch-label";
    const sw = document.createElement("span");
    sw.className = "swatch";
    sw.style.background = merged.cause_color || "var(--accent)";
    sw.style.marginTop = "0.14rem";
    const sp = document.createElement("span");
    sp.textContent = merged.cause_name;
    wrap.append(sw, sp);
    causeBtn.append(wrap);
    causeBtn.addEventListener("click", () => {
      state.orgCauseFilter = merged.cause_bucket_id || "";
      $("org-cause-filter").value = state.orgCauseFilter;
      switchTab("orgs", { pushHistory: true });
      renderOrgsTable();
    });
    metaLine.append(causeBtn);
  }
  if (merged.status) {
    const st = document.createElement("span");
    st.className = "badge";
    st.textContent = merged.status.charAt(0).toUpperCase() + merged.status.slice(1);
    metaLine.append(st);
  }
  const loc = [merged.city, merged.state].filter(Boolean).join(", ");
  const metaBits = [
    merged.ein_formatted ? `EIN ${merged.ein_formatted}` : "No EIN linked",
    loc,
    merged.ntee_code ? `NTEE ${merged.ntee_code}` : "",
  ].filter(Boolean);
  const bitsSpan = document.createElement("span");
  bitsSpan.className = "num";
  bitsSpan.textContent = metaBits.join(" · ");
  metaLine.append(bitsSpan);

  if (merged.ein) {
    const ppLink = document.createElement("a");
    ppLink.className = "inline-icon-link";
    ppLink.href = `https://projects.propublica.org/nonprofits/organizations/${encodeURIComponent(merged.ein)}`;
    ppLink.target = "_blank";
    ppLink.rel = "noopener noreferrer";
    const ppLabel = document.createElement("span");
    ppLabel.textContent = "ProPublica 990";
    ppLink.append(ppLabel, tbIcon("external", "sm"));
    metaLine.append(ppLink);
  }
  const webHref = safeExternalUrl(merged.website);
  if (webHref) {
    const wLink = document.createElement("a");
    wLink.className = "inline-icon-link";
    wLink.href = webHref;
    wLink.target = "_blank";
    wLink.rel = "noopener noreferrer";
    const wLabel = document.createElement("span");
    wLabel.textContent = "Website";
    wLink.append(wLabel, tbIcon("external", "sm"));
    metaLine.append(wLink);
  }

  // Radar Flags (omit redundant "Verdict: ..." since the verdict pill sits right in the hero title)
  const flagsRow = $("dossier-flags-row");
  flagsRow.replaceChildren();
  const flags = (merged.flags || []).filter((fl) => !/^verdict:/i.test(String(fl).trim()));
  if (flags.length) {
    flagsRow.hidden = false;
    for (const fl of flags) {
      const fp = document.createElement("span");
      fp.className = `pill ${/trim|sunset|overdue/i.test(fl) ? "pill-danger" : "pill-warn"}`;
      fp.textContent = fl;
      flagsRow.append(fp);
    }
  } else {
    flagsRow.hidden = true;
  }

  const revMeta = $("dossier-reviewed-meta");
  if (merged.latest_audit) {
    revMeta.textContent = `Audited ${merged.latest_audit.reviewed_at} · by ${merged.latest_audit.created_by}`;
  } else if (merged.last_reviewed_at) {
    revMeta.textContent = `Reviewed ${merged.last_reviewed_at}`;
  } else {
    revMeta.textContent = "Not audited yet";
  }

  // Hero KPI strip
  const kpiHost = $("dossier-kpi-grid");
  kpiHost.replaceChildren();
  const grants = merged.grants || [];
  const allTimeUsd = merged.all_time_granted_usd ?? grants.reduce((s, g) => s + Number(g.amount_usd || 0), 0);
  const trailing12m = merged.trailing_12m_usd ?? 0;
  const f990 = merged.latest_990;
  const progPct =
    merged.program_expense_pct ??
    (f990 && f990.program_expenses_usd != null && Number(f990.total_expenses_usd) > 0
      ? Number(((Number(f990.program_expenses_usd) / Number(f990.total_expenses_usd)) * 100).toFixed(1))
      : null);
  const offPct =
    merged.officer_comp_pct ??
    (f990 && f990.officer_comp_usd != null && Number(f990.total_expenses_usd) > 0
      ? Number(((Number(f990.officer_comp_usd) / Number(f990.total_expenses_usd)) * 100).toFixed(2))
      : null);

  const dossierKpis = [
    {
      label: "Your Giving (12M)",
      value: fmtUsd(trailing12m),
      sub: `All-time ${fmtUsd(allTimeUsd)} · ${grants.length} grant${grants.length === 1 ? "" : "s"}`,
    },
    {
      label: "Cadence",
      value: merged.cadence_label || (grants.length ? `${grants.length} grant(s)` : "None yet"),
      sub: merged.last_grant_date ? `Last grant ${merged.last_grant_date}` : "No grants logged",
    },
    {
      label: f990 ? `FY${f990.tax_year} Scale` : "Form 990 Scale",
      value: f990 ? fmtCompactUsd(f990.total_expenses_usd) : "—",
      sub: f990
        ? `Rev ${fmtCompactUsd(f990.total_revenue_usd)} · Net Assets ${fmtCompactUsd(f990.net_assets_end_usd)}`
        : "Click Fetch 990 below",
    },
    {
      label: "Reserve Runway",
      value: f990 && f990.months_reserves != null ? `${f990.months_reserves} mo` : "—",
      sub:
        [
          progPct != null ? `${progPct}% program` : "",
          offPct != null ? `${offPct}% officer comp` : "",
        ]
          .filter(Boolean)
          .join(" · ") || (f990 ? `Form ${f990.form_type}` : "No 990 synced"),
    },
  ];

  for (const c of dossierKpis) {
    const el = document.createElement("div");
    el.className = "kpi-card";
    const lbl = document.createElement("div");
    lbl.className = "kpi-label";
    lbl.textContent = c.label;
    const val = document.createElement("div");
    val.className = "kpi-value num";
    val.textContent = c.value;
    const sub = document.createElement("div");
    sub.className = "kpi-sub";
    sub.textContent = c.sub;
    el.append(lbl, val, sub);
    kpiHost.append(el);
  }

  // Primary Effectiveness Analysis & Scorecard
  const la = merged.latest_audit;
  const scorecardHost = $("dossier-scorecard-host");
  const analysisBody = $("dossier-analysis-body");
  const histHost = $("dossier-audit-history-host");
  const analysisSub = $("dossier-analysis-sub");

  scorecardHost.replaceChildren();
  analysisBody.replaceChildren();
  histHost.replaceChildren();

  if (la) {
    const auditCount = (merged.audits || []).length;
    analysisSub.textContent = `Latest audit ${la.reviewed_at} by ${la.created_by}${auditCount > 1 ? ` · ${auditCount} audits recorded` : ""}`;
    renderScorecardBlock(scorecardHost, la);

    const formatted = formatAuditMarkdown(la.rationale_md || merged.summary_notes || "");
    if (formatted) {
      renderMarkdown(analysisBody, formatted);
    } else {
      const p = document.createElement("p");
      p.className = "muted";
      p.textContent = "Scorecard recorded without written notes. Click Record / Update Audit or Audit with AI to add detailed analysis.";
      analysisBody.append(p);
    }

    const priorAudits = (merged.audits || []).slice(1);
    if (priorAudits.length) {
      const det = document.createElement("details");
      det.className = "audit-history-details";
      const sum = document.createElement("summary");
      sum.textContent = `Previous Audits (${priorAudits.length})`;
      const stack = document.createElement("div");
      stack.className = "audit-history-stack";
      for (const a of priorAudits) {
        stack.append(renderAuditEntryCard(a, { showScores: true }));
      }
      det.append(sum, stack);
      histHost.append(det);
    }
  } else {
    analysisSub.textContent = "No 5-axis effectiveness audit saved yet.";
    if (merged.summary_notes) {
      renderMarkdown(analysisBody, formatAuditMarkdown(merged.summary_notes));
    }
    const callout = document.createElement("div");
    callout.className = "audit-empty-callout";
    const msg = document.createElement("div");
    const msgTitle = document.createElement("strong");
    msgTitle.textContent = `Ready to evaluate ${merged.name}?`;
    const msgSub = document.createElement("div");
    msgSub.className = "meta-inline";
    msgSub.textContent = "Run an AI Giving Advisor audit (990 reserves + GiveWell/GWWC/independent reviews) or enter your own 5-axis scorecard.";
    msg.append(msgTitle, msgSub);
    const acts = document.createElement("div");
    acts.className = "row-inline";
    const aiBtn = document.createElement("button");
    aiBtn.type = "button";
    aiBtn.className = "btn btn-ai btn-sm";
    const aiLbl = document.createElement("span");
    aiLbl.textContent = "Audit with AI";
    aiBtn.append(tbIcon("robot"), aiLbl);
    aiBtn.addEventListener("click", () => promptOrgAiAudit(merged));
    const manBtn = document.createElement("button");
    manBtn.type = "button";
    manBtn.className = "btn btn-sm";
    manBtn.textContent = "Record Manual Audit";
    manBtn.addEventListener("click", () => openOrgModal(merged.id, { tab: "scorecard" }));
    acts.append(aiBtn, manBtn);
    callout.append(msg, acts);
    scorecardHost.append(callout);
  }

  // Form 990 History
  const pdfLink = $("dossier-990-pdf-link");
  const enrichBtn = $("dossier-enrich-990-btn");
  enrichBtn.textContent = f990 ? "Refresh 990" : "Fetch 990";
  if (f990) {
    const parts = [
      `FY${f990.tax_year} Form ${f990.form_type}`,
      `Rev ${fmtCompactUsd(f990.total_revenue_usd)}`,
      `Exp ${fmtCompactUsd(f990.total_expenses_usd)}`,
      `Net Assets ${fmtCompactUsd(f990.net_assets_end_usd)}`,
    ];
    if (f990.months_reserves !== null && f990.months_reserves !== undefined) {
      parts.push(`${f990.months_reserves} mo reserves`);
    }
    $("dossier-990-summary").textContent = parts.join(" · ");
    const pdfHref = safeExternalUrl(f990.pdf_url);
    if (pdfHref) {
      pdfLink.href = pdfHref;
      pdfLink.hidden = false;
    } else {
      pdfLink.hidden = true;
    }
  } else {
    $("dossier-990-summary").textContent = "Not synced yet. Click Fetch 990 or link an EIN via Edit / Score.";
    pdfLink.hidden = true;
  }
  renderOrg990MiniChart($("dossier-990-chart-host"), merged.filings_990 || []);
  renderOrg990Table($("dossier-990-table-host"), merged.filings_990 || []);

  // Grant History
  $("dossier-grants-sub").textContent = grants.length
    ? `${grants.length} grant${grants.length === 1 ? "" : "s"} · ${fmtUsd(allTimeUsd)} all-time`
    : "No grants logged yet";
  renderOrgGrantsTable($("dossier-grants-host"), merged);

  // Uploaded PDFs
  renderOrgDocumentsList($("dossier-docs-list"), merged, {
    onAfterDelete: async () => {
      await loadAndRenderOrgDossier(merged.id);
      if ($("org-modal").open && state.activeOrgId === merged.id) {
        const refreshed = await apiFetch(`/api/orgs/${merged.id}`);
        populateOrgModal(refreshed);
      }
    },
  });
}

// ── Shared Modal Autofill / Manual Toggle Controllers (toolbox-ui) ───────────

function resetAutofillCtrl(ctrl, { mode = "autofill", banner = "" } = {}) {
  if (!ctrl) return;
  ctrl.reset();
  ctrl.setMode(mode, { animate: false });
  if (banner) ctrl.setStatus(banner, { tone: "ok" });
}

let grantAutofillCtrl = null;
let contribAutofillCtrl = null;
let orgAutofillCtrl = null;

// ── Organization Detail Modal, ProPublica 990 Lookup & Audits ────────────────

function setOrgModalEditChromeVisible(isEdit) {
  $("org-modal-tabs").hidden = !isEdit;
  $("org-modal-ai-audit-btn").hidden = !isEdit;
  $("org-modal-delete-btn").hidden = !isEdit;
  $("org-990-card").hidden = !isEdit;
  $("org-docs-card").hidden = !isEdit;
  $("org-ed-enrich-btn").hidden = !isEdit;
  if (!isEdit) {
    $("org-modal-open-page-link").hidden = true;
  }
  $("org-profile-submit-btn").textContent = isEdit ? "Save Profile" : "Create Organization";
  $("org-modal-done-btn").textContent = isEdit ? "Close" : "Cancel";
}

function openAddOrgModal() {
  state.activeOrgId = "";
  state.pendingOrgNotes = "";
  setOrgModalEditChromeVisible(false);
  $("org-modal-title").textContent = "Add Organization";
  $("org-modal-sub").textContent = "Paste a charity URL, blurb, or screenshot — or enter details manually.";
  $("org-ed-name").value = "";
  $("org-ed-ein").value = "";
  $("org-ed-cause").value = "";
  $("org-ed-status").value = "candidate";
  $("org-ed-website").value = "";
  $("propublica-picker").hidden = true;
  $("propublica-picker").replaceChildren();
  switchOrgModalTab("profile");
  resetAutofillCtrl(orgAutofillCtrl, { mode: "autofill" });
  openModal($("org-modal"), { initialFocus: $("org-autofill-text") });
}

function switchOrgModalTab(tabKey) {
  state.orgModalTab = tabKey;
  document.querySelectorAll("#org-modal-tabs .modal-tab-btn").forEach((btn) => {
    const active = btn.dataset.modalTab === tabKey;
    btn.setAttribute("aria-selected", active ? "true" : "false");
  });
  swapPanel($("org-modal"), () => {
    ["analysis", "scorecard", "profile"].forEach((k) => {
      $(`org-modal-pane-${k}`).hidden = k !== tabKey;
    });
  });
}

async function openOrgModal(orgId, { tab = null } = {}) {
  state.activeOrgId = orgId;
  state.pendingOrgNotes = "";
  setOrgModalEditChromeVisible(true);
  const org = await apiFetch(`/api/orgs/${orgId}`);
  populateOrgModal(org);
  resetAutofillCtrl(orgAutofillCtrl, { mode: "manual" });
  const defaultTab = tab || ((org.audits || []).length ? "analysis" : "profile");
  switchOrgModalTab(defaultTab);
  openModal($("org-modal"));
}

function populateOrgModal(org) {
  $("org-modal-title").textContent = org.name;
  const loc = [org.city, org.state].filter(Boolean).join(", ");
  $("org-modal-sub").textContent = [
    org.ein_formatted ? `EIN ${org.ein_formatted}` : "No EIN linked yet",
    loc,
    org.ntee_code ? `NTEE ${org.ntee_code}` : "",
    `${(org.grants || []).length} grant(s) logged`,
  ].filter(Boolean).join(" · ");

  const openPageLink = $("org-modal-open-page-link");
  openPageLink.href = orgDossierUrl(org.id);
  openPageLink.hidden = state.selectedOrgId === org.id;

  $("org-ed-name").value = org.name || "";
  $("org-ed-ein").value = org.ein_formatted || org.ein || "";
  $("org-ed-cause").value = org.cause_bucket_id || "";
  $("org-ed-status").value = org.status || "active";
  $("org-ed-website").value = org.website || "";
  $("propublica-picker").hidden = true;

  // 990 summary & mini chart
  const latest = org.latest_990;
  const pdfLink = $("org-990-pdf-link");
  if (latest) {
    const parts = [
      `FY${latest.tax_year} Form ${latest.form_type}`,
      `Rev ${fmtCompactUsd(latest.total_revenue_usd)}`,
      `Exp ${fmtCompactUsd(latest.total_expenses_usd)}`,
      `Net Assets ${fmtCompactUsd(latest.net_assets_end_usd)}`,
    ];
    if (latest.months_reserves !== null && latest.months_reserves !== undefined) {
      parts.push(`${latest.months_reserves} mo reserves`);
    }
    $("org-990-summary").textContent = parts.join(" · ");
    const pdfHref = safeExternalUrl(latest.pdf_url);
    if (pdfHref) {
      pdfLink.href = pdfHref;
      pdfLink.hidden = false;
    } else {
      pdfLink.hidden = true;
    }
  } else {
    $("org-990-summary").textContent = "Not synced yet. Search ProPublica or enter a 9-digit EIN and click Fetch 990.";
    pdfLink.hidden = true;
  }
  renderOrg990MiniChart($("org-990-chart-host"), org.filings_990 || []);

  // Pre-fill latest audit values if present
  const la = org.latest_audit || {};
  $("audit-verdict").value = org.verdict && org.verdict !== "unreviewed" ? org.verdict : "keep";
  $("audit-evidence").value = la.score_evidence ?? "";
  $("audit-cost-eff").value = la.score_cost_effectiveness ?? "";
  $("audit-room").value = la.score_room_for_funding ?? "";
  $("audit-transparency").value = la.score_transparency ?? "";
  $("audit-alignment").value = la.score_alignment ?? "";
  $("audit-rationale").value = la.rationale_md || org.summary_notes || "";

  // Uploaded PDFs
  renderOrgDocumentsList($("org-docs-list"), org, {
    onAfterDelete: async () => {
      const refreshed = await apiFetch(`/api/orgs/${org.id}`);
      populateOrgModal(refreshed);
      if (state.selectedOrgId === org.id) renderOrgDossier(refreshed);
    },
  });

  // Modal Analysis & Audits pane (rendered Markdown + 5-axis scorecard!)
  const modalScHost = $("org-modal-scorecard-host");
  renderScorecardBlock(modalScHost, org.latest_audit);

  const histHost = $("org-audit-history");
  histHost.replaceChildren();
  const audits = org.audits || [];
  if (!audits.length) {
    const empty = document.createElement("div");
    empty.className = "audit-empty-callout";
    const msg = document.createElement("div");
    const msgTitle = document.createElement("strong");
    msgTitle.textContent = "No audits recorded yet";
    const msgSub = document.createElement("div");
    msgSub.className = "meta-inline";
    msgSub.textContent = "Run an AI audit or switch to Record Audit to enter a 5-axis scorecard.";
    msg.append(msgTitle, msgSub);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-sm";
    btn.textContent = "Record Audit";
    btn.addEventListener("click", () => switchOrgModalTab("scorecard"));
    empty.append(msg, btn);
    histHost.append(empty);
  } else {
    const stack = document.createElement("div");
    stack.className = "audit-history-stack";
    stack.style.marginTop = "0";
    audits.forEach((a, idx) => {
      stack.append(renderAuditEntryCard(a, { showScores: idx > 0 }));
    });
    histHost.append(stack);
  }
}

async function enrichSingleOrg(orgId, btn = null, explicitEin = "", { forceRefresh = false } = {}) {
  const origLabel = btn?.textContent || "Fetch 990";
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Fetching…";
  }
  try {
    const res = await apiFetch(`/api/orgs/${orgId}/enrich-990`, {
      method: "POST",
      body: { ein: explicitEin, force_refresh: Boolean(explicitEin || forceRefresh) },
    });
    if (res.needs_selection && res.candidates?.length) {
      await openOrgModal(orgId, { tab: "profile" });
      renderProPublicaPicker(res.candidates, orgId);
      showToast({ message: "Multiple ProPublica matches found — pick the right entity in the dialog." });
    } else {
      showToast({ message: res.cached ? "Form 990 data already up to date." : "Synced Form 990 financials from ProPublica." });
      await refreshAll();
      if ($("org-modal").open && state.activeOrgId === orgId) {
        const refreshed = await apiFetch(`/api/orgs/${orgId}`);
        populateOrgModal(refreshed);
      }
    }
  } catch (err) {
    showToast({ message: err.message, tone: "danger" });
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = origLabel;
    }
  }
}

async function uploadOrgDocument(orgId, file) {
  if (!file || !orgId) return;
  const fd = new FormData();
  fd.append("file", file);
  fd.append("doc_kind", "impact_report");
  try {
    await apiFetch(`/api/orgs/${orgId}/documents`, { method: "POST", body: fd });
    showToast({ message: `Uploaded & indexed ${file.name} for AI Advisor.` });
    if ($("org-modal").open && state.activeOrgId === orgId) {
      const refreshed = await apiFetch(`/api/orgs/${orgId}`);
      populateOrgModal(refreshed);
    }
    if (state.selectedOrgId === orgId) {
      await loadAndRenderOrgDossier(orgId);
    }
  } catch (err) {
    showToast({ message: err.message, tone: "danger" });
  }
}

function renderProPublicaPicker(candidates, orgId) {
  const box = $("propublica-picker");
  box.replaceChildren();
  box.hidden = false;
  const head = document.createElement("div");
  head.className = "strong";
  head.textContent = "Select Matching 501(c)(3) Entity:";
  box.append(head);
  for (const c of candidates) {
    const row = document.createElement("div");
    row.className = "holding-row";
    const info = document.createElement("div");
    const nameDiv = document.createElement("div");
    nameDiv.className = "strong";
    nameDiv.textContent = c.name || "";
    const metaDiv = document.createElement("div");
    metaDiv.className = "meta-inline num";
    const loc = [c.city, c.state].filter(Boolean).join(", ");
    metaDiv.textContent = `EIN ${c.ein_formatted || ""} · ${loc}${c.ntee_code ? ` · NTEE ${c.ntee_code}` : ""}`;
    info.append(nameDiv, metaDiv);
    const pickBtn = document.createElement("button");
    pickBtn.type = "button";
    pickBtn.className = "btn btn-primary btn-sm";
    pickBtn.textContent = orgId ? "Link & Fetch 990" : "Use EIN";
    pickBtn.addEventListener("click", () => {
      if (orgId) {
        enrichSingleOrg(orgId, pickBtn, c.ein);
      } else {
        if (!$("org-ed-name").value.trim() && c.name) $("org-ed-name").value = c.name;
        $("org-ed-ein").value = c.ein_formatted || c.ein || "";
        flashAutofilled($("org-ed-ein"));
        box.hidden = true;
        showToast({ message: `Selected EIN ${c.ein_formatted || c.ein} (${c.name}).` });
      }
    });
    row.append(info, pickBtn);
    box.append(row);
  }
}

function promptOrgAiAudit(org) {
  const prompt = `Please conduct a thorough effectiveness audit of **${org.name}** (org_id: \`${org.id}\`${org.ein_formatted ? `, EIN ${org.ein_formatted}` : ""}). Check its Form 990 financials & reserve runway, research independent evaluations (GiveWell, Giving What We Can, Charity Navigator, recent news/annual reports), compare it against 2–3 high-leverage alternatives in the same cause area, and emit a \`giving-proposal\` to save the 5-axis scorecard and verdict (plus any candidate alternatives if warranted).`;
  openAdvisorWithPrompt(prompt, { selected_org_id: org.id });
}

// ── Grant / Contribution / Checkpoint / Slate Modals ─────────────────────────

function applyExtractedGrantFields(ext) {
  const flashed = [];
  if (ext.org_name) {
    $("gr-org-name").value = ext.org_name;
    flashed.push($("gr-org-name"));
  }
  if (ext.tx_date) {
    $("gr-date").value = ext.tx_date;
    flashed.push($("gr-date"));
  }
  if (ext.amount_usd !== null && ext.amount_usd !== undefined && Number(ext.amount_usd) > 0) {
    $("gr-amount").value = Number(ext.amount_usd).toFixed(2);
    flashed.push($("gr-amount"));
  }
  if (ext.channel && ["daf", "direct", "employer_match"].includes(ext.channel)) {
    $("gr-channel").value = ext.channel;
    flashed.push($("gr-channel"));
  }
  if (ext.designation) {
    $("gr-designation").value = ext.designation;
    flashed.push($("gr-designation"));
  }
  if (ext.memo) {
    $("gr-memo").value = ext.memo;
    flashed.push($("gr-memo"));
  }
  flashAutofilled(flashed);
  return flashed;
}

function applyExtractedContribFields(ext) {
  const flashed = [];
  if (ext.tx_date) {
    $("cn-date").value = ext.tx_date;
    flashed.push($("cn-date"));
  }
  const kind = ext.asset_kind && ["stock", "etf_fund", "cash", "other"].includes(ext.asset_kind)
    ? ext.asset_kind
    : (ext.symbol ? "stock" : "cash");
  $("cn-asset-kind").value = kind;
  flashed.push($("cn-asset-kind"));
  if (ext.symbol) {
    $("cn-symbol").value = ext.symbol;
    flashed.push($("cn-symbol"));
  }
  if (ext.shares !== null && ext.shares !== undefined && Number(ext.shares) > 0) {
    $("cn-shares").value = ext.shares;
    flashed.push($("cn-shares"));
  }
  if (ext.amount_usd !== null && ext.amount_usd !== undefined && Number(ext.amount_usd) > 0) {
    $("cn-fmv").value = Number(ext.amount_usd).toFixed(2);
    flashed.push($("cn-fmv"));
  }
  if (ext.cost_basis_usd !== null && ext.cost_basis_usd !== undefined && Number(ext.cost_basis_usd) >= 0) {
    $("cn-basis").value = Number(ext.cost_basis_usd).toFixed(2);
    flashed.push($("cn-basis"));
  }
  if (ext.memo) {
    $("cn-memo").value = ext.memo;
    flashed.push($("cn-memo"));
  }
  flashAutofilled(flashed);
  return flashed;
}

function openGrantModal(grant = null, { defaultOrgName = "", initialMode = "", autofillBanner = "" } = {}) {
  const isEdit = Boolean(grant?.id);
  state.editingGrantId = grant?.id || "";
  $("grant-modal-title").textContent = isEdit ? "Edit Grant" : "Record Grant";
  $("gr-org-name").value = grant?.org_name || defaultOrgName || "";
  $("gr-org-name").disabled = isEdit;
  $("gr-date").value = grant?.grant_date || new Date().toISOString().slice(0, 10);
  $("gr-amount").value = grant?.amount_usd ?? "";
  $("gr-channel").value = grant?.channel || "daf";
  $("gr-status").value = grant?.status || "approved";
  $("gr-designation").value = grant?.designation || "";
  $("gr-memo").value = grant?.memo || "";
  const mode = initialMode || (isEdit ? "manual" : "autofill");
  resetAutofillCtrl(grantAutofillCtrl, { mode, banner: autofillBanner });
  openModal($("grant-modal"), {
    initialFocus: mode === "autofill" ? $("grant-autofill-text") : $("gr-org-name"),
  });
}

function openContribModal(contrib = null, { initialMode = "", autofillBanner = "" } = {}) {
  const isEdit = Boolean(contrib?.id);
  state.editingContribId = contrib?.id || "";
  $("contrib-modal-title").textContent = isEdit ? "Edit DAF Contribution" : "Log DAF Contribution";
  $("cn-date").value = contrib?.contrib_date || new Date().toISOString().slice(0, 10);
  $("cn-asset-kind").value = contrib?.asset_kind || "stock";
  $("cn-symbol").value = contrib?.symbol || "";
  $("cn-shares").value = contrib?.shares ?? "";
  $("cn-fmv").value = contrib?.fmv_usd ?? "";
  $("cn-basis").value = contrib?.cost_basis_usd ?? "";
  $("cn-memo").value = contrib?.memo || "";
  const mode = initialMode || (isEdit ? "manual" : "autofill");
  resetAutofillCtrl(contribAutofillCtrl, { mode, banner: autofillBanner });
  openModal($("contrib-modal"), {
    initialFocus: mode === "autofill" ? $("contrib-autofill-text") : $("cn-symbol"),
  });
}

function openSlateModal(slate = null) {
  state.editingSlateId = slate?.id || "";
  $("slate-modal-title").textContent = slate ? "Edit Grant Slate" : "Draft Grant Slate";
  $("sl-title").value = slate?.title || "";
  $("sl-budget").value = slate?.target_budget_usd || "";
  $("sl-notes").value = slate?.notes || "";
  const host = $("sl-items-host");
  host.replaceChildren();
  const items = slate?.items?.length ? slate.items : [{ org_id: "", amount_usd: "", designation: "", rationale: "" }];
  for (const it of items) appendSlateItemRow(host, it);
  openModal($("slate-modal"));
}

function appendSlateItemRow(host, item = {}) {
  const row = document.createElement("div");
  row.className = "preview-file-card slate-item-row";
  const top = document.createElement("div");
  top.className = "slate-item-top";

  const orgSel = document.createElement("select");
  orgSel.className = "sl-org";
  orgSel.append(new Option("Select organization…", ""));
  for (const o of state.overview?.organizations || []) {
    orgSel.append(new Option(o.name, o.id));
  }
  orgSel.value = item.org_id || "";

  const amtIn = applyNoAutofill(document.createElement("input"));
  amtIn.type = "number";
  amtIn.min = "1";
  amtIn.step = "1";
  amtIn.placeholder = "Amount ($)";
  amtIn.className = "sl-amt num";
  amtIn.value = item.amount_usd ?? "";

  const rmBtn = document.createElement("button");
  rmBtn.type = "button";
  rmBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
  rmBtn.setAttribute("aria-label", "Remove slate item");
  rmBtn.append(tbIcon("close"));
  rmBtn.addEventListener("click", () => row.remove());

  top.append(orgSel, amtIn, rmBtn);

  const ratIn = applyNoAutofill(document.createElement("input"));
  ratIn.type = "text";
  ratIn.placeholder = "Rationale / designation (optional)";
  ratIn.className = "sl-rat";
  ratIn.value = item.rationale || item.designation || "";

  row.append(top, ratIn);
  host.append(row);
}

// ── AI Giving Advisor Split-Pane, Zero-Leak Streaming & Canonical Proposals ──

function setAdvisorOpen(open, { persist = true } = {}) {
  state.advisorOpen = Boolean(open);
  if (_advisorDrawer) {
    _advisorDrawer.setOpen(state.advisorOpen, { persist });
  }
  const toggleBtn = $("toggle-advisor-btn");
  if (toggleBtn) {
    toggleBtn.setAttribute("aria-label", state.advisorOpen ? "Close AI Giving Advisor" : "Open AI Giving Advisor");
    toggleBtn.title = `${state.advisorOpen ? "Close" : "Open"} AI Giving Advisor (Ctrl/⌘+. or A)`;
  }
  if (state.advisorOpen) {
    ensureAdvisorThreadsLoaded();
  }
}

function restoreAdvisorState() {
  const savedOpen = lsGet("advisorOpen", "0") === "1";
  setAdvisorOpen(!mobileMedia.matches && savedOpen, { persist: false });
}

async function ensureAdvisorThreadsLoaded() {
  if (_advisorThreadsInFlight) return _advisorThreadsInFlight;
  _advisorThreadsInFlight = (async () => {
    const threads = await apiFetch("/api/advisor/threads");
    state.advisorThreads = threads;
    if (!threads.length) {
      const created = await apiFetch("/api/advisor/threads", { method: "POST", body: { title: "New Giving Audit" } });
      state.advisorThreads = [created];
    }
    if (!state.activeThreadId || !state.advisorThreads.some((t) => t.id === state.activeThreadId)) {
      state.activeThreadId = state.advisorThreads[0].id;
    }
    renderThreadSelect();
    await loadActiveThread();
  })().finally(() => {
    _advisorThreadsInFlight = null;
  });
  return _advisorThreadsInFlight;
}

function renderThreadSelect() {
  const sel = $("chat-thread-select");
  sel.replaceChildren();
  for (const t of state.advisorThreads) {
    sel.append(new Option(t.title || "Untitled Audit", t.id));
  }
  sel.value = state.activeThreadId;
  $("chat-delete-thread-btn").hidden = state.advisorThreads.length <= 1;
}

async function loadActiveThread() {
  if (!state.activeThreadId) return;
  state.activeThread = await apiFetch(`/api/advisor/threads/${state.activeThreadId}`);
  renderAdvisorMessages();
}

function buildToolTraceDetails(steps, { open = false } = {}) {
  if (!Array.isArray(steps) || steps.length === 0) return null;
  const details = document.createElement("details");
  details.className = "tb-tool-trace";
  if (open) details.open = true;

  const summary = document.createElement("summary");
  const toolNames = Array.from(new Set(steps.map((s) => s.tool || s.label || "tool"))).slice(0, 3);
  const sumSpan = document.createElement("span");
  sumSpan.textContent = `Ran ${steps.length} research step${steps.length === 1 ? "" : "s"} · ${toolNames.join(", ")}`;
  summary.append(sumSpan);

  const body = document.createElement("div");
  body.className = "tb-tool-body";
  for (const s of steps) {
    const line = document.createElement("code");
    const label = s.label || `${s.tool || "tool"}${s.detail ? `: ${s.detail}` : ""}`;
    const dur = s.duration ? ` (${Number(s.duration).toFixed(1)}s)` : "";
    line.textContent = `${label}${dur}`;
    body.append(line);
  }
  details.append(summary, body);
  return details;
}

function normalizeUiProposal(raw) {
  if (!raw || typeof raw !== "object") return raw;
  return {
    ...raw,
    action: raw.action || raw.proposal_type || "action",
  };
}

function renderProposalGroup(container, proposals, malformedBlocks = []) {
  if (!container) return;
  const validProps = (Array.isArray(proposals) ? proposals : []).map(normalizeUiProposal);
  const cardEntries = [];
  let batchBar = null;

  const updateBatchVisibility = () => {
    if (!batchBar) return;
    const pendingLeft = cardEntries.filter((e) => (e.prop.status || "pending") === "pending").length;
    batchBar.hidden = pendingLeft < 2;
  };

  const applyOneProposal = async (prop) => {
    const res = prop.id
      ? await apiFetch(`/api/advisor/proposals/${encodeURIComponent(prop.id)}/apply`, { method: "POST" })
      : await apiFetch("/api/advisor/apply-proposal", { method: "POST", body: prop });
    if (res.proposal) Object.assign(prop, normalizeUiProposal(res.proposal));
    else prop.status = "applied";
    updateBatchVisibility();
    showToast(res.note || res.summary || `Applied "${prop.title || prop.action}".`, { tone: "ok" });
    await refreshAll();
  };

  const dismissOneProposal = async (prop) => {
    if (prop.id) {
      await apiFetch(`/api/advisor/proposals/${encodeURIComponent(prop.id)}/dismiss`, {
        method: "POST",
      }).catch(() => undefined);
    }
    prop.status = "dismissed";
    updateBatchVisibility();
  };

  const undoOneProposal = async (prop) => {
    if (!prop.id) throw new Error("Missing proposal id for undo.");
    const res = await apiFetch(`/api/advisor/proposals/${encodeURIComponent(prop.id)}/undo`, {
      method: "POST",
    });
    if (res.proposal) Object.assign(prop, normalizeUiProposal(res.proposal));
    else prop.status = "undone";
    showToast(res.summary || `Undid "${prop.title || prop.action}".`, { tone: "accent" });
    await refreshAll();
  };

  const pendingItems = validProps.filter((p) => (p.status || "pending") === "pending");
  if (pendingItems.length >= 2) {
    batchBar = renderProposalBatchBar(pendingItems.length, {
      onApplyAll: async () => {
        const toApply = cardEntries.filter((e) => (e.prop.status || "pending") === "pending");
        if (!toApply.length) return;
        try {
          const res = await apiFetch("/api/advisor/proposals/batch-apply", {
            method: "POST",
            body: {
              proposal_ids: toApply.map((e) => e.prop.id).filter(Boolean),
              proposals: toApply.map((e) => e.prop),
            },
          });
          const byId = new Map((res.applied || []).map((p) => [p.id, normalizeUiProposal(p)]));
          const failedIds = new Set((res.failed || []).map((p) => p?.id).filter(Boolean));
          for (const entry of toApply) {
            const updated = byId.get(entry.prop.id);
            if (updated) {
              Object.assign(entry.prop, updated);
              entry.card.setProposalState("applied");
            } else if (failedIds.has(entry.prop.id)) {
              entry.prop.status = "failed";
              entry.card.setProposalState("failed");
            }
          }
          updateBatchVisibility();
          await refreshAll();
          const appliedCount = res.count || byId.size;
          if (failedIds.size > 0) {
            showToast(`Applied ${appliedCount}, ${failedIds.size} failed.`, { tone: "warm" });
          } else {
            showToast(`Applied ${appliedCount} proposals.`, { tone: "ok" });
          }
        } catch (err) {
          showToast(err.message || "Could not apply all proposals.", { tone: "danger" });
        }
      },
      onDismissAll: async () => {
        const toDismiss = cardEntries.filter((e) => (e.prop.status || "pending") === "pending");
        if (!toDismiss.length) return;
        const ids = toDismiss.map((e) => e.prop.id).filter(Boolean);
        if (ids.length) {
          await apiFetch("/api/advisor/proposals/dismiss", {
            method: "POST",
            body: { proposal_ids: ids },
          }).catch(() => undefined);
        }
        for (const entry of toDismiss) {
          entry.prop.status = "dismissed";
          entry.card.setProposalState("dismissed");
        }
        updateBatchVisibility();
      },
    });
    container.append(batchBar);
  }

  for (const prop of validProps) {
    const card = renderProposalCard(prop, {
      onApply: () => applyOneProposal(prop),
      onDismiss: () => dismissOneProposal(prop),
      onUndo: prop.id ? () => undoOneProposal(prop) : null,
      undoWindowMs: 10000,
    });
    cardEntries.push({ prop, card });
    container.append(card);
  }

  for (const rawBad of malformedBlocks || []) {
    container.append(
      renderProposalCard({
        state: "malformed",
        title: "Unparsed proposal block (click to inspect)",
        malformedRaw: rawBad,
      }),
    );
  }
}

function getLastUserPrompt() {
  const msgs = state.activeThread?.messages || [];
  for (let i = msgs.length - 1; i >= 0; i -= 1) {
    if (msgs[i].role === "user" && msgs[i].content) return msgs[i].content;
  }
  return _lastUserPrompt;
}

function renderAdvisorMessages() {
  const host = $("advisor-messages");
  host.replaceChildren();
  const msgs = state.activeThread?.messages || [];

  if (!msgs.length) {
    const empty = document.createElement("div");
    empty.className = "advisor-empty";
    const intro = document.createElement("p");
    intro.className = "muted";
    intro.style.fontSize = "0.86rem";
    intro.textContent =
      "Your sandboxed Giving Advisor can search GiveWell, Charity Navigator, and news, inspect your cached Form 990s & uploaded annual reports, and propose 1-click audits or grant slates.";
    const qp = document.createElement("div");
    qp.className = "quick-prompts";
    for (const p of QUICK_PROMPTS) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "quick-prompt-btn";
      btn.textContent = p;
      btn.addEventListener("click", () => sendAdvisorMessage(p));
      qp.append(btn);
    }
    empty.append(intro, qp);
    host.append(empty);
    return;
  }

  const lastAssistantIdx = msgs.reduce((acc, m, idx) => (m.role === "assistant" ? idx : acc), -1);
  msgs.forEach((m, idx) => {
    host.append(buildMessageNode(m, { allowRetry: idx === lastAssistantIdx }));
  });
  _chatAutoScroll?.reset();
}

function buildMessageNode(m, { allowRetry = false } = {}) {
  const wrap = document.createElement("div");
  wrap.className = `chat-msg ${m.role === "user" ? "chat-msg-user" : "chat-msg-assistant"}`;

  if (m.role === "user") {
    const body = document.createElement("div");
    body.className = "chat-body";
    body.textContent = m.content;
    wrap.append(body);
    return wrap;
  }

  const steps = m.tool_steps || m.steps || [];
  if (steps.length) {
    const trace = buildToolTraceDetails(steps, { open: false });
    if (trace) wrap.append(trace);
  }

  const sanitized = sanitizeStreamingProposals(m.content, PROPS_FENCE, { isFinal: true });
  const body = document.createElement("div");
  body.className = "chat-md";
  renderMarkdown(body, sanitized.text);
  wrap.append(body);

  if ((m.proposals || []).length || sanitized.malformedBlocks.length) {
    const stack = document.createElement("div");
    stack.className = "chat-proposals-stack";
    renderProposalGroup(stack, m.proposals || [], sanitized.malformedBlocks);
    wrap.append(stack);
  }

  const retryPrompt = allowRetry ? getLastUserPrompt() : "";
  wrap.append(
    renderTurnFooter({
      text: sanitized.text,
      model: m.model || "",
      onRetry: retryPrompt ? () => sendAdvisorMessage(retryPrompt) : null,
    }),
  );

  return wrap;
}

async function openAdvisorWithPrompt(promptText, extraCtx = {}) {
  setAdvisorOpen(true);
  await ensureAdvisorThreadsLoaded();
  if ($("org-modal").open) closeDialog($("org-modal"));
  await sendAdvisorMessage(promptText, extraCtx);
}

async function sendAdvisorMessage(messageText, extraCtx = {}) {
  const msg = String(messageText || "").trim();
  if (!msg || state.streaming) return;
  await ensureAdvisorThreadsLoaded();
  if (!state.activeThreadId) return;

  state.streaming = true;
  _lastUserPrompt = msg;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").hidden = false;
  $("advisor-input").value = "";

  const host = $("advisor-messages");
  const emptyEl = host.querySelector(".advisor-empty");
  if (emptyEl) emptyEl.remove();

  host.append(buildMessageNode({ role: "user", content: msg }));

  const liveWrap = document.createElement("div");
  liveWrap.className = "chat-msg chat-msg-assistant";
  const activityEl = document.createElement("div");
  const traceSlot = document.createElement("div");
  const bodyEl = document.createElement("div");
  bodyEl.className = "chat-md";
  const proposalSlot = document.createElement("div");
  proposalSlot.className = "chat-proposals-stack";
  const footerSlot = document.createElement("div");
  liveWrap.append(activityEl, traceSlot, bodyEl, proposalSlot, footerSlot);
  host.append(liveWrap);
  _chatAutoScroll?.reset();

  const startedAt = performance.now();
  let activityCtrl = renderLiveActivity(activityEl, { text: "Starting sandboxed advisor…", startedAt, active: true });
  const liveSteps = [];
  let traceCollapsed = false;
  let latestRaw = "";
  let lastPaint = 0;
  let renderTimer = null;

  const cancelPendingPaint = () => {
    if (renderTimer !== null) {
      window.clearTimeout(renderTimer);
      renderTimer = null;
    }
  };

  const refreshLiveTrace = ({ open = !traceCollapsed } = {}) => {
    traceSlot.replaceChildren();
    const trace = buildToolTraceDetails(liveSteps, { open });
    if (trace) traceSlot.append(trace);
  };

  const flushLiveRender = () => {
    renderTimer = null;
    const sanitized = sanitizeStreamingProposals(latestRaw, PROPS_FENCE, { isFinal: false });
    if (sanitized.text) {
      if (!traceCollapsed && liveSteps.length) {
        traceCollapsed = true;
        const det = traceSlot.querySelector("details.tb-tool-trace");
        if (det) det.open = false;
      }
      renderMarkdown(bodyEl, sanitized.text);
    }
    syncPendingProposalPlaceholder(proposalSlot, sanitized);
    _chatAutoScroll?.scrollToBottom();
  };

  try {
    const resp = await fetch(`/api/advisor/threads/${state.activeThreadId}/messages`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: msg,
        timeframe: state.timeframe,
        year: state.year ? Number(state.year) : null,
        channel: state.channel,
        custom_from: state.customFrom,
        custom_to: state.customTo,
        client_context: { active_tab: state.activeTab, ...extraCtx },
      }),
    });
    if (resp.status === 401) {
      showAuthGate();
      return;
    }
    if (!resp.ok || !resp.body) {
      const errData = await resp.json().catch(() => ({}));
      throw new Error(errData.detail || `Advisor error (${resp.status})`);
    }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const frames = buffer.split("\n\n");
      buffer = frames.pop() || "";

      for (const frame of frames) {
        let currentEvent = "message";
        let evData = "";
        for (const rawLine of frame.split("\n")) {
          const line = rawLine.trimEnd();
          if (line.startsWith("event:")) currentEvent = line.slice(6).trim();
          else if (line.startsWith("data:")) evData += line.slice(5).trim();
        }
        if (!evData) continue;
        let payload = {};
        try {
          payload = JSON.parse(evData);
        } catch {
          continue;
        }
        const kind = payload.type || currentEvent;
        if (kind === "text_delta" || kind === "delta") {
          if (kind === "text_delta") {
            latestRaw += payload.text || "";
          } else {
            latestRaw = payload.content !== undefined ? payload.content : latestRaw + (payload.text || "");
          }
          const now = Date.now();
          if (now - lastPaint >= 65) {
            cancelPendingPaint();
            lastPaint = now;
            flushLiveRender();
          } else if (renderTimer === null) {
            renderTimer = window.setTimeout(() => {
              lastPaint = Date.now();
              flushLiveRender();
            }, 65);
          }
        } else if (kind === "proposal_building") {
          syncPendingProposalPlaceholder(proposalSlot, {
            buildingProposal: payload.building !== false,
            pendingCount: payload.count || 1,
            titles: (payload.titles || []).filter(Boolean),
          });
        } else if (kind === "tool_start" || kind === "tool_end" || kind === "step") {
          const step = payload.step || {
            tool: payload.tool || "tool",
            detail: payload.detail || "",
            label: payload.label || (payload.detail ? `${payload.tool}: ${payload.detail}` : payload.tool),
            duration: payload.duration,
          };
          const idx = typeof step.index === "number" ? step.index : liveSteps.length;
          liveSteps[idx] = step;
          refreshLiveTrace({ open: !traceCollapsed });
          activityCtrl = renderLiveActivity(activityEl, {
            text: step.label || step.tool || "Researching…",
            startedAt,
            active: true,
          });
        } else if (kind === "status" && payload.status === "cancelled") {
          cancelPendingPaint();
          activityCtrl.stop();
          renderLiveActivity(activityEl, { active: false });
          showToast("Cancelled AI Giving Advisor turn.", { tone: "warm" });
        } else if (kind === "error") {
          throw new Error(payload.error || payload.message || "Advisor turn failed.");
        } else if (kind === "done") {
          cancelPendingPaint();
          activityCtrl.stop();
          renderLiveActivity(activityEl, { active: false });
          const fallbackSanitized = sanitizeStreamingProposals(latestRaw, PROPS_FENCE, { isFinal: true });
          const saved = payload.message || {
            role: "assistant",
            content: payload.clean_text || fallbackSanitized.text,
            proposals: payload.proposals || [],
            tool_steps: payload.steps || liveSteps,
            model: payload.model || "",
          };
          const finalText = saved.content || fallbackSanitized.text;
          renderMarkdown(bodyEl, finalText);
          proposalSlot.replaceChildren();
          const malformed = Array.isArray(payload.malformed_proposals)
            ? payload.malformed_proposals
            : fallbackSanitized.malformedBlocks;
          renderProposalGroup(proposalSlot, saved.proposals || [], malformed);
          const finalSteps = saved.tool_steps || payload.steps || liveSteps;
          if (finalSteps.length) {
            traceSlot.replaceChildren();
            const trace = buildToolTraceDetails(finalSteps, { open: false });
            if (trace) traceSlot.append(trace);
          }
          footerSlot.replaceChildren(
            renderTurnFooter({
              text: finalText,
              model: saved.model || payload.model || "",
              onRetry: () => sendAdvisorMessage(msg, extraCtx),
            }),
          );
          if (state.activeThread) {
            state.activeThread.messages = [
              ...(state.activeThread.messages || []),
              { role: "user", content: msg },
              saved,
            ];
          }
          const threads = await apiFetch("/api/advisor/threads").catch(() => null);
          if (Array.isArray(threads)) {
            state.advisorThreads = threads;
            renderThreadSelect();
          }
          _chatAutoScroll?.scrollToBottom();
        }
      }
    }
  } catch (err) {
    cancelPendingPaint();
    activityCtrl.stop();
    renderLiveActivity(activityEl, { active: false });
    const errDiv = document.createElement("div");
    errDiv.className = "text-danger";
    errDiv.textContent = err.message || "Advisor stream interrupted.";
    const rBtn = document.createElement("button");
    rBtn.type = "button";
    rBtn.className = "btn btn-sm";
    rBtn.textContent = "Retry";
    rBtn.addEventListener("click", () => sendAdvisorMessage(_lastUserPrompt, extraCtx));
    bodyEl.replaceChildren(errDiv, rBtn);
  } finally {
    cancelPendingPaint();
    activityCtrl.stop();
    state.streaming = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
    $("advisor-status").textContent = "";
  }
}

// ── Event Wiring & Bootstrap ─────────────────────────────────────────────────

function wireEvents() {
  // Dialog Safari backdrop fallbacks & close-button helpers
  document.querySelectorAll("dialog.modal-dialog").forEach((dlg) => {
    attachBackdropDismiss(dlg);
  });
  document.querySelectorAll(".modal-close-x").forEach((btn) => {
    btn.addEventListener("click", () => closeDialog(btn.closest("dialog")));
  });

  // Shared D9 pane resizer, advisor drawer, composer, and auto-scroll
  _paneResizer = initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    cssVar: "--advisor-width",
    storageKey: `${LS_PREFIX}advisorWidthPx`,
    minPx: 340,
    maxRatio: 0.72,
    minMainPx: 360,
  });

  _advisorDrawer = initAdvisorDrawer({
    layout: $("workspace-layout"),
    pane: $("advisor-pane"),
    scrim: $("advisor-scrim"),
    toggleBtn: $("toggle-advisor-btn"),
    closeBtn: $("chat-close-btn"),
    appShell: $("app-shell"),
    storageKeyOpen: `${LS_PREFIX}advisorOpen`,
    onOpen: () => {
      state.advisorOpen = true;
      ensureAdvisorThreadsLoaded();
    },
    onClose: () => {
      state.advisorOpen = false;
    },
  });

  initChatComposer({
    textarea: $("advisor-input"),
    form: $("advisor-form"),
    onSubmit: (val) => sendAdvisorMessage(val),
  });

  _chatAutoScroll = initChatAutoScroll($("advisor-messages"));

  // Shared D7 keyboard shortcuts dialog
  _shortcutsCtrl = initShortcutsDialog({
    dialog: $("shortcuts-dialog"),
    appShell: $("app-shell"),
    shortcuts: [
      { description: "Toggle AI Giving Advisor", keys: ["Ctrl/⌘+.", "A"] },
      { description: "Switch workspace tabs", keys: ["1", "2", "3", "4"] },
      { description: "Focus search input", keys: ["/"] },
      { description: "Previous / next org in dossier", keys: ["[", "]"] },
      { description: "Show keyboard shortcuts", keys: ["?"] },
      { description: "Close drawer or dialog", keys: ["Esc"] },
    ],
  });

  // Auth actions
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      const data = await apiFetch("/api/auth/dev-login", { method: "POST" });
      await onAuthenticated(data);
    } catch (err) {
      $("auth-error").textContent = err.message;
      $("auth-error").hidden = false;
    }
  });

  const doLogout = async () => {
    $("suite-menu")?.close?.();
    flushAllPendingDeletes();
    await apiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
    await purgeOnSignOut({ dataCachePrefix: "toolbox-giving-data-" });
    showAuthGate();
  };

  const suiteMenu = $("suite-menu");
  suiteMenu?.addEventListener("tb-logout", doLogout);
  suiteMenu?.addEventListener("tb-shortcuts", () => _shortcutsCtrl?.open());

  // Advisor thread & cancel controls
  $("chat-new-btn").addEventListener("click", async () => {
    const created = await apiFetch("/api/advisor/threads", { method: "POST", body: { title: "New Giving Audit" } });
    state.advisorThreads.unshift(created);
    state.activeThreadId = created.id;
    renderThreadSelect();
    await loadActiveThread();
  });
  $("chat-thread-select").addEventListener("change", async (e) => {
    state.activeThreadId = e.target.value;
    await loadActiveThread();
  });
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    const ok = await confirmAction({
      title: "Delete Thread",
      message: "Delete this AI Advisor conversation thread?",
      confirmLabel: "Delete",
    });
    if (!ok) return;
    await apiFetch(`/api/advisor/threads/${state.activeThreadId}`, { method: "DELETE" });
    state.activeThreadId = "";
    await ensureAdvisorThreadsLoaded();
  });
  $("chat-cancel-btn").addEventListener("click", () => {
    apiFetch("/api/advisor/cancel", { method: "POST" }).catch(() => {});
  });

  // Topbar filters
  document.querySelectorAll("#channel-segmented button").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.channel = btn.dataset.channel;
      updateChannelButtons();
      syncHashState();
      refreshAll();
    });
  });
  $("timeframe-select").addEventListener("change", (e) => {
    state.timeframe = e.target.value;
    updateTimeframeInputsVisibility();
    syncHashState();
    if (state.timeframe !== "custom") refreshAll();
  });
  $("year-select").addEventListener("change", (e) => {
    state.year = e.target.value;
    syncHashState();
    refreshAll();
  });
  const onCustomDateChange = () => {
    state.customFrom = $("custom-from-input").value;
    state.customTo = $("custom-to-input").value;
    if (state.customFrom && state.customTo) refreshAll();
  };
  $("custom-from-input").addEventListener("change", onCustomDateChange);
  $("custom-to-input").addEventListener("change", onCustomDateChange);

  // Tabs & Ledger subviews
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });
  document.querySelectorAll("#ledger-subview-segmented button").forEach((btn) => {
    btn.addEventListener("click", () => switchLedgerSubview(btn.dataset.subview));
  });

  // Overview quick buttons
  $("empty-goto-import-btn").addEventListener("click", () => switchTab("ledger"));
  $("empty-seed-sample-btn").addEventListener("click", async () => {
    await apiFetch("/api/sample/seed", { method: "POST" });
    showToast({ message: "Loaded synthetic sample giving portfolio." });
    await refreshAll();
  });
  $("clear-sample-btn").addEventListener("click", async () => {
    const ok = await confirmAction({
      title: "Clear Sample Data",
      message: "Remove all sample organizations, grants, and DAF transfers so you can import your real Schwab history?",
      confirmLabel: "Clear Sample Data",
    });
    if (!ok) return;
    try {
      await apiFetch("/api/sample/clear", { method: "POST" });
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
      return;
    }
    showToast({ message: "Cleared sample data." });
    await refreshAll();
  });
  $("rebalance-advisor-btn").addEventListener("click", () =>
    openAdvisorWithPrompt("Draft a DAF grant slate to rebalance my underweight cause buckets and deploy idle DAF balance, using my Giving Thesis and best-rated organizations."),
  );
  $("audit-overdue-advisor-btn").addEventListener("click", () =>
    openAdvisorWithPrompt("Review all flagged, overdue, high-reserve, and unreviewed organizations in my roster. Prioritize which ones I should keep, trim, or replace with higher-leverage alternatives."),
  );

  // Organizations tab controls
  $("org-search-input").addEventListener("input", (e) => {
    state.orgSearch = e.target.value;
    renderOrgsTable();
  });
  $("org-filter-select").addEventListener("change", (e) => {
    state.orgFilter = e.target.value;
    renderOrgsTable();
  });
  $("org-cause-filter").addEventListener("change", (e) => {
    state.orgCauseFilter = e.target.value;
    renderOrgsTable();
  });
  $("auto-assign-causes-btn").addEventListener("click", () =>
    openAdvisorWithPrompt(
      "Review all of my organizations and actual giving history. Propose a clean set of cause buckets and target weights tailored to what I actually donate to (creating any needed buckets and pruning unused defaults via delete_slugs), and assign every unassigned organization to the right cause bucket in a single 1-click update_cause_targets proposal.",
    ),
  );
  $("add-org-btn").addEventListener("click", () => {
    openAddOrgModal();
  });
  $("enrich-missing-btn").addEventListener("click", async () => {
    const btn = $("enrich-missing-btn");
    btn.disabled = true;
    btn.textContent = "Enriching 990s…";
    try {
      const res = await apiFetch("/api/orgs/enrich-missing", { method: "POST" });
      const banner = $("enrich-status-banner");
      banner.hidden = false;
      const parts = [];
      if (res.enriched?.length) parts.push(`Synced Form 990s for ${res.enriched.length} org(s): ${res.enriched.join(", ")}.`);
      if (res.needs_review?.length) parts.push(`${res.needs_review.length} org(s) had multiple ProPublica matches — click Inspect to pick the exact EIN.`);
      if (!parts.length) parts.push("All active organizations already have cached 990 filings.");
      banner.replaceChildren();
      const row = document.createElement("div");
      row.className = "row-inline";
      row.style.justifyContent = "space-between";
      const msgSpan = document.createElement("span");
      msgSpan.textContent = parts.join(" ");
      const disBtn = document.createElement("button");
      disBtn.type = "button";
      disBtn.className = "btn-icon btn-icon-ghost";
      disBtn.setAttribute("aria-label", "Dismiss");
      disBtn.append(tbIcon("close"));
      disBtn.addEventListener("click", () => { banner.hidden = true; });
      row.append(msgSpan, disBtn);
      banner.append(row);
      await refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    } finally {
      btn.disabled = false;
      btn.textContent = "Enrich Missing 990s";
    }
  });

  // Charity Dossier controls (/orgs/<org_id>)
  const wireBackToOrgs = (el) => {
    el.addEventListener("click", (e) => {
      if (isModifiedLinkClick(e)) return;
      e.preventDefault();
      switchTab("orgs", { pushHistory: true });
    });
  };
  wireBackToOrgs($("dossier-back-btn"));
  wireBackToOrgs($("dossier-not-found-back"));

  $("dossier-prev-btn").addEventListener("click", () => stepOrgDossier(-1));
  $("dossier-next-btn").addEventListener("click", () => stepOrgDossier(1));
  $("dossier-org-jump").addEventListener("change", (e) => {
    if (e.target.value) openOrgDossier(e.target.value, { pushHistory: true });
  });
  $("dossier-copy-link-btn").addEventListener("click", async () => {
    if (!state.selectedOrgId) return;
    const url = `${window.location.origin}/orgs/${encodeURIComponent(state.selectedOrgId)}`;
    const btn = $("dossier-copy-link-btn");
    await copyText(url);
    btn.textContent = "Copied";
    window.setTimeout(() => {
      btn.textContent = "Copy Link";
    }, 1600);
    showToast("Copied charity link to clipboard.", { tone: "ok" });
  });
  $("dossier-ai-audit-btn").addEventListener("click", () => {
    const org = state.selectedOrgDetail || (state.overview?.organizations || []).find((o) => o.id === state.selectedOrgId);
    if (org) promptOrgAiAudit(org);
  });
  $("dossier-edit-btn").addEventListener("click", () => {
    if (state.selectedOrgId) openOrgModal(state.selectedOrgId, { tab: "profile" });
  });
  $("dossier-record-audit-btn").addEventListener("click", () => {
    if (state.selectedOrgId) openOrgModal(state.selectedOrgId, { tab: "scorecard" });
  });
  $("dossier-enrich-990-btn").addEventListener("click", () => {
    if (!state.selectedOrgId) return;
    const has990 = Boolean(state.selectedOrgDetail?.latest_990);
    enrichSingleOrg(state.selectedOrgId, $("dossier-enrich-990-btn"), "", { forceRefresh: has990 });
  });
  $("dossier-add-grant-btn").addEventListener("click", () => {
    const org = state.selectedOrgDetail || (state.overview?.organizations || []).find((o) => o.id === state.selectedOrgId);
    openGrantModal(null, { defaultOrgName: org?.name || "" });
  });
  $("dossier-doc-file-input").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (file && state.selectedOrgId) {
      await uploadOrgDocument(state.selectedOrgId, file);
    }
    e.target.value = "";
  });

  // Org Detail Modal actions & sub-tabs
  document.querySelectorAll("#org-modal-tabs .modal-tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchOrgModalTab(btn.dataset.modalTab));
  });
  $("org-modal-open-page-link").addEventListener("click", (e) => {
    if (isModifiedLinkClick(e)) return;
    e.preventDefault();
    const oid = state.activeOrgId;
    closeDialog($("org-modal"));
    if (oid) openOrgDossier(oid, { pushHistory: true });
  });
  $("org-modal-close-btn").addEventListener("click", () => closeDialog($("org-modal")));
  $("org-modal-done-btn").addEventListener("click", () => closeDialog($("org-modal")));
  $("org-modal-ai-audit-btn").addEventListener("click", () => {
    const org = (state.overview?.organizations || []).find((o) => o.id === state.activeOrgId);
    if (org) promptOrgAiAudit(org);
  });
  $("org-profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      name: $("org-ed-name").value.trim(),
      ein: $("org-ed-ein").value.trim(),
      cause_bucket_id: $("org-ed-cause").value || null,
      status: $("org-ed-status").value,
      website: $("org-ed-website").value.trim(),
    };
    if (!payload.name) {
      showToast({ message: "Organization name is required.", tone: "danger" });
      $("org-ed-name").focus();
      return;
    }
    if (!state.activeOrgId) {
      if (state.pendingOrgNotes) {
        payload.summary_notes = state.pendingOrgNotes;
      }
      const created = await apiFetch("/api/orgs", {
        method: "POST",
        body: payload,
      });
      state.pendingOrgNotes = "";
      closeDialog($("org-modal"));
      showToast({
        message: created.created === false
          ? `Updated existing organization "${created.name}".`
          : `Added organization "${created.name}".`,
      });
      await refreshAll();
      return;
    }
    await apiFetch(`/api/orgs/${state.activeOrgId}`, {
      method: "PATCH",
      body: payload,
    });
    showToast({ message: "Saved organization profile." });
    await refreshAll();
    const refreshed = await apiFetch(`/api/orgs/${state.activeOrgId}`);
    populateOrgModal(refreshed);
  });
  $("org-ed-enrich-btn").addEventListener("click", () => {
    if (!state.activeOrgId) return;
    enrichSingleOrg(state.activeOrgId, $("org-ed-enrich-btn"), $("org-ed-ein").value.trim());
  });
  $("org-propublica-search-btn").addEventListener("click", async () => {
    const q = $("org-ed-name").value.trim();
    if (q.length < 2) {
      showToast({ message: "Enter at least 2 characters of an organization name first.", tone: "danger" });
      $("org-ed-name").focus();
      return;
    }
    try {
      const res = await apiFetch(`/api/propublica/search?q=${encodeURIComponent(q)}`);
      if (!res.results?.length) {
        showToast({ message: `No ProPublica matches for "${q}".`, tone: "danger" });
        return;
      }
      renderProPublicaPicker(res.results, state.activeOrgId);
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    }
  });

  // Wire shared toolbox-ui Autofill / Manual controllers for Grant, Contribution & Org modals
  grantAutofillCtrl = attachAutofillPane($("grant-modal"), {
    endpoint: "/api/extract-receipt",
    mode: "autofill",
    buildRequest: ({ text, file, signal }) => {
      const fd = new FormData();
      if (file) fd.append("file", file, file.name || "receipt.png");
      if (text) fd.append("text", text);
      fd.append("entry_kind", "grant");
      return { method: "POST", credentials: "same-origin", body: fd, signal };
    },
    onExtracted: (ext, { setStatus }) => {
      if (ext.entry_kind === "contribution" && !ext.org_name && (ext.symbol || ext.shares) && !state.editingGrantId) {
        closeDialog($("grant-modal"));
        openContribModal(
          {
            contrib_date: ext.tx_date,
            asset_kind: ext.asset_kind || (ext.symbol ? "stock" : "cash"),
            symbol: ext.symbol,
            shares: ext.shares,
            fmv_usd: ext.amount_usd,
            cost_basis_usd: ext.cost_basis_usd,
            memo: ext.memo,
          },
          { initialMode: "manual", autofillBanner: "Autofilled DAF contribution — review & save." },
        );
        return [];
      }
      const flashed = applyExtractedGrantFields(ext);
      const bits = [ext.org_name, ext.amount_usd ? fmtExactUsd(ext.amount_usd) : "", ext.tx_date].filter(Boolean);
      setStatus(bits.length ? `Autofilled — review & save (${bits.join(" · ")})` : "Autofilled — review & save.", {
        tone: "ok",
      });
      return flashed;
    },
  });

  contribAutofillCtrl = attachAutofillPane($("contrib-modal"), {
    endpoint: "/api/extract-receipt",
    mode: "autofill",
    buildRequest: ({ text, file, signal }) => {
      const fd = new FormData();
      if (file) fd.append("file", file, file.name || "confirmation.png");
      if (text) fd.append("text", text);
      fd.append("entry_kind", "contribution");
      return { method: "POST", credentials: "same-origin", body: fd, signal };
    },
    onExtracted: (ext, { setStatus }) => {
      const flashed = applyExtractedContribFields(ext);
      const bits = [ext.symbol || ext.asset_kind, ext.amount_usd ? fmtExactUsd(ext.amount_usd) : "", ext.tx_date].filter(Boolean);
      setStatus(bits.length ? `Autofilled — review & save (${bits.join(" · ")})` : "Autofilled — review & save.", {
        tone: "ok",
      });
      return flashed;
    },
  });

  orgAutofillCtrl = attachAutofillPane($("org-modal"), {
    endpoint: "/api/orgs/extract",
    mode: "manual",
    buildRequest: ({ text, file, signal }) => {
      const fd = new FormData();
      if (file) fd.append("file", file, file.name || "charity.png");
      if (text) fd.append("text", text);
      return { method: "POST", credentials: "same-origin", body: fd, signal };
    },
    onExtracted: (ext, { setStatus }) => {
      const flashed = [];
      if (ext.name) {
        $("org-ed-name").value = ext.name;
        flashed.push($("org-ed-name"));
      }
      if (ext.ein_formatted || ext.ein) {
        $("org-ed-ein").value = ext.ein_formatted || ext.ein;
        flashed.push($("org-ed-ein"));
      }
      if (ext.website) {
        $("org-ed-website").value = ext.website;
        flashed.push($("org-ed-website"));
      }
      let causeId = ext.suggested_cause_id || "";
      if (!causeId && ext.suggested_cause) {
        const needle = String(ext.suggested_cause).trim().toLowerCase();
        const hit = (state.overview?.causes || []).find(
          (c) => String(c.slug || "").toLowerCase() === needle || String(c.name || "").toLowerCase() === needle,
        );
        if (hit) causeId = hit.id;
      }
      if (causeId) {
        $("org-ed-cause").value = causeId;
        flashed.push($("org-ed-cause"));
      }
      state.pendingOrgNotes = ext.notes || "";
      if (ext.propublica && !ext.propublica.matched && ext.propublica.candidates?.length) {
        renderProPublicaPicker(ext.propublica.candidates, state.activeOrgId);
      } else {
        $("propublica-picker").hidden = true;
      }
      const bits = [
        ext.name,
        ext.ein_formatted ? `EIN ${ext.ein_formatted}` : "",
        ext.propublica?.matched ? "990 verified" : "",
      ].filter(Boolean);
      setStatus(bits.length ? `Autofilled — review & save (${bits.join(" · ")})` : "Autofilled — review & save.", {
        tone: "ok",
      });
      return flashed;
    },
  });

  [
    ["grant-autofill-text", () => grantAutofillCtrl],
    ["contrib-autofill-text", () => contribAutofillCtrl],
    ["org-autofill-text", () => orgAutofillCtrl],
  ].forEach(([taId, getCtrl]) => {
    $(taId)?.addEventListener("keydown", (e) => {
      if (e.isComposing || e.keyCode === 229) return;
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        getCtrl()?.runExtract();
      }
    });
  });
  $("org-audit-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const numOrNull = (id) => {
      const v = $(id).value;
      return v === "" ? null : Number(v);
    };
    await apiFetch(`/api/orgs/${state.activeOrgId}/audits`, {
      method: "POST",
      body: {
        verdict: $("audit-verdict").value,
        score_evidence: numOrNull("audit-evidence"),
        score_cost_effectiveness: numOrNull("audit-cost-eff"),
        score_room_for_funding: numOrNull("audit-room"),
        score_transparency: numOrNull("audit-transparency"),
        score_alignment: numOrNull("audit-alignment"),
        rationale_md: $("audit-rationale").value.trim(),
      },
    });
    showToast({ message: "Saved effectiveness audit scorecard." });
    await refreshAll();
    const refreshed = await apiFetch(`/api/orgs/${state.activeOrgId}`);
    populateOrgModal(refreshed);
    switchOrgModalTab("analysis");
  });
  $("org-doc-file-input").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (file && state.activeOrgId) {
      await uploadOrgDocument(state.activeOrgId, file);
    }
    e.target.value = "";
  });
  $("org-modal-delete-btn").addEventListener("click", async () => {
    const org = (state.overview?.organizations || []).find((o) => o.id === state.activeOrgId);
    const ok = await confirmAction({
      title: "Delete Organization",
      message: `Delete "${org?.name || "this organization"}" and its associated grants and audits?`,
      confirmLabel: "Delete",
    });
    if (!ok) return;
    const deletedId = state.activeOrgId;
    await apiFetch(`/api/orgs/${deletedId}`, { method: "DELETE" });
    closeDialog($("org-modal"));
    if (state.selectedOrgId === deletedId) {
      switchTab("orgs", { pushHistory: true });
    }
    showToast({ message: "Organization deleted." });
    await refreshAll();
  });

  // CSV Dropzone & Receipt Extraction
  const dz = $("csv-dropzone");
  dz.addEventListener("dragover", (e) => {
    e.preventDefault();
    dz.classList.add("drag-over");
  });
  dz.addEventListener("dragleave", () => dz.classList.remove("drag-over"));
  dz.addEventListener("drop", (e) => {
    e.preventDefault();
    dz.classList.remove("drag-over");
    previewCsvFiles(e.dataTransfer?.files);
  });
  $("csv-file-input").addEventListener("change", (e) => {
    const files = Array.from(e.target.files || []);
    e.target.value = "";
    if (files.length) previewCsvFiles(files);
  });

  $("receipt-file-input").addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    showToast({ message: `Extracting receipt ${file.name}…` });
    try {
      const ext = await apiFetch("/api/extract-receipt", { method: "POST", body: fd });
      if (ext.entry_kind === "contribution") {
        openContribModal(
          {
            contrib_date: ext.tx_date,
            symbol: ext.symbol,
            shares: ext.shares,
            fmv_usd: ext.amount_usd,
            cost_basis_usd: ext.cost_basis_usd,
            memo: ext.memo,
            asset_kind: ext.asset_kind || (ext.symbol ? "stock" : "cash"),
          },
          { initialMode: "manual", autofillBanner: `Autofilled from ${file.name} — review & save.` },
        );
      } else {
        openGrantModal(null, {
          initialMode: "manual",
          autofillBanner: `Autofilled from ${file.name} — review & save.`,
        });
        applyExtractedGrantFields(ext);
      }
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    } finally {
      e.target.value = "";
    }
  });

  // Ledger manual add buttons & search
  $("ledger-search-input").addEventListener("input", (e) => {
    state.ledgerSearch = e.target.value;
    renderLedgerTables();
  });
  $("add-grant-btn").addEventListener("click", () => openGrantModal(null));
  $("add-contrib-btn").addEventListener("click", () => openContribModal(null));
  $("add-checkpoint-btn").addEventListener("click", () => {
    $("ck-date").value = new Date().toISOString().slice(0, 10);
    $("ck-balance").value = "";
    $("ck-notes").value = "";
    openModal($("checkpoint-modal"));
  });
  $("new-slate-btn").addEventListener("click", () => openSlateModal(null));
  $("sl-add-item-btn").addEventListener("click", () => appendSlateItemRow($("sl-items-host")));

  // Form submissions
  $("grant-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = {
      org_name: $("gr-org-name").value.trim(),
      grant_date: $("gr-date").value,
      amount_usd: Number($("gr-amount").value),
      channel: $("gr-channel").value,
      status: $("gr-status").value,
      designation: $("gr-designation").value.trim(),
      memo: $("gr-memo").value.trim(),
    };
    if (state.editingGrantId) {
      await apiFetch(`/api/grants/${state.editingGrantId}`, { method: "PATCH", body });
    } else {
      await apiFetch("/api/grants", { method: "POST", body });
    }
    closeDialog($("grant-modal"));
    showToast({ message: state.editingGrantId ? "Updated grant." : "Recorded grant." });
    await refreshAll();
  });

  $("contrib-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = {
      contrib_date: $("cn-date").value,
      asset_kind: $("cn-asset-kind").value,
      symbol: $("cn-symbol").value.trim().toUpperCase(),
      shares: $("cn-shares").value ? Number($("cn-shares").value) : null,
      fmv_usd: Number($("cn-fmv").value),
      cost_basis_usd: $("cn-basis").value !== "" ? Number($("cn-basis").value) : null,
      memo: $("cn-memo").value.trim(),
    };
    if (state.editingContribId) {
      await apiFetch(`/api/contributions/${state.editingContribId}`, { method: "PATCH", body });
    } else {
      await apiFetch("/api/contributions", { method: "POST", body });
    }
    closeDialog($("contrib-modal"));
    showToast({ message: state.editingContribId ? "Updated DAF contribution." : "Logged DAF contribution." });
    await refreshAll();
  });

  $("checkpoint-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await apiFetch("/api/daf-checkpoints", {
      method: "POST",
      body: {
        as_of_date: $("ck-date").value,
        balance_usd: Number($("ck-balance").value),
        notes: $("ck-notes").value.trim(),
      },
    });
    closeDialog($("checkpoint-modal"));
    showToast({ message: "Saved DAF balance checkpoint." });
    await refreshAll();
  });

  $("slate-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const items = [];
    $("sl-items-host").querySelectorAll(".slate-item-row").forEach((row) => {
      const oid = row.querySelector(".sl-org").value;
      const amt = Number(row.querySelector(".sl-amt").value || 0);
      const rat = row.querySelector(".sl-rat").value.trim();
      if (oid && amt > 0) items.push({ org_id: oid, amount_usd: amt, rationale: rat, designation: "" });
    });
    const body = {
      title: $("sl-title").value.trim(),
      target_budget_usd: Number($("sl-budget").value || 0),
      notes: $("sl-notes").value.trim(),
      items,
    };
    if (state.editingSlateId) {
      await apiFetch(`/api/slates/${state.editingSlateId}`, { method: "PUT", body });
    } else {
      await apiFetch("/api/slates", { method: "POST", body });
    }
    closeDialog($("slate-modal"));
    showToast({ message: "Saved Grant Slate." });
    await refreshAll();
  });

  // Thesis & Settings
  $("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    await apiFetch("/api/settings", {
      method: "PATCH",
      body: {
        daf_provider: $("set-daf-provider").value.trim(),
        annual_giving_target_usd: Number($("set-annual-target").value || 0),
        review_cadence_months: Number($("set-review-cadence").value || 12),
        marginal_fed_state_rate_pct: Number($("set-marginal-rate").value || 37),
        ltcg_rate_pct: Number($("set-ltcg-rate").value || 23.8),
        thesis_notes: $("set-thesis-notes").value,
      },
    });
    showToast({ message: "Saved Giving Policy & targets." });
    await refreshAll();
  });
  $("add-cause-btn").addEventListener("click", async () => {
    await apiFetch("/api/causes", {
      method: "POST",
      body: { name: "New Cause Bucket", target_pct: 0 },
    });
    await refreshAll();
  });
  $("settings-seed-sample-btn").addEventListener("click", async () => {
    const ok = await confirmAction({
      title: "Load Sample Data",
      message: "Load synthetic demo DAF and grant data into this empty workspace?",
      confirmLabel: "Load Sample Data",
    });
    if (!ok) return;
    await apiFetch("/api/sample/seed", { method: "POST" });
    showToast({ message: "Loaded synthetic sample data." });
    await refreshAll();
  });
  $("settings-clear-all-btn").addEventListener("click", async () => {
    const ok = await confirmAction({
      title: "Clear All Giving Data",
      message: "Permanently remove all organizations, grants, contributions, checkpoints, and slates from your workspace?",
      confirmLabel: "Clear All Data",
    });
    if (!ok) return;
    await apiFetch("/api/sample/clear?force=true", { method: "POST" });
    showToast({ message: "All workspace data cleared." });
    await refreshAll();
  });

  // App-specific keyboard shortcuts (Advisor toggle & ? shortcuts handled by toolbox-ui)
  document.addEventListener("keydown", (e) => {
    const shell = $("app-shell");
    if (!shell || shell.hidden) return;
    const tag = (e.target?.tagName || "").toLowerCase();
    const inEditable = tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable;
    const activeModal = document.querySelector("dialog:modal");
    if (activeModal) {
      if (e.key === "?" && !e.metaKey && !e.ctrlKey && !e.altKey && !inEditable && activeModal.id === "shortcuts-dialog") {
        e.preventDefault();
        closeDialog(activeModal);
      }
      return;
    }
    if (inEditable || e.metaKey || e.ctrlKey || e.altKey) return;

    if (e.key === "1") {
      switchTab("overview");
    } else if (e.key === "2") {
      switchTab("orgs");
    } else if (e.key === "3") {
      switchTab("ledger");
    } else if (e.key === "4") {
      switchTab("thesis");
    } else if (e.key === "[") {
      if (state.selectedOrgId) {
        e.preventDefault();
        stepOrgDossier(-1);
      }
    } else if (e.key === "]") {
      if (state.selectedOrgId) {
        e.preventDefault();
        stepOrgDossier(1);
      }
    } else if (e.key === "/") {
      e.preventDefault();
      if (state.activeTab === "orgs" && !state.selectedOrgId) $("org-search-input")?.focus();
      else if (state.activeTab === "ledger") $("ledger-search-input")?.focus();
      else {
        switchTab("orgs", { pushHistory: true });
        $("org-search-input")?.focus();
      }
    }
  });

  const onRouteChange = () => {
    if (state.user) {
      applyHashState({ resetDefaults: true });
      refreshAll();
    }
  };
  window.addEventListener("hashchange", onRouteChange);
  window.addEventListener("popstate", onRouteChange);
}

async function boot() {
  try {
    state.boot = JSON.parse($("boot-config")?.textContent || "{}");
  } catch {
    state.boot = {};
  }
  wireEvents();

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  const bootData = await fetchBootstrap();
  if (bootData.authenticated && bootData.user) {
    await onAuthenticated(bootData);
  } else {
    showAuthGate();
  }
}

boot();
