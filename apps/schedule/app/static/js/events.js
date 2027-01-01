/* Schedule — Tab Routing, Board Loader, Event Listeners & Keyboard Shortcuts */

import {
  closeDialog,
  confirmDialog,
  focusIfFinePointer,
  initSettingsModal,
  initShortcutsDialog,
  initToolboxTimezone,
  scrollIntoViewSafe,
  showToast,
  swapPanel,
} from "toolbox-ui";
import {
  initAdvisor,
  openAdvisorWithPrompt,
} from "./advisor.js";
import { apiFetch, flushOfflineQueue } from "./api.js";
import { bootstrapSession, handleSignOut, showAuthGate } from "./auth.js";
import {
  $,
  addDaysIso,
  allLoadedTasks,
  extractPastedMediaFile,
  setCountBadge,
} from "./dom.js";
import {
  addTaskSplitRow,
  applyTaskSplitPanel,
  highlightDayMinsChip,
  initTaskAutofillController,
  openDayDialog,
  openTaskDialog,
  openTaskSplitPanel,
  refreshTaskTagSuggestions,
  saveDayDialog,
  saveTaskDialog,
} from "./modals/dialogs.js";
import { openWrapUpDialog, wireWrapUpEvents } from "./modals/wrapup.js";
import { runtime, state } from "./state.js";
import {
  createQuickTask,
  moveTaskToDate,
  performRollover,
  scheduleTaskDelete,
} from "./tasks.js";
import { renderDaysView } from "./views/days.js";
import {
  initOrResumePlan,
  renderPlanStep1,
  renderPlanStep2,
  renderPlanView,
  runPlanApply,
  runPlanDraft,
  runPlanParseDump,
  runPlanRealityCheck,
  runPlanStep1Next,
  setPlanDumpFile,
} from "./views/plan.js";
import {
  addPresetAnchorRow,
  applySuggestedCalibration,
  initRoutineTagInput,
  loadRhythm,
  openPresetDialog,
  renderRoutineView,
  savePresetDialog,
  saveProfileForm,
  updatePresetDialogNetPreviews,
} from "./views/routine.js";
import {
  openFocusCardDialog,
  printTodayFocusCard,
  renderPrintCardPreview,
} from "./views/print_card.js";
import { renderCarryoverStrip, renderTodayView, syncQuickAddOptionsUi } from "./views/today.js";

// ── Tab & URL Hash Routing ───────────────────────────────────────────────────

const VALID_TABS = ["today", "upcoming", "plan", "routine"];

export function normalizeTab(raw) {
  if (raw === "days") return "upcoming";
  return VALID_TABS.includes(raw) ? raw : "today";
}

export function syncHash({ push = true } = {}) {
  const params = new URLSearchParams();
  if (state.activeTab && state.activeTab !== "today") params.set("tab", state.activeTab);
  if (state.boardSpan !== 3) params.set("span", String(state.boardSpan));
  if (state.upcomingView && state.upcomingView !== "matrix") params.set("view", state.upcomingView);
  const nextHash = params.toString() ? `#${params.toString()}` : "";
  const nextUrl = `${window.location.pathname}${nextHash}`;
  const currentUrl = `${window.location.pathname}${window.location.hash}`;
  if (currentUrl !== nextUrl) {
    if (push) window.history.pushState(null, "", nextUrl);
    else window.history.replaceState(null, "", nextUrl);
  }
}

