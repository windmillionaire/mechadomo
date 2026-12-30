import { $, setBtnLabel } from "./dom.js";
import {
  FACET_SLOTS,
  FALLBACK_TAGS,
  defaultFacetConfig,
  detectClientTimezone,
  loadQuickPresetsFromStorage,
  localDateIso,
  titleCaseLabel,
} from "./format.js";

export const state = {
  config: {},
  user: null,
  suite: null,
  activeTab: "log",
  windowDays: 30,
  selectedDate: localDateIso(),
  dashboard: null,
  facetConfig: defaultFacetConfig(),
  userTags: [...FALLBACK_TAGS],
  tagSuggestions: [],
  recentActivities: [],
  hasHiddenDefaults: false,
  medications: [],
  profileNotesSaved: "",
  profileNotesDirty: false,
  profileTzSaved: "",
  profileTzDirty: false,
  pulseDraft: {
    focus: null,
    mood: null,
    energy: null,
    med_event: "",
    med_events: {},
    tags: [],
    noteOpen: false,
    customTimeOpen: false,
  },
  editPulseId: "",
  editPulseOriginal: null,
  editPulseDraft: {
    focus: null,
    mood: null,
    energy: null,
    med_event: "",
    med_events: {},
    extraMeds: [],
    tags: [],
  },
  editMedId: "",
  editExpId: "",
  createAsHabit: false,
  renameTagSlug: "",
  labGoal: "all",
  labEffort: "low_medium",
  labExcluded: [],
  labDealt: [],
  fullCatalogLoaded: false,
  experimentsFilter: "all",
  verdictExpId: "",
  verdictDraft: { helped: "", effort: "", status: "playbook" },
  summaryMarkdown: "",
  advisorOpen: false,
  advisorThreads: [],
  activeThreadId: "",
  advisorStreaming: false,
  advisorCancelRequested: false,
  offlineMode: false,
  pendingCount: 0,
  pendingOfflineActions: [],
  showEnergySeries: false,
  overlayExperimentId: "",
  showAllActivities: false,
  showAllSignals: false,
  quickPresets: loadQuickPresetsFromStorage(),
  timelineFilterOpen: false,
  timelineFilter: {
    query: "",
    days: 30,
    crash: false,
    lowFocus: false,
    lowMood: false,
    timeOfDay: "",
    medKey: "",
    tag: "",
    activity: "",
  },
  timelineRangePulses: null,
  timelineRangeLoadedDays: 0,
  timelineRangeLoading: false,
  timelineRangeLoadingDays: 0,
  pendingDeletes: {
    pulses: new Set(),
    tags: new Set(),
    meds: new Set(),
    ideas: new Set(),
    threads: new Set(),
  },
};

export const refs = {
  advisorPaneCtl: null,
  advisorResizerCtl: null,
  shortcutsCtl: null,
  googleSignInCtl: null,
  composerCtl: null,
  activeStreamAbort: null,
  entryAutofillControllers: {},
  timelineFetchSeq: 0,
  doseTimerInterval: null,
};

/**
 * Late-bound cross-module action callbacks registered by `app.js` and view modules
 * so feature modules stay acyclic.
 */
/** @type {Record<string, (...args: any[]) => any>} */
export const actions = {
  syncUserScope: () => {},
  queueOwnerHeaders: (owner = state.user?.id || "") => ({ "X-Toolbox-Queue-Owner": owner }),
  loadDashboard: async () => {},
  switchTab: () => {},
  dealLabCards: async () => {},
  loadFullCatalog: async () => {},
  loadDoctorSummary: async () => {},
  renderLogTab: () => {},
  renderPulseTagsRow: () => {},
  renderPulseMedControls: () => {},
  syncPulseFormUi: () => {},
  renderActiveExperiments: () => {},
  renderLabActiveExperiments: () => {},
  renderExperimentsList: () => {},
  renderRotateReady: () => {},
  renderHabitsTab: () => {},
  renderPatternsTab: () => {},
  renderSetupTab: () => {},
  renderTodayMoments: () => {},
  clearTimelineFilters: () => {},
  drillDownTimelineFromPatterns: async () => {},
  jumpToDateOnLog: async () => {},
  toggleExperimentCheckin: async () => {},
  openEditPulseDialog: () => {},
  openCreateExperimentDialog: () => {},
  openCreateHabitDialog: () => {},
  openEditExperimentDialog: () => {},
  openVerdictDialog: () => {},
  openAddMedDialog: () => {},
  openEditMedDialog: () => {},
  setAdvisorOpenSafe: () => {},
  loadAdvisorThreads: async () => {},
  openAdvisorWithPrompt: () => {},
  showAuthGate: () => {},
  mountGoogleSignIn: () => {},
};

export function activeMedications() {
  return (state.medications || []).filter(
    (m) => Number(m.active) === 1 && !state.pendingDeletes.meds.has(m.id),
  );
}

