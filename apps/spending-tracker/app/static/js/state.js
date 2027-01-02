export const BOOT = JSON.parse(document.getElementById("boot-config")?.textContent || "{}");

export const VIEW_PREFS_KEY = "spending.viewPrefs";
export const TAB_ORDER = ["overview", "transactions", "import", "settings"];

export const state = {
  user: null,
  suite: null,
  suitePrefs: null,
  activeTab: "overview",
  scope: "combined",
  timeframe: "12m",
  year: null,
  month: "",
  customFrom: "",
  customTo: "",
  trendMode: "baseline",
  trendView: "chart",
  selectedTrendMonth: "",
  ledgerBasis: "total",
  ledgerOutliers: true,
  ledgerPageStart: -1,
  ledgerShowAllMonths: false,
  ledgerMobMonthIdx: -1,
  ledgerSelectedCell: null,
  txMobileSelectMode: false,
  ledgerSort: {
    key: "total",
    direction: "descending",
  },
  overview: null,
  portfolio: null,
  accounts: [],
  archivedAccounts: [],
  categories: [],
  rules: [],
  imports: [],
  transactions: [],
  txTotalCount: 0,
  txSummary: null,
  selectedTxIds: new Set(),
  expandedSplitTxIds: new Set(),
  pendingCsvRoutes: [],
  txSort: {
    by: "date",
    dir: "desc",
  },
  txFilters: {
    search: "",
    account_id: "",
    category_id: "",
    flow_kind: "",
    min_amount: "",
    max_amount: "",
    only_one_off: false,
    month: "",
  },
  rulesUi: {
    search: "",
    scope: "",
    category: "",
    source: "",
    sortBy: "pattern",
    sortDir: "asc",
    page: 1,
    pageSize: 25,
  },
  triageExpanded: true,
  triageVisibleCount: 40,
  aiCatExpanded: true,
  advisorStreaming: false,
  activeThreadId: "",
  threads: [],
  messages: [],
  swarmRunning: false,
  swarmSuggestions: [],
  offlineMode: false,
  pendingOfflineActions: [],
};

// Shared mutable controller / widget references initialized across modules.
export const controllers = {
  advisorPaneCtrl: null,
  shortcutsCtrl: null,
  settingsModalCtrl: null,
  googleSignInCtrl: null,
  txAutofillCtrl: null,
  txCategoryFilterPicker: null,
  txBulkCategoryPicker: null,
  ruleCategoryPicker: null,
  txAddCategoryPicker: null,
  ledgerSortCtrl: null,
};

// Late-bound cross-module action hooks wired in app.js to keep the ES module graph acyclic.
/** @type {Record<string, (...args: any[]) => any>} */
export const actions = {
  refreshAll: async () => {},
  refreshTransactions: async () => {},
  refreshPortfolioContext: async () => {},
  switchTab: () => {},
  updateOfflineUi: () => {},
  syncQueueUserScope: () => {},
  queueOwnerHeaders: (owner) => ({ "X-Toolbox-Queue-Owner": owner }),
  showAuthGate: () => {},
  renderOverviewLoadingSkeleton: () => {},
  renderPortfolioRunwayStrip: () => {},
  renderTransactionsTable: () => {},
  renderPortfolioBridge: () => {},
  renderTriageCard: () => {},
  clearDupScanPoll: () => {},
  loadAdvisorThread: async () => {},
  renderAdvisorSidebar: () => {},
  refreshAdvisorPrompts: () => {},
  onAdvisorOpened: () => {},
  openAdvisorWithPrefill: () => {},
  launchInlineCategorizer: async () => {},
  openAccountDialog: () => {},
  openCategoryDialog: () => {},
  openDeleteCategoryDialog: () => {},
  openRuleDialogFromRule: () => {},
  openRuleDialogFromTx: () => {},
  openAddTransactionDialog: () => {},
  openSplitDialog: () => {},
  openMerchantDrilldown: async () => {},
  openInspectRowsDialog: async () => {},
};

// ── URL Hash State & View Prefs Persistence (§5.5) ────────────────────────────

