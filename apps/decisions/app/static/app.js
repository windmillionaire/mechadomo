import {
  ariaNotify,
  attachAutofillPane,
  closeDialog,
  commitTransition,
  confirmDialog,
  disableAutofill,
  fetchBootstrap,
  flashAutofilled,
  flushPendingUndoCommits,
  focusIfFinePointer,
  initAdvisorDrawer,
  initChatAutoScroll,
  initChatComposer,
  initGoogleSignIn,
  initPaneResizer,
  initShortcutsDialog,
  openDialog,
  prefersReducedMotion,
  preserveViewportState,
  purgeOnSignOut,
  renderLiveActivity,
  renderMarkdown,
  renderProposalBatchBar,
  renderProposalCard,
  renderTurnFooter,
  sanitizeStreamingProposals,
  scrollIntoViewSafe,
  showToast,
  showUndoToast,
  swapPanel,
  syncPendingProposalPlaceholder,
  tbIcon,
} from "toolbox-ui";

const $ = (id) => document.getElementById(id);

function makeUiIcon(kind, extraClass = "") {
  const mapped = kind === "arrow-up-right" ? "external" : kind;
  const size = extraClass.includes("sm") ? "sm" : extraClass.includes("md") ? "md" : extraClass.includes("lg") ? "lg" : "";
  return tbIcon(mapped, size ? { size } : {});
}

function setLabelWithIcon(node, label, kind, position = "end") {
  const span = document.createElement("span");
  span.textContent = label;
  const icon = makeUiIcon(kind);
  node.replaceChildren(...(position === "start" ? [icon, span] : [span, icon]));
}

function setLabelWithRobotIcon(node, label) {
  const span = document.createElement("span");
  span.textContent = label;
  node.replaceChildren(tbIcon("robot"), span);
}

function setCountBadge(el, count) {
  if (!el) return;
  const span = el.querySelector("span");
  if (span) span.textContent = String(count);
  else el.textContent = String(count);
}

function setBtnLoading(btn, loading) {
  if (!btn) return;
  btn.dataset.loading = String(Boolean(loading));
  btn.setAttribute("aria-busy", String(Boolean(loading)));
  if (loading) btn.setAttribute("aria-disabled", "true");
  else btn.removeAttribute("aria-disabled");
}

function makeGeneratingCard(title, subtitle) {
  const loading = document.createElement("div");
  loading.className = "generating-card";
  loading.setAttribute("aria-busy", "true");
  const head = document.createElement("div");
  head.className = "generating-card-head";
  const sp = document.createElement("progress");
  sp.className = "tb-spinner tb-spinner-sm";
  sp.setAttribute("aria-label", "Loading");
  const strong = document.createElement("strong");
  strong.textContent = title;
  head.append(sp, strong);
  const p = document.createElement("p");
  p.className = "muted tiny";
  p.textContent = subtitle;
  loading.append(head, p);
  return loading;
}

const STORAGE_PREFIX = "decisions.";
const PROPOSAL_FENCE = "decisions-proposal";

const REVERSIBILITY_META = {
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
    hint: "Big commitment — take it one small step at a time, no rush.",
    badgeClass: "badge-danger",
  },
};

const QUICK_STEPS = [
  { num: 1, title: "Unload" },
  { num: 2, title: "Compare" },
  { num: 3, title: "Commit" },
];

const DEEP_STEPS = [
  { num: 1, title: "Unload" },
  { num: 2, title: "Options" },
  { num: 3, title: "Priorities" },
  { num: 4, title: "Compare" },
  { num: 5, title: "Commit" },
];

const GUIDED_STEPS = [
  { num: 1, key: "frame", title: "Frame" },
  { num: 2, key: "options", title: "Options" },
  { num: 3, key: "priorities", title: "Priorities" },
  { num: 4, key: "rank", title: "Rank" },
  { num: 5, key: "check", title: "Compare" },
  { num: 6, key: "decide", title: "Decide" },
];

function stepsForMode(mode) {
  if (mode === "guided") return GUIDED_STEPS;
  return mode === "deep" ? DEEP_STEPS : QUICK_STEPS;
}

function modeLabel(mode) {
  if (mode === "guided") return "Guided";
  return mode === "deep" ? "Deep" : "Quick";
}

const state = {
  user: null,
  profile: null,
  suite: null,
  googleClientId: "",
  devBypass: false,
  today: "",
  activeTab: "work",
  templates: [],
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
  pendingDelete: null,
  pairwise: null,
  generatingOptionsFor: "",
  autoGenOptionsTried: new Set(),
  editingOptionId: "",
  addingNoteFor: null, // { optionId, kind: "pros" | "cons" }
  generatingPrioritiesFor: "",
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
  criterionClarify: new Map(),
};

let _advisorThreadsInFlight = null;
let _saveFrameTimer = null;
let _saveStressTimer = null;
let _gsiCtrl = null;
let _advisorDrawer = null;
let _chatAutoScroll = null;
let _shortcutsCtrl = null;
let _extractedGoodEnoughBar = "";

// ── Hygiene & Accessibility Helpers ──────────────────────────────────────────

function makeInput(type = "text", placeholder = "") {
  const el = document.createElement("input");
  el.type = type;
  if (placeholder) el.placeholder = placeholder;
  if (type !== "checkbox" && type !== "radio" && type !== "hidden" && type !== "range") {
    disableAutofill(el);
  }
  return el;
}

function makeTextarea(placeholder = "", rows = 2, className = "auto-textarea") {
  const el = document.createElement("textarea");
  el.rows = rows;
  if (className) el.className = className;
  if (placeholder) el.placeholder = placeholder;
  disableAutofill(el);
  return el;
}

function makeForm(className = "") {
  const form = document.createElement("form");
  form.setAttribute("autocomplete", "off");
  if (className) form.className = className;
  return form;
}

function getClientTz() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

function addDaysIso(baseIso, days) {
  const base = baseIso && /^\d{4}-\d{2}-\d{2}$/.test(baseIso) ? new Date(`${baseIso}T12:00:00Z`) : new Date();
  base.setUTCDate(base.getUTCDate() + days);
  return base.toISOString().slice(0, 10);
}

function formatShortDate(iso) {
  if (!iso) return "";
  const m = String(iso).match(/^(\d{4}-\d{2}-\d{2})/);
  return m ? m[1] : String(iso).slice(0, 10);
}

// ── API Client ───────────────────────────────────────────────────────────────

async function api(path, opts = {}) {
  const headers = {
    "X-Timezone": getClientTz(),
    ...(opts.headers || {}),
  };
  let body = opts.body;
  if (body && typeof body === "object" && !(body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(body);
  }
  const resp = await fetch(path, {
    method: opts.method || "GET",
    headers,
    body,
    credentials: "same-origin",
    keepalive: Boolean(opts.keepalive),
    signal: opts.signal,
  });
  if (resp.status === 401 && !opts.allowUnauth) {
    showAuthGate();
    throw new Error("Sign in required.");
  }
  const text = await resp.text();
  let data = {};
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { detail: text };
    }
  }
  if (!resp.ok) {
    let msg = data.error || `Request failed (${resp.status})`;
    if (typeof data.detail === "string" && data.detail) {
      msg = data.detail;
    } else if (Array.isArray(data.detail) && data.detail.length) {
      msg = data.detail.map((item) => item?.msg || JSON.stringify(item)).join("; ");
    }
    throw new Error(msg);
  }
  return data;
}

// ── Auth & Dark-Mode Google Sign-In ──────────────────────────────────────────

function ensureGoogleSignIn() {
  if (!state.googleClientId) return;
  if (!_gsiCtrl) {
    _gsiCtrl = initGoogleSignIn({
      slot: "google-signin-slot",
      clientId: state.googleClientId,
      onCredential: async (credential) => {
        const errEl = $("auth-error");
        errEl.hidden = true;
        try {
          const payload = await api("/api/auth/google", {
            method: "POST",
            body: { credential },
            allowUnauth: true,
          });
          await onAuthenticated(payload);
        } catch (err) {
          errEl.textContent = err.message || "Sign-in failed.";
          errEl.hidden = false;
        }
      },
    });
  }
  let attempts = 0;
  const tryRender = () => {
    if ($("auth-view").hidden) return;
    if (_gsiCtrl.render() || attempts >= 30) return;
    attempts += 1;
    window.setTimeout(tryRender, 180);
  };
  tryRender();
}

function showAuthGate() {
  state.user = null;
  state.suite = null;
  state.currentDecision = null;
  state.currentAnalysis = null;
  state.guideCache.clear();
  state.guideLoading.clear();
  state.guideErrors.clear();
  state.rankDraft.clear();
  state.checkAnswers.clear();
  state.checkInFlight.clear();
  state.checkGridOpen = false;
  state.commitChosenManually = false;
  state.addingNoteFor = null;
  state.criterionClarify.clear();
  if (_guidedSaveTimer) {
    clearTimeout(_guidedSaveTimer);
    _guidedSaveTimer = null;
  }
  if (_guidedDumpTimer) {
    clearTimeout(_guidedDumpTimer);
    _guidedDumpTimer = null;
  }
  for (const entry of _frameNoteTimers.values()) clearTimeout(entry.timer);
  _frameNoteTimers.clear();
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  $("suite-menu")?.setSuite?.({}, null);
  $("dev-login-wrap").hidden = !state.devBypass;
  ensureGoogleSignIn();
}

// ── URL Hash State ───────────────────────────────────────────────────────────

function syncUrlHash() {
  const params = new URLSearchParams();
  if (state.activeTab && state.activeTab !== "work") params.set("tab", state.activeTab);
  if (state.currentDecision) {
    params.set("id", state.currentDecision.id);
    if (state.currentDecision.current_step) {
      params.set("step", String(state.currentDecision.current_step));
    }
  }
  const qs = params.toString();
  const nextHash = qs ? `#${qs}` : "";
  if (window.location.hash !== nextHash) {
    window.history.replaceState(null, "", nextHash || window.location.pathname);
  }
}

async function applyUrlHash({ resetDefaults = false } = {}) {
  const raw = window.location.hash.replace(/^#/, "");
  const params = new URLSearchParams(raw);
  const tab = params.get("tab") || (resetDefaults ? "work" : state.activeTab);
  const decId = params.get("id") || "";
  const stepParam = parseInt(params.get("step") || "", 10);

  if (["work", "list", "journal", "settings"].includes(tab)) {
    setActiveTab(tab, { skipHash: true });
  }
  if (decId) {
    if (!state.currentDecision || state.currentDecision.id !== decId) {
      await openDecision(decId, { skipHash: true, overrideStep: Number.isFinite(stepParam) ? stepParam : null });
    } else if (Number.isFinite(stepParam) && stepParam !== state.currentDecision.current_step) {
      await goToStep(stepParam, { skipHash: true });
    }
  } else if (resetDefaults && state.currentDecision) {
    state.currentDecision = null;
    state.currentAnalysis = null;
    renderWorkbench();
  }
}

// ── Tab Switching ────────────────────────────────────────────────────────────

function setActiveTab(tabKey, { skipHash = false } = {}) {
  state.activeTab = tabKey;
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    const isActive = btn.dataset.tab === tabKey;
    btn.classList.toggle("active", isActive);
    btn.setAttribute("aria-selected", String(isActive));
    if (isActive) {
      scrollIntoViewSafe(btn, { inline: "center", block: "nearest", behavior: "smooth" });
    }
  });
  const mainPane = document.querySelector(".workspace-main");
  swapPanel(mainPane, () => {
    ["work", "list", "journal", "settings"].forEach((k) => {
      $(`tab-${k}`).hidden = k !== tabKey;
    });
  });
  if (tabKey === "list") renderDecisionsList();
  if (tabKey === "journal") renderCalibrationTab();
  if (tabKey === "settings") renderSettingsTab();
  if (!skipHash) syncUrlHash();
}

function updateTabBadges() {
  const activeCount = state.decisions.filter((d) => d.status === "active").length;
  const dueCount = state.calibration?.counts?.revisit_due || 0;
  const activeBadge = $("tab-badge-active");
  setCountBadge(activeBadge, activeCount);
  activeBadge.hidden = activeCount === 0;
  const dueBadge = $("tab-badge-due");
  setCountBadge(dueBadge, dueCount);
  dueBadge.hidden = dueCount === 0;
}

// ── Data Loaders ─────────────────────────────────────────────────────────────

async function refreshDecisions() {
  const data = await api("/api/decisions");
  state.decisions = data.decisions || [];
  state.calibration = data.calibration || null;
  updateTabBadges();
  renderStartResumeStrip();
  if (state.activeTab === "list") renderDecisionsList();
  if (state.activeTab === "journal") renderCalibrationTab();
}

async function openDecision(decisionId, { skipHash = false, overrideStep = null } = {}) {
  try {
    const data = await api(`/api/decisions/${encodeURIComponent(decisionId)}`);
    setCurrentBundle(data.decision, data.analysis);
    if (overrideStep !== null) {
      const maxStep = stepsForMode(state.currentDecision.mode).length;
      state.currentDecision.current_step = Math.max(1, Math.min(maxStep, overrideStep));
    }
    setActiveTab("work", { skipHash: true });
    renderWorkbench();
    renderAdvisorQuickChips();
    if (!skipHash) syncUrlHash();
  } catch (err) {
    showToast(err.message || "Could not load decision.");
  }
}

function setCurrentBundle(decision, analysis) {
  const sameDecision = state.currentDecision?.id === decision.id;
  if (!sameDecision) {
    state.editingOptionId = "";
    state.addingNoteFor = null;
    state.editingCriterionId = "";
    state.checkGridOpen = false;
    state.commitChosenManually = false;
    state.criterionClarify.clear();
  }
  state.currentDecision = decision;
  state.currentAnalysis = analysis;
  const activeOpts = (decision.options || []).filter((o) => o.status === "active");
  const prevDraft = sameDecision && decision.status === "active" ? state.commitDraft : null;
  const prevChosenValid =
    state.commitChosenManually && prevDraft?.chosen_option_id && activeOpts.some((o) => o.id === prevDraft.chosen_option_id);
  const defaultChosen =
    decision.chosen_option_id ||
    (prevChosenValid ? prevDraft.chosen_option_id : "") ||
    analysis?.leader_id ||
    (activeOpts[0] ? activeOpts[0].id : "");
  state.commitDraft = {
    chosen_option_id: defaultChosen,
    decision_reason: decision.decision_reason || prevDraft?.decision_reason || "",
    first_step: decision.first_step || prevDraft?.first_step || "",
    pivot_trigger: decision.pivot_trigger || prevDraft?.pivot_trigger || "",
    confidence: decision.confidence || prevDraft?.confidence || 4,
    revisit_date: decision.revisit_date || prevDraft?.revisit_date || "",
  };
  const critCount = (decision.criteria || []).length;
  if (state.scoreFocusIndex >= critCount) {
    state.scoreFocusIndex = Math.max(0, critCount - 1);
  }
}

function needsPairwiseCheck(dec) {
  return Boolean(
    dec &&
      dec.mode === "deep" &&
      dec.status === "active" &&
      (dec.criteria || []).length >= 2 &&
      !dec.pairwise_completed_at,
  );
}

async function goToStep(stepNum, { skipHash = false, bypassPairwiseGuard = false } = {}) {
  const dec = state.currentDecision;
  if (!dec) return;
  const maxStep = stepsForMode(dec.mode).length;
  const target = Math.max(1, Math.min(maxStep, stepNum));

  // Flush any pending debounced Step 1 edits before moving on so Step 2 sees the latest context
  if (dec.mode === "guided" && Number(dec.current_step) === 1 && target !== 1) {
    await flushGuidedStep1Saves(dec);
  }
  if (dec.mode === "guided" && Number(dec.current_step) === 4 && target !== 4 && _pendingRankSave) {
    await _pendingRankSave;
  }

  // Guided: the Rank step's forced choices set the priority order, so ask before moving past it
  if (
    dec.mode === "guided" &&
    dec.status === "active" &&
    Number(dec.current_step) === 4 &&
    target > 4
  ) {
    if (state.guideLoading.has(guideKey(dec.id, "rank"))) {
      showToast("Still finding the trade-offs — give it a moment.");
      return;
    }
    if (!rankQuestionsComplete(dec)) {
      showToast("Pick a side for each comparison (or “About equal”) — that sets your priority order.");
      return;
    }
  }

  // Force Pairwise Priority Check before advancing past Step 3 in Deep mode
  if (!bypassPairwiseGuard && target >= 4 && needsPairwiseCheck(dec)) {
    openPairwiseDialog(dec, { advanceToStep: target });
    return;
  }

  dec.current_step = target;
  renderWorkbench();
  if (!skipHash) syncUrlHash();
  try {
    const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}`, {
      method: "PATCH",
      body: { current_step: target },
    });
    setCurrentBundle(data.decision, data.analysis);
  } catch {
    // non-fatal step persistence error
  }
}

// ── Start View & Templates ───────────────────────────────────────────────────

function renderStartResumeStrip() {
  const strip = $("resume-strip");
  const list = $("resume-list");
  list.replaceChildren();
  const active = state.decisions.filter((d) => d.status === "active").slice(0, 3);
  strip.hidden = active.length === 0;
  for (const d of active) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "resume-chip";
    const title = document.createElement("span");
    title.className = "resume-chip-title";
    title.textContent = d.title;
    const meta = document.createElement("span");
    meta.className = "muted tiny";
    const totalSteps = stepsForMode(d.mode).length;
    meta.textContent = `${modeLabel(d.mode)} · Step ${d.current_step}/${totalSteps} · ${d.option_count} options`;
    btn.append(title, meta);
    btn.addEventListener("click", () => openDecision(d.id));
    list.append(btn);
  }
}

function renderTemplatesGrid() {
  const grid = $("templates-grid");
  grid.replaceChildren();
  for (const tpl of state.templates) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "template-card";
    const head = document.createElement("div");
    head.className = "template-card-head";
    const title = document.createElement("span");
    title.className = "template-card-title";
    title.textContent = tpl.name;
    const badge = document.createElement("span");
    const tplMode = state.startMode === "guided" ? "guided" : tpl.mode;
    badge.className = `badge ${tplMode === "quick" ? "" : "badge-accent"}`;
    badge.textContent = modeLabel(tplMode);
    head.append(title, badge);
    const desc = document.createElement("p");
    desc.className = "muted tiny";
    desc.textContent = tpl.tagline;
    btn.append(head, desc);
    btn.addEventListener("click", async () => {
      try {
        const dump = $("start-dump").value.trim();
        const data = await api("/api/decisions", {
          method: "POST",
          body: {
            title: dump && dump.length <= 120 && !dump.includes("\n") ? dump : tpl.name,
            mode: state.startMode === "guided" ? "guided" : tpl.mode,
            template_key: tpl.key,
            reversibility: tpl.reversibility,
            brain_dump: dump && (dump.length > 120 || dump.includes("\n")) ? dump : "",
          },
        });
        $("start-dump").value = "";
        setCurrentBundle(data.decision, data.analysis);
        await refreshDecisions();
        renderWorkbench();
        renderAdvisorQuickChips();
        syncUrlHash();
      } catch (err) {
        showToast(err.message || "Could not start template.");
      }
    });
    grid.append(btn);
  }
}

// ── Active Decision Workbench Renderer ───────────────────────────────────────

let _lastWorkbenchStepKey = "";

function scrollStepRailToPill(rail, pill, { animate = true } = {}) {
  if (!rail || !pill) return;
  const targetLeft = Math.max(0, pill.offsetLeft - (rail.clientWidth - pill.offsetWidth) / 2);
  const behavior = animate && !prefersReducedMotion() ? "smooth" : "instant";
  if (typeof rail.scrollTo === "function") {
    rail.scrollTo({ left: targetLeft, behavior });
  } else {
    rail.scrollLeft = targetLeft;
  }
}

function renderWorkbench() {
  const startView = $("work-start-view");
  const activeView = $("work-active-view");
  const tabWork = $("tab-work");
  const mainPane = document.querySelector(".workspace-main");
  const dec = state.currentDecision;

  if (!dec) {
    _lastWorkbenchStepKey = "";
    swapPanel(tabWork, () => {
      startView.hidden = false;
      activeView.hidden = true;
    });
    renderStartResumeStrip();
    return;
  }

  const wasStartVisible = !startView.hidden;
  const steps = stepsForMode(dec.mode);
  const curStep = Math.max(1, Math.min(steps.length, Number(dec.current_step) || 1));
  const nextStepKey = `${dec.id}:${dec.mode}:${curStep}`;
  const stepChanged = nextStepKey !== _lastWorkbenchStepKey;
  _lastWorkbenchStepKey = nextStepKey;

  const commitWorkbenchDom = () => {
    preserveViewportState(
      mainPane,
      () => {
        if (wasStartVisible) {
          swapPanel(tabWork, () => {
            startView.hidden = true;
            activeView.hidden = false;
          });
        } else {
          startView.hidden = true;
          activeView.hidden = false;
        }

        const revMeta = REVERSIBILITY_META[dec.reversibility] || REVERSIBILITY_META.two_way;
        const modeBadge = $("dec-mode-badge");
        modeBadge.textContent = modeLabel(dec.mode);
        modeBadge.className = `badge ${dec.mode === "quick" ? "" : "badge-accent"}`;

        const revBadge = $("dec-rev-badge");
        revBadge.textContent = revMeta.label;
        revBadge.className = `badge ${revMeta.badgeClass}`;

        const statusBadge = $("dec-status-badge");
        statusBadge.textContent = dec.status === "decided" ? "Decided" : dec.status === "archived" ? "Archived" : "Active";
        statusBadge.className = `badge ${dec.status === "decided" ? "badge-ok" : ""}`;

        const deadlineEl = $("dec-deadline-meta");
        if (dec.deadline) {
          deadlineEl.textContent = `Deadline: ${dec.deadline}`;
          deadlineEl.hidden = false;
        } else {
          deadlineEl.hidden = true;
        }

        $("dec-title-heading").textContent = dec.title;
        const pinnedEl = $("dec-pinned-question");
        pinnedEl.textContent = dec.core_question && dec.core_question !== dec.title ? dec.core_question : "";
        pinnedEl.hidden = !pinnedEl.textContent;

        $("dec-promote-btn").hidden = dec.mode !== "quick" || dec.status !== "active";

        // Step rail (preserve horizontal scroll; only scroll horizontally when the active step changed)
        const rail = $("step-rail");
        const prevRailScrollLeft = rail.scrollLeft;
        rail.replaceChildren();
        let currentStepBtn = null;
        for (const s of steps) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = `step-pill${s.num === curStep ? " current" : s.num < curStep ? " done" : ""}`;
          if (s.num === curStep) {
            btn.setAttribute("aria-current", "step");
            currentStepBtn = btn;
          }
          const numSpan = document.createElement("span");
          numSpan.className = "step-num";
          if (s.num < curStep) {
            numSpan.replaceChildren(tbIcon("check", "sm"));
          } else {
            numSpan.textContent = String(s.num);
          }
          const lblSpan = document.createElement("span");
          lblSpan.textContent = s.title;
          btn.append(numSpan, lblSpan);
          btn.addEventListener("click", () => goToStep(s.num));
          rail.append(btn);
        }
        if (stepChanged && currentStepBtn) {
          window.requestAnimationFrame(() => {
            scrollStepRailToPill(rail, currentStepBtn, { animate: !wasStartVisible });
          });
        } else {
          rail.scrollLeft = prevRailScrollLeft;
        }

        // Render active step content (ONE step at a time!)
        const surface = $("step-surface");
        surface.replaceChildren();
        _guideSlotRefresh = null;
        if (dec.mode === "guided") {
          const key = steps[curStep - 1].key;
          if (key === "frame") renderGuidedFrameStep(surface, dec);
          else if (key === "options") renderGuidedOptionsStep(surface, dec);
          else if (key === "priorities") renderGuidedPrioritiesStep(surface, dec);
          else if (key === "rank") renderGuidedRankStep(surface, dec);
          else if (key === "check") renderGuidedCheckStep(surface, dec, state.currentAnalysis);
          else renderGuidedDecideStep(surface, dec, state.currentAnalysis);
        } else if (curStep === 1) {
          renderStepFrame(surface, dec);
        } else if (dec.mode === "quick" && curStep === 2) {
          renderQuickCompareStep(surface, dec, state.currentAnalysis);
        } else if (dec.mode === "quick" && curStep === 3) {
          renderCommitStep(surface, dec, state.currentAnalysis);
        } else if (dec.mode === "deep" && curStep === 2) {
          renderDeepOptionsStep(surface, dec);
        } else if (dec.mode === "deep" && curStep === 3) {
          renderDeepCriteriaStep(surface, dec);
        } else if (dec.mode === "deep" && curStep === 4) {
          renderDeepScoreStep(surface, dec, state.currentAnalysis);
        } else {
          renderCommitStep(surface, dec, state.currentAnalysis);
        }

        // Step footer navigation
        $("step-prev-btn").hidden = curStep <= 1;
        const nextBtn = $("step-next-btn");
        nextBtn.hidden = curStep >= steps.length;
        const nextLabel =
          dec.mode === "guided" && curStep < steps.length
            ? `Next: ${steps[curStep].title}`
            : dec.mode === "deep" && curStep === 3 && needsPairwiseCheck(dec)
              ? "Rank Priorities (2 at a Time)"
              : "Next Step";
        setLabelWithIcon(nextBtn, nextLabel, "arrow-right");
        $("step-progress-label").textContent = `Step ${curStep} of ${steps.length} · ${steps[curStep - 1].title}`;
      },
      { focusContainer: tabWork },
    );
  };

  commitTransition(commitWorkbenchDom, { label: "decisions:workbench" });
}

// ── Step 1: Unload & Frame (Calm, Minimal, Anti-Paralysis) ───────────────────

function renderStepFrame(container, dec) {
  const card = document.createElement("div");
  card.className = "card";

  const head = document.createElement("div");
  head.className = "card-head";
  const headText = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.textContent = "Step 1 · Unload Your Head";
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  sub.textContent = "Optional brain dump — jot whatever is on your mind, then move to Step 2 or ask the adviser to help untangle it.";
  headText.append(h3, sub);
  head.append(headText);
  card.append(head);

  const queueSave = (patch) => {
    if (_saveFrameTimer) clearTimeout(_saveFrameTimer);
    _saveFrameTimer = window.setTimeout(async () => {
      try {
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}`, {
          method: "PATCH",
          body: patch,
        });
        setCurrentBundle(data.decision, data.analysis);
        $("dec-title-heading").textContent = data.decision.title;
        const pinnedEl = $("dec-pinned-question");
        pinnedEl.textContent =
          data.decision.core_question && data.decision.core_question !== data.decision.title
            ? data.decision.core_question
            : "";
        pinnedEl.hidden = !pinnedEl.textContent;
        refreshDecisions();
      } catch {
        // silent retry on next edit
      }
    }, 450);
  };

  // 1. Calm single brain dump box (avoid echoing the title back into the box!)
  const dumpField = document.createElement("div");
  dumpField.className = "field";
  const dumpLbl = document.createElement("label");
  dumpLbl.textContent = "What's swirling in your head about this?";
  const dumpTa = makeTextarea(
    "Optional: half-formed thoughts, constraints, or gut feelings.",
    4,
  );
  const initialDump = (dec.brain_dump || "").trim();
  dumpTa.value = initialDump === (dec.title || "").trim() ? "" : dec.brain_dump || "";
  dumpTa.addEventListener("input", () => {
    dec.brain_dump = dumpTa.value;
    queueSave({ brain_dump: dumpTa.value });
  });

  // Gentle clickable thought-starter chips so a blank box isn't intimidating
  const helpers = document.createElement("div");
  helpers.className = "prompt-helpers";
  for (const [chipLabel, starterText] of [
    ["+ What pulls me toward it", "What pulls me toward this: "],
    ["+ What holds me back", "What holds me back or scares me: "],
    ["+ What happens if I wait", "If I wait / do nothing for now: "],
  ]) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "tb-chip";
    chip.textContent = chipLabel;
    chip.addEventListener("click", () => {
      const prefix = dumpTa.value.trim() ? `${dumpTa.value.trimEnd()}\n` : "";
      dumpTa.value = `${prefix}${starterText}`;
      dec.brain_dump = dumpTa.value;
      queueSave({ brain_dump: dumpTa.value });
      dumpTa.focus();
      dumpTa.setSelectionRange(dumpTa.value.length, dumpTa.value.length);
    });
    helpers.append(chip);
  }
  dumpField.append(dumpLbl, dumpTa, helpers);

  // 2. Optional Adviser assist (on-demand only — Quick & Deep are manual-first)
  const nudge = document.createElement("div");
  nudge.className = "calm-nudge";
  const nudgeTxt = document.createElement("span");
  nudgeTxt.className = "tiny";
  nudgeTxt.textContent = "Want the adviser to turn your notes into a starting board?";
  const nudgeBtns = document.createElement("div");
  nudgeBtns.className = "action-row";

  const untangleBtn = document.createElement("button");
  untangleBtn.type = "button";
  untangleBtn.className = "btn btn-ai btn-sm";
  setLabelWithRobotIcon(untangleBtn, "Draft Board");
  untangleBtn.addEventListener("click", () => {
    openAdvisorWithPrompt(
      "Draft starter lists for this decision right now (3–4 concrete options and 3–5 priorities) using 1-click proposals so I can just keep, edit, or delete them. Do not ask open-ended questions.",
    );
  });

  nudgeBtns.append(untangleBtn);
  nudge.append(nudgeTxt, nudgeBtns);

  card.append(dumpField, nudge);

  // 4. Everything secondary tucked cleanly behind ONE collapsed disclosure (NEVER open by default)
  const extra = document.createElement("details");
  extra.className = "disclosure-card";
  const sum = document.createElement("summary");
  sum.textContent = "Optional details · rename, deadline, boundaries";
  const body = document.createElement("div");
  body.className = "disclosure-body";

  const titleField = document.createElement("div");
  titleField.className = "field";
  const titleLbl = document.createElement("label");
  titleLbl.textContent = "Decision title";
  const titleIn = makeInput("text", "Short recognizable title");
  titleIn.value = dec.title || "";
  titleIn.addEventListener("input", () => {
    dec.title = titleIn.value;
    queueSave({ title: titleIn.value });
  });
  titleField.append(titleLbl, titleIn);

  const qField = document.createElement("div");
  qField.className = "field";
  const qLbl = document.createElement("label");
  qLbl.textContent = "Specific question (optional subtitle)";
  const qIn = makeInput("text", "Only needed if you want a more specific question pinned below the title");
  qIn.value = dec.core_question && dec.core_question !== dec.title ? dec.core_question : "";
  qIn.addEventListener("input", () => {
    dec.core_question = qIn.value;
    queueSave({ core_question: qIn.value });
  });
  qField.append(qLbl, qIn);

  const barField = document.createElement("div");
  barField.className = "field";
  const barLbl = document.createElement("label");
  barLbl.textContent = "What would feel 'good enough'?";
  const barIn = makeInput("text", "e.g. A path I feel calm trying for a year");
  barIn.value = dec.good_enough_bar || "";
  barIn.addEventListener("input", () => {
    dec.good_enough_bar = barIn.value;
    queueSave({ good_enough_bar: barIn.value });
  });
  barField.append(barLbl, barIn);

  const dlField = document.createElement("div");
  dlField.className = "field";
  const dlLbl = document.createElement("label");
  dlLbl.textContent = "Deadline";
  const dlIn = makeInput("text", "e.g. Application due March 15");
  dlIn.value = dec.deadline || "";
  dlIn.addEventListener("input", () => {
    dec.deadline = dlIn.value;
    queueSave({ deadline: dlIn.value });
  });
  dlField.append(dlLbl, dlIn);

  const oosField = document.createElement("div");
  oosField.className = "field";
  const oosLbl = document.createElement("label");
  oosLbl.textContent = "Not trying to solve right now";
  const oosIn = makeInput("text", "e.g. Don't need to figure out my whole 10-year career today");
  oosIn.value = dec.out_of_scope || "";
  oosIn.addEventListener("input", () => {
    dec.out_of_scope = oosIn.value;
    queueSave({ out_of_scope: oosIn.value });
  });
  oosField.append(oosLbl, oosIn);

  body.append(titleField, qField, barField, dlField, oosField);
  extra.append(sum, body);
  card.append(extra);
  container.append(card);
}

