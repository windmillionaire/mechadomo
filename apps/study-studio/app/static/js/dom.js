import {
  initAdvisorDrawer,
  initPaneResizer,
  rafThrottle,
  swapPanel,
} from "toolbox-ui";
import { isTypingTarget, state, truncateAtWord } from "./state.js";

/** @param {string} id @returns {any} */
const $ = (id) => document.getElementById(id);

export const els = {
  authView: $("auth-view"),
  authError: $("auth-error"),
  googleSlot: $("google-signin-slot"),
  appShell: $("app-shell"),
  workspaceLayout: $("workspace-layout"),
  advisorPane: $("advisor-pane"),
  toggleAdvisorBtn: $("toggle-advisor-btn"),
  advisorCloseBtn: $("advisor-close-btn"),
  paneResizer: $("pane-resizer"),
  drawerScrim: $("drawer-scrim"),
  workspaceMain: $("workspace-main"),
  topbarNewTopicBtn: $("topbar-new-topic-btn"),
  suiteMenu: $("suite-menu"),
  shortcutsDialog: $("shortcuts-dialog"),
  topicsHubView: $("topics-hub-view"),
  hubToolbar: $("hub-toolbar"),
  newTopicBtn: $("new-topic-btn"),
  emptyState: $("empty-state"),
  emptyNewTopicBtn: $("empty-new-topic-btn"),
  topicSearchInput: $("topic-search-input"),
  topicLevelFilters: $("topic-level-filters"),
  topicList: $("topic-list"),
  searchResultsPanel: $("search-results-panel"),
  hubQuotaMeter: $("hub-quota-meter"),
  topicWorkspaceView: $("topic-workspace-view"),
  backToTopicsBtn: $("back-to-topics-btn"),
  activeTopicTitle: $("active-topic-title"),
  openStudySheetBtn: $("open-study-sheet-btn"),
  pinnedTurnsCount: $("pinned-turns-count"),
  topicActionsBtn: $("topic-actions-btn"),
  workspaceTabOverview: $("workspace-tab-overview"),
  workspaceTabTools: $("workspace-tab-tools"),
  workspaceToolsCount: $("workspace-tools-count"),
  mobileBottomNav: $("mobile-bottom-nav"),
  mobileToolsCount: $("mobile-tools-count"),
  topicOverviewPanel: $("topic-overview-panel"),
  topicToolsPanel: $("topic-tools-panel"),
  topicOverviewDesc: $("topic-overview-desc"),
  topicNotesDisclosure: $("topic-notes-disclosure"),
  topicNotesBadge: $("topic-notes-badge"),
  topicNotesForm: $("topic-notes-form"),
  topicNotesInput: $("topic-notes-input"),
  topicNotesStatus: $("topic-notes-status"),
  topicNotesClearBtn: $("topic-notes-clear-btn"),
  topicNotesSaveBtn: $("topic-notes-save-btn"),
  overviewReviewSection: $("overview-review-section"),
  overviewReviewList: $("overview-review-list"),
  overviewTestsSection: $("overview-tests-section"),
  overviewTestMastery: $("overview-test-mastery"),
  overviewTestList: $("overview-test-list"),
  newTestBtn: $("new-test-btn"),
  overviewArtifactsSection: $("overview-artifacts-section"),
  newArtifactBtn: $("new-artifact-btn"),
  newArtifactPopover: $("new-artifact-popover"),
  overviewArtifactList: $("overview-artifact-list"),
  overviewFilesSection: $("overview-files-section"),
  overviewUploadBtn: $("overview-upload-btn"),
  uploadList: $("upload-list"),
  quotaMeter: $("quota-meter"),
  quotaMeterLabel: $("quota-meter-label"),
  quotaMeterValue: $("quota-meter-value"),
  quotaBarTrack: $("quota-bar-track"),
  quotaBarFill: $("quota-bar-fill"),
  topicBar: $("topic-bar"),
  levelSelect: $("level-select"),
  tutorModeSwitch: $("tutor-mode-switch"),
  tutorModeExplainBtn: $("tutor-mode-explain"),
  tutorModeCoachBtn: $("tutor-mode-coach"),
  chatScroll: $("chat-scroll"),
  starterCards: $("starter-cards"),
  turnList: $("turn-list"),
  bgRunningBanner: $("bg-running-banner"),
  bgRunningText: $("bg-running-text"),
  bgRunningElapsed: $("bg-running-elapsed"),
  composer: $("composer"),
  hintLadder: $("hint-ladder"),
  pendingAttachments: $("pending-attachments"),
  attachmentQuickActions: $("attachment-quick-actions"),
  promptInput: $("prompt-input"),
  cameraBtn: $("camera-btn"),
  attachBtn: $("attach-btn"),
  cameraInput: $("camera-input"),
  fileInput: $("file-input"),
  uploadStatus: $("upload-status"),
  sendBtn: $("send-btn"),
  stopBtn: $("stop-btn"),
  artifactTabsShell: $("artifact-tabs-shell"),
  artifactTabs: $("artifact-tabs"),
  artifactTabsPrev: $("artifact-tabs-prev"),
  artifactTabsNext: $("artifact-tabs-next"),
  artifactTabsMenuBtn: $("artifact-tabs-menu-btn"),
  artifactSwitcherBtn: $("artifact-switcher-btn"),
  artifactSwitcherLabel: $("artifact-switcher-label"),
  artifactMoreBtn: $("artifact-more-btn"),
  artifactPickerDialog: $("artifact-picker-dialog"),
  artifactPickerTitle: $("artifact-picker-title"),
  artifactPickerClose: $("artifact-picker-close"),
  artifactPickerBody: $("artifact-picker-body"),
  artifactAttachBtn: $("artifact-attach-btn"),
  artifactDownloadBtn: $("artifact-download-btn"),
  artifactPrintBtn: $("artifact-print-btn"),
  practicePrintPopover: $("practice-print-popover"),
  printGradedReportBtn: $("print-graded-report-btn"),
  artifactReloadBtn: $("artifact-reload-btn"),
  artifactEmpty: $("artifact-empty"),
  artifactCreateChips: $("artifact-create-chips"),
  artifactFrame: $("artifact-frame"),
  errorLogView: $("error-log-view"),
  studySheetView: $("study-sheet-view"),
  selectionAskPopover: $("selection-ask-popover"),
  topicDialog: $("topic-dialog"),
  topicForm: $("topic-form"),
  topicDialogTitle: $("topic-dialog-title"),
  topicDialogClose: $("topic-dialog-close"),
  topicCancelBtn: $("topic-cancel-btn"),
  topicTitleInput: $("topic-title-input"),
  topicLevelSelect: $("topic-level-select"),
  topicDescInput: $("topic-desc-input"),
  practiceTestDialog: $("practice-test-dialog"),
  practiceTestDialogTopic: $("practice-test-dialog-topic"),
  testCountSelect: $("test-count-select"),
  testDifficultySelect: $("test-difficulty-select"),
  testMixSelect: $("test-mix-select"),
  testFocusInput: $("test-focus-input"),
};

