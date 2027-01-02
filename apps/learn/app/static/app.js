/* Learn — Entrypoint: Hook Registry, Global Controls, Keyboard Shortcuts & Boot */

import {
  attachBackdropDismiss,
  initSettingsModal,
  initShortcutsDialog,
  initToolboxTimezone,
  syncTimezoneCookie,
} from "toolbox-ui";
import {
  initAdvisorControllers,
  sendAdvisorMessage,
  setAdvisorOpen,
  syncAdvisorContext,
  wireAdvisorEvents,
} from "./js/advisor.js";
import { bootstrapApp, showAuthGate, wireAuthEvents } from "./js/auth.js";
import { els } from "./js/dom.js";
import { openArtifactDialog, wireMediaArtifactEvents } from "./js/modals/media_artifact.js";
import { openDomainsDialog, openShareDialog, wireShareDomainsEvents } from "./js/modals/share_domains.js";
import { applyHashState, switchTab, wireScrollJumpControls } from "./js/nav.js";
import { appHooks, state } from "./js/state.js";
import { loadAtlasData, renderAtlasTopicsList, wireAtlasEvents } from "./js/views/atlas.js";
import {
  loadDomains,
  loadSharedInbox,
  openLesson,
  openSharedTopic,
  refreshActiveLessonCues,
  renderActiveLesson,
  renderHomeQuickBanners,
  renderLessonArtifacts,
  renderLessonMediaStrip,
  showExploreHome,
  wireExploreEvents,
} from "./js/views/explore.js";

// ── Wire Acyclic Cross-Module Callback Registry ─────────────────────────────

Object.assign(appHooks, {
  showAuthGate,
  renderHomeQuickBanners,
  loadSharedInbox,
  loadDomains,
  openSharedTopic,
  openLesson,
  showExploreHome,
  renderActiveLesson,
  renderLessonMediaStrip,
  renderLessonArtifacts,
  refreshActiveLessonCues,
  loadAtlasData,
  renderAtlasTopicsList,
  openShareDialog,
  openArtifactDialog,
  setAdvisorOpen,
  sendAdvisorMessage,
  syncAdvisorContext,
});

// ── Event Wiring & Boot ─────────────────────────────────────────────────────

function wireEvents() {
  [
    els.lightboxDialog,
    els.illustrationDialog,
    els.artifactDialog,
    els.shareDialog,
    els.domainsDialog,
  ].forEach((dlg) => attachBackdropDismiss(dlg));

  const shortcutsCtrl = initShortcutsDialog({
    dialog: els.shortcutsDialog,
    appShell: els.appShell,
    title: "Keyboard Shortcuts",
    shortcuts: [
      { keys: ["Ctrl/⌘", "."], description: "Toggle AI Guide (or press a)" },
      { keys: ["1", "2"], description: "Switch Explore / Atlas" },
      { keys: ["n"], description: "New Topic" },
      { keys: [","], description: "Open settings" },
      { keys: ["?"], description: "Keyboard shortcuts" },
      { keys: ["Esc"], description: "Close drawer or dialog" },
    ],
  });

  initAdvisorControllers();
  initSettingsModal({
    appShell: els.appShell,
    onSuiteSaved: (suitePrefs) => {
      state.suitePrefs = suitePrefs || null;
      initToolboxTimezone(state.suitePrefs);
    },
    onDeepLink: ({ action }) => {
      if (action === "open-domains") {
        openDomainsDialog();
      }
    },
  });
  wireAuthEvents({
    onOpenShortcuts: () => shortcutsCtrl?.open(),
  });

  const goNewTopic = () => {
    els.suiteMenu?.close?.();
    switchTab("explore");
    showExploreHome();
    els.customTopicInput.focus();
  };
  els.topbarNewBtn.addEventListener("click", goNewTopic);

  // Tabs (Desktop + Mobile Bottom Nav)
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".tab-btn, .bottom-nav-btn"))) {
    btn.addEventListener("click", () => {
      const targetTab = btn.dataset.tab;
      if (!targetTab) return;
      switchTab(targetTab, { resetExplore: targetTab === "explore" });
    });
  }

  wireExploreEvents();
  wireAtlasEvents();
  wireMediaArtifactEvents();
  wireShareDomainsEvents();
  wireAdvisorEvents();
  wireScrollJumpControls();

  // App-specific keyboard shortcuts (Advisor & `?` shortcuts handled by shared controllers)
  document.addEventListener("keydown", (ev) => {
    if (els.appShell.hidden) return;
    const active = document.activeElement;
    const inEditable =
      active instanceof HTMLElement &&
      (active.tagName === "INPUT" ||
        active.tagName === "TEXTAREA" ||
        active.tagName === "SELECT" ||
        active.isContentEditable);
    if (document.querySelector("dialog:modal")) return;
    if (inEditable || ev.metaKey || ev.ctrlKey || ev.altKey) return;

    if (ev.key === "n") {
      ev.preventDefault();
      goNewTopic();
    } else if (ev.key === "1") {
      switchTab("explore", { resetExplore: true });
    } else if (ev.key === "2") {
      switchTab("atlas");
    }
  });

  window.addEventListener("popstate", () => {
    if (!els.appShell.hidden) applyHashState({ resetDefaults: true });
  });
  window.addEventListener("hashchange", () => {
    if (!els.appShell.hidden) applyHashState({ resetDefaults: true });
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") syncTimezoneCookie();
  });
}

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}

initToolboxTimezone();
wireEvents();
bootstrapApp();
