/* Portfolio Planner frontend entrypoint — wires feature ES modules and bootstraps the app. */

import {
  fetchBootstrap,
  initSettingsModal,
  initToolboxTimezone,
  preserveViewportState,
  syncSampleBanner,
} from "toolbox-ui";
import {
  loadChatThread,
  openAdvisorWithPrompt,
  setAdvisorOpen,
  syncAdvisorQuickPrompts,
  wireAdvisorSidebar,
} from "./js/advisor.js";
import { api, syncTimezoneCookie } from "./js/api.js";
import {
  applyStateFromHash,
  getSuiteMenu,
  readBootConfig,
  setActiveTab,
  showAuthView,
  wireSharedShortcuts,
  wireTopbarAndTabs,
} from "./js/auth.js";
import { $, wireDialogFallbacks } from "./js/dom.js";
import { openClassifyDialog, wireHoldingsModals } from "./js/modals/holdings_modals.js";
import { VALID_TABS, actions, state } from "./js/state.js";
import {
  jumpToHoldingsFiltered,
  renderAccountsList,
  renderHoldingsBucketFilterOptions,
  wireHoldingsFilters,
} from "./js/views/holdings.js";
import {
  populateQuickPasteAccountSelector,
  refreshImports,
  wireImports,
} from "./js/views/imports.js";
import { refreshOverview, renderOverviewTab, wireOverviewControls } from "./js/views/overview.js";
import {
  populateTradeAccountSelector,
  refreshRebalancePlans,
  refreshRebalanceWorksheet,
  renderRebalanceWorksheet,
  updateRebalanceTodoBadge,
  wireRebalanceControls,
} from "./js/views/rebalance.js";
import {
  openReviewCheckupDialog,
  printIpsDossier,
  renderTargetsReviewLedger,
  wireReviewRitualControls,
} from "./js/views/review_dossier.js";
import {
  populatePolicyForm,
  renderOutsideAssetsEditor,
  renderReviewCadenceBar,
  renderTargetsEditor,
  setSectionDirty,
  wireTargetsAndPolicy,
} from "./js/views/targets.js";
import { renderTaxBucketSection } from "./js/views/tax_income.js";
import {
  populateWhatIfSelectors,
  refreshWhatIfScenarios,
  runWhatIfAnalysis,
  wireWhatIfControls,
} from "./js/views/whatif.js";

function renderAllFromOverview() {
  const ov = state.overview;
  if (!ov) return;
  preserveViewportState($("workspace-main"), () => {
    $("sample-banner").hidden = !ov.is_sample_portfolio || Boolean(state.user?.is_sample_workspace);

    renderOverviewTab();
    renderHoldingsBucketFilterOptions();
    populateQuickPasteAccountSelector();
    renderAccountsList();
    renderTargetsEditor();
    populatePolicyForm();
    renderReviewCadenceBar();
    renderOutsideAssetsEditor();
    populateWhatIfSelectors();
    populateTradeAccountSelector();
    state.rebalanceWorksheet.draft = null;
    if (state.activeTab === "rebalance") {
      void refreshRebalanceWorksheet();
    } else {
      renderRebalanceWorksheet();
    }
    state.whatifResult = null;
    syncAdvisorQuickPrompts();
    if (state.activeTab === "whatif" && ov.accounts?.length) {
      void runWhatIfAnalysis(false);
    } else {
      $("whatif-results-area")?.replaceChildren();
    }
    setSectionDirty("targets", false);
    setSectionDirty("policy", false);
    setSectionDirty("context", false);
  });
}

async function enterApp() {
  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  getSuiteMenu()?.setSuite?.(
    { ...state.suite, sample_workspace: state.sampleWorkspace },
    state.user,
  );
  await Promise.all([
    refreshOverview(),
    refreshImports(),
    refreshRebalancePlans(),
    refreshWhatIfScenarios(),
    loadChatThread(),
  ]);
  syncAdvisorQuickPrompts();
}

Object.assign(actions, {
  showAuthView,
  enterApp,
  refreshOverview,
  renderAllFromOverview,
  setActiveTab,
  openAdvisorWithPrompt,
  setAdvisorOpen,
  syncAdvisorQuickPrompts,
  jumpToHoldingsFiltered,
  refreshImports,
  refreshRebalancePlans,
  refreshWhatIfScenarios,
  runWhatIfAnalysis,
  loadChatThread,
  updateRebalanceTodoBadge,
  renderTaxBucketSection,
  openClassifyDialog,
  openReviewCheckupDialog,
  printIpsDossier,
  renderReviewLedger: renderTargetsReviewLedger,
  refreshRebalanceWorksheet,
});

async function bootstrap() {
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => undefined);
  }
  wireDialogFallbacks();
  wireTopbarAndTabs();
  wireOverviewControls();
  wireReviewRitualControls();
  wireImports();
  wireHoldingsModals();
  wireHoldingsFilters();
  wireTargetsAndPolicy();
  wireRebalanceControls();
  wireWhatIfControls();
  wireAdvisorSidebar();
  initSettingsModal({
    appShell: $("app-shell"),
    onSuiteSaved: async (suitePrefs) => {
      state.suitePrefs = suitePrefs || null;
      initToolboxTimezone(state.suitePrefs);
      if (state.user) await refreshOverview();
    },
    onAppSaved: async () => {
      if (state.user) await refreshOverview();
    },
    onDeepLink: (detail) => {
      if (detail?.tab) setActiveTab(detail.tab);
    },
    onDataChanged: async () => {
      state.whatifResult = null;
      await Promise.all([
        refreshOverview(),
        refreshImports(),
        refreshRebalancePlans(),
        refreshWhatIfScenarios(),
      ]);
    },
  });

  applyStateFromHash({ triggerRefresh: false });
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
    applyStateFromHash({ triggerRefresh: true });
  };
  window.addEventListener("popstate", onHistoryNav);
  window.addEventListener("hashchange", onHistoryNav);
  wireSharedShortcuts({
    onTabIndex: (idx) => {
      const target = VALID_TABS[idx];
      if (target) setActiveTab(target);
    },
    focusSearch: () => {
      const searchIn = $("holdings-search");
      if (searchIn && state.overview?.accounts?.length) {
        if (state.activeTab !== "holdings") setActiveTab("holdings");
        searchIn.focus();
        searchIn.select();
      } else {
        setAdvisorOpen(true);
        $("advisor-input")?.focus();
      }
    },
  });

  state.config = readBootConfig();
  if (!state.config) {
    try {
      state.config = await api("/api/public-config");
    } catch {
      state.config = null;
    }
  }

  const boot = await fetchBootstrap();
  if (boot.authenticated && boot.user) {
    state.user = boot.user;
    state.defaultModel = boot.raw?.default_model || "";
    state.suitePrefs = boot.raw?.suite_prefs || null;
    state.sampleWorkspace = boot.sample_workspace || boot.raw?.sample_workspace || null;
    syncSampleBanner(boot);
    initToolboxTimezone(state.suitePrefs);
    state.suite = boot.suite || {
      suite_apps: boot.raw?.suite_apps || [],
      wake_origin: boot.raw?.wake_origin || "",
      is_admin: Boolean(boot.raw?.is_admin || boot.user?.is_admin),
    };
    await enterApp();
  } else {
    showAuthView();
  }
}

syncTimezoneCookie();
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") initToolboxTimezone(state.suitePrefs);
});
bootstrap();
