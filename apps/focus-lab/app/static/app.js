import {
  commitTransition,
  flushPendingUndoCommits,
  initSettingsModal,
  initToolboxTimezone,
  preserveViewportState,
  scrollIntoViewSafe,
  swapPanel,
} from "toolbox-ui";
import {
  loadAdvisorThreads,
  openAdvisorWithPrompt,
  setAdvisorOpenSafe,
  wireAdvisorEvents,
} from "./js/advisor.js";
import { apiJson } from "./js/api.js";
import {
  checkAuthAndBoot,
  mountGoogleSignIn,
  showAuthGate,
  wireAuthEvents,
} from "./js/auth.js";
import { $, setCountPill, showToast, wireDialogs, wireFocusShortcuts } from "./js/dom.js";
import {
  ALL_PANELS,
  TAB_ORDER,
  VALID_WINDOWS,
  detectClientTimezone,
  localDateIso,
  normalizeFacetConfig,
  syncTimezoneCookie,
} from "./js/format.js";
import {
  openAddMedDialog,
  openCreateExperimentDialog,
  openCreateHabitDialog,
  openEditExperimentDialog,
  openEditMedDialog,
  openEditPulseDialog,
  openReminderDialog,
  openVerdictDialog,
  wireModalEvents,
} from "./js/modals/dialogs.js";
import {
  buildPendingCheckinMap,
  flushOfflineQueue,
  offlineQueue,
  updateOfflineBadge,
} from "./js/offline.js";
import {
  actions,
  applyFacetConfigToDom,
  refs,
  state,
} from "./js/state.js";
import {
  dealLabCards,
  loadFullCatalog,
  renderExperimentsList,
  renderHabitsTab,
  renderLabActiveExperiments,
  renderRotateReady,
  wireExperimentsEvents,
} from "./js/views/experiments.js";
import {
  cancelArcBackfill,
  openBackfillForHour,
  openDailyCheckinDialog,
  quickLogMedEvent,
  renderDailyCheckinButton,
  renderLogTab,
  setPulseNoteOpen,
  syncPulseFormUi,
  toggleExperimentCheckin,
  wireLogCaptureEvents,
} from "./js/views/log_capture.js";
import {
  clearTimelineFilters,
  drillDownTimelineFromPatterns,
  hasActiveTimelineFilters,
  jumpToDateOnLog,
  renderDayArc,
  renderTodayMoments,
  wireLogTimelineEvents,
} from "./js/views/log_timeline.js";
import { renderPulseMedControls, stopDoseRefreshTimer } from "./js/views/med_controls.js";
import {
  loadDoctorSummary,
  renderPatternsTab,
  wirePatternsEvents,
} from "./js/views/patterns.js";
import { renderSetupTab, wireSetupEvents } from "./js/views/setup.js";

// ── Offline Queue Scope & Ownership ──────────────────────────────────────────

function syncUserScope() {
  offlineQueue.setUserScope(state.user?.id);
}

function queueOwnerHeaders(owner = state.user?.id || "") {
  return { "X-Toolbox-Queue-Owner": owner };
}

// ── URL Hash State (§5.5) ────────────────────────────────────────────────────

function readHashState() {
  const raw = window.location.hash.replace(/^#/, "");
  const out = {};
  if (!raw) return out;
  for (const [k, v] of new URLSearchParams(raw).entries()) {
    if (v !== "") out[k] = v;
  }
  return out;
}

function writeHashState(nextState, { replace = true } = {}) {
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(nextState || {})) {
    if (v !== undefined && v !== null && String(v).trim() !== "") {
      params.set(k, String(v).trim());
    }
  }
  const encoded = params.toString();
  const target = encoded ? `#${encoded}` : window.location.pathname + window.location.search;
  if (window.location.hash === (encoded ? `#${encoded}` : "")) return;
  if (replace) {
    history.replaceState(null, "", target);
  } else {
    history.pushState(null, "", target);
  }
}

function syncViewHash({ replace = true } = {}) {
  writeHashState({ tab: state.activeTab, days: state.windowDays }, { replace });
}

function syncWindowSelects(daysVal) {
  const str = String(daysVal);
  const topSel = $("days-select");
  if (topSel) topSel.value = str;
  for (const el of /** @type {NodeListOf<HTMLSelectElement>} */ (document.querySelectorAll(".window-days-mirror"))) {
    el.value = str;
  }
}

