/* Learn — Tab Navigation, URL Hash Persistence, Badges & Floating Scroll Controls */

import { swapPanel } from "toolbox-ui";
import { els, preferredScrollBehavior } from "./dom.js";
import { appHooks, state } from "./state.js";

let _applyingHistory = false;
const SCROLL_JUMP_MIN_OVERFLOW_PX = 120;
let _scrollJumpRaf = 0;

// ── Floating Scroll Top / Bottom Carets & Quiz Collapse ─────────────────────

export function isLessonQuizOpen() {
  if (state.activeTab !== "explore" || els.lessonReader.hidden || els.lessonQuizPanel.hidden) {
    return false;
  }
  const details = els.lessonQuizPanel.querySelector(".quiz-results-details");
  if (details) {
    return details.open;
  }
  return els.lessonQuizPanel.childElementCount > 0;
}

export function closeOpenQuizIfAny() {
  if (!isLessonQuizOpen()) return false;
  const details = els.lessonQuizPanel.querySelector(".quiz-results-details");
  if (details) {
    details.open = false;
  } else {
    els.lessonQuizPanel.hidden = true;
  }
  return true;
}

export function syncScrollJumpControls() {
  const dock = els.scrollJumpControls;
  const scroller = els.workspaceMain;
  if (!dock || !scroller) return;

  const maxScroll = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
  const hasOverflow = maxScroll >= SCROLL_JUMP_MIN_OVERFLOW_PX;
  const quizOpen = isLessonQuizOpen();
  const shouldShow = !els.appShell.hidden && (hasOverflow || quizOpen);

  const wasVisible = dock.dataset.visible === "true";
  dock.dataset.visible = shouldShow ? "true" : "false";
  dock.dataset.hasOverflow = hasOverflow ? "true" : "false";
  dock.dataset.quizOpen = quizOpen ? "true" : "false";

  const canScrollUp = scroller.scrollTop > 4;
  const canScrollDown = maxScroll - scroller.scrollTop > 4;
  const upActive = shouldShow && canScrollUp;
  const downActive = shouldShow && (canScrollDown || quizOpen);

  els.scrollTopBtn.setAttribute("aria-disabled", String(!upActive));
  els.scrollBottomBtn.setAttribute("aria-disabled", String(!downActive));

  const downLabel = quizOpen ? "Close quiz and scroll to bottom" : "Scroll to bottom";
  els.scrollBottomBtn.setAttribute("aria-label", downLabel);
  els.scrollBottomBtn.title = downLabel;

  if (wasVisible && !shouldShow && dock.contains(document.activeElement)) {
    scroller.focus({ preventScroll: true });
  }
}

export function scheduleScrollJumpSync() {
  if (_scrollJumpRaf) return;
  _scrollJumpRaf = requestAnimationFrame(() => {
    _scrollJumpRaf = 0;
    syncScrollJumpControls();
  });
}

export function wireScrollJumpControls() {
  if (!els.scrollJumpControls || !els.scrollTopBtn || !els.scrollBottomBtn) return;
  els.scrollTopBtn.addEventListener("click", () => {
    if (els.scrollTopBtn.getAttribute("aria-disabled") === "true") return;
    els.workspaceMain.scrollTo({ top: 0, behavior: preferredScrollBehavior() });
    scheduleScrollJumpSync();
  });
  els.scrollBottomBtn.addEventListener("click", () => {
    if (els.scrollBottomBtn.getAttribute("aria-disabled") === "true") return;
    if (closeOpenQuizIfAny()) {
      syncScrollJumpControls();
    }
    els.workspaceMain.scrollTo({
      top: els.workspaceMain.scrollHeight,
      behavior: preferredScrollBehavior(),
    });
    scheduleScrollJumpSync();
  });
  els.scrollJumpControls.addEventListener("focusout", (ev) => {
    if (!ev.relatedTarget && els.scrollJumpControls.dataset.visible !== "true") {
      els.workspaceMain.focus({ preventScroll: true });
    }
  });
  els.workspaceMain.addEventListener("scroll", scheduleScrollJumpSync, { passive: true });
  els.workspaceMain.addEventListener("scrollend", scheduleScrollJumpSync, { passive: true });
  window.addEventListener("resize", scheduleScrollJumpSync, { passive: true });
  if (typeof ResizeObserver !== "undefined") {
    const ro = new ResizeObserver(scheduleScrollJumpSync);
    [els.workspaceMain, els.panelExplore, els.panelAtlas].forEach((node) => {
      if (node) ro.observe(node);
    });
  }
}

// ── Context Lesson, Topbar Share & Due Badges ───────────────────────────────

export function getContextLesson() {
  if (state.activeArtifactLesson && els.artifactDialog?.open) {
    return state.activeArtifactLesson;
  }
  if (state.activeTab === "explore" && state.activeLesson) {
    return state.activeLesson;
  }
  return null;
}

export function syncTopbarShareVisibility() {
  els.topbarShareBtn.hidden = !(state.activeTab === "explore" && Boolean(state.activeLesson));
}

export function updateDueBadges() {
  appHooks.renderHomeQuickBanners();
}

// ── Tabs & URL Hash State Persistence ───────────────────────────────────────

