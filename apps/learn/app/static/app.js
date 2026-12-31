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
  wireAdvisorEvents,
} from "./js/advisor.js";
import { bootstrapApp, showAuthGate, wireAuthEvents } from "./js/auth.js";
import { els } from "./js/dom.js";
import { wireCardEditEvents } from "./js/modals/card_edit.js";
import { openArtifactDialog, wireMediaArtifactEvents } from "./js/modals/media_artifact.js";
import { openDomainsDialog, openShareDialog, wireShareDomainsEvents } from "./js/modals/share_domains.js";
import { applyHashState, switchTab, wireScrollJumpControls } from "./js/nav.js";
import { appHooks, state } from "./js/state.js";
import {
  closeAtlasTopicDetail,
  loadAtlasData,
  openAtlasTopicDetail,
  renderAtlasTopicDetail,
  wireAtlasEvents,
} from "./js/views/atlas.js";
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
import {
  flipFlashcard,
  gradeCurrentCard,
  loadReviewData,
  syncPendingOfflineReviews,
  undoLastReview,
  wireReviewEvents,
} from "./js/views/review.js";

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
  loadReviewData,
  syncPendingOfflineReviews,
  loadAtlasData,
  openAtlasTopicDetail,
  closeAtlasTopicDetail,
  renderAtlasTopicDetail,
  openShareDialog,
  openArtifactDialog,
  setAdvisorOpen,
  sendAdvisorMessage,
});

// ── Event Wiring & Boot ─────────────────────────────────────────────────────

function wireEvents() {
  [
    els.lightboxDialog,
    els.illustrationDialog,
    els.artifactDialog,
    els.shareDialog,
    els.domainsDialog,
    els.cardEditDialog,
  ].forEach((dlg) => attachBackdropDismiss(dlg));

  const shortcutsCtrl = initShortcutsDialog({
    dialog: els.shortcutsDialog,
    appShell: els.appShell,
    title: "Keyboard Shortcuts",
    shortcuts: [
      { keys: ["Ctrl/⌘", "."], description: "Toggle AI Guide (or press a)" },
      { keys: ["1", "2", "3"], description: "Switch Explore / Review / Atlas" },
      { keys: ["n"], description: "New Topic" },
      { keys: ["Space"], description: "Flip flashcard (Review)" },
      { keys: ["1", "4"], description: "Rate flashcard Again to Easy (Review)" },
      { keys: ["z"], description: "Undo last card rating (Review)" },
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
    onAppSaved: (resp) => {
      if (resp?.values && "fast_mode" in resp.values) {
        state.preferences = {
          ...state.preferences,
          fast_mode: Boolean(resp.values.fast_mode),
        };
      }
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
      if (targetTab === "atlas" && state.activeTab === "atlas" && state.atlasDetailLesson) {
        closeAtlasTopicDetail({ pushHistory: false });
        return;
      }
      switchTab(targetTab);
    });
  }

  wireExploreEvents();
  wireReviewEvents();
  wireCardEditEvents();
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
    } else if (
      ev.key.toLowerCase() === "z" &&
      state.activeTab === "review" &&
      state.reviewView === "session" &&
      state.lastReviewUndo
    ) {
      ev.preventDefault();
      undoLastReview();
    } else if (state.activeTab === "review" && state.reviewView === "session" && state.reviewQueue[state.reviewIndex]) {
      if (ev.key === " ") {
        ev.preventDefault();
        flipFlashcard();
      } else if (state.reviewFlipped && ["1", "2", "3", "4"].includes(ev.key)) {
        ev.preventDefault();
        gradeCurrentCard(Number(ev.key));
      }
    } else if (ev.key === "1") {
      switchTab("explore");
    } else if (ev.key === "2") {
      switchTab("review");
    } else if (ev.key === "3") {
      switchTab("atlas");
    }
  });

  window.addEventListener("popstate", () => {
    if (!els.appShell.hidden) applyHashState({ resetDefaults: true });
  });
  window.addEventListener("hashchange", () => {
    if (!els.appShell.hidden) applyHashState({ resetDefaults: true });
  });
  window.addEventListener("online", () => syncPendingOfflineReviews({ quiet: false }));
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
