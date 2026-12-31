/* Schedule — Auth Gate, Google Sign-In, Suite Switcher & Session Bootstrap */

import {
  fetchBootstrap,
  flushPendingUndoCommits,
  initGoogleSignIn,
  initToolboxTimezone,
  purgeOnSignOut,
  showToast,
  syncSampleBanner,
} from "toolbox-ui";
import { apiFetch, flushOfflineQueue } from "./api.js";
import { $ } from "./dom.js";
import { offlineQueue, refreshOfflineQueueCount, setOfflineStatus } from "./offline.js";
import { appHooks, loadBoard, runtime, state } from "./state.js";

export function mountGoogleSignIn() {
  if (!state.googleClientId) return;
  if (runtime.gsiCtrl) {
    runtime.gsiCtrl.destroy();
    runtime.gsiCtrl = null;
  }
  runtime.gsiCtrl = initGoogleSignIn({
    slot: $("google-signin-slot"),
    clientId: state.googleClientId,
    onCredential: async (credential) => {
      const errEl = $("auth-error");
      if (errEl) errEl.hidden = true;
      try {
        await apiFetch("/api/auth/google", {
          method: "POST",
          body: { credential },
        });
        await bootstrapSession();
      } catch (err) {
        if (errEl) {
          errEl.textContent = err.message || "Sign in failed.";
          errEl.hidden = false;
        }
      }
    },
  });
  if (!window.google?.accounts?.id) {
    const retry = window.setInterval(() => {
      if (runtime.gsiCtrl && runtime.gsiCtrl.render()) window.clearInterval(retry);
    }, 250);
    window.setTimeout(() => window.clearInterval(retry), 10000);
  }
}

export function showAuthGate(errorMsg = "") {
  state.user = null;
  offlineQueue.setUserScope(state.user?.id);
  state.suite = null;
  state.sampleWorkspace = null;
  state.suitePrefs = null;
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  syncSampleBanner(null);
  $("suite-menu")?.setSuite?.({}, null);
  $("dev-login-wrap").hidden = !state.devBypass;
  const errEl = $("auth-error");
  if (errorMsg) {
    errEl.textContent = errorMsg;
    errEl.hidden = false;
  } else {
    errEl.hidden = true;
  }
  mountGoogleSignIn();
}

export async function handleSignOut() {
  flushPendingUndoCommits();
  await purgeOnSignOut({ queue: offlineQueue, dataCachePrefix: "schedule-data-" });
  try {
    await apiFetch("/api/auth/logout", { method: "POST" });
  } catch {
    // Ignore network failures on sign-out
  }
  showAuthGate();
}

export function renderSuiteSwitcher() {
  const menu = $("suite-menu");
  if (!menu) return;
  menu.setUtilities([]);
  const suitePayload = state.suite
    ? { ...state.suite, sample_workspace: state.sampleWorkspace }
    : { sample_workspace: state.sampleWorkspace };
  menu.setSuite(suitePayload, state.user || null);
}

export async function bootstrapSession() {
  try {
    const pub = await apiFetch("/api/public-config").catch(() => null);
    if (pub) {
      state.googleClientId = pub.google_oauth_client_id || pub.google_client_id || "";
      state.devBypass = Boolean(pub.dev_bypass_active);
    }

    const boot = await fetchBootstrap();
    if (!boot.authenticated) {
      if (boot.status === 0 && boot.error) {
        setOfflineStatus(true);
        showToast("Host appears asleep or offline.", { tone: "warn" });
        return;
      }
      showAuthGate();
      return;
    }

    state.sampleWorkspace = boot.sample_workspace || boot.raw?.sample_workspace || null;
    syncSampleBanner(boot);
    state.user = boot.user;
    offlineQueue.setUserScope(state.user?.id);
    const isSample = Boolean(state.user?.is_sample_workspace);
    if (!isSample) {
      await offlineQueue.claimUnowned(state.user.email);
    }
    state.suite = boot.suite || null;
    state.suitePrefs = boot.raw?.suite_prefs || null;
    initToolboxTimezone(state.suitePrefs);
    $("auth-view").hidden = true;
    $("app-shell").hidden = false;
    renderSuiteSwitcher();

    appHooks.readHash();
    await refreshOfflineQueueCount();
    await loadBoard();
    appHooks.switchTab(state.activeTab, { updateHash: false });
    if (runtime.advisorDrawer?.isOpen()) {
      appHooks.ensureAdvisorThreadsLoaded();
    }
    if (!isSample) {
      flushOfflineQueue();
    }
  } catch (err) {
    if (err.offline) {
      setOfflineStatus(true);
      showToast("Host appears asleep or offline.", { tone: "warn" });
    } else {
      showAuthGate(err.message || "Could not verify session.");
    }
  }
}
