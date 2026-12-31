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
  renderWorkbench,
  setActiveTab,
  syncStepFooter,
  syncUrlHash,
  updateTabBadges,
} from "./js/views/workbench.js";

// ── Wire Cross-View Callback Registry ────────────────────────────────────────

Object.assign(appHooks, {
  showAuthGate,
  renderWorkbench,
  syncStepFooter,
  setActiveTab,
  syncUrlHash,
  applyUrlHash,
  updateTabBadges,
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
      }
      if (typeof resp?.ai_notes === "string") {
        nextProfile.notes = resp.ai_notes;
      }
      state.profile = nextProfile;
    },
  });
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
    navigator.serviceWorker.addEventListener("message", (event) => {
      const msg = event?.data || {};
      if (msg.type === "OPEN_URL" && typeof msg.url === "string") {
        try {
          const target = new URL(msg.url, window.location.origin);
          if (target.origin === window.location.origin && target.hash) {
            if (window.location.hash !== target.hash) {
              window.location.hash = target.hash;
            } else if (state.user) {
              void applyUrlHash({ resetDefaults: true });
            }
          }
        } catch {
          // ignore malformed SW url
        }
      }
    });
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