const TUTOR_OPEN_KEY = "study.tutorOpen";
const TUTOR_WIDTH_KEY = "study.tutorWidthPx";
const MOBILE_BP = 960;

/** @type {{ isOpen: () => boolean, setOpen: (open: boolean, opts?: { persist?: boolean, restoreFocus?: boolean }) => void, toggle: () => void, destroy: () => void } | null} */
let _tutorDrawer = null;

export function isMobileViewport() {
  return window.innerWidth <= MOBILE_BP;
}

export function setCountBadge(el, count) {
  if (!el) return;
  const n = Math.max(0, Number(count) || 0);
  const inner = el.querySelector("span");
  if (inner) inner.textContent = String(n);
  else el.textContent = String(n);
  el.hidden = n === 0;
}

export function setBtnLabel(btn, text) {
  if (!btn) return;
  const span = btn.querySelector("span");
  if (span) span.textContent = text;
  else btn.textContent = text;
}

/**
 * @param {string} relPath
 * @param {string | number} [cacheBust=""]
 * @param {{ embed?: boolean }} [opts]
 * @returns {string}
 */
export function previewUrl(relPath, cacheBust = "", { embed = false } = {}) {
  if (!state.artifactToken || !relPath) return "";
  const base = `${state.artifactOrigin}/p/${encodeURIComponent(state.artifactToken)}/${relPath}`;
  const params = new URLSearchParams();
  if (embed) params.set("embed", "1");
  if (cacheBust) params.set("v", String(cacheBust));
  const qs = params.toString();
  return qs ? `${base}?${qs}` : base;
}

