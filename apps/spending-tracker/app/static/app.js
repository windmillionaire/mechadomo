import {
  closeActionMenu,
  initAdvisorDrawer,
  initPaneResizer,
  initSettingsModal,
  initShortcutsDialog,
  initToolboxTimezone,
  scrollIntoViewSafe,
  swapPanel,
} from "toolbox-ui";
import {
  loadAdvisorThread,
  onAdvisorOpened,
  openAdvisorWithPrefill,
  refreshAdvisorPrompts,
  renderAdvisorSidebar,
  wireAdvisorEvents,
} from "./js/advisor.js";
import { api, buildOverviewParams, buildTransactionFilterParams, syncTimezoneCookie } from "./js/api.js";
import { bootAuthenticated, showAuthGate, wireAuthEvents } from "./js/auth.js";
import { $, isTypingTarget, syncEntityLabels } from "./js/dom.js";
import {
  initTxAutofillController,
  openAccountDialog,
  openAddTransactionDialog,
  openCategoryDialog,
  openDeleteCategoryDialog,
  openRuleDialogFromRule,
  openRuleDialogFromTx,
  wireDialogEvents,
} from "./js/modals/dialogs.js";
import { openInspectRowsDialog, openMerchantDrilldown, wireInspectEvents } from "./js/modals/inspect.js";
import { openSplitDialog, wireSplitDialogEvents } from "./js/modals/split.js";
import { offlineQueue, syncOfflineQueue, updateOfflineUi } from "./js/offline.js";
import {
  TAB_ORDER,
  actions,
  applyHashToState,
  controllers,
  persistViewState,
  restoreViewStateFromUrlAndStorage,
  state,
} from "./js/state.js";
import { launchInlineCategorizer, renderAiCategorizeCard, wireImportEvents } from "./js/views/import_csv.js";
import {
  renderOverview,
  renderOverviewLoadingSkeleton,
  renderPortfolioRunwayStrip,
  syncTimeframeControls,
  wireOverviewEvents,
} from "./js/views/overview.js";
import { renderPortfolioBridge, renderSettingsTab, wireSettingsEvents } from "./js/views/settings.js";
import { renderTransactionsTable, wireTransactionsEvents } from "./js/views/transactions.js";
import { clearDupScanPoll, renderTriageCard, wireTriageEvents } from "./js/views/triage.js";

// ── Top-Level Data Loading & Tab Coordination ─────────────────────────────────

async function refreshTransactions({ preserveScroll = false, append = false } = {}) {
  const wrapper = $("tx-table-wrapper");
  const prevScroll = (preserveScroll || append) && wrapper ? wrapper.scrollTop : 0;
  if (!append) {
    state.selectedTxIds.clear();
  }
  const params = buildTransactionFilterParams({ includePaging: true, append });
  const res = await api(`/api/transactions?${params.toString()}`);
  const fetched = res.transactions || [];
  state.transactions = append ? [...state.transactions, ...fetched] : fetched;
  state.txTotalCount = Number(res.total_count ?? state.transactions.length);
  state.txSummary = res.summary || null;
  renderTransactionsTable();
  if ((preserveScroll || append) && wrapper) {
    wrapper.scrollTop = prevScroll;
  }
}

async function refreshAll({ preserveTxScroll = false } = {}) {
  const params = buildOverviewParams();
  const [ov, rulesRes, impRes] = await Promise.all([
    api(`/api/overview?${params.toString()}`),
    api("/api/rules").catch((err) => {
      if (err?.isOffline) return { rules: state.rules };
      throw err;
    }),
    api("/api/imports").catch((err) => {
      if (err?.isOffline) return { imports: state.imports };
      throw err;
    }),
  ]);
  state.overview = ov;
  state.accounts = ov.accounts || [];
  state.archivedAccounts = ov.archived_accounts || [];
  state.categories = ov.categories_master || [];
  state.rules = rulesRes.rules || [];
  state.imports = impRes.imports || [];
  state.swarmSuggestions = ov.ai_suggestions || [];

  if (state.scope !== "combined" && state.txFilters.account_id) {
    const allAccts = [...state.accounts, ...state.archivedAccounts];
    const selAcct = allAccts.find((a) => a.id === state.txFilters.account_id);
    if (!selAcct || selAcct.entity_scope !== state.scope) {
      state.txFilters.account_id = "";
    }
  }

  syncTimeframeControls();
  syncEntityLabels();
  renderOverview();
  renderAiCategorizeCard();
  renderTriageCard();
  renderSettingsTab();
  if (!state.advisorStreaming && state.threads.length) {
    renderAdvisorSidebar();
  }
  await refreshTransactions({ preserveScroll: preserveTxScroll });
}