function restoreInitialViewPrefs() {
  const hash = readHashState();
  const hashDays = Number(hash.days);
  let savedDays = 30;
  try {
    savedDays = Number(localStorage.getItem("focus.windowDays") || "30");
  } catch {
    savedDays = 30;
  }
  const chosenDays = VALID_WINDOWS.has(hashDays)
    ? hashDays
    : VALID_WINDOWS.has(savedDays)
      ? savedDays
      : 30;
  state.windowDays = chosenDays;
  syncWindowSelects(chosenDays);

  if (hash.tab && ALL_PANELS.includes(hash.tab)) {
    state.activeTab = hash.tab;
  }
  if (hash.checkin === "1") {
    state.activeTab = "log";
    state.pendingOpenCheckin = true;
  }
}

function applyFromHash() {
  const hash = readHashState();
  const nextDays = Number(hash.days);
  let daysChanged = false;
  if (VALID_WINDOWS.has(nextDays) && nextDays !== state.windowDays) {
    state.windowDays = nextDays;
    syncWindowSelects(nextDays);
    try { localStorage.setItem("focus.windowDays", String(nextDays)); } catch { /* ignore */ }
    daysChanged = true;
  }
  const wantsCheckin = hash.checkin === "1";
  const nextTab = wantsCheckin ? "log" : hash.tab && ALL_PANELS.includes(hash.tab) ? hash.tab : "log";
  if (nextTab !== state.activeTab) {
    switchTab(nextTab, "", { syncHash: false });
  }
  if (wantsCheckin) {
    if (state.dashboard && !daysChanged) {
      syncViewHash({ replace: true });
      openDailyCheckinDialog();
    } else {
      state.pendingOpenCheckin = true;
    }
  }
  if (daysChanged && state.user) {
    loadDashboard();
  }
}

// ── 5-Tab Navigation & Dashboard Coordinator ─────────────────────────────────

function updateTabBadges() {
  const exps = state.dashboard?.analytics?.experiments || [];
  const todayIso = localDateIso();
  const pendingCheckins = buildPendingCheckinMap();
  let expAttentionCount = 0;
  for (const e of exps) {
    const needsReview = Boolean(e.ready_for_verdict || e.rotate_ready);
    let needsTodayCheckin = false;
    if (e.status === "active") {
      const queued = pendingCheckins.get(`${e.id}:${todayIso}`);
      const effectiveStatus =
        queued !== undefined ? (queued === "clear" ? "" : queued) : e.today_status;
      needsTodayCheckin = !effectiveStatus;
    }
    if (needsReview || needsTodayCheckin) {
      expAttentionCount += 1;
    }
  }
  const revEl = $("badge-review");
  if (revEl) {
    setCountPill(revEl, expAttentionCount);
    revEl.hidden = expAttentionCount === 0;
  }

  const sugCount = state.tagSuggestions.length;
  const sugEl = $("badge-suggestions");
  if (sugEl) {
    setCountPill(sugEl, sugCount);
    sugEl.hidden = sugCount === 0;
  }
}

function switchTab(tabName, focusScrollTargetId = "", { syncHash = true } = {}) {
  const mapped = tabName === "customize" ? "setup" : tabName;
  const next = ALL_PANELS.includes(mapped) ? mapped : "log";
  const changed = next !== state.activeTab;
  state.activeTab = next;
  if (syncHash) {
    syncViewHash({ replace: !changed });
  }
  const highlightedTab = next === "doctor" ? (state.doctorReturnTab === "setup" ? "setup" : "patterns") : next;
  const tabs = /** @type {HTMLElement[]} */ ([...document.querySelectorAll('.tabs-bar [role="tab"]')]);
  for (const tab of tabs) {
    const selected = tab.dataset.tab === highlightedTab;
    tab.setAttribute("aria-selected", String(selected));
    tab.tabIndex = selected ? 0 : -1;
    if (selected) {
      scrollIntoViewSafe(tab, { block: "nearest", inline: "nearest" });
    }
  }
  swapPanel(/** @type {HTMLElement | null} */ (document.querySelector(".workspace-main")), () => {
    for (const panel of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll('[role="tabpanel"]'))) {
      panel.hidden = panel.id !== `panel-${next}`;
    }
  });
  if (next === "lab") {
    renderLabActiveExperiments();
    renderExperimentsList();
    renderRotateReady();
    if (!state.labDealt.length) dealLabCards(false);
  } else if (next === "habits") {
    renderHabitsTab();
  } else if (next === "patterns") {
    renderPatternsTab();
  } else if (next === "setup") {
    renderSetupTab();
    if (focusScrollTargetId) {
      const target = $(focusScrollTargetId);
      if (target) scrollIntoViewSafe(target, { behavior: "smooth", block: "start" });
    }
  } else if (next === "doctor") {
    loadDoctorSummary();
  }
}

function openDoctorFrom(sourceTab = "patterns") {
  state.doctorReturnTab = sourceTab === "setup" ? "setup" : "patterns";
  const lbl = $("doctor-back-label");
  if (lbl) {
    lbl.textContent = state.doctorReturnTab === "setup" ? "Back to Customize" : "Back to Patterns";
  }
  switchTab("doctor");
}