export function facetSpec(slot) {
  const base = defaultFacetConfig().facets[slot];
  return state.facetConfig?.facets?.[slot] || base;
}

export function facetSpecAt(slot, occurredAtIso = "") {
  const cur = facetSpec(slot);
  if (!occurredAtIso) return cur;
  const pMs = Date.parse(occurredAtIso);
  if (!Number.isFinite(pMs)) return cur;
  const hist = Array.isArray(state.facetConfig?.history) ? state.facetConfig.history : [];
  let earliest = null;
  let earliestMs = Infinity;
  for (const h of hist) {
    if (h?.slot !== slot || h?.continuity !== "discontinuous" || !h?.changed_at) continue;
    const cMs = Date.parse(h.changed_at);
    if (Number.isFinite(cMs) && cMs > pMs && cMs < earliestMs) {
      earliestMs = cMs;
      earliest = h;
    }
  }
  if (earliest && earliest.old_label && earliest.old_options) {
    return {
      label: earliest.old_label,
      options: earliest.old_options,
      enabled: true,
      effective_from: "",
    };
  }
  return cur;
}

export function facetOptionText(slot, val, occurredAtIso = "") {
  const spec = facetSpecAt(slot, occurredAtIso);
  return spec?.options?.[String(val)] || String(val);
}

export function shouldShowMedsOnLog() {
  const pref = state.facetConfig?.show_meds;
  if (pref === true) return true;
  if (pref === false) return false;
  return activeMedications().length > 0;
}

export function hasAnyMedActivity() {
  if (shouldShowMedsOnLog()) return true;
  if ((state.medications || []).length > 0) return true;
  const mc = state.dashboard?.analytics?.med_comparison;
  if (!mc) return false;
  return Boolean(mc.med?.days > 0 || mc.no_med?.days > 0 || (mc.by_medication?.length || 0) > 0);
}

export function applyFacetConfigToDom() {
  for (const slot of FACET_SLOTS) {
    const spec = facetSpec(slot);
    const group = $(`facet-group-${slot}`);
    const legend = $(`facet-legend-${slot}`);
    if (group) group.hidden = !spec.enabled;
    if (legend) legend.textContent = spec.label;
    const row = document.querySelector(`#pulse-form [data-pfield="${slot}"]`);
    if (row) {
      for (const btn of /** @type {NodeListOf<HTMLElement>} */ (row.querySelectorAll(".seg-btn"))) {
        const val = btn.dataset.value;
        btn.textContent = spec.options?.[val] || val;
      }
    }
  }

  const medFieldset = $("pulse-med-fieldset");
  if (medFieldset) medFieldset.hidden = !shouldShowMedsOnLog();

  const medChip = $("advisor-chip-meds");
  if (medChip) medChip.hidden = !hasAnyMedActivity();

  const fSpec = facetSpec("focus");
  const mSpec = facetSpec("mood");
  const eSpec = facetSpec("energy");
  const lowF = $("tfilter-low-focus");
  if (lowF) lowF.textContent = `${fSpec.options["1"]} ${fSpec.label}`;
  const lowM = $("tfilter-low-mood");
  if (lowM) lowM.textContent = `${mSpec.options["1"]} ${mSpec.label}`;
  const mwHead = $("mood-watch-heading");
  if (mwHead) mwHead.textContent = `${mSpec.label} trend (14 days)`;
  const energyToggle = $("chart-energy-toggle");
  if (energyToggle) {
    energyToggle.hidden = !eSpec.enabled;
    setBtnLabel(energyToggle, `${eSpec.label} line`, { icon: state.showEnergySeries ? "check" : "plus" });
  }
}

export function tagLabelFor(slug) {
  const found = (state.userTags || []).find((t) => t.slug === slug);
  return found ? found.label : titleCaseLabel(slug);
}

export function syncProfileTzUi(pinnedTz = "") {
  const tzEl = $("profile-tz");
  if (!tzEl) return;
  const deviceTz = detectClientTimezone();
  if (!state.profileTzDirty && document.activeElement !== tzEl) {
    tzEl.value = pinnedTz;
  }
  tzEl.placeholder = deviceTz ? `Auto (${deviceTz})` : "Auto (device timezone)";
  const hint = $("profile-tz-hint");
  if (!hint) return;
  if (!pinnedTz) {
    hint.textContent = deviceTz
      ? `Following device timezone automatically (${deviceTz}).`
      : "Following device timezone automatically.";
  } else if (deviceTz && pinnedTz !== deviceTz) {
    hint.textContent = `Pinned to ${pinnedTz} (this device is in ${deviceTz}). Click Auto to follow your device.`;
  } else {
    hint.textContent = `Pinned to ${pinnedTz}. Click Auto to follow your device when traveling.`;
  }
}