// ── Guided Mode (adviser-led, one forced choice at a time) ───────────────────

function guideKey(decId, step) {
  return `${decId}:${step}`;
}

function currentGuidedStepKey(dec) {
  if (!dec || dec.mode !== "guided") return "";
  const idx = Math.max(1, Math.min(GUIDED_STEPS.length, Number(dec.current_step) || 1)) - 1;
  return GUIDED_STEPS[idx]?.key || "";
}

// Upstream-input signature per step so returning after editing an earlier step auto-refreshes,
// while editing inside the current step never spams Gemini on every keystroke or click.
function clientGuideSig(dec, step) {
  if (!dec) return "";
  if (step === "frame") return dec.id;
  const framePart = JSON.stringify([
    dec.title || "",
    dec.core_question || "",
    dec.brain_dump || "",
    dec.reversibility || "",
    dec.deadline || "",
    Object.entries(dec.guided?.frame_answers || {}).sort(),
  ]);
  if (step === "options") return framePart;
  const optsPart = JSON.stringify(
    (dec.options || [])
      .map((o) => [o.id, o.title, o.summary || "", o.pros || [], o.cons || [], o.status])
      .sort((a, b) => a[0].localeCompare(b[0])),
  );
  if (step === "priorities") return `${framePart}|${optsPart}`;
  const critsPart = JSON.stringify(
    (dec.criteria || [])
      .map((c) => [c.id, c.name, c.description || "", Boolean(c.is_dealbreaker)])
      .sort((a, b) => a[0].localeCompare(b[0])),
  );
  const scoresPart = JSON.stringify(
    (dec.scores || [])
      .map((s) => `${s.option_id}|${s.criterion_id}|${s.score}|${s.dealbreaker_failed ? 1 : 0}`)
      .sort(),
  );
  if (step === "rank") return `${framePart}|${optsPart}|${critsPart}|${scoresPart}`;
  const weightsPart = JSON.stringify(
    (dec.criteria || []).map((c) => [c.id, Number(c.weight)]).sort((a, b) => a[0].localeCompare(b[0])),
  );
  if (step === "check") return `${framePart}|${optsPart}|${critsPart}|${weightsPart}`;
  const gutPart = JSON.stringify(
    (dec.options || []).map((o) => [o.id, o.gut_reaction || ""]).sort((a, b) => a[0].localeCompare(b[0])),
  );
  return `${framePart}|${optsPart}|${critsPart}|${weightsPart}|${scoresPart}|${gutPart}`;
}

function getGuideData(decId, step) {
  const entry = state.guideCache.get(guideKey(decId, step));
  return entry ? entry.data : undefined;
}

let _guideSlotRefresh = null;
let _guideSlotEl = null;
let _guidedQuestionInput = null;
let _guidedSaveTimer = null;
let _guidedDumpTimer = null;
let _guidedPendingTitle = null;
let _guidedPendingDump = null;
const _pendingStep1Saves = new Set();
const _frameNoteTimers = new Map();
let _pendingRankSave = null;

function splitFrameAnswer(raw, choices = []) {
  const val = String(raw || "").trim();
  if (!val) return { choice: "", note: "" };
  for (const c of choices) {
    if (val === c) return { choice: c, note: "" };
    if (val.startsWith(`${c} — `)) return { choice: c, note: val.slice(c.length + 3).trim() };
  }
  return { choice: "", note: val };
}

function composeFrameAnswer(choice, note) {
  const c = String(choice || "").trim();
  const n = String(note || "").trim();
  if (c && n) return `${c} — ${n}`;
  return c || n;
}

function trackStep1Save(promise) {
  _pendingStep1Saves.add(promise);
  promise.finally(() => _pendingStep1Saves.delete(promise));
  return promise;
}

async function flushGuidedStep1Saves(dec) {
  const patch = {};
  if (_guidedSaveTimer) {
    clearTimeout(_guidedSaveTimer);
    _guidedSaveTimer = null;
    if (_guidedPendingTitle && _guidedPendingTitle.decId === dec.id && _guidedPendingTitle.val) {
      patch.title = _guidedPendingTitle.val;
    }
    _guidedPendingTitle = null;
  }
  if (_guidedDumpTimer) {
    clearTimeout(_guidedDumpTimer);
    _guidedDumpTimer = null;
    if (_guidedPendingDump && _guidedPendingDump.decId === dec.id) {
      patch.brain_dump = _guidedPendingDump.val;
    }
    _guidedPendingDump = null;
  }
  if (_frameNoteTimers.size > 0) {
    const flushedAnswers = {};
    for (const [q, entry] of _frameNoteTimers.entries()) {
      clearTimeout(entry.timer);
      if (entry.decId === dec.id) flushedAnswers[q] = entry.val;
    }
    _frameNoteTimers.clear();
    if (Object.keys(flushedAnswers).length > 0) {
      trackStep1Save(
        api(`/api/decisions/${encodeURIComponent(dec.id)}/guided/frame`, {
          method: "POST",
          body: { answers: flushedAnswers },
        })
          .then((data) => {
            if (state.currentDecision?.id === dec.id) {
              const keepStep = state.currentDecision.current_step;
              setCurrentBundle({ ...data.decision, current_step: keepStep }, data.analysis);
            }
          })
          .catch(() => {}),
      );
    }
  }
  if (Object.keys(patch).length > 0) {
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}`, { method: "PATCH", body: patch });
      if (state.currentDecision?.id === dec.id) setCurrentBundle(data.decision, data.analysis);
    } catch {
      // non-fatal
    }
  }
  if (_pendingStep1Saves.size > 0) {
    await Promise.allSettled([..._pendingStep1Saves]);
  }
}

async function loadGuide(dec, step, { refresh = false } = {}) {
  if (!dec) return;
  const key = guideKey(dec.id, step);
  if (state.guideLoading.has(key)) return;
  const prevOptCount = (dec.options || []).length;
  const prevCritCount = (dec.criteria || []).length;
  let boardGrew = false;
  state.guideLoading.add(key);
  state.guideErrors.delete(key);
  refreshGuideOrWorkbench(dec.id, step);
  try {
    const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/guide`, {
      method: "POST",
      body: { step, refresh },
    });
    const nextDec = data.decision || dec;
    boardGrew = (nextDec.options || []).length !== prevOptCount || (nextDec.criteria || []).length !== prevCritCount;
    const sig = clientGuideSig(nextDec, step);
    state.guideCache.set(key, { sig, data: data.guide || {} });
    // Only apply the returned bundle if the user is still viewing this exact decision & step
    // (never yank the user back to an earlier step if they already navigated forward).
    if (state.currentDecision?.id === dec.id && currentGuidedStepKey(state.currentDecision) === step) {
      setCurrentBundle(data.decision, data.analysis);
    }
  } catch (err) {
    state.guideErrors.set(key, err.message || "The guide could not load.");
  } finally {
    state.guideLoading.delete(key);
    if (state.currentDecision?.id === dec.id && currentGuidedStepKey(state.currentDecision) === step) {
      refreshGuideOrWorkbench(dec.id, step, { forceFull: boardGrew });
    }
  }
}

// Frame/Options/Priorities only repaint the guide card so typing elsewhere isn't interrupted,
// unless the call itself drafted new options/priorities onto the board.
function refreshGuideOrWorkbench(decId, step, { forceFull = false } = {}) {
  if (state.currentDecision?.id !== decId || currentGuidedStepKey(state.currentDecision) !== step) return;
  const lightweight = !forceFull && (step === "frame" || step === "options" || step === "priorities");
  if (lightweight && _guideSlotRefresh && _guideSlotEl?.isConnected) {
    _guideSlotRefresh();
  } else {
    renderWorkbench();
  }
}

function ensureGuide(dec, step) {
  const key = guideKey(dec.id, step);
  const sig = clientGuideSig(dec, step);
  const cached = state.guideCache.get(key);
  const stale = !cached || cached.sig !== sig;
  if (stale && !state.guideLoading.has(key) && !state.guideErrors.has(key)) {
    window.queueMicrotask(() => loadGuide(dec, step));
  }
}

function guideLoadingText(step, dec) {
  if (step === "options") {
    return (dec?.options || []).length === 0
      ? "Drafting starter options from your question & answers…"
      : "Looking over your options for gaps or new angles…";
  }
  if (step === "priorities") {
    return (dec?.criteria || []).length === 0
      ? "Drafting priorities that separate your options…"
      : "Looking over your priorities for missing angles…";
  }
  return (
    {
      frame: "Reading your question…",
      rank: "Rating each option against your priorities and finding where they pull against each other… this can take a little while.",
      check: "Finding the few ratings that decide the result…",
      decide: "Looking at where this landed…",
    }[step] || "Thinking…"
  );
}

function buildGuideCard(dec, step, renderBody, { title = "", refreshLabel = "" } = {}) {
  const card = document.createElement("div");
  card.className = "card guide-card";
  card.setAttribute("aria-live", "polite");
  _guideSlotEl = card;

  const paint = () => {
    card.replaceChildren();
    const key = guideKey(dec.id, step);
    const loading = state.guideLoading.has(key);
    const err = state.guideErrors.get(key);
    const data = getGuideData(dec.id, step);
    const cur = state.currentDecision && state.currentDecision.id === dec.id ? state.currentDecision : dec;

    const head = document.createElement("div");
    head.className = "guide-head";
    const eyebrow = document.createElement("span");
    eyebrow.className = "eyebrow";
    eyebrow.textContent = title || "Guide";
    const again = document.createElement("button");
    again.type = "button";
    again.className = "btn btn-ghost btn-sm";
    if (loading) {
      again.textContent = "Looking…";
    } else {
      setLabelWithIcon(again, refreshLabel || "Look again", "retry", "start");
    }
    again.disabled = loading;
    again.addEventListener("click", () => loadGuide(cur, step, { refresh: true }));
    head.append(eyebrow, again);
    card.append(head);

    if (loading && !data) {
      const p = document.createElement("div");
      p.className = "guide-loading muted";
      p.setAttribute("aria-busy", "true");
      const sp = document.createElement("progress");
      sp.className = "tb-spinner tb-spinner-sm";
      sp.setAttribute("aria-label", "Loading guide");
      const txt = document.createElement("span");
      txt.textContent = guideLoadingText(step, cur);
      p.append(sp, txt);
      card.append(p);
      return;
    }
    if (err && !data) {
      const p = document.createElement("p");
      p.className = "muted tiny";
      p.textContent = err;
      const retry = document.createElement("button");
      retry.type = "button";
      retry.className = "btn btn-secondary btn-sm";
      retry.textContent = "Try again";
      retry.addEventListener("click", () => loadGuide(cur, step, { refresh: true }));
      card.append(p, retry);
      return;
    }
    if (!data) return;
    if (data.observation) {
      const note = document.createElement("p");
      note.className = "guide-note";
      note.textContent = data.observation;
      card.append(note);
    }
    renderBody(card, data, cur);
  };

  _guideSlotRefresh = paint;
  paint();
  return card;
}

function makeChoiceChip(label, pressed, onClick) {
  const chip = document.createElement("button");
  chip.type = "button";
  chip.className = "tb-chip";
  chip.textContent = label;
  chip.setAttribute("aria-pressed", String(Boolean(pressed)));
  chip.addEventListener("click", onClick);
  return chip;
}

function stepCardHead(title, subText) {
  const head = document.createElement("div");
  head.className = "card-head";
  const wrap = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.textContent = title;
  wrap.append(h3);
  if (subText) {
    const sub = document.createElement("p");
    sub.className = "muted tiny";
    sub.textContent = subText;
    wrap.append(sub);
  }
  head.append(wrap);
  return head;
}

