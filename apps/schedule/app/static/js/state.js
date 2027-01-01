/* Schedule — Shared Constants, Mutable State, Runtime Refs & Hook Registry */

export const SLOT_ORDER = ["morning", "afternoon", "evening", "anytime"];

export const SLOT_LABELS = {
  morning: "Morning",
  afternoon: "Afternoon",
  evening: "Evening",
  anytime: "Anytime",
};

export const TIER_LABELS = {
  must: "Must",
  should: "Should",
  want: "Want",
};

export const PROPOSAL_FENCE = "schedule-proposal";
export const STORAGE_PREFIX = "schedule.";

export const state = {
  user: null,
  suite: null,
  sampleWorkspace: null,
  suitePrefs: null,
  googleClientId: "",
  devBypass: false,
  today: "",
  boardStart: "",
  boardSpan: 3,
  upcomingView: "matrix",
  upcomingFilter: "all",
  upcomingSort: "due",
  upcomingFiltersOpen: false,
  expandedNoteTaskId: "",
  mobileSelectedDate: "",
  backlogOpen: true,
  carryoverExpanded: false,
  quickAddOptionsOpen: false,
  expandedTodayActionsTaskId: "",
  activeTab: "today",
  rhythmDays: 14,
  rhythmSelectedWd: 0,
  rhythmData: null,
  rhythmLoading: false,
  profile: null,
  activePreset: null,
  presets: [],
  carryover: [],
  todayDay: null,
  days: [],
  backlog: [],
  taskParents: {},
  quickAddMins: 30,
  quickAddTier: "should",
  expandedSlotTaskId: "",
  printCardSize: "half-page",
  offlineMode: false,
  pendingOfflineCount: 0,
  // Guided planner
  plan: {
    sessionId: "",
    step: 1,
    horizonStart: "",
    horizonDays: 3,
    dayOverrides: {},
    brainDump: "",
    dumpFile: null,
    dumpFileUrl: "",
    selectedBacklogIds: new Set(),
    tasks: [],
    dayHints: [],
    analysis: null,
    realityNote: null,
    draft: null,
    planNote: "",
  },
  // Advisor
  advisorThreads: [],
  activeThreadId: "",
  advisorRunning: false,
  advisorAbortController: null,
  activeThreadMessages: [],
  // Modals & Drag
  movingTaskId: "",
  dragTaskId: "",
  dragSourceDate: "",
  todayDragTaskId: "",
  todayDragSourceSlot: "",
};

export const runtime = {
  advisorThreadsInFlight: null,
  gsiCtrl: null,
  advisorDrawer: null,
  chatAutoScroll: null,
  chatComposer: null,
  shortcutsCtrl: null,
  settingsCtrl: null,
  taskAutofill: null,
  routineTagInput: null,
  taskTagInput: null,
};

/** @type {Record<string, (...args: any[]) => any>} */
export const appHooks = {
  loadBoard: async () => {},
  renderAllViews: () => {},
  showAuthGate: () => {},
  bootstrapSession: async () => {},
  switchTab: () => {},
  syncHash: () => {},
  readHash: () => {},
  initOrResumePlan: async () => {},
  openTaskDialog: () => {},
  openMoveDialog: () => {},
  openDayDialog: () => {},
  openPresetDialog: () => {},
  openWrapUpDialog: () => {},
  loadRhythm: async () => {},
  openAdvisorWithPrompt: async () => {},
  ensureAdvisorThreadsLoaded: async () => {},
  renderDaysView: () => {},
  refreshTaskTagSuggestions: () => {},
};

export function renderAllViews() {
  return appHooks.renderAllViews();
}

export function loadBoard(options = {}) {
  return appHooks.loadBoard(options);
}
