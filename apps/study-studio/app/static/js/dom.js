import {
  focusIfFinePointer,
  initPaneResizer,
  rafThrottle,
  swapPanel,
} from "toolbox-ui";
import { state, truncateAtWord } from "./state.js";

/** @param {string} id @returns {any} */
const $ = (id) => document.getElementById(id);

export const els = {
  authView: $("auth-view"),
  authError: $("auth-error"),
  googleSlot: $("google-signin-slot"),
  appShell: $("app-shell"),
  workspace: /** @type {HTMLElement | null} */ (document.querySelector(".workspace")),
  sidebar: $("sidebar"),
  sidebarToggleBtn: $("sidebar-toggle-btn"),
  drawerClose: $("drawer-close"),
  drawerScrim: $("drawer-scrim"),
  paneResizer: $("pane-resizer"),
  activeTopicTitle: $("active-topic-title"),
  suiteMenu: $("suite-menu"),
  shortcutsDialog: $("shortcuts-dialog"),
  newTopicBtn: $("new-topic-btn"),
  mobileNewTopicBtn: $("mobile-new-topic-btn"),
  emptyNewTopicBtn: $("empty-new-topic-btn"),
  topicSearchInput: $("topic-search-input"),
  topicLevelFilters: $("topic-level-filters"),
  topicList: $("topic-list"),
  searchResultsPanel: $("search-results-panel"),
  sidebarActiveTopicGroup: $("sidebar-active-topic-group"),
  sidebarActiveTopicName: $("sidebar-active-topic-name"),
  sidebarActiveTopicDesc: $("sidebar-active-topic-desc"),
  topicActionsBtn: $("topic-actions-btn"),
  topicActionsMenu: $("topic-actions-menu"),
  topicNotesDisclosure: $("topic-notes-disclosure"),
  topicNotesBadge: $("topic-notes-badge"),
  topicNotesForm: $("topic-notes-form"),
  topicNotesInput: $("topic-notes-input"),
  topicNotesStatus: $("topic-notes-status"),
  topicNotesClearBtn: $("topic-notes-clear-btn"),
  topicNotesSaveBtn: $("topic-notes-save-btn"),
  exportTopicBtn: $("export-topic-btn"),
  printTopicBtn: $("print-topic-btn"),
  sidebarTestsSection: $("sidebar-tests-section"),
  sidebarTestMastery: $("sidebar-test-mastery"),
  sidebarTestList: $("sidebar-test-list"),
  newTestBtn: $("new-test-btn"),
  sidebarArtifactsSection: $("sidebar-artifacts-section"),
  newArtifactBtn: $("new-artifact-btn"),
  newArtifactPopover: $("new-artifact-popover"),
  sidebarArtifactList: $("sidebar-artifact-list"),
  sidebarFilesSection: $("sidebar-files-section"),
  sidebarUploadBtn: $("sidebar-upload-btn"),
  uploadList: $("upload-list"),
  quotaMeter: $("quota-meter"),
  quotaMeterLabel: $("quota-meter-label"),
  quotaMeterValue: $("quota-meter-value"),
  quotaBarTrack: $("quota-bar-track"),
  quotaBarFill: $("quota-bar-fill"),
  topicBar: $("topic-bar"),
  topicTuneBtn: $("topic-tune-btn"),
  topicTuneLabel: $("topic-tune-label"),
  topicTuneDialog: $("topic-tune-dialog"),
  topicTuneClose: $("topic-tune-close"),
  mobileModelSelect: $("mobile-model-select"),
  mobileLevelSelect: $("mobile-level-select"),
  mobileEffortSelect: $("mobile-effort-select"),
  mobileEffortField: $("mobile-effort-field"),
  pinnedTurnsBtn: $("pinned-turns-btn"),
  pinnedTurnsCount: $("pinned-turns-count"),
  pinnedTurnsPopover: $("pinned-turns-popover"),
  pinnedTurnsList: $("pinned-turns-list"),
  openStudySheetBtn: $("open-study-sheet-btn"),
  exportPinnedBtn: $("export-pinned-btn"),
  openStudyToolsBtn: $("open-study-tools-btn"),
  modelSelect: $("model-select"),
  levelSelect: $("level-select"),
  tutorModeSwitch: $("tutor-mode-switch"),
  tutorModeExplainBtn: $("tutor-mode-explain"),
  tutorModeCoachBtn: $("tutor-mode-coach"),
  effortSelect: $("effort-select"),
  renameTopicBtn: $("rename-topic-btn"),
  deleteTopicBtn: $("delete-topic-btn"),
  emptyState: $("empty-state"),
  chatPane: /** @type {HTMLElement | null} */ (document.querySelector(".chat-pane")),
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
  artifactTabs: $("artifact-tabs"),
  artifactSwitcherBtn: $("artifact-switcher-btn"),
  artifactSwitcherLabel: $("artifact-switcher-label"),
  artifactMoreBtn: $("artifact-more-btn"),
  artifactMorePopover: $("artifact-more-popover"),
  artifactMoreAttach: $("artifact-more-attach"),
  artifactMoreDownload: $("artifact-more-download"),
  artifactMorePrint: $("artifact-more-print"),
  artifactMorePrintWorksheet: $("artifact-more-print-worksheet"),
  artifactMorePrintKey: $("artifact-more-print-key"),
  artifactMorePrintGraded: $("artifact-more-print-graded"),
  artifactMoreExportPinned: $("artifact-more-export-pinned"),
  artifactMoreReload: $("artifact-more-reload"),
  artifactPickerDialog: $("artifact-picker-dialog"),
  artifactPickerTitle: $("artifact-picker-title"),
  artifactPickerClose: $("artifact-picker-close"),
  artifactPickerBody: $("artifact-picker-body"),
  artifactAttachBtn: $("artifact-attach-btn"),
  artifactDownloadBtn: $("artifact-download-btn"),
  artifactPrintBtn: $("artifact-print-btn"),
  practicePrintPopover: $("practice-print-popover"),
  printGradedReportBtn: $("print-graded-report-btn"),
  artifactExpandBtn: $("artifact-expand-btn"),
  artifactReloadBtn: $("artifact-reload-btn"),
  artifactCollapseBtn: $("artifact-collapse-btn"),
  artifactEmpty: $("artifact-empty"),
  artifactCreateChips: $("artifact-create-chips"),
  artifactFrame: $("artifact-frame"),
  errorLogView: $("error-log-view"),
  studySheetView: $("study-sheet-view"),
  selectionAskPopover: $("selection-ask-popover"),
  mobileArtifactCount: $("mobile-artifact-count"),
  mobileFilesCount: $("mobile-files-count"),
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

export function setArtifactExpanded(expanded) {
  els.appShell.classList.toggle("artifact-expanded", expanded);
  setBtnLabel(els.artifactExpandBtn, expanded ? "Split view" : "Expand");
  els.artifactExpandBtn.setAttribute("aria-pressed", String(expanded));
}

export function setArtifactPaneCollapsed(collapsed) {
  const next = Boolean(collapsed);
  if (next && els.appShell.classList.contains("artifact-expanded")) {
    setArtifactExpanded(false);
  }
  els.workspace.classList.toggle("artifact-collapsed", next);
}

export function setDrawerOpen(open) {
  const isTablet = window.innerWidth <= 1180;
  if (!isTablet) return;
  const wasOpen = els.workspace.classList.contains("drawer-open");
  els.workspace.classList.toggle("drawer-open", open);
  els.drawerScrim.hidden = !open;
  els.sidebarToggleBtn?.setAttribute("aria-expanded", String(open));
  if (!open && wasOpen) {
    focusIfFinePointer(els.sidebarToggleBtn);
  }
}

export function setMobileView(panel) {
  setDrawerOpen(false);
  const changed = els.workspace.dataset.mobileView !== panel;
  const apply = () => {
    els.workspace.dataset.mobileView = panel;
    els.appShell.classList.toggle("mobile-view-files", panel === "files");
    for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-mobile-panel]"))) {
      const active = btn.dataset.mobilePanel === panel;
      btn.classList.toggle("active", active);
      if (active) {
        btn.setAttribute("aria-current", "page");
      } else {
        btn.removeAttribute("aria-current");
      }
    }
  };
  if (changed && window.innerWidth <= 960) {
    const targetPane =
      panel === "files"
        ? els.sidebar
        : panel === "artifact"
          ? els.workspace.querySelector(".artifact-pane")
          : els.chatPane;
    targetPane?.removeAttribute("data-tb-reveal");
    swapPanel(els.workspace, apply, { revealSelector: ".tb-panel-swap" });
    if (targetPane && !targetPane.hasAttribute("data-tb-reveal")) {
      const cleanup = () => targetPane.removeAttribute("data-tb-reveal");
      targetPane.addEventListener("animationend", cleanup, { once: true });
      targetPane.addEventListener("animationcancel", cleanup, { once: true });
      targetPane.setAttribute("data-tb-reveal", "");
    }
  } else {
    apply();
  }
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
  for (const btn of els.turnList.querySelectorAll(".chat-retry-btn")) {
    btn.disabled = busy;
  }
}

