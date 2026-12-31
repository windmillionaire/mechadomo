import {
  disablePushOnThisDevice,
  fetchBootstrap,
  flushPendingUndoCommits,
  initGoogleSignIn,
  initToolboxTimezone,
  purgeOnSignOut,
  syncPushSubscriptionOnLoad,
  syncSampleBanner,
} from "toolbox-ui";
import { apiJson } from "./api.js";
import { $, syncSuiteMenu } from "./dom.js";
import { defaultFacetConfig, syncTimezoneCookie, tzHeaders } from "./format.js";
import { flushOfflineQueue, offlineQueue, updateOfflineBadge } from "./offline.js";
import { actions, refs, state } from "./state.js";
import { startDoseRefreshTimer, stopDoseRefreshTimer } from "./views/med_controls.js";

export function showAuthGate(errMsg = "") {
  stopDoseRefreshTimer();
  state.user = null;
  actions.syncUserScope();
  state.suite = null;
  syncSampleBanner(null);
  syncSuiteMenu(null, null);
  $("auth-view").hidden = false;
  $("app-shell").hidden = true;
  const errEl = $("auth-error");
  if (errMsg) {
    errEl.textContent = errMsg;
    errEl.hidden = false;
  } else {
    errEl.hidden = true;
  }
}

export function mountGoogleSignIn() {
  const cid = state.config.google_oauth_client_id;
  if (!cid) return;
  const bind = () => {
    if (!window.google?.accounts?.id) return false;
    refs.googleSignInCtl?.destroy?.();
    refs.googleSignInCtl = initGoogleSignIn({
      slot: $("google-signin-slot"),
      clientId: cid,
      width: 300,
      shape: "pill",
      onCredential: async (credential) => {
        try {
          const authRes = await apiJson("/api/auth/google", {
            method: "POST",
            body: JSON.stringify({ credential }),
          });
          state.user = authRes.user || null;
          actions.syncUserScope();
          state.suite = authRes.suite || null;
          state.suitePrefs = authRes.suite_prefs || null;
          state.capabilities = authRes.capabilities || {};
          syncSampleBanner(authRes);
          initToolboxTimezone(state.suitePrefs);
          await bootstrapAuthenticated();
        } catch (err) {
          showAuthGate(err.message);
        }
      },
    });
    return true;
  };
  if (!bind()) {
    let tries = 0;
    const timer = window.setInterval(() => {
      tries += 1;
      if (bind() || tries > 30) window.clearInterval(timer);
    }, 150);
  }
}

export async function fetchPublicConfig() {
  try {
    const resp = await fetch("/api/public-config", { credentials: "same-origin", cache: "no-store" });
    if (resp.ok) {
      const cfg = await resp.json().catch(() => ({}));
      if (cfg && typeof cfg === "object") state.config = cfg;
    }
  } catch {
    // ignore offline
  }
}

export async function bootstrapAuthenticated() {
  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  startDoseRefreshTimer();
  const advisorEnabled = state.config.advisor_enabled !== false;
  $("toggle-advisor-btn").hidden = !advisorEnabled;
  for (const el of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".advisor-only"))) {
    el.hidden = !advisorEnabled;
  }
  syncSuiteMenu(state.suite, state.user);

  if (!advisorEnabled) {
    actions.setAdvisorOpenSafe(false, { persist: false });
  } else if (state.advisorOpen && !state.activeThreadId) {
    actions.loadAdvisorThreads();
  }

  const isSample = Boolean(state.user?.is_sample_workspace);
  if (!isSample) {
    await offlineQueue.claimUnowned(state.user?.email);
    await flushOfflineQueue();
  }
  await updateOfflineBadge();
  await actions.loadDashboard();
  await actions.dealLabCards(false);
  actions.switchTab(state.activeTab, "", { syncHash: false });
  if (!isSample) {
    syncPushSubscriptionOnLoad().catch(() => {});
  }
}

export async function checkAuthAndBoot() {
  syncTimezoneCookie();
  const boot = await fetchBootstrap({
    urls: ["/api/bootstrap", "/api/me", "/api/auth/me"],
    headers: tzHeaders(),
  });
  if (boot.authenticated && boot.user) {
    state.config = boot.raw?.config || state.config || {};
    state.capabilities = boot.raw?.capabilities || {};
    state.user = boot.user;
    actions.syncUserScope();
    state.suite = boot.suite || null;
    state.suitePrefs = boot.raw?.suite_prefs || null;
    initToolboxTimezone(state.suitePrefs);
    await bootstrapAuthenticated();
    return;
  }
  if (boot.status === 401 || boot.status === 403) {
    await fetchPublicConfig();
    $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
    showAuthGate();
    mountGoogleSignIn();
    return;
  }
  // Network unavailable or server asleep — enter offline capture mode
  state.offlineMode = true;
  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  syncSuiteMenu(null, { email: "Offline Capture" });
  startDoseRefreshTimer();
  actions.renderPulseTagsRow();
  await updateOfflineBadge();
  await actions.loadDashboard();
}

export async function handleLogout() {
  flushPendingUndoCommits({ keepalive: true });
  if (!state.user?.is_sample_workspace) {
    await disablePushOnThisDevice({ silent: true }).catch(() => {});
  }
  await apiJson("/api/auth/logout", { method: "POST" }).catch(() => {});
  await purgeOnSignOut({ queue: offlineQueue, dataCachePrefix: "focus-data-" });
  syncSampleBanner(null);
  state.user = null;
  actions.syncUserScope();
  state.suite = null;
  state.suitePrefs = null;
  state.capabilities = {};
  state.dashboard = null;
  state.captureStamps = [];
  state.medications = [];
  state.medicationChanges = [];
  state.facetConfig = defaultFacetConfig();
  state.activeThreadId = "";
  state.showEnergySeries = false;
  state.overlayExperimentId = "";
  state.showAllActivities = false;
  state.showAllSignals = false;
  state.timelineFilterOpen = false;
  state.timelineRangePulses = null;
  state.timelineRangeLoadedDays = 0;
  state.timelineRangeLoading = false;
  state.timelineRangeLoadingDays = 0;
  actions.clearTimelineFilters({ closeBar: true });
  for (const s of Object.values(state.pendingDeletes)) s.clear();
  syncSuiteMenu(null, null);
  actions.setAdvisorOpenSafe(false, { persist: false });
  await fetchPublicConfig();
  $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
  showAuthGate();
  mountGoogleSignIn();
}

export function wireAuthEvents() {
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      const res = await apiJson("/api/auth/dev-login", { method: "POST" });
      state.user = res.user;
      actions.syncUserScope();
      state.suite = res.suite || null;
      state.suitePrefs = res.suite_prefs || null;
      state.capabilities = res.capabilities || {};
      syncSampleBanner(res);
      initToolboxTimezone(state.suitePrefs);
      await bootstrapAuthenticated();
    } catch (err) {
      showAuthGate(err.message);
    }
  });
  const suiteMenu = $("suite-menu");
  suiteMenu?.addEventListener("tb-shortcuts", () => refs.shortcutsCtl?.open());
  suiteMenu?.addEventListener("tb-logout", handleLogout);
}
