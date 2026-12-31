import {
  fetchBootstrap,
  initGoogleSignIn,
  initToolboxTimezone,
  purgeOnSignOut,
  syncSampleBanner,
} from "toolbox-ui";
import { api, tzHeaders } from "./api.js";
import { $ } from "./dom.js";
import { offlineQueue, refreshPendingOfflineActions, syncOfflineQueue, updateOfflineUi } from "./offline.js";
import { actions, BOOT, controllers, state } from "./state.js";

// ── Auth & Suite Menu ─────────────────────────────────────────────────────────

export function syncSuiteMenu(suite, user) {
  const menu = $("suite-menu");
  if (!menu) return;
  if (user) {
    menu.setSuite(suite || {}, user);
  } else {
    menu.close?.();
  }
}

export function showAuthGate(errorText = "") {
  $("suite-menu")?.close?.();
  $("suite-menu")?.setSuite?.({}, null);
  syncSampleBanner(null);
  actions.clearDupScanPoll({ resetCount: true });
  state.user = null;
  state.pendingOfflineActions = [];
  actions.syncQueueUserScope();
  state.suite = null;
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  const errEl = $("auth-error");
  if (errorText) {
    errEl.textContent = errorText;
    errEl.hidden = false;
  } else {
    errEl.hidden = true;
  }
  $("dev-login-wrap").hidden = !BOOT.dev_bypass_enabled;
  if (BOOT.google_oauth_client_id) {
    initGoogleButton();
  }
}

export function initGoogleButton() {
  const slot = $("google-signin-slot");
  if (!slot || !BOOT.google_oauth_client_id) return;
  if (!controllers.googleSignInCtrl) {
    controllers.googleSignInCtrl = initGoogleSignIn({
      slot,
      clientId: BOOT.google_oauth_client_id,
      width: 300,
      shape: "pill",
      onCredential: async (credential) => {
        try {
          await api("/api/auth/google", { method: "POST", body: { credential } });
          await bootAuthenticated();
        } catch (err) {
          showAuthGate(err.message);
        }
      },
    });
  }
  if (!controllers.googleSignInCtrl.render()) {
    let attempts = 0;
    const iv = setInterval(() => {
      attempts += 1;
      if (controllers.googleSignInCtrl.render() || attempts > 30) clearInterval(iv);
    }, 200);
  }
}

export async function bootAuthenticated() {
  const boot = await fetchBootstrap({ headers: tzHeaders() });
  if (!boot.authenticated || !boot.user) {
    const offlineMsg = boot.status === 0 || boot.error
      ? "Server is asleep or offline — reconnect to sign in."
      : "";
    showAuthGate(offlineMsg);
    return;
  }
  const sampleWorkspace = boot.sample_workspace || boot.raw?.sample_workspace || null;
  syncSampleBanner(boot);
  state.user = boot.user;
  state.suitePrefs = boot.raw?.suite_prefs || null;
  initToolboxTimezone(state.suitePrefs);
  actions.syncQueueUserScope();
  const isSample = Boolean(state.user?.is_sample_workspace);
  if (!isSample) {
    await offlineQueue.claimUnowned(state.user.email);
  }
  state.suite = boot.suite || null;
  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  syncSuiteMenu({ ...state.suite, sample_workspace: sampleWorkspace }, state.user);
  actions.renderOverviewLoadingSkeleton();
  await refreshPendingOfflineActions();
  await Promise.all([
    actions.refreshAll(),
    actions.refreshPortfolioContext(),
    actions.loadAdvisorThread(),
  ]);
  if (!isSample && state.pendingOfflineActions.length) {
    syncOfflineQueue({ silent: true });
  }
}

export async function handleLogout() {
  await api("/api/auth/logout", { method: "POST" }).catch(() => {});
  await purgeOnSignOut({ queue: offlineQueue, dataCachePrefix: "spending-" });
  state.pendingOfflineActions = [];
  state.offlineMode = false;
  updateOfflineUi();
  showAuthGate();
}

export function wireAuthEvents() {
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      await api("/api/auth/dev-login", { method: "POST", body: { email: BOOT.dev_bypass_email } });
      await bootAuthenticated();
    } catch (err) {
      showAuthGate(err.message);
    }
  });

  const suiteMenu = $("suite-menu");
  suiteMenu?.addEventListener("tb-logout", handleLogout);
  suiteMenu?.addEventListener("tb-shortcuts", () => controllers.shortcutsCtrl?.open());
}