async function saveFrameAnswer(dec, question, answer, { refresh = true } = {}) {
  return trackStep1Save(
    (async () => {
      try {
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/guided/frame`, {
          method: "POST",
          body: { answers: { [question]: answer } },
        });
        if (state.currentDecision?.id === dec.id) {
          // Preserve current_step if user already moved on while this request was in flight
          const keepStep = state.currentDecision.current_step;
          setCurrentBundle({ ...data.decision, current_step: keepStep }, data.analysis);
          if (refresh && currentGuidedStepKey(state.currentDecision) === "frame" && _guideSlotRefresh) {
            _guideSlotRefresh();
          }
        }
      } catch (err) {
        showToast(err.message || "Could not save that answer.");
      }
    })(),
  );
}

async function patchDecisionQuiet(dec, patch, { rerender = false } = {}) {
  const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}`, { method: "PATCH", body: patch });
  if (state.currentDecision?.id === dec.id) {
    const keepStep = state.currentDecision.current_step;
    setCurrentBundle({ ...data.decision, current_step: keepStep }, data.analysis);
    $("dec-title-heading").textContent = data.decision.title;
    if (rerender) renderWorkbench();
    else if (currentGuidedStepKey(state.currentDecision) === "frame" && _guideSlotRefresh) _guideSlotRefresh();
  }
  return data;
}

// Step 1 · Frame
function renderGuidedFrameStep(container, dec) {
  ensureGuide(dec, "frame");

  const card = document.createElement("div");
  card.className = "card";
  card.append(stepCardHead("Step 1 · What decision needs to be made?", "One line is enough. The guide asks a few quick questions next."));

  const qField = document.createElement("div");
  qField.className = "field";
  const qIn = makeInput("text", "e.g. Should I transfer to art school this fall?");
  qIn.setAttribute("aria-label", "Decision question");
  _guidedQuestionInput = qIn;
  qIn.className = "guided-question-input";
  qIn.value = dec.title || "";
  qIn.addEventListener("input", () => {
    if (_guidedSaveTimer) clearTimeout(_guidedSaveTimer);
    const val = qIn.value.trim();
    _guidedPendingTitle = { decId: dec.id, val };
    _guidedSaveTimer = window.setTimeout(() => {
      _guidedSaveTimer = null;
      _guidedPendingTitle = null;
      if (val) trackStep1Save(patchDecisionQuiet(state.currentDecision || dec, { title: val }).catch(() => {}));
    }, 500);
  });
  qField.append(qIn);
  card.append(qField);

  // Static reversibility question (sets pace expectations without a Quick/Deep choice)
  const revWrap = document.createElement("div");
  revWrap.className = "guide-q";
  const revLbl = document.createElement("p");
  revLbl.className = "guide-q-text";
  revLbl.textContent = "How easy would this be to undo?";
  const revChips = document.createElement("div");
  revChips.className = "choice-chips";
  for (const [val, label] of [
    ["two_way", "Easy to undo"],
    ["costly", "Costly to undo"],
    ["one_way", "Hard to undo"],
  ]) {
    revChips.append(
      makeChoiceChip(label, dec.reversibility === val, async () => {
        try {
          await trackStep1Save(patchDecisionQuiet(state.currentDecision || dec, { reversibility: val }, { rerender: true }));
        } catch (err) {
          showToast(err.message || "Could not save.");
        }
      }),
    );
  }
  revWrap.append(revLbl, revChips);
  card.append(revWrap);

  const extra = document.createElement("details");
  extra.className = "disclosure-card";
  extra.open = Boolean((dec.brain_dump || "").trim());
  const sum = document.createElement("summary");
  sum.textContent = "Anything else on your mind about it? (optional)";
  const body = document.createElement("div");
  body.className = "disclosure-body";
  const dumpTa = makeTextarea("Half-formed thoughts, constraints, gut feelings…", 3);
  dumpTa.setAttribute("aria-label", "Additional notes about this decision");
  dumpTa.value = dec.brain_dump || "";
  dumpTa.addEventListener("input", () => {
    if (_guidedDumpTimer) clearTimeout(_guidedDumpTimer);
    const val = dumpTa.value;
    _guidedPendingDump = { decId: dec.id, val };
    _guidedDumpTimer = window.setTimeout(() => {
      _guidedDumpTimer = null;
      _guidedPendingDump = null;
      trackStep1Save(patchDecisionQuiet(state.currentDecision || dec, { brain_dump: val }).catch(() => {}));
    }, 600);
  });
  const dlIn = makeInput("text", "Deadline, if any (e.g. Application due March 15)");
  dlIn.setAttribute("aria-label", "Decision deadline");
  dlIn.value = dec.deadline || "";
  dlIn.addEventListener("change", () =>
    trackStep1Save(patchDecisionQuiet(state.currentDecision || dec, { deadline: dlIn.value }).catch(() => {})),
  );
  body.append(dumpTa, dlIn);
  extra.append(sum, body);
  card.append(extra);
  container.append(card);

  container.append(
    buildGuideCard(dec, "frame", (slot, data, cur) => {
      const restated = (data.restated_question || "").trim();
      if (restated && restated.toLowerCase() !== (cur.title || "").trim().toLowerCase()) {
        const row = document.createElement("div");
        row.className = "guide-suggestion";
        const txt = document.createElement("span");
        txt.textContent = `A sharper version: “${restated}”`;
        const use = document.createElement("button");
        use.type = "button";
        use.className = "btn btn-secondary btn-sm";
        use.textContent = "Use this wording";
        use.addEventListener("click", async () => {
          if (_guidedSaveTimer) {
            clearTimeout(_guidedSaveTimer);
            _guidedSaveTimer = null;
            _guidedPendingTitle = null;
          }
          const input = _guidedQuestionInput;
          if (input?.isConnected) input.value = restated.slice(0, 160);
          try {
            await trackStep1Save(patchDecisionQuiet(cur, { title: restated.slice(0, 160) }));
          } catch (err) {
            showToast(err.message || "Could not update the question.");
          }
        });
        row.append(txt, use);
        slot.append(row);
      }
      const answers = cur.guided?.frame_answers || {};
      for (const q of data.questions || []) {
        const wrap = document.createElement("div");
        wrap.className = "guide-q";
        const lbl = document.createElement("p");
        lbl.className = "guide-q-text";
        lbl.textContent = q.question;
        const chips = document.createElement("div");
        chips.className = "choice-chips";
        const current = answers[q.question] || "";
        const parsed = splitFrameAnswer(current, q.choices || []);
        const other = makeInput(
          "text",
          parsed.choice ? "Add context (optional)…" : "Add note or answer in your words…",
        );
        other.className = `choice-other${parsed.note ? " has-value" : ""}`;
        other.setAttribute("aria-label", `${q.question} — add context or answer in your words`);
        other.value = parsed.note;

        for (const choice of q.choices || []) {
          chips.append(
            makeChoiceChip(choice, parsed.choice === choice, () => {
              const prevTimer = _frameNoteTimers.get(q.question);
              if (prevTimer) {
                clearTimeout(prevTimer.timer);
                _frameNoteTimers.delete(q.question);
              }
              const nextChoice = parsed.choice === choice ? "" : choice;
              const combined = composeFrameAnswer(nextChoice, other.value.trim());
              saveFrameAnswer(cur, q.question, combined, { refresh: true });
            }),
          );
        }

        const queueNoteSave = (immediate = false) => {
          const noteVal = other.value.trim();
          other.classList.toggle("has-value", Boolean(noteVal));
          const latestCur = state.currentDecision?.id === cur.id ? state.currentDecision : cur;
          const latestParsed = splitFrameAnswer((latestCur.guided?.frame_answers || {})[q.question] || "", q.choices || []);
          const combined = composeFrameAnswer(latestParsed.choice, noteVal);
          const prev = _frameNoteTimers.get(q.question);
          if (prev) clearTimeout(prev.timer);
          if (immediate) {
            _frameNoteTimers.delete(q.question);
            saveFrameAnswer(latestCur, q.question, combined, { refresh: false });
          } else {
            const timer = window.setTimeout(() => {
              _frameNoteTimers.delete(q.question);
              saveFrameAnswer(latestCur, q.question, combined, { refresh: false });
            }, 450);
            _frameNoteTimers.set(q.question, { decId: cur.id, val: combined, timer });
          }
        };
        other.addEventListener("input", () => queueNoteSave(false));
        other.addEventListener("change", () => queueNoteSave(true));
        chips.append(other);
        wrap.append(lbl, chips);
        slot.append(wrap);
      }
    }),
  );
}

// Step 2 · Options (single unified AI call: drafts initial options + note, or spots missing angles on demand)
function renderGuidedOptionsStep(container, dec) {
  const opts = dec.options || [];
  ensureGuide(dec, "options");
  const initialDrafting = opts.length === 0 && state.guideLoading.has(guideKey(dec.id, "options"));

  container.append(
    buildGuideCard(
      dec,
      "options",
      (slot, data, cur) => {
        const have = new Set((cur.options || []).map((o) => o.title.trim().toLowerCase()));
        const fresh = (data.suggestions || []).filter((s) => !have.has(s.title.trim().toLowerCase()));
        for (const s of fresh) slot.append(buildSuggestionRow(cur, s.why, s.title, s.summary, "option"));
      },
      { refreshLabel: opts.length > 0 ? "Spot what's missing" : "Try again" },
    ),
  );
  if (!initialDrafting) {
    renderDeepOptionsStep(container, dec, { guided: true });
  }
}

// Step 3 · Priorities (single unified AI call: drafts initial priorities + note, or spots missing angles on demand)
function renderGuidedPrioritiesStep(container, dec) {
  const crits = dec.criteria || [];
  ensureGuide(dec, "priorities");
  const initialDrafting = crits.length === 0 && state.guideLoading.has(guideKey(dec.id, "priorities"));

  container.append(
    buildGuideCard(
      dec,
      "priorities",
      (slot, data, cur) => {
        const have = new Set((cur.criteria || []).map((c) => c.name.trim().toLowerCase()));
        const fresh = (data.suggestions || []).filter((s) => !have.has(s.name.trim().toLowerCase()));
        for (const s of fresh) slot.append(buildSuggestionRow(cur, s.why, s.name, s.description, "criterion"));
      },
      { refreshLabel: crits.length > 0 ? "Spot what's missing" : "Try again" },
    ),
  );
  if (!initialDrafting) {
    renderDeepCriteriaStep(container, dec, { guided: true });
  }
}

function buildSuggestionRow(dec, why, title, detail, kind) {
  const row = document.createElement("div");
  row.className = "guide-suggestion";
  const txt = document.createElement("div");
  const whyEl = document.createElement("p");
  whyEl.className = "guide-why";
  whyEl.textContent = why || "Have you considered:";
  const tEl = document.createElement("strong");
  tEl.textContent = title;
  txt.append(whyEl, tEl);
  if (detail) {
    const d = document.createElement("p");
    d.className = "muted tiny";
    d.textContent = detail;
    txt.append(d);
  }
  const add = document.createElement("button");
  add.type = "button";
  add.className = "btn btn-secondary btn-sm";
  add.textContent = kind === "option" ? "+ Add option" : "+ Add priority";
  add.addEventListener("click", async () => {
    add.disabled = true;
    try {
      const path = kind === "option" ? "options" : "criteria";
      const body = kind === "option" ? { title, summary: detail || "" } : { name: title, description: detail || "", weight: 3 };
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/${path}`, { method: "POST", body });
      setCurrentBundle(data.decision, data.analysis);
      renderWorkbench();
    } catch (err) {
      add.disabled = false;
      showToast(err.message || "Could not add it.");
    }
  });
  row.append(txt, add);
  return row;
}

// Step 4 · Rank (forced choices only where priorities conflict)
function rankPairKey(a, b) {
  return [a, b].sort().join("|");
}

function rankAnswersFor(dec) {
  if (!state.rankDraft.has(dec.id)) {
    const m = new Map();
    for (const ans of dec.guided?.rank_answers || []) m.set(rankPairKey(ans.a, ans.b), ans.winner);
    state.rankDraft.set(dec.id, m);
  }
  return state.rankDraft.get(dec.id);
}

function rankQuestionsComplete(dec) {
  if (state.guideLoading.has(guideKey(dec.id, "rank"))) return false;
  const data = getGuideData(dec.id, "rank");
  if (!data) return true;
  const qs = data.questions || [];
  const applied = new Set((dec.guided?.rank_answers || []).map((a) => rankPairKey(a.a, a.b)));
  return qs.every((q) => applied.has(rankPairKey(q.a_id, q.b_id)));
}

async function applyGuidedRank(dec, questions) {
  const answers = rankAnswersFor(dec);
  const payload = questions
    .filter((q) => answers.has(rankPairKey(q.a_id, q.b_id)))
    .map((q) => ({ a: q.a_id, b: q.b_id, winner: answers.get(rankPairKey(q.a_id, q.b_id)) }));
  const run = (async () => {
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/guided/rank`, {
        method: "POST",
        body: { answers: payload },
      });
      if (state.currentDecision?.id === dec.id) {
        const keepStep = state.currentDecision.current_step;
        setCurrentBundle({ ...data.decision, current_step: keepStep }, data.analysis);
        if (currentGuidedStepKey(state.currentDecision) === "rank") renderWorkbench();
      }
      ariaNotify("Priority order updated from your choices.");
    } catch (err) {
      showToast(err.message || "Could not apply your choices.");
    } finally {
      if (_pendingRankSave === run) _pendingRankSave = null;
    }
  })();
  _pendingRankSave = run;
  return run;
}

function renderGuidedRankStep(container, dec) {
  const crits = dec.criteria || [];
  const activeOpts = (dec.options || []).filter((o) => o.status === "active");
  if (crits.length < 2 || activeOpts.length < 2) {
    const warn = document.createElement("div");
    warn.className = "card";
    const p = document.createElement("p");
    p.textContent = "This step needs at least 2 options (Step 2) and 2 priorities (Step 3).";
    warn.append(p);
    container.append(warn);
    return;
  }
  ensureGuide(dec, "rank");

  container.append(
    buildGuideCard(
      dec,
      "rank",
      (slot, data, cur) => {
        const qs = data.questions || [];
        const answers = rankAnswersFor(cur);
        const critById = new Map((cur.criteria || []).map((c) => [c.id, c]));

        if (qs.length === 0) {
          const alt = document.createElement("div");
          alt.className = "calm-nudge";
          const t = document.createElement("span");
          t.className = "tiny";
          t.textContent = "Want to set the order anyway?";
          const b = document.createElement("button");
          b.type = "button";
          b.className = "btn btn-secondary btn-sm";
          b.textContent = "Compare every pair";
          b.addEventListener("click", () => openPairwiseDialog(cur));
          alt.append(t, b);
          slot.append(alt);
        }

        qs.forEach((q, idx) => {
          const key = rankPairKey(q.a_id, q.b_id);
          const picked = answers.get(key) || "";
          const block = document.createElement("div");
          block.className = `guide-forced${picked ? " answered" : ""}`;
          const count = document.createElement("span");
          count.className = "eyebrow";
          count.textContent = `${idx + 1} of ${qs.length}`;
          const prompt = document.createElement("p");
          prompt.className = "guide-q-text";
          prompt.textContent = q.prompt;
          const grid = document.createElement("div");
          grid.className = "pairwise-grid";
          for (const cid of [q.a_id, q.b_id]) {
            const crit = critById.get(cid);
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = `pairwise-choice${picked === cid ? " selected" : ""}`;
            btn.setAttribute("aria-pressed", String(picked === cid));
            const name = document.createElement("strong");
            name.textContent = crit?.name || (cid === q.a_id ? q.a_name : q.b_name);
            btn.append(name);
            if (crit?.description) {
              const d = document.createElement("span");
              d.className = "muted tiny";
              d.textContent = crit.description;
              btn.append(d);
            }
            btn.addEventListener("click", () => pick(cid));
            grid.append(btn);
          }
          const tie = document.createElement("button");
          tie.type = "button";
          tie.className = `btn btn-ghost btn-sm guide-tie${picked === "tie" ? " selected" : ""}`;
          tie.setAttribute("aria-pressed", String(picked === "tie"));
          tie.textContent = "About equal";
          tie.addEventListener("click", () => pick("tie"));
          block.append(count, prompt, grid, tie);
          slot.append(block);

          function pick(winner) {
            answers.set(key, winner);
            const allDone = qs.every((qq) => answers.has(rankPairKey(qq.a_id, qq.b_id)));
            renderWorkbench();
            if (allDone) {
              applyGuidedRank(cur, qs);
            }
          }
        });

        // Resulting order with interactive 1-5 sliders to fine-tune weights directly
        if (qs.length === 0 || rankQuestionsComplete(cur)) {
          const res = document.createElement("div");
          res.className = "rank-result";
          const h = document.createElement("p");
          h.className = "eyebrow";
          h.textContent = "Your priority order right now";
          const hint = document.createElement("p");
          hint.className = "muted tiny";
          hint.textContent =
            qs.length > 0
              ? "Set from your comparisons — drag any slider to fine-tune."
              : "Drag any slider to adjust importance (1–5).";
          res.append(h, hint);
          const sorted = [...(cur.criteria || [])].sort((a, b) => Number(b.weight) - Number(a.weight));
          for (const c of sorted) {
            const row = document.createElement("label");
            row.className = "rank-row";
            const name = document.createElement("span");
            name.className = "rank-row-name";
            name.textContent = c.name;
            const slider = makeInput("range");
            slider.className = "rank-slider";
            slider.min = "1";
            slider.max = "5";
            slider.step = "1";
            slider.value = String(c.weight);
            slider.setAttribute("aria-label", `Importance of ${c.name}`);
            const valEl = document.createElement("span");
            valEl.className = "rank-val num tiny muted";
            valEl.textContent = `${c.weight} / 5`;
            slider.addEventListener("input", () => {
              const v = Number(slider.value);
              valEl.textContent = `${v} / 5`;
              c.weight = v;
            });
            slider.addEventListener("change", async () => {
              const v = Number(slider.value);
              try {
                const resp = await api(
                  `/api/decisions/${encodeURIComponent(cur.id)}/criteria/${encodeURIComponent(c.id)}`,
                  { method: "PATCH", body: { weight: v } },
                );
                if (state.currentDecision?.id === cur.id) {
                  const keepStep = state.currentDecision.current_step;
                  setCurrentBundle({ ...resp.decision, current_step: keepStep }, resp.analysis);
                }
              } catch (err) {
                showToast(err.message || "Could not update weight.");
              }
            });
            row.append(name, slider, valEl);
            res.append(row);
          }
          slot.append(res);
        }
      },
      { title: "What matters more?" },
    ),
  );
}

// Step 5 · Check the calls that decide the lead
function renderGuidedCheckStep(container, dec, analysis) {
  const activeOpts = (dec.options || []).filter((o) => o.status === "active");
  if ((dec.criteria || []).length === 0 || activeOpts.length < 2) {
    const warn = document.createElement("div");
    warn.className = "card";
    const p = document.createElement("p");
    p.textContent = "This step needs at least 2 options and 1 priority.";
    warn.append(p);
    container.append(warn);
    return;
  }
  ensureGuide(dec, "check");

  renderStandingsCard(container, dec, analysis);

  container.append(
    buildGuideCard(
      dec,
      "check",
      (slot, data, cur) => {
        const qs = data.questions || [];
        const answeredKeys = new Set(cur.guided?.check_answered || []);
        const savedAnswers = cur.guided?.check_answers || {};
        const checkKey = (q) => [q.option_a, q.option_b].sort().join("|") + `|${q.criterion_id}`;
        const local = state.checkAnswers;
        qs.forEach((q, idx) => {
          const key = checkKey(q);
          const pickedVal = local.get(key) || savedAnswers[key] || "";
          const done = Boolean(pickedVal) || answeredKeys.has(key);
          const busy = state.checkInFlight.has(key);
          const block = document.createElement("div");
          block.className = `guide-forced${done ? " answered" : ""}`;
          const count = document.createElement("span");
          count.className = "eyebrow";
          count.textContent = `${idx + 1} of ${qs.length}${done ? " · Done" : ""}`;
          const prompt = document.createElement("p");
          prompt.className = "guide-q-text";
          prompt.textContent = q.prompt;
          const grid = document.createElement("div");
          grid.className = "pairwise-grid";
          for (const [side, oid, title] of [
            ["a", q.option_a, q.option_a_title],
            ["b", q.option_b, q.option_b_title],
          ]) {
            const isSel = pickedVal === oid;
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = `pairwise-choice${isSel ? " selected" : ""}`;
            btn.setAttribute("aria-pressed", String(isSel));
            btn.disabled = busy;
            const name = document.createElement("strong");
            name.textContent = title;
            btn.append(name);
            btn.addEventListener("click", () => answer(side, oid));
            grid.append(btn);
          }
          const isSame = pickedVal === "same";
          const same = document.createElement("button");
          same.type = "button";
          same.className = `btn btn-ghost btn-sm guide-tie${isSame ? " selected" : ""}`;
          same.setAttribute("aria-pressed", String(isSame));
          same.disabled = busy;
          same.textContent = "About the same";
          same.addEventListener("click", () => answer("same", "same"));
          block.append(count, prompt, grid, same);
          slot.append(block);

          async function answer(side, chosenVal) {
            if (state.checkInFlight.has(key)) return;
            const prev = local.get(key);
            state.checkInFlight.add(key);
            local.set(key, chosenVal);
            // Update buttons in-place immediately to avoid double-rendering the whole workbench
            for (const b of block.querySelectorAll("button")) {
              b.disabled = true;
            }
            same.classList.toggle("selected", chosenVal === "same");
            same.setAttribute("aria-pressed", String(chosenVal === "same"));
            let changed = false;
            try {
              const resp = await api(`/api/decisions/${encodeURIComponent(cur.id)}/guided/check`, {
                method: "POST",
                body: { option_a: q.option_a, option_b: q.option_b, criterion_id: q.criterion_id, answer: side },
              });
              if (state.currentDecision?.id === cur.id) {
                const keepStep = state.currentDecision.current_step;
                setCurrentBundle({ ...resp.decision, current_step: keepStep }, resp.analysis);
                changed = true;
              }
            } catch (err) {
              if (prev === undefined) local.delete(key);
              else local.set(key, prev);
              changed = true;
              showToast(err.message || "Could not save that call.");
            } finally {
              state.checkInFlight.delete(key);
              if (changed && state.currentDecision?.id === cur.id) renderWorkbench();
            }
          }
        });

        const allDone = qs.length > 0 && qs.every((q) => local.has(checkKey(q)) || answeredKeys.has(checkKey(q)));
        if (allDone) {
          const more = document.createElement("div");
          more.className = "calm-nudge";
          const t = document.createElement("span");
          t.className = "tiny";
          t.textContent = "The standings above now reflect your calls. Check the next-closest ones, or move on.";
          const b = document.createElement("button");
          b.type = "button";
          b.className = "btn btn-secondary btn-sm";
          b.textContent = "Check the next calls";
          b.addEventListener("click", () => loadGuide(cur, "check", { refresh: true }));
          more.append(t, b);
          slot.append(more);
        }
      },
      { title: "A few calls decide this" },
    ),
  );

  const gridDet = document.createElement("details");
  gridDet.className = "disclosure-card";
  gridDet.open = state.checkGridOpen;
  const gridSum = document.createElement("summary");
  gridSum.textContent = "See or adjust every rating";
  const gridBody = document.createElement("div");
  gridBody.className = "disclosure-body";
  gridDet.addEventListener("toggle", () => {
    state.checkGridOpen = gridDet.open;
  });
  if (gridDet.open) renderOneCriterionScorer(gridBody, dec, { quickScale: false, autoDraft: false });
  else
    gridDet.addEventListener(
      "toggle",
      () => {
        if (gridDet.open && !gridBody.childElementCount) renderOneCriterionScorer(gridBody, dec, { quickScale: false, autoDraft: false });
      },
      { once: true },
    );
  gridDet.append(gridSum, gridBody);
  container.append(gridDet);

  renderGutCheckCard(container, dec);
}

// Step 6 · Decide
function renderGuidedDecideStep(container, dec, analysis) {
  if (dec.status !== "decided") {
    ensureGuide(dec, "decide");
    container.append(
      buildGuideCard(
        dec,
        "decide",
        (slot, data) => {
          const items = data.considerations || [];
          if (items.length > 0) {
            const list = document.createElement("ul");
            list.className = "guide-considerations";
            for (const c of items) {
              const li = document.createElement("li");
              li.textContent = c.text;
              list.append(li);
            }
            slot.append(list);
          }
        },
        { title: "Before you commit" },
      ),
    );
  }
  renderCommitStep(container, dec, analysis);
}

// ── Shared Scoring & Standings Widgets ───────────────────────────────────────

function renderStandingsCard(container, dec, analysis) {
  if (!analysis || !analysis.rankings || analysis.rankings.length === 0) return;
  const card = document.createElement("div");
  card.className = "card";

  const head = document.createElement("div");
  head.className = "card-head";
  const titleWrap = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.textContent = "Current Picture";
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  sub.textContent =
    analysis.criteria_count > 0
      ? `${analysis.coverage_pct}% rated across ${analysis.criteria_count} factor${analysis.criteria_count === 1 ? "" : "s"}`
      : "Add a couple of key factors to compare cleanly.";
  titleWrap.append(h3, sub);

  const closenessMap = {
    clear_lead: ["Clear Lead", "badge-ok"],
    moderate_lead: ["Slight Lead", "badge-accent"],
    close_call: ["Close Call", "badge-warm"],
    unscored: ["Unscored", ""],
    single: ["1 Option", ""],
    none: ["Draft", ""],
  };
  const [cLabel, cCls] = closenessMap[analysis.closeness] || ["Draft", ""];
  const badge = document.createElement("span");
  badge.className = `badge ${cCls}`;
  badge.textContent = cLabel;
  head.append(titleWrap, badge);
  card.append(head);

  const list = document.createElement("div");
  list.className = "standings-list";
  for (const r of analysis.rankings) {
    const row = document.createElement("div");
    row.className = "standing-row";
    const rHead = document.createElement("div");
    rHead.className = "standing-head";

    const left = document.createElement("div");
    left.className = "inline-row";
    const name = document.createElement("strong");
    name.textContent = r.title;
    left.append(name);
    if (r.dealbreaker_failed) {
      const db = document.createElement("span");
      db.className = "badge badge-danger";
      db.textContent = "Fails Must-Have";
      db.title = "Marked as failing a Must-Have requirement";
      left.append(db);
    }
    if (r.gut_reaction) {
      const gut = document.createElement("span");
      gut.className = `badge ${r.gut_reaction === "relief" ? "badge-ok" : r.gut_reaction === "dread" ? "badge-danger" : ""}`;
      gut.textContent = `Gut: ${r.gut_reaction[0].toUpperCase() + r.gut_reaction.slice(1)}`;
      left.append(gut);
    }

    const scoreTxt = document.createElement("span");
    scoreTxt.className = "num tiny muted";
    scoreTxt.textContent = r.weighted_score !== null ? `${r.weighted_score} / 100` : "Not rated";

    rHead.append(left, scoreTxt);

    const track = document.createElement("div");
    track.className = "standing-bar-track";
    const fill = document.createElement("div");
    fill.className = `standing-bar-fill${r.dealbreaker_failed ? " failed" : ""}`;
    const barPct = r.weighted_score !== null ? Math.max(4, Math.min(100, r.weighted_score)) : 0;
    fill.style.setProperty("--bar-scale", String(barPct / 100));
    track.append(fill);

    row.append(rHead, track);
    list.append(row);
  }
  card.append(list);

  if (analysis.readiness_hints?.length) {
    const callout = document.createElement("div");
    callout.className = "hint-callout";
    callout.textContent = analysis.readiness_hints[0];
    card.append(callout);
  }

  container.append(card);
}

async function generateScoresForDecision(dec, { onlyMissing = false, missingSig = "", silent = false } = {}) {
  if (!dec || state.generatingScoresFor === dec.id) return;
  state.generatingScoresFor = dec.id;
  if (missingSig) state.autoGenScoresTried.add(missingSig);
  renderWorkbench();
  try {
    const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/scores/generate`, {
      method: "POST",
      body: { only_missing: onlyMissing },
    });
    if (state.currentDecision?.id === dec.id) {
      setCurrentBundle(data.decision, data.analysis);
    }
    if (!silent && (data.applied || 0) > 0) {
      showToast(
        onlyMissing
          ? `Filled ${data.applied} missing ratings — tap any that feel off to adjust.`
          : "Drafted starting scores — tap any rating that feels off to adjust it.",
      );
    }
  } catch (err) {
    if (!silent) showToast(err.message || "Could not draft starting scores.");
  } finally {
    if (state.generatingScoresFor === dec.id) {
      state.generatingScoresFor = "";
    }
    renderWorkbench();
  }
}

function renderOneCriterionScorer(container, dec, { quickScale = false, autoDraft = false } = {}) {
  const activeOpts = (dec.options || []).filter((o) => o.status === "active");
  const criteria = dec.criteria || [];
  if (activeOpts.length === 0 || criteria.length === 0) return;

  const scoreLookup = new Map();
  for (const s of dec.scores || []) {
    scoreLookup.set(`${s.option_id}:${s.criterion_id}`, s);
  }

  const totalPairs = activeOpts.length * criteria.length;
  const missingKeys = [];
  for (const o of activeOpts) {
    for (const c of criteria) {
      if (!scoreLookup.has(`${o.id}:${c.id}`)) {
        missingKeys.push(`${o.id}:${c.id}`);
      }
    }
  }
  const scoredCount = totalPairs - missingKeys.length;
  const missingSig = missingKeys.length > 0 ? `${dec.id}:${missingKeys.join(",")}` : "";
  const isGeneratingScores = state.generatingScoresFor === dec.id;

  if (autoDraft && missingSig && !isGeneratingScores && !state.autoGenScoresTried.has(missingSig)) {
    window.queueMicrotask(() =>
      generateScoresForDecision(dec, {
        onlyMissing: scoredCount > 0,
        missingSig,
        silent: true,
      }),
    );
  }

  const card = document.createElement("div");
  card.className = "card";

  const topHead = document.createElement("div");
  topHead.className = "card-head";
  const headLeft = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.textContent = quickScale ? "Rate One Factor at a Time" : "Score One Priority at a Time";
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  sub.textContent =
    scoredCount === 0
      ? "Rate each option on one dimension at a time, or click Draft Starting Scores."
      : "Focus on one dimension at a time — tap any rating to adjust it.";
  headLeft.append(h3, sub);

  const headActs = document.createElement("div");
  headActs.className = "action-row";
  const draftScoresBtn = document.createElement("button");
  draftScoresBtn.type = "button";
  draftScoresBtn.className = "btn btn-ai btn-sm";
  draftScoresBtn.disabled = isGeneratingScores;
  const hasMissing = missingKeys.length > 0;
  setLabelWithRobotIcon(
    draftScoresBtn,
    isGeneratingScores
      ? "Drafting..."
      : scoredCount === 0
        ? "Draft Starting Scores"
        : hasMissing
          ? "Fill Missing Scores"
          : "Re-draft Scores",
  );
  draftScoresBtn.addEventListener("click", () =>
    generateScoresForDecision(dec, { onlyMissing: scoredCount > 0 && hasMissing }),
  );

  const toggleBtn = document.createElement("button");
  toggleBtn.type = "button";
  toggleBtn.className = "btn btn-ghost btn-sm";
  toggleBtn.textContent = state.scoreViewMode === "focus" ? "Overview Grid" : "One-at-a-Time";
  toggleBtn.addEventListener("click", () => {
    state.scoreViewMode = state.scoreViewMode === "focus" ? "grid" : "focus";
    renderWorkbench();
  });
  headActs.append(draftScoresBtn, toggleBtn);
  topHead.append(headLeft, headActs);
  card.append(topHead);

  if (isGeneratingScores) {
    card.append(
      makeGeneratingCard(
        scoredCount === 0
          ? "Drafting tentative starting scores for you to react to…"
          : "Drafting scores for unscored priorities…",
        scoredCount === 0
          ? "In a moment you can step through and tweak anything that feels off."
          : "Your existing ratings stay intact — missing bubbles will fill in shortly.",
      ),
    );
    if (scoredCount === 0) {
      container.append(card);
      return;
    }
  }

  const saveScore = async (optionId, criterionId, scoreVal, dealbreakerFailed = false, note = "") => {
    const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/scores`, {
      method: "PUT",
      body: {
        option_id: optionId,
        criterion_id: criterionId,
        score: scoreVal,
        dealbreaker_failed: dealbreakerFailed,
        note,
      },
    });
    setCurrentBundle(data.decision, data.analysis);
    renderWorkbench();
  };

  if (state.scoreViewMode === "grid") {
    const wrap = document.createElement("div");
    wrap.className = "table-wrapper stackable";
    const table = document.createElement("table");
    table.className = "matrix-table";
    const thead = document.createElement("thead");
    const hr = document.createElement("tr");
    const corner = document.createElement("th");
    corner.scope = "col";
    corner.textContent = "Option";
    hr.append(corner);
    for (const c of criteria) {
      const th = document.createElement("th");
      th.scope = "col";
      th.textContent = `${c.name} (${c.weight}/5)`;
      hr.append(th);
    }
    thead.append(hr);
    const tbody = document.createElement("tbody");
    for (const o of activeOpts) {
      const tr = document.createElement("tr");
      const rth = document.createElement("th");
      rth.scope = "row";
      rth.textContent = o.title;
      tr.append(rth);
      for (const c of criteria) {
        const td = document.createElement("td");
        td.dataset.label = c.name;
        const existing = scoreLookup.get(`${o.id}:${c.id}`);
        const sel = document.createElement("select");
        sel.setAttribute("aria-label", `${o.title} on ${c.name}`);
        const optsList = quickScale
          ? [
              ["", "—"],
              ["1", "Weak"],
              ["3", "Okay"],
              ["5", "Strong"],
            ]
          : [
              ["", "—"],
              ["1", "1 · Poor"],
              ["2", "2 · Weak"],
              ["3", "3 · Okay"],
              ["4", "4 · Good"],
              ["5", "5 · Great"],
            ];
        for (const [val, lbl] of optsList) {
          const optEl = document.createElement("option");
          optEl.value = val;
          optEl.textContent = lbl;
          if (existing && String(existing.score) === val) optEl.selected = true;
          sel.append(optEl);
        }
        sel.addEventListener("change", () => {
          if (!sel.value) return;
          saveScore(o.id, c.id, Number(sel.value), Boolean(existing?.dealbreaker_failed), existing?.note || "");
        });
        td.append(sel);
        tr.append(td);
      }
      tbody.append(tr);
    }
    table.append(thead, tbody);
    wrap.append(table);
    card.append(wrap);
    container.append(card);
    return;
  }

  // Focus Mode: ONE criterion at a time
  const idx = Math.max(0, Math.min(criteria.length - 1, state.scoreFocusIndex));
  const crit = criteria[idx];

  const focusHead = document.createElement("div");
  focusHead.className = "criterion-focus-head";
  const critInfo = document.createElement("div");
  const critTitleRow = document.createElement("div");
  critTitleRow.className = "inline-row";
  const critTitle = document.createElement("strong");
  critTitle.textContent = `${idx + 1} of ${criteria.length}: ${crit.name}`;
  const wBadge = document.createElement("span");
  wBadge.className = "badge badge-accent";
  wBadge.textContent = `Weight ${crit.weight}/5`;
  critTitleRow.append(critTitle, wBadge);
  if (crit.is_dealbreaker) {
    const db = document.createElement("span");
    db.className = "badge badge-danger";
    db.textContent = "Must-Have";
    critTitleRow.append(db);
  }
  critInfo.append(critTitleRow);
  if (crit.description) {
    const d = document.createElement("p");
    d.className = "muted tiny";
    d.textContent = crit.description;
    critInfo.append(d);
  }
  if (crit.is_dealbreaker) {
    const hint = document.createElement("p");
    hint.className = "muted tiny";
    hint.textContent = "Marked Must-Have — tap 'Breaks must-have' on any option that doesn't meet this minimum bar.";
    critInfo.append(hint);
  }

  const navBtns = document.createElement("div");
  navBtns.className = "inline-row";
  const prevBtn = document.createElement("button");
  prevBtn.type = "button";
  prevBtn.className = "btn btn-secondary btn-sm";
  setLabelWithIcon(prevBtn, "Prev", "arrow-left", "start");
  prevBtn.disabled = idx === 0;
  prevBtn.addEventListener("click", () => {
    state.scoreFocusIndex = Math.max(0, idx - 1);
    renderWorkbench();
  });
  const nextBtn = document.createElement("button");
  nextBtn.type = "button";
  nextBtn.className = "btn btn-secondary btn-sm";
  setLabelWithIcon(nextBtn, "Next", "arrow-right");
  nextBtn.disabled = idx >= criteria.length - 1;
  nextBtn.addEventListener("click", () => {
    state.scoreFocusIndex = Math.min(criteria.length - 1, idx + 1);
    renderWorkbench();
  });
  navBtns.append(prevBtn, nextBtn);
  focusHead.append(critInfo, navBtns);
  card.append(focusHead);

  const rowsWrap = document.createElement("div");
  rowsWrap.className = "stack-sm";
  for (const opt of activeOpts) {
    const existing = scoreLookup.get(`${opt.id}:${crit.id}`);
    const row = document.createElement("div");
    row.className = "score-row";

    const lblWrap = document.createElement("div");
    lblWrap.className = "score-row-label";
    const oTitle = document.createElement("strong");
    oTitle.textContent = opt.title;
    lblWrap.append(oTitle);
    if (existing?.note) {
      const nEl = document.createElement("span");
      nEl.className = "muted tiny";
      nEl.textContent = existing.note;
      lblWrap.append(nEl);
    } else if (opt.summary) {
      const oSum = document.createElement("span");
      oSum.className = "muted tiny";
      oSum.textContent = opt.summary;
      lblWrap.append(oSum);
    }

    const controls = document.createElement("div");
    controls.className = "score-controls";

    const scale = quickScale
      ? [
          { score: 1, label: "Weak", tone: "warm" },
          { score: 3, label: "Okay", tone: "" },
          { score: 5, label: "Strong", tone: "ok" },
        ]
      : [
          { score: 1, label: "1", tone: "warm" },
          { score: 2, label: "2", tone: "" },
          { score: 3, label: "3", tone: "" },
          { score: 4, label: "4", tone: "" },
          { score: 5, label: "5", tone: "ok" },
        ];

    const seg = document.createElement("div");
    seg.className = "tb-segmented";
    seg.setAttribute("role", "group");
    seg.setAttribute("aria-label", `Score ${opt.title} on ${crit.name}`);
    const snappedExisting = existing
      ? quickScale
        ? Number(existing.score) <= 2
          ? 1
          : Number(existing.score) >= 4
            ? 5
            : 3
        : Number(existing.score)
      : null;
    for (const item of scale) {
      const b = document.createElement("button");
      b.type = "button";
      const isSelected = snappedExisting === item.score;
      b.setAttribute("aria-pressed", String(Boolean(isSelected)));
      if (item.tone) b.dataset.tone = item.tone;
      const sp = document.createElement("span");
      sp.textContent = item.label;
      b.append(sp);
      b.addEventListener("click", () => {
        const nextNote = existing && Number(existing.score) === item.score ? existing.note || "" : "";
        saveScore(opt.id, crit.id, item.score, Boolean(existing?.dealbreaker_failed), nextNote);
      });
      seg.append(b);
    }
    controls.append(seg);

    if (crit.is_dealbreaker) {
      const failBtn = document.createElement("button");
      failBtn.type = "button";
      const failed = Boolean(existing?.dealbreaker_failed);
      failBtn.className = `btn btn-sm ${failed ? "btn-danger" : "btn-ghost"}`;
      failBtn.setAttribute("aria-pressed", String(failed));
      if (failed) {
        const lbl = document.createElement("span");
        lbl.textContent = "Fails must-have";
        failBtn.append(tbIcon("close", "sm"), lbl);
      } else {
        const lbl = document.createElement("span");
        lbl.textContent = "Breaks must-have";
        failBtn.append(lbl);
      }
      failBtn.title = "Mark this option as failing this Must-Have requirement (moves it below viable options in standings)";
      failBtn.addEventListener("click", () => {
        saveScore(opt.id, crit.id, existing?.score || 1, !failed, existing?.note || "");
      });
      controls.append(failBtn);
    }

    row.append(lblWrap, controls);
    rowsWrap.append(row);
  }
  card.append(rowsWrap);
  container.append(card);
}

function renderGutCheckCard(container, dec) {
  const activeOpts = (dec.options || []).filter((o) => o.status === "active");
  if (activeOpts.length < 2) return;

  const card = document.createElement("div");
  card.className = "card";
  const head = document.createElement("div");
  head.className = "card-head";
  const text = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.textContent = "Gut-Check Flip";
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  sub.textContent = "Imagine a coin forced you to pick each option right now. Notice your first reaction — relief or dread?";
  text.append(h3, sub);
  head.append(text);
  card.append(head);

  const grid = document.createElement("div");
  grid.className = "gut-grid";
  for (const opt of activeOpts) {
    const gc = document.createElement("div");
    gc.className = "gut-card";
    const title = document.createElement("strong");
    title.textContent = opt.title;
    const seg = document.createElement("div");
    seg.className = "tb-segmented tb-segmented-full";
    seg.setAttribute("role", "group");
    seg.setAttribute("aria-label", `Gut reaction for ${opt.title}`);
    for (const [val, label, tone] of [
      ["relief", "Relief", "ok"],
      ["neutral", "Neutral", ""],
      ["dread", "Dread", "danger"],
    ]) {
      const b = document.createElement("button");
      b.type = "button";
      const active = opt.gut_reaction === val;
      b.setAttribute("aria-pressed", String(active));
      if (tone) b.dataset.tone = tone;
      const sp = document.createElement("span");
      sp.textContent = label;
      b.append(sp);
      b.addEventListener("click", async () => {
        const nextVal = active ? "" : val;
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options/${encodeURIComponent(opt.id)}`, {
          method: "PATCH",
          body: { gut_reaction: nextVal },
        });
        setCurrentBundle(data.decision, data.analysis);
        renderWorkbench();
      });
      seg.append(b);
    }
    gc.append(title, seg);
    grid.append(gc);
  }
  card.append(grid);
  container.append(card);
}

async function generateOptionsForDecision(dec, { count = 4, silent = false } = {}) {
  if (!dec || state.generatingOptionsFor === dec.id) return;
  state.generatingOptionsFor = dec.id;
  state.autoGenOptionsTried.add(dec.id);
  renderWorkbench();
  try {
    const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options/generate`, {
      method: "POST",
      body: { count },
    });
    if (state.currentDecision?.id === dec.id) {
      setCurrentBundle(data.decision, data.analysis);
    }
    if (!silent && (data.generated || []).length > 0) {
      showToast(`Drafted ${data.generated.length} starter options — keep, edit, or delete any.`);
    }
  } catch (err) {
    if (!silent) showToast(err.message || "Could not draft options.");
  } finally {
    if (state.generatingOptionsFor === dec.id) {
      state.generatingOptionsFor = "";
    }
    renderWorkbench();
  }
}

// ── Quick Step 2: Compare & Gut-Check ────────────────────────────────────────

function renderQuickCompareStep(container, dec, analysis) {
  const allOpts = dec.options || [];
  const allCrits = dec.criteria || [];
  const isGenOpts = state.generatingOptionsFor === dec.id;
  const isGenCrits = state.generatingPrioritiesFor === dec.id;

  // Compact Options Card (Manual-first, adviser on-demand)
  const optCard = document.createElement("div");
  optCard.className = "card";
  const optHead = document.createElement("div");
  optHead.className = "card-head";
  const optTitleWrap = document.createElement("div");
  const oh3 = document.createElement("h3");
  oh3.textContent = "Step 2 · Options (Keep to 2–4)";
  const osub = document.createElement("p");
  osub.className = "muted tiny";
  osub.textContent = "Enter the options you're weighing, or ask the adviser to suggest some.";
  optTitleWrap.append(oh3, osub);

  const optHeadActs = document.createElement("div");
  optHeadActs.className = "action-row";
  const hasStatusQuo = allOpts.some((o) => /stay|nothing|current|wait/i.test(o.title));
  if (!hasStatusQuo) {
    const sqBtn = document.createElement("button");
    sqBtn.type = "button";
    sqBtn.className = "btn btn-ghost btn-sm";
    sqBtn.textContent = "+ Stay as-is";
    sqBtn.addEventListener("click", async () => {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options`, {
        method: "POST",
        body: { title: "Stay as-is / Do nothing for now" },
      });
      setCurrentBundle(data.decision, data.analysis);
      renderWorkbench();
    });
    optHeadActs.append(sqBtn);
  }
  const genOptBtn = document.createElement("button");
  genOptBtn.type = "button";
  genOptBtn.className = "btn btn-ai btn-sm";
  genOptBtn.disabled = isGenOpts;
  setLabelWithRobotIcon(genOptBtn, isGenOpts ? "Drafting..." : allOpts.length === 0 ? "Suggest Options" : "Suggest More");
  genOptBtn.addEventListener("click", () => {
    generateOptionsForDecision(dec, { count: allOpts.length === 0 ? 3 : 2 });
  });
  optHeadActs.append(genOptBtn);
  optHead.append(optTitleWrap, optHeadActs);
  optCard.append(optHead);

  if (isGenOpts && allOpts.length === 0) {
    optCard.append(
      makeGeneratingCard(
        "Drafting starter options from your question & notes…",
        "You'll be able to edit, delete, or add your own in a moment.",
      ),
    );
  }

  if (allOpts.length > 0) {
    const optList = document.createElement("div");
    optList.className = "stack-sm";
    for (const opt of allOpts) {
      const row = document.createElement("div");
      row.className = "option-item";
      if (state.editingOptionId === opt.id) {
        const editForm = makeForm("stack-sm");
        const titleEdit = makeTextarea("Option description", 2);
        titleEdit.value = opt.title || "";
        const editActs = document.createElement("div");
        editActs.className = "action-row";
        const saveBtn = document.createElement("button");
        saveBtn.type = "submit";
        saveBtn.className = "btn btn-primary btn-sm";
        saveBtn.textContent = "Save";
        const cancelBtn = document.createElement("button");
        cancelBtn.type = "button";
        cancelBtn.className = "btn btn-ghost btn-sm";
        cancelBtn.textContent = "Cancel";
        cancelBtn.addEventListener("click", () => {
          state.editingOptionId = "";
          renderWorkbench();
        });
        editActs.append(saveBtn, cancelBtn);
        editForm.append(titleEdit, editActs);
        editForm.addEventListener("submit", async (e) => {
          e.preventDefault();
          const nextTitle = titleEdit.value.trim();
          if (!nextTitle) {
            titleEdit.focus();
            return;
          }
          saveBtn.disabled = true;
          try {
            const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options/${encodeURIComponent(opt.id)}`, {
              method: "PATCH",
              body: { title: nextTitle },
            });
            state.editingOptionId = "";
            setCurrentBundle(data.decision, data.analysis);
            renderWorkbench();
          } catch (err) {
            saveBtn.disabled = false;
            showToast(err.message || "Could not update option.");
          }
        });
        row.append(editForm);
        optList.append(row);
        continue;
      }

      const rHead = document.createElement("div");
      rHead.className = "item-head";
      const t = document.createElement("span");
      t.className = "item-title";
      t.textContent = opt.title;
      const right = document.createElement("div");
      right.className = "inline-row";
      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-ghost btn-sm";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => {
        state.editingOptionId = opt.id;
        renderWorkbench();
      });
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon btn-icon-danger";
      delBtn.setAttribute("aria-label", `Remove ${opt.title}`);
      delBtn.title = "Delete option";
      delBtn.append(makeUiIcon("close"));
      delBtn.addEventListener("click", async () => {
        try {
          const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options/${encodeURIComponent(opt.id)}`, {
            method: "DELETE",
          });
          setCurrentBundle(data.decision, data.analysis);
          renderWorkbench();
        } catch (err) {
          showToast(err.message || "Could not delete option.");
        }
      });
      right.append(editBtn, delBtn);
      rHead.append(t, right);
      row.append(rHead);
      optList.append(row);
    }
    optCard.append(optList);
  }

  const addOptForm = makeForm("textarea-add-form");
  const optInput = makeTextarea(allOpts.length === 0 ? "Add an option..." : "Add another option...", 2);
  const optFoot = document.createElement("div");
  optFoot.className = "textarea-add-foot";
  const optHint = document.createElement("span");
  optHint.className = "muted tiny";
  optHint.textContent = "Cmd/Ctrl + Enter to add";
  const optBtn = document.createElement("button");
  optBtn.type = "submit";
  optBtn.className = "btn btn-secondary btn-sm";
  optBtn.textContent = "+ Add Option";
  optFoot.append(optHint, optBtn);
  addOptForm.append(optInput, optFoot);
  optInput.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      addOptForm.requestSubmit();
    }
  });
  addOptForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const val = optInput.value.trim();
    if (!val) {
      optInput.focus();
      return;
    }
    optBtn.disabled = true;
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options`, {
        method: "POST",
        body: { title: val },
      });
      setCurrentBundle(data.decision, data.analysis);
      renderWorkbench();
    } catch (err) {
      optBtn.disabled = false;
      showToast(err.message || "Could not add option.");
    }
  });
  optCard.append(addOptForm);
  container.append(optCard);

  // Compact Key Factors Card (Manual-first, adviser on-demand)
  const critCard = document.createElement("div");
  critCard.className = "card";
  const critHead = document.createElement("div");
  critHead.className = "card-head";
  const critTitleWrap = document.createElement("div");
  const ch3 = document.createElement("h3");
  ch3.textContent = "What Actually Matters? (1–3 Key Factors)";
  const csub = document.createElement("p");
  csub.className = "muted tiny";
  csub.textContent = "Add the 1–3 factors that matter most, or ask the adviser to suggest them.";
  critTitleWrap.append(ch3, csub);
  const genCritBtn = document.createElement("button");
  genCritBtn.type = "button";
  genCritBtn.className = "btn btn-ai btn-sm";
  genCritBtn.disabled = isGenCrits;
  setLabelWithRobotIcon(genCritBtn, isGenCrits ? "Drafting..." : allCrits.length === 0 ? "Suggest Factors" : "Suggest More");
  genCritBtn.addEventListener("click", () => {
    generatePrioritiesForDecision(dec, { count: allCrits.length === 0 ? 3 : 2 });
  });
  critHead.append(critTitleWrap, genCritBtn);
  critCard.append(critHead);

  if (isGenCrits && allCrits.length === 0) {
    critCard.append(
      makeGeneratingCard(
        "Drafting key factors from your options…",
        "Delete any that don't fit or add your own below.",
      ),
    );
  }

  if (allCrits.length > 0) {
    const pillsRow = document.createElement("div");
    pillsRow.className = "action-row";
    for (const c of allCrits) {
      const pill = document.createElement("span");
      pill.className = "badge";
      const lbl = document.createElement("span");
      lbl.textContent = c.name;
      const rm = document.createElement("button");
      rm.type = "button";
      rm.className = "btn-chip-close btn-icon-danger";
      rm.setAttribute("aria-label", `Remove ${c.name}`);
      rm.append(makeUiIcon("close", "ui-icon-sm"));
      rm.addEventListener("click", async () => {
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/criteria/${encodeURIComponent(c.id)}`, {
          method: "DELETE",
        });
        setCurrentBundle(data.decision, data.analysis);
        renderWorkbench();
      });
      pill.append(lbl, rm);
      pillsRow.append(pill);
    }
    critCard.append(pillsRow);
  }

  const addCritForm = makeForm("textarea-add-form");
  const critIn = makeTextarea(allCrits.length === 0 ? "Add a key factor..." : "Add another factor...", 2);
  const critFoot = document.createElement("div");
  critFoot.className = "textarea-add-foot";
  const critBtn = document.createElement("button");
  critBtn.type = "submit";
  critBtn.className = "btn btn-secondary btn-sm";
  critBtn.textContent = "+ Add Factor";
  critFoot.append(critBtn);
  addCritForm.append(critIn, critFoot);
  critIn.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      addCritForm.requestSubmit();
    }
  });
  addCritForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const val = critIn.value.trim();
    if (!val) {
      critIn.focus();
      return;
    }
    critBtn.disabled = true;
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/criteria`, {
        method: "POST",
        body: { name: val, weight: 4 },
      });
      setCurrentBundle(data.decision, data.analysis);
      renderWorkbench();
    } catch (err) {
      critBtn.disabled = false;
      showToast(err.message || "Could not add factor.");
    }
  });
  critCard.append(addCritForm);
  container.append(critCard);

  renderOneCriterionScorer(container, dec, { quickScale: true, autoDraft: false });
  renderStandingsCard(container, dec, analysis);
  renderGutCheckCard(container, dec);
}

