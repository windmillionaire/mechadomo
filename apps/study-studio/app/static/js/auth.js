import {
  closeActionMenu,
  closeDialog,
  fetchBootstrap,
  flushPendingUndoCommits,
  getMemoryOrigin,
  initGoogleSignIn,
  initShortcutsDialog,
  initToolboxTimezone,
  isMemoryEnabled,
  purgeOnSignOut,
  syncSampleBanner,
} from "toolbox-ui";
import { api } from "./api.js";
import {
  closePopover,
  closeTutorChat,
  els,
  renderLevelOptions,
} from "./dom.js";
import { boot, state } from "./state.js";

let _gsiCtrl = null;
let _gsiPollTimer = null;
let _shortcutsCtrl = null;

const authHandlers = {
  onShowAuthView: () => {},
  onAfterAuth: async () => {},
  onLogoutCleanup: () => {},
};

export function configureAuthHandlers(handlers = {}) {
  Object.assign(authHandlers, handlers);
}

export function initShortcuts() {
  _shortcutsCtrl = initShortcutsDialog({
    dialog: els.shortcutsDialog,
    appShell: els.appShell,
    shortcuts: [
      { keys: ["Ctrl/Cmd", "."], description: "Toggle AI Tutor" },
      { keys: ["A"], description: "Toggle AI Tutor" },
      { keys: ["/"], description: "Focus message or topic search" },
      { keys: ["Enter"], description: "Send message" },
      { keys: ["Shift", "Enter"], description: "New line in message" },
      { keys: ["Esc"], description: "Close AI Tutor sheet or dialog" },
      { keys: [","], description: "Open settings" },
      { keys: ["?"], description: "Show keyboard shortcuts" },
    ],
  });
  els.suiteMenu?.addEventListener("tb-shortcuts", () => {
    _shortcutsCtrl.open();
  });
  els.suiteMenu?.addEventListener("tb-logout", () => {
    handleLogout();
  });
  return _shortcutsCtrl;
}

export function renderMemberQuota() {
  const meters = Array.from(document.querySelectorAll("[data-quota-meter]"));
  if (!meters.length) return;
  if (!state.user || state.user.role === "admin") {
    for (const meter of meters) {
      /** @type {HTMLElement} */ (meter).hidden = true;
    }
    return;
  }
  const usage = state.usage || {};
  const lim = state.limits || {};
  const usdUsed = Number(usage.estimated_cost_usd || 0);
  const tokUsed = Number(usage.input_tokens || 0) + Number(usage.output_tokens || 0);
  const usdLimit = Number(lim.member_monthly_usd_limit || 0);
  const tokLimit = Number(lim.member_monthly_token_limit || state.monthlyLimit || 0);

  let labelText = "This month";
  let valueText = "";
  let pct = null;
  if (usdLimit > 0) {
    pct = Math.min(100, Math.round((usdUsed / usdLimit) * 100));
    labelText = "Monthly quota";
    valueText = `$${usdUsed.toFixed(2)} / $${usdLimit.toFixed(2)}`;
  } else if (tokLimit > 0) {
    pct = Math.min(100, Math.round((tokUsed / tokLimit) * 100));
    const fmtTok = (n) => (n >= 1_000_000 ? `${(n / 1_000_000).toFixed(1)}M` : n >= 1000 ? `${Math.round(n / 1000)}K` : String(n));
    labelText = "Monthly tokens";
    valueText = `${fmtTok(tokUsed)} / ${fmtTok(tokLimit)}`;
  } else {
    const turns = Number(usage.turns || 0);
    valueText = `${turns} turn${turns === 1 ? "" : "s"}`;
  }

  for (const meter of meters) {
    const lblEl = meter.querySelector("[data-quota-label]");
    const valEl = meter.querySelector("[data-quota-value]");
    const trackEl = /** @type {HTMLElement | null} */ (meter.querySelector("[data-quota-track]"));
    const fillEl = /** @type {HTMLElement | null} */ (meter.querySelector("[data-quota-fill]"));
    if (lblEl) lblEl.textContent = labelText;
    if (valEl) valEl.textContent = valueText;
    if (pct !== null && trackEl && fillEl) {
      trackEl.hidden = false;
      fillEl.style.setProperty("--progress", String(Math.max(0, Math.min(1, pct / 100))));
      fillEl.classList.toggle("danger", pct >= 95);
      fillEl.classList.toggle("warm", pct >= 75 && pct < 95);
    } else if (trackEl) {
      trackEl.hidden = true;
    }
    /** @type {HTMLElement} */ (meter).hidden = false;
  }
}

export async function refreshMemberQuota() {
  if (!state.user || state.user.role === "admin") return;
  try {
    const me = await api("/api/bootstrap");
    state.usage = me.usage || state.usage;
    state.limits = me.limits || state.limits;
    state.monthlyLimit = me.monthly_limit || 0;
    renderMemberQuota();
  } catch { /* ignore */ }
}

