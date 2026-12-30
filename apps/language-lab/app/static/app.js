import { initSettingsModal, initShortcutsDialog, initToolboxTimezone, scrollIntoViewSafe, swapPanel } from "toolbox-ui";
import {
  initAdvisorControllers,
  loadTutorThreads,
  openAdvisorWithPrompt,
  wireAdvisorEvents,
} from "./js/advisor.js";
import { loadPublicConfig } from "./js/api.js";
import { cancelRecording } from "./js/audio.js";
import {
  bootAuthenticated,
  showAuthGate,
  syncProfileChrome,
  toggleAccentMode,
  wireAuthEvents,
} from "./js/auth.js";
import { $, detectClientTimezone, localPlainDateIso, syncTimezoneCookie } from "./js/dom.js";
import {
  initAutofillDialogs,
  openCardDialog,
  openDrillDialog,
  openPlacementDialog,
  openProfileDialog,
  wireModalEvents,
} from "./js/modals/dialogs.js";
import { syncPendingReviews } from "./js/offline.js";
import { actions, refs, state } from "./js/state.js";
import { loadAllCards, wireDecksEvents } from "./js/views/decks.js";
import {
  loadReviewQueue,
  renderReviewTab,
  revealCurrentCardAnswer,
  submitReviewGrade,
  wireReviewEvents,
} from "./js/views/review.js";
import { loadSpeakData, wireSpeakEvents } from "./js/views/speak.js";
import { loadVideos, stopVideoLoop, wireWatchEvents } from "./js/views/watch.js";

// ── Tabs & URL Hash Sync ─────────────────────────────────────────────────────

