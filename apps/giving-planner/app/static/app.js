/* Giving Planner — Thin Entrypoint: Refresh Coordinator, Hook Registration, Global Events & Boot */

import {
  attachBackdropDismiss,
  closeDialog,
  fetchBootstrap,
  getEffectiveTimezone,
  initSettingsModal,
  initShortcutsDialog,
  initToolboxTimezone,
} from "toolbox-ui";
import {
  initAdvisorShell,
  openAdvisorWithPrompt,
  promptOrgAiAudit,
  restoreAdvisorState,
  wireAdvisorEvents,
} from "./js/advisor.js";
import { apiFetch } from "./js/api.js";
import { onAuthenticated, showAuthGate, wireAuthEvents } from "./js/auth.js";
import { $, confirmAction, showToast } from "./js/dom.js";
import {
  clearPendingImport,
  openCsvImportModal,
  renderImportHistory,
  wireCsvDropzoneEvents,
} from "./js/import_csv.js";
import { openCompareView, renderCompareView, wireCompareViewEvents } from "./js/modals/compare_modal.js";
import {
  addOrgToDraftSlate,
  openContribModal,
  openGrantModal,
  openSlateModal,
  wireEntryModalEvents,
} from "./js/modals/entry_modals.js";
import {
  openAddOrgModal,
  openOrgModal,
  populateOrgModal,
  renderProPublicaPicker,
  wireOrgModalEvents,
} from "./js/modals/org_modal.js";
import {
  applyHashState,
  switchLedgerSubview,
  switchTab,
  syncHashState,
  updateChannelButtons,
  updateTimeframeInputsVisibility,
} from "./js/routing.js";
import { appHooks, state } from "./js/state.js";
import {
  renderLedgerScopeNote,
  renderLedgerTables,
  renderSlates,
  renderTaxSheet,
  wireLedgerEvents,
} from "./js/views/ledger.js";
import {
  loadAndRenderOrgDossier,
  openOrgDossier,
  renderOrgDossier,
  stepOrgDossier,
  wireDossierEvents,
} from "./js/views/org_dossier.js";
import { renderOrgsTable, wireOrgsEvents } from "./js/views/orgs.js";
import {
  populateDatalistsAndSelects,
  renderOverview,
  renderTopbarAndYears,
  wireOverviewEvents,
} from "./js/views/overview.js";
import { renderThesisSettings, wireThesisEvents } from "./js/views/thesis.js";

let _shortcutsCtrl = null;
let _lastTz = "";
let _taxSheetLoadSeq = 0;
let _grantsLoadSeq = 0;

async function refreshTaxSheet() {
  const ov = state.overview;
  if (!ov) return;
  const years = ov.available_years?.length ? ov.available_years : [new Date().getFullYear()];
  if (!state.taxYear || !years.map(String).includes(String(state.taxYear))) {
    state.taxYear =
      state.timeframe === "full_year" && state.year && years.map(String).includes(String(state.year))
        ? String(state.year)
        : String(years[0]);
  }
  const yr = String(state.taxYear);
  const yrFrom = `${yr}-01-01`;
  const yrTo = `${yr}-12-31`;
  const seq = ++_taxSheetLoadSeq;

  if (ov.date_from === yrFrom && ov.date_to === yrTo && state.channel === "all") {
    state.taxSheetGrants = state.grants;
    state.taxSheetContribs = state.contributions;
    renderTaxSheet();
    return;
  }

  const [yrGrants, yrContribs] = await Promise.all([
    apiFetch(`/api/grants?date_from=${encodeURIComponent(yrFrom)}&date_to=${encodeURIComponent(yrTo)}&channel=all`),
    apiFetch(`/api/contributions?date_from=${encodeURIComponent(yrFrom)}&date_to=${encodeURIComponent(yrTo)}`),
  ]);
  if (seq !== _taxSheetLoadSeq) return;
  state.taxSheetGrants = yrGrants;
  state.taxSheetContribs = yrContribs;
  renderTaxSheet();
}

async function refreshGrantsOnly() {
  const ov = state.overview;
  const grantQs = new URLSearchParams();
  if (ov?.date_from) grantQs.set("date_from", ov.date_from);
  if (ov?.date_to) grantQs.set("date_to", ov.date_to);
  if (state.channel && state.channel !== "all") {
    grantQs.set("channel", state.channel);
  }
  const seq = ++_grantsLoadSeq;
  const grants = await apiFetch(`/api/grants?${grantQs.toString()}`);
  if (seq !== _grantsLoadSeq) return;
  state.grants = grants;
  renderLedgerTables();
}