export function initGoogleButton() {
  if (!boot.googleClientId) {
    els.authError.textContent = "GOOGLE_OAUTH_CLIENT_ID is not configured yet.";
    els.authError.hidden = false;
    return;
  }
  if (_gsiPollTimer !== null) {
    clearTimeout(_gsiPollTimer);
    _gsiPollTimer = null;
  }
  const mount = () => {
    if (!window.google?.accounts?.id) {
      _gsiPollTimer = setTimeout(mount, 200);
      return;
    }
    _gsiPollTimer = null;
    if (_gsiCtrl) {
      _gsiCtrl.render();
      return;
    }
    _gsiCtrl = initGoogleSignIn({
      slot: els.googleSlot,
      clientId: boot.googleClientId,
      onCredential: async (credential) => {
        try {
          els.authError.hidden = true;
          await api("/api/auth/google", {
            method: "POST",
            body: JSON.stringify({ credential }),
          });
          await bootAuthenticated();
        } catch (err) {
          showAuthView(err.message);
        }
      },
    });
  };
  mount();
}

export function showAuthView(errorMsg = "") {
  closeActionMenu();
  els.suiteMenu?.close?.();
  if (els.shortcutsDialog?.open) closeDialog(els.shortcutsDialog, "");
  authHandlers.onShowAuthView();
  state.user = null;
  state.memoryEnabled = false;
  state.memoryOrigin = "";
  state.memoryMistakeRefs = new Set();
  syncSampleBanner(null);
  els.suiteMenu?.setUtilities?.([]);
  els.suiteMenu?.setSuite?.(null, null);
  state.searchResults = null;
  if (els.searchResultsPanel) {
    els.searchResultsPanel.replaceChildren();
    els.searchResultsPanel.hidden = true;
  }
  if (els.openStudySheetBtn) els.openStudySheetBtn.hidden = true;
  if (els.toggleAdvisorBtn) els.toggleAdvisorBtn.hidden = true;
  closeTutorChat({ persist: false });
  closePopover(els.newArtifactPopover);
  els.appShell.hidden = true;
  els.authView.hidden = false;
  if (errorMsg) {
    els.authError.textContent = errorMsg;
    els.authError.hidden = false;
  } else {
    els.authError.hidden = true;
  }
  initGoogleButton();
}

export async function handleLogout() {
  closeActionMenu();
  els.suiteMenu?.close?.();
  closeTutorChat({ persist: false });
  flushPendingUndoCommits({ keepalive: true });
  authHandlers.onLogoutCleanup();
  state.activeTestDraft = null;
  state.topicSearchQuery = "";
  state.searchResults = null;
  if (els.topicSearchInput) els.topicSearchInput.value = "";
  try {
    await api("/api/auth/logout", { method: "POST" });
  } catch { /* ignore */ }
  await purgeOnSignOut({ dataCachePrefix: "study-data-" });
  syncSampleBanner(null);
  state.user = null;
  state.suitePrefs = null;
  window.Sentry?.setUser(null);
  showAuthView();
}

export async function bootAuthenticated() {
  const bootRes = await fetchBootstrap();
  if (!bootRes.authenticated || !bootRes.raw) {
    throw new Error("Sign in required.");
  }
  const me = bootRes.raw;
  const sampleWorkspace = bootRes.sample_workspace || me.sample_workspace || null;
  syncSampleBanner(bootRes);
  state.user = me.user;
  state.suitePrefs = me.suite_prefs || null;
  state.memoryEnabled = isMemoryEnabled(me);
  state.memoryOrigin = getMemoryOrigin(me);
  initToolboxTimezone(state.suitePrefs);
  state.usage = me.usage || null;
  state.limits = me.limits || null;
  state.monthlyLimit = me.monthly_limit || 0;
  state.availableModels = Array.isArray(me.available_models) ? me.available_models : [];
  window.Sentry?.setUser({ id: me.user.id, username: me.user.role });
  state.defaultModel = me.default_model || "";
  state.defaultLevel = me.default_level || "college";
  const suite = me.suite || {
    suite_apps: me.suite_apps || [],
    wake_origin: me.wake_origin ?? boot.wakeOrigin ?? "",
    is_admin: Boolean(me.is_admin || me.user?.role === "admin"),
  };
  const rawWake = String(suite.wake_origin ?? "").trim().replace(/\/+$/, "");
  state.wakeOrigin = /^https?:\/\//i.test(rawWake) ? rawWake : "";
  els.suiteMenu?.setUtilities?.([]);
  els.suiteMenu?.setSuite?.({ ...suite, sample_workspace: sampleWorkspace }, me.user);
  renderLevelOptions(me.available_levels, state.defaultLevel);
  renderMemberQuota();
  els.authView.hidden = true;
  els.appShell.hidden = false;

  await authHandlers.onAfterAuth();
}