async function refreshPortfolioContext() {
  try {
    const res = await api("/api/portfolio-context");
    state.portfolio = res.portfolio;
  } catch {
    state.portfolio = { configured: false, connected: false, found: false };
  }
  renderPortfolioBridge();
}

function switchTab(tabName, { updateHash = true } = {}) {
  if (!tabName || !TAB_ORDER.includes(tabName)) return;
  closeActionMenu();
  state.activeTab = tabName;
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#tabs-bar .tab-btn[data-tab]"))) {
    const selected = btn.dataset.tab === tabName;
    btn.setAttribute("aria-selected", String(selected));
    if (selected) {
      scrollIntoViewSafe(btn, { block: "nearest", inline: "nearest" });
    }
  }
  swapPanel($("workspace-main"), () => {
    for (const panel of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll('#workspace-main > section[role="tabpanel"]'))) {
      panel.hidden = panel.id !== `panel-${tabName}`;
    }
  });
  const scopeBar = $("scope-filter-bar");
  if (scopeBar) {
    scopeBar.hidden = !(tabName === "overview" || tabName === "transactions");
  }
  if (updateHash) {
    persistViewState({ replace: false });
  }
}

Object.assign(actions, {
  refreshAll,
  refreshTransactions,
  refreshPortfolioContext,
  switchTab,
  updateOfflineUi,
  syncQueueUserScope: () => offlineQueue.setUserScope(state.user?.id),
  queueOwnerHeaders: (owner) => ({ "X-Toolbox-Queue-Owner": owner }),
  showAuthGate,
  renderOverviewLoadingSkeleton,
  renderPortfolioRunwayStrip,
  renderTransactionsTable,
  renderPortfolioBridge,
  renderTriageCard,
  clearDupScanPoll,
  loadAdvisorThread,
  renderAdvisorSidebar,
  refreshAdvisorPrompts,
  onAdvisorOpened,
  openAdvisorWithPrefill,
  launchInlineCategorizer,
  openAccountDialog,
  openCategoryDialog,
  openDeleteCategoryDialog,
  openRuleDialogFromRule,
  openRuleDialogFromTx,
  openAddTransactionDialog,
  openSplitDialog,
  openMerchantDrilldown,
  openInspectRowsDialog,
});

// ── Global Shell & Navigation Events ──────────────────────────────────────────

function wireSharedShortcuts({ onTabIndex, focusSearch }) {
  document.addEventListener("keydown", (e) => {
    if ($("app-shell")?.hidden) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (isTypingTarget(e.target)) return;
    if (document.querySelector("dialog:modal")) return;

    if (e.key === "/" && typeof focusSearch === "function") {
      e.preventDefault();
      focusSearch();
      return;
    }
    if (/^[1-4]$/.test(e.key) && typeof onTabIndex === "function") {
      e.preventDefault();
      onTabIndex(Number(e.key) - 1);
    }
  });
}

