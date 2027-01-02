import {
  commitTransition,
  flushPendingUndoCommits,
  initSettingsModal,
  initToolboxTimezone,
  preserveViewportState,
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
  openAddHabitDialog,
  openCreateExperimentDialog,
  openDayInspector,
  openDesignWizardDialog,
  openEditExperimentDialog,
  openEditHabitDialog,
  openReminderDialog,
  openSessionInspector,
  openVerdictDialog,
  wireModalEvents,
} from "./js/modals/dialogs.js";
import {
  buildPendingCheckinMap,
  buildPendingSessionCountMap,
  flushOfflineQueue,
  offlineQueue,
  updateOfflineBadge,
} from "./js/offline.js";
import { actions, experimentById, refs, state } from "./js/state.js";
import {
  renderDetailView,
  renderExperimentsView,
  renderHabitsView,
  wireExperimentsEvents,
} from "./js/views/experiments.js";
import {
  deleteExperimentSession,
  logExperimentSession,
  openDailyCheckinDialog,
  recordQuickNumberMetric,
  recordQuickScaleMetric,
  renderDailyCheckinButton,
  syncHealthNow,
  toggleExperimentCheckin,
  wireLogCaptureEvents,
} from "./js/views/log_capture.js";

function syncUserScope() {
  offlineQueue.setUserScope(state.user?.id);
}

function queueOwnerHeaders(owner = state.user?.id || "") {
  return { "X-Toolbox-Queue-Owner": owner };
}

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
  if (replace) history.replaceState(null, "", target);
  else history.pushState(null, "", target);
}

function syncViewHash({ replace = true } = {}) {
  const payload = {
    tab: state.activeView === "detail" ? "experiments" : state.activeView,
    days: state.windowDays,
  };
  if (state.activeView === "detail" && state.activeExperimentId) {
    payload.exp = state.activeExperimentId;
  }
  writeHashState(payload, { replace });
}

function syncWindowSelects(daysVal) {
  const topSel = $("days-select");
  if (topSel) topSel.value = String(daysVal);
}

function normalizeNavTab(raw) {
  const v = String(raw || "").trim().toLowerCase();
  if (v === "habits") return "habits";
  return "experiments";
}

function restoreInitialViewPrefs() {
  const hash = readHashState();
  const hashDays = Number(hash.days);
  const defaultDays = window.innerWidth <= 640 ? 14 : 30;
  let savedDays = 0;
  try {
    const rawSaved = localStorage.getItem("habits.windowDays");
    if (rawSaved) savedDays = Number(rawSaved);
  } catch {
    savedDays = 0;
  }
  const chosenDays = VALID_WINDOWS.has(hashDays)
    ? hashDays
    : VALID_WINDOWS.has(savedDays)
      ? savedDays
      : defaultDays;
  state.windowDays = chosenDays;
  syncWindowSelects(chosenDays);

  try {
    const savedLayout = localStorage.getItem("habits.layout");
    if (savedLayout === "cards" || savedLayout === "ledger") {
      state.habitsLayout = savedLayout;
    }
  } catch {
    /* ignore */
  }

  if (hash.exp) {
    state.activeExperimentId = hash.exp;
    state.activeView = "detail";
  } else if (hash.tab) {
    state.activeView = normalizeNavTab(hash.tab);
  }
  if (hash.checkin === "1") {
    state.activeView = "experiments";
    state.activeExperimentId = "";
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
    try {
      localStorage.setItem("habits.windowDays", String(nextDays));
    } catch {
      /* ignore */
    }
    daysChanged = true;
  }
  const wantsCheckin = hash.checkin === "1";
  if (wantsCheckin) {
    switchView("experiments", { syncHash: false });
    if (state.dashboard && !daysChanged) {
      syncViewHash({ replace: true });
      openDailyCheckinDialog();
    } else {
      state.pendingOpenCheckin = true;
    }
  } else if (hash.exp) {
    openExperimentDetail(hash.exp, { syncHash: false });
  } else {
    const nextView = normalizeNavTab(hash.tab);
    if (nextView !== state.activeView) {
      switchView(nextView, { syncHash: false });
    }
  }
  if (daysChanged && state.user) {
    loadDashboard();
  }
}

