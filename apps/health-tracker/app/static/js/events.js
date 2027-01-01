/* Health Tracker — Shortcuts, Navigation, Event Wiring & Lifecycle Rollover */

import {
  focusIfFinePointer,
  initShortcutsDialog,
  printSection,
  purgeOnSignOut,
  renderLiveActivity,
  renderMarkdown,
  renderProposalCard,
  sanitizeStreamingProposals,
  scrollIntoViewSafe,
  showToast,
  swapPanel,
  syncPendingProposalPlaceholder,
  syncSampleBanner,
} from "toolbox-ui";
import { clearPendingLogs, clearPendingShares, logQueue } from "../offline_queue.js";
import {
  completeDailyCheckin,
  createLiveTurnController,
  formatToolStepLabel,
  loadThreadDetail,
  loadThreads,
  openAdvisorWithPrompt,
  openCheckinFollowupComposer,
  requestCheckinDayReview,
  setAdvisorOpen,
  startOrOpenDailyCheckin,
  streamSse,
  wireAdvisorSplitPane,
} from "./advisor.js";
import {
  apiJson,
  downloadExport,
  flushPendingDeletesNow,
  loadAllData,
  loadDoctorSummary,
  loadTimelineOnly,
  readHashState,
  writeHashState,
} from "./api.js";
import {
  $,
  announceToast,
  beginAppBusy,
  closeSuiteSwitcherPopover,
  confirmAction,
  copyTextSafe,
  detectClientTimezone,
  endAppBusy,
  isOmniBusy,
  isTypingTarget,
  localIsoDate,
  setButtonBusy,
  setOmniStatus,
  setText,
  syncSuiteMenu,
  syncTimezoneCookie,
  wireTablePaste,
} from "./dom.js";
import { currentProfile, displayWeightToLb } from "./format.js";
import { wireModalForms } from "./modals/forms.js";
import { addAttachedFiles, clearAttachedFiles, drainPendingShares, handleOmniSubmit } from "./omni.js";
import { disablePushOnThisDevice } from "./push.js";
import { CM_PER_IN, VALID_DAYS, VALID_TABS, appHooks, state } from "./state.js";
import { renderDoctorSummary, renderLabsTable, renderMedsLabsProfile, setProfileDirty } from "./views/meds_labs.js";
import { renderTimeline } from "./views/timeline.js";
import { renderBpChart, renderSleepChart, renderTrendsTab } from "./views/trends.js";

let shortcutsCtrl = null;

export function wireSharedShortcuts({ onTabIndex, focusSearch }) {
  shortcutsCtrl = initShortcutsDialog({
    dialog: $("shortcuts-dialog"),
    appShell: $("app-shell"),
    shortcuts: [
      { keys: ["Ctrl/⌘", ".", "or", "A"], description: "Toggle AI Health Advisor" },
      { keys: ["/"], description: "Focus Quick Omni-Log" },
      { keys: ["1", "–", "5"], description: "Switch section tabs" },
      { keys: [","], description: "Open Settings" },
      { keys: ["Esc"], description: "Close drawer, popover, or dialog" },
      { keys: ["?"], description: "Toggle shortcuts help" },
    ],
  });

  $("suite-menu")?.addEventListener("tb-shortcuts", () => shortcutsCtrl?.open());

  document.addEventListener("keydown", (e) => {
    if ($("app-shell")?.hidden) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (isTypingTarget(e.target)) return;
    if (document.querySelector("dialog:modal")) return;
    if (e.key === "/" && typeof focusSearch === "function") {
      e.preventDefault();
      focusSearch();
      return;
    }
    if (/^[1-5]$/.test(e.key) && typeof onTabIndex === "function") {
      e.preventDefault();
      onTabIndex(Number(e.key) - 1);
    }
  });
}

