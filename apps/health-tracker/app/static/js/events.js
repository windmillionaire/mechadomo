/* Health Tracker — Shortcuts, Navigation, Event Wiring & Lifecycle Rollover */

import {
  focusIfFinePointer,
  initChatComposer,
  initShortcutsDialog,
  purgeOnSignOut,
  renderLiveActivity,
  renderMarkdown,
  renderProposalCard,
  sanitizeStreamingProposals,
  scrollIntoViewSafe,
  showToast,
  swapPanel,
  syncPendingProposalPlaceholder,
} from "toolbox-ui";
import { clearPendingLogs, clearPendingShares, logQueue } from "../offline_queue.js";
import {
  createLiveTurnController,
  createNewThread,
  formatToolStepLabel,
  handleAdvisorSubmit,
  loadThreadDetail,
  loadThreads,
  openAdvisorWithPrompt,
  renderAdvisorMessages,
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
  scheduleUndoableDelete,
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
import { displayWeightToLb } from "./format.js";
import { wireModalForms } from "./modals/forms.js";
import { addAttachedFiles, clearAttachedFiles, drainPendingShares, handleOmniSubmit } from "./omni.js";
import { disablePushOnThisDevice, enablePushOnThisDevice, loadPushConfig, savePushPreferences } from "./push.js";
import { CM_PER_IN, VALID_DAYS, VALID_TABS, appHooks, state } from "./state.js";
import { renderLabsTable, setProfileDirty, updateProfileUnitLabels } from "./views/meds_labs.js";
import { renderTimeline } from "./views/timeline.js";
import { renderBpChart, renderSleepChart } from "./views/trends.js";

let shortcutsCtrl = null;

export function wireSharedShortcuts({ onTabIndex, focusSearch }) {
  shortcutsCtrl = initShortcutsDialog({
    dialog: $("shortcuts-dialog"),
    appShell: $("app-shell"),
    shortcuts: [
      { keys: ["Ctrl/⌘", ".", "or", "A"], description: "Toggle AI Health Advisor" },
      { keys: ["/"], description: "Focus Quick Omni-Log" },
      { keys: ["1", "–", "6"], description: "Switch section tabs" },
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
    if (/^[1-6]$/.test(e.key) && typeof onTabIndex === "function") {
      e.preventDefault();
      onTabIndex(Number(e.key) - 1);
    }
  });
}

export function switchTab(tabName, { syncHash = true, replaceHash = false } = {}) {
  const safeTab = VALID_TABS.includes(tabName) ? tabName : "today";
  state.activeTab = safeTab;
  let activeBtn = null;
  for (const btn of document.querySelectorAll('.tabs-bar [role="tab"]')) {
    const isSel = btn.dataset.tab === safeTab;
    btn.setAttribute("aria-selected", String(isSel));
    if (isSel) activeBtn = btn;
  }
  scrollIntoViewSafe(activeBtn, { block: "nearest", inline: "center" });
  swapPanel(document.querySelector(".workspace-main"), () => {
    for (const panel of document.querySelectorAll('[role="tabpanel"]')) {
      panel.hidden = panel.id !== `panel-${safeTab}`;
    }
  });
  if (syncHash) {
    writeHashState({ tab: state.activeTab, days: state.days }, { replace: replaceHash });
  }
  if (safeTab === "doctor" && state.user) {
    loadDoctorSummary();
  } else if (safeTab === "settings" && state.user) {
    loadPushConfig();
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

  const nextTab = VALID_TABS.includes(h.tab) ? h.tab : "today";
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
  initChatComposer({
    textarea: $("advisor-input"),
    form: $("advisor-form"),
    onTablePaste: (mdTable) => {
      const textarea = $("advisor-input");
      if (!textarea) return;
      const start = textarea.selectionStart ?? textarea.value.length;
      const end = textarea.selectionEnd ?? textarea.value.length;
      const prefix = start > 0 && !textarea.value.slice(0, start).endsWith("\n") ? "\n" : "";
      const insert = `${prefix}${mdTable}\n`;
      textarea.value = textarea.value.slice(0, start) + insert + textarea.value.slice(end);
      const pos = start + insert.length;
      textarea.selectionStart = textarea.selectionEnd = pos;
      textarea.dispatchEvent(new Event("input", { bubbles: true }));
      showToast("Formatted pasted table for AI Advisor", { tone: "accent" });
    },
  });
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
  window.addEventListener("hashchange", () => applyHashStateOnLoadOrChange({ loadData: true }));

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
    await disablePushOnThisDevice({ silent: true });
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
    state.user = null;
    logQueue.setUserScope(state.user?.id);
    state.suite = null;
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

  for (const btn of document.querySelectorAll('.tabs-bar [role="tab"]')) {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab, { syncHash: true, replaceHash: false }));
  }
  for (const btn of document.querySelectorAll("[data-jump-tab]")) {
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

  // Profile form (unit conversion, dirty guard, timezone detect, exports)
  $("profile-form").addEventListener("input", () => setProfileDirty(true));
  $("profile-form").addEventListener("change", (e) => {
    if (e.target.id === "prof-units") {
      const prev = state.profileFormUnits;
      updateProfileUnitLabels(e.target.value, { convertInputs: true, prevUnits: prev });
    }
    setProfileDirty(true);
  });
  $("detect-tz-btn")?.addEventListener("click", () => {
    const tz = detectClientTimezone();
    if (tz) {
      $("prof-tz").value = tz;
      setProfileDirty(true);
      showToast(`Pinned timezone to ${tz}`, { tone: "info" });
    } else {
      showToast("Could not detect browser timezone", { tone: "warm" });
    }
  });
  $("auto-tz-btn")?.addEventListener("click", () => {
    $("prof-tz").value = "";
    const tz = detectClientTimezone();
    $("prof-tz").placeholder = tz ? `Auto (${tz})` : "Auto (device timezone)";
    setProfileDirty(true);
    showToast(tz ? `Timezone set to Auto (${tz})` : "Timezone set to Auto (device)", { tone: "info" });
  });
  $("export-json-btn")?.addEventListener("click", () => downloadExport("json"));
  $("export-csv-btn")?.addEventListener("click", () => downloadExport("csv"));
  $("doctor-export-json-btn")?.addEventListener("click", () => downloadExport("json"));
  $("doctor-export-csv-btn")?.addEventListener("click", () => downloadExport("csv"));

  $("profile-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const numOrNull = (id) => ($(id).value.trim() ? Number($(id).value) : null);
    const units = $("prof-units").value || "us";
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
          units,
          timezone: $("prof-tz").value.trim(),
          target_weight_lb: targetWeightLb,
          target_sleep_hours: numOrNull("prof-target-sleep"),
          target_bp_sys: numOrNull("prof-target-bp"),
          target_bp_dia: numOrNull("prof-target-bp-dia"),
          goals_text: $("prof-goals").value.trim(),
          health_notes: $("prof-notes").value.trim(),
          doctor_questions: qs,
        }),
      });
      setProfileDirty(false);
      setText("profile-save-status", "Saved!");
      showToast("Health profile saved", { tone: "ok" });
      await loadAllData();
    } catch (err) {
      showToast(`Could not save profile: ${err.message}`, { tone: "danger" });
    }
  });

  // Doctor summary actions
  $("copy-doctor-md-btn").addEventListener("click", async () => {
    if (!state.doctorSummary?.markdown) return;
    const ok = await copyTextSafe(state.doctorSummary.markdown);
    if (ok) {
      $("copy-doctor-md-btn").textContent = "Copied!";
      announceToast("Copied doctor summary markdown", false);
      setTimeout(() => ($("copy-doctor-md-btn").textContent = "Copy Markdown"), 1500);
    }
  });
  $("print-doctor-btn").addEventListener("click", () => window.print());

  // Weekly Review zero-leak streaming & proposal CTA
  $("open-weekly-review-thread-btn")?.addEventListener("click", async () => {
    const tid = state.latestWeeklyReviewThreadId;
    if (!tid) return;
    setAdvisorOpen(true);
    state.activeThreadId = tid;
    await loadThreads();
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

  // Advisor controls (toggle/close wired inside wireAdvisorSplitPane; Enter/auto-grow wired by initChatComposer)
  $("chat-reset-btn").addEventListener("click", createNewThread);
  $("chat-thread-select").addEventListener("change", (e) => {
    state.activeThreadId = e.target.value;
    loadThreadDetail(state.activeThreadId);
  });
  $("chat-delete-thread-btn").addEventListener("click", () => {
    if (!state.activeThreadId || state.threads.length <= 1) return;
    const tid = state.activeThreadId;
    const deletedThread = state.threads.find((t) => t.id === tid);
    const prevThreads = [...state.threads];
    const prevMessages = [...state.activeMessages];
    const prevProposals = [...state.activeProposals];
    scheduleUndoableDelete({
      key: `thread:${tid}`,
      label: `thread "${deletedThread?.title || "Health Advisor"}"`,
      deleteUrl: `/api/advisor/threads/${tid}`,
      removeLocal: () => {
        state.threads = state.threads.filter((t) => t.id !== tid);
        const sel = $("chat-thread-select");
        sel.replaceChildren();
        for (const th of state.threads) {
          const opt = document.createElement("option");
          opt.value = th.id;
          opt.textContent = th.title || "Health Advisor";
          sel.append(opt);
        }
        state.activeThreadId = state.threads[0]?.id || "";
        sel.value = state.activeThreadId;
        $("chat-delete-thread-btn").hidden = state.threads.length <= 1;
        if (state.activeThreadId) {
          loadThreadDetail(state.activeThreadId).catch(() => {});
        }
      },
      restoreLocal: () => {
        state.threads = prevThreads;
        state.activeThreadId = tid;
        state.activeMessages = prevMessages;
        state.activeProposals = prevProposals;
        const sel = $("chat-thread-select");
        sel.replaceChildren();
        for (const th of state.threads) {
          const opt = document.createElement("option");
          opt.value = th.id;
          opt.textContent = th.title || "Health Advisor";
          sel.append(opt);
        }
        sel.value = state.activeThreadId;
        $("chat-delete-thread-btn").hidden = state.threads.length <= 1;
        renderAdvisorMessages();
      },
      onCommitted: () => loadThreads(),
    });
  });
  $("chat-cancel-btn").addEventListener("click", () =>
    apiJson("/api/advisor/cancel", { method: "POST" }).catch((err) =>
      showToast(`Cancel failed: ${err.message}`, { tone: "danger" }),
    ),
  );
  $("advisor-form").addEventListener("submit", handleAdvisorSubmit);
  $("evening-checkin-btn")?.addEventListener("click", () => startOrOpenDailyCheckin());
  $("advisor-checkin-btn")?.addEventListener("click", () => startOrOpenDailyCheckin());
  $("push-enable-btn")?.addEventListener("click", enablePushOnThisDevice);
  $("push-disable-btn")?.addEventListener("click", () => disablePushOnThisDevice());
  $("push-test-btn")?.addEventListener("click", () => appHooks.sendTestPushNotification());
  $("push-prefs-form")?.addEventListener("submit", savePushPreferences);
  $("push-evening-enabled")?.addEventListener("change", (e) => {
    const t = $("push-evening-time");
    if (t) t.disabled = !e.target.checked;
  });
  $("push-morning-enabled")?.addEventListener("change", (e) => {
    const t = $("push-morning-time");
    if (t) t.disabled = !e.target.checked;
  });
  for (const btn of document.querySelectorAll("[data-quick-prompt]")) {
    btn.addEventListener("click", () => openAdvisorWithPrompt(btn.dataset.quickPrompt));
  }
  $("ask-corrs-btn").addEventListener("click", () =>
    openAdvisorWithPrompt(
      "Run a Python correlation & lag analysis across my last 90 days of health logs (sleep, BP, weight, energy vs. caffeine, alcohol, sodium, meals, walks, and meds). Highlight the strongest actionable levers.",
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
