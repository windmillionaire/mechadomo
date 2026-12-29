/* Decisions — Entrypoint: Hook Registration & App Bootstrap */

import { fetchBootstrap } from "toolbox-ui";
import { ensureAdvisorThreadsLoaded, renderAdvisorQuickChips } from "./js/advisor.js";
import { api } from "./js/api.js";
import { onAuthenticated, showAuthGate } from "./js/auth.js";
import { bindEvents } from "./js/events.js";
import { appHooks, state } from "./js/state.js";
import { renderCalibrationTab, renderDecisionsList } from "./js/views/list_calibration.js";
import {
  applyUrlHash,
  renderStartResumeStrip,
  renderTemplatesGrid,
  renderWorkbench,
  setActiveTab,
  syncUrlHash,
  updateTabBadges,
} from "./js/views/workbench.js";

// ── Wire Cross-View Callback Registry ────────────────────────────────────────

Object.assign(appHooks, {
  showAuthGate,
  renderWorkbench,
  setActiveTab,
  syncUrlHash,
  applyUrlHash,
  updateTabBadges,
  renderStartResumeStrip,
  renderTemplatesGrid,
  renderDecisionsList,
  renderCalibrationTab,
  renderAdvisorQuickChips,
  ensureAdvisorThreadsLoaded,
});

// ── Bootstrap ────────────────────────────────────────────────────────────────

async function bootstrap() {
  bindEvents();
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  try {
    const pub = await api("/api/public-config", { allowUnauth: true });
    state.googleClientId = pub.google_oauth_client_id || pub.google_client_id || "";
    state.devBypass = Boolean(pub.dev_bypass_active ?? pub.dev_bypass);
  } catch {
    // fallback if offline
  }
  try {
    const boot = await fetchBootstrap();
    if (boot.authenticated) {
      await onAuthenticated(boot);
    } else {
      showAuthGate();
    }
  } catch {
    showAuthGate();
  }
}

bootstrap();