export function isTutorOpen() {
  return Boolean(_tutorDrawer?.isOpen?.());
}

export function setTutorOpen(open, { persist = false, restoreFocus = false } = {}) {
  if (!_tutorDrawer) return;
  if (open && !state.activeTopicId) return;
  _tutorDrawer.setOpen(Boolean(open), { persist, restoreFocus });
}

export function openTutorChat({ persist = false } = {}) {
  if (!state.activeTopicId) return;
  setTutorOpen(true, { persist });
}

export function closeTutorChat({ persist = false, restoreFocus = false } = {}) {
  setTutorOpen(false, { persist, restoreFocus });
}

export function syncTutorForTopicEntry() {
  if (els.toggleAdvisorBtn) {
    els.toggleAdvisorBtn.hidden = !state.activeTopicId;
  }
  if (!state.activeTopicId) {
    closeTutorChat({ persist: false });
    return;
  }
  if (isMobileViewport()) {
    // Mobile always lands cleanly on Overview with Tutor Chat collapsed
    closeTutorChat({ persist: false });
    return;
  }
  let shouldOpen = true;
  try {
    const saved = localStorage.getItem(TUTOR_OPEN_KEY);
    if (saved === "0" || saved === "false") shouldOpen = false;
  } catch { /* ignore */ }
  setTutorOpen(shouldOpen, { persist: false });
}

/**
 * Switch active Topic Workspace tab between `"overview"` and `"tools"`.
 * @param {"overview" | "tools"} tab
 * @param {{ animate?: boolean }} [opts]
 */
export function setWorkspaceTab(tab, { animate = true } = {}) {
  const next = tab === "tools" ? "tools" : "overview";
  const changed = state.activeWorkspaceTab !== next;
  state.activeWorkspaceTab = next;

  const apply = () => {
    if (els.topicOverviewPanel) els.topicOverviewPanel.hidden = next !== "overview";
    if (els.topicToolsPanel) els.topicToolsPanel.hidden = next !== "tools";

    for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
      document.querySelectorAll("[data-workspace-tab]")
    )) {
      const active = btn.dataset.workspaceTab === next;
      btn.classList.toggle("active", active);
      if (btn.getAttribute("role") === "tab") {
        btn.setAttribute("aria-selected", String(active));
      } else if (active) {
        btn.setAttribute("aria-current", "page");
      } else {
        btn.removeAttribute("aria-current");
      }
    }
  };

  if (changed && animate && els.topicWorkspaceView && !els.topicWorkspaceView.hidden) {
    const targetPanel = next === "tools" ? els.topicToolsPanel : els.topicOverviewPanel;
    targetPanel?.removeAttribute("data-tb-reveal");
    swapPanel(els.topicWorkspaceView, apply, { revealSelector: ".tb-panel-swap" });
    if (targetPanel && !targetPanel.hasAttribute("data-tb-reveal")) {
      const cleanup = () => targetPanel.removeAttribute("data-tb-reveal");
      targetPanel.addEventListener("animationend", cleanup, { once: true });
      targetPanel.addEventListener("animationcancel", cleanup, { once: true });
      targetPanel.setAttribute("data-tb-reveal", "");
    }
  } else {
    apply();
  }

  if (next === "tools") {
    window.dispatchEvent(new CustomEvent("study:artifact-pane-change", { detail: { collapsed: false } }));
  }
}

