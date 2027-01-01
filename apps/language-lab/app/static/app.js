import {
  flushPendingUndoCommits,
  initSettingsModal,
  initShortcutsDialog,
  initToolboxTimezone,
  scrollIntoViewSafe,
  swapPanel,
} from "toolbox-ui";
import {
  initAdvisorControllers,
  loadTutorThreads,
  openAdvisorWithPrompt,
  wireAdvisorEvents,
} from "./js/advisor.js";
import { apiJson, loadPublicConfig } from "./js/api.js";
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
  closeDialogById,
  initAutofillDialogs,
  openCardDialog,
  openDialogById,
  openDrillDialog,
  openPlacementDialog,
  openProfileDialog,
  wireModalEvents,
} from "./js/modals/dialogs.js";
import { syncPendingReviews } from "./js/offline.js";
import { actions, getDeckProfile, refs, state } from "./js/state.js";
import { loadAllCards, openPrintSheetDialog, wireDecksEvents } from "./js/views/decks.js";
import {
  loadProfiles,
  renderProfilesTab,
  resetTransientProfileViews,
  wireProfileEvents,
} from "./js/views/profile.js";
import {
  clearLastReviewUndo,
  loadReviewQueue,
  playCurrentReviewCardAudio,
  renderDeckContextHeader,
  renderReviewTab,
  revealCurrentCardAnswer,
  setDeckView,
  submitReviewGrade,
  undoLastReviewGrade,
  wireReviewEvents,
} from "./js/views/review.js";
import { loadSpeakData, wireSpeakEvents } from "./js/views/speak.js";
import { jumpToSourceClip, loadVideos, stopVideoLoop, wireWatchEvents } from "./js/views/watch.js";

// ── Tabs, Per-Profile Deck Navigation & URL Hash Sync ────────────────────────

function syncUrlHash() {
  const params = new URLSearchParams();
  const tab = state.activeTab;
  if (tab === "review") {
    const deckProf = getDeckProfile();
    const includeProfile = Boolean(
      deckProf?.id && (state.profiles.length > 1 || deckProf.id !== state.profile?.id),
    );
    const includeView = state.deckView === "cards";
    if (includeProfile || includeView) {
      params.set("tab", "review");
      if (includeProfile) params.set("profile", deckProf.id);
      if (includeView) params.set("view", "cards");
    }
  } else {
    params.set("tab", tab);
  }
  const nextHash = params.toString() ? `#${params.toString()}` : "";
  const nextUrl = `${window.location.pathname}${nextHash}`;
  const currentUrl = `${window.location.pathname}${window.location.hash}`;
  if (currentUrl !== nextUrl) {
    history.pushState(null, "", nextUrl);
  }
}

function switchTab(tabKey, { updateHash = true } = {}) {
  cancelRecording();
  const prevTab = state.activeTab;
  const rawKey = tabKey === "decks" ? "review" : tabKey;
  if (tabKey === "decks") {
    state.deckView = "cards";
  }
  const valid = new Set(["review", "watch", "speak", "profile"]);
  const next = valid.has(rawKey) ? rawKey : "review";
  if (prevTab === "watch" && next !== "watch") {
    stopVideoLoop();
  }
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
  const main = document.querySelector(".workspace-main");
  if (main) main.scrollTop = 0;
  if (updateHash) {
    syncUrlHash();
  }
  if (next === "review") {
    renderDeckContextHeader();
    if (state.deckView === "cards") {
      loadAllCards();
    } else if (state.reviewQueue?.profile?.id !== getDeckProfile()?.id) {
      loadReviewQueue();
    }
  }
  if (next === "watch") loadVideos();
  if (next === "speak") loadSpeakData();
  if (next === "profile") loadProfiles();
}

async function openProfileDeck(profileId, { view = "study", activate = true } = {}) {
  const pid = String(profileId || "").trim();
  if (!pid) return;
  flushPendingUndoCommits({ keepalive: true });
  resetTransientProfileViews();
  state.viewedProfileId = pid;
  state.deckView = view === "cards" ? "cards" : "study";

  if (activate && pid !== state.profile?.id) {
    try {
      const res = await apiJson(`/api/profiles/${encodeURIComponent(pid)}/activate`, {
        method: "POST",
      });
      if (res.active_profile || res.profile) {
        state.profile = res.active_profile || res.profile;
      }
      if (res.profiles) {
        state.profiles = res.profiles;
      }
      if (refs.advisorDrawer?.isOpen()) {
        loadTutorThreads();
      }
    } catch {
      // Fall back to read-scoped profile_id queries if activation fails
    }
  }

  syncProfileChrome();
  switchTab("review", { updateHash: true });
  const jobs = [loadReviewQueue({ profileId: pid })];
  if (state.deckView === "cards") {
    jobs.push(loadAllCards({ profileId: pid }));
  }
  await Promise.all(jobs);
}