function updateNavBadges() {
  const exps = state.dashboard?.analytics?.experiments || [];
  const todayIso = localDateIso();
  const pendingCheckins = buildPendingCheckinMap();
  const pendingSessions = buildPendingSessionCountMap();
  let expAttentionCount = 0;
  let expReviewCount = 0;
  let queuedCount = 0;
  let habitsCount = 0;

  for (const e of exps) {
    if (e.status === "playbook") {
      habitsCount += 1;
      continue;
    }
    if (e.status === "queued") {
      queuedCount += 1;
      if (e.queue_ready) {
        expAttentionCount += 1;
        expReviewCount += 1;
      }
      continue;
    }
    const needsReview = Boolean(e.ready_for_verdict || e.rotate_ready);
    let needsTodayCheckin = false;
    if (e.status === "active") {
      if (e.cadence === "session") {
        const queuedSessions = pendingSessions.get(`${e.id}:${todayIso}`) || 0;
        needsTodayCheckin = (e.today_sessions || []).length + queuedSessions === 0;
      } else {
        const queued = pendingCheckins.get(`${e.id}:${todayIso}`);
        const effectiveStatus =
          queued !== undefined ? (queued === "clear" ? "" : queued) : e.today_status;
        needsTodayCheckin = !effectiveStatus;
      }
    }
    if (needsReview) {
      expReviewCount += 1;
    }
    if (needsReview || needsTodayCheckin) {
      expAttentionCount += 1;
    }
  }

  const revEl = $("badge-review");
  if (revEl) {
    setCountPill(revEl, expAttentionCount);
    revEl.hidden = expAttentionCount === 0;
    revEl.classList.toggle("is-warn", expReviewCount > 0);
  }

  const qEl = $("badge-queued");
  if (qEl) {
    setCountPill(qEl, queuedCount);
    qEl.hidden = queuedCount === 0;
  }

  const habEl = $("badge-habits");
  if (habEl) {
    setCountPill(habEl, habitsCount);
    habEl.hidden = habitsCount === 0;
  }
}

function syncNavPlacement() {
  const nav = $("nav-switch");
  const appShell = $("app-shell");
  const topbar = document.querySelector("#app-shell > header.topbar");
  const topbarRight = topbar?.querySelector(".topbar-right");
  if (!nav || !appShell || !topbar) return;
  const isMobile = window.matchMedia("(max-width: 680px)").matches;
  if (isMobile) {
    nav.classList.remove("tb-segmented", "topbar-switch");
    nav.classList.add("tb-mobile-bottom-nav");
    if (nav.parentElement !== appShell) {
      appShell.append(nav);
    }
  } else {
    nav.classList.remove("tb-mobile-bottom-nav");
    nav.classList.add("tb-segmented", "topbar-switch");
    if (nav.parentElement !== topbar) {
      if (topbarRight) topbar.insertBefore(nav, topbarRight);
      else topbar.append(nav);
    }
  }
  syncNavSliderUi();
}

function syncNavSliderUi() {
  const navGroup =
    state.activeView === "habits" ||
    (state.activeView === "detail" && state.detailReturnView === "habits")
      ? "habits"
      : "experiments";
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#nav-switch [data-nav]")
  )) {
    const isActive = btn.dataset.nav === navGroup;
    btn.setAttribute("aria-pressed", String(isActive));
    btn.classList.toggle("active", isActive);
    if (isActive) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  }
  const addBtn = $("topbar-new-btn");
  if (addBtn) {
    const isHabits = navGroup === "habits";
    addBtn.setAttribute("aria-label", isHabits ? "New Habit" : "New Experiment");
    addBtn.setAttribute("title", isHabits ? "New Habit (n)" : "New Experiment (n)");
  }
}

