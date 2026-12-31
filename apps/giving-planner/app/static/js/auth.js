/* Giving Planner — Auth Gate, Dark-Mode Google Sign-In & Logout Lifecycle */

import {
  initGoogleSignIn as tbInitGoogleSignIn,
  initToolboxTimezone,
  purgeOnSignOut,
  syncSampleBanner,
} from "toolbox-ui";
import { apiFetch } from "./api.js";
import { $, flushAllPendingDeletes } from "./dom.js";
import { applyHashState } from "./routing.js";
import { appHooks, state } from "./state.js";

let _gsiCtrl = null;

export function initGoogleSignIn() {
  const cid = state.boot.google_oauth_client_id;
  const slot = $("google-signin-slot");
  if (!slot || !cid) return;
  if (!window.google?.accounts?.id) {
    window.setTimeout(initGoogleSignIn, 250);
    return;
  }
  if (!_gsiCtrl) {
    _gsiCtrl = tbInitGoogleSignIn({
      slot,
      clientId: cid,
      width: 320,
      onCredential: async (credential) => {
        try {
          $("auth-error").hidden = true;
          const data = await apiFetch("/api/auth/google", {
            method: "POST",
            body: { credential },
          });
          await onAuthenticated(data);
        } catch (err) {
          $("auth-error").textContent = err.message;
          $("auth-error").hidden = false;
        }
      },
    });
  } else {
    _gsiCtrl.render();
  }
}

export function showAuthGate() {
  flushAllPendingDeletes();
  appHooks.clearPendingImport();
  state.user = null;
  state.suite = null;
  state.suitePrefs = null;
  syncSampleBanner(null);
  $("suite-menu")?.close?.();
  $("suite-menu")?.setSuite?.({}, null);
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  $("dev-login-wrap").hidden = !state.boot.dev_bypass_enabled;
  initGoogleSignIn();
}

export async function onAuthenticated(authData) {
  const raw = authData?.raw && typeof authData.raw === "object" ? authData.raw : authData || {};
  const sampleWorkspace = authData?.sample_workspace || raw.sample_workspace || null;
  syncSampleBanner(authData);
  state.user = authData.user;
  state.suite = authData.suite || null;
  state.suitePrefs = authData.suite_prefs || raw.suite_prefs || null;
  initToolboxTimezone(state.suitePrefs);
  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  $("suite-menu")?.setSuite?.(
    { ...state.suite, sample_workspace: sampleWorkspace },
    state.user,
  );
  applyHashState({ resetDefaults: false });
  appHooks.restoreAdvisorState();
  await appHooks.refreshAll();
}

export function wireAuthEvents({ onShortcuts = null } = {}) {
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      const data = await apiFetch("/api/auth/dev-login", { method: "POST" });
      await onAuthenticated(data);
    } catch (err) {
      $("auth-error").textContent = err.message;
      $("auth-error").hidden = false;
    }
  });

  const doLogout = async () => {
    $("suite-menu")?.close?.();
    flushAllPendingDeletes();
    await apiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
    await purgeOnSignOut({ dataCachePrefix: "toolbox-giving-data-" });
    showAuthGate();
  };

  const suiteMenu = $("suite-menu");
  suiteMenu?.addEventListener("tb-logout", doLogout);
  suiteMenu?.addEventListener("tb-shortcuts", () => onShortcuts?.());
}