export function updateHash({ push = false } = {}) {
  const params = new URLSearchParams();
  if (state.activeTab !== "explore") params.set("tab", state.activeTab);
  if (state.activeTab === "explore" && state.activeLesson?.id) {
    params.set("lesson", state.activeLesson.id);
  }
  if (state.activeTab === "atlas") {
    if (state.atlasView !== "trails") {
      params.set("atlas", state.atlasView);
    } else {
      if (state.atlasLayout !== "trails") params.set("layout", state.atlasLayout);
      if (state.atlasDomainFilter) params.set("domain", state.atlasDomainFilter);
      if (state.atlasStatusFilter) params.set("status", state.atlasStatusFilter);
      const q = (els.atlasSearchInput?.value || "").trim();
      if (q) params.set("q", q);
    }
  }
  const next = params.toString() ? `#${params.toString()}` : "";
  if (window.location.hash !== next) {
    const url = `${window.location.pathname}${next}`;
    if (push) {
      history.pushState({ hash: next }, "", url);
    } else {
      history.replaceState({ hash: next }, "", url);
    }
  }
}

export function syncNavTabHighlight() {
  const highlightedTab =
    state.activeTab === "explore" && state.lessonReturnTab === "atlas"
      ? "atlas"
      : state.activeTab;

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".tab-btn, .bottom-nav-btn")).forEach((btn) => {
    const active = btn.dataset.tab === highlightedTab;
    btn.classList.toggle("active", active);
    if (btn.getAttribute("role") === "tab") {
      btn.setAttribute("aria-selected", String(active));
    }
    if (active) {
      btn.setAttribute("aria-current", "page");
    } else {
      btn.removeAttribute("aria-current");
    }
  });
}

export async function switchTab(tab, { skipHash = false, pushHistory = true, resetExplore = false } = {}) {
  const safeTab = tab === "atlas" ? "atlas" : "explore";
  const changed = state.activeTab !== safeTab;
  const resetFromLesson =
    safeTab === "explore" &&
    resetExplore &&
    Boolean(state.activeLesson || !els.lessonReader?.hidden || !els.lessonLoading?.hidden);

  if (safeTab === "atlas") {
    state.lessonReturnTab = "";
  }
  state.activeTab = safeTab;
  if (resetFromLesson) {
    appHooks.showExploreHome({ skipHash: true, pushHistory: false });
  }
  swapPanel(
    els.workspaceMain,
    () => {
      els.panelExplore.hidden = safeTab !== "explore";
      els.panelAtlas.hidden = safeTab !== "atlas";
    },
    { revealSelector: ".tab-panel" },
  );

  syncNavTabHighlight();

  if (!skipHash) updateHash({ push: pushHistory && (changed || resetFromLesson) });
  syncTopbarShareVisibility();
  appHooks.syncAdvisorContext();
  els.workspaceMain.scrollTo({ top: 0, behavior: "instant" });

  if (safeTab === "atlas") {
    await appHooks.loadAtlasData();
  } else if (safeTab === "explore" && !state.activeLesson) {
    appHooks.renderHomeQuickBanners();
    appHooks.loadSharedInbox();
  }
  scheduleScrollJumpSync();
}

export async function applyHashState({ resetDefaults = false } = {}) {
  if (_applyingHistory) return;
  _applyingHistory = true;
  try {
    const raw = window.location.hash.replace(/^#/, "");
    const params = new URLSearchParams(raw);
    const shareId = params.get("share");
    if (shareId) {
      await appHooks.openSharedTopic(shareId);
      return;
    }
    const tab = params.get("tab") || (resetDefaults ? "explore" : state.activeTab);
    const lessonId = params.get("lesson");
    const sectionId = params.get("section") || "";
    const atlasTopicId = params.get("topic");
    const atlasView = params.get("atlas") || (resetDefaults ? "trails" : state.atlasView);
    const atlasLayout = params.get("layout") || (resetDefaults ? "trails" : state.atlasLayout);
    const atlasDomain = params.has("domain")
      ? params.get("domain") || ""
      : resetDefaults
        ? ""
        : state.atlasDomainFilter;
    const atlasStatus = params.has("status")
      ? params.get("status") || ""
      : resetDefaults
        ? ""
        : state.atlasStatusFilter;
    const atlasQuery = params.has("q")
      ? params.get("q") || ""
      : resetDefaults
        ? ""
        : els.atlasSearchInput?.value || "";

    if (["trails", "shelf"].includes(atlasView)) {
      state.atlasView = atlasView;
    } else if (resetDefaults) {
      state.atlasView = "trails";
    }
    state.atlasLayout = atlasLayout === "recent" ? "recent" : "trails";
    state.atlasDomainFilter = atlasDomain;
    state.atlasStatusFilter = ["reading", "shared", "deep"].includes(atlasStatus) ? atlasStatus : "";
    if (els.atlasSearchInput && els.atlasSearchInput.value !== atlasQuery) {
      els.atlasSearchInput.value = atlasQuery;
    }

    const resolvedTab = tab === "atlas" ? "atlas" : "explore";

    if (atlasTopicId) {
      await appHooks.openLesson(atlasTopicId, { skipHash: true, fromTab: "atlas", sectionId });
      return;
    }

    await switchTab(resolvedTab, { skipHash: true });
    if (lessonId && (!state.activeLesson || state.activeLesson.id !== lessonId)) {
      await appHooks.openLesson(lessonId, { skipHash: true, sectionId });
    } else if (lessonId && sectionId && state.activeLesson?.id === lessonId) {
      await appHooks.openLesson(lessonId, { skipHash: true, sectionId });
    } else if (!lessonId && resetDefaults && state.activeTab === "explore") {
      appHooks.showExploreHome({ skipHash: true });
    }
  } finally {
    _applyingHistory = false;
  }
}