// ── Deep / Guided Step 2: Options + Inline Edit, Delete & Add ────────────────

function renderDeepOptionsStep(container, dec, { guided = false } = {}) {
  const allOpts = dec.options || [];
  const isGenerating = state.generatingOptionsFor === dec.id;

  const card = document.createElement("div");
  card.className = "card";
  const head = document.createElement("div");
  head.className = "card-head";
  const headText = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.textContent = "Step 2 · What Are Your Options?";
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  sub.textContent = guided
    ? "Keep the paths that fit, edit or delete the rest, and add any options of your own."
    : "Add the paths you're considering below, or ask the adviser to suggest options.";
  headText.append(h3, sub);

  const headActs = document.createElement("div");
  headActs.className = "action-row";
  const hasStatusQuo = allOpts.some((o) => /stay|nothing|current|wait/i.test(o.title));
  if (!hasStatusQuo && (!guided || allOpts.length > 0)) {
    const sqBtn = document.createElement("button");
    sqBtn.type = "button";
    sqBtn.className = "btn btn-ghost btn-sm";
    sqBtn.textContent = "+ Stay as-is";
    sqBtn.addEventListener("click", async () => {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options`, {
        method: "POST",
        body: { title: "Stay where I am for now" },
      });
      setCurrentBundle(data.decision, data.analysis);
      renderWorkbench();
    });
    headActs.append(sqBtn);
  }
  if (!guided) {
    const genOptsBtn = document.createElement("button");
    genOptsBtn.type = "button";
    genOptsBtn.className = "btn btn-ai btn-sm";
    genOptsBtn.disabled = isGenerating;
    setLabelWithRobotIcon(
      genOptsBtn,
      isGenerating
        ? "Drafting..."
        : allOpts.length === 0
          ? "Suggest Options"
          : "Suggest More",
    );
    genOptsBtn.addEventListener("click", () => {
      generateOptionsForDecision(dec, { count: allOpts.length === 0 ? 4 : 3 });
    });
    headActs.append(genOptsBtn);
  }
  head.append(headText, headActs);
  card.append(head);

  if (isGenerating && allOpts.length === 0) {
    card.append(
      makeGeneratingCard(
        "Drafting starter options from your question & notes…",
        "You'll be able to keep, edit, delete, or add your own in a moment.",
      ),
    );
  }

  const renderOptBlock = (opt) => {
    const item = document.createElement("div");
    item.className = "option-item";

    if (state.editingOptionId === opt.id) {
      const editForm = makeForm("stack-sm");
      const titleEdit = makeTextarea("Option description", 2);
      titleEdit.value = opt.title || "";
      const sumEdit = makeTextarea("Optional brief note", 2);
      sumEdit.value = opt.summary || "";
      const editActs = document.createElement("div");
      editActs.className = "action-row";
      const saveBtn = document.createElement("button");
      saveBtn.type = "submit";
      saveBtn.className = "btn btn-primary btn-sm";
      saveBtn.textContent = "Save";
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "btn btn-ghost btn-sm";
      cancelBtn.textContent = "Cancel";
      cancelBtn.addEventListener("click", () => {
        state.editingOptionId = "";
        renderWorkbench();
      });
      editActs.append(saveBtn, cancelBtn);
      editForm.append(titleEdit, sumEdit, editActs);
      editForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const nextTitle = titleEdit.value.trim();
        if (!nextTitle) {
          titleEdit.focus();
          return;
        }
        saveBtn.disabled = true;
        try {
          const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options/${encodeURIComponent(opt.id)}`, {
            method: "PATCH",
            body: { title: nextTitle, summary: sumEdit.value.trim() },
          });
          state.editingOptionId = "";
          setCurrentBundle(data.decision, data.analysis);
          renderWorkbench();
        } catch (err) {
          saveBtn.disabled = false;
          showToast(err.message || "Could not update option.");
        }
      });
      item.append(editForm);
      return item;
    }

    const rHead = document.createElement("div");
    rHead.className = "item-head";
    const tWrap = document.createElement("div");
    const t = document.createElement("div");
    t.className = "item-title";
    t.textContent = opt.title;
    tWrap.append(t);
    if (opt.summary) {
      const s = document.createElement("p");
      s.className = "muted tiny";
      s.textContent = opt.summary;
      tWrap.append(s);
    }

    const right = document.createElement("div");
    right.className = "inline-row";
    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => {
      state.editingOptionId = opt.id;
      state.addingNoteFor = null;
      renderWorkbench();
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-danger";
    delBtn.setAttribute("aria-label", `Delete ${opt.title}`);
    delBtn.title = "Delete option";
    delBtn.append(makeUiIcon("close"));
    delBtn.addEventListener("click", async () => {
      try {
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options/${encodeURIComponent(opt.id)}`, {
          method: "DELETE",
        });
        setCurrentBundle(data.decision, data.analysis);
        renderWorkbench();
      } catch (err) {
        showToast(err.message || "Could not delete option.");
      }
    });
    right.append(editBtn, delBtn);
    rHead.append(tWrap, right);
    item.append(rHead);

    // Quick inline Upsides & Downsides/Worries (one thought at a time — no comma lists)
    const pros = Array.isArray(opt.pros) ? opt.pros : [];
    const cons = Array.isArray(opt.cons) ? opt.cons : [];
    const saveLists = async (nextPros, nextCons) => {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options/${encodeURIComponent(opt.id)}`, {
        method: "PATCH",
        body: { pros: nextPros, cons: nextCons },
      });
      setCurrentBundle(data.decision, data.analysis);
      renderWorkbench();
    };

    if (pros.length > 0 || cons.length > 0) {
      const notesList = document.createElement("div");
      notesList.className = "option-notes-list";
      const addChipRows = (items, kind) => {
        items.forEach((txt, idx) => {
          const row = document.createElement("div");
          row.className = `option-note-row option-note-${kind}`;
          const mark = document.createElement("span");
          mark.className = "option-note-mark";
          mark.setAttribute("aria-hidden", "true");
          mark.textContent = kind === "pros" ? "+" : "−";
          const body = document.createElement("span");
          body.className = "option-note-text";
          body.textContent = txt;
          const rm = document.createElement("button");
          rm.type = "button";
          rm.className = "btn-chip-close btn-icon-danger option-note-rm";
          rm.setAttribute("aria-label", `Remove ${kind === "pros" ? "upside" : "downside"}: ${txt}`);
          rm.append(makeUiIcon("close", "ui-icon-sm"));
          rm.addEventListener("click", async () => {
            rm.disabled = true;
            try {
              const nextPros = kind === "pros" ? pros.filter((_, i) => i !== idx) : pros;
              const nextCons = kind === "cons" ? cons.filter((_, i) => i !== idx) : cons;
              await saveLists(nextPros, nextCons);
            } catch (err) {
              rm.disabled = false;
              showToast(err.message || "Could not remove note.");
            }
          });
          row.append(mark, body, rm);
          notesList.append(row);
        });
      };
      addChipRows(pros, "pros");
      addChipRows(cons, "cons");
      item.append(notesList);
    }

    const activeKind = state.addingNoteFor?.optionId === opt.id ? state.addingNoteFor.kind : "";
    const actionsRow = document.createElement("div");
    actionsRow.className = "option-note-actions";
    for (const [kind, label, tip] of [
      ["pros", "+ Upside", "Jot down something that pulls you toward this option"],
      ["cons", "+ Downside / worry", "Jot down a worry, risk, or drawback about this option"],
    ]) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "tb-chip";
      b.textContent = label;
      b.title = tip;
      b.setAttribute("aria-pressed", String(activeKind === kind));
      b.addEventListener("click", () => {
        state.addingNoteFor = activeKind === kind ? null : { optionId: opt.id, kind };
        renderWorkbench();
      });
      actionsRow.append(b);
    }
    item.append(actionsRow);

    if (activeKind) {
      const noteForm = makeForm("option-note-form");
      const noteIn = makeInput(
        "text",
        activeKind === "pros" ? "What pulls you toward this?" : "What worries you or feels like a downside?",
      );
      noteIn.setAttribute(
        "aria-label",
        `${activeKind === "pros" ? "Upside" : "Downside or worry"} for ${opt.title}`,
      );
      noteIn.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          state.addingNoteFor = null;
          renderWorkbench();
        }
      });
      const addBtn = document.createElement("button");
      addBtn.type = "submit";
      addBtn.className = "btn btn-secondary btn-sm";
      addBtn.textContent = "Add";
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "btn btn-ghost btn-sm";
      cancelBtn.textContent = "Cancel";
      cancelBtn.addEventListener("click", () => {
        state.addingNoteFor = null;
        renderWorkbench();
      });
      noteForm.append(noteIn, addBtn, cancelBtn);
      noteForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const val = noteIn.value.trim();
        if (!val) {
          noteIn.focus();
          return;
        }
        addBtn.disabled = true;
        try {
          const nextPros = activeKind === "pros" ? [...pros, val] : pros;
          const nextCons = activeKind === "cons" ? [...cons, val] : cons;
          state.addingNoteFor = null;
          await saveLists(nextPros, nextCons);
        } catch (err) {
          addBtn.disabled = false;
          showToast(err.message || "Could not save note.");
        }
      });
      noteForm.classList.add("tb-panel-swap");
      noteForm.setAttribute("data-tb-reveal", "");
      item.append(noteForm);
      window.requestAnimationFrame(() => focusIfFinePointer(noteIn, { force: true, preventScroll: true }));
    }
    return item;
  };

  // Drafted / existing options list FIRST
  if (allOpts.length > 0) {
    const stack = document.createElement("div");
    stack.className = "stack-sm";
    for (const o of allOpts) stack.append(renderOptBlock(o));
    card.append(stack);
  }

  // Add your own option
  const addForm = makeForm("textarea-add-form");
  const titleIn = makeTextarea(allOpts.length === 0 ? "Add an option..." : "Add another option of your own...", 2);
  const addFoot = document.createElement("div");
  addFoot.className = "textarea-add-foot";
  const addHint = document.createElement("span");
  addHint.className = "muted tiny";
  addHint.textContent = "Cmd/Ctrl + Enter to add";
  const addBtn = document.createElement("button");
  addBtn.type = "submit";
  addBtn.className = "btn btn-secondary btn-sm";
  addBtn.textContent = "+ Add Option";
  addFoot.append(addHint, addBtn);
  addForm.append(titleIn, addFoot);

  titleIn.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      addForm.requestSubmit();
    }
  });

  addForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const title = titleIn.value.trim();
    if (!title) {
      titleIn.focus();
      return;
    }
    addBtn.disabled = true;
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/options`, {
        method: "POST",
        body: { title },
      });
      setCurrentBundle(data.decision, data.analysis);
      renderWorkbench();
    } catch (err) {
      addBtn.disabled = false;
      showToast(err.message || "Could not add option.");
    }
  });
  card.append(addForm);

  container.append(card);
}

// ── Deep Step 3: Auto-Generated Priorities + Inline Edit & Add ───────────────

async function generatePrioritiesForDecision(dec, { count = 5, silent = false } = {}) {
  if (!dec || state.generatingPrioritiesFor === dec.id) return;
  state.generatingPrioritiesFor = dec.id;
  state.autoGenPrioritiesTried.add(dec.id);
  renderWorkbench();
  try {
    const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/criteria/generate`, {
      method: "POST",
      body: { count },
    });
    if (state.currentDecision?.id === dec.id) {
      setCurrentBundle(data.decision, data.analysis);
    }
    if (!silent && (data.generated || []).length > 0) {
      showToast(`Added ${data.generated.length} tailored priorities — keep, edit, or delete any.`);
    }
  } catch (err) {
    if (!silent) showToast(err.message || "Could not generate priorities.");
  } finally {
    if (state.generatingPrioritiesFor === dec.id) {
      state.generatingPrioritiesFor = "";
    }
    renderWorkbench();
  }
}