/**
 * Compatibility bridge for cross-module calls (`"chat"`, `"artifact"`, `"files"` / `"overview"`).
 * @param {string} panel
 */
export function setMobileView(panel) {
  if (panel === "chat") {
    openTutorChat({ persist: false });
    return;
  }
  if (panel === "artifact" || panel === "tools") {
    if (isMobileViewport()) closeTutorChat({ persist: false });
    setWorkspaceTab("tools");
    return;
  }
  if (panel === "files" || panel === "overview") {
    if (isMobileViewport()) closeTutorChat({ persist: false });
    setWorkspaceTab("overview");
  }
}

/** Compatibility no-op for legacy callers that collapsed the old left sidebar drawer. */
export function setDrawerOpen(open) {
  if (!open && isMobileViewport()) {
    closeTutorChat({ persist: false });
  }
}

/** Compatibility helper (used by practice_tests.js / tests/app_workflows.mjs). */
export function setArtifactExpanded(expanded) {
  if (!els.appShell) return;
  els.appShell.classList.toggle("artifact-expanded", Boolean(expanded));
}

/** Compatibility helper for Study Tools pane state events. */
export function setArtifactPaneCollapsed(collapsed) {
  if (!collapsed) {
    setWorkspaceTab("tools", { animate: false });
  }
  window.dispatchEvent(new CustomEvent("study:artifact-pane-change", { detail: { collapsed: Boolean(collapsed) } }));
}

export function getActiveTutorMode() {
  const raw = state.activeTopic?.tutor_mode || state.defaultTutorMode || "explain";
  return String(raw).trim().toLowerCase() === "coach" ? "coach" : "explain";
}

export function syncTutorModeControls() {
  const isCoach = getActiveTutorMode() === "coach";
  els.tutorModeExplainBtn?.setAttribute("aria-pressed", String(!isCoach));
  els.tutorModeCoachBtn?.setAttribute("aria-pressed", String(isCoach));
  updateComposerPlaceholder();
}

export function updateComposerPlaceholder() {
  const isCoach = getActiveTutorMode() === "coach";
  if (els.hintLadder) {
    els.hintLadder.hidden = !(isCoach && Boolean(state.activeTopicId) && state.turns.length > 0);
  }
  if (!state.activeTopic) {
    els.promptInput.placeholder = "Ask a question, or attach a photo or PDF…";
    return;
  }
  if (isCoach && state.turns.length > 0) {
    els.promptInput.placeholder = "Try a step, or pick a Hint Ladder rung…";
    return;
  }
  const { text: shortTitle, truncated } = truncateAtWord(state.activeTopic.title || "this topic", 34);
  els.promptInput.placeholder = state.turns.length > 0
    ? (truncated ? `Reply in "${shortTitle}"` : `Reply in "${shortTitle}"…`)
    : `Ask about "${shortTitle}"…`;
}

export function syncComposerBusyControls() {
  const busy = Boolean(state.streaming || state.bgRunning || state.creatingTopic);
  els.sendBtn.disabled = busy;
  for (const chip of /** @type {NodeListOf<HTMLButtonElement>} */ (document.querySelectorAll("[data-attach-action]"))) {
    chip.disabled = busy;
  }
  for (const rung of /** @type {NodeListOf<HTMLButtonElement>} */ (document.querySelectorAll("[data-hint-rung]"))) {
    rung.disabled = busy;
  }
}