const COMPACT_TUNE_LEVEL = {
  elementary: "Elem",
  middle: "Mid",
  high_school: "HS",
  college: "College",
  graduate: "Grad",
};

function syncMirrorSelectOptions(source, target) {
  if (!source || !target) return;
  target.replaceChildren();
  for (const opt of Array.from(source.options)) {
    const clone = document.createElement("option");
    clone.value = opt.value;
    clone.textContent = opt.textContent;
    target.append(clone);
  }
  target.value = source.value;
}

export function syncTopicTuneSummary() {
  const lvlKey = String(els.levelSelect?.value || "").trim().toLowerCase();
  const lvlShort = COMPACT_TUNE_LEVEL[lvlKey] || els.levelSelect?.selectedOptions?.[0]?.textContent?.trim() || "";
  const rawModelLabel = String(els.modelSelect?.selectedOptions?.[0]?.textContent || "Auto").trim();
  let modelShort = "Auto";
  if (els.modelSelect?.value) {
    const firstWord = rawModelLabel.split(/[\s(—–-]/)[0]?.trim() || rawModelLabel;
    modelShort = firstWord.slice(0, 12);
  }
  if (els.topicTuneLabel) {
    els.topicTuneLabel.textContent = lvlShort ? `${lvlShort} · ${modelShort}` : modelShort;
  }
  if (els.mobileModelSelect) {
    syncMirrorSelectOptions(els.modelSelect, els.mobileModelSelect);
  }
  if (els.mobileLevelSelect) {
    syncMirrorSelectOptions(els.levelSelect, els.mobileLevelSelect);
  }
  if (els.mobileEffortSelect && els.effortSelect) {
    els.mobileEffortSelect.value = els.effortSelect.value;
  }
  if (els.mobileEffortField) {
    const wrap = els.effortSelect?.closest(".inline-control");
    els.mobileEffortField.hidden = wrap ? Boolean(wrap.hidden) : true;
  }
}

export function syncEffortVisibility() {
  const wrap = els.effortSelect.closest(".inline-control");
  if (!wrap) return;
  const val = els.modelSelect.value || "";
  const hasTier = !val || /-(low|medium|high|xhigh)$/.test(val);
  wrap.hidden = hasTier;
  syncTopicTuneSummary();
}

export function renderModelOptions(models, defaultModel) {
  els.modelSelect.replaceChildren();
  const list = [
    { id: "", label: "Auto (by task)" },
    ...(Array.isArray(models) ? models : []),
  ];
  for (const m of list) {
    const opt = document.createElement("option");
    opt.value = m.id;
    opt.textContent = m.label;
    els.modelSelect.append(opt);
  }
  const target = defaultModel && list.some((m) => m.id === defaultModel) ? defaultModel : "";
  els.modelSelect.value = target;
  syncEffortVisibility();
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
  syncTopicTuneSummary();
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

export function wireStudioSplitPane(appPrefix, defaultChatPct) {
  const ws = els.workspace;
  const resizer = els.paneResizer;
  const toggleBtn = els.sidebarToggleBtn;
  const scrim = els.drawerScrim;
  if (!ws) return;

  const SIDEBAR_KEY = `${appPrefix}.sidebarCollapsed`;
  const PCT_KEY = `${appPrefix}.chatPanePct`;
  const TABLET_BP = 1180;
  const MOBILE_BP = 960;
  const isTablet = () => window.innerWidth <= TABLET_BP;

  const setSidebarOpen = (open, { persist = true } = {}) => {
    const next = Boolean(open);
    if (isTablet()) {
      const wasOpen = ws.classList.contains("drawer-open");
      ws.classList.toggle("drawer-open", next);
      if (scrim) scrim.hidden = !next;
      if (!next && wasOpen) focusIfFinePointer(toggleBtn);
    } else {
      ws.classList.remove("drawer-open");
      ws.classList.toggle("sidebar-collapsed", !next);
      if (scrim) scrim.hidden = true;
      if (persist) {
        try { localStorage.setItem(SIDEBAR_KEY, next ? "0" : "1"); } catch { /* ignore */ }
      }
    }
    toggleBtn?.setAttribute("aria-expanded", next ? "true" : "false");
  };

  try {
    const collapsed = localStorage.getItem(SIDEBAR_KEY) === "1";
    setSidebarOpen(isTablet() ? false : !collapsed, { persist: false });
  } catch {
    setSidebarOpen(!isTablet(), { persist: false });
  }

  toggleBtn?.addEventListener("click", () => {
    const openNow = isTablet()
      ? ws.classList.contains("drawer-open")
      : !ws.classList.contains("sidebar-collapsed");
    setSidebarOpen(!openNow);
  });
  els.drawerClose?.addEventListener("click", () => setSidebarOpen(false, { persist: false }));
  scrim?.addEventListener("click", () => setSidebarOpen(false, { persist: false }));

  if (resizer) {
    // Subtract visible sidebar width so percent dragging matches the [chat | artifact] split cleanly
    const resizerContainer = {
      style: ws.style,
      getBoundingClientRect() {
        const wsRect = ws.getBoundingClientRect();
        const sidebarHidden = isTablet() || ws.classList.contains("sidebar-collapsed");
        const sidebarW = sidebarHidden ? 0 : (els.sidebar?.getBoundingClientRect().width || 272);
        return {
          left: wsRect.left + sidebarW,
          width: Math.max(1, wsRect.width - sidebarW),
        };
      },
    };
    initPaneResizer({
      resizer,
      container: /** @type {any} */ (resizerContainer),
      cssVar: "--chat-pane-pct",
      storageKey: PCT_KEY,
      mode: "percent",
      minPct: 32,
      maxPct: 68,
      defaultPct: defaultChatPct,
    });
    const setResizing = (active) => {
      ws.classList.toggle("resizing", active);
      document.body.style.cursor = active ? "col-resize" : "";
      document.body.style.userSelect = active ? "none" : "";
    };
    resizer.addEventListener("pointerdown", (e) => {
      if ((e.button === 0 || e.pointerType !== "mouse") && window.innerWidth > MOBILE_BP) {
        setResizing(true);
      }
    });
    for (const ev of ["pointerup", "pointercancel", "lostpointercapture"]) {
      resizer.addEventListener(ev, () => setResizing(false));
    }
  }

  document.addEventListener("keydown", (e) => {
    if (els.appShell.hidden || document.querySelector("dialog[open]")) return;
    if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "b") {
      e.preventDefault();
      const openNow = isTablet()
        ? ws.classList.contains("drawer-open")
        : !ws.classList.contains("sidebar-collapsed");
      setSidebarOpen(!openNow);
    } else if (e.key === "Escape") {
      if (document.querySelector('[popover]:is(:popover-open, .\\:popover-open)')) return;
      if (isTablet() && ws.classList.contains("drawer-open")) {
        setSidebarOpen(false, { persist: false });
      } else if (els.appShell.classList.contains("artifact-expanded")) {
        setArtifactExpanded(false);
      }
    }
  });

  window.addEventListener("resize", () => {
    if (!isTablet()) {
      if (scrim) scrim.hidden = true;
      ws.classList.remove("drawer-open");
      const openDesktop = !ws.classList.contains("sidebar-collapsed");
      toggleBtn?.setAttribute("aria-expanded", openDesktop ? "true" : "false");
    } else {
      const openDrawer = ws.classList.contains("drawer-open");
      toggleBtn?.setAttribute("aria-expanded", openDrawer ? "true" : "false");
    }
  }, { passive: true });
}