async function refreshAll() {
  const qs = new URLSearchParams({ timeframe: state.timeframe });
  if (state.timeframe === "full_year" && state.year) qs.set("year", state.year);
  if (state.timeframe === "custom" && state.customFrom && state.customTo) {
    qs.set("custom_from", state.customFrom);
    qs.set("custom_to", state.customTo);
  }
  const overview = await apiFetch(`/api/overview?${qs.toString()}`);
  state.overview = overview;

  const grantQs = new URLSearchParams();
  const contribQs = new URLSearchParams();
  if (overview.date_from) {
    grantQs.set("date_from", overview.date_from);
    contribQs.set("date_from", overview.date_from);
  }
  if (overview.date_to) {
    grantQs.set("date_to", overview.date_to);
    contribQs.set("date_to", overview.date_to);
  }
  if (state.channel && state.channel !== "all") {
    grantQs.set("channel", state.channel);
  }

  const grantsSeq = ++_grantsLoadSeq;
  const [grants, contributions] = await Promise.all([
    apiFetch(`/api/grants?${grantQs.toString()}`),
    apiFetch(`/api/contributions?${contribQs.toString()}`),
  ]);
  if (grantsSeq === _grantsLoadSeq) {
    state.grants = grants;
  }
  state.contributions = contributions;

  renderTopbarAndYears();
  renderOverview();
  renderOrgsTable();
  renderImportHistory();
  renderLedgerTables();
  renderSlates();
  renderThesisSettings();
  populateDatalistsAndSelects();
  await refreshTaxSheet();
  if (state.selectedOrgId) {
    await loadAndRenderOrgDossier(state.selectedOrgId);
  }
  if (state.compareViewOpen) {
    renderCompareView();
  }
}

Object.assign(appHooks, {
  showAuthGate,
  refreshAll,
  refreshGrantsOnly,
  refreshTaxSheet,
  renderLedgerScopeNote,
  clearPendingImport,
  openCsvImportModal,
  restoreAdvisorState,
  openAdvisorWithPrompt,
  promptOrgAiAudit,
  openOrgDossier,
  loadAndRenderOrgDossier,
  renderOrgDossier,
  renderOrgsTable,
  openOrgModal,
  openAddOrgModal,
  populateOrgModal,
  renderProPublicaPicker,
  openGrantModal,
  openContribModal,
  openSlateModal,
  openCompareView,
  addOrgToDraftSlate,
});

