/* Auth gate, Google Sign-In, suite menu, topbar/tabs navigation, and keyboard shortcuts. */

import {
  flushPendingUndoCommits,
  initGoogleSignIn,
  initShortcutsDialog,
  initToolboxTimezone,
  printSection,
  purgeOnSignOut,
  scrollIntoViewSafe,
  swapPanel,
  syncSampleBanner,
} from "toolbox-ui";
import { api } from "./api.js";
import { $, confirmAction, el, isTypingTarget, showToast } from "./dom.js";
import {
  PRICING_MODE_STORAGE_KEY,
  VALID_TABS,
  actions,
  readHashState,
  state,
  writeHashState,
} from "./state.js";

let googleSignInCtrl = null;
let shortcutsCtrl = null;

/** @returns {any} */
export function getSuiteMenu() {
  return document.getElementById("suite-menu");
}

export function showAuthView(errorMsg = "") {
  const suiteMenu = getSuiteMenu();
  suiteMenu?.close?.();
  suiteMenu?.setSuite?.(null, null);
  syncSampleBanner(null);
  state.user = null;
  state.suite = null;
  state.sampleWorkspace = null;
  state.rebalancePlans = [];
  state.treasuryCurve = null;
  state.treasuryCurveLoading = false;
  state.treasuryCurveError = "";
  actions.updateRebalanceTodoBadge();
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  const errEl = $("auth-error");
  if (errorMsg) {
    errEl.textContent = errorMsg;
    errEl.hidden = false;
  } else {
    errEl.hidden = true;
  }
  renderGoogleButton();
}

export function renderGoogleButton() {
  const slot = $("google-signin-slot");
  slot.replaceChildren();
  const clientId = state.config && state.config.google_oauth_client_id;
  const devBypassEnabled = Boolean(state.config && (state.config.dev_bypass_enabled || state.config.dev_bypass_active));
  if (devBypassEnabled) {
    $("dev-login-wrap").hidden = false;
  }
  if (!clientId) {
    slot.append(
      el("p", {
        className: "muted",
        textContent: devBypassEnabled
          ? "Local dev bypass is enabled below."
          : "Google OAuth Client ID is not configured in .env yet.",
      }),
    );
    return;
  }
  if (!window.google?.accounts?.id) {
    window.setTimeout(renderGoogleButton, 250);
    return;
  }
  googleSignInCtrl?.destroy?.();
  googleSignInCtrl = initGoogleSignIn({
    slot,
    clientId,
    width: 300,
    shape: "rectangular",
    onCredential: async (credential) => {
      try {
        const data = await api("/api/auth/google", {
          method: "POST",
          body: { credential },
        });
        state.user = data.user;
        state.suite = data.suite || null;
        state.suitePrefs = data.suite_prefs || null;
        state.sampleWorkspace = data.sample_workspace || null;
        syncSampleBanner(data);
        initToolboxTimezone(state.suitePrefs);
        await actions.enterApp();
      } catch (err) {
        showAuthView(err.message);
      }
    },
  });
}