async function clarifyCriterionForDecision(dec, criterionId) {
  if (!dec || !criterionId) return;
  const existing = state.criterionClarify.get(criterionId);
  if (existing?.loading) return;
  state.criterionClarify.set(criterionId, {
    loading: true,
    data: existing?.data || null,
    error: "",
    answers: existing?.answers || {},
  });
  renderWorkbench();
  try {
    const resp = await api(
      `/api/decisions/${encodeURIComponent(dec.id)}/criteria/${encodeURIComponent(criterionId)}/clarify`,
      { method: "POST" },
    );
    const cur = state.criterionClarify.get(criterionId);
    if (cur) {
      state.criterionClarify.set(criterionId, {
        loading: false,
        data: resp.clarify || {},
        error: "",
        answers: cur.answers || {},
      });
    }
  } catch (err) {
    const cur = state.criterionClarify.get(criterionId);
    if (cur) {
      state.criterionClarify.set(criterionId, {
        loading: false,
        data: null,
        error: err.message || "Could not load quick check-in.",
        answers: cur.answers || {},
      });
    }
  } finally {
    if (state.currentDecision?.id === dec.id) renderWorkbench();
  }
}

function renderCriterionClarifyPanel(dec, crit) {
  const entry = state.criterionClarify.get(crit.id);
  if (!entry) return null;

  const box = document.createElement("div");
  box.className = "crit-clarify";

  const head = document.createElement("div");
  head.className = "guide-head";
  const lbl = document.createElement("span");
  lbl.className = "eyebrow";
  lbl.textContent = "Quick check-in";
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "btn btn-ghost btn-sm";
  closeBtn.textContent = Object.values(entry.answers || {}).some(Boolean) ? "Done" : "Skip";
  closeBtn.addEventListener("click", () => {
    state.criterionClarify.delete(crit.id);
    renderWorkbench();
  });
  head.append(lbl, closeBtn);
  box.append(head);

  if (entry.loading && !entry.data) {
    const p = document.createElement("p");
    p.className = "guide-loading muted tiny";
    p.setAttribute("aria-busy", "true");
    const sp = document.createElement("progress");
    sp.className = "tb-spinner tb-spinner-sm";
    sp.setAttribute("aria-label", "Loading");
    const msg = document.createElement("span");
    msg.textContent = "Checking what you mean by this so options get rated accurately…";
    p.append(sp, msg);
    box.append(p);
    return box;
  }
  if (entry.error && !entry.data) {
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = entry.error;
    box.append(p);
    return box;
  }
  const data = entry.data || {};
  if (data.observation) {
    const obs = document.createElement("p");
    obs.className = "muted tiny";
    obs.style.margin = "0";
    obs.textContent = data.observation;
    box.append(obs);
  }

  const persistAnswers = async ({ rerender = true } = {}) => {
    const parts = [];
    for (const q of data.questions || []) {
      const a = String(entry.answers[q.question] || "").trim();
      if (a) parts.push(a);
    }
    const desc = parts.join(" · ").slice(0, 300);
    try {
      const resp = await api(
        `/api/decisions/${encodeURIComponent(dec.id)}/criteria/${encodeURIComponent(crit.id)}`,
        {
          method: "PATCH",
          body: { description: desc, clear_scores: true },
        },
      );
      if (state.currentDecision?.id === dec.id) {
        const keepStep = state.currentDecision.current_step;
        setCurrentBundle({ ...resp.decision, current_step: keepStep }, resp.analysis);
        if (rerender) renderWorkbench();
      }
    } catch (err) {
      showToast(err.message || "Could not save clarification.");
    }
  };

  for (const q of data.questions || []) {
    const wrap = document.createElement("div");
    wrap.className = "guide-q";
    const ql = document.createElement("p");
    ql.className = "guide-q-text tiny";
    ql.textContent = q.question;
    const chips = document.createElement("div");
    chips.className = "choice-chips";
    const parsed = splitFrameAnswer(entry.answers[q.question] || "", q.choices || []);
    const other = makeInput(
      "text",
      parsed.choice ? "Add context (optional)…" : "Add note or answer in your words…",
    );
    other.className = `choice-other${parsed.note ? " has-value" : ""}`;
    other.setAttribute("aria-label", `${q.question} — add context or answer in your words`);
    other.value = parsed.note;

    for (const choice of q.choices || []) {
      chips.append(
        makeChoiceChip(choice, parsed.choice === choice, () => {
          const nextChoice = parsed.choice === choice ? "" : choice;
          entry.answers[q.question] = composeFrameAnswer(nextChoice, other.value.trim());
          persistAnswers({ rerender: true });
        }),
      );
    }

    let noteTimer = null;
    const saveNote = (immediate = false) => {
      const noteVal = other.value.trim();
      other.classList.toggle("has-value", Boolean(noteVal));
      const latestParsed = splitFrameAnswer(entry.answers[q.question] || "", q.choices || []);
      entry.answers[q.question] = composeFrameAnswer(latestParsed.choice, noteVal);
      closeBtn.textContent = Object.values(entry.answers).some(Boolean) ? "Done" : "Skip";
      if (noteTimer) clearTimeout(noteTimer);
      if (immediate) {
        persistAnswers({ rerender: false });
      } else {
        noteTimer = window.setTimeout(() => persistAnswers({ rerender: false }), 450);
      }
    };
    other.addEventListener("input", () => saveNote(false));
    other.addEventListener("change", () => saveNote(true));
    chips.append(other);
    wrap.append(ql, chips);
    box.append(wrap);
  }
  return box;
}

function renderDeepCriteriaStep(container, dec, { guided = false } = {}) {
  const criteria = dec.criteria || [];
  const isGenerating = state.generatingPrioritiesFor === dec.id;

  const card = document.createElement("div");
  card.className = "card";

  const head = document.createElement("div");
  head.className = "card-head";
  const text = document.createElement("div");
  const h3 = document.createElement("h3");
  h3.textContent = "Step 3 · What Matters Most?";
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  sub.textContent = guided
    ? "Keep what matters, remove what doesn't, add anything missing. Next you'll choose between the ones that conflict."
    : dec.pairwise_completed_at
      ? "Your priorities are ranked. You can edit, add more, or re-rank two at a time."
      : "List the priorities that matter most (or ask the adviser to suggest some), then compare them two at a time.";
  text.append(h3, sub);

  const headActs = document.createElement("div");
  headActs.className = "action-row";
  if (!guided) {
    const genBtn = document.createElement("button");
    genBtn.type = "button";
    genBtn.className = "btn btn-ai btn-sm";
    genBtn.disabled = isGenerating;
    setLabelWithRobotIcon(
      genBtn,
      isGenerating
        ? "Drafting..."
        : criteria.length === 0
          ? "Suggest Priorities"
          : "Suggest More",
    );
    genBtn.addEventListener("click", () => {
      generatePrioritiesForDecision(dec, { count: criteria.length === 0 ? 5 : 3 });
    });
    const pairBtn = document.createElement("button");
    pairBtn.type = "button";
    pairBtn.className = `btn btn-sm ${dec.pairwise_completed_at ? "btn-secondary" : "btn-primary"}`;
    if (dec.pairwise_completed_at) {
      pairBtn.textContent = "Re-rank (Pairwise)";
    } else {
      setLabelWithIcon(pairBtn, "Rank Two at a Time", "arrow-right");
    }
    pairBtn.disabled = criteria.length < 2 || isGenerating;
    pairBtn.addEventListener("click", () => openPairwiseDialog(dec));
    headActs.append(genBtn, pairBtn);
  }
  head.append(text, headActs);
  card.append(head);

  if (isGenerating && criteria.length === 0) {
    card.append(
      makeGeneratingCard(
        "Drafting tailored priorities from your options & notes…",
        "You'll be able to edit, delete, or add your own in a moment.",
      ),
    );
  }

  // Generated / existing priorities list FIRST (editable inline!)
  if (criteria.length > 0) {
    const list = document.createElement("div");
    list.className = "stack-sm";
    for (const c of criteria) {
      const item = document.createElement("div");
      item.className = "criterion-item";

      if (state.editingCriterionId === c.id) {
        const editForm = makeForm("stack-sm");
        const nameEdit = makeInput("text", "Priority name");
        nameEdit.value = c.name || "";
        const descEdit = makeTextarea("Short description (optional)", 2);
        descEdit.value = c.description || "";
        const editActs = document.createElement("div");
        editActs.className = "action-row";
        const saveBtn = document.createElement("button");
        saveBtn.type = "submit";
        saveBtn.className = "btn btn-primary btn-sm";
        saveBtn.textContent = "Save";
        const cancelBtn = document.createElement("button");
        cancelBtn.type = "button";
        cancelBtn.className = "btn btn-ghost btn-sm";
        cancelBtn.textContent = "Cancel";
        cancelBtn.addEventListener("click", () => {
          state.editingCriterionId = "";
          renderWorkbench();
        });
        editActs.append(saveBtn, cancelBtn);
        editForm.append(nameEdit, descEdit, editActs);
        editForm.addEventListener("submit", async (e) => {
          e.preventDefault();
          const newName = nameEdit.value.trim();
          if (!newName) {
            nameEdit.focus();
            return;
          }
          saveBtn.disabled = true;
          try {
            const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/criteria/${encodeURIComponent(c.id)}`, {
              method: "PATCH",
              body: { name: newName, description: descEdit.value.trim() },
            });
            state.editingCriterionId = "";
            setCurrentBundle(data.decision, data.analysis);
            renderWorkbench();
          } catch (err) {
            saveBtn.disabled = false;
            showToast(err.message || "Could not update priority.");
          }
        });
        item.append(editForm);
        list.append(item);
        continue;
      }

      const rHead = document.createElement("div");
      rHead.className = "item-head";

      const left = document.createElement("div");
      const titleRow = document.createElement("div");
      titleRow.className = "inline-row";
      const t = document.createElement("span");
      t.className = "item-title";
      t.textContent = c.name;
      titleRow.append(t);
      if (c.is_dealbreaker) {
        const db = document.createElement("span");
        db.className = "badge badge-danger";
        db.textContent = "Must-Have";
        titleRow.append(db);
      }
      left.append(titleRow);
      if (c.description) {
        const p = document.createElement("p");
        p.className = "muted tiny";
        p.textContent = c.description;
        left.append(p);
      }

      const right = document.createElement("div");
      right.className = "inline-row";
      if (dec.pairwise_completed_at && !guided) {
        const wBadge = document.createElement("span");
        wBadge.className = `badge ${Number(c.weight) >= 4 ? "badge-accent" : ""} num`;
        wBadge.textContent = `Weight ${c.weight}/5`;
        right.append(wBadge);
      }

      if (guided && !c.description && !state.criterionClarify.has(c.id)) {
        const clarBtn = document.createElement("button");
        clarBtn.type = "button";
        clarBtn.className = "btn btn-ghost btn-sm";
        clarBtn.textContent = "Clarify";
        clarBtn.title = "Have the guide ask 1–2 quick questions to pin down what this means";
        clarBtn.addEventListener("click", () => clarifyCriterionForDecision(dec, c.id));
        right.append(clarBtn);
      }

      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-ghost btn-sm";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => {
        state.editingCriterionId = c.id;
        renderWorkbench();
      });

      const dbBtn = document.createElement("button");
      dbBtn.type = "button";
      dbBtn.className = `btn btn-sm ${c.is_dealbreaker ? "btn-danger" : "btn-ghost"}`;
      dbBtn.setAttribute("aria-pressed", String(Boolean(c.is_dealbreaker)));
      if (c.is_dealbreaker) {
        const lbl = document.createElement("span");
        lbl.textContent = "Must-Have";
        dbBtn.append(tbIcon("check", "sm"), lbl);
      } else {
        const lbl = document.createElement("span");
        lbl.textContent = "Must-Have";
        dbBtn.append(lbl);
      }
      dbBtn.addEventListener("click", async () => {
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/criteria/${encodeURIComponent(c.id)}`, {
          method: "PATCH",
          body: { is_dealbreaker: !c.is_dealbreaker },
        });
        setCurrentBundle(data.decision, data.analysis);
        renderWorkbench();
      });

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon btn-icon-danger";
      delBtn.setAttribute("aria-label", `Remove ${c.name}`);
      delBtn.append(makeUiIcon("close"));
      delBtn.addEventListener("click", async () => {
        state.criterionClarify.delete(c.id);
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/criteria/${encodeURIComponent(c.id)}`, {
          method: "DELETE",
        });
        setCurrentBundle(data.decision, data.analysis);
        renderWorkbench();
      });

      right.append(editBtn, dbBtn, delBtn);
      rHead.append(left, right);
      item.append(rHead);
      if (guided) {
        const clarPanel = renderCriterionClarifyPanel(dec, c);
        if (clarPanel) item.append(clarPanel);
      }
      list.append(item);
    }
    card.append(list);
  }

  // Add your own priority
  const addForm = makeForm("textarea-add-form");
  const nameIn = makeTextarea(criteria.length === 0 ? "Add a priority..." : "Add another priority of your own...", 2);
  const addFoot = document.createElement("div");
  addFoot.className = "textarea-add-foot";
  const addHint = document.createElement("span");
  addHint.className = "muted tiny";
  addHint.textContent = "Cmd/Ctrl + Enter to add";
  const addBtn = document.createElement("button");
  addBtn.type = "submit";
  addBtn.className = "btn btn-secondary btn-sm";
  addBtn.textContent = "+ Add Priority";
  addFoot.append(addHint, addBtn);
  addForm.append(nameIn, addFoot);

  nameIn.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      addForm.requestSubmit();
    }
  });

  addForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = nameIn.value.trim();
    if (!name) {
      nameIn.focus();
      return;
    }
    addBtn.disabled = true;
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/criteria`, {
        method: "POST",
        body: { name, weight: guided ? 4 : 3, is_dealbreaker: false },
      });
      setCurrentBundle(data.decision, data.analysis);
      renderWorkbench();
      if (guided && data.criterion?.id) {
        clarifyCriterionForDecision(data.decision, data.criterion.id);
      }
    } catch (err) {
      addBtn.disabled = false;
      showToast(err.message || "Could not add priority.");
    }
  });
  card.append(addForm);

  // Required Pairwise Priority Check banner when priorities haven't been ranked yet
  if (!guided && criteria.length >= 2 && !dec.pairwise_completed_at) {
    const nudge = document.createElement("div");
    nudge.className = "calm-nudge";
    const msg = document.createElement("span");
    msg.className = "tiny";
    msg.textContent = "Ready with this list? Compare them two at a time to unlock Step 4 — no guessing numbers.";
    const goBtn = document.createElement("button");
    goBtn.type = "button";
    goBtn.className = "btn btn-primary btn-sm";
    setLabelWithIcon(goBtn, "Start Pairwise Check", "arrow-right");
    goBtn.addEventListener("click", () => openPairwiseDialog(dec, { advanceToStep: 4 }));
    nudge.append(msg, goBtn);
    card.append(nudge);
  }

  container.append(card);
}

// ── Pairwise Priority Check Dialog ───────────────────────────────────────────

function openPairwiseDialog(dec, { advanceToStep = null } = {}) {
  const criteria = dec.criteria || [];
  if (criteria.length < 2) return;
  const pairs = [];
  for (let i = 0; i < criteria.length; i += 1) {
    for (let j = i + 1; j < criteria.length; j += 1) {
      pairs.push({ a: criteria[i], b: criteria[j], winner: "" });
    }
  }
  state.pairwise = { decisionId: dec.id, pairs, index: 0, advanceToStep };
  renderPairwiseStep();
  openDialog($("pairwise-dialog"), { initialFocus: "#pairwise-cancel-btn" });
}

function renderPairwiseStep() {
  const pw = state.pairwise;
  if (!pw) return;
  const body = $("pairwise-body");
  body.replaceChildren();
  const total = pw.pairs.length;
  const done = pw.index >= total;

  $("pairwise-back-btn").hidden = pw.index === 0;
  $("pairwise-apply-btn").hidden = !done;

  if (done) {
    $("pairwise-progress").textContent = "All pairs compared — ready to apply calm, clean weights.";
    const p = document.createElement("p");
    p.textContent = `You completed ${total} quick head-to-head trade-offs. Click Apply Weights to update your 1–5 priorities automatically.`;
    body.append(p);
    return;
  }

  const pair = pw.pairs[pw.index];
  $("pairwise-progress").textContent = `Comparison ${pw.index + 1} of ${total} · Just pick the one that matters more right now`;

  const prompt = document.createElement("p");
  prompt.textContent = "If you had to give up a little of one to protect the other, which matters more?";
  body.append(prompt);

  const grid = document.createElement("div");
  grid.className = "pairwise-grid";

  const pick = (winnerId) => {
    pair.winner = winnerId;
    pw.index += 1;
    renderPairwiseStep();
  };

  for (const crit of [pair.a, pair.b]) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `pairwise-choice${pair.winner === crit.id ? " selected" : ""}`;
    const name = document.createElement("strong");
    name.textContent = crit.name;
    btn.append(name);
    if (crit.description) {
      const desc = document.createElement("span");
      desc.className = "muted tiny";
      desc.textContent = crit.description;
      btn.append(desc);
    }
    btn.addEventListener("click", () => pick(crit.id));
    grid.append(btn);
  }
  body.append(grid);

  const tieWrap = document.createElement("div");
  tieWrap.style.marginTop = "0.75rem";
  tieWrap.style.textAlign = "center";
  const tieBtn = document.createElement("button");
  tieBtn.type = "button";
  tieBtn.className = "btn btn-ghost btn-sm";
  tieBtn.textContent = "About Equal";
  tieBtn.addEventListener("click", () => pick("tie"));
  tieWrap.append(tieBtn);
  body.append(tieWrap);
}

