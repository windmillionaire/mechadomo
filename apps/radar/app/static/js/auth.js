/* Radar — Google Sign-In, Dev Login, Auth Gate & Sign-Out */

import {
  disablePushOnThisDevice,
  flushPendingUndoCommits,
  initGoogleSignIn,
  initToolboxTimezone,
  purgeOnSignOut,
  syncPushSubscriptionOnLoad,
  syncSampleBanner,
} from "toolbox-ui";
import { apiJson } from "./api.js";
import { $ } from "./dom.js";
import { SHARE_CACHE_NAME, appHooks, state } from "./state.js";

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
  state.preferences = payload?.preferences || raw.preferences || state.preferences;
  const savedRadius = Number(state.preferences?.default_radius_miles);
  if (Number.isFinite(savedRadius) && savedRadius >= 0.5 && savedRadius <= 50) {
    state.nearMe.radiusMiles = savedRadius;
  }
  state.facets = payload?.facets || raw.facets || state.facets;

  $("auth-view").hidden = true;
  $("app-shell").hidden = false;

  const suiteMenu = $("suite-menu");
  if (suiteMenu && typeof suiteMenu.setSuite === "function") {
    suiteMenu.setSuite(
      { ...state.suite, sample_workspace: sampleWorkspace },
      state.user,
    );
  }

  if (!state.homeCityAppliedOnce && state.preferences?.home_city) {
    state.placeFilters.city = state.preferences.home_city;
    state.homeCityAppliedOnce = true;
  }

  appHooks.initDiscoverLocation();
  appHooks.applyModeUi({ clearDiscover: false });
  appHooks.applyHashState?.({ resetDefaults: false });

  if (appHooks.isAdvisorOpen()) {
    appHooks.ensureAdvisorLoaded();
  }

  await appHooks.refreshAllData();
  if (state.mode === "place") {
    appHooks.tryAutoLocateNearbyPlaces();
  }
  if (!state.user?.is_sample_workspace) {
    void syncPushSubscriptionOnLoad();
  }
  await appHooks.drainPendingShares();
}

export async function signOut() {
  flushPendingUndoCommits({ keepalive: true });
  if (!state.user?.is_sample_workspace) {
    await disablePushOnThisDevice({ silent: true });
  }
  try {
    await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  } catch {
    // ignore
  }
  if (typeof caches !== "undefined") {
    await caches.delete(SHARE_CACHE_NAME).catch(() => undefined);
  }
  await purgeOnSignOut({ dataCachePrefix: "radar-data-" });
  showAuthGate();
}

export function wireAuthEvents() {
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      const data = await apiJson("/api/auth/dev", { method: "POST", body: JSON.stringify({}) });
      await onSignedIn(data);
    } catch (err) {
      $("auth-error").textContent = err.message || "Dev sign-in failed.";
      $("auth-error").hidden = false;
    }
  });
}