export function readHashState() {
  const raw = window.location.hash.replace(/^#/, "");
  const out = {};
  if (!raw) return out;
  for (const [k, v] of new URLSearchParams(raw).entries()) {
    if (v !== "") out[k] = v;
  }
  return out;
}

export function writeHashState(nextState, { replace = true } = {}) {
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(nextState || {})) {
    if (v !== undefined && v !== null && String(v).trim() !== "") {
      params.set(k, String(v).trim());
    }
  }
  const encoded = params.toString();
  const target = encoded ? `#${encoded}` : window.location.pathname + window.location.search;
  if (window.location.hash === (encoded ? `#${encoded}` : "")) return;
  if (replace) {
    history.replaceState(null, "", target);
  } else {
    history.pushState(null, "", target);
  }
}

export function persistViewState({ replace = true } = {}) {
  const payload = {
    tab: state.activeTab !== "overview" ? state.activeTab : "",
    scope: state.scope !== "combined" ? state.scope : "",
    tf: state.timeframe !== "12m" ? state.timeframe : "",
    year: (state.timeframe === "full_year" || state.timeframe === "ytd") && state.year ? String(state.year) : "",
    month: state.timeframe === "month" && state.month ? state.month : "",
    from: state.timeframe === "custom" && state.customFrom ? state.customFrom : "",
    to: state.timeframe === "custom" && state.customTo ? state.customTo : "",
  };
  writeHashState(payload, { replace });
  try {
    localStorage.setItem(
      VIEW_PREFS_KEY,
      JSON.stringify({
        scope: state.scope,
        timeframe: state.timeframe,
        year: state.year,
        month: state.month,
        customFrom: state.customFrom,
        customTo: state.customTo,
      }),
    );
  } catch {
    // ignore storage errors
  }
}

export function applyHashToState({ resetDefaults = false } = {}) {
  const h = readHashState();
  if (h.tab && TAB_ORDER.includes(h.tab)) {
    state.activeTab = h.tab;
  } else if (resetDefaults) {
    state.activeTab = "overview";
  }
  if (h.scope && ["combined", "personal", "llc"].includes(h.scope)) {
    state.scope = h.scope;
  } else if (resetDefaults) {
    state.scope = "combined";
  }
  if (h.tf && ["12m", "ytd", "full_year", "month", "custom", "all"].includes(h.tf)) {
    state.timeframe = h.tf;
  } else if (resetDefaults) {
    state.timeframe = "12m";
  }
  if (h.year && /^\d{4}$/.test(h.year)) {
    state.year = Number(h.year);
  } else if (resetDefaults) {
    state.year = null;
  }
  if (h.month && /^\d{4}-\d{2}$/.test(h.month)) {
    state.month = h.month;
  } else if (resetDefaults) {
    state.month = "";
  }
  if (h.from && /^\d{4}-\d{2}-\d{2}$/.test(h.from)) {
    state.customFrom = h.from;
  } else if (resetDefaults) {
    state.customFrom = "";
  }
  if (h.to && /^\d{4}-\d{2}-\d{2}$/.test(h.to)) {
    state.customTo = h.to;
  } else if (resetDefaults) {
    state.customTo = "";
  }

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-scope]")).forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.scope === state.scope));
  });
  const tfSel = /** @type {HTMLSelectElement | null} */ (document.getElementById("timeframe-select"));
  if (tfSel) tfSel.value = state.timeframe;
  const fromEl = /** @type {HTMLInputElement | null} */ (document.getElementById("custom-from-input"));
  if (fromEl) fromEl.value = state.customFrom;
  const toEl = /** @type {HTMLInputElement | null} */ (document.getElementById("custom-to-input"));
  if (toEl) toEl.value = state.customTo;
  actions.switchTab(state.activeTab, { updateHash: false });
}

export function restoreViewStateFromUrlAndStorage() {
  try {
    const saved = JSON.parse(localStorage.getItem(VIEW_PREFS_KEY) || "{}");
    if (["combined", "personal", "llc"].includes(saved.scope)) state.scope = saved.scope;
    if (["12m", "ytd", "full_year", "month", "custom", "all"].includes(saved.timeframe)) state.timeframe = saved.timeframe;
    if (Number.isFinite(Number(saved.year)) && Number(saved.year) > 1990) state.year = Number(saved.year);
    if (typeof saved.month === "string" && /^\d{4}-\d{2}$/.test(saved.month)) state.month = saved.month;
    if (typeof saved.customFrom === "string") state.customFrom = saved.customFrom;
    if (typeof saved.customTo === "string") state.customTo = saved.customTo;
  } catch {
    // ignore
  }
  applyHashToState({ resetDefaults: false });
}