async function loadDashboard() {
  const d = state.selectedDate;
  const medParam = state.patternsMedId
    ? `&med_id=${encodeURIComponent(state.patternsMedId)}`
    : "";
  try {
    const data = await apiJson(
      `/api/dashboard?today=${encodeURIComponent(d)}&window_days=${state.windowDays}${medParam}`,
    );
    state.dashboard = data;
    state.offlineMode = false;
    if (data.facet_config) state.facetConfig = normalizeFacetConfig(data.facet_config);
    if (Array.isArray(data.user_tags)) state.userTags = data.user_tags;
    state.tagSuggestions = Array.isArray(data.tag_suggestions) ? data.tag_suggestions : [];
    state.recentActivities = Array.isArray(data.recent_activities) ? data.recent_activities : [];
    state.hasHiddenDefaults = Boolean(data.has_hidden_defaults);
    state.medications = Array.isArray(data.medications) ? data.medications : [];
    state.medicationChanges = Array.isArray(data.medication_changes) ? data.medication_changes : [];
    state.captureStamps = Array.isArray(data.capture_stamps) ? data.capture_stamps : [];
    state.reminders = Array.isArray(data.reminders) ? data.reminders : [];
    if (
      state.patternsMedId &&
      !state.medications.some((m) => m.id === state.patternsMedId)
    ) {
      state.patternsMedId = "";
    }

    await updateOfflineBadge();
    const scroller =
      window.innerWidth <= 960
        ? window
        : /** @type {HTMLElement | null} */ (document.querySelector(".workspace-main"));
    await commitTransition(
      () => {
        preserveViewportState(
          scroller,
          () => {
            updateTabBadges();
            applyFacetConfigToDom();
            renderPulseMedControls();
            if (hasActiveTimelineFilters()) {
              state.timelineRangePulses = null;
            }
            renderLogTab();
            renderSetupTab();
            if (state.activeTab === "lab") {
              renderLabActiveExperiments();
              renderExperimentsList();
              renderRotateReady();
            } else if (state.activeTab === "habits") {
              renderHabitsTab();
            } else if (state.activeTab === "patterns") {
              renderPatternsTab();
            } else if (state.activeTab === "doctor") {
              loadDoctorSummary();
            }
          },
          { focusContainer: document.querySelector(".workspace-main") },
        );
      },
      { label: "focus:dashboard" },
    );
    if (state.pendingOpenCheckin) {
      state.pendingOpenCheckin = false;
      if (state.activeTab !== "log") switchTab("log", "", { syncHash: false });
      syncViewHash({ replace: true });
      openDailyCheckinDialog();
    }
  } catch (err) {
    if (err.status === 401 || err.status === 403) {
      showAuthGate("Session expired. Sign in again to continue.");
      mountGoogleSignIn();
      return;
    }
    state.offlineMode = true;
    await updateOfflineBadge();
    applyFacetConfigToDom();
    renderLogTab();
    showToast("Offline — entries will queue locally and sync later.", { tone: "warm" });
  }
}

function registerActions() {
  Object.assign(actions, {
    syncUserScope,
    queueOwnerHeaders,
    loadDashboard,
    switchTab,
    updateTabBadges,
    dealLabCards,
    loadFullCatalog,
    loadDoctorSummary,
    renderLogTab,
    renderPulseMedControls,
    syncPulseFormUi,
    quickLogMedEvent,
    openDailyCheckinDialog,
    renderDailyCheckinButton,
    renderLabActiveExperiments,
    renderExperimentsList,
    renderRotateReady,
    renderHabitsTab,
    renderPatternsTab,
    renderSetupTab,
    renderTodayMoments,
    renderDayArc,
    openBackfillForHour,
    cancelArcBackfill,
    openDoctorFrom,
    clearTimelineFilters,
    drillDownTimelineFromPatterns,
    jumpToDateOnLog,
    toggleExperimentCheckin,
    openEditPulseDialog,
    openCreateExperimentDialog,
    openCreateHabitDialog,
    openEditExperimentDialog,
    openVerdictDialog,
    openAddMedDialog,
    openEditMedDialog,
    openReminderDialog,
    openSettingsModal: (opts) => refs.settingsCtl?.open(opts),
    setAdvisorOpenSafe,
    loadAdvisorThreads,
    openAdvisorWithPrompt,
    showAuthGate,
    mountGoogleSignIn,
  });
}