function switchTab(tabKey, { updateHash = true } = {}) {
  cancelRecording();
  const valid = new Set(["review", "watch", "speak", "decks"]);
  const next = valid.has(tabKey) ? tabKey : "review";
  state.activeTab = next;

  const panelsRoot = $("panel-review")?.parentElement || document.body;
  swapPanel(panelsRoot, () => {
    for (const key of valid) {
      const btn = $(`tab-${key}`);
      const panel = $(`panel-${key}`);
      const selected = key === next;
      btn.classList.toggle("active", selected);
      btn.setAttribute("aria-selected", String(selected));
      panel.hidden = !selected;
      if (selected) scrollIntoViewSafe(btn, { block: "nearest", inline: "center", behavior: "instant" });
    }
  });
  if (updateHash) {
    const params = new URLSearchParams(window.location.hash.replace(/^#/, ""));
    if (next === "review") params.delete("tab");
    else params.set("tab", next);
    const nextHash = params.toString() ? `#${params.toString()}` : "";
    const nextUrl = `${window.location.pathname}${nextHash}`;
    const currentUrl = `${window.location.pathname}${window.location.hash}`;
    if (currentUrl !== nextUrl) {
      history.pushState(null, "", nextUrl);
    }
  }
  if (next === "watch") loadVideos();
  if (next === "speak") loadSpeakData();
  if (next === "decks") loadAllCards();
}

function applyHashState({ resetDefaults = false } = {}) {
  const params = new URLSearchParams(window.location.hash.replace(/^#/, ""));
  const tab = params.get("tab") || (resetDefaults ? "review" : state.activeTab);
  switchTab(tab, { updateHash: false });
}

function registerActions() {
  Object.assign(actions, {
    showAuthGate,
    bootAuthenticated,
    syncProfileChrome,
    toggleAccentMode,
    switchTab,
    applyHashState,
    loadReviewQueue,
    renderReviewTab,
    loadVideos,
    stopVideoLoop,
    loadSpeakData,
    loadAllCards,
    loadTutorThreads,
    openAdvisorWithPrompt,
    openCardDialog,
    openDrillDialog,
    openProfileDialog,
    openPlacementDialog,
  });
}

function wireEvents() {
  wireAuthEvents();
  wireReviewEvents();
  wireWatchEvents();
  wireSpeakEvents();
  wireDecksEvents();
  wireModalEvents();
  wireAdvisorEvents();

  // Tabs
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#main-tablist .tab-btn"))) {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  }
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-jump-tab]"))) {
    btn.addEventListener("click", () => switchTab(btn.dataset.jumpTab));
  }

  // Review & tab keyboard shortcuts (? and Cmd/Ctrl+./a/Esc are handled by toolbox-ui)
  document.addEventListener("keydown", (e) => {
    if ($("app-shell")?.hidden) return;
    if (document.querySelector("dialog:modal")) return;
    const targetEl = e.target instanceof HTMLElement ? e.target : null;
    const tag = (targetEl?.tagName || "").toLowerCase();
    const isTyping =
      tag === "input" || tag === "textarea" || tag === "select" || Boolean(targetEl?.isContentEditable);
    if (isTyping || e.metaKey || e.ctrlKey || e.altKey) return;

    if (state.activeTab === "review" && e.key === " " && !state.cardRevealed && $("reveal-card-btn")) {
      e.preventDefault();
      revealCurrentCardAnswer();
      return;
    }
    if (state.activeTab === "review" && state.cardRevealed && ["1", "2", "3", "4"].includes(e.key)) {
      const card = state.reviewQueue?.cards?.[state.reviewIndex];
      if (card) {
        e.preventDefault();
        submitReviewGrade(card, Number(e.key));
        return;
      }
    }
    const tabMap = { 1: "review", 2: "watch", 3: "speak", 4: "decks" };
    if (tabMap[e.key]) {
      e.preventDefault();
      switchTab(tabMap[e.key]);
    }
  });

  let lastNavUrl = "";
  let navDedupeTimer = 0;
  const onHistoryNav = () => {
    const cur = `${window.location.pathname}${window.location.search}${window.location.hash}`;
    if (cur === lastNavUrl) return;
    lastNavUrl = cur;
    clearTimeout(navDedupeTimer);
    navDedupeTimer = window.setTimeout(() => {
      lastNavUrl = "";
    }, 0);
    applyHashState({ resetDefaults: true });
  };
  window.addEventListener("popstate", onHistoryNav);
  window.addEventListener("hashchange", onHistoryNav);
  window.addEventListener("online", syncPendingReviews);
}

async function init() {
  registerActions();
  initToolboxTimezone();
  syncTimezoneCookie();
  let lastSeenLocalDate = localPlainDateIso();
  let lastSeenTz = detectClientTimezone();
  const handleRollover = () => {
    if (document.visibilityState && document.visibilityState !== "visible") return;
    const nowTz = syncTimezoneCookie();
    const nowDate = localPlainDateIso();
    if (nowTz !== lastSeenTz || nowDate !== lastSeenLocalDate) {
      lastSeenTz = nowTz;
      lastSeenLocalDate = nowDate;
      if (state.user) {
        syncProfileChrome();
        loadReviewQueue().catch(() => undefined);
      }
    }
  };
  document.addEventListener("visibilitychange", handleRollover);
  window.addEventListener("pageshow", handleRollover);

  // Initialize shared UI controllers
  initAdvisorControllers();

  refs.shortcutsCtrl = initShortcutsDialog({
    appShell: $("app-shell"),
    shortcuts: [
      { keys: ["Ctrl/Cmd", "."], description: "Toggle AI Tutor" },
      { keys: ["A"], description: "Toggle AI Tutor" },
      { keys: ["1", "4"], description: "Switch tabs (or rate flipped card)" },
      { keys: ["Space"], description: "Reveal flashcard answer" },
      { keys: [","], description: "Open settings" },
      { keys: ["?"], description: "Show keyboard shortcuts" },
      { keys: ["Esc"], description: "Close drawer, popover, or dialog" },
    ],
  });

  initSettingsModal({
    appShell: $("app-shell"),
    onSuiteSaved: (suitePrefs) => {
      state.suitePrefs = suitePrefs || null;
      initToolboxTimezone(state.suitePrefs ?? undefined);
      syncTimezoneCookie();
      if (state.user) {
        syncProfileChrome();
        loadReviewQueue().catch(() => undefined);
      }
    },
    onAppSaved: (resp) => {
      const rawMode = resp?.values?.accent_mode ?? resp?.app_settings?.values?.accent_mode;
      if (rawMode && state.user) {
        state.user.accent_mode = rawMode === "fast" ? "fast" : "deep";
        syncProfileChrome();
        if (state.activeTab === "review" && !state.recorder) {
          renderReviewTab();
        }
      }
    },
    onDeepLink: (detail) => {
      if (detail?.tab) switchTab(detail.tab);
    },
  });

  initAutofillDialogs();
  wireEvents();

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => undefined);
  }

  await loadPublicConfig();
  await bootAuthenticated();
}

init();