function renderCurrentView() {
  syncNavSliderUi();
  renderDailyCheckinButton();
  if (state.activeView === "detail") {
    if (!experimentById(state.activeExperimentId)) {
      state.activeView = "experiments";
      state.activeExperimentId = "";
      syncNavSliderUi();
      applyPanelVisibility("experiments");
      renderExperimentsView();
      return;
    }
    renderDetailView();
  } else if (state.activeView === "habits") {
    renderHabitsView();
  } else {
    renderExperimentsView();
  }
}

function applyPanelVisibility(viewName) {
  swapPanel(/** @type {HTMLElement | null} */ (document.querySelector(".workspace-main")), () => {
    for (const key of ALL_PANELS) {
      const panel = $(`panel-${key}`);
      if (panel) panel.hidden = key !== viewName;
    }
  });
}

function switchView(viewName, { syncHash = true } = {}) {
  const next = ALL_PANELS.includes(viewName) ? viewName : "experiments";
  const changed = next !== state.activeView;
  state.activeView = next;
  if (next !== "detail") {
    state.activeExperimentId = "";
  }
  syncNavSliderUi();
  applyPanelVisibility(next);
  if (syncHash) {
    syncViewHash({ replace: !changed });
  }
  renderCurrentView();
}

function openExperimentDetail(expId, { syncHash = true, returnTo = "", evidenceScope = "" } = {}) {
  if (!expId) {
    switchView("experiments", { syncHash });
    return;
  }
  const exp = experimentById(expId);
  state.detailReturnView =
    returnTo || (state.activeView === "habits" ? "habits" : "experiments");
  state.activeExperimentId = expId;
  state.detailMobileTab = "analysis";
  state.detailChartView = "primary";
  state.detailEvidenceScope = evidenceScope || (exp?.trial_evidence ? "trial" : "recent");
  state.activeView = "detail";
  syncNavSliderUi();
  applyPanelVisibility("detail");
  if (syncHash) {
    syncViewHash({ replace: false });
  }
  renderDetailView();
  window.scrollTo({ top: 0, behavior: "instant" });
}

async function loadDashboard() {
  const d = state.selectedDate;
  try {
    const data = await apiJson(
      `/api/dashboard?today=${encodeURIComponent(d)}&window_days=${state.windowDays}`,
    );
    state.dashboard = data;
    state.offlineMode = false;
    state.goalPreset = data.goal_preset || "focus";
    state.goalStatement = data.goal_statement || "";
    state.metricsConfig = Array.isArray(data.metrics_config) ? data.metrics_config : [];
    state.presets = Array.isArray(data.presets) ? data.presets : [];
    state.healthMetricsCatalog = Array.isArray(data.health_metrics_catalog)
      ? data.health_metrics_catalog
      : [];
    state.healthFieldsCatalog = Array.isArray(data.health_fields_catalog)
      ? data.health_fields_catalog
      : [];
    state.healthMedRegimen = Array.isArray(data.health_med_regimen)
      ? data.health_med_regimen
      : [];
    state.healthBridgeConfigured = Boolean(data.health_bridge_configured);
    state.healthSync = data.health_sync || null;
    if (data.facet_config) state.facetConfig = normalizeFacetConfig(data.facet_config);
    if (Array.isArray(data.user_tags)) state.userTags = data.user_tags;
    state.tagSuggestions = Array.isArray(data.tag_suggestions) ? data.tag_suggestions : [];
    state.hasHiddenDefaults = Boolean(data.has_hidden_defaults);
    state.reminders = Array.isArray(data.reminders) ? data.reminders : [];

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
            updateNavBadges();
            renderCurrentView();
          },
          { focusContainer: document.querySelector(".workspace-main") },
        );
      },
      { label: "habits:dashboard" },
    );
    if (state.pendingOpenCheckin) {
      state.pendingOpenCheckin = false;
      if (state.activeView !== "experiments") switchView("experiments", { syncHash: false });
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
    renderCurrentView();
    showToast("Offline — entries will queue locally and sync later.", { tone: "warm" });
  }
}