// ── Deep Step 4: Score One Criterion at a Time & Stress-Test ─────────────────

function renderDeepScoreStep(container, dec, analysis) {
  if ((dec.options || []).filter((o) => o.status === "active").length < 2 || (dec.criteria || []).length === 0) {
    const warn = document.createElement("div");
    warn.className = "card";
    const p = document.createElement("p");
    p.textContent = "Add at least 2 active options (Step 2) and 1 criterion (Step 3) before scoring.";
    warn.append(p);
    container.append(warn);
  } else {
    renderOneCriterionScorer(container, dec, { quickScale: false, autoDraft: false });
    renderStandingsCard(container, dec, analysis);
    renderGutCheckCard(container, dec);
  }

  // Optional Stress-Test Card (collapsible disclosures to keep cognitive load low!)
  const stressCard = document.createElement("div");
  stressCard.className = "card";
  const sh3 = document.createElement("h3");
  sh3.textContent = "Optional Stress-Tests (Open Only What Helps)";
  const ssub = document.createElement("p");
  ssub.className = "muted tiny";
  ssub.textContent = "Helpful for hard-to-reverse choices — skip if the answer is already clear.";
  stressCard.append(sh3, ssub);

  const st = { ...(dec.stress_test || {}) };
  const saveStress = () => {
    if (_saveStressTimer) clearTimeout(_saveStressTimer);
    _saveStressTimer = window.setTimeout(async () => {
      try {
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}`, {
          method: "PATCH",
          body: { stress_test: st },
        });
        setCurrentBundle(data.decision, data.analysis);
      } catch {
        // silent
      }
    }, 450);
  };

  // Premortem
  const pmDet = document.createElement("details");
  pmDet.className = "disclosure-card";
  pmDet.open = Boolean(st.premortem || st.mitigation);
  const pmSum = document.createElement("summary");
  pmSum.textContent = "Premortem · Suppose 6 months from now this went poorly — why?";
  const pmBody = document.createElement("div");
  pmBody.className = "disclosure-body";
  const pmTa = makeTextarea("What is the most plausible way the top option could disappoint you?", 2);
  pmTa.value = st.premortem || "";
  pmTa.addEventListener("input", () => {
    st.premortem = pmTa.value;
    saveStress();
  });
  const mitIn = makeInput("text", "One simple safeguard or exit ramp against that risk...");
  mitIn.value = st.mitigation || "";
  mitIn.addEventListener("input", () => {
    st.mitigation = mitIn.value;
    saveStress();
  });
  pmBody.append(pmTa, mitIn);
  pmDet.append(pmSum, pmBody);

  // 10/10/10
  const tenDet = document.createElement("details");
  tenDet.className = "disclosure-card";
  tenDet.open = Boolean(st.ten_days || st.ten_months || st.ten_years);
  const tenSum = document.createElement("summary");
  tenSum.textContent = "10 / 10 / 10 Perspective Check";
  const tenBody = document.createElement("div");
  tenBody.className = "disclosure-body";
  for (const [fieldKey, lbl] of [
    ["ten_days", "In 10 days"],
    ["ten_months", "In 10 months"],
    ["ten_years", "In 10 years"],
  ]) {
    const f = document.createElement("div");
    f.className = "field";
    const l = document.createElement("label");
    l.textContent = lbl;
    const inp = makeInput("text", `How will this choice feel ${lbl.toLowerCase()}?`);
    inp.value = st[fieldKey] || "";
    inp.addEventListener("input", () => {
      st[fieldKey] = inp.value;
      saveStress();
    });
    f.append(l, inp);
    tenBody.append(f);
  }
  tenDet.append(tenSum, tenBody);

  // Bounded 15-min Info Check
  const infoDet = document.createElement("details");
  infoDet.className = "disclosure-card";
  infoDet.open = Boolean(st.info_check);
  const infoSum = document.createElement("summary");
  infoSum.textContent = "Bounded 15-Minute Info Check (Stop Research Spirals)";
  const infoBody = document.createElement("div");
  infoBody.className = "disclosure-body";
  const infoIn = makeInput("text", "Is there ONE quick 15-minute fact to verify before committing?");
  infoIn.value = st.info_check || "";
  infoIn.addEventListener("input", () => {
    st.info_check = infoIn.value;
    saveStress();
  });
  const doneLbl = document.createElement("label");
  doneLbl.className = "checkbox-row";
  const doneChk = makeInput("checkbox");
  doneChk.setAttribute("role", "switch");
  doneChk.checked = Boolean(st.info_check_done);
  doneChk.addEventListener("change", () => {
    st.info_check_done = doneChk.checked;
    saveStress();
  });
  const doneTxt = document.createElement("span");
  doneTxt.textContent = "Info check complete — no more research needed";
  doneLbl.append(doneChk, doneTxt);
  infoBody.append(infoIn, doneLbl);
  infoDet.append(infoSum, infoBody);

  stressCard.append(pmDet, tenDet, infoDet);
  container.append(stressCard);
}

// ── Final Step: Commit & Close the Loop ──────────────────────────────────────

async function draftCommitForDecision(dec, { silent = false } = {}) {
  if (!dec || state.draftingCommitFor === dec.id) return;
  state.draftingCommitFor = dec.id;
  state.autoGenCommitTried.add(dec.id);
  renderWorkbench();
  try {
    const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/commit/draft`, {
      method: "POST",
      body: { chosen_option_id: state.commitDraft.chosen_option_id || "" },
    });
    if (state.currentDecision?.id === dec.id && data.draft) {
      state.commitDraft.decision_reason = data.draft.decision_reason || state.commitDraft.decision_reason;
      state.commitDraft.first_step = data.draft.first_step || state.commitDraft.first_step;
      state.commitDraft.pivot_trigger = data.draft.pivot_trigger || state.commitDraft.pivot_trigger;
    }
    if (!silent) {
      showToast("Drafted a closing summary — edit anything you like, then commit.");
    }
  } catch (err) {
    if (!silent) showToast(err.message || "Could not draft closing summary.");
  } finally {
    if (state.draftingCommitFor === dec.id) {
      state.draftingCommitFor = "";
    }
    renderWorkbench();
  }
}

function renderCommitStep(container, dec, analysis) {
  const activeOpts = (dec.options || []).filter((o) => o.status === "active");
  const rankMap = new Map((analysis?.rankings || []).map((r) => [r.option_id, r]));

  if (dec.status === "decided") {
    const lockedCard = document.createElement("div");
    lockedCard.className = "card";
    const banner = document.createElement("div");
    banner.className = "locked-banner";
    const bh = document.createElement("h3");
    const chosenTitle =
      (dec.options || []).find((o) => o.id === dec.chosen_option_id)?.title || "Decision Committed";
    bh.textContent = `Loop Closed · ${chosenTitle}`;
    const bp = document.createElement("p");
    bp.textContent = dec.revisit_date
      ? `You've decided. You have explicit permission to stop re-running this in your head until ${dec.revisit_date}.`
      : "You've decided. You have explicit permission to stop re-running this in your head.";
    banner.append(bh, bp);
    lockedCard.append(banner);

    if (dec.decision_reason) {
      const rBox = document.createElement("div");
      rBox.className = "stack-sm";
      const rl = document.createElement("span");
      rl.className = "eyebrow";
      rl.textContent = "Future-Me Memo (Why I Chose This)";
      const rp = document.createElement("p");
      rp.textContent = dec.decision_reason;
      rBox.append(rl, rp);
      lockedCard.append(rBox);
    }

    if (dec.first_step) {
      const stepLbl = document.createElement("label");
      stepLbl.className = "checkbox-row card-subtle";
      const chk = makeInput("checkbox");
      chk.setAttribute("role", "switch");
      chk.checked = Boolean(dec.first_step_done);
      chk.addEventListener("change", async () => {
        const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}`, {
          method: "PATCH",
          body: { first_step_done: chk.checked },
        });
        setCurrentBundle(data.decision, data.analysis);
        renderWorkbench();
      });
      const stTxt = document.createElement("span");
      stTxt.textContent = `First tiny step: ${dec.first_step}`;
      stepLbl.append(chk, stTxt);
      lockedCard.append(stepLbl);
    }

    if (dec.pivot_trigger) {
      const pMeta = document.createElement("p");
      pMeta.className = "muted tiny";
      pMeta.textContent = `Reconsider trigger: ${dec.pivot_trigger}`;
      lockedCard.append(pMeta);
    }

    const actions = document.createElement("div");
    actions.className = "action-row no-print";
    const checkInBtn = document.createElement("button");
    checkInBtn.type = "button";
    checkInBtn.className = "btn btn-primary";
    checkInBtn.textContent = "Log 30-Second Outcome Check-In";
    checkInBtn.addEventListener("click", () => openOutcomeDialog(dec));

    const reopenBtn = document.createElement("button");
    reopenBtn.type = "button";
    reopenBtn.className = "btn btn-secondary";
    reopenBtn.textContent = "Reopen & Adjust";
    reopenBtn.addEventListener("click", async () => {
      state.commitChosenManually = false;
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/reopen`, { method: "POST" });
      setCurrentBundle(data.decision, data.analysis);
      await refreshDecisions();
      renderWorkbench();
    });
    actions.append(checkInBtn, reopenBtn);
    lockedCard.append(actions);
    container.append(lockedCard);
    return;
  }

  const isDraftingCommit = state.draftingCommitFor === dec.id;
  if (
    dec.mode === "guided" &&
    activeOpts.length > 0 &&
    !state.commitDraft.decision_reason &&
    !state.commitDraft.first_step &&
    !isDraftingCommit &&
    !state.autoGenCommitTried.has(dec.id)
  ) {
    window.queueMicrotask(() => draftCommitForDecision(dec, { silent: true }));
  }

  const card = document.createElement("div");
  card.className = "card";
  const h3 = document.createElement("h3");
  h3.textContent = `Step ${stepsForMode(dec.mode).length} · Commit & Close the Loop`;
  const sub = document.createElement("p");
  sub.className = "muted tiny";
  sub.textContent =
    dec.mode === "guided"
      ? "Edit the drafted summary and tiny first step below, then lock it in so your brain can let go."
      : "Jot down your reason and tiny first step (or click Draft Summary), then lock it in so your brain can let go.";
  card.append(h3, sub);

  if (isDraftingCommit && !state.commitDraft.decision_reason) {
    card.append(
      makeGeneratingCard(
        "Drafting your closing memo & tiny first step…",
        "You'll be able to edit or replace anything before committing.",
      ),
    );
  }

  const form = makeForm("stack-md");

  // Option Choice Cards
  if (activeOpts.length > 0) {
    const optField = document.createElement("div");
    optField.className = "field";
    const ol = document.createElement("span");
    ol.className = "field-label";
    ol.textContent = "Which option are you choosing?";
    const cardsWrap = document.createElement("div");
    cardsWrap.className = "choice-cards";
    for (const opt of activeOpts) {
      const rank = rankMap.get(opt.id);
      const lbl = document.createElement("label");
      const selected = state.commitDraft.chosen_option_id === opt.id;
      lbl.className = `choice-card${selected ? " selected" : ""}`;
      const left = document.createElement("div");
      left.className = "choice-card-left";
      const radio = makeInput("radio");
      radio.name = "chosen_option_id";
      radio.value = opt.id;
      radio.checked = selected;
      radio.addEventListener("change", () => {
        state.commitChosenManually = true;
        state.commitDraft.chosen_option_id = opt.id;
        cardsWrap.querySelectorAll(".choice-card").forEach((c) => c.classList.remove("selected"));
        lbl.classList.add("selected");
      });
      const info = document.createElement("div");
      const t = document.createElement("strong");
      t.textContent = opt.title;
      info.append(t);
      if (opt.summary) {
        const p = document.createElement("p");
        p.className = "muted tiny";
        p.textContent = opt.summary;
        info.append(p);
      }
      left.append(radio, info);

      const badges = document.createElement("div");
      badges.className = "inline-row";
      if (rank?.weighted_score !== null && rank?.weighted_score !== undefined) {
        const b = document.createElement("span");
        b.className = "badge badge-accent num";
        b.textContent = `${rank.weighted_score}/100`;
        badges.append(b);
      }
      if (rank?.dealbreaker_failed) {
        const b = document.createElement("span");
        b.className = "badge badge-danger";
        b.textContent = "Fails Must-Have";
        b.title = "Marked as failing a Must-Have requirement";
        badges.append(b);
      }
      lbl.append(left, badges);
      cardsWrap.append(lbl);
    }
    optField.append(ol, cardsWrap);
    form.append(optField);
  }

  // 1-sentence reason
  const reasonField = document.createElement("div");
  reasonField.className = "field";
  const rLbl = document.createElement("label");
  rLbl.textContent = "Future-Me Memo (1–2 sentences: why this choice makes sense right now)";
  const rTa = makeTextarea("I'm choosing this because...", 2);
  rTa.value = state.commitDraft.decision_reason || "";
  rTa.addEventListener("input", () => {
    state.commitDraft.decision_reason = rTa.value;
  });
  reasonField.append(rLbl, rTa);

  // First tiny step
  const stepField = document.createElement("div");
  stepField.className = "field";
  const sLbl = document.createElement("label");
  sLbl.textContent = "One tiny first step (under 10 minutes)";
  const sIn = makeInput("text", "e.g. Email the admissions advisor or schedule a visit");
  sIn.value = state.commitDraft.first_step || "";
  sIn.addEventListener("input", () => {
    state.commitDraft.first_step = sIn.value;
  });
  stepField.append(sLbl, sIn);

  // Quick 1-tap Revisit Check-In chips
  const revField = document.createElement("div");
  revField.className = "field";
  const rvLbl = document.createElement("span");
  rvLbl.className = "field-label";
  rvLbl.textContent = "Check back in (stop overthinking until then)";
  const rvSeg = document.createElement("div");
  rvSeg.className = "tb-segmented tb-segmented-full";
  rvSeg.setAttribute("role", "group");
  rvSeg.setAttribute("aria-label", "Revisit cadence");
  const rvStatus = document.createElement("span");
  rvStatus.className = "muted tiny";
  rvStatus.textContent = state.commitDraft.revisit_date ? `Revisit date: ${state.commitDraft.revisit_date}` : "No revisit date set";

  for (const [label, days] of [
    ["1 week", 7],
    ["1 month", 30],
    ["3 months", 90],
    ["No revisit", 0],
  ]) {
    const qb = document.createElement("button");
    qb.type = "button";
    const targetIso = days ? addDaysIso(state.today, days) : "";
    const isAct = (state.commitDraft.revisit_date || "") === targetIso;
    qb.setAttribute("aria-pressed", String(isAct));
    const sp = document.createElement("span");
    sp.textContent = label;
    qb.append(sp);
    qb.addEventListener("click", () => {
      state.commitDraft.revisit_date = targetIso;
      rvDate.value = targetIso;
      rvStatus.textContent = targetIso ? `Revisit date: ${targetIso}` : "No revisit date set";
      rvSeg.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x === qb)));
    });
    rvSeg.append(qb);
  }
  revField.append(rvLbl, rvSeg, rvStatus);

  // Optional collapsed safety net (pivot trigger, confidence, custom date)
  const optDetails = document.createElement("details");
  optDetails.className = "disclosure-card";
  const optSum = document.createElement("summary");
  optSum.textContent = "Optional · reconsider trigger, confidence & exact date";
  const optBody = document.createElement("div");
  optBody.className = "disclosure-body";

  const pivField = document.createElement("div");
  pivField.className = "field";
  const pLbl = document.createElement("label");
  pLbl.textContent = "I'll reconsider if…";
  const pIn = makeInput("text", "e.g. If financial aid falls short or I dread it after a month");
  pIn.value = state.commitDraft.pivot_trigger || "";
  pIn.addEventListener("input", () => {
    state.commitDraft.pivot_trigger = pIn.value;
  });
  pivField.append(pLbl, pIn);

  const confField = document.createElement("div");
  confField.className = "field";
  const cLbl = document.createElement("span");
  cLbl.className = "field-label";
  cLbl.textContent = "Confidence (1–5)";
  const cSeg = document.createElement("div");
  cSeg.className = "tb-segmented tb-segmented-full";
  cSeg.setAttribute("role", "group");
  cSeg.setAttribute("aria-label", "Confidence 1 to 5");
  for (let n = 1; n <= 5; n += 1) {
    const b = document.createElement("button");
    b.type = "button";
    b.setAttribute("aria-pressed", String(Number(state.commitDraft.confidence) === n));
    const sp = document.createElement("span");
    sp.textContent = String(n);
    b.append(sp);
    b.addEventListener("click", () => {
      state.commitDraft.confidence = n;
      cSeg.querySelectorAll("button").forEach((x, i) => x.setAttribute("aria-pressed", String(i + 1 === n)));
    });
    cSeg.append(b);
  }
  confField.append(cLbl, cSeg);

  const customDateField = document.createElement("div");
  customDateField.className = "field";
  const cdLbl = document.createElement("label");
  cdLbl.textContent = "Custom revisit date";
  const rvDate = makeInput("date");
  rvDate.value = state.commitDraft.revisit_date || "";
  rvDate.addEventListener("input", () => {
    state.commitDraft.revisit_date = rvDate.value;
    rvStatus.textContent = rvDate.value ? `Revisit date: ${rvDate.value}` : "No revisit date set";
  });
  customDateField.append(cdLbl, rvDate);

  optBody.append(pivField, confField, customDateField);
  optDetails.append(optSum, optBody);

  const submitRow = document.createElement("div");
  submitRow.className = "action-row";
  const commitBtn = document.createElement("button");
  commitBtn.type = "submit";
  commitBtn.className = "btn btn-primary";
  commitBtn.textContent = "Commit & Close Loop";
  const draftAiBtn = document.createElement("button");
  draftAiBtn.type = "button";
  draftAiBtn.className = "btn btn-ai";
  draftAiBtn.disabled = isDraftingCommit;
  setLabelWithRobotIcon(
    draftAiBtn,
    isDraftingCommit
      ? "Drafting..."
      : state.commitDraft.decision_reason
        ? "Re-draft Summary"
        : "Draft Summary",
  );
  draftAiBtn.addEventListener("click", () => draftCommitForDecision(dec));
  submitRow.append(commitBtn, draftAiBtn);

  form.append(reasonField, stepField, revField, optDetails, submitRow);
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(dec.id)}/commit`, {
        method: "POST",
        body: {
          chosen_option_id: state.commitDraft.chosen_option_id,
          decision_reason: state.commitDraft.decision_reason,
          first_step: state.commitDraft.first_step,
          pivot_trigger: state.commitDraft.pivot_trigger,
          confidence: state.commitDraft.confidence,
          revisit_date: state.commitDraft.revisit_date,
        },
      });
      setCurrentBundle(data.decision, data.analysis);
      await refreshDecisions();
      renderWorkbench();
      showToast("Decision committed. Loop closed.");
    } catch (err) {
      showToast(err.message || "Could not commit decision.");
    }
  });

  card.append(form);
  container.append(card);
}

// ── Tab 2: Decisions List ────────────────────────────────────────────────────

function renderDecisionsList() {
  const listEl = $("decisions-list");
  listEl.replaceChildren();
  const dueIds = new Set((state.calibration?.revisit_due || []).map((d) => d.id));
  const q = state.listSearch.trim().toLowerCase();

  const filtered = state.decisions.filter((d) => {
    if (state.pendingDelete?.decisionId === d.id) return false;
    if (state.listFilter === "active" && d.status !== "active") return false;
    if (state.listFilter === "decided" && d.status !== "decided") return false;
    if (state.listFilter === "archived" && d.status !== "archived") return false;
    if (state.listFilter === "due" && !dueIds.has(d.id)) return false;
    if (q) {
      const hay = `${d.title} ${d.core_question} ${d.chosen_option_title || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  if (filtered.length === 0) {
    const empty = document.createElement("div");
    empty.className = "card";
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = q ? "No decisions match that search." : "No decisions in this view yet.";
    empty.append(p);
    listEl.append(empty);
    return;
  }

  for (const d of filtered) {
    const row = document.createElement("article");
    row.className = "decision-row-card";

    const main = document.createElement("div");
    main.className = "decision-row-main";
    const meta = document.createElement("div");
    meta.className = "decision-meta-row";
    const mBadge = document.createElement("span");
    mBadge.className = `badge ${d.mode === "quick" ? "" : "badge-accent"}`;
    mBadge.textContent = modeLabel(d.mode);
    const sBadge = document.createElement("span");
    sBadge.className = `badge ${d.status === "decided" ? "badge-ok" : ""}`;
    sBadge.textContent = d.status[0].toUpperCase() + d.status.slice(1);
    meta.append(mBadge, sBadge);
    if (dueIds.has(d.id)) {
      const dueB = document.createElement("span");
      dueB.className = "badge badge-warm";
      dueB.textContent = "Revisit Due";
      meta.append(dueB);
    }

    const title = document.createElement("h3");
    title.textContent = d.title;

    const sub = document.createElement("p");
    sub.className = "muted tiny";
    const bits = [];
    if (d.status === "decided" && d.chosen_option_title) {
      bits.push(`Chose: ${d.chosen_option_title}`);
    } else {
      bits.push(`Step ${d.current_step}/${stepsForMode(d.mode).length}`);
    }
    if (d.option_count) bits.push(`${d.option_count} options`);
    if (d.revisit_date) bits.push(`Revisit ${d.revisit_date}`);
    bits.push(`Updated ${formatShortDate(d.updated_at)}`);
    sub.textContent = bits.join(" · ");

    main.append(meta, title, sub);

    const acts = document.createElement("div");
    acts.className = "decision-row-actions";
    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "btn btn-secondary btn-sm";
    openBtn.textContent = "Open";
    openBtn.addEventListener("click", () => openDecision(d.id));
    acts.append(openBtn);

    if (d.status === "decided") {
      const revBtn = document.createElement("button");
      revBtn.type = "button";
      revBtn.className = "btn btn-ghost btn-sm";
      revBtn.textContent = "Check In";
      revBtn.addEventListener("click", () => openOutcomeDialog(d));
      acts.append(revBtn);
    }

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-danger-ghost btn-sm";
    delBtn.textContent = "Delete";
    delBtn.addEventListener("click", () => scheduleDeleteDecision(d));
    acts.append(delBtn);

    row.append(main, acts);
    listEl.append(row);
  }
}