export function switchTab(tabName, { syncHash = true, replaceHash = false } = {}) {
  const jumpToDoctor = tabName === "doctor";
  const mappedTab = jumpToDoctor ? "labs" : tabName === "profile" ? "settings" : tabName;
  const safeTab = VALID_TABS.includes(mappedTab) ? mappedTab : "today";
  state.activeTab = safeTab;
  let activeBtn = null;
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll('.tabs-bar [role="tab"]'))) {
    const isSel = btn.dataset.tab === safeTab;
    btn.setAttribute("aria-selected", String(isSel));
    if (isSel) activeBtn = btn;
  }
  scrollIntoViewSafe(activeBtn, { block: "nearest", inline: "center" });
  swapPanel(/** @type {HTMLElement | null} */ (document.querySelector(".workspace-main")), () => {
    for (const panel of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll('[role="tabpanel"]'))) {
      panel.hidden = panel.id !== `panel-${safeTab}`;
    }
  });
  if (syncHash) {
    writeHashState({ tab: state.activeTab, days: state.days }, { replace: replaceHash });
  }
  if (safeTab === "labs" && state.user) {
    loadDoctorSummary();
  }
  if (jumpToDoctor) {
    state.labsSubView = "doctor";
    const labsPanel = $("panel-labs");
    if (labsPanel) labsPanel.dataset.labsSubview = "doctor";
    const labsToggle = $("labs-subview-toggle");
    if (labsToggle) {
      for (const b of labsToggle.querySelectorAll("button[data-labs-subview]")) {
        b.setAttribute("aria-pressed", String(b.dataset.labsSubview === "doctor"));
      }
    }
    const card = $("doctor-summary-card");
    if (card) scrollIntoViewSafe(card, { block: "start" });
  }
}

export function applyHashStateOnLoadOrChange({ loadData = false } = {}) {
  const h = readHashState();
  let savedDays = 30;
  try {
    const lsDays = Number(localStorage.getItem("health.days") || "");
    if (VALID_DAYS.has(lsDays)) savedDays = lsDays;
  } catch {
    /* ignore */
  }
  const hashDays = Number(h.days || "");
  const nextDays = VALID_DAYS.has(hashDays) ? hashDays : savedDays;
  const daysChanged = nextDays !== state.days;
  state.days = nextDays;
  const daysSel = $("days-select");
  if (daysSel) daysSel.value = String(state.days);

  const nextTab =
    h.tab === "doctor"
      ? "doctor"
      : h.tab === "profile"
        ? "profile"
        : VALID_TABS.includes(h.tab)
          ? h.tab
          : "today";
  switchTab(nextTab, { syncHash: false });
  if (h.checkin === "1") {
    writeHashState({ tab: "today", days: state.days }, { replace: true });
    if (state.user) {
      startOrOpenDailyCheckin().catch(() => {});
    } else {
      state.pendingAutoCheckin = true;
    }
  }
  if (loadData && daysChanged && state.user) {
    loadAllData();
  }
}