export function syncRetryButtonsState() {
  const busy = state.streaming || state.bgRunning;
  for (const btn of /** @type {NodeListOf<HTMLButtonElement>} */ (els.turnList.querySelectorAll(".chat-retry-btn"))) {
    btn.disabled = busy;
    if (busy) {
      btn.setAttribute("aria-disabled", "true");
    } else {
      btn.removeAttribute("aria-disabled");
    }
  }
}

export function renderLevelOptions(levels, defaultLevel) {
  const list = Array.isArray(levels) && levels.length
    ? levels
    : [
      { id: "elementary", label: "Elementary" },
      { id: "middle", label: "Jr High / Middle School" },
      { id: "high_school", label: "High School" },
      { id: "college", label: "College" },
      { id: "graduate", label: "Grad / Research" },
    ];
  for (const sel of [els.levelSelect, els.topicLevelSelect]) {
    if (!sel) continue;
    sel.replaceChildren();
    for (const lvl of list) {
      const opt = document.createElement("option");
      opt.value = lvl.id;
      opt.textContent = lvl.label;
      sel.append(opt);
    }
    if (defaultLevel && list.some((l) => l.id === defaultLevel)) {
      sel.value = defaultLevel;
    }
  }
}

export function closePopover(pop) {
  if (!pop) return;
  try {
    if (typeof pop.hidePopover === "function" && pop.matches(":popover-open")) {
      pop.hidePopover();
    }
  } catch { /* ignore */ }
  pop.classList.remove(":popover-open");
}

export function wireAnchoredPopover(
  btn,
  pop,
  cssPrefix,
  { alignEnd = false, maxWidth = 320, manualTrigger = false } = {},
) {
  if (!btn || !pop || pop.dataset.anchoredWired === "1") return;
  pop.dataset.anchoredWired = "1";

  const positionFallback = () => {
    const r = btn.getBoundingClientRect();
    const vv = window.visualViewport;
    const vw = vv ? vv.width : window.innerWidth;
    const vh = vv ? vv.height : window.innerHeight;
    const vLeft = vv ? vv.offsetLeft : 0;
    const vTop = vv ? vv.offsetTop : 0;
    const popW = Math.min(maxWidth, vw - 16);
    const rawLeft = alignEnd ? r.right - popW : r.left;
    const left = Math.max(vLeft + 8, Math.min(rawLeft, vLeft + vw - popW - 8));
    const estH = Math.min(pop.offsetHeight || 220, vh - 16);
    const belowTop = r.bottom + 6;
    const top = belowTop + estH <= vTop + vh - 8
      ? belowTop
      : Math.max(vTop + 8, r.top - estH - 6);
    pop.style.setProperty(`--${cssPrefix}-top`, `${Math.round(top)}px`);
    pop.style.setProperty(`--${cssPrefix}-left`, `${Math.round(left)}px`);
  };
  pop._positionFallback = positionFallback;
  const throttledPosition = rafThrottle(() => {
    if (pop.matches(":popover-open") || pop.classList.contains(":popover-open")) {
      positionFallback();
    }
  });

  if (Object.hasOwn(HTMLElement.prototype, "popover")) {
    if (!CSS.supports("position-area: block-end")) {
      pop.addEventListener("toggle", (e) => {
        if (e.newState === "open") positionFallback();
      });
      window.addEventListener("resize", throttledPosition, { passive: true });
      window.visualViewport?.addEventListener("resize", throttledPosition, { passive: true });
      window.visualViewport?.addEventListener("scroll", throttledPosition, { passive: true });
    }
    return;
  }

  const setOpen = (open) => {
    pop.classList.toggle(":popover-open", open);
    btn.setAttribute("aria-expanded", open ? "true" : "false");
    if (open) positionFallback();
  };
  if (!manualTrigger) {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      setOpen(!pop.classList.contains(":popover-open"));
    });
  }
  document.addEventListener("click", (e) => {
    if (pop.classList.contains(":popover-open") && !pop.contains(e.target) && e.target !== btn && !btn.contains(e.target)) {
      setOpen(false);
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && pop.classList.contains(":popover-open")) {
      setOpen(false);
      btn.focus();
    }
  });
}