function applyHashState({ resetDefaults = false } = {}) {
  const params = new URLSearchParams(window.location.hash.replace(/^#/, ""));
  const rawTab = params.get("tab");
  const hashProfile = params.get("profile") || "";
  const hashView = params.get("view") || "";

  let profileChanged = false;
  if (hashProfile && state.profiles.some((p) => p.id === hashProfile)) {
    if (state.viewedProfileId !== hashProfile) {
      state.viewedProfileId = hashProfile;
      state.reviewDeckFilter = "";
      profileChanged = true;
    }
  } else if (resetDefaults && state.profile?.id && state.viewedProfileId !== state.profile.id) {
    state.viewedProfileId = state.profile.id;
    state.reviewDeckFilter = "";
    profileChanged = true;
  }

  if (rawTab === "decks" || hashView === "cards") {
    state.deckView = "cards";
  } else if (hashView === "study" || resetDefaults) {
    state.deckView = "study";
  }

  const tab = rawTab || (resetDefaults ? "review" : state.activeTab);
  switchTab(tab, { updateHash: false });
  if (profileChanged && state.activeTab === "review") {
    loadReviewQueue({ profileId: state.viewedProfileId });
    if (state.deckView === "cards") loadAllCards({ profileId: state.viewedProfileId });
  }
}

function registerActions() {
  Object.assign(actions, {
    showAuthGate,
    bootAuthenticated,
    syncProfileChrome,
    toggleAccentMode,
    syncUrlHash,
    switchTab,
    openProfileDeck,
    applyHashState,
    loadReviewQueue,
    clearLastReviewUndo,
    renderDeckContextHeader,
    renderReviewTab,
    setDeckView,
    loadVideos,
    jumpToSourceClip,
    stopVideoLoop,
    loadSpeakData,
    loadAllCards,
    openPrintSheetDialog,
    loadProfiles,
    renderProfilesTab,
    loadTutorThreads,
    openAdvisorWithPrompt,
    openCardDialog,
    openDialogById,
    closeDialogById,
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
  wireProfileEvents();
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

    if (
      state.activeTab === "review" &&
      state.deckView === "study" &&
      e.key === " " &&
      !state.cardRevealed &&
      $("reveal-card-btn")
    ) {
      e.preventDefault();
      revealCurrentCardAnswer();
      return;
    }
    if (state.activeTab === "review" && state.deckView === "study") {
      const low = e.key.toLowerCase();
      if (low === "r" && state.reviewQueue?.cards?.[state.reviewIndex]) {
        e.preventDefault();
        playCurrentReviewCardAudio("normal");
        return;
      }
      if (low === "s" && state.reviewQueue?.cards?.[state.reviewIndex]) {
        e.preventDefault();
        playCurrentReviewCardAudio("slow");
        return;
      }
      if (low === "z" && state.lastReviewUndo) {
        e.preventDefault();
        void undoLastReviewGrade();
        return;
      }
    }
    if (
      state.activeTab === "review" &&
      state.deckView === "study" &&
      state.cardRevealed &&
      ["1", "2", "3", "4"].includes(e.key)
    ) {
      const card = state.reviewQueue?.cards?.[state.reviewIndex];
      if (card) {
        e.preventDefault();
        submitReviewGrade(card, Number(e.key));
        return;
      }
    }
    const tabMap = { 1: "review", 2: "watch", 3: "speak", 4: "profile" };
    if (tabMap[e.key]) {
      e.preventDefault();
      switchTab(tabMap[e.key]);
    }
  });

  // Route Settings -> Data & AI -> Print directly into our Print Study Sheet dialog
  $("settings-modal")?.addEventListener(
    "click",
    (e) => {
      const target = e.target instanceof Element ? e.target : null;
      const printBtn = target?.closest("[data-tb-settings-print]");
      if (!printBtn) return;
      e.preventDefault();
      e.stopPropagation();
      $("settings-modal")?.close?.();
      void openPrintSheetDialog();
    },
    true,
  );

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
      { keys: ["Space"], description: "Reveal flashcard answer" },
      { keys: ["R"], description: "Listen to current card" },
      { keys: ["S"], description: "Listen slowly (0.75×)" },
      { keys: ["Z"], description: "Undo last flashcard grade" },
      { keys: ["1", "4"], description: "Switch tabs (or rate flipped card)" },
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
        if (state.activeTab === "review" && state.deckView === "study" && !state.recorder) {
          renderReviewTab();
        }
      }
    },
    onDeepLink: (detail) => {
      if (detail?.hash) {
        const params = new URLSearchParams(detail.hash.replace(/^#/, ""));
        const view = params.get("view") === "cards" ? "cards" : "study";
        const tab = params.get("tab") || detail.tab || "review";
        if (tab === "review") setDeckView(view, { updateHash: false });
        switchTab(tab);
      } else if (detail?.tab) {
        switchTab(detail.tab);
      }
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
