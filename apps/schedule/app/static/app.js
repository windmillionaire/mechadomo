/* Schedule — Entrypoint: Hook Registration, Service Worker & App Bootstrap */

import { ensureAdvisorThreadsLoaded, openAdvisorWithPrompt } from "./js/advisor.js";
import { bootstrapSession, showAuthGate } from "./js/auth.js";
import {
  loadBoardImpl,
  readHash,
  renderAllViewsImpl,
  switchTab,
  syncHash,
  wireEvents,
} from "./js/events.js";
import { openDayDialog, openMoveDialog, openTaskDialog, refreshTaskTagSuggestions } from "./js/modals/dialogs.js";
import { openWrapUpDialog } from "./js/modals/wrapup.js";
import { appHooks } from "./js/state.js";
import { renderUpcomingView } from "./js/views/matrix.js";
import { initOrResumePlan } from "./js/views/plan.js";
import { loadRhythm, openPresetDialog } from "./js/views/routine.js";

Object.assign(appHooks, {
  loadBoard: loadBoardImpl,
  renderAllViews: renderAllViewsImpl,
  showAuthGate,
  bootstrapSession,
  switchTab,
  syncHash,
  readHash,
  initOrResumePlan,
  openTaskDialog,
  openMoveDialog,
  openDayDialog,
  openPresetDialog,
  openWrapUpDialog,
  loadRhythm,
  openAdvisorWithPrompt,
  ensureAdvisorThreadsLoaded,
  renderUpcomingView,
  refreshTaskTagSuggestions,
});

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });
}

wireEvents();
bootstrapSession();