export function toggleAnchoredPopover(btn, pop) {
  if (!pop) return;
  if (typeof pop.togglePopover === "function") {
    try {
      pop.togglePopover();
      if (pop.matches(":popover-open") && !CSS.supports("position-area: block-end")) {
        pop._positionFallback?.();
      }
      return;
    } catch { /* fall through */ }
  }
  const nextOpen = !pop.classList.contains(":popover-open");
  pop.classList.toggle(":popover-open", nextOpen);
  btn?.setAttribute("aria-expanded", nextOpen ? "true" : "false");
  if (nextOpen) pop._positionFallback?.();
}

export function wireStudyTutorShell() {
  const layout = els.workspaceLayout;
  const pane = els.advisorPane;
  const resizer = els.paneResizer;
  if (!layout || !pane) return;

  // Guard keyboard shortcuts (Cmd/Ctrl+. and 'a') so Tutor Chat never opens on Topics Hub
  document.addEventListener("keydown", (e) => {
    if (els.appShell?.hidden || state.activeTopicId) return;
    if (isTypingTarget(e.target)) return;
    if (
      ((e.metaKey || e.ctrlKey) && e.key === ".")
      || (e.key === "a" && !e.metaKey && !e.ctrlKey && !e.altKey)
    ) {
      e.stopImmediatePropagation();
    }
  });

  const emitLayoutChange = () => {
    window.dispatchEvent(new CustomEvent("study:artifact-pane-change"));
  };

  _tutorDrawer = initAdvisorDrawer({
    layout,
    pane,
    scrim: els.drawerScrim,
    toggleBtn: els.toggleAdvisorBtn,
    closeBtn: els.advisorCloseBtn,
    appShell: els.appShell,
    storageKeyOpen: TUTOR_OPEN_KEY,
    defaultOpen: false,
    breakpointPx: MOBILE_BP,
    onOpen: emitLayoutChange,
    onClose: emitLayoutChange,
  });

  // Always start collapsed until an active topic is entered
  _tutorDrawer.setOpen(false, { persist: false });

  if (resizer) {
    initPaneResizer({
      resizer,
      container: layout,
      cssVar: "--advisor-width",
      storageKey: TUTOR_WIDTH_KEY,
      minPx: 340,
      maxRatio: 0.65,
      minMainPx: 340,
      onResize: emitLayoutChange,
    });

    const setResizing = (active) => {
      layout.classList.toggle("resizing", active);
      document.body.style.cursor = active ? "col-resize" : "";
      document.body.style.userSelect = active ? "none" : "";
    };
    resizer.addEventListener("pointerdown", (e) => {
      if ((e.button === 0 || e.pointerType !== "mouse") && !isMobileViewport()) {
        setResizing(true);
      }
    });
    for (const ev of ["pointerup", "pointercancel", "lostpointercapture"]) {
      resizer.addEventListener(ev, () => setResizing(false));
    }
  }

  let prevMobile = isMobileViewport();
  const onBreakpointSync = () => {
    const nowMobile = isMobileViewport();
    if (nowMobile && !prevMobile && _tutorDrawer?.isOpen?.()) {
      // Crossing desktop -> mobile snaps the full-screen sheet closed without clobbering desktop preference
      _tutorDrawer.setOpen(false, { persist: false });
    } else if (!nowMobile && prevMobile && state.activeTopicId) {
      syncTutorForTopicEntry();
    }
    prevMobile = nowMobile;
  };
  window.addEventListener("resize", onBreakpointSync, { passive: true });
  const mql = typeof window.matchMedia === "function"
    ? window.matchMedia(`(max-width: ${MOBILE_BP}px)`)
    : null;
  mql?.addEventListener?.("change", onBreakpointSync);
}
