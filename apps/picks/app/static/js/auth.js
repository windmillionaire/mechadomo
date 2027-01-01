/* Picks — Auth Gate, Dark-Mode Google Sign-In, Session Bootstrap & Sign Out */

import {
  fetchBootstrap,
  flushPendingUndoCommits,
  initGoogleSignIn,
  initToolboxTimezone,
  purgeOnSignOut,
  syncSampleBanner,
} from "toolbox-ui";
import { apiJson, refreshAllData } from "./api.js";
import { $ } from "./dom.js";
import { appHooks, state } from "./state.js";

let _gsiCtrl = null;

export function ensureGoogleSignIn() {
  const cid = state.publicConfig?.google_oauth_client_id;
  if (!cid) return;
  if (!_gsiCtrl) {
    _gsiCtrl = initGoogleSignIn({
      slot: "google-signin-slot",
      clientId: cid,
      onCredential: async (credential) => {
        try {
          $("auth-error").hidden = true;
          const data = await apiJson("/api/auth/google", {
            method: "POST",
            body: JSON.stringify({ credential }),
          });
          await onSignedIn(data);
        } catch (err) {
          $("auth-error").textContent = err.message || "Sign-in failed.";
          $("auth-error").hidden = false;
        }
      },
    });
  }
  let attempts = 0;
  const tryRender = () => {
    if ($("auth-view").hidden) return;
    if (_gsiCtrl.render() || attempts >= 30) return;
    attempts += 1;
    window.setTimeout(tryRender, 180);
  };
  tryRender();
}

export function showAuthGate() {
  state.user = null;
  state.suite = null;
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  syncSampleBanner(null);
  $("suite-menu")?.setSuite?.({}, null);
  if (state.publicConfig?.dev_bypass_active) {
    $("dev-login-wrap").hidden = false;
  }
  ensureGoogleSignIn();
}

export async function onSignedIn(payload) {
  const raw = payload?.raw && typeof payload.raw === "object" ? payload.raw : payload || {};
  const sampleWorkspace = payload?.sample_workspace || raw.sample_workspace || null;
  syncSampleBanner(payload);
  state.user = payload?.user || raw.user || null;
  state.suite = payload?.suite || raw.suite || null;
  state.suitePrefs = payload?.suite_prefs || raw.suite_prefs || null;
  initToolboxTimezone(state.suitePrefs);
  state.capabilities = payload?.capabilities || raw.capabilities || state.capabilities;
  state.sync = payload?.sync || raw.sync || null;

  $("auth-view").hidden = true;
  $("app-shell").hidden = false;

  const suiteMenu = $("suite-menu");
  if (suiteMenu && typeof suiteMenu.setSuite === "function") {
    suiteMenu.setSuite(
      { ...state.suite, sample_workspace: sampleWorkspace },
      state.user,
    );
  }

  appHooks.applyMediumUi?.();
  appHooks.applyHashState?.({ resetDefaults: false });
  if (appHooks.isAdvisorOpen?.()) {
    appHooks.ensureAdvisorLoaded?.();
  }
  await refreshAllData();
  if (state.sync?.syncing) {
    appHooks.startSyncPolling?.();
  }
}

export async function signOut() {
  flushPendingUndoCommits({ keepalive: true });
  try {
    await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  } catch {
    // ignore logout transport error
  }
  await purgeOnSignOut({ dataCachePrefix: "picks-data-" });
  appHooks.clearEnrichCache?.();
  showAuthGate();
}

export function wireAuthEvents() {
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      const boot = await fetchBootstrap();
      if (!boot.authenticated) throw new Error("Dev login unavailable.");
      await onSignedIn(boot);
    } catch (err) {
      $("auth-error").textContent = err.message || "Dev login unavailable.";
      $("auth-error").hidden = false;
    }
  });
}