export function readHash({ resetDefaults = false } = {}) {
  const raw = window.location.hash.replace(/^#/, "");
  const params = new URLSearchParams(raw);
  const tab = params.get("tab");
  if (tab && (VALID_TABS.includes(tab) || tab === "days")) {
    state.activeTab = normalizeTab(tab);
  } else if (resetDefaults) {
    state.activeTab = "today";
  }
  const span = Number(params.get("span"));
  if ([3, 5, 7].includes(span)) {
    state.boardSpan = span;
  } else if (resetDefaults) {
    state.boardSpan = 3;
  }
  const view = params.get("view");
  if (view === "board" || view === "matrix") {
    state.upcomingView = view;
  } else if (resetDefaults) {
    state.upcomingView = "matrix";
  }
}

export function switchTab(tabName, { updateHash = true } = {}) {
  tabName = normalizeTab(tabName);
  state.activeTab = tabName;
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".tab-btn"))) {
    const isActive = btn.dataset.tab === tabName;
    btn.classList.toggle("active", isActive);
    btn.setAttribute("aria-selected", String(isActive));
    if (isActive) {
      scrollIntoViewSafe(btn, { inline: "center", block: "nearest" });
    }
  }
  swapPanel($("workspace-main"), () => {
    for (const panelId of ["tab-today", "tab-upcoming", "tab-plan", "tab-routine"]) {
      const panel = $(panelId);
      if (panel) panel.hidden = panelId !== `tab-${tabName}`;
    }
  });
  if (tabName === "plan" && !state.plan.sessionId) {
    initOrResumePlan();
  }
  if (tabName === "routine" && state.user) {
    loadRhythm({ silent: true });
  }
  if (updateHash) syncHash();
}

// ── Board Loading & View Fan-Out ─────────────────────────────────────────────

export function updateTabBadges() {
  const todayObj = state.todayDay || state.days.find((d) => d.date === state.today);
  const openToday = todayObj ? todayObj.summary.open_count : 0;
  setCountBadge("tab-badge-today", openToday, { hideZero: true });
  const blCount = state.backlog.length;
  setCountBadge("tab-badge-backlog", blCount, { hideZero: true });
  setCountBadge("board-backlog-count", blCount);
  setCountBadge("backlog-col-count", blCount);
}

export function renderAllViewsImpl() {
  const skel = $("today-skeleton");
  const hero = $("today-hero-card");
  if (skel) skel.hidden = true;
  if (hero) hero.hidden = false;

  updateTabBadges();
  renderTodayView();
  renderDaysView();
  renderRoutineView();
  refreshTaskTagSuggestions();
}

export async function loadBoardImpl({ silent = false } = {}) {
  const start = state.boardStart || state.today || "";
  const fetchDays = Math.max(7, state.boardSpan);
  const qs = new URLSearchParams({ days: String(fetchDays) });
  if (start) qs.set("start", start);
  try {
    const data = await apiFetch(`/api/board?${qs.toString()}`);
    state.today = data.today;
    state.boardStart = data.start_date;
    state.profile = data.profile;
    state.activePreset = data.active_preset;
    state.presets = data.presets || [];
    state.carryover = data.carryover || [];
    state.todayDay = data.today_day || null;
    state.days = data.days || [];
    state.backlog = data.backlog || [];
    state.taskParents = data.task_parents || {};
    if (
      !state.mobileSelectedDate ||
      (state.mobileSelectedDate !== "__backlog__" && !state.days.some((d) => d.date === state.mobileSelectedDate))
    ) {
      state.mobileSelectedDate = state.days[0]?.date || state.today;
    }
    renderAllViewsImpl();
  } catch (err) {
    if (err.status === 401) {
      showAuthGate();
      return;
    }
    if (!silent) {
      showToast(err.message || "Could not load schedule.", { tone: "danger" });
    }
  }
}

// ── Wiring Events & Keyboard Shortcuts ───────────────────────────────────────

