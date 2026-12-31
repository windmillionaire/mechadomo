/* Learn — Auth Gate, Dark-Mode Google Sign-In, Suite Menu & Bootstrap */

import {
  fetchBootstrap,
  flushPendingUndoCommits,
  initGoogleSignIn,
  initToolboxTimezone,
  purgeOnSignOut,
  syncSampleBanner,
} from "toolbox-ui";
import { apiJson } from "./api.js";
import { els } from "./dom.js";
import { applyHashState, scheduleScrollJumpSync, updateDueBadges } from "./nav.js";
import { offlineReviewQueue } from "./offline.js";
import { appHooks, STORAGE_KEYS, state } from "./state.js";

let _gisCtrl = null;
let _gisInitTimer = null;

export function showAuthGate(errorMsg = "") {
  flushPendingUndoCommits();
  state.user = null;
  state.suitePrefs = null;
  state.sampleWorkspace = null;
  offlineReviewQueue.setUserScope(state.user?.id);
  state.suite = null;
  els.appShell.hidden = true;
  els.authView.hidden = false;
  syncSampleBanner(null);
  els.suiteMenu?.setSuite?.({}, null);
  els.devLoginWrap.hidden = !state.devBypassEnabled;
  els.authError.hidden = !errorMsg;
  els.authError.textContent = errorMsg;
  mountGoogleSignIn();
  scheduleScrollJumpSync();
}

export function mountGoogleSignIn() {
  if (!state.googleClientId || !els.googleSlot) return;
  if (!_gisCtrl) {
    _gisCtrl = initGoogleSignIn({
      slot: els.googleSlot,
      clientId: state.googleClientId,
      onCredential: async (credential) => {
        try {
          els.authError.hidden = true;
          await apiJson("/api/auth/google", {
            method: "POST",
            body: { credential },
          });
          await bootstrapApp();
        } catch (err) {
          els.authError.textContent = err.message || "Google sign-in failed.";
          els.authError.hidden = false;
        }
      },
    });
  }
  if (_gisCtrl.render()) return;
  if (_gisInitTimer) clearInterval(_gisInitTimer);
  let tries = 0;
  _gisInitTimer = setInterval(() => {
    tries += 1;
    if (!els.authView.hidden && _gisCtrl?.render()) {
      clearInterval(_gisInitTimer);
      _gisInitTimer = null;
    } else if (tries > 40) {
      clearInterval(_gisInitTimer);
      _gisInitTimer = null;
    }
  }, 150);
}

export function renderSuiteSwitcher() {
  els.suiteMenu?.setSuite(
    { suite: state.suite, user: state.user, sample_workspace: state.sampleWorkspace },
    state.user,
  );
}

/** @param {Record<string, any>} [opts] */
export function wireAuthEvents({ onOpenShortcuts } = {}) {
  els.suiteMenu?.setUtilities([]);
  els.suiteMenu?.addEventListener("tb-shortcuts", () => onOpenShortcuts?.());
  els.suiteMenu?.addEventListener("tb-logout", async () => {
    flushPendingUndoCommits();
    await purgeOnSignOut({ queue: offlineReviewQueue, dataCachePrefix: "learn-" });
    await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" }).catch(() => {});
    showAuthGate();
  });

  els.devLoginBtn.addEventListener("click", async () => {
    try {
      await apiJson("/api/auth/dev", { method: "POST" });
      await bootstrapApp();
    } catch (err) {
      els.authError.textContent = err.message;
      els.authError.hidden = false;
    }
  });
}

export async function bootstrapApp() {
  try {
    const pubResp = await fetch("/api/public-config", { credentials: "same-origin", cache: "no-store" });
    if (pubResp.ok) {
      const pub = await pubResp.json().catch(() => ({}));
      state.googleClientId = pub.google_oauth_client_id || "";
      state.devBypassEnabled = Boolean(pub.dev_bypass_enabled);
      state.artifactOrigin = pub.artifact_origin || "";
      state.youtubeEnabled = Boolean(pub.youtube_enabled);
    }
  } catch {
    // proceed to bootstrap probe
  }

  const boot = await fetchBootstrap({ urls: ["/api/bootstrap", "/api/me", "/api/auth/me"] });
  if (boot.status === 0 && boot.error) {
    showAuthGate("Could not reach server.");
    return;
  }
  if (!boot.authenticated) {
    showAuthGate();
    return;
  }

  const raw = boot.raw || {};
  state.sampleWorkspace = boot.sample_workspace || raw.sample_workspace || null;
  syncSampleBanner(boot);
  state.googleClientId = raw.google_oauth_client_id || state.googleClientId;
  state.devBypassEnabled = Boolean(raw.dev_bypass_enabled ?? state.devBypassEnabled);
  state.artifactOrigin = raw.artifact_origin || state.artifactOrigin;
  state.youtubeEnabled = Boolean(raw.youtube_enabled ?? state.youtubeEnabled);
  state.user = boot.user;
  offlineReviewQueue.setUserScope(state.user?.id);
  const isSample = Boolean(state.user?.is_sample_workspace);
  if (!isSample) {
    await offlineReviewQueue.claimUnowned(state.user.email);
  }
  state.suite = boot.suite || null;
  state.suitePrefs = raw.suite_prefs || null;
  initToolboxTimezone(state.suitePrefs);
  state.preferences = raw.preferences || state.preferences;
  state.continueLesson = raw.continue_lesson || null;
  state.dueCount = raw.due_count || 0;
  state.totalCards = raw.total_cards || 0;

  els.authView.hidden = true;
  els.appShell.hidden = false;

  renderSuiteSwitcher();
  updateDueBadges();

  // Desktop remembers advisor open state; mobile defaults closed
  const isDesktop = window.matchMedia("(min-width: 961px)").matches;
  const savedOpen = (() => {
    try {
      return localStorage.getItem(STORAGE_KEYS.advisorOpen) === "1";
    } catch {
      return false;
    }
  })();
  appHooks.setAdvisorOpen(isDesktop && savedOpen);

  await Promise.all([appHooks.loadDomains(), appHooks.loadSharedInbox()]);
  if (!isSample) {
    await appHooks.syncPendingOfflineReviews({ quiet: true });
  }
  await applyHashState({ resetDefaults: false });
  scheduleScrollJumpSync();
}