function wireEvents() {
  initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    cssVar: "--advisor-width",
    storageKey: "spending.advisorWidthPx",
    minPx: 340,
    maxRatio: 0.72,
    minMainPx: 360,
  });

  controllers.advisorPaneCtrl = initAdvisorDrawer({
    layout: $("workspace-layout"),
    pane: $("advisor-pane"),
    scrim: $("advisor-scrim"),
    toggleBtn: $("toggle-advisor-btn"),
    closeBtn: $("chat-close-btn"),
    appShell: $("app-shell"),
    storageKeyOpen: "spending.advisorOpen",
    breakpointPx: 960,
    onOpen: () => actions.onAdvisorOpened(),
  });

  controllers.shortcutsCtrl = initShortcutsDialog({
    dialog: $("shortcuts-dialog"),
    appShell: $("app-shell"),
    title: "Keyboard Shortcuts",
    shortcuts: [
      { keys: ["Cmd/Ctrl + .", "a"], description: "Toggle AI Advisor" },
      { keys: ["/"], description: "Focus search" },
      { keys: ["1–4"], description: "Switch sections" },
      { keys: [","], description: "Open Settings" },
      { keys: ["Esc"], description: "Close drawer / modal" },
      { keys: ["?"], description: "Toggle this cheatsheet" },
    ],
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && controllers.shortcutsCtrl?.dialog?.open) {
      e.preventDefault();
      controllers.shortcutsCtrl.close();
    }
  });

  controllers.settingsModalCtrl = initSettingsModal({
    appShell: $("app-shell"),
    onSuiteSaved: async (suitePrefs) => {
      state.suitePrefs = suitePrefs || null;
      initToolboxTimezone(state.suitePrefs);
      if (state.user) await refreshAll();
    },
    onAppSaved: async () => {
      if (state.user) await refreshAll();
    },
    onDeepLink: (detail) => {
      if (detail?.tab) switchTab(detail.tab);
    },
    onDataChanged: async () => {
      if (state.user) await refreshAll();
    },
    onBridgeRefreshed: (_bridge, res) => {
      if (res?.portfolio) {
        state.portfolio = res.portfolio;
        renderPortfolioBridge();
      }
    },
  });

  initTxAutofillController();
  restoreViewStateFromUrlAndStorage();

  let lastNavUrl = "";
  let navDedupeTimer = 0;
  const onHistoryNav = () => {
    const cur = `${window.location.pathname}${window.location.search}${window.location.hash}`;
    if (cur === lastNavUrl) return;
    lastNavUrl = cur;
    clearTimeout(navDedupeTimer);
    navDedupeTimer = window.setTimeout(() => {
      lastNavUrl = "";
    }, 0);
    const prevScope = state.scope;
    const prevTf = state.timeframe;
    const prevYear = state.year;
    const prevMonth = state.month;
    const prevFrom = state.customFrom;
    const prevTo = state.customTo;
    applyHashToState({ resetDefaults: true });
    if (
      state.user &&
      (
        prevScope !== state.scope ||
        prevTf !== state.timeframe ||
        prevYear !== state.year ||
        prevMonth !== state.month ||
        prevFrom !== state.customFrom ||
        prevTo !== state.customTo
      )
    ) {
      refreshAll();
    }
  };
  window.addEventListener("popstate", onHistoryNav);
  window.addEventListener("hashchange", onHistoryNav);

  wireSharedShortcuts({
    onTabIndex: (idx) => {
      const target = TAB_ORDER[idx];
      if (target) switchTab(target);
    },
    focusSearch: () => {
      if (state.activeTab === "settings") {
        $("rules-search")?.focus();
      } else {
        if (state.activeTab !== "transactions") switchTab("transactions");
        $("tx-search")?.focus();
      }
    },
  });

  $("offline-sync-btn")?.addEventListener("click", () => {
    syncOfflineQueue({ silent: false });
  });

  window.addEventListener("online", () => {
    if (state.user) syncOfflineQueue({ silent: true });
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      initToolboxTimezone(state.suitePrefs);
      if (state.user && (state.offlineMode || state.pendingOfflineActions.length)) {
        syncOfflineQueue({ silent: true });
      }
    }
  });

  // Tabs (with keyboard Left/Right arrow navigation, strictly scoped to Spending's tab bar)
  const tabs = /** @type {HTMLElement[]} */ ([...document.querySelectorAll("#tabs-bar .tab-btn[data-tab]")]);
  tabs.forEach((btn, idx) => {
    btn.addEventListener("click", () => {
      if (!btn.dataset.tab) return;
      switchTab(btn.dataset.tab);
    });
    btn.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        e.preventDefault();
        const next = tabs[(idx + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length];
        if (!next?.dataset.tab) return;
        next.focus();
        switchTab(next.dataset.tab);
      }
    });
  });

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-jump-tab]")).forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.jumpTab));
  });

  // Scope & Timeframe controls
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-scope]")).forEach((btn) => {
    btn.addEventListener("click", async () => {
      state.scope = btn.dataset.scope;
      document.querySelectorAll("[data-scope]").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
      persistViewState({ replace: true });
      await refreshAll();
    });
  });

  $("timeframe-select").addEventListener("change", async (e) => {
    state.timeframe = e.target.value;
    state.txFilters.month = "";
    persistViewState({ replace: true });
    await refreshAll();
  });
  $("year-select").addEventListener("change", async (e) => {
    state.year = Number(e.target.value);
    state.txFilters.month = "";
    persistViewState({ replace: true });
    await refreshAll();
  });
  $("month-select").addEventListener("change", async (e) => {
    state.month = e.target.value;
    state.txFilters.month = "";
    persistViewState({ replace: true });
    await refreshAll();
  });
  $("custom-from-input").addEventListener("change", async (e) => {
    state.customFrom = e.target.value;
    state.txFilters.month = "";
    persistViewState({ replace: true });
    if (state.timeframe === "custom") await refreshAll();
  });
  $("custom-to-input").addEventListener("change", async (e) => {
    state.customTo = e.target.value;
    state.txFilters.month = "";
    persistViewState({ replace: true });
    if (state.timeframe === "custom") await refreshAll();
  });

  wireAuthEvents();
  wireOverviewEvents();
  wireTriageEvents();
  wireTransactionsEvents();
  wireImportEvents();
  wireSettingsEvents();
  wireDialogEvents();
  wireSplitDialogEvents();
  wireInspectEvents();
  wireAdvisorEvents();
}

// ── Boot ──────────────────────────────────────────────────────────────────────

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}

syncTimezoneCookie();
wireEvents();
bootAuthenticated();
