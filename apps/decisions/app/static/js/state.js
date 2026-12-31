/* Decisions — Shared Constants, Mutable State, Runtime Refs & Hook Registry */

export const STORAGE_PREFIX = "decisions.";
export const PROPOSAL_FENCE = "decisions-proposal";

export const REVERSIBILITY_META = {
  two_way: {
    label: "Easy to undo",
    hint: "You can change course later — aim for 'good enough' and move quickly.",
    badgeClass: "badge-ok",
  },
  costly: {
    label: "Costly to undo",
    hint: "Undoable, but takes time or money — narrow down to 2–3 options and key factors.",
    badgeClass: "badge-warm",
  },
  one_way: {
    label: "Hard to undo",
    hint: "Hard to reverse — evaluate key trade-offs before committing.",
    badgeClass: "badge-danger",
  },
};

export const QUICK_STEPS = [
  { num: 1, title: "Frame" },
  { num: 2, title: "Compare" },
  { num: 3, title: "Commit" },
];

export const DEEP_STEPS = [
  { num: 1, title: "Frame" },
  { num: 2, title: "Options" },
  { num: 3, title: "Priorities" },
  { num: 4, title: "Compare" },
  { num: 5, title: "Commit" },
];

export const GUIDED_STEPS = [
  { num: 1, key: "frame", title: "Frame" },
  { num: 2, key: "options", title: "Options" },
  { num: 3, key: "priorities", title: "Priorities" },
  { num: 4, key: "rank", title: "Rank" },
  { num: 5, key: "check", title: "Compare" },
  { num: 6, key: "decide", title: "Decide" },
];

export function stepsForMode(mode) {
  if (mode === "guided") return GUIDED_STEPS;
  return mode === "deep" ? DEEP_STEPS : QUICK_STEPS;
}

export function modeLabel(mode) {
  if (mode === "guided") return "Guided";
  return mode === "deep" ? "Deep" : "Quick";
}

export function guideKey(decId, step) {
  return `${decId}:${step}`;
}

export function currentGuidedStepKey(dec) {
  if (!dec || dec.mode !== "guided") return "";
  const idx = Math.max(1, Math.min(GUIDED_STEPS.length, Number(dec.current_step) || 1)) - 1;
  return GUIDED_STEPS[idx]?.key || "";
}

export function maxStepReached(dec) {
  if (!dec) return 1;
  const steps = stepsForMode(dec.mode);
  if (dec.status === "decided" || dec.status === "archived") return steps.length;
  let reached = Math.max(1, Number(dec.current_step) || 1, Number(dec.guided?.max_step_reached) || 1);
  if (dec.mode === "guided" && dec.guided?.notes && typeof dec.guided.notes === "object") {
    for (const s of GUIDED_STEPS) {
      if (dec.guided.notes[s.key]) reached = Math.max(reached, s.num);
    }
  }
  return Math.max(1, Math.min(steps.length, reached));
}

export const state = {
  user: null,
  profile: null,
  suite: null,
  suitePrefs: null,
  capabilities: {},
  googleClientId: "",
  devBypass: false,
  today: "",
  activeTab: "list",
  decisions: [],
  calibration: null,
  currentDecision: null,
  currentAnalysis: null,
  startMode: "guided",
  listFilter: "all",
  listSearch: "",
  scoreFocusIndex: 0,
  scoreViewMode: "focus", // "focus" | "grid"
  commitDraft: {
    chosen_option_id: "",
    decision_reason: "",
    first_step: "",
    pivot_trigger: "",
    confidence: 4,
    revisit_date: "",
  },
  advisorOpen: false,
  advisorThreads: [],
  activeThreadId: "",
  advisorMessages: [],
  advisorProposals: [],
  advisorStreaming: false,
  advisorAbortController: null,
  navigatingStep: false,
  pendingDelete: null,
  pendingDeletes: new Set(),
  pairwise: null,
  generatingOptionsFor: "",
  refiningOptionFor: "",
  refiningOptionId: "",
  autoGenOptionsTried: new Set(),
  editingOptionId: "",
  addingNoteFor: null, // { optionId, kind: "pros" | "cons" }
  generatingPrioritiesFor: "",
  refiningPriorityFor: "",
  autoGenPrioritiesTried: new Set(),
  editingCriterionId: "",
  generatingScoresFor: "",
  autoGenScoresTried: new Set(),
  draftingCommitFor: "",
  autoGenCommitTried: new Set(),
  guideCache: new Map(),
  guideLoading: new Set(),
  guideErrors: new Map(),
  rankDraft: new Map(),
  checkAnswers: new Map(),
  checkInFlight: new Set(),
  checkGridOpen: false,
  commitChosenManually: false,
  commitDraftedForOptionId: "",
  criterionClarify: new Map(),
  worriesJarOpen: false,
  worriesJarFilter: "open", // "open" | "worry" | "unknown" | "constraint" | "settled"
  worriesJarKind: "worry", // "worry" | "unknown" | "constraint"
  standingsHighlightCriterionId: "",
  whatIfOpen: false,
  whatIfWeights: null, // Record<string, number> | null
  whatIfSavedSig: "",
  rankCyclesByDec: new Map(), // Map<string, string[][]>
};

export const runtime = {
  advisorDrawer: null,
  chatAutoScroll: null,
  guideSlotRefresh: null,
  guideSlotEl: null,
  guidedSaveTimer: null,
  guidedPendingTitle: null,
  guidedFieldTimers: new Map(),
  gutNoteTimers: new Map(),
  gutCheckEpoch: 0,
  gutOptEpochs: new Map(),
  pendingStep1Saves: new Set(),
  frameNoteTimers: new Map(),
  pendingRankSave: null,
};

/** @type {Record<string, (...args: any[]) => any>} */
export const appHooks = {
  showAuthGate: () => {},
  renderWorkbench: () => {},
  syncStepFooter: () => {},
  setActiveTab: () => {},
  syncUrlHash: () => {},
  applyUrlHash: async () => {},
  updateTabBadges: () => {},
  renderDecisionsList: () => {},
  renderCalibrationTab: () => {},
  renderAdvisorQuickChips: () => {},
  ensureAdvisorThreadsLoaded: async () => {},
};
