/* Health Tracker — Shared Constants, Mutable App State & Callback Registry */

export const LB_PER_KG = 2.20462;
export const CM_PER_IN = 2.54;
export const KM_PER_MI = 1.60934;
export const VALID_TABS = ["today", "trends", "meds", "labs", "settings"];
export const VALID_DAYS = new Set([14, 30, 90]);
export const LOWER_IS_BETTER_METRICS = new Set([
  "awakenings",
  "resting_hr",
  "bp_systolic",
  "bp_diastolic",
  "weight_lb",
  "symptom_count",
]);

export const WEEKDAY_MAP = {
  mon: "monday",
  monday: "monday",
  tue: "tuesday",
  tues: "tuesday",
  tuesday: "tuesday",
  wed: "wednesday",
  wednesday: "wednesday",
  thu: "thursday",
  thur: "thursday",
  thurs: "thursday",
  thursday: "thursday",
  fri: "friday",
  friday: "friday",
  sat: "saturday",
  saturday: "saturday",
  sun: "sunday",
  sunday: "sunday",
};

export const METRIC_LABELS = {
  sleep_hours: "Sleep Duration (hrs)",
  sleep_quality: "Sleep Quality (/5)",
  awakenings: "Night Awakenings (/night)",
  hrv_ms: "Overnight HRV (ms)",
  resting_hr: "Resting HR (bpm)",
  bp_systolic: "Systolic BP (mmHg)",
  bp_diastolic: "Diastolic BP (mmHg)",
  weight_lb: "Weight",
  active_min: "Active Minutes",
  symptom_count: "Daily Symptoms (/day)",
};

export const AUTO_RULE_LABELS = Object.freeze({
  no_caffeine_after_13: "checks caffeine logs (before 1 PM)",
  no_caffeine_after_14: "checks caffeine logs (before 2 PM)",
  no_alcohol: "checks alcohol logs",
  walk_30m: "≥25m walk logged",
  activity_30m: "≥25m activity logged",
  dinner_before_1930: "checks dinner time (before 7:30 PM)",
  protein_100g: "≥100g protein logged",
  sodium_under_2300: "checks daily sodium (<2,300mg)",
  sleep_7h: "≥7h sleep logged",
});

export const SLEEP_LAG_AUTO_RULES = new Set([
  "no_alcohol",
  "no_caffeine_after_13",
  "no_caffeine_after_14",
  "dinner_before_1930",
  "walk_30m",
  "activity_30m",
]);

export const BP_LAG_AUTO_RULES = new Set(["sodium_under_2300", "walk_30m", "activity_30m", "no_alcohol"]);

export const CORRELATION_EXPERIMENT_PRESETS = Object.freeze({
  late_caffeine_sleep: {
    title: "No caffeine after 1:00 PM",
    rule_text: "Finish all coffee, tea, and espresso before 1:00 PM",
    target_metric: "sleep_hours",
    target_direction: "higher",
    auto_detect_rule: "no_caffeine_after_13",
    duration_days: 14,
  },
  alcohol_sleep: {
    title: "Alcohol-free evenings",
    rule_text: "Skip alcohol in the evening and track sleep continuity",
    target_metric: "sleep_hours",
    target_direction: "higher",
    auto_detect_rule: "no_alcohol",
    duration_days: 14,
  },
  walk_next_bp: {
    title: "25+ min daily walk / activity",
    rule_text: "Log at least 25 minutes of brisk walking or activity daily",
    target_metric: "bp_systolic",
    target_direction: "lower",
    auto_detect_rule: "walk_30m",
    duration_days: 14,
  },
  sodium_next_bp: {
    title: "Keep daily sodium under 2,300 mg",
    rule_text: "Stay below 2,300 mg sodium per day",
    target_metric: "bp_systolic",
    target_direction: "lower",
    auto_detect_rule: "sodium_under_2300",
    duration_days: 14,
  },
  walk_sleep: {
    title: "25+ min daily activity for sleep",
    rule_text: "Log at least 25 minutes of movement each day",
    target_metric: "sleep_hours",
    target_direction: "higher",
    auto_detect_rule: "activity_30m",
    duration_days: 14,
  },
  late_dinner_sleep: {
    title: "Finish dinner before 7:30 PM",
    rule_text: "Finish dinner by 7:30 PM each evening",
    target_metric: "sleep_hours",
    target_direction: "higher",
    auto_detect_rule: "dinner_before_1930",
    duration_days: 14,
  },
});

export const state = {
  user: null,
  config: {},
  suite: null,
  suitePrefs: null,
  sampleWorkspace: null,
  days: 30,
  activeTab: "today",
  timelineFilter: "all",
  timelineSearch: "",
  timelineStart: "",
  timelineEnd: "",
  timelineLimit: 150,
  timelineVisible: 60,
  timelineDatesOpen: false,
  trendsSubView: "charts",
  labsSubView: "biomarkers",
  checkedDoctorQuestions: new Set(),
  labsSearch: "",
  labsAbnormalOnly: false,
  labsLatestOnly: true,
  labsSort: /** @type {{ key: string, direction: "ascending" | "descending" }} */ ({
    key: "date",
    direction: "descending",
  }),
  expandedLabBiomarkers: new Set(),
  bpChartMode: "all",
  sleepChartMode: "duration",
  medsFilter: "all",
  medInlineForm: /** @type {{ id: string | null, kind: string | null, trialId: string | null }} */ ({
    id: null,
    kind: null,
    trialId: null,
  }),
  medMarSelected: /** @type {Record<string, string>} */ ({}),
  expandedResponseMedId: "",
  medResponseByMed: /** @type {Map<string, any>} */ (new Map()),
  editingMedOrigDose: "",
  selectedBandId: "",
  scrubDate: "",
  profileDirty: false,
  profileFormUnits: "us",
  dashboard: null,
  entries: [],
  vitals: [],
  meds: [],
  medEvents: [],
  labs: [],
  doctorSummary: null,
  doctorDays: 90,
  doctorLabsMode: "none",
  doctorViewMode: "visual",
  doctorScrubDate: "",
  reviews: [],
  threads: [],
  activeThreadId: "",
  activeMessages: [],
  activeProposals: [],
  advisorOpen: false,
  advisorStreaming: false,
  advisorController: null,
  editingEntryMetrics: null,
  latestWeeklyReviewThreadId: "",
  attachedFiles: [],
  pendingShareTimestamp: null,
  incomingShareError: "",
  pushConfig: null,
  pushSubscribedOnThisDevice: false,
  pushCurrentEndpoint: "",
  pushAutoResyncAttempted: false,
  pendingAutoCheckin: false,
};

export const pendingDeletes = new Map();

/** @type {Record<string, (...args: any[]) => any>} */
export const appHooks = {
  showAuthGate: () => {},
  initGoogleSignIn: () => {},
  checkAuthAndBoot: async () => {},
  refreshOfflineQueueBanner: async () => {},
  flushOfflineQueue: async () => {},
  sendTestPushNotification: async () => {},
  renderAll: async () => false,
  renderTimeline: () => {},
  switchTab: () => {},
};