function registerActions() {
  Object.assign(actions, {
    syncUserScope,
    queueOwnerHeaders,
    loadDashboard,
    switchView,
    openExperimentDetail,
    updateNavBadges,
    renderCurrentView,
    renderExperimentsView,
    renderDetailView,
    renderHabitsView,
    openDailyCheckinDialog,
    renderDailyCheckinButton,
    toggleExperimentCheckin,
    logExperimentSession,
    deleteExperimentSession,
    recordQuickScaleMetric,
    recordQuickNumberMetric,
    syncHealthNow,
    openDesignWizardDialog,
    openAddHabitDialog,
    openEditHabitDialog,
    openCreateExperimentDialog,
    openEditExperimentDialog,
    openDayInspector,
    openSessionInspector,
    openVerdictDialog,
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
  syncNavPlacement();
  const mobileNavMq = window.matchMedia("(max-width: 680px)");
  mobileNavMq.addEventListener("change", syncNavPlacement);
  wireDialogs();
  wireAdvisorEvents();
  wireLogCaptureEvents();
  wireExperimentsEvents();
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
      if (tab) switchView(normalizeNavTab(tab));
    },
    onBridgeRefreshed: () => {
      if (state.user) loadDashboard();
    },
  });

  refs.shortcutsCtl = wireFocusShortcuts({
    onTabIndex: (idx) => {
      const target = TAB_ORDER[idx];
      if (target) switchView(target);
    },
    onNewExperiment: () => {
      if (state.activeView === "habits") openAddHabitDialog();
      else openDesignWizardDialog();
    },
    focusSearch: () => {
      if (state.advisorOpen && state.config.advisor_enabled !== false) {
        $("advisor-input")?.focus();
      } else {
        openDailyCheckinDialog();
      }
    },
  });

  // Top-bar segmented slider: Experiments | Habits
  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#nav-switch [data-nav]")
  )) {
    btn.addEventListener("click", () => switchView(btn.dataset.nav || "experiments"));
  }

  $("topbar-new-btn")?.addEventListener("click", () => {
    if (state.activeView === "habits") openAddHabitDialog();
    else openDesignWizardDialog();
  });
  $("detail-back-btn")?.addEventListener("click", () =>
    switchView(state.detailReturnView === "habits" ? "habits" : "experiments"),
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
    applyFromHash();
  };
  window.addEventListener("popstate", onHistoryNav);
  window.addEventListener("hashchange", onHistoryNav);
  window.addEventListener("pagehide", () => {
    flushPendingUndoCommits({ keepalive: true });
  });

  $("days-select")?.addEventListener("change", (e) => {
    const val = Number(e.target.value) || 30;
    state.windowDays = VALID_WINDOWS.has(val) ? val : 30;
    syncWindowSelects(state.windowDays);
    try {
      localStorage.setItem("habits.windowDays", String(state.windowDays));
    } catch {
      /* ignore */
    }
    syncViewHash({ replace: true });
    loadDashboard();
  });

  const syncAndReload = async () => {
    if (await flushOfflineQueue()) {
      await loadDashboard();
    }
  };
  $("sync-queue-btn")?.addEventListener("click", syncAndReload);
  window.addEventListener("online", syncAndReload);

  const onVisibleRollover = () => {
    if (document.hidden || !state.user) return;
    syncTimezoneCookie();
    const curToday = localDateIso();
    if (state.dashboard?.today && curToday !== state.dashboard.today) {
      state.selectedDate = curToday;
      loadDashboard();
    }
  };
  document.addEventListener("visibilitychange", onVisibleRollover);
  window.addEventListener("pageshow", onVisibleRollover);
}

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch(() => {});
}

detectClientTimezone();
syncTimezoneCookie();
wireEvents();
checkAuthAndBoot();
