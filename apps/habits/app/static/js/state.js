import {
  FACET_SLOTS,
  FALLBACK_TAGS,
  defaultFacetConfig,
  localDateIso,
  titleCaseLabel,
} from "./format.js";

export const state = {
  config: {},
  capabilities: {},
  user: null,
  suite: null,
  suitePrefs: null,
  activeView: "experiments", // "experiments" | "detail" | "habits"
  activeExperimentId: "",
  detailReturnView: "experiments",
  detailMobileTab: "analysis", // "overview" | "analysis" | "log"
  detailChartView: "primary", // "primary" | "secondary"
  detailStatMode: "median", // "median" | "mean"
  detailEvidenceScope: "trial", // "trial" | "recent" (for graduated habits)
  habitsLayout: "cards", // "cards" | "ledger"
  inspector: {
    mode: "daily", // "daily" | "session"
    expId: "",
    date: "",
    sessionId: "",
    overrideVar: false,
    overrideOutcome: false,
    varStatus: "",
    outcomeScale: /** @type {number | null} */ (null),
    sessionExposure: "with",
  },
  sessionExposureDraft: {},
  windowDays: 30,
  pendingOpenCheckin: false,
  selectedDate: localDateIso(),
  dashboard: null,
  goalPreset: "focus",
  goalStatement: "",
  metricsConfig: [],
  presets: [],
  healthMetricsCatalog: [],
  healthFieldsCatalog: [],
  healthMedRegimen: [],
  healthBridgeConfigured: false,
  healthSync: null,
  facetConfig: defaultFacetConfig(),
  userTags: [...FALLBACK_TAGS],
  tagSuggestions: [],
  hasHiddenDefaults: false,
  reminders: [],
  experimentsFilter: "active",
  designModal: {
    presetHint: "",
    goalText: "",
    manualExpanded: false,
  },
  dailyCheckin: {
    date: "",
    note: "",
    tags: [],
    pickerOpen: false,
    busy: false,
  },
  editExpId: "",
  habitDraft: {
    editId: "",
    linkedRemId: "",
    hasTelemetry: false,
    effort: "low",
    remindEnabled: false,
    daysOfWeek: [],
  },
  reminderDraft: {
    id: "",
    targetType: "custom",
    targetId: "",
    targetLabel: "",
    url: "/#tab=habits",
    daysOfWeek: [],
  },
  verdictExpId: "",
  verdictExpTitle: "",
  verdictDraft: { helped: "", effort: "", status: "playbook" },
  advisorOpen: false,
  advisorThreads: [],
  activeThreadId: "",
  advisorStreaming: false,
  advisorCancelRequested: false,
  offlineMode: false,
  pendingCount: 0,
  pendingOfflineActions: [],
  pendingDeletes: {
    pulses: new Set(),
    metricValues: new Set(),
    tags: new Set(),
    threads: new Set(),
  },
};

export const refs = {
  advisorPaneCtl: null,
  advisorResizerCtl: null,
  settingsCtl: null,
  shortcutsCtl: null,
  googleSignInCtl: null,
};

/** @type {Record<string, (...args: any[]) => any>} */
export const actions = {
  syncUserScope: () => {},
  queueOwnerHeaders: (owner = state.user?.id || "") => ({ "X-Toolbox-Queue-Owner": owner }),
  loadDashboard: async () => {},
  switchView: () => {},
  openExperimentDetail: () => {},
  updateNavBadges: () => {},
  renderCurrentView: () => {},
  renderExperimentsView: () => {},
  renderDetailView: () => {},
  renderHabitsView: () => {},
  openDailyCheckinDialog: () => {},
  renderDailyCheckinButton: () => {},
  toggleExperimentCheckin: async () => {},
  logExperimentSession: async () => {},
  deleteExperimentSession: async () => {},
  retestHabit: async () => {},
  recordQuickScaleMetric: async () => {},
  recordQuickNumberMetric: async () => {},
  syncHealthNow: async () => {},
  openDesignWizardDialog: () => {},
  openAddHabitDialog: () => {},
  openEditHabitDialog: () => {},
  openCreateExperimentDialog: () => {},
  openEditExperimentDialog: () => {},
  openDayInspector: () => {},
  openSessionInspector: () => {},
  openVerdictDialog: () => {},
  openReminderDialog: () => {},
  openSettingsModal: () => {},
  setAdvisorOpenSafe: () => {},
  loadAdvisorThreads: async () => {},
  openAdvisorWithPrompt: () => {},
  showAuthGate: () => {},
  mountGoogleSignIn: () => {},
};

export function enabledMetrics() {
  const list = Array.isArray(state.metricsConfig) ? state.metricsConfig : [];
  const active = list.filter((m) => m.enabled !== false);
  return active.length ? active : list.slice(0, 1);
}

export function metricByKey(key) {
  return (state.metricsConfig || []).find((m) => m.key === key) || null;
}

export function facetSpec(slot) {
  const fromMetrics = (state.metricsConfig || []).find(
    (m) => m.type === "scale_1_3" && m.slot === slot,
  );
  if (fromMetrics) return fromMetrics;
  const base = defaultFacetConfig().facets[slot];
  return state.facetConfig?.facets?.[slot] || base;
}

export function tagLabelFor(slug) {
  const hit = state.userTags.find((t) => t.slug === slug);
  if (hit) return hit.label;
  const metaCtx = state.dashboard?.meta?.context_tags?.[slug];
  if (metaCtx) return metaCtx;
  return titleCaseLabel(slug);
}

export function experimentById(expId) {
  return (state.dashboard?.analytics?.experiments || []).find((e) => e.id === expId) || null;
}

export function applyFacetConfigToDom() {
  void FACET_SLOTS;
}
