/* Decisions — Entrypoint: Hook Registration & App Bootstrap */

import { fetchBootstrap, initSettingsModal, initToolboxTimezone } from "toolbox-ui";
import { ensureAdvisorThreadsLoaded, renderAdvisorQuickChips } from "./js/advisor.js";
import { api, refreshDecisions } from "./js/api.js";
import { onAuthenticated, showAuthGate } from "./js/auth.js";
import { $ } from "./js/dom.js";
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
  initToolboxTimezone();
  bindEvents();
  initSettingsModal({
    appShell: $("app-shell"),
    onSuiteSaved: (suitePrefs) => {
      state.suitePrefs = suitePrefs || null;
      initToolboxTimezone(state.suitePrefs);
      if (state.user) refreshDecisions().catch(() => {});
    },
    onAppSaved: (resp) => {
      const nextProfile = Object.assign({}, state.profile);
      const nextMode = resp?.values?.default_mode;
      if (nextMode) {
        nextProfile.default_mode = nextMode;
        state.startMode = nextMode;
        for (const b of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-start-mode]"))) {
          b.setAttribute("aria-pressed", String(b.dataset.startMode === state.startMode));
        }
        renderTemplatesGrid();
      }
      if (typeof resp?.ai_notes === "string") {
        nextProfile.notes = resp.ai_notes;
      }
      state.profile = nextProfile;
    },
  });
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
