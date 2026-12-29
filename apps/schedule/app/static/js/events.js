/* Schedule — Tab Routing, Board Loader, Event Listeners & Keyboard Shortcuts */

import {
  closeDialog,
  confirmDialog,
  focusIfFinePointer,
  initAdvisorDrawer,
  initChatAutoScroll,
  initChatComposer,
  initPaneResizer,
  initShortcutsDialog,
  scrollIntoViewSafe,
  showToast,
  swapPanel,
} from "toolbox-ui";
import {
  ensureAdvisorThreadsLoaded,
  loadAdvisorThread,
  openAdvisorWithPrompt,
  renderAdvisorThread,
  renderAdvisorThreadSelector,
  sendAdvisorMessage,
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
  highlightDayMinsChip,
  initTaskAutofillController,
  openDayDialog,
  openTaskDialog,
  populateTagSelect,
  saveDayDialog,
  saveTaskDialog,
} from "./modals/dialogs.js";
import { STORAGE_PREFIX, runtime, state } from "./state.js";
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
  openPresetDialog,
  renderRoutineView,
  savePresetDialog,
  saveProfileForm,
} from "./views/routine.js";
import { renderTodayView } from "./views/today.js";

// ── Tab & URL Hash Routing ───────────────────────────────────────────────────

export function syncHash() {
  const params = new URLSearchParams();
  if (state.activeTab && state.activeTab !== "today") params.set("tab", state.activeTab);
  if (state.boardSpan !== 3) params.set("span", String(state.boardSpan));
  const next = params.toString() ? `#${params.toString()}` : "";
  if (window.location.hash !== next) {
    window.history.replaceState(null, "", next || window.location.pathname);
  }
}