function wireEvents() {
  // Dialog Safari backdrop fallbacks & close-button helpers
  document.querySelectorAll("dialog.modal-dialog").forEach((dlg) => {
    if (dlg instanceof HTMLDialogElement) attachBackdropDismiss(dlg);
  });
  document.querySelectorAll(".modal-close-x").forEach((btn) => {
    btn.addEventListener("click", () => {
      const dlg = btn.closest("dialog");
      if (dlg instanceof HTMLDialogElement) closeDialog(dlg);
    });
  });

  // Shared D7 keyboard shortcuts dialog
  _shortcutsCtrl = initShortcutsDialog({
    dialog: $("shortcuts-dialog"),
    appShell: $("app-shell"),
    shortcuts: [
      { description: "Toggle AI Giving Advisor", keys: ["Ctrl/⌘+.", "A"] },
      { description: "Open Settings", keys: [","] },
      { description: "Switch workspace tabs", keys: ["1", "2", "3", "4"] },
      { description: "Focus search input", keys: ["/"] },
      { description: "Previous / next org in dossier", keys: ["[", "]"] },
      { description: "Show keyboard shortcuts", keys: ["?"] },
      { description: "Close drawer or dialog", keys: ["Esc"] },
    ],
  });

  // Unified Suite & App Settings Modal (uses toolbox-ui default fetch wrapper)
  initSettingsModal({
    appShell: $("app-shell"),
    onSuiteSaved: async (prefs) => {
      state.suitePrefs = prefs || null;
      _lastTz = initToolboxTimezone(state.suitePrefs);
      await refreshAll();
    },
    onAppSaved: async () => {
      await refreshAll();
    },
    onDataChanged: async () => {
      await refreshAll();
    },
    onBridgeRefreshed: async () => {
      await refreshAll();
    },
    onDeepLink: ({ tab }) => {
      if (tab) switchTab(tab);
    },
  });

  // Feature-module event wiring
  initAdvisorShell();
  wireAdvisorEvents();
  wireAuthEvents({
    onShortcuts: () => _shortcutsCtrl?.open(),
  });
  wireOverviewEvents();
  wireOrgsEvents();
  wireDossierEvents();
  wireOrgModalEvents();
  wireCompareViewEvents();
  wireEntryModalEvents();
  wireLedgerEvents();
  wireCsvDropzoneEvents();
  wireThesisEvents();

  // Grants -> Ledger channel filter (reloads only Grants table, never Overview)
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#ledger-channel-segmented button")).forEach((btn) => {
    btn.addEventListener("click", () => {
      state.channel = btn.dataset.channel || "all";
      updateChannelButtons();
      syncHashState();
      refreshGrantsOnly();
    });
  });
  // Topbar timeframe filters
  $("timeframe-select").addEventListener("change", (e) => {
    state.timeframe = e.target.value;
    updateTimeframeInputsVisibility();
    syncHashState();
    if (state.timeframe !== "custom") refreshAll();
  });
  $("year-select").addEventListener("change", (e) => {
    state.year = e.target.value;
    state.taxYear = state.year;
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

  // Tabs & Ledger subviews (strictly scoped to Giving's own tab bar so external tabs like Settings never collide)
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#tabs-bar .tab-btn[data-tab]")).forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!btn.dataset.tab) return;
      switchTab(btn.dataset.tab);
    });
  });
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#ledger-subview-segmented button")).forEach((btn) => {
    btn.addEventListener("click", () => switchLedgerSubview(btn.dataset.subview));
  });
  $("ledger-search-input").addEventListener("input", (e) => {
    state.ledgerSearch = e.target.value;
    renderLedgerTables();
  });

  // Overview quick buttons
  $("empty-goto-import-btn").addEventListener("click", () => {
    switchTab("ledger");
    openCsvImportModal();
  });
  $("empty-seed-sample-btn").addEventListener("click", async () => {
    try {
      await apiFetch("/api/sample/seed", { method: "POST" });
      await refreshAll();
    } catch (err) {
      showToast({ message: err.message, tone: "danger" });
    }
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
    await refreshAll();
  });
  $("rebalance-advisor-btn").addEventListener("click", () => {
    const hasDaf = Boolean(state.overview?.has_daf_activity ?? state.overview?.kpis?.has_daf_activity ?? true);
    openAdvisorWithPrompt(
      hasDaf
        ? "Draft a DAF grant slate to rebalance my underweight cause buckets and deploy idle DAF balance, using my Giving Thesis and best-rated organizations."
        : "Draft a direct giving slate to rebalance my underweight cause buckets within my annual giving target, using my Giving Thesis and best-rated organizations.",
    );
  });
  $("audit-overdue-advisor-btn").addEventListener("click", () =>
    openAdvisorWithPrompt(
      "Review all flagged, overdue, high-reserve, and unreviewed organizations in my roster. Prioritize which ones I should keep, trim, or replace with higher-leverage alternatives.",
    ),
  );

  // App-specific keyboard shortcuts (Advisor toggle & ? shortcuts handled by toolbox-ui)
  document.addEventListener("keydown", (e) => {
    if (e.defaultPrevented) return;
    const shell = $("app-shell");
    if (!shell || shell.hidden) return;
    const target = /** @type {HTMLElement | null} */ (e.target);
    const tag = (target?.tagName || "").toLowerCase();
    const inEditable = tag === "input" || tag === "textarea" || tag === "select" || target?.isContentEditable;
    const activeModal = document.querySelector("dialog:modal");
    if (activeModal) {
      if (
        e.key === "?" &&
        !e.metaKey &&
        !e.ctrlKey &&
        !e.altKey &&
        !inEditable &&
        activeModal.id === "shortcuts-dialog" &&
        activeModal instanceof HTMLDialogElement
      ) {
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
      const ledgerSearch = $("ledger-search-input");
      if (state.activeTab === "orgs" && !state.selectedOrgId && !state.compareViewOpen) $("org-search-input")?.focus();
      else if (state.activeTab === "ledger" && ledgerSearch && !ledgerSearch.hidden) ledgerSearch.focus();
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
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible") return;
    const nextTz = getEffectiveTimezone(state.suitePrefs);
    if (nextTz && nextTz !== _lastTz) {
      _lastTz = initToolboxTimezone(state.suitePrefs);
      if (state.user) refreshAll().catch(() => {});
    }
  });
}

async function boot() {
  try {
    state.boot = JSON.parse($("boot-config")?.textContent || "{}");
  } catch {
    state.boot = {};
  }
  _lastTz = initToolboxTimezone(null);
  wireEvents();

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  const bootData = await fetchBootstrap();
  if (bootData.authenticated && bootData.user) {
    state.suitePrefs = bootData.raw?.suite_prefs || null;
    _lastTz = initToolboxTimezone(state.suitePrefs);
    await onAuthenticated(bootData);
  } else {
    showAuthGate();
  }
}

boot();
