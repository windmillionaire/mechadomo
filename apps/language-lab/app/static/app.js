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
  wireAuthEvents,
} from "./js/auth.js";
import { $, detectClientTimezone, localPlainDateIso, syncTimezoneCookie } from "./js/dom.js";
import {
  closeDialogById,
  initAutofillDialogs,
  openDialogById,
  openDrillDialog,
  openPlacementDialog,
  openProfileDialog,
  wireModalEvents,
} from "./js/modals/dialogs.js";
import { actions, getActiveProfile, refs, state } from "./js/state.js";
import {
  loadProfiles,
  renderProfilesTab,
  renderWorkspaceProfileBar,
  resetTransientProfileViews,
  wireProfileEvents,
} from "./js/views/profile.js";
import { loadSpeakData, openSpeakWithDeepLink, wireSpeakEvents } from "./js/views/speak.js";
import {
  jumpToSourceClip,
  loadVideos,
  stopVideoLoop,
  syncWatchCurateVisibility,
  wireWatchEvents,
} from "./js/views/watch.js";

// ── Tabs, Unified Active-Profile Switching & URL Hash Sync ───────────────────

function syncUrlHash() {
  const params = new URLSearchParams();
  const tab = state.activeTab;
  const activeProf = getActiveProfile();
  const includeProfile = Boolean(activeProf?.id && state.profiles.length > 1);
  if (tab === "speak") {
    if (includeProfile) {
      params.set("tab", "speak");
      params.set("profile", activeProf.id);
    }
  } else {
    params.set("tab", tab);
    if (includeProfile && tab !== "profile") {
      params.set("profile", activeProf.id);
    }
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
  const valid = new Set(["speak", "watch", "profile"]);
  const next = valid.has(tabKey) ? tabKey : "speak";
  if (prevTab === "watch" && next !== "watch") {
    stopVideoLoop();
  }
  state.activeTab = next;

  const panelsRoot = $("panel-speak")?.parentElement || document.body;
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
  renderWorkspaceProfileBar();
  const main = document.querySelector(".workspace-main");
  if (main) main.scrollTop = 0;
  if (updateHash) {
    syncUrlHash();
  }
  if (next === "speak") loadSpeakData();
  if (next === "watch") loadVideos();
  if (next === "profile") loadProfiles();
}

async function switchActiveProfile(
  profileId,
  { tab = "", updateHash = true } = {},
) {
  const pid = String(profileId || "").trim();
  if (!pid) return null;
  const changed = pid !== state.profile?.id;
  if (changed) {
    flushPendingUndoCommits({ keepalive: true });
    resetTransientProfileViews();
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
  }

  const targetTab = tab || state.activeTab;
  syncProfileChrome();
  if (targetTab !== state.activeTab) {
    switchTab(targetTab, { updateHash });
  } else if (updateHash) {
    syncUrlHash();
  }

  const activePid = state.profile?.id || pid;
  const jobs = [];
  if (state.activeTab === "speak") {
    jobs.push(loadSpeakData({ profileId: activePid }));
  } else if (state.activeTab === "watch") {
    jobs.push(loadVideos({ profileId: activePid }));
  } else if (state.activeTab === "profile") {
    renderProfilesTab();
  }
  await Promise.all(jobs);
  return state.profile;
}

async function applyHashState({ resetDefaults = false } = {}) {
  const params = new URLSearchParams(window.location.hash.replace(/^#/, ""));
  const rawTab = params.get("tab") || "";
  const hashProfile = params.get("profile") || "";
  const hashVideo = params.get("video") || "";
  const hashStart = Number(params.get("start") || 0);
  const hashEnd = Number(params.get("end") || 0);
  const hashPhrase = params.get("phrase") || "";
  const hashDialect = params.get("dialect") || "";

  const targetTab = rawTab || (resetDefaults ? "speak" : state.activeTab);
  if (hashProfile && hashProfile !== state.profile?.id && state.profiles.some((p) => p.id === hashProfile)) {
    try {
      await switchActiveProfile(hashProfile, {
        tab: targetTab,
        updateHash: false,
      });
    } catch {
      switchTab(targetTab, { updateHash: false });
    }
  } else {
    switchTab(targetTab, { updateHash: false });
  }

  if (targetTab === "watch" && hashVideo) {
    await jumpToSourceClip({
      id: `deep:${hashVideo}:${hashStart}`,
      profile_id: hashProfile || state.profile?.id || "",
      video_id: hashVideo,
      clip_start_sec: hashStart,
      clip_end_sec: hashEnd,
    });
  } else if (targetTab === "speak" && hashPhrase) {
    openSpeakWithDeepLink({ phrase: hashPhrase, dialect: hashDialect });
  }
}

function registerActions() {
  Object.assign(actions, {
    showAuthGate,
    bootAuthenticated,
    syncProfileChrome,
    syncUrlHash,
    switchTab,
    switchActiveProfile,
    applyHashState,
    renderWorkspaceProfileBar,
    loadVideos,
    jumpToSourceClip,
    stopVideoLoop,
    syncWatchCurateVisibility,
    loadSpeakData,
    openSpeakWithDeepLink,
    loadProfiles,
    renderProfilesTab,
    loadTutorThreads,
    openAdvisorWithPrompt,
    openDialogById,
    closeDialogById,
    openDrillDialog,
    openProfileDialog,
    openPlacementDialog,
  });
}

function wireEvents() {
  wireAuthEvents();
  wireWatchEvents();
  wireSpeakEvents();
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

  // Tab keyboard shortcuts (? and Cmd/Ctrl+./a/Esc are handled by toolbox-ui)
  document.addEventListener("keydown", (e) => {
    if ($("app-shell")?.hidden) return;
    if (document.querySelector("dialog:modal")) return;
    const targetEl = e.target instanceof HTMLElement ? e.target : null;
    const tag = (targetEl?.tagName || "").toLowerCase();
    const isTyping =
      tag === "input" || tag === "textarea" || tag === "select" || Boolean(targetEl?.isContentEditable);
    if (isTyping || e.metaKey || e.ctrlKey || e.altKey) return;

    const tabMap = { 1: "speak", 2: "watch", 3: "profile" };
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
      { keys: ["1", "3"], description: "Switch tabs (Speak, Watch, Profile)" },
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
      }
    },
    onAppSaved: (resp) => {
      const rawMode = resp?.values?.accent_mode ?? resp?.app_settings?.values?.accent_mode;
      if (rawMode && state.user) {
        state.user.accent_mode = rawMode === "fast" ? "fast" : "deep";
        syncProfileChrome();
      }
    },
    onDeepLink: (detail) => {
      if (detail?.tab) {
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