export function readHash({ resetDefaults = false } = {}) {
  const raw = window.location.hash.replace(/^#/, "");
  const params = new URLSearchParams(raw);
  const tab = params.get("tab");
  if (tab && ["today", "days", "plan", "routine"].includes(tab)) {
    state.activeTab = tab;
  } else if (resetDefaults) {
    state.activeTab = "today";
  }
  const span = Number(params.get("span"));
  if ([3, 5, 7].includes(span)) {
    state.boardSpan = span;
  } else if (resetDefaults) {
    state.boardSpan = 3;
  }
}

export function switchTab(tabName, { updateHash = true } = {}) {
  if (!["today", "days", "plan", "routine"].includes(tabName)) tabName = "today";
  state.activeTab = tabName;
  for (const btn of document.querySelectorAll(".tab-btn")) {
    const isActive = btn.dataset.tab === tabName;
    btn.classList.toggle("active", isActive);
    btn.setAttribute("aria-selected", String(isActive));
    if (isActive) {
      scrollIntoViewSafe(btn, { inline: "center", block: "nearest" });
    }
  }
  swapPanel($("workspace-main"), () => {
    for (const panelId of ["tab-today", "tab-days", "tab-plan", "tab-routine"]) {
      const panel = $(panelId);
      if (panel) panel.hidden = panelId !== `tab-${tabName}`;
    }
  });
  if (tabName === "plan" && !state.plan.sessionId) {
    initOrResumePlan();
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
  populateTagSelect();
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
  initTaskAutofillController();

  runtime.advisorDrawer = initAdvisorDrawer({
    layout: $("workspace-layout"),
    pane: $("advisor-pane"),
    scrim: $("advisor-scrim"),
    toggleBtn: $("toggle-advisor-btn"),
    closeBtn: $("chat-close-btn"),
    appShell: $("app-shell"),
    storageKeyOpen: `${STORAGE_PREFIX}advisorOpen`,
    onOpen: () => ensureAdvisorThreadsLoaded(),
  });

  initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    storageKey: `${STORAGE_PREFIX}advisorWidthPx`,
  });

  runtime.chatAutoScroll = initChatAutoScroll($("advisor-messages"));
  runtime.chatComposer = initChatComposer({
    textarea: $("advisor-input"),
    form: $("advisor-form"),
    onSubmit: (val) => {
      const msg = String(val || "").trim();
      if (!msg) return;
      $("advisor-input").value = "";
      runtime.chatComposer.resize();
      sendAdvisorMessage(msg);
    },
  });

  runtime.shortcutsCtrl = initShortcutsDialog({
    appShell: $("app-shell"),
    shortcuts: [
      { keys: ["Ctrl/Cmd+.", "a"], label: "Toggle AI Advisor" },
      { keys: ["1", "2", "3", "4"], label: "Switch tabs (Today, Days, Plan, Routine)" },
      { keys: ["n"], label: "Quick-add task" },
      { keys: ["p"], label: "Open Guided Plan" },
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
  for (const btn of document.querySelectorAll(".tab-btn")) {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  }
  window.addEventListener("hashchange", () => {
    readHash({ resetDefaults: true });
    switchTab(state.activeTab, { updateHash: false });
    renderDaysView();
  });

  // Offline Sync
  $("offline-sync-btn").addEventListener("click", () => flushOfflineQueue());
  window.addEventListener("online", () => flushOfflineQueue());
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && state.user) {
      flushOfflineQueue();
    }
  });

  // Today View Controls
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
  $("today-rebalance-btn").addEventListener("click", () => {
    openAdvisorWithPrompt(
      "Today is over my usable time budget. Suggest which tasks to move to tomorrow or Backlog so today fits comfortably.",
    );
  });
  $("today-start-plan-btn").addEventListener("click", () => switchTab("plan"));
  $("today-open-days-btn").addEventListener("click", () => switchTab("days"));

  // Quick-Add
  $("today-quick-add-form").addEventListener("submit", createQuickTask);
  for (const chip of document.querySelectorAll("[data-qa-mins]")) {
    chip.addEventListener("click", () => {
      state.quickAddMins = Number(chip.dataset.qaMins);
      for (const c of document.querySelectorAll("[data-qa-mins]")) {
        c.setAttribute("aria-pressed", String(c === chip));
      }
    });
  }
  for (const chip of document.querySelectorAll("[data-qa-tier]")) {
    chip.addEventListener("click", () => {
      state.quickAddTier = chip.dataset.qaTier;
      for (const c of document.querySelectorAll("[data-qa-tier]")) {
        c.setAttribute("aria-pressed", String(c === chip));
      }
    });
  }

  // Days Board Controls
  for (const btn of document.querySelectorAll("[data-board-span]")) {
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
  for (const pill of document.querySelectorAll("[data-plan-step]")) {
    pill.addEventListener("click", () => {
      const target = Number(pill.dataset.planStep);
      if (target <= state.plan.step || (target === 2 && state.plan.sessionId)) {
        state.plan.step = target;
        renderPlanView();
      }
    });
  }
  for (const btn of document.querySelectorAll("[data-horizon-days]")) {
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
  for (const chip of document.querySelectorAll("[data-dump-prompt]")) {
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

  // Routine & Profile
  $("preset-new-btn").addEventListener("click", () => openPresetDialog(null));
  $("profile-form").addEventListener("submit", saveProfileForm);

  // Task Modal
  $("task-dialog-form").addEventListener("submit", saveTaskDialog);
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
  for (const chip of document.querySelectorAll("[data-dd-mins]")) {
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
      showToast("Routine deleted.", { tone: "ok" });
    } catch (err) {
      showToast(err.message || "Could not delete routine.", { tone: "danger" });
    }
  });

  // Advisor Controls
  $("advisor-cancel-btn").addEventListener("click", async () => {
    if (state.advisorAbortController) state.advisorAbortController.abort();
    if (state.activeThreadId) {
      apiFetch(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}/cancel`, { method: "POST" }).catch(
        () => {},
      );
    }
  });
  $("chat-reset-btn").addEventListener("click", async () => {
    try {
      const created = await apiFetch("/api/advisor/threads", {
        method: "POST",
        body: { title: "New planning chat" },
      });
      state.advisorThreads.unshift(created.thread);
      state.activeThreadId = created.thread.id;
      renderAdvisorThread(created.thread);
      renderAdvisorThreadSelector();
    } catch (err) {
      showToast(err.message || "Could not start new chat.", { tone: "danger" });
    }
  });
  $("chat-thread-select").addEventListener("change", (e) => {
    if (e.target.value) loadAdvisorThread(e.target.value);
  });
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    const ok = await confirmDialog({
      title: "Delete chat thread?",
      message: "This removes the conversation history (your schedule tasks are untouched).",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    await apiFetch(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}`, { method: "DELETE" });
    state.activeThreadId = "";
    await ensureAdvisorThreadsLoaded();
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
    const tag = (document.activeElement?.tagName || "").toLowerCase();
    const inEditable =
      tag === "input" || tag === "textarea" || tag === "select" || document.activeElement?.isContentEditable;
    if (inEditable || e.metaKey || e.ctrlKey || e.altKey) return;

    if (e.key === "1") {
      switchTab("today");
    } else if (e.key === "2") {
      switchTab("days");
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