function scheduleDeleteDecision(dec) {
  flushPendingUndoCommits({ keepalive: false });
  const wasCurrent = state.currentDecision?.id === dec.id;
  if (wasCurrent) {
    state.currentDecision = null;
    state.currentAnalysis = null;
  }
  state.pendingDelete = { decisionId: dec.id };
  renderDecisionsList();
  renderWorkbench();
  showUndoToast(`Deleted "${dec.title}"`, {
    durationMs: 5000,
    tone: "danger",
    keepaliveUrl: `/api/decisions/${encodeURIComponent(dec.id)}`,
    keepaliveMethod: "DELETE",
    onUndo: () => {
      if (state.pendingDelete?.decisionId === dec.id) state.pendingDelete = null;
      renderDecisionsList();
      if (wasCurrent) openDecision(dec.id);
    },
    onCommit: ({ keepalive } = {}) => {
      if (state.pendingDelete?.decisionId === dec.id) state.pendingDelete = null;
      if (!keepalive) {
        refreshDecisions().catch(() => undefined);
      }
    },
  });
}

// ── Tab 3: Calibration Journal ───────────────────────────────────────────────

function renderCalibrationTab() {
  const cal = state.calibration;
  if (!cal) return;
  $("calibration-insight").textContent = cal.insight_line || "";

  const statsEl = $("calibration-stats");
  statsEl.replaceChildren();
  const cards = [
    ["Active Loops", String(cal.counts.active)],
    ["Closed Decisions", String(cal.counts.decided)],
    [
      "Top Worry Didn't Happen",
      cal.metrics.worry_false_alarm_pct !== null ? `${cal.metrics.worry_false_alarm_pct}%` : "—",
    ],
    [
      "Glad I Chose It",
      cal.metrics.glad_rate_pct !== null ? `${cal.metrics.glad_rate_pct}%` : "—",
    ],
  ];
  for (const [label, value] of cards) {
    const c = document.createElement("div");
    c.className = "stat-card";
    const l = document.createElement("span");
    l.className = "muted tiny";
    l.textContent = label;
    const v = document.createElement("span");
    v.className = "stat-value";
    v.textContent = value;
    c.append(l, v);
    statsEl.append(c);
  }

  const dueEl = $("revisit-due-list");
  dueEl.replaceChildren();
  if (!cal.revisit_due?.length) {
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = "Nothing due for review right now.";
    dueEl.append(p);
  } else {
    for (const d of cal.revisit_due) {
      const row = document.createElement("div");
      row.className = "score-row";
      const info = document.createElement("div");
      info.className = "score-row-label";
      const t = document.createElement("strong");
      t.textContent = d.title;
      const m = document.createElement("span");
      m.className = "muted tiny";
      m.textContent = `Revisit date: ${d.revisit_date}${d.chosen_option_title ? ` · Chose: ${d.chosen_option_title}` : ""}`;
      info.append(t, m);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-primary btn-sm";
      btn.textContent = "Log Check-In";
      btn.addEventListener("click", () => openOutcomeDialog(d));
      row.append(info, btn);
      dueEl.append(row);
    }
  }

  const upEl = $("revisit-upcoming-list");
  upEl.replaceChildren();
  if (!cal.revisit_upcoming?.length) {
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = "No upcoming revisit dates scheduled.";
    upEl.append(p);
  } else {
    for (const d of cal.revisit_upcoming) {
      const row = document.createElement("div");
      row.className = "score-row";
      const info = document.createElement("div");
      info.className = "score-row-label";
      const t = document.createElement("strong");
      t.textContent = d.title;
      const m = document.createElement("span");
      m.className = "muted tiny";
      m.textContent = `Scheduled for ${d.revisit_date}`;
      info.append(t, m);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-ghost btn-sm";
      btn.textContent = "Open";
      btn.addEventListener("click", () => openDecision(d.id));
      row.append(info, btn);
      upEl.append(row);
    }
  }

  const outEl = $("recent-outcomes-list");
  outEl.replaceChildren();
  if (!cal.recent_outcomes?.length) {
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = "No check-ins logged yet.";
    outEl.append(p);
  } else {
    const ratingLbl = { glad: "Glad I chose it", mixed: "Mixed", regret: "Would pick differently" };
    const worryLbl = { no: "Worry didn't happen", partly: "Worry partly happened", yes: "Worry happened" };
    for (const o of cal.recent_outcomes) {
      const item = document.createElement("div");
      item.className = "option-item";
      const h = document.createElement("div");
      h.className = "item-head";
      const t = document.createElement("strong");
      t.textContent = o.decision_title || "Decision";
      const badges = document.createElement("div");
      badges.className = "inline-row";
      const rb = document.createElement("span");
      rb.className = `badge ${o.outcome_rating === "glad" ? "badge-ok" : o.outcome_rating === "regret" ? "badge-danger" : ""}`;
      rb.textContent = ratingLbl[o.outcome_rating] || o.outcome_rating;
      const wb = document.createElement("span");
      wb.className = `badge ${o.worry_happened === "no" ? "badge-ok" : o.worry_happened === "yes" ? "badge-warm" : ""}`;
      wb.textContent = worryLbl[o.worry_happened] || o.worry_happened;
      badges.append(rb, wb);
      h.append(t, badges);
      item.append(h);
      if (o.takeaway) {
        const p = document.createElement("p");
        p.className = "muted tiny";
        p.textContent = o.takeaway;
        item.append(p);
      }
      outEl.append(item);
    }
  }
}

function openOutcomeDialog(dec) {
  $("outcome-decision-id").value = dec.id;
  $("outcome-decision-subtitle").textContent = dec.title;
  $("outcome-takeaway").value = "";
  document.querySelectorAll("[data-outcome-rating]").forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.outcomeRating === "glad"));
  });
  document.querySelectorAll("[data-worry-happened]").forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.worryHappened === "no"));
  });
  openDialog($("outcome-dialog"), { initialFocus: "#outcome-cancel-btn" });
}

// ── Tab 4: Settings ──────────────────────────────────────────────────────────

function renderSettingsTab() {
  const prof = state.profile || {};
  $("settings-default-mode").value = prof.default_mode || "guided";
  $("settings-timezone").value = prof.timezone || "";
  $("settings-notes").value = prof.notes || "";
}

// ── AI Adviser Split-Pane & Zero-Leak Streaming ──────────────────────────────

let _newDecisionAutofill = null;

function setAdvisorOpen(open, { persist = true } = {}) {
  state.advisorOpen = Boolean(open);
  if (_advisorDrawer) {
    _advisorDrawer.setOpen(state.advisorOpen, { persist });
  }
  const advBtn = $("toggle-advisor-btn");
  if (advBtn) {
    advBtn.setAttribute("aria-label", state.advisorOpen ? "Close AI Adviser" : "Open AI Adviser");
    advBtn.title = state.advisorOpen ? "Close AI Adviser (Ctrl/Cmd+. or A)" : "AI Adviser (Ctrl/Cmd+. or A)";
  }
  if (state.advisorOpen) {
    ensureAdvisorThreadsLoaded();
  }
}

async function ensureAdvisorThreadsLoaded({ force = false } = {}) {
  if (!force && state.activeThreadId && state.advisorThreads.length > 0) return;
  if (_advisorThreadsInFlight) return _advisorThreadsInFlight;
  _advisorThreadsInFlight = (async () => {
    try {
      const data = await api("/api/advisor/threads");
      state.advisorThreads = data.threads || [];
      if (state.advisorThreads.length === 0) {
        const created = await api("/api/advisor/threads", {
          method: "POST",
          body: { title: "New chat", decision_id: state.currentDecision?.id || "" },
        });
        state.advisorThreads = [created.thread];
      }
      if (!state.activeThreadId || !state.advisorThreads.some((t) => t.id === state.activeThreadId)) {
        state.activeThreadId = state.advisorThreads[0].id;
      }
      renderAdvisorThreadSelect();
      await loadAdvisorThread(state.activeThreadId);
    } finally {
      _advisorThreadsInFlight = null;
    }
  })();
  return _advisorThreadsInFlight;
}

function renderAdvisorThreadSelect() {
  const bar = $("advisor-thread-bar");
  const sel = $("chat-thread-select");
  sel.replaceChildren();
  for (const t of state.advisorThreads) {
    const opt = document.createElement("option");
    opt.value = t.id;
    opt.textContent = t.title || "New chat";
    if (t.id === state.activeThreadId) opt.selected = true;
    sel.append(opt);
  }
  const hasMultiple = state.advisorThreads.length > 1;
  bar.hidden = !hasMultiple;
  $("chat-delete-thread-btn").hidden = !hasMultiple;
}

async function loadAdvisorThread(threadId) {
  if (!threadId) return;
  const data = await api(`/api/advisor/threads/${encodeURIComponent(threadId)}`);
  state.activeThreadId = threadId;
  state.advisorMessages = data.messages || [];
  state.advisorProposals = data.proposals || [];
  renderAdvisorMessages();
}

function renderAdvisorQuickChips() {
  const wrap = $("advisor-prompts");
  wrap.replaceChildren();
  const dec = state.currentDecision;
  $("advisor-context-subtitle").textContent = dec
    ? `Helping with: ${dec.title}`
    : "Drafts starter lists you can keep, edit, or delete";

  const chips = dec
    ? dec.mode === "guided"
      ? [
          [
            "What am I missing?",
            "Look at my current board and point out 1–2 angles, hybrid options, or hidden constraints that aren't on the list yet. If concrete items make sense, include a 1-click proposal.",
          ],
          [
            "Challenge my lean",
            "Steelman the case against my current leading option — what assumption could turn out wrong, and what cheap 15-minute check would test it?",
          ],
          [
            "Draft a low-risk test",
            "Suggest 1–2 small, reversible experiments or staged options I could try before committing fully, in a 1-click proposal.",
          ],
          [
            "Break the tie",
            "Compare my top options directly, name the 1–2 factors that actually separate them, and draft a 1-click commitment or low-risk next step I can react to. Do not ask open-ended questions.",
          ],
        ]
      : [
          [
            "Draft options",
            "Draft 3–4 concrete options (including a lower-risk middle ground) in a 1-click proposal so I can keep, edit, or delete them. Do not ask open-ended questions.",
          ],
          [
            "Draft priorities",
            "Draft 3–5 tailored priorities that separate my options in a 1-click proposal so I can keep, edit, or delete them. Do not ask open-ended questions.",
          ],
          [
            "Draft scores",
            "Draft tentative 1–5 scores for my options and priorities in a 1-click proposal so I can just adjust anything that feels off. Do not ask open-ended questions.",
          ],
          [
            "Break the tie",
            "Compare my top options directly, name the 1–2 factors that actually separate them, and draft a 1-click commitment or low-risk next step I can react to. Do not ask open-ended questions.",
          ],
        ]
    : [
        [
          "Which decision first?",
          "Look at my active decisions and pick the single easiest or highest-leverage one to move forward today, with a concrete starter list. Do not ask open-ended questions.",
        ],
        [
          "Review my patterns",
          "Check my past decisions and calibration notes — list 2–3 concrete patterns to keep in mind. Do not ask open-ended questions.",
        ],
      ];

  for (const [label, prompt] of chips) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "tb-chip";
    b.textContent = label;
    b.addEventListener("click", () => sendAdvisorMessage(prompt));
    wrap.append(b);
  }
}

function buildProposalPreviewItems(prop) {
  const action = prop.action || prop.action_type || "";
  const payload = prop.payload || {};
  const previewItems = [];

  if (action === "manage_options" && Array.isArray(payload.add)) {
    for (const item of payload.add) {
      const lbl = typeof item === "string" ? item : item?.title;
      if (lbl) previewItems.push(`+ Option: ${lbl}`);
    }
  } else if (action === "manage_criteria") {
    const crits = state.currentDecision?.criteria || [];
    const critName = (ref) => {
      const id = typeof ref === "string" ? ref : ref?.criterion_id || ref?.id;
      const hit = crits.find((c) => c.id === id);
      return hit?.name || (typeof ref === "string" ? ref : ref?.criterion_name || ref?.current_name || "factor");
    };
    for (const item of Array.isArray(payload.add) ? payload.add : []) {
      const lbl = typeof item === "string" ? item : item?.name;
      if (lbl) previewItems.push(`+ Factor: ${lbl}`);
    }
    for (const item of Array.isArray(payload.update) ? payload.update : []) {
      if (!item || typeof item !== "object") continue;
      const cur = critName(item);
      const bits = [];
      if (item.name && item.name !== cur) bits.push(`rename to ${item.name}`);
      if (item.description) bits.push(`meaning: ${item.description}`);
      if (item.weight != null) bits.push(`weight ${item.weight}/5`);
      if (item.is_dealbreaker != null) bits.push(item.is_dealbreaker ? "dealbreaker" : "not a dealbreaker");
      if (bits.length) previewItems.push(`Update ${cur}: ${bits.join("; ")}`);
    }
    for (const ref of Array.isArray(payload.remove) ? payload.remove : []) {
      previewItems.push(`Remove factor: ${critName(ref)}`);
    }
  } else if (action === "add_parked_thoughts") {
    for (const item of Array.isArray(payload.items) ? payload.items : []) {
      const txt = typeof item === "string" ? item : item?.text;
      if (txt) previewItems.push(`+ Parked: ${txt}`);
    }
  } else if (action === "manage_parked") {
    const parked = state.currentDecision?.parked || [];
    const parkedText = (ref) => {
      const id = typeof ref === "string" ? ref : ref?.parked_id || ref?.id;
      const hit = parked.find((p) => p.id === id);
      return hit?.text || (typeof ref === "string" ? ref : ref?.match_text || ref?.current_text || "parked item");
    };
    for (const item of Array.isArray(payload.add) ? payload.add : []) {
      const txt = typeof item === "string" ? item : item?.text;
      if (txt) previewItems.push(`+ Parked: ${txt}`);
    }
    for (const item of Array.isArray(payload.update) ? payload.update : []) {
      if (item && typeof item === "object" && (item.text || item.kind)) {
        previewItems.push(`Update ${parkedText(item)} to ${item.text || parkedText(item)}${item.kind ? ` (${item.kind})` : ""}`);
      }
    }
    for (const ref of Array.isArray(payload.resolve) ? payload.resolve : []) {
      previewItems.push(`Resolve: ${parkedText(ref)}`);
    }
    for (const ref of Array.isArray(payload.reopen) ? payload.reopen : []) {
      previewItems.push(`Reopen: ${parkedText(ref)}`);
    }
    for (const ref of Array.isArray(payload.remove) ? payload.remove : []) {
      previewItems.push(`Remove: ${parkedText(ref)}`);
    }
  } else if (action === "create_decision") {
    for (const o of payload.options || []) {
      const lbl = typeof o === "string" ? o : o?.title;
      if (lbl) previewItems.push(`+ Option: ${lbl}`);
    }
    for (const c of payload.criteria || []) {
      const lbl = typeof c === "string" ? c : c?.name;
      if (lbl) previewItems.push(`+ Factor: ${lbl}`);
    }
  }
  return previewItems;
}

function refreshBatchBarForMessage(messageId) {
  const stack = document.querySelector(`.proposals-stack[data-message-id="${CSS.escape(String(messageId || ""))}"]`);
  if (!stack) return;
  const bar = stack.querySelector(".tb-proposal-batch");
  if (!bar) return;
  const remaining = state.advisorProposals.filter((p) => p.message_id === messageId && p.status === "pending");
  if (remaining.length < 2) {
    bar.remove();
  } else {
    const lbl = bar.querySelector("span");
    if (lbl) lbl.textContent = `${remaining.length} proposed changes ready`;
  }
}

function buildProposalCard(prop) {
  const normalized = {
    ...prop,
    action: prop.action || prop.action_type || "action",
  };
  const card = renderProposalCard(normalized, {
    undoWindowMs: 10000,
    onApply: async () => {
      const resp = await api(`/api/advisor/proposals/${encodeURIComponent(prop.id)}/apply`, { method: "POST" });
      Object.assign(prop, resp.proposal);
      Object.assign(normalized, resp.proposal, { action: resp.proposal.action || resp.proposal.action_type || normalized.action });
      if (resp.result?.decision && resp.result?.analysis) {
        setCurrentBundle(resp.result.decision, resp.result.analysis);
        setActiveTab("work");
        renderWorkbench();
        renderAdvisorQuickChips();
        syncUrlHash();
      }
      refreshBatchBarForMessage(prop.message_id);
      await refreshDecisions();
      showToast(`Applied: ${resp.proposal.title}`);
    },
    onDismiss: async () => {
      const resp = await api(`/api/advisor/proposals/${encodeURIComponent(prop.id)}/dismiss`, { method: "POST" });
      Object.assign(prop, resp.proposal);
      Object.assign(normalized, resp.proposal);
      refreshBatchBarForMessage(prop.message_id);
    },
    onUndo: async () => {
      try {
        const resp = await api(`/api/advisor/proposals/${encodeURIComponent(prop.id)}/undo`, { method: "POST" });
        Object.assign(prop, resp.proposal);
        Object.assign(normalized, resp.proposal);
        if (resp.result?.deleted_decision_id) {
          if (state.currentDecision?.id === resp.result.deleted_decision_id) {
            state.currentDecision = null;
            state.currentAnalysis = null;
            renderWorkbench();
            renderAdvisorQuickChips();
            syncUrlHash();
          }
        } else if (resp.result?.decision && resp.result?.analysis) {
          setCurrentBundle(resp.result.decision, resp.result.analysis);
          renderWorkbench();
          renderAdvisorQuickChips();
        }
        await refreshDecisions();
        showToast(`Undid: ${resp.proposal.title}`);
      } catch (err) {
        showToast(err.message || "Could not undo proposal.");
        throw err;
      }
    },
  });

  if (prop.status === "pending") {
    const previewItems = buildProposalPreviewItems(prop);
    if (previewItems.length > 0) {
      const ul = document.createElement("ul");
      ul.className = "mini-list";
      for (const txt of previewItems.slice(0, 6)) {
        const li = document.createElement("li");
        li.textContent = txt;
        ul.append(li);
      }
      const actionsRow = card.querySelector(".tb-proposal-actions");
      if (actionsRow) card.insertBefore(ul, actionsRow);
      else card.append(ul);
    }
  }
  return card;
}

async function batchApplyProposals(messageId) {
  const pendingIds = state.advisorProposals
    .filter((p) => p.message_id === messageId && p.status === "pending")
    .map((p) => p.id);
  if (pendingIds.length === 0) return;
  try {
    const resp = await api("/api/advisor/proposals/batch-apply", {
      method: "POST",
      body: { proposal_ids: pendingIds },
    });
    for (const updated of resp.applied || []) {
      const idx = state.advisorProposals.findIndex((p) => p.id === updated.id);
      if (idx !== -1) state.advisorProposals[idx] = updated;
    }
    if (resp.result?.decision && resp.result?.analysis) {
      setCurrentBundle(resp.result.decision, resp.result.analysis);
      setActiveTab("work");
      renderWorkbench();
      renderAdvisorQuickChips();
      syncUrlHash();
    }
    await refreshDecisions();
    renderAdvisorMessages();
    showToast(`Applied ${resp.count || pendingIds.length} proposals.`);
  } catch (err) {
    showToast(err.message || "Could not apply all proposals.");
  }
}

async function batchDismissProposals(messageId) {
  const pendingIds = state.advisorProposals
    .filter((p) => p.message_id === messageId && p.status === "pending")
    .map((p) => p.id);
  if (pendingIds.length === 0) return;
  try {
    const resp = await api("/api/advisor/proposals/dismiss", {
      method: "POST",
      body: { proposal_ids: pendingIds },
    });
    for (const updated of resp.dismissed || []) {
      const idx = state.advisorProposals.findIndex((p) => p.id === updated.id);
      if (idx !== -1) state.advisorProposals[idx] = updated;
    }
    renderAdvisorMessages();
  } catch (err) {
    showToast(err.message || "Could not dismiss proposals.");
  }
}

function renderAdvisorMessages() {
  const wrap = $("advisor-messages");
  wrap.replaceChildren();

  if (state.advisorMessages.length === 0) {
    const empty = document.createElement("div");
    empty.className = "chat-empty";
    const strong = document.createElement("strong");
    strong.textContent = "Ready when you are.";
    const p = document.createElement("p");
    p.textContent =
      "Tell me what you're deciding and I'll draft concrete starter lists (options, priorities, or scores) in 1-click cards you can keep, edit, or delete — no open-ended questions.";
    empty.append(strong, p);
    wrap.append(empty);
    return;
  }

  const propsByMsg = new Map();
  for (const p of state.advisorProposals) {
    if (!propsByMsg.has(p.message_id)) propsByMsg.set(p.message_id, []);
    propsByMsg.get(p.message_id).push(p);
  }

  for (let i = 0; i < state.advisorMessages.length; i += 1) {
    const msg = state.advisorMessages[i];
    const bubble = document.createElement("div");
    bubble.className = `chat-bubble ${msg.role === "user" ? "chat-bubble-user" : "chat-bubble-assistant"}`;

    if (msg.role === "user") {
      bubble.textContent = msg.content;
    } else {
      if (msg.steps?.length) {
        const det = document.createElement("details");
        det.className = "tb-tool-trace";
        const sum = document.createElement("summary");
        sum.textContent = `Checked ${msg.steps.length} context step${msg.steps.length === 1 ? "" : "s"}`;
        const ul = document.createElement("ul");
        ul.className = "tb-tool-list";
        for (const st of msg.steps) {
          const li = document.createElement("li");
          li.textContent = st.label || st.detail || st.tool || "Step";
          ul.append(li);
        }
        det.append(sum, ul);
        bubble.append(det);
      }

      const { text: safeText, malformedBlocks } = sanitizeStreamingProposals(msg.content, PROPOSAL_FENCE, {
        isFinal: true,
      });
      const md = document.createElement("div");
      md.className = "chat-md";
      renderMarkdown(md, safeText || "(Updated board proposals below)");
      bubble.append(md);

      for (const bad of malformedBlocks) {
        bubble.append(
          renderProposalCard({
            state: "malformed",
            title: "Unparsed proposal draft (click to inspect)",
            malformedRaw: bad,
          }),
        );
      }

      const msgProps = propsByMsg.get(msg.id) || [];
      if (msgProps.length > 0) {
        const stack = document.createElement("div");
        stack.className = "proposals-stack";
        stack.dataset.messageId = String(msg.id || "");
        const pending = msgProps.filter((p) => p.status === "pending");
        if (pending.length >= 2) {
          stack.append(
            renderProposalBatchBar(pending.length, {
              onApplyAll: () => batchApplyProposals(msg.id),
              onDismissAll: () => batchDismissProposals(msg.id),
            }),
          );
        }
        for (const p of msgProps) stack.append(buildProposalCard(p));
        bubble.append(stack);
      }

      const prevUser =
        i === state.advisorMessages.length - 1
          ? [...state.advisorMessages].slice(0, i).reverse().find((m) => m.role === "user")
          : null;
      bubble.append(
        renderTurnFooter({
          text: safeText,
          model: msg.model || "",
          onRetry: prevUser ? () => sendAdvisorMessage(prevUser.content) : null,
        }),
      );
    }

    wrap.append(bubble);
  }
  _chatAutoScroll?.scrollToBottom(true);
}

async function openAdvisorWithPrompt(promptText) {
  setAdvisorOpen(true);
  await ensureAdvisorThreadsLoaded();
  await sendAdvisorMessage(promptText);
}