export function readBootConfig() {
  const tag = $("boot-config");
  if (!tag || !tag.textContent) return null;
  try {
    const parsed = JSON.parse(tag.textContent);
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch {
    return null;
  }
}

export function updatePricingButtons() {
  $("mode-statement-btn").setAttribute("aria-pressed", state.pricingMode === "statement" ? "true" : "false");
  $("mode-live-btn").setAttribute("aria-pressed", state.pricingMode === "live" ? "true" : "false");
}

export function persistPricingMode(mode) {
  state.pricingMode = mode;
  try {
    localStorage.setItem(PRICING_MODE_STORAGE_KEY, mode);
  } catch {
    /* ignore */
  }
  updatePricingButtons();
  writeHashState({ tab: state.activeTab, pricing: state.pricingMode }, { replace: true });
}

export function setActiveTab(tabName, { syncHash = true, replace = false } = {}) {
  const valid = VALID_TABS.includes(tabName) ? tabName : "overview";
  state.activeTab = valid;
  const tabs = /** @type {HTMLElement[]} */ (Array.from(document.querySelectorAll('.tabs-bar [role="tab"]')));
  for (const t of tabs) {
    const selected = t.dataset.tab === valid;
    t.setAttribute("aria-selected", selected ? "true" : "false");
    if (selected) {
      scrollIntoViewSafe(t, {
        block: "nearest",
        inline: window.matchMedia("(max-width: 960px)").matches ? "center" : "nearest",
      });
    }
  }
  swapPanel($("workspace-main"), () => {
    VALID_TABS.forEach((name) => {
      const panel = $(`panel-${name}`);
      if (panel) panel.hidden = name !== valid;
    });
  });
  const valBar = $("valuation-bar");
  if (valBar) valBar.hidden = !["overview", "holdings", "rebalance"].includes(valid);
  if (syncHash) {
    writeHashState({ tab: valid, pricing: state.pricingMode }, { replace });
  }
  if (valid === "whatif" && !state.whatifResult && state.overview?.accounts.length) {
    actions.runWhatIfAnalysis(false);
  }
  if (valid === "rebalance" && state.overview?.accounts.length && !state.rebalanceWorksheet.draft) {
    void actions.refreshRebalanceWorksheet();
  }
}

export function applyStateFromHash({ triggerRefresh = false } = {}) {
  const hash = readHashState();
  const nextTab = VALID_TABS.includes(hash.tab) ? hash.tab : "overview";
  let nextPricing = state.pricingMode;
  if (hash.pricing === "live" || hash.pricing === "statement") {
    nextPricing = hash.pricing;
  } else {
    try {
      const savedMode = localStorage.getItem(PRICING_MODE_STORAGE_KEY);
      if (savedMode === "live" || savedMode === "statement") nextPricing = savedMode;
    } catch {
      /* ignore */
    }
  }
  const pricingChanged = nextPricing !== state.pricingMode;
  state.pricingMode = nextPricing;
  updatePricingButtons();
  setActiveTab(nextTab, { syncHash: false });
  if (triggerRefresh && pricingChanged && state.user) {
    actions.refreshOverview();
  }
}

export function wireSharedShortcuts({ onTabIndex, focusSearch }) {
  shortcutsCtrl = initShortcutsDialog({
    dialog: $("shortcuts-dialog"),
    appShell: $("app-shell"),
    shortcuts: [
      { keys: ["Ctrl/⌘", "."], description: "Toggle AI Advisor (or press A)" },
      { keys: ["/"], description: "Focus Holdings search" },
      { keys: ["1", "–", "5"], description: "Switch primary tabs" },
      { keys: [","], description: "Open Settings" },
      { keys: ["?"], description: "Open keyboard shortcuts" },
      { keys: ["Esc"], description: "Close drawer or dialog" },
    ],
  });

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
    if (/^[1-5]$/.test(e.key) && typeof onTabIndex === "function") {
      e.preventDefault();
      onTabIndex(Number(e.key) - 1);
    }
  });
}