function wireEvents() {
  registerActions();
  restoreInitialViewPrefs();
  wireDialogs();
  wireAdvisorEvents();
  wireLogCaptureEvents();
  wireLogTimelineEvents();
  wireExperimentsEvents();
  wirePatternsEvents();
  wireSetupEvents();
  wireModalEvents();
  wireAuthEvents();
  refs.settingsCtl = initSettingsModal({
    appShell: $("app-shell"),
    onSuiteSaved: (suitePrefs) => {
      state.suitePrefs = suitePrefs || null;
      initToolboxTimezone(state.suitePrefs);
      if (state.user) loadDashboard();
    },
    onAppSaved: () => {
      if (state.user) loadDashboard();
    },
    onDeepLink: ({ tab }) => {
      if (tab) switchTab(tab);
    },
    onBridgeRefreshed: () => {
      if (state.user) loadDashboard();
    },
  });
  applyFacetConfigToDom();

  refs.shortcutsCtl = wireFocusShortcuts({
    onTabIndex: (idx) => {
      const targetTab = TAB_ORDER[idx];
      if (targetTab) switchTab(targetTab);
    },
    focusSearch: () => {
      if (state.activeTab === "log") {
        setPulseNoteOpen(true);
        $("pulse-note")?.focus();
      } else if (state.advisorOpen && state.config.advisor_enabled !== false) {
        $("advisor-input")?.focus();
      } else {
        switchTab("log");
        setPulseNoteOpen(true);
        $("pulse-note")?.focus();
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
    applyFromHash();
  };
  window.addEventListener("popstate", onHistoryNav);
  window.addEventListener("hashchange", onHistoryNav);
  window.addEventListener("pagehide", () => {
    stopDoseRefreshTimer();
    flushPendingUndoCommits({ keepalive: true });
  });

  // Tablist clicks + accessible arrow-key navigation
  const tabs = /** @type {HTMLElement[]} */ ([...document.querySelectorAll('.tabs-bar [role="tab"]')]);
  for (const tab of tabs) {
    tab.addEventListener("click", () => switchTab(tab.dataset.tab));
    tab.addEventListener("keydown", (e) => {
      const idx = tabs.indexOf(tab);
      let next = -1;
      if (e.key === "ArrowRight") next = (idx + 1) % tabs.length;
      else if (e.key === "ArrowLeft") next = (idx - 1 + tabs.length) % tabs.length;
      else if (e.key === "Home") next = 0;
      else if (e.key === "End") next = tabs.length - 1;
      if (next >= 0) {
        e.preventDefault();
        tabs[next].focus();
        switchTab(tabs[next].dataset.tab);
      }
    });
  }

  // Timeframe selectors (desktop topbar + mobile Patterns/Doctor mirrors)
  const onWindowChange = (rawVal) => {
    const val = Number(rawVal) || 30;
    state.windowDays = VALID_WINDOWS.has(val) ? val : 30;
    syncWindowSelects(state.windowDays);
    try { localStorage.setItem("focus.windowDays", String(state.windowDays)); } catch { /* ignore */ }
    syncViewHash({ replace: true });
    loadDashboard();
    dealLabCards(false);
  };
  $("days-select").addEventListener("change", (e) => onWindowChange(e.target.value));
  for (const mirrorSel of /** @type {NodeListOf<HTMLSelectElement>} */ (document.querySelectorAll(".window-days-mirror"))) {
    mirrorSel.addEventListener("change", () => onWindowChange(mirrorSel.value));
  }

  // Re-sync when online or tab regains focus
  window.addEventListener("online", async () => {
    const flushed = await flushOfflineQueue();
    if (flushed) await loadDashboard();
  });

  let lastSeenLocalDate = localDateIso();
  let lastSeenTz = detectClientTimezone();

  const handleResumeRollover = async () => {
    if (document.visibilityState && document.visibilityState !== "visible") return;
    const nowTz = syncTimezoneCookie();
    const nowDate = localDateIso();
    const rolledOver = nowDate !== lastSeenLocalDate || nowTz !== lastSeenTz;
    if (rolledOver) {
      if (state.selectedDate === lastSeenLocalDate) {
        state.selectedDate = nowDate;
      }
      lastSeenLocalDate = nowDate;
      lastSeenTz = nowTz;
    }
    if (!state.user) return;
    renderPulseMedControls();
    const flushed = await flushOfflineQueue();
    if (flushed || rolledOver) {
      await loadDashboard();
    }
  };

  document.addEventListener("visibilitychange", handleResumeRollover);
  window.addEventListener("pageshow", handleResumeRollover);
}

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
  navigator.serviceWorker.addEventListener("message", (event) => {
    const msg = event.data || {};
    if (msg.type === "OPEN_URL" && typeof msg.url === "string") {
      try {
        const target = new URL(msg.url, window.location.origin);
        if (target.origin === window.location.origin && target.hash) {
          window.location.hash = target.hash;
        }
      } catch {
        /* ignore invalid URL */
      }
    }
  });
}

wireEvents();
checkAuthAndBoot();