export function wireEvents() {
  state.advisorController = wireAdvisorSplitPane("health");
  wireTablePaste($("omni-input"), { label: "Omni-Log" });
  wireSharedShortcuts({
    onTabIndex: (idx) => {
      if (VALID_TABS[idx]) switchTab(VALID_TABS[idx], { syncHash: true, replaceHash: false });
    },
    focusSearch: () => {
      if (state.activeTab !== "today") switchTab("today", { syncHash: true, replaceHash: false });
      const omni = $("omni-input");
      if (omni) {
        focusIfFinePointer(omni, { force: true, preventScroll: true });
        scrollIntoViewSafe(omni, { block: "nearest" });
      }
    },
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
    applyHashStateOnLoadOrChange({ loadData: true });
  };
  window.addEventListener("popstate", onHistoryNav);
  window.addEventListener("hashchange", onHistoryNav);

  $("dev-login-btn").addEventListener("click", async () => {
    try {
      await apiJson("/api/auth/dev-login", { method: "POST", body: JSON.stringify({}) });
      await appHooks.checkAuthAndBoot();
    } catch (err) {
      showToast(`Login failed: ${err.message}`, { tone: "danger" });
    }
  });

  const handleLogout = async () => {
    closeSuiteSwitcherPopover();
    await flushPendingDeletesNow();
    if (!state.user?.is_sample_workspace) {
      await disablePushOnThisDevice({ silent: true });
    }
    try {
      await apiJson("/api/auth/logout", { method: "POST" });
    } catch {
      /* ignore */
    }
    await purgeOnSignOut({
      queue: { clear: clearPendingLogs },
      dataCachePrefix: "health-tracker-",
    });
    clearPendingShares().catch(() => {});
    syncSampleBanner(null);
    state.user = null;
    logQueue.setUserScope(state.user?.id);
    state.suite = null;
    state.sampleWorkspace = null;
    syncSuiteMenu(null, null);
    appHooks.showAuthGate();
    $("dev-login-wrap").hidden = !state.config.dev_bypass_enabled;
    appHooks.initGoogleSignIn();
  };
  $("suite-menu")?.addEventListener("tb-logout", handleLogout);

  $("days-select").addEventListener("change", (e) => {
    const val = Number(e.target.value) || 30;
    state.days = VALID_DAYS.has(val) ? val : 30;
    try {
      localStorage.setItem("health.days", String(state.days));
    } catch {
      /* ignore */
    }
    writeHashState({ tab: state.activeTab, days: state.days }, { replace: true });
    loadAllData();
  });

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll('.tabs-bar [role="tab"]'))) {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab, { syncHash: true, replaceHash: false }));
  }
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-jump-tab]"))) {
    btn.addEventListener("click", () => switchTab(btn.dataset.jumpTab, { syncHash: true, replaceHash: false }));
  }

  $("seed-demo-btn").addEventListener("click", async () => {
    const seedBtn = $("seed-demo-btn");
    const busyTok = beginAppBusy("Loading sample dataset", { immediate: true });
    setButtonBusy(seedBtn, true, "Loading sample data…");
    try {
      await apiJson("/api/sample/seed", { method: "POST" });
      showToast("Loaded 35-day sample dataset", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not load sample data: ${err.message}`, { tone: "danger" });
    } finally {
      setButtonBusy(seedBtn, false);
      endAppBusy(busyTok);
    }
  });

  $("clear-sample-btn").addEventListener("click", async () => {
    const confirmed = await confirmAction({
      title: "Clear sample data?",
      body: "This removes the 35-day sample entries, vitals, medications, labs, and sample habits. Any real health logs you added will be preserved.",
      confirmLabel: "Clear Sample Data",
      cancelLabel: "Cancel",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await apiJson("/api/sample/clear", { method: "POST" });
      showToast("Sample data cleared", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not clear sample data: ${err.message}`, { tone: "danger" });
    }
  });

  $("sync-queue-btn").addEventListener("click", () => appHooks.flushOfflineQueue(false));
  window.addEventListener("online", () => appHooks.flushOfflineQueue(true));

  // Omni-Log form + screenshot paste & picker
  $("omni-form").addEventListener("submit", handleOmniSubmit);
  $("omni-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
      if (e.isComposing || e.keyCode === 229 || isOmniBusy()) return;
      e.preventDefault();
      $("omni-form").requestSubmit();
    }
  });
  $("omni-pick-file-btn").addEventListener("click", () => $("omni-file-input").click());
  $("omni-file-input").addEventListener("change", (e) => {
    const added = addAttachedFiles(e.target.files);
    e.target.value = "";
    if (added > 0) {
      setOmniStatus(
        `Attached ${state.attachedFiles.length} file${state.attachedFiles.length === 1 ? "" : "s"} — click Log Entry to extract.`,
      );
    }
  });
  $("omni-clear-file-btn").addEventListener("click", clearAttachedFiles);

  // Drag-and-drop for lab PDFs & screenshots onto the Omni-Log card (supports multiple files)
  const omniCard = $("omni-form").closest(".omni-card");
  if (omniCard) {
    omniCard.addEventListener("dragover", (e) => {
      e.preventDefault();
      omniCard.classList.add("is-dragover");
    });
    omniCard.addEventListener("dragleave", (e) => {
      if (!omniCard.contains(e.relatedTarget)) {
        omniCard.classList.remove("is-dragover");
      }
    });
    omniCard.addEventListener("drop", (e) => {
      e.preventDefault();
      omniCard.classList.remove("is-dragover");
      const added = addAttachedFiles(e.dataTransfer?.files);
      if (added > 0) {
        setOmniStatus(
          `Attached ${state.attachedFiles.length} file${state.attachedFiles.length === 1 ? "" : "s"} — click Log Entry to extract.`,
        );
      }
    });
  }

  // Global clipboard paste: routes pasted images/PDFs to any open Autofill modal, else to Omni-Log
  document.addEventListener("paste", (e) => {
    if (e.defaultPrevented || $("app-shell")?.hidden) return;
    const items = Array.from(e.clipboardData?.items || []);
    const files = [];
    for (const item of items) {
      if (item.kind === "file" && (item.type.startsWith("image/") || item.type === "application/pdf")) {
        const f = item.getAsFile();
        if (f) files.push(f);
      }
    }
    if (!files.length) return;

    if (document.querySelector("dialog:modal")) return;
    if (state.activeTab !== "today") return;

    e.preventDefault();
    const added = addAttachedFiles(files);
    if (added > 0) {
      setOmniStatus(
        `Pasted ${added} file${added === 1 ? "" : "s"} (${state.attachedFiles.length} queued)! Click Log Entry to extract metrics.`,
      );
    }
  });

  // Timeline filters, search, date range & pagination
  $("timeline-filters").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-filter]");
    if (!btn) return;
    state.timelineFilter = btn.dataset.filter;
    state.timelineVisible = 60;
    for (const b of $("timeline-filters").querySelectorAll("button")) {
      b.setAttribute("aria-pressed", String(b === btn));
    }
    renderTimeline();
  });

  let timelineSearchTimer = null;
  $("timeline-search")?.addEventListener("input", (e) => {
    state.timelineSearch = e.target.value || "";
    state.timelineVisible = 60;
    window.clearTimeout(timelineSearchTimer);
    timelineSearchTimer = window.setTimeout(() => loadTimelineOnly(), 240);
  });
  $("timeline-dates-toggle")?.addEventListener("click", () => {
    state.timelineDatesOpen = !state.timelineDatesOpen;
    const controlsEl = $("timeline-controls");
    const toggleBtn = $("timeline-dates-toggle");
    const open = state.timelineDatesOpen || Boolean(state.timelineStart || state.timelineEnd);
    if (controlsEl) controlsEl.dataset.datesOpen = String(open);
    if (toggleBtn) toggleBtn.setAttribute("aria-expanded", String(open));
  });
  $("timeline-start")?.addEventListener("change", (e) => {
    state.timelineStart = e.target.value || "";
    state.timelineVisible = 60;
    loadTimelineOnly();
  });
  $("timeline-end")?.addEventListener("change", (e) => {
    state.timelineEnd = e.target.value || "";
    state.timelineVisible = 60;
    loadTimelineOnly();
  });
  $("timeline-clear-filters-btn")?.addEventListener("click", () => {
    state.timelineSearch = "";
    state.timelineStart = "";
    state.timelineEnd = "";
    state.timelineDatesOpen = false;
    state.timelineVisible = 60;
    if ($("timeline-search")) $("timeline-search").value = "";
    if ($("timeline-start")) $("timeline-start").value = "";
    if ($("timeline-end")) $("timeline-end").value = "";
    loadTimelineOnly();
  });
  $("timeline-load-more-btn")?.addEventListener("click", async () => {
    state.timelineVisible += 60;
    if (
      state.timelineVisible >= state.timelineLimit - 30 &&
      (state.entries.length >= state.timelineLimit || state.vitals.length >= state.timelineLimit) &&
      state.timelineLimit < 1000
    ) {
      state.timelineLimit = Math.min(1000, state.timelineLimit + 200);
      await loadTimelineOnly();
    } else {
      renderTimeline();
    }
  });

  // Modal forms, autofill controllers & lab PDF upload
  wireModalForms();

  // Trends & Labs mobile sub-view segmented toggles
  $("trends-subview-toggle")?.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-trends-subview]");
    if (!btn) return;
    const nextView = btn.dataset.trendsSubview || "charts";
    state.trendsSubView = nextView;
    const panel = $("panel-trends");
    if (panel) panel.dataset.trendsSubview = nextView;
    for (const b of $("trends-subview-toggle").querySelectorAll("button[data-trends-subview]")) {
      b.setAttribute("aria-pressed", String(b === btn));
    }
  });
  $("labs-subview-toggle")?.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-labs-subview]");
    if (!btn) return;
    const nextView = btn.dataset.labsSubview || "biomarkers";
    state.labsSubView = nextView;
    const panel = $("panel-labs");
    if (panel) panel.dataset.labsSubview = nextView;
    for (const b of $("labs-subview-toggle").querySelectorAll("button[data-labs-subview]")) {
      b.setAttribute("aria-pressed", String(b === btn));
    }
    if (nextView === "doctor" && state.user && !state.doctorSummary) {
      loadDoctorSummary();
    }
  });

  // Light-dismiss open overflow/export <details> menus on outside click or Escape
  document.addEventListener("click", (e) => {
    const target = e.target instanceof Node ? e.target : null;
    for (const menu of document.querySelectorAll("details.med-overflow-menu[open], details.doctor-export-menu[open]")) {
      if (!target || !menu.contains(target)) {
        menu.removeAttribute("open");
      }
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    for (const menu of document.querySelectorAll("details.med-overflow-menu[open], details.doctor-export-menu[open]")) {
      menu.removeAttribute("open");
    }
  });

  // Regimen Trial Ledger filter chips & Flowsheet clear control
  $("meds-kind-filters")?.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-med-filter]");
    if (!btn) return;
    state.medsFilter = btn.dataset.medFilter || "all";
    for (const b of $("meds-kind-filters").querySelectorAll("button[data-med-filter]")) {
      b.setAttribute("aria-pressed", String(b === btn));
    }
    renderMedsLabsProfile(currentProfile());
  });
  $("flowsheet-clear-btn")?.addEventListener("click", () => {
    state.selectedBandId = "";
    if (state.dashboard) renderTrendsTab(state.dashboard);
  });

  // Labs filters & Trends chart mode toggles (H2 BP All|AM|PM & H6 Sleep Duration|Quality & Recovery)
  $("labs-search")?.addEventListener("input", (e) => {
    state.labsSearch = e.target.value || "";
    renderLabsTable();
  });
  $("labs-latest-toggle")?.addEventListener("click", (e) => {
    state.labsLatestOnly = !state.labsLatestOnly;
    e.currentTarget.setAttribute("aria-pressed", String(state.labsLatestOnly));
    renderLabsTable();
  });
  $("labs-abnormal-toggle")?.addEventListener("click", (e) => {
    state.labsAbnormalOnly = !state.labsAbnormalOnly;
    e.currentTarget.setAttribute("aria-pressed", String(state.labsAbnormalOnly));
    renderLabsTable();
  });

  $("bp-chart-mode")?.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-bp-mode]");
    if (!btn) return;
    state.bpChartMode = btn.dataset.bpMode || "all";
    for (const b of $("bp-chart-mode").querySelectorAll("button")) {
      b.setAttribute("aria-pressed", String(b === btn));
    }
    if (state.dashboard) renderBpChart(state.dashboard);
  });
  $("sleep-chart-mode")?.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-sleep-mode]");
    if (!btn) return;
    state.sleepChartMode = btn.dataset.sleepMode || "duration";
    for (const b of $("sleep-chart-mode").querySelectorAll("button")) {
      b.setAttribute("aria-pressed", String(b === btn));
    }
    if (state.dashboard) renderSleepChart(state.dashboard);
  });

  // Profile form (biometrics, clinical targets & doctor questions)
  $("profile-form").addEventListener("input", () => setProfileDirty(true));
  $("profile-form").addEventListener("change", () => setProfileDirty(true));
  $("doctor-export-json-btn")?.addEventListener("click", () => downloadExport("json"));
  $("doctor-export-csv-btn")?.addEventListener("click", () => downloadExport("csv"));

  $("profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const numOrNull = (id) => ($(id).value.trim() ? Number($(id).value) : null);
    const units = state.suitePrefs?.units || state.profileFormUnits || "us";
    const rawHeight = numOrNull("prof-height");
    const heightIn =
      rawHeight != null ? (units === "metric" ? Number((rawHeight / CM_PER_IN).toFixed(1)) : rawHeight) : null;
    const rawTargetW = numOrNull("prof-target-weight");
    const targetWeightLb = displayWeightToLb(rawTargetW, units);
    const qs = $("prof-doc-q")
      .value.split("\n")
      .map((s) => s.trim())
      .filter(Boolean);
    try {
      await apiJson("/api/profile", {
        method: "PUT",
        body: JSON.stringify({
          age: numOrNull("prof-age"),
          sex: $("prof-sex").value.trim(),
          height_in: heightIn,
          target_weight_lb: targetWeightLb,
          target_sleep_hours: numOrNull("prof-target-sleep"),
          target_bp_sys: numOrNull("prof-target-bp"),
          target_bp_dia: numOrNull("prof-target-bp-dia"),
          goals_text: $("prof-goals").value.trim(),
          doctor_questions: qs,
        }),
      });
      setProfileDirty(false);
      setText("profile-save-status", "Saved.");
      showToast("Health profile saved", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not save profile: ${err.message}`, { tone: "danger" });
    }
  });

  // Doctor Visit Summary & Visual Flowsheet controls (inside Labs tab)
  $("doctor-view-mode")?.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-doctor-mode]");
    if (!btn) return;
    state.doctorViewMode = btn.dataset.doctorMode === "text" ? "text" : "visual";
    for (const b of $("doctor-view-mode").querySelectorAll("button[data-doctor-mode]")) {
      b.setAttribute("aria-pressed", String(b === btn));
    }
    renderDoctorSummary(state.doctorSummary);
  });
  $("doctor-days-select")?.addEventListener("change", (e) => {
    state.doctorDays = Number(e.target.value) || 90;
    state.doctorScrubDate = "";
    if (state.user) loadDoctorSummary();
  });
  $("doctor-labs-select")?.addEventListener("change", (e) => {
    state.doctorLabsMode = e.target.value || "none";
    const mobileSel = $("doctor-labs-mobile-select");
    if (mobileSel) mobileSel.value = state.doctorLabsMode;
    if (state.user) loadDoctorSummary();
  });
  $("doctor-labs-mobile-select")?.addEventListener("change", (e) => {
    state.doctorLabsMode = e.target.value || "none";
    const desktopSel = $("doctor-labs-select");
    if (desktopSel) desktopSel.value = state.doctorLabsMode;
    $("doctor-export-menu")?.removeAttribute("open");
    if (state.user) loadDoctorSummary();
  });
  $("doctor-export-menu")?.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-doctor-export]");
    if (!btn) return;
    $("doctor-export-menu")?.removeAttribute("open");
    const kind = btn.dataset.doctorExport;
    if (kind === "print") $("print-doctor-btn")?.click();
    else if (kind === "json") downloadExport("json");
    else if (kind === "csv") downloadExport("csv");
  });
  $("copy-doctor-md-btn").addEventListener("click", async () => {
    if (!state.doctorSummary?.markdown) return;
    const ok = await copyTextSafe(state.doctorSummary.markdown);
    if (ok) {
      const btn = $("copy-doctor-md-btn");
      const fullSpan = btn.querySelector(".label-full");
      const shortSpan = btn.querySelector(".label-short");
      if (fullSpan) fullSpan.textContent = "Copied!";
      if (shortSpan) shortSpan.textContent = "Copied!";
      if (!fullSpan && !shortSpan) btn.textContent = "Copied!";
      announceToast("Copied doctor summary markdown", false);
      setTimeout(() => {
        if (fullSpan) fullSpan.textContent = "Copy Markdown";
        if (shortSpan) shortSpan.textContent = "Copy Brief";
        if (!fullSpan && !shortSpan) btn.textContent = "Copy Markdown";
      }, 1500);
    }
  });
  $("print-doctor-btn").addEventListener("click", async () => {
    if (!state.doctorSummary && state.user) {
      await loadDoctorSummary();
    }
    const doc = state.doctorSummary;
    const printTitle = doc
      ? `Clinical Flowsheet & Health Summary — Last ${doc.days} Days (${doc.window_start} to ${doc.window_end})`
      : "Personal Health Summary";
    printSection("#doctor-summary-body", { title: printTitle });
  });

  // Weekly Review zero-leak streaming & proposal CTA
  $("open-weekly-review-thread-btn")?.addEventListener("click", async () => {
    const tid = state.latestWeeklyReviewThreadId;
    if (!tid) return;
    setAdvisorOpen(true);
    await loadThreads();
    await loadThreadDetail(tid);
  });

  $("generate-weekly-review-btn").addEventListener("click", async () => {
    const btn = $("generate-weekly-review-btn");
    const wrap = $("weekly-review-live-wrap");
    const actEl = $("weekly-review-activity");
    const live = $("weekly-review-live");
    const pendingEl = $("weekly-review-pending-proposals");
    const ctaEl = $("weekly-review-proposal-cta");
    btn.disabled = true;
    wrap.hidden = false;
    ctaEl.hidden = true;
    pendingEl.replaceChildren();
    live.replaceChildren();
    state.latestWeeklyReviewThreadId = "";

    const startedAt = performance.now();
    let lastActLabel = "Generating Weekly Health Review...";
    let actCtrl = renderLiveActivity(actEl, { text: lastActLabel, startedAt, active: true });

    let rawContent = "";
    let serverProposalState = { count: 0, titles: [] };
    let finalReviewMd = null;
    let finalProposalCount = 0;
    let finalThreadId = "";
    let reviewError = "";

    const renderReviewLive = () => {
      if (reviewError) {
        actCtrl.stop();
        renderLiveActivity(actEl, { active: false });
        renderMarkdown(live, `**Error:** ${reviewError}`);
        syncPendingProposalPlaceholder(pendingEl, { buildingProposal: false });
        return;
      }
      const sanitized = sanitizeStreamingProposals(rawContent, "health-proposal", { isFinal: false });
      const totalPending = Math.max(sanitized.pendingCount, serverProposalState.count);
      const mergedTitles = sanitized.titles.length ? sanitized.titles : serverProposalState.titles;
      const isBuilding = sanitized.buildingProposal || totalPending > 0;
      const nextActLabel = isBuilding
        ? "Preparing 1-click proposal..."
        : sanitized.text
          ? "Writing Weekly Health Review..."
          : "Generating Weekly Health Review...";
      if (nextActLabel !== lastActLabel) {
        lastActLabel = nextActLabel;
        actCtrl = renderLiveActivity(actEl, { text: nextActLabel, startedAt, active: true });
      }
      if (sanitized.text) {
        renderMarkdown(live, sanitized.text);
      } else {
        live.replaceChildren();
      }
      syncPendingProposalPlaceholder(pendingEl, {
        buildingProposal: isBuilding,
        pendingCount: isBuilding ? Math.max(1, totalPending) : 0,
        titles: mergedTitles,
      });
    };

    const liveCtrl = createLiveTurnController(renderReviewLive);

    try {
      await streamSse("/api/weekly-reviews/generate", { method: "POST" }, (ev) => {
        if (ev.type === "delta") {
          rawContent = ev.content || "";
          liveCtrl.scheduleRender();
        } else if (ev.type === "proposal_building") {
          if (ev.building === false || Number(ev.count || 0) <= 0) {
            serverProposalState = { count: 0, titles: [] };
          } else {
            serverProposalState = {
              count: Number(ev.count || 1),
              titles: Array.isArray(ev.titles) ? ev.titles : [],
            };
          }
          liveCtrl.scheduleRender();
        } else if (ev.type === "step") {
          const stepLabel = formatToolStepLabel(ev.step);
          if (stepLabel !== lastActLabel) {
            lastActLabel = stepLabel;
            actCtrl = renderLiveActivity(actEl, { text: stepLabel, startedAt, active: true });
          }
        } else if (ev.type === "error") {
          reviewError = ev.error || "Failed to generate weekly review.";
          renderReviewLive();
        } else if (ev.type === "done") {
          finalReviewMd = ev.review?.content ?? rawContent;
          finalProposalCount = Array.isArray(ev.proposals) ? ev.proposals.length : 0;
          finalThreadId = String(ev.proposal_thread_id || "");
        }
      });

      liveCtrl.finish();
      actCtrl.stop();
      if (!reviewError && finalReviewMd !== null) {
        renderLiveActivity(actEl, { active: false });
        syncPendingProposalPlaceholder(pendingEl, { buildingProposal: false });
        const finalClean = sanitizeStreamingProposals(finalReviewMd, "health-proposal", { isFinal: true });
        renderMarkdown(live, finalClean.text);
        if (finalClean.malformedBlocks.length) {
          for (const rawBlock of finalClean.malformedBlocks) {
            pendingEl.append(renderProposalCard({ state: "malformed", malformedRaw: rawBlock }));
          }
        }
        if (finalProposalCount > 0 && finalThreadId) {
          state.latestWeeklyReviewThreadId = finalThreadId;
          setText(
            "weekly-review-proposal-note",
            `${finalProposalCount} 1-click proposal${finalProposalCount === 1 ? "" : "s"} saved to AI Health Advisor.`,
          );
          ctaEl.hidden = false;
        }
      }
      await loadAllData();
      await loadThreads();
    } catch (err) {
      liveCtrl.finish();
      actCtrl.stop();
      reviewError = err.message;
      renderReviewLive();
    } finally {
      liveCtrl.finish();
      actCtrl.stop();
      btn.disabled = false;
    }
  });

  // Advisor composer, threads, proposals & [data-quick-prompt] are wired by createAdvisorController
  $("evening-checkin-btn")?.addEventListener("click", () => startOrOpenDailyCheckin());
  $("advisor-checkin-btn")?.addEventListener("click", () => startOrOpenDailyCheckin());
  $("checkin-followup-btn")?.addEventListener("click", () => openCheckinFollowupComposer());
  $("checkin-review-btn")?.addEventListener("click", () => requestCheckinDayReview());
  $("checkin-done-btn")?.addEventListener("click", () => completeDailyCheckin());
  $("ask-corrs-btn").addEventListener("click", () =>
    openAdvisorWithPrompt(
      "Run a Python correlation & lag analysis across my last 90 days of health logs (sleep, BP, weight, HRV vs. caffeine, alcohol, sodium, meals, walks, and meds). Highlight the strongest actionable levers.",
    ),
  );
}

let _lastSeenLocalDate = localIsoDate();
let _lastSeenTz = detectClientTimezone();

export function handleLifecycleRollover() {
  if (document.visibilityState && document.visibilityState !== "visible") return;
  const nowTz = syncTimezoneCookie();
  const nowDate = localIsoDate();
  if (nowTz !== _lastSeenTz || nowDate !== _lastSeenLocalDate) {
    _lastSeenTz = nowTz;
    _lastSeenLocalDate = nowDate;
    if (state.user) {
      loadAllData().catch(() => {});
    }
  }
  if (state.user) {
    drainPendingShares({ mode: "online" }).catch(() => {});
  } else if (!$("app-shell").hidden) {
    drainPendingShares({ mode: "offline" }).catch(() => {});
  }
}