async function sendAdvisorMessage(rawMessage) {
  const message = String(rawMessage || "").trim();
  if (!message || state.advisorStreaming) return;
  await ensureAdvisorThreadsLoaded();
  if (!state.activeThreadId) return;

  state.advisorStreaming = true;
  $("advisor-send-btn").disabled = true;
  $("advisor-cancel-btn").hidden = false;

  const wrap = $("advisor-messages");
  if (state.advisorMessages.length === 0) wrap.replaceChildren();

  const userBubble = document.createElement("div");
  userBubble.className = "chat-bubble chat-bubble-user";
  userBubble.textContent = message;
  wrap.append(userBubble);

  const liveBubble = document.createElement("div");
  liveBubble.className = "chat-bubble chat-bubble-assistant";

  const activityRow = document.createElement("div");
  const startedAt = performance.now();
  let activityCtrl = renderLiveActivity(activityRow, {
    text: "Thinking through this...",
    startedAt,
    active: true,
  });

  const stepsDet = document.createElement("details");
  stepsDet.className = "tb-tool-trace";
  stepsDet.hidden = true;
  const stepsSum = document.createElement("summary");
  stepsSum.textContent = "Working...";
  const stepsUl = document.createElement("ul");
  stepsUl.className = "tb-tool-list";
  stepsDet.append(stepsSum, stepsUl);

  const mdDiv = document.createElement("div");
  mdDiv.className = "chat-md";

  const proposalSlot = document.createElement("div");
  proposalSlot.className = "proposals-stack";

  liveBubble.append(activityRow, stepsDet, mdDiv, proposalSlot);
  wrap.append(liveBubble);
  _chatAutoScroll?.reset();

  let latestRaw = "";
  let pendingBuilding = false;
  let pendingCountHint = 1;
  let pendingTitlesHint = [];
  let throttleTimer = null;
  const liveSteps = [];

  const refreshLiveTrace = () => {
    const items = liveSteps.filter(Boolean);
    if (items.length === 0) return;
    stepsDet.hidden = false;
    stepsSum.textContent = `Checked ${items.length} context step${items.length === 1 ? "" : "s"}`;
    stepsUl.replaceChildren();
    for (const st of items) {
      const li = document.createElement("li");
      li.textContent = st.label || st.detail || st.tool || "Step";
      stepsUl.append(li);
    }
  };

  const flushRender = () => {
    throttleTimer = null;
    const sanitized = sanitizeStreamingProposals(latestRaw, PROPOSAL_FENCE, { isFinal: false });
    if (sanitized.text) {
      if (stepsDet.open) stepsDet.open = false;
      renderMarkdown(mdDiv, sanitized.text);
    }
    const titles = sanitized.titles?.length ? sanitized.titles : pendingTitlesHint;
    syncPendingProposalPlaceholder(proposalSlot, {
      buildingProposal: Boolean(pendingBuilding || sanitized.buildingProposal),
      pendingCount: Math.max(sanitized.pendingCount || 0, pendingCountHint || 1),
      titles,
    });
    _chatAutoScroll?.scrollToBottom();
  };

  const scheduleRender = () => {
    if (!throttleTimer) {
      throttleTimer = window.setTimeout(flushRender, 65);
    }
  };

  const ac = new AbortController();
  state.advisorAbortController = ac;

  try {
    const resp = await fetch(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}/chat`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Timezone": getClientTz(),
      },
      credentials: "same-origin",
      signal: ac.signal,
      body: JSON.stringify({
        message,
        decision_id: state.currentDecision?.id || "",
        today: state.today,
        active_tab: state.activeTab,
      }),
    });

    if (!resp.ok || !resp.body) {
      const errText = await resp.text();
      throw new Error(errText || `Advisor failed (${resp.status})`);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const chunks = buffer.split("\n\n");
      buffer = chunks.pop() || "";

      for (const chunk of chunks) {
        let evName = "";
        let evData = "";
        for (const ln of chunk.split("\n")) {
          if (ln.startsWith("event:")) evName = ln.slice(6).trim();
          else if (ln.startsWith("data:")) evData += ln.slice(5).trim();
        }
        if (!evData) continue;
        let ev;
        try {
          ev = JSON.parse(evData);
        } catch {
          continue;
        }
        const kind = ev.type || evName;
        if (kind === "text_delta") {
          latestRaw += ev.text || "";
          activityCtrl = renderLiveActivity(activityRow, {
            text: "Writing response...",
            startedAt,
            active: true,
          });
          scheduleRender();
        } else if (kind === "delta") {
          if (typeof ev.content === "string") latestRaw = ev.content;
          else latestRaw += ev.text || "";
          activityCtrl = renderLiveActivity(activityRow, {
            text: "Writing response...",
            startedAt,
            active: true,
          });
          scheduleRender();
        } else if (kind === "proposal_building") {
          pendingBuilding = Boolean(ev.building ?? true);
          if (ev.count) pendingCountHint = ev.count;
          if (Array.isArray(ev.titles)) pendingTitlesHint = ev.titles;
          activityCtrl = renderLiveActivity(activityRow, {
            text: "Drafting board update...",
            startedAt,
            active: true,
          });
          scheduleRender();
        } else if (kind === "tool_start" || kind === "tool_end" || kind === "step") {
          const step = ev.step || { tool: ev.tool, label: ev.detail || ev.label || ev.tool };
          const idx = typeof step.index === "number" ? step.index : liveSteps.length;
          liveSteps[idx] = step;
          if (!latestRaw) stepsDet.open = true;
          refreshLiveTrace();
          activityCtrl = renderLiveActivity(activityRow, {
            text: step.label || step.detail || "Reviewing decision context...",
            startedAt,
            active: true,
          });
        } else if (kind === "status") {
          if (ev.cancelled || ev.status === "cancelled") {
            activityCtrl.stop();
            renderLiveActivity(activityRow, { active: false });
            syncPendingProposalPlaceholder(proposalSlot, { buildingProposal: false });
            if (ev.content) renderMarkdown(mdDiv, ev.content);
          } else if (ev.label || ev.message) {
            activityCtrl = renderLiveActivity(activityRow, {
              text: ev.label || ev.message,
              startedAt,
              active: true,
            });
          }
        } else if (kind === "done") {
          if (throttleTimer) clearTimeout(throttleTimer);
          activityCtrl.stop();
          renderLiveActivity(activityRow, { active: false });
          await loadAdvisorThread(state.activeThreadId);
          const threadsData = await api("/api/advisor/threads");
          state.advisorThreads = threadsData.threads || state.advisorThreads;
          renderAdvisorThreadSelect();
        } else if (kind === "cancelled") {
          activityCtrl.stop();
          renderLiveActivity(activityRow, { active: false });
          syncPendingProposalPlaceholder(proposalSlot, { buildingProposal: false });
        } else if (kind === "error") {
          activityCtrl.stop();
          renderLiveActivity(activityRow, { active: false });
          syncPendingProposalPlaceholder(proposalSlot, { buildingProposal: false });
          mdDiv.textContent = ev.error || ev.message || "AI Adviser encountered an error.";
        }
      }
    }
  } catch (err) {
    activityCtrl.stop();
    renderLiveActivity(activityRow, { active: false });
    syncPendingProposalPlaceholder(proposalSlot, { buildingProposal: false });
    if (err.name !== "AbortError") {
      mdDiv.textContent = err.message || "Could not reach AI Adviser.";
    }
  } finally {
    activityCtrl.stop();
    if (throttleTimer) clearTimeout(throttleTimer);
    state.advisorStreaming = false;
    state.advisorAbortController = null;
    $("advisor-send-btn").disabled = false;
    $("advisor-cancel-btn").hidden = true;
  }
}

// ── New Decision Dialog (Shared 🤖 Autofill | Manual) ────────────────────────

function syncModalPace(mode) {
  const target = ["guided", "quick", "deep"].includes(mode) ? mode : "guided";
  $("new-dec-mode-input").value = target;
  document.querySelectorAll("[data-modal-mode]").forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.modalMode === target));
  });
}

function syncModalRev(rev) {
  const target = ["two_way", "costly", "one_way"].includes(rev) ? rev : "two_way";
  $("new-dec-rev-input").value = target;
  document.querySelectorAll("[data-modal-rev]").forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.modalRev === target));
  });
}

function openNewDecisionDialog({ mode = "autofill" } = {}) {
  $("new-decision-modal-form").reset();
  _extractedGoodEnoughBar = "";
  syncModalPace(state.startMode || "guided");
  syncModalRev("two_way");
  _newDecisionAutofill?.reset();
  _newDecisionAutofill?.open({ mode });
}

function initNewDecisionDialog() {
  const dlg = $("new-decision-dialog");
  if (!dlg) return;

  document.querySelectorAll("[data-modal-mode]").forEach((btn) => {
    btn.addEventListener("click", () => syncModalPace(btn.dataset.modalMode));
  });
  document.querySelectorAll("[data-modal-rev]").forEach((btn) => {
    btn.addEventListener("click", () => syncModalRev(btn.dataset.modalRev));
  });

  _newDecisionAutofill = attachAutofillPane(dlg, {
    endpoint: "/api/decisions/extract",
    mode: "autofill",
    onExtracted: (data) => {
      const f = data?.fields || data || {};
      const filled = [];
      if (f.title) {
        $("new-dec-title").value = f.title;
        filled.push($("new-dec-title"));
      }
      if (f.mode) syncModalPace(f.mode);
      if (f.reversibility) syncModalRev(f.reversibility);
      if (f.core_question) {
        $("new-dec-question").value = f.core_question;
        filled.push($("new-dec-question"));
      }
      if (f.deadline) {
        $("new-dec-deadline").value = f.deadline;
        filled.push($("new-dec-deadline"));
      }
      _extractedGoodEnoughBar = String(f.good_enough_bar || "").trim();
      if (f.brain_dump) {
        $("new-dec-dump").value = f.brain_dump;
        filled.push($("new-dec-dump"));
      }
      if (Array.isArray(f.options) && f.options.length > 0) {
        $("new-dec-options").value = f.options
          .map((o) => (typeof o === "string" ? o : o?.title || ""))
          .filter(Boolean)
          .join("\n");
        filled.push($("new-dec-options"));
      }
      if (Array.isArray(f.criteria) && f.criteria.length > 0) {
        $("new-dec-criteria").value = f.criteria
          .map((c) => (typeof c === "string" ? c : c?.name || ""))
          .filter(Boolean)
          .join("\n");
        filled.push($("new-dec-criteria"));
      }
      if (Array.isArray(f.parked) && f.parked.length > 0) {
        $("new-dec-parked").value = f.parked
          .map((p) => (typeof p === "string" ? p : p?.text || ""))
          .filter(Boolean)
          .join("\n");
        filled.push($("new-dec-parked"));
      }
      if (filled.length > 0) flashAutofilled(filled);
      return filled;
    },
  });

  $("new-decision-modal-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const title = $("new-dec-title").value.trim();
    const dump = $("new-dec-dump").value.trim();
    if (!title && !dump) {
      $("new-dec-title").focus();
      showToast("Add a decision title or context to continue.");
      return;
    }
    const splitLines = (raw) =>
      String(raw || "")
        .split(/\r?\n/)
        .map((ln) => ln.trim())
        .filter(Boolean);
    const options = splitLines($("new-dec-options").value).map((t) => ({ title: t }));
    const criteria = splitLines($("new-dec-criteria").value).map((name) => ({ name, weight: 3 }));
    const parked = splitLines($("new-dec-parked").value).map((text) => ({ kind: "worry", text }));

    const createBtn = $("new-decision-create-btn");
    setBtnLoading(createBtn, true);
    try {
      const data = await api("/api/decisions", {
        method: "POST",
        body: {
          title,
          mode: $("new-dec-mode-input").value || state.startMode || "guided",
          reversibility: $("new-dec-rev-input").value || "two_way",
          core_question: $("new-dec-question").value.trim(),
          deadline: $("new-dec-deadline").value.trim(),
          good_enough_bar: _extractedGoodEnoughBar,
          brain_dump: dump,
          options,
          criteria,
          parked,
        },
      });
      closeDialog(dlg, "ok");
      setCurrentBundle(data.decision, data.analysis);
      await refreshDecisions();
      setActiveTab("work");
      renderWorkbench();
      renderAdvisorQuickChips();
      syncUrlHash();
      showToast(`Started "${data.decision.title}"`);
    } catch (err) {
      showToast(err.message || "Could not create decision.");
    } finally {
      setBtnLoading(createBtn, false);
    }
  });
}

// ── Event Binding & Bootstrap ────────────────────────────────────────────────

async function signOut() {
  flushPendingUndoCommits({ keepalive: true });
  try {
    await api("/api/auth/logout", { method: "POST", allowUnauth: true });
  } catch {
    // ignore
  }
  await purgeOnSignOut({ dataCachePrefix: "decisions-data-" });
  showAuthGate();
}

function bindEvents() {
  initNewDecisionDialog();

  _shortcutsCtrl = initShortcutsDialog({
    appShell: $("app-shell"),
    shortcuts: [
      { description: "Toggle AI Adviser", keys: ["Ctrl/Cmd", ".", "or", "a"] },
      { description: "Switch tabs (Workbench / Decisions / Calibration / Settings)", keys: ["1", "2", "3", "4"] },
      { description: "New Decision (Autofill / Manual)", keys: ["n"] },
      { description: "Show keyboard shortcuts", keys: ["?"] },
      { description: "Close dialog / drawer", keys: ["Esc"] },
    ],
  });

  const suiteMenu = $("suite-menu");
  if (suiteMenu) {
    suiteMenu.setUtilities([
      {
        id: "suite-export-btn",
        label: "Export JSON",
        icon: "download",
        onClick: () => {
          window.location.href = "/api/export?format=json";
        },
      },
    ]);
    suiteMenu.addEventListener("tb-shortcuts", () => _shortcutsCtrl?.open());
    suiteMenu.addEventListener("tb-logout", () => signOut());
  }

  initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    cssVar: "--advisor-width",
    storageKey: `${STORAGE_PREFIX}advisorWidthPx`,
    minPx: 340,
    maxRatio: 0.72,
    minMainPx: 360,
  });

  _advisorDrawer = initAdvisorDrawer({
    layout: $("workspace-layout"),
    pane: $("advisor-pane"),
    scrim: $("advisor-scrim"),
    toggleBtn: $("toggle-advisor-btn"),
    closeBtn: $("chat-close-btn"),
    appShell: $("app-shell"),
    storageKeyOpen: `${STORAGE_PREFIX}advisorOpen`,
    breakpointPx: 960,
    onOpen: () => {
      state.advisorOpen = true;
      ensureAdvisorThreadsLoaded();
    },
    onClose: () => {
      state.advisorOpen = false;
    },
  });

  _chatAutoScroll = initChatAutoScroll($("advisor-messages"));

  initChatComposer({
    textarea: $("advisor-input"),
    form: $("advisor-form"),
    onSubmit: (val) => {
      const msg = String(val || "").trim();
      if (!msg) return;
      const input = $("advisor-input");
      input.value = "";
      if (!CSS.supports("field-sizing", "content")) input.style.height = "";
      sendAdvisorMessage(msg);
    },
  });
  disableAutofill($("advisor-input"));

  // Dev login
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      const payload = await api("/api/auth/dev", { method: "POST", allowUnauth: true });
      await onAuthenticated(payload);
    } catch (err) {
      const errEl = $("auth-error");
      errEl.textContent = err.message || "Local dev login failed.";
      errEl.hidden = false;
    }
  });

  // Topbar & quick-start actions
  $("topbar-new-btn").addEventListener("click", () => openNewDecisionDialog({ mode: "autofill" }));
  $("list-new-btn").addEventListener("click", () => openNewDecisionDialog({ mode: "autofill" }));
  $("start-autofill-btn")?.addEventListener("click", () => openNewDecisionDialog({ mode: "autofill" }));

  // Tabs
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => setActiveTab(btn.dataset.tab));
  });
  $("resume-see-all-btn").addEventListener("click", () => setActiveTab("list"));

  // Start form mode selector
  document.querySelectorAll("[data-start-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.startMode = btn.dataset.startMode;
      document.querySelectorAll("[data-start-mode]").forEach((b) => {
        b.setAttribute("aria-pressed", String(b.dataset.startMode === state.startMode));
      });
      renderTemplatesGrid();
    });
  });

  // Start manual guided flow
  $("new-decision-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const dump = $("start-dump").value.trim();
    if (!dump) {
      $("start-dump").focus();
      showToast("Write a short question or thought to begin.");
      return;
    }
    try {
      const data = await api("/api/decisions", {
        method: "POST",
        body: {
          brain_dump: dump,
          mode: state.startMode,
          reversibility: state.startMode === "deep" ? "costly" : "two_way",
          ...(state.startMode === "guided" && dump.length <= 160 && !dump.includes("\n")
            ? { title: dump, brain_dump: "" }
            : {}),
        },
      });
      $("start-dump").value = "";
      setCurrentBundle(data.decision, data.analysis);
      await refreshDecisions();
      renderWorkbench();
      renderAdvisorQuickChips();
      syncUrlHash();
    } catch (err) {
      showToast(err.message || "Could not create decision.");
    }
  });

  // Active decision header buttons
  $("dec-close-btn").addEventListener("click", () => {
    state.currentDecision = null;
    state.currentAnalysis = null;
    renderWorkbench();
    renderAdvisorQuickChips();
    syncUrlHash();
  });
  $("dec-promote-btn").addEventListener("click", async () => {
    if (!state.currentDecision) return;
    const data = await api(`/api/decisions/${encodeURIComponent(state.currentDecision.id)}/promote`, {
      method: "POST",
    });
    setCurrentBundle(data.decision, data.analysis);
    await refreshDecisions();
    renderWorkbench();
    syncUrlHash();
    showToast("Upgraded to Deep Mode (5 steps).");
  });
  $("dec-export-md-btn").addEventListener("click", () => {
    if (!state.currentDecision) return;
    window.location.href = `/api/export?format=md&decision_id=${encodeURIComponent(state.currentDecision.id)}`;
  });

  // Step Prev / Next
  $("step-prev-btn").addEventListener("click", () => {
    if (state.currentDecision) goToStep(Number(state.currentDecision.current_step) - 1);
  });
  $("step-next-btn").addEventListener("click", () => {
    if (state.currentDecision) goToStep(Number(state.currentDecision.current_step) + 1);
  });

  // Decisions list filters & search
  document.querySelectorAll("[data-list-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.listFilter = btn.dataset.listFilter;
      document.querySelectorAll("[data-list-filter]").forEach((b) => {
        b.setAttribute("aria-pressed", String(b.dataset.listFilter === state.listFilter));
      });
      renderDecisionsList();
    });
  });
  $("list-search-input").addEventListener("input", (e) => {
    state.listSearch = e.target.value;
    renderDecisionsList();
  });

  // Pairwise dialog controls
  $("pairwise-back-btn").addEventListener("click", () => {
    if (state.pairwise && state.pairwise.index > 0) {
      state.pairwise.index -= 1;
      renderPairwiseStep();
    }
  });
  $("pairwise-apply-btn").addEventListener("click", async () => {
    const pw = state.pairwise;
    if (!pw) return;
    try {
      const comparisons = pw.pairs.map((p) => ({
        a: p.a.id,
        b: p.b.id,
        winner: p.winner || "tie",
      }));
      const data = await api(`/api/decisions/${encodeURIComponent(pw.decisionId)}/criteria/pairwise`, {
        method: "POST",
        body: { comparisons },
      });
      setCurrentBundle(data.decision, data.analysis);
      const nextStep = pw.advanceToStep;
      closeDialog($("pairwise-dialog"), "ok");
      if (nextStep) {
        await goToStep(nextStep, { bypassPairwiseGuard: true });
        showToast("Priorities ranked — now compare options one factor at a time.");
      } else {
        renderWorkbench();
        showToast("Priorities ranked from your pairwise choices.");
      }
    } catch (err) {
      showToast(err.message || "Could not apply pairwise weights.");
    }
  });

  // Outcome check-in dialog
  document.querySelectorAll("[data-outcome-rating]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-outcome-rating]").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
    });
  });
  document.querySelectorAll("[data-worry-happened]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-worry-happened]").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
    });
  });
  $("outcome-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const decId = $("outcome-decision-id").value;
    const ratingBtn = document.querySelector('[data-outcome-rating][aria-pressed="true"]');
    const worryBtn = document.querySelector('[data-worry-happened][aria-pressed="true"]');
    try {
      const data = await api(`/api/decisions/${encodeURIComponent(decId)}/outcomes`, {
        method: "POST",
        body: {
          outcome_rating: ratingBtn?.dataset.outcomeRating || "glad",
          worry_happened: worryBtn?.dataset.worryHappened || "no",
          takeaway: $("outcome-takeaway").value.trim(),
        },
      });
      if (state.currentDecision?.id === decId) {
        setCurrentBundle(data.decision, data.analysis);
      }
      state.calibration = data.calibration;
      closeDialog($("outcome-dialog"), "ok");
      await refreshDecisions();
      renderCalibrationTab();
      showToast("Check-in saved to Calibration Journal.");
    } catch (err) {
      showToast(err.message || "Could not save check-in.");
    }
  });

  // Settings form
  $("detect-tz-btn").addEventListener("click", () => {
    $("settings-timezone").value = getClientTz();
  });
  $("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const data = await api("/api/profile", {
        method: "PATCH",
        body: {
          default_mode: $("settings-default-mode").value,
          timezone: $("settings-timezone").value.trim(),
          notes: $("settings-notes").value.trim(),
        },
      });
      state.profile = data.profile;
      state.startMode = data.profile.default_mode || "guided";
      document.querySelectorAll("[data-start-mode]").forEach((b) => {
        b.setAttribute("aria-pressed", String(b.dataset.startMode === state.startMode));
      });
      renderTemplatesGrid();
      $("settings-saved-msg").textContent = "Saved.";
      window.setTimeout(() => {
        $("settings-saved-msg").textContent = "";
      }, 2000);
    } catch (err) {
      showToast(err.message || "Could not save preferences.");
    }
  });

  // Advisor thread controls & cancel
  $("chat-reset-btn").addEventListener("click", async () => {
    if (state.advisorMessages.length === 0) {
      focusIfFinePointer($("advisor-input"));
      showToast("Already in a fresh chat.");
      return;
    }
    const created = await api("/api/advisor/threads", {
      method: "POST",
      body: { title: "New chat", decision_id: state.currentDecision?.id || "" },
    });
    state.advisorThreads.unshift(created.thread);
    state.activeThreadId = created.thread.id;
    renderAdvisorThreadSelect();
    await loadAdvisorThread(created.thread.id);
    focusIfFinePointer($("advisor-input"));
  });
  $("chat-thread-select").addEventListener("change", (e) => loadAdvisorThread(e.target.value));
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.activeThreadId || state.advisorThreads.length <= 1) return;
    const ok = await confirmDialog({
      title: "Delete Thread",
      message: "Delete this AI Adviser conversation?",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    await api(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}`, { method: "DELETE" });
    state.advisorThreads = state.advisorThreads.filter((t) => t.id !== state.activeThreadId);
    state.activeThreadId = state.advisorThreads[0]?.id || "";
    renderAdvisorThreadSelect();
    if (state.activeThreadId) await loadAdvisorThread(state.activeThreadId);
  });
  $("advisor-cancel-btn").addEventListener("click", async () => {
    state.advisorAbortController?.abort();
    try {
      const url = state.activeThreadId
        ? `/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}/cancel`
        : "/api/advisor/cancel";
      await api(url, { method: "POST" });
    } catch {
      // ignore
    }
  });

  // Global keyboard shortcuts (guarded — advisor a / Cmd+. and ? handled by shared controllers)
  document.addEventListener("keydown", (e) => {
    const appShell = $("app-shell");
    if (appShell?.hidden) return;
    const tag = (e.target?.tagName || "").toLowerCase();
    const inEditable = tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable;
    if (document.querySelector("dialog:modal")) return;
    if (inEditable || e.metaKey || e.ctrlKey || e.altKey) return;

    if (e.key === "1") {
      setActiveTab("work");
    } else if (e.key === "2") {
      setActiveTab("list");
    } else if (e.key === "3") {
      setActiveTab("journal");
    } else if (e.key === "4") {
      setActiveTab("settings");
    } else if (e.key === "n") {
      e.preventDefault();
      openNewDecisionDialog({ mode: "autofill" });
    }
  });

  window.addEventListener("hashchange", () => applyUrlHash({ resetDefaults: true }));
}

async function onAuthenticated(payload) {
  const raw = payload?.raw && typeof payload.raw === "object" ? payload.raw : payload || {};
  state.user = payload?.user || raw.user || null;
  state.profile = payload?.profile || raw.profile || {};
  state.suite = payload?.suite || raw.suite || null;
  state.today = payload?.today || raw.today || new Date().toISOString().slice(0, 10);
  state.startMode = state.profile.default_mode || "guided";

  document.querySelectorAll("[data-start-mode]").forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.startMode === state.startMode));
  });

  $("auth-view").hidden = true;
  $("app-shell").hidden = false;

  const suiteMenu = $("suite-menu");
  if (suiteMenu && typeof suiteMenu.setSuite === "function") {
    suiteMenu.setSuite(state.suite || {}, state.user);
  }

  const [tplData] = await Promise.all([api("/api/templates"), refreshDecisions()]);
  state.templates = tplData.templates || [];
  renderTemplatesGrid();
  renderAdvisorQuickChips();

  state.advisorOpen = Boolean(_advisorDrawer?.isOpen());
  if (state.advisorOpen) {
    ensureAdvisorThreadsLoaded();
  }

  await applyUrlHash({ resetDefaults: false });
  renderWorkbench();
}

async function bootstrap() {
  bindEvents();
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  try {
    const pub = await api("/api/public-config", { allowUnauth: true });
    state.googleClientId = pub.google_oauth_client_id || pub.google_client_id || "";
    state.devBypass = Boolean(pub.dev_bypass_active ?? pub.dev_bypass);
  } catch {
    // fallback if offline
  }
  try {
    const boot = await fetchBootstrap();
    if (boot.authenticated) {
      await onAuthenticated(boot);
    } else {
      showAuthGate();
    }
  } catch {
    showAuthGate();
  }
}

bootstrap();