export function wireEvents() {
  initToolboxTimezone();
  initTaskAutofillController();
  initRoutineTagInput();
  wireWrapUpEvents();
  initAdvisor();

  runtime.settingsCtrl = initSettingsModal({
    appShell: $("app-shell"),
    onSuiteSaved: (prefs) => {
      state.suitePrefs = prefs;
      initToolboxTimezone(prefs);
      loadBoardImpl({ silent: true });
      if (state.activeTab === "routine") loadRhythm({ silent: true });
    },
    onAppSaved: () => {
      loadBoardImpl({ silent: true });
      if (state.activeTab === "routine") loadRhythm({ silent: true });
    },
    onDeepLink: (detail) => {
      if (detail.tab) {
        switchTab(detail.tab);
      }
    },
  });

  runtime.shortcutsCtrl = initShortcutsDialog({
    appShell: $("app-shell"),
    shortcuts: [
      { keys: ["Ctrl/Cmd+.", "a"], label: "Toggle AI Advisor" },
      { keys: ["1", "2", "3", "4"], label: "Switch tabs (Today, Upcoming, Plan, Routine)" },
      { keys: ["n"], label: "Quick-add task" },
      { keys: ["p"], label: "Open Guided Plan" },
      { keys: [","], label: "Open settings" },
      { keys: ["?"], label: "Keyboard shortcuts" },
      { keys: ["Esc"], label: "Close drawer or dialog" },
    ],
  });

  // Suite menu events
  const suiteMenu = $("suite-menu");
  suiteMenu?.addEventListener("tb-shortcuts", () => runtime.shortcutsCtrl?.open());
  suiteMenu?.addEventListener("tb-logout", () => handleSignOut());

  // Auth buttons
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      await apiFetch("/api/auth/dev", { method: "POST" });
      await bootstrapSession();
    } catch (err) {
      showAuthGate(err.message || "Dev login failed.");
    }
  });

  // Tabs
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".tab-btn"))) {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  }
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
    readHash({ resetDefaults: true });
    switchTab(state.activeTab, { updateHash: false });
    renderDaysView();
  };
  window.addEventListener("popstate", onHistoryNav);
  window.addEventListener("hashchange", onHistoryNav);

  // Offline Sync
  $("offline-sync-btn").addEventListener("click", () => flushOfflineQueue());
  window.addEventListener("online", () => flushOfflineQueue());
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      initToolboxTimezone(state.suitePrefs);
      if (state.user) {
        flushOfflineQueue();
      }
    }
  });

  // Today View Controls
  $("carryover-toggle-btn")?.addEventListener("click", () => {
    state.carryoverExpanded = !state.carryoverExpanded;
    renderCarryoverStrip();
  });
  $("carryover-all-today-btn").addEventListener("click", () => {
    performRollover(state.carryover.map((t) => t.id), "today");
  });
  $("carryover-rebalance-btn").addEventListener("click", () => {
    openAdvisorWithPrompt(
      "I have unfinished items from earlier days. Help me decide what belongs Today and move the rest so Today stays realistic.",
    );
  });
  $("today-adjust-btn").addEventListener("click", () => {
    const todayObj = state.todayDay || state.days.find((d) => d.date === state.today);
    if (todayObj) openDayDialog(todayObj);
  });
  $("today-print-btn")?.addEventListener("click", () => openFocusCardDialog());
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-print-card-size]"))) {
    btn.addEventListener("click", () => {
      const next = btn.dataset.printCardSize === "index-3x5" ? "index-3x5" : "half-page";
      state.printCardSize = next;
      renderPrintCardPreview();
    });
  }
  $("print-card-confirm-btn")?.addEventListener("click", () => printTodayFocusCard());
  $("today-wrapup-btn")?.addEventListener("click", () => openWrapUpDialog());
  $("today-rebalance-btn").addEventListener("click", () => {
    openAdvisorWithPrompt(
      "Today is over my usable time budget. Suggest which tasks to move to tomorrow or Backlog so today fits comfortably.",
    );
  });
  $("today-start-plan-btn").addEventListener("click", () => switchTab("plan"));
  $("today-open-upcoming-btn").addEventListener("click", () => switchTab("upcoming"));

  // Quick-Add
  $("today-quick-add-form").addEventListener("submit", createQuickTask);
  $("quick-add-options-btn")?.addEventListener("click", () => {
    state.quickAddOptionsOpen = !state.quickAddOptionsOpen;
    syncQuickAddOptionsUi();
  });
  $("quick-add-slot")?.addEventListener("change", () => {
    syncQuickAddOptionsUi();
  });
  for (const chip of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-qa-mins]"))) {
    chip.addEventListener("click", () => {
      state.quickAddMins = Number(chip.dataset.qaMins);
      for (const c of document.querySelectorAll("[data-qa-mins]")) {
        c.setAttribute("aria-pressed", String(c === chip));
      }
      syncQuickAddOptionsUi();
    });
  }
  for (const chip of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-qa-tier]"))) {
    chip.addEventListener("click", () => {
      state.quickAddTier = chip.dataset.qaTier;
      for (const c of document.querySelectorAll("[data-qa-tier]")) {
        c.setAttribute("aria-pressed", String(c === chip));
      }
      syncQuickAddOptionsUi();
    });
  }

  // Days / Matrix Controls
  $("upcoming-filters-toggle")?.addEventListener("click", () => {
    state.upcomingFiltersOpen = !state.upcomingFiltersOpen;
    const strip = $("upcoming-filter-strip");
    if (strip) strip.classList.toggle("is-open", state.upcomingFiltersOpen);
    $("upcoming-filters-toggle")?.setAttribute("aria-expanded", String(state.upcomingFiltersOpen));
  });
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-upcoming-view]"))) {
    btn.addEventListener("click", () => {
      const next = btn.dataset.upcomingView;
      if (next !== "matrix" && next !== "board") return;
      state.upcomingView = next;
      syncHash();
      renderDaysView();
    });
  }
  $("upcoming-sort")?.addEventListener("change", (e) => {
    state.upcomingSort = e.target.value || "due";
    renderDaysView();
  });
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-board-span]"))) {
    btn.addEventListener("click", () => {
      state.boardSpan = Number(btn.dataset.boardSpan);
      syncHash();
      loadBoardImpl({ silent: true });
    });
  }
  $("board-prev-btn").addEventListener("click", () => {
    state.boardStart = addDaysIso(state.boardStart || state.today, -state.boardSpan);
    loadBoardImpl({ silent: true });
  });
  $("board-today-btn").addEventListener("click", () => {
    state.boardStart = state.today;
    state.mobileSelectedDate = state.today;
    loadBoardImpl({ silent: true });
  });
  $("board-next-btn").addEventListener("click", () => {
    state.boardStart = addDaysIso(state.boardStart || state.today, state.boardSpan);
    loadBoardImpl({ silent: true });
  });
  $("board-toggle-backlog-btn").addEventListener("click", () => {
    state.backlogOpen = !state.backlogOpen;
    renderDaysView();
  });
  $("board-add-task-btn").addEventListener("click", () => openTaskDialog(null, state.today));
  $("backlog-quick-add-btn").addEventListener("click", () => openTaskDialog(null, ""));

  // Guided Plan Controls
  $("plan-reset-btn").addEventListener("click", () => initOrResumePlan({ forceNew: true }));
  for (const pill of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-plan-step]"))) {
    pill.addEventListener("click", () => {
      const target = Number(pill.dataset.planStep);
      if (target <= state.plan.step || (target === 2 && state.plan.sessionId)) {
        state.plan.step = target;
        renderPlanView();
      }
    });
  }
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-horizon-days]"))) {
    btn.addEventListener("click", () => {
      state.plan.horizonDays = Number(btn.dataset.horizonDays);
      renderPlanStep1();
    });
  }
  $("plan-start-date").addEventListener("change", (e) => {
    if (e.target.value) {
      state.plan.horizonStart = e.target.value;
      renderPlanStep1();
    }
  });
  $("plan-to-step2-btn").addEventListener("click", runPlanStep1Next);
  $("plan-back-step1-btn").addEventListener("click", () => {
    state.plan.step = 1;
    renderPlanView();
  });
  for (const chip of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-dump-prompt]"))) {
    chip.addEventListener("click", () => {
      const ta = $("plan-brain-dump");
      const prefix = ta.value.trim() ? `${ta.value.trim()}\n` : "";
      ta.value = prefix + chip.dataset.dumpPrompt;
      state.plan.brainDump = ta.value;
      focusIfFinePointer(ta);
    });
  }
  $("plan-brain-dump").addEventListener("input", (e) => {
    state.plan.brainDump = e.target.value;
  });
  $("plan-dump-pick-btn").addEventListener("click", () => $("plan-dump-file").click());
  $("plan-dump-file").addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    if (f) setPlanDumpFile(f);
  });
  const planDropzone = $("plan-dump-dropzone");
  planDropzone.addEventListener("dragover", (e) => {
    if (e.dataTransfer?.types && Array.from(e.dataTransfer.types).includes("Files")) {
      e.preventDefault();
      planDropzone.classList.add("is-dragover");
    }
  });
  planDropzone.addEventListener("dragleave", (e) => {
    if (!planDropzone.contains(e.relatedTarget)) {
      planDropzone.classList.remove("is-dragover");
    }
  });
  planDropzone.addEventListener("drop", (e) => {
    planDropzone.classList.remove("is-dragover");
    const f = e.dataTransfer?.files?.[0];
    if (f) {
      e.preventDefault();
      setPlanDumpFile(f);
    }
  });
  $("plan-parse-btn").addEventListener("click", runPlanParseDump);
  $("plan-add-manual-candidate-btn").addEventListener("click", () => {
    state.plan.tasks.push({
      draft_id: `m_${Date.now()}`,
      title: "",
      tier: "should",
      tag: "",
      effort: "medium",
      est_minutes: 30,
      due_date: "",
      preferred_date: "",
      preferred_slot: "anytime",
      estimate_note: "",
      split_suggestion: [],
      included: true,
      source: "manual",
    });
    renderPlanStep2();
  });
  $("plan-to-step3-btn").addEventListener("click", runPlanRealityCheck);
  $("plan-back-step2-btn").addEventListener("click", () => {
    state.plan.step = 2;
    renderPlanView();
  });
  $("plan-to-step4-btn").addEventListener("click", runPlanDraft);
  $("plan-repack-btn").addEventListener("click", runPlanDraft);
  $("plan-back-step3-btn").addEventListener("click", () => {
    state.plan.step = 3;
    renderPlanView();
  });
  $("plan-apply-btn").addEventListener("click", runPlanApply);

  // Routine, Rhythm Calibration & Profile
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-rhythm-days]"))) {
    btn.addEventListener("click", () => {
      const d = Number(btn.dataset.rhythmDays) === 30 ? 30 : 14;
      loadRhythm({ days: d, silent: false });
    });
  }
  $("rhythm-apply-btn")?.addEventListener("click", () => applySuggestedCalibration());
  $("preset-new-btn").addEventListener("click", () => openPresetDialog(null));
  $("pd-add-anchor-btn")?.addEventListener("click", () => addPresetAnchorRow());
  $("pd-buffer")?.addEventListener("input", () => updatePresetDialogNetPreviews());
  for (let i = 0; i < 7; i += 1) {
    $(`pd-wd-${i}`)?.addEventListener("input", () => updatePresetDialogNetPreviews());
  }
  $("profile-form").addEventListener("submit", saveProfileForm);

  // Task Modal
  $("task-dialog-form").addEventListener("submit", saveTaskDialog);
  $("td-split-btn")?.addEventListener("click", () => openTaskSplitPanel());
  $("td-mobile-split-btn")?.addEventListener("click", () => {
    openTaskSplitPanel();
    const panel = $("td-split-panel");
    if (panel) scrollIntoViewSafe(panel, { block: "nearest" });
  });
  $("td-mobile-split-ai-btn")?.addEventListener("click", () => $("td-split-ai-btn")?.click());
  $("td-mobile-delete-btn")?.addEventListener("click", () => $("td-delete-btn")?.click());
  $("td-split-add-row-btn")?.addEventListener("click", () => addTaskSplitRow());
  $("td-split-cancel-btn")?.addEventListener("click", () => {
    const panel = $("td-split-panel");
    if (panel) panel.hidden = true;
  });
  $("td-split-apply-btn")?.addEventListener("click", () => applyTaskSplitPanel());
  $("td-delete-btn").addEventListener("click", () => {
    const id = $("td-id").value;
    const task = allLoadedTasks().get(id);
    closeDialog($("task-dialog"));
    if (task) scheduleTaskDelete(task);
  });
  $("td-split-ai-btn").addEventListener("click", () => {
    const id = $("td-id").value;
    const task = allLoadedTasks().get(id);
    closeDialog($("task-dialog"));
    if (task) {
      openAdvisorWithPrompt(
        `Break "${task.title}" (${task.est_minutes}m) into 2-4 concrete 20-45 minute chunks across the next few days.`,
      );
    }
  });

  // Move Modal
  $("move-backlog-btn").addEventListener("click", async () => {
    const task = allLoadedTasks().get(state.movingTaskId);
    closeDialog($("move-dialog"));
    if (task) await moveTaskToDate(task, "", "anytime");
  });
  $("move-custom-date-btn").addEventListener("click", async () => {
    const task = allLoadedTasks().get(state.movingTaskId);
    const d = $("move-custom-date").value;
    const slot = $("move-slot-select").value;
    closeDialog($("move-dialog"));
    if (task && d) await moveTaskToDate(task, d, slot);
  });

  // Day Adjust Modal
  $("day-dialog-form").addEventListener("submit", saveDayDialog);
  for (const chip of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-dd-mins]"))) {
    chip.addEventListener("click", () => {
      const m = Number(chip.dataset.ddMins);
      $("dd-mins-input").value = String(m);
      highlightDayMinsChip(m);
    });
  }
  $("dd-mins-input").addEventListener("input", (e) => highlightDayMinsChip(Number(e.target.value)));
  $("dd-reset-btn").addEventListener("click", async () => {
    const dateIso = $("dd-date").value;
    try {
      await apiFetch(`/api/days/${encodeURIComponent(dateIso)}`, {
        method: "PUT",
        body: { clear_available_mins: true, energy: "normal" },
      });
      closeDialog($("day-dialog"));
      await loadBoardImpl({ silent: true });
      showToast("Reset day to routine default.", { tone: "ok" });
    } catch (err) {
      showToast(err.message || "Could not reset day.", { tone: "danger" });
    }
  });

  // Preset Modal
  $("preset-dialog-form").addEventListener("submit", savePresetDialog);
  $("pd-delete-btn").addEventListener("click", async () => {
    const id = $("pd-id").value;
    closeDialog($("preset-dialog"));
    const ok = await confirmDialog({
      title: "Delete routine preset?",
      message: "Your scheduled tasks will stay intact.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    try {
      await apiFetch(`/api/presets/${encodeURIComponent(id)}`, { method: "DELETE" });
      await loadBoardImpl({ silent: true });
      if (state.activeTab === "routine") loadRhythm({ silent: true });
      showToast("Routine deleted.", { tone: "ok" });
    } catch (err) {
      showToast(err.message || "Could not delete routine.", { tone: "danger" });
    }
  });

  // Clipboard image/PDF paste for Guided Plan Step 2 (Task Modal paste is handled by attachAutofillPane)
  document.addEventListener("paste", (e) => {
    if ($("app-shell")?.hidden) return;
    if (!document.querySelector("dialog:modal") && state.activeTab === "plan" && state.plan.step === 2) {
      const file = extractPastedMediaFile(e.clipboardData);
      if (file) {
        e.preventDefault();
        setPlanDumpFile(file);
      }
    }
  });

  // Global Keyboard Shortcuts (Ctrl/Cmd+., a, Esc, ? handled by initAdvisorDrawer & initShortcutsDialog)
  document.addEventListener("keydown", (e) => {
    if ($("app-shell")?.hidden) return;
    if (document.querySelector("dialog:modal")) return;
    const activeEl = /** @type {HTMLElement | null} */ (document.activeElement);
    const tag = (activeEl?.tagName || "").toLowerCase();
    const inEditable =
      tag === "input" || tag === "textarea" || tag === "select" || activeEl?.isContentEditable;
    if (inEditable || e.metaKey || e.ctrlKey || e.altKey) return;

    if (e.key === "1") {
      switchTab("today");
    } else if (e.key === "2") {
      switchTab("upcoming");
    } else if (e.key === "3") {
      switchTab("plan");
    } else if (e.key === "4") {
      switchTab("routine");
    } else if (e.key === "n") {
      e.preventDefault();
      if (state.activeTab === "today") {
        $("quick-add-title")?.focus();
      } else {
        openTaskDialog(null, state.today);
      }
    } else if (e.key === "p") {
      e.preventDefault();
      switchTab("plan");
    }
  });
}