export function wireTopbarAndTabs() {
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      const data = await api("/api/auth/dev-login", {
        method: "POST",
        body: { email: state.config?.dev_bypass_email || "" },
      });
      state.user = data.user;
      state.suite = data.suite || null;
      state.suitePrefs = data.suite_prefs || null;
      state.sampleWorkspace = data.sample_workspace || null;
      syncSampleBanner(data);
      initToolboxTimezone(state.suitePrefs);
      await actions.enterApp();
    } catch (err) {
      showAuthView(err.message);
    }
  });

  const handleLogout = async () => {
    flushPendingUndoCommits({ keepalive: true });
    const suiteMenu = getSuiteMenu();
    suiteMenu?.close?.();
    await api("/api/auth/logout", { method: "POST" }).catch(() => undefined);
    await purgeOnSignOut({ dataCachePrefix: "portfolio-data-" }).catch(() => undefined);
    syncSampleBanner(null);
    state.user = null;
    state.suite = null;
    state.sampleWorkspace = null;
    suiteMenu?.setSuite?.(null, null);
    showAuthView();
  };
  const suiteMenuEl = getSuiteMenu();
  suiteMenuEl?.addEventListener("tb-logout", handleLogout);
  suiteMenuEl?.addEventListener("tb-shortcuts", () => {
    shortcutsCtrl?.open?.();
  });

  const tabs = /** @type {HTMLElement[]} */ (Array.from(document.querySelectorAll('.tabs-bar [role="tab"]')));
  tabs.forEach((tab, idx) => {
    tab.addEventListener("click", () => setActiveTab(tab.dataset.tab));
    tab.addEventListener("keydown", (e) => {
      if (!["ArrowRight", "ArrowLeft", "Home", "End"].includes(e.key)) return;
      e.preventDefault();
      let nextIdx = idx;
      if (e.key === "ArrowRight") nextIdx = (idx + 1) % tabs.length;
      else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + tabs.length) % tabs.length;
      else if (e.key === "Home") nextIdx = 0;
      else if (e.key === "End") nextIdx = tabs.length - 1;
      tabs[nextIdx].focus();
      setActiveTab(tabs[nextIdx].dataset.tab);
    });
  });

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-jump-tab]")).forEach((btn) => {
    btn.addEventListener("click", () => setActiveTab(btn.dataset.jumpTab));
  });

  $("mode-statement-btn").addEventListener("click", async () => {
    if (state.pricingMode === "statement") return;
    persistPricingMode("statement");
    await actions.refreshOverview();
  });

  $("mode-live-btn").addEventListener("click", async () => {
    if (state.pricingMode === "live") return;
    persistPricingMode("live");
    await actions.refreshOverview();
  });

  $("refresh-prices-btn").addEventListener("click", async () => {
    const btn = $("refresh-prices-btn");
    const labelEl = btn.querySelector(".refresh-btn-label");
    btn.disabled = true;
    if (labelEl) labelEl.textContent = "Refreshing...";
    else btn.textContent = "Refreshing...";
    try {
      persistPricingMode("live");
      state.overview = await api("/api/portfolio/refresh-prices?include_analytics=true", { method: "POST" });
      actions.renderAllFromOverview();
      showToast("Refreshed delayed quotes & 3-year return analytics.", { tone: "ok" });
    } catch (err) {
      showToast(err.message, true);
    } finally {
      btn.disabled = false;
      if (labelEl) labelEl.textContent = "Refresh Prices";
      else btn.textContent = "Refresh Prices";
    }
  });

  $("print-overview-btn")?.addEventListener("click", () => actions.printIpsDossier());
  $("print-rebalance-btn")?.addEventListener("click", () => {
    printSection("#panel-rebalance", { title: "Portfolio Rebalance Execution Checklist" });
  });

  $("tax-view-summary-btn")?.addEventListener("click", () => {
    if (state.taxView === "summary") return;
    state.taxView = "summary";
    if (state.overview) actions.renderTaxBucketSection(state.overview);
  });
  $("tax-view-matrix-btn")?.addEventListener("click", () => {
    if (state.taxView === "matrix") return;
    state.taxView = "matrix";
    if (state.overview) actions.renderTaxBucketSection(state.overview);
  });

  $("seed-demo-btn").addEventListener("click", async () => {
    try {
      await api("/api/demo/seed", { method: "POST" });
      await actions.refreshOverview();
      showToast("Loaded sample portfolio (Fidelity Brokerage, Roth IRA, and 401k).", { tone: "ok" });
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("clear-sample-btn").addEventListener("click", async () => {
    try {
      await api("/api/portfolio/clear", { method: "POST", body: { scope: "sample" } });
      state.whatifResult = null;
      await Promise.all([
        actions.refreshOverview(),
        actions.refreshImports(),
        actions.refreshRebalancePlans(),
        actions.refreshWhatIfScenarios(),
      ]);
      showToast("Cleared sample portfolio. Ready for your real statements!", { tone: "ok" });
    } catch (err) {
      showToast(err.message, true);
    }
  });

  $("reset-all-data-btn").addEventListener("click", async () => {
    const ok = await confirmAction({
      title: "Reset all portfolio data?",
      body: "This removes all accounts, snapshots, rebalance checklists, and saved What-If scenarios. Your targets and policy settings will be kept.",
      confirmLabel: "Reset All Data",
      danger: true,
    });
    if (!ok) return;
    try {
      await api("/api/portfolio/clear", { method: "POST", body: { scope: "all" } });
      state.whatifResult = null;
      await Promise.all([
        actions.refreshOverview(),
        actions.refreshImports(),
        actions.refreshRebalancePlans(),
        actions.refreshWhatIfScenarios(),
      ]);
      showToast("Cleared all portfolio data.");
    } catch (err) {
      showToast(err.message, true);
    }
  });
}
