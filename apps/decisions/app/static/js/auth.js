/* Decisions — Auth, Dark-Mode Google Sign-In & Session Lifecycle */

import {
  closeDialog,
  disablePushOnThisDevice,
  flushPendingUndoCommits,
  initGoogleSignIn,
  initToolboxTimezone,
  purgeOnSignOut,
  syncPushSubscriptionOnLoad,
  syncSampleBanner,
} from "toolbox-ui";
import { api, refreshDecisions } from "./api.js";
import { $ } from "./dom.js";
import { appHooks, runtime, state } from "./state.js";

let _gsiCtrl = null;

export function ensureGoogleSignIn() {
  if (!state.googleClientId) return;
  if (!_gsiCtrl) {
    _gsiCtrl = initGoogleSignIn({
      slot: "google-signin-slot",
      clientId: state.googleClientId,
      onCredential: async (credential) => {
        const errEl = $("auth-error");
        errEl.hidden = true;
        try {
          const payload = await api("/api/auth/google", {
            method: "POST",
            body: { credential },
            allowUnauth: true,
          });
          await onAuthenticated(payload);
        } catch (err) {
          errEl.textContent = err.message || "Sign-in failed.";
          errEl.hidden = false;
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
  state.suitePrefs = null;
  state.capabilities = {};
  state.currentDecision = null;
  state.currentAnalysis = null;
  state.navigatingStep = false;
  state.pendingDelete = null;
  state.pendingDeletes.clear();
  state.refiningOptionFor = "";
  state.refiningOptionId = "";
  state.refiningPriorityFor = "";
  state.guideCache.clear();
  state.guideLoading.clear();
  state.guideErrors.clear();
  state.rankDraft.clear();
  state.checkAnswers.clear();
  state.checkInFlight.clear();
  state.checkGridOpen = false;
  state.commitChosenManually = false;
  state.commitDraftedForOptionId = "";
  state.addingNoteFor = null;
  state.criterionClarify.clear();
  state.worriesJarOpen = false;
  state.worriesJarKind = "worry";
  const jarDlg = /** @type {HTMLDialogElement | null} */ ($("worries-jar-dialog"));
  if (jarDlg?.open) closeDialog(jarDlg);
  const editDlg = /** @type {HTMLDialogElement | null} */ ($("item-edit-dialog"));
  if (editDlg?.open) closeDialog(editDlg);
  state.standingsHighlightCriterionId = "";
  state.whatIfOpen = false;
  state.whatIfWeights = null;
  state.whatIfSavedSig = "";
  state.rankCyclesByDec.clear();
  if (runtime.guidedSaveTimer) {
    clearTimeout(runtime.guidedSaveTimer);
    runtime.guidedSaveTimer = null;
    runtime.guidedPendingTitle = null;
  }
  for (const entry of runtime.guidedFieldTimers.values()) clearTimeout(entry.timer);
  runtime.guidedFieldTimers.clear();
  for (const entry of runtime.gutNoteTimers.values()) clearTimeout(entry.timer);
  runtime.gutNoteTimers.clear();
  runtime.gutOptEpochs.clear();
  runtime.gutCheckEpoch += 1;
  for (const entry of runtime.frameNoteTimers.values()) clearTimeout(entry.timer);
  runtime.frameNoteTimers.clear();
  if (runtime.safeguardsSaveTimer) {
    clearTimeout(runtime.safeguardsSaveTimer);
    runtime.safeguardsSaveTimer = null;
  }
  runtime.pendingSafeguardsFlush = null;
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  syncSampleBanner(null);
  $("suite-menu")?.setSuite?.({}, null);
  $("dev-login-wrap").hidden = !state.devBypass;
  ensureGoogleSignIn();
}

export async function signOut() {
  flushPendingUndoCommits({ keepalive: true });
  if (!state.user?.is_sample_workspace) {
    await disablePushOnThisDevice({ silent: true }).catch(() => {});
  }
  try {
    await api("/api/auth/logout", { method: "POST", allowUnauth: true });
  } catch {
    // ignore
  }
  await purgeOnSignOut({ dataCachePrefix: "decisions-data-" });
  showAuthGate();
}

export async function onAuthenticated(payload) {
  const raw = payload?.raw && typeof payload.raw === "object" ? payload.raw : payload || {};
  const sampleWorkspace = payload?.sample_workspace || raw.sample_workspace || null;
  syncSampleBanner(payload);
  state.user = payload?.user || raw.user || null;
  state.profile = payload?.profile || raw.profile || {};
  state.suite = payload?.suite || raw.suite || null;
  state.suitePrefs = raw.suite_prefs || payload?.suite_prefs || null;
  state.capabilities = payload?.capabilities || raw.capabilities || {};
  initToolboxTimezone(state.suitePrefs);
  state.today = payload?.today || raw.today || new Date().toISOString().slice(0, 10);
  state.startMode = state.profile.default_mode || "guided";

  $("auth-view").hidden = true;
  $("app-shell").hidden = false;

  const suiteMenu = $("suite-menu");
  if (suiteMenu && typeof suiteMenu.setSuite === "function") {
    suiteMenu.setSuite(
      { ...state.suite, sample_workspace: sampleWorkspace },
      state.user,
    );
  }

  await refreshDecisions();
  appHooks.renderAdvisorQuickChips();

  state.advisorOpen = Boolean(runtime.advisorDrawer?.isOpen());
  if (state.advisorOpen) {
    appHooks.ensureAdvisorThreadsLoaded();
  }

  await appHooks.applyUrlHash({ resetDefaults: true });
  if (state.activeTab === "list") appHooks.renderDecisionsList();
  else if (state.activeTab === "journal") appHooks.renderCalibrationTab();
  else appHooks.renderWorkbench();
  if (state.capabilities?.push_configured && !state.user?.is_sample_workspace) {
    syncPushSubscriptionOnLoad().catch(() => {});
  }
}
