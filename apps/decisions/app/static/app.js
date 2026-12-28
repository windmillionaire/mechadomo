import { renderMarkdown } from "/static/markdown.js?v=24";

const $ = (id) => document.getElementById(id);

const UI_ICON_PATHS = {
  close: "M4 4l8 8M12 4l-8 8",
  "arrow-left": "M13 8H3M7 4L3 8l4 4",
  "arrow-right": "M3 8h10M9 4l4 4-4 4",
  "arrow-up": "M8 13V3M4 7l4-4 4 4",
  "arrow-down": "M8 3v10M4 9l4 4 4-4",
  "arrow-up-right": "M5 11L11 5M6 5h5v5",
  "chevron-left": "M10 3.5L5.5 8 10 12.5",
  "chevron-right": "M6 3.5L10.5 8 6 12.5",
};

function makeUiIcon(kind, extraClass = "") {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", extraClass ? `ui-icon ${extraClass}` : "ui-icon");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.85");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", UI_ICON_PATHS[kind] || UI_ICON_PATHS["arrow-right"]);
  svg.append(path);
  return svg;
}

function setLabelWithIcon(node, label, kind, position = "end") {
  const span = document.createElement("span");
  span.textContent = label;
  const icon = makeUiIcon(kind);
  node.replaceChildren(...(position === "start" ? [icon, span] : [span, icon]));
}

function makeRobotIcon(size = 14) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", "ui-icon robot-icon");
  svg.setAttribute("width", String(size));
  svg.setAttribute("height", String(size));
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.85");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");

  const ant = document.createElementNS(ns, "line");
  ant.setAttribute("x1", "12");
  ant.setAttribute("y1", "3.4");
  ant.setAttribute("x2", "12");
  ant.setAttribute("y2", "6.5");

  const bulb = document.createElementNS(ns, "circle");
  bulb.setAttribute("cx", "12");
  bulb.setAttribute("cy", "2.9");
  bulb.setAttribute("r", "1.25");
  bulb.setAttribute("fill", "currentColor");
  bulb.setAttribute("stroke", "none");

  const head = document.createElementNS(ns, "rect");
  head.setAttribute("x", "4.5");
  head.setAttribute("y", "6.5");
  head.setAttribute("width", "15");
  head.setAttribute("height", "12.5");
  head.setAttribute("rx", "3.5");

  const ears = document.createElementNS(ns, "path");
  ears.setAttribute("d", "M2.25 11v3.5M21.75 11v3.5");

  const eyeL = document.createElementNS(ns, "circle");
  eyeL.setAttribute("cx", "9.25");
  eyeL.setAttribute("cy", "12");
  eyeL.setAttribute("r", "1.25");
  eyeL.setAttribute("fill", "currentColor");
  eyeL.setAttribute("stroke", "none");

  const eyeR = document.createElementNS(ns, "circle");
  eyeR.setAttribute("cx", "14.75");
  eyeR.setAttribute("cy", "12");
  eyeR.setAttribute("r", "1.25");
  eyeR.setAttribute("fill", "currentColor");
  eyeR.setAttribute("stroke", "none");

  const mouth = document.createElementNS(ns, "path");
  mouth.setAttribute("d", "M9.5 15.6h5");

  svg.append(ant, bulb, head, ears, eyeL, eyeR, mouth);
  return svg;
}

function setLabelWithRobotIcon(node, label) {
  const span = document.createElement("span");
  span.textContent = label;
  node.replaceChildren(makeRobotIcon(14), span);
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
let _toastTimer = null;
let _toastRemainingMs = 5000;
let _toastStartedAt = 0;
let _toastPaused = false;
let _deferredToast = null;
let _gsiInitialized = false;

const darkMql = window.matchMedia("(prefers-color-scheme: dark)");

// ── Hygiene & Accessibility Helpers ──────────────────────────────────────────

function disableAutofill(el) {
  if (!el) return el;
  el.setAttribute("autocomplete", "off");
  el.setAttribute("data-1p-ignore", "true");
  el.setAttribute("data-lpignore", "true");
  el.setAttribute("data-bwignore", "true");
  el.setAttribute("data-form-type", "other");
  return el;
}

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

function announceSR(text, hasActions = false) {
  const msg = hasActions ? `${text} Actions available.` : text;
  if (typeof document.ariaNotify === "function") {
    try {
      document.ariaNotify(msg);
      return;
    } catch {
      // fall through to live region
    }
  }
  const region = $("sr-live-region");
  if (region) {
    region.textContent = "";
    window.requestAnimationFrame(() => {
      region.textContent = msg;
    });
  }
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

function storeGet(key, fallback = null) {
  try {
    const val = window.localStorage.getItem(STORAGE_PREFIX + key);
    return val === null ? fallback : val;
  } catch {
    return fallback;
  }
}

function storeSet(key, value) {
  try {
    window.localStorage.setItem(STORAGE_PREFIX + key, String(value));
  } catch {
    // ignore storage failures
  }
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

// ── Native Dialog & Popover Fallbacks ────────────────────────────────────────

function setupDialogLightDismissFallback(dialog) {
  if (!dialog) return;
  dialog.addEventListener("close", () => {
    const prev = dialog.returnValue;
    window.setTimeout(() => {
      if (!dialog.open) dialog.returnValue = "";
    }, 0);
    if (_deferredToast && !document.querySelector("dialog:modal")) {
      const next = _deferredToast;
      _deferredToast = null;
      showToast(next.message, next.options);
    }
    return prev;
  });
  if (!("closedBy" in HTMLDialogElement.prototype)) {
    dialog.addEventListener("click", (event) => {
      if (event.target !== dialog) return;
      const rect = dialog.getBoundingClientRect();
      const inside =
        rect.top <= event.clientY &&
        event.clientY <= rect.top + rect.height &&
        rect.left <= event.clientX &&
        event.clientX <= rect.left + rect.width;
      if (!inside) dialog.close("cancel");
    });
  }
}

function setupPopoverPositionFallback(triggerBtn, popoverEl) {
  if (!triggerBtn || !popoverEl) return;
  const updatePos = () => {
    const r = triggerBtn.getBoundingClientRect();
    popoverEl.style.setProperty("--suite-pop-top", `${Math.round(r.bottom + 6)}px`);
    popoverEl.style.setProperty("--suite-pop-right", `${Math.max(8, Math.round(window.innerWidth - r.right))}px`);
  };
  popoverEl.addEventListener("toggle", (ev) => {
    if (ev.newState === "open") updatePos();
  });
  window.addEventListener("resize", () => {
    if (popoverEl.matches(":popover-open") || popoverEl.classList.contains(":popover-open")) {
      updatePos();
    }
  });
  if (!Object.hasOwn(HTMLElement.prototype, "popover")) {
    triggerBtn.addEventListener("click", (ev) => {
      ev.preventDefault();
      updatePos();
      popoverEl.classList.toggle(":popover-open");
    });
    document.addEventListener("click", (ev) => {
      if (
        popoverEl.classList.contains(":popover-open") &&
        !popoverEl.contains(ev.target) &&
        !triggerBtn.contains(ev.target)
      ) {
        popoverEl.classList.remove(":popover-open");
      }
    });
  }
}

function hidePopoverSafe(el) {
  if (!el) return;
  try {
    if (typeof el.hidePopover === "function" && el.matches(":popover-open")) {
      el.hidePopover();
    } else {
      el.classList.remove(":popover-open");
    }
  } catch {
    el.classList.remove(":popover-open");
  }
}

function showPopoverSafe(el) {
  if (!el) return;
  try {
    if (typeof el.showPopover === "function") {
      if (!el.matches(":popover-open")) el.showPopover();
    } else {
      el.classList.add(":popover-open");
    }
  } catch {
    el.classList.add(":popover-open");
  }
}

function confirmAction({ title = "Confirm Action", message = "Are you sure?", okLabel = "Confirm" }) {
  return new Promise((resolve) => {
    const dialog = $("confirm-dialog");
    $("confirm-dialog-title").textContent = title;
    $("confirm-dialog-message").textContent = message;
    $("confirm-dialog-ok").textContent = okLabel;
    const onClose = () => {
      dialog.removeEventListener("close", onClose);
      resolve(dialog.returnValue === "ok");
    };
    dialog.addEventListener("close", onClose);
    dialog.showModal();
  });
}

// ── 5-Second Undo Toast (popover="manual") ───────────────────────────────────

function flushPendingDelete() {
  const pending = state.pendingDelete;
  if (!pending) return;
  state.pendingDelete = null;
  if (_toastTimer) {
    clearTimeout(_toastTimer);
    _toastTimer = null;
  }
  hidePopoverSafe($("undo-toast"));
  pending.commit();
}

function clearToastTimer() {
  if (_toastTimer) {
    clearTimeout(_toastTimer);
    _toastTimer = null;
  }
}

function scheduleToastDismiss(ms) {
  clearToastTimer();
  _toastRemainingMs = ms;
  _toastStartedAt = Date.now();
  _toastTimer = window.setTimeout(() => {
    const pending = state.pendingDelete;
    state.pendingDelete = null;
    hidePopoverSafe($("undo-toast"));
    if (pending) pending.commit();
  }, ms);
}

function showToast(message, options = {}) {
  if (document.querySelector("dialog:modal")) {
    _deferredToast = { message, options };
    return;
  }
  if (state.pendingDelete && !options.preservePending) {
    flushPendingDelete();
  }
  const toast = $("undo-toast");
  const textEl = $("undo-toast-text");
  const undoBtn = $("undo-toast-btn");
  textEl.textContent = message;
  const hasUndo = Boolean(options.onUndo);
  undoBtn.hidden = !hasUndo;
  undoBtn.onclick = () => {
    clearToastTimer();
    const undoFn = options.onUndo;
    state.pendingDelete = null;
    hidePopoverSafe(toast);
    if (undoFn) undoFn();
  };
  showPopoverSafe(toast);
  announceSR(message, hasUndo);
  _toastPaused = false;
  scheduleToastDismiss(options.durationMs || 5000);
}

function initToastEvents() {
  const toast = $("undo-toast");
  const pause = () => {
    if (_toastPaused || !_toastTimer) return;
    _toastPaused = true;
    const elapsed = Date.now() - _toastStartedAt;
    _toastRemainingMs = Math.max(800, _toastRemainingMs - elapsed);
    clearToastTimer();
  };
  const resume = () => {
    if (!_toastPaused) return;
    _toastPaused = false;
    if (toast.matches(":popover-open") || toast.classList.contains(":popover-open")) {
      scheduleToastDismiss(_toastRemainingMs);
    }
  };
  toast.addEventListener("mouseenter", pause);
  toast.addEventListener("mouseleave", resume);
  toast.addEventListener("focusin", pause);
  toast.addEventListener("focusout", resume);
  $("undo-toast-close").addEventListener("click", () => {
    clearToastTimer();
    const pending = state.pendingDelete;
    state.pendingDelete = null;
    hidePopoverSafe(toast);
    if (pending) pending.commit();
  });
  window.addEventListener("beforeunload", () => {
    if (state.pendingDelete) {
      const pending = state.pendingDelete;
      state.pendingDelete = null;
      pending.commit(true);
    }
  });
}

// ── Auth & Dark-Mode Google Sign-In ──────────────────────────────────────────

function renderGoogleButton() {
  const slot = $("google-signin-slot");
  if (!slot || !state.googleClientId || !window.google?.accounts?.id) return;
  slot.replaceChildren();
  window.google.accounts.id.renderButton(slot, {
    type: "standard",
    shape: "rectangular",
    size: "large",
    text: "signin_with",
    theme: darkMql.matches ? "filled_black" : "outline",
  });
}

function initGoogleSignIn() {
  if (!state.googleClientId) return;
  const tryInit = () => {
    if (!window.google?.accounts?.id) {
      window.setTimeout(tryInit, 250);
      return;
    }
    if (!_gsiInitialized) {
      window.google.accounts.id.initialize({
        client_id: state.googleClientId,
        callback: async (response) => {
          const errEl = $("auth-error");
          errEl.hidden = true;
          try {
            const payload = await api("/api/auth/google", {
              method: "POST",
              body: { credential: response.credential },
              allowUnauth: true,
            });
            await onAuthenticated(payload);
          } catch (err) {
            errEl.textContent = err.message || "Sign-in failed.";
            errEl.hidden = false;
          }
        },
      });
      _gsiInitialized = true;
    }
    renderGoogleButton();
  };
  tryInit();
}

darkMql.addEventListener("change", () => {
  if (!$("auth-view").hidden) {
    renderGoogleButton();
  }
});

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
  $("dev-login-wrap").hidden = !state.devBypass;
  initGoogleSignIn();
}

function renderSuiteSwitcher() {
  const suite = state.suite;
  const listEl = $("suite-app-list");
  const footerEl = $("suite-popover-footer");
  const appsSection = $("suite-apps-section");
  listEl.replaceChildren();
  footerEl.replaceChildren();

  const apps = suite?.suite_apps || [];
  appsSection.hidden = apps.length === 0;
  for (const appItem of apps) {
    const li = document.createElement("li");
    const a = document.createElement("a");
    a.className = "suite-app-link";
    a.href = appItem.url || "#";
    if (appItem.is_current) {
      a.setAttribute("aria-current", "page");
    }
    const dot = document.createElement("span");
    dot.className = "suite-dot";
    if (appItem.accent_light) dot.style.setProperty("--dot-light", appItem.accent_light);
    if (appItem.accent_dark) dot.style.setProperty("--dot-dark", appItem.accent_dark);
    const label = document.createElement("span");
    label.textContent = appItem.name || appItem.key;
    a.append(dot, label);
    li.append(a);
    listEl.append(li);
  }

  if (suite?.wake_origin) {
    const wakeA = document.createElement("a");
    wakeA.className = "suite-app-link";
    wakeA.href = suite.wake_origin;
    setLabelWithIcon(wakeA, "Wake Hub", "arrow-up-right");
    footerEl.append(wakeA);
    if (suite.is_admin) {
      const adminA = document.createElement("a");
      adminA.className = "suite-app-link";
      adminA.href = `${suite.wake_origin.replace(/\/$/, "")}/admin`;
      setLabelWithIcon(adminA, "Manage Allowlists", "arrow-up-right");
      footerEl.append(adminA);
    }
    footerEl.hidden = false;
  } else {
    footerEl.hidden = true;
  }

  const email = state.user?.email || "";
  const acctEl = $("suite-account-user");
  acctEl.textContent = email;
  acctEl.hidden = !email;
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
    if (isActive) {
      btn.setAttribute("aria-current", "page");
      btn.scrollIntoView({ inline: "center", block: "nearest", behavior: "smooth" });
    } else {
      btn.removeAttribute("aria-current");
    }
  });
  ["work", "list", "journal", "settings"].forEach((k) => {
    $(`tab-${k}`).hidden = k !== tabKey;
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
  activeBadge.textContent = String(activeCount);
  activeBadge.hidden = activeCount === 0;
  const dueBadge = $("tab-badge-due");
  dueBadge.textContent = String(dueCount);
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

function renderWorkbench() {
  const startView = $("work-start-view");
  const activeView = $("work-active-view");
  const dec = state.currentDecision;

  if (!dec) {
    startView.hidden = false;
    activeView.hidden = true;
    renderStartResumeStrip();
    return;
  }

  startView.hidden = true;
  activeView.hidden = false;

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

  // Step rail
  const steps = stepsForMode(dec.mode);
  const curStep = Math.max(1, Math.min(steps.length, Number(dec.current_step) || 1));
  const rail = $("step-rail");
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
    numSpan.textContent = s.num < curStep ? "✓" : String(s.num);
    const lblSpan = document.createElement("span");
    lblSpan.textContent = s.title;
    btn.append(numSpan, lblSpan);
    btn.addEventListener("click", () => goToStep(s.num));
    rail.append(btn);
  }
  if (currentStepBtn) {
    window.requestAnimationFrame(() => {
      currentStepBtn.scrollIntoView({ inline: "center", block: "nearest" });
    });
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
    chip.className = "helper-chip";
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
    again.textContent = loading ? "Looking…" : refreshLabel || "↻ Look again";
    again.disabled = loading;
    again.addEventListener("click", () => loadGuide(cur, step, { refresh: true }));
    head.append(eyebrow, again);
    card.append(head);

    if (loading && !data) {
      const p = document.createElement("p");
      p.className = "guide-loading muted";
      p.setAttribute("aria-busy", "true");
      p.textContent = guideLoadingText(step, cur);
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
  chip.className = "choice-chip";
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
      { refreshLabel: opts.length > 0 ? "Spot what's missing" : "↻ Try again" },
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
      { refreshLabel: crits.length > 0 ? "Spot what's missing" : "↻ Try again" },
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
      announceSR("Priority order updated from your choices.");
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
          count.textContent = `${idx + 1} of ${qs.length}${done ? " · ✓" : ""}`;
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
            renderWorkbench();
            try {
              const resp = await api(`/api/decisions/${encodeURIComponent(cur.id)}/guided/check`, {
                method: "POST",
                body: { option_a: q.option_a, option_b: q.option_b, criterion_id: q.criterion_id, answer: side },
              });
              if (state.currentDecision?.id === cur.id) {
                const keepStep = state.currentDecision.current_step;
                setCurrentBundle({ ...resp.decision, current_step: keepStep }, resp.analysis);
              }
            } catch (err) {
              if (prev === undefined) local.delete(key);
              else local.set(key, prev);
              showToast(err.message || "Could not save that call.");
            } finally {
              state.checkInFlight.delete(key);
              if (state.currentDecision?.id === cur.id) renderWorkbench();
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
    fill.style.width = `${r.weighted_score !== null ? Math.max(4, Math.min(100, r.weighted_score)) : 0}%`;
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
    const loading = document.createElement("div");
    loading.className = "generating-card";
    const strong = document.createElement("strong");
    strong.textContent =
      scoredCount === 0
        ? "Drafting tentative starting scores for you to react to…"
        : "Drafting scores for unscored priorities…";
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent =
      scoredCount === 0
        ? "In a moment you can step through and tweak anything that feels off."
        : "Your existing ratings stay intact — missing bubbles will fill in shortly.";
    loading.append(strong, p);
    card.append(loading);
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
    wrap.className = "table-wrapper";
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
          { score: 1, label: "Weak", activeCls: "active-warm" },
          { score: 3, label: "Okay", activeCls: "active" },
          { score: 5, label: "Strong", activeCls: "active-ok" },
        ]
      : [
          { score: 1, label: "1", activeCls: "active-warm" },
          { score: 2, label: "2", activeCls: "active" },
          { score: 3, label: "3", activeCls: "active" },
          { score: 4, label: "4", activeCls: "active" },
          { score: 5, label: "5", activeCls: "active-ok" },
        ];

    const seg = document.createElement("div");
    seg.className = "seg-group";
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
      b.className = `seg-btn${isSelected ? ` ${item.activeCls}` : ""}`;
      b.setAttribute("aria-pressed", String(Boolean(isSelected)));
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
      failBtn.textContent = failed ? "Fails must-have ✕" : "Breaks must-have";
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
    seg.className = "seg-group";
    for (const [val, label, cls] of [
      ["relief", "Relief", "active-ok"],
      ["neutral", "Neutral", "active"],
      ["dread", "Dread", "active-danger"],
    ]) {
      const b = document.createElement("button");
      b.type = "button";
      const active = opt.gut_reaction === val;
      b.className = `seg-btn${active ? ` ${cls}` : ""}`;
      b.setAttribute("aria-pressed", String(active));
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
    const loading = document.createElement("div");
    loading.className = "generating-card";
    const strong = document.createElement("strong");
    strong.textContent = "Drafting starter options from your question & notes…";
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = "You'll be able to edit, delete, or add your own in a moment.";
    loading.append(strong, p);
    optCard.append(loading);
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
    const loading = document.createElement("div");
    loading.className = "generating-card";
    const strong = document.createElement("strong");
    strong.textContent = "Drafting key factors from your options…";
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = "Delete any that don't fit or add your own below.";
    loading.append(strong, p);
    critCard.append(loading);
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
    const loading = document.createElement("div");
    loading.className = "generating-card";
    const strong = document.createElement("strong");
    strong.textContent = "Drafting starter options from your question & notes…";
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = "You'll be able to keep, edit, delete, or add your own in a moment.";
    loading.append(strong, p);
    card.append(loading);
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
      b.className = `helper-chip${activeKind === kind ? " active" : ""}`;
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
      item.append(noteForm);
      window.requestAnimationFrame(() => noteIn.focus());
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
    p.textContent = "Checking what you mean by this so options get rated accurately…";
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
    const loading = document.createElement("div");
    loading.className = "generating-card";
    const strong = document.createElement("strong");
    strong.textContent = "Drafting tailored priorities from your options & notes…";
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = "You'll be able to edit, delete, or add your own in a moment.";
    loading.append(strong, p);
    card.append(loading);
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
      dbBtn.textContent = c.is_dealbreaker ? "Must-Have ✓" : "Must-Have";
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
  $("pairwise-dialog").showModal();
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
    const loading = document.createElement("div");
    loading.className = "generating-card";
    const strong = document.createElement("strong");
    strong.textContent = "Drafting your closing memo & tiny first step…";
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = "You'll be able to edit or replace anything before committing.";
    loading.append(strong, p);
    card.append(loading);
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
  rvSeg.className = "seg-group";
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
    qb.className = `seg-btn${isAct ? " active" : ""}`;
    const sp = document.createElement("span");
    sp.textContent = label;
    qb.append(sp);
    qb.addEventListener("click", () => {
      state.commitDraft.revisit_date = targetIso;
      rvDate.value = targetIso;
      rvStatus.textContent = targetIso ? `Revisit date: ${targetIso}` : "No revisit date set";
      rvSeg.querySelectorAll(".seg-btn").forEach((x) => x.classList.toggle("active", x === qb));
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
  cSeg.className = "seg-group";
  for (let n = 1; n <= 5; n += 1) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = `seg-btn${Number(state.commitDraft.confidence) === n ? " active" : ""}`;
    const sp = document.createElement("span");
    sp.textContent = String(n);
    b.append(sp);
    b.addEventListener("click", () => {
      state.commitDraft.confidence = n;
      cSeg.querySelectorAll(".seg-btn").forEach((x, i) => x.classList.toggle("active", i + 1 === n));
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
  flushPendingDelete();
  const wasCurrent = state.currentDecision?.id === dec.id;
  if (wasCurrent) {
    state.currentDecision = null;
    state.currentAnalysis = null;
  }
  state.pendingDelete = {
    decisionId: dec.id,
    commit: async (useKeepalive = false) => {
      try {
        await api(`/api/decisions/${encodeURIComponent(dec.id)}`, {
          method: "DELETE",
          keepalive: useKeepalive,
        });
        if (!useKeepalive) await refreshDecisions();
      } catch {
        if (!useKeepalive) await refreshDecisions();
      }
    },
  };
  renderDecisionsList();
  renderWorkbench();
  showToast(`Deleted "${dec.title}"`, {
    preservePending: true,
    onUndo: () => {
      state.pendingDelete = null;
      renderDecisionsList();
      if (wasCurrent) openDecision(dec.id);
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
    const act = b.dataset.outcomeRating === "glad";
    b.classList.toggle("active", act);
    b.setAttribute("aria-pressed", String(act));
  });
  document.querySelectorAll("[data-worry-happened]").forEach((b) => {
    const act = b.dataset.worryHappened === "no";
    b.classList.toggle("active", act);
    b.setAttribute("aria-pressed", String(act));
  });
  $("outcome-dialog").showModal();
}

// ── Tab 4: Settings ──────────────────────────────────────────────────────────

function renderSettingsTab() {
  const prof = state.profile || {};
  $("settings-default-mode").value = prof.default_mode || "guided";
  $("settings-timezone").value = prof.timezone || "";
  $("settings-notes").value = prof.notes || "";
}

// ── AI Adviser Split-Pane & Zero-Leak Streaming ──────────────────────────────

function isMobileViewport() {
  return window.matchMedia("(max-width: 960px)").matches;
}

function setAdvisorOpen(open, { persist = true } = {}) {
  state.advisorOpen = Boolean(open);
  const layout = $("workspace-layout");
  layout.classList.toggle("advisor-collapsed", !state.advisorOpen);
  const advBtn = $("toggle-advisor-btn");
  advBtn.setAttribute("aria-expanded", String(state.advisorOpen));
  advBtn.setAttribute("aria-label", state.advisorOpen ? "Close AI Adviser" : "Open AI Adviser");
  advBtn.title = state.advisorOpen ? "Close AI Adviser (Ctrl/⌘+. or A)" : "AI Adviser (Ctrl/⌘+. or A)";
  const scrim = $("advisor-scrim");
  scrim.hidden = !(state.advisorOpen && isMobileViewport());
  if (persist && !isMobileViewport()) {
    storeSet("advisorOpen", state.advisorOpen ? "1" : "0");
  }
  if (state.advisorOpen) {
    ensureAdvisorThreadsLoaded();
  }
}

function initAdvisorResizer() {
  const resizer = $("advisor-resizer");
  const layout = $("workspace-layout");
  const savedW = parseInt(storeGet("advisorWidthPx", ""), 10);
  if (Number.isFinite(savedW) && savedW >= 340) {
    layout.style.setProperty("--advisor-width", `${savedW}px`);
  }

  const clampWidth = (px) => {
    const W = window.innerWidth || 1280;
    const maxW = Math.max(460, Math.min(Math.floor(0.72 * W), W - 360));
    return Math.max(340, Math.min(maxW, Math.round(px)));
  };

  let dragging = false;
  resizer.addEventListener("pointerdown", (e) => {
    dragging = true;
    resizer.classList.add("dragging");
    resizer.setPointerCapture(e.pointerId);
  });
  resizer.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    const nextW = clampWidth(e.clientX);
    layout.style.setProperty("--advisor-width", `${nextW}px`);
    storeSet("advisorWidthPx", nextW);
  });
  const endDrag = (e) => {
    if (!dragging) return;
    dragging = false;
    resizer.classList.remove("dragging");
    try {
      resizer.releasePointerCapture(e.pointerId);
    } catch {
      // ignore
    }
  };
  resizer.addEventListener("pointerup", endDrag);
  resizer.addEventListener("pointercancel", endDrag);
  resizer.addEventListener("dblclick", () => {
    layout.style.removeProperty("--advisor-width");
    try {
      window.localStorage.removeItem(`${STORAGE_PREFIX}advisorWidthPx`);
    } catch {
      // ignore
    }
  });
  resizer.addEventListener("keydown", (e) => {
    const curW = $("advisor-pane").getBoundingClientRect().width || 480;
    let next = null;
    if (e.key === "ArrowLeft") next = clampWidth(curW - 24);
    else if (e.key === "ArrowRight") next = clampWidth(curW + 24);
    else if (e.key === "Home") next = clampWidth(340);
    else if (e.key === "End") next = clampWidth(640);
    if (next !== null) {
      e.preventDefault();
      layout.style.setProperty("--advisor-width", `${next}px`);
      storeSet("advisorWidthPx", next);
    }
  });
}

function sanitizeStreamingProposals(rawText, fenceTag = PROPOSAL_FENCE, { isFinal = false } = {}) {
  const text = String(rawText || "");
  const fullPrefix = `\`\`\`${fenceTag}`;
  let out = "";
  let pos = 0;
  let buildingProposal = false;
  let malformedBlocks = [];

  while (pos < text.length) {
    const fenceIdx = text.indexOf("```", pos);
    if (fenceIdx === -1) {
      // Hold back trailing 1-2 backticks while streaming
      if (!isFinal) {
        const trailing = text.match(/`{1,2}$/);
        if (trailing) {
          out += text.slice(pos, text.length - trailing[0].length);
          break;
        }
      }
      out += text.slice(pos);
      break;
    }

    out += text.slice(pos, fenceIdx);
    const tail = text.slice(fenceIdx);
    const tailLower = tail.toLowerCase();

    if (tailLower.startsWith(fullPrefix)) {
      const afterHeader = tail.indexOf("\n");
      const closeIdx = afterHeader !== -1 ? tail.indexOf("```", afterHeader + 1) : -1;
      if (closeIdx === -1) {
        if (isFinal) {
          malformedBlocks.push(tail);
        } else {
          buildingProposal = true;
        }
        break;
      }
      if (isFinal) {
        malformedBlocks.push(tail.slice(0, closeIdx + 3));
      }
      pos = fenceIdx + closeIdx + 3;
      continue;
    }

    if (!isFinal && fullPrefix.startsWith(tailLower) && tail.length < fullPrefix.length) {
      if (tail.length >= 5) buildingProposal = true;
      break;
    }

    out += "```";
    pos = fenceIdx + 3;
  }

  return { safeText: out.trim(), buildingProposal, malformedBlocks };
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
    b.className = "starter-chip";
    b.textContent = label;
    b.addEventListener("click", () => sendAdvisorMessage(prompt));
    wrap.append(b);
  }
}

function buildProposalCard(prop) {
  const card = document.createElement("div");
  card.className = "proposal-card";
  const head = document.createElement("div");
  head.className = "proposal-head";
  const title = document.createElement("span");
  title.className = "proposal-title";
  title.textContent = prop.title || prop.action_type;
  const statusBadge = document.createElement("span");
  statusBadge.className = `badge ${prop.status === "applied" ? "badge-ok" : prop.status === "dismissed" ? "" : "badge-accent"}`;
  statusBadge.textContent = prop.status[0].toUpperCase() + prop.status.slice(1);
  head.append(title, statusBadge);
  card.append(head);

  if (prop.summary) {
    const sum = document.createElement("p");
    sum.className = "muted tiny";
    sum.textContent = prop.summary;
    card.append(sum);
  }

  // Show concrete preview items so the user knows exactly what Apply will add
  const payload = prop.payload || {};
  const previewItems = [];
  if (prop.action_type === "manage_options" && Array.isArray(payload.add)) {
    for (const item of payload.add) {
      const lbl = typeof item === "string" ? item : item?.title;
      if (lbl) previewItems.push(`+ Option: ${lbl}`);
    }
  } else if (prop.action_type === "manage_criteria") {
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
      if (item.name && item.name !== cur) bits.push(`rename → ${item.name}`);
      if (item.description) bits.push(`meaning: ${item.description}`);
      if (item.weight != null) bits.push(`weight ${item.weight}/5`);
      if (item.is_dealbreaker != null) bits.push(item.is_dealbreaker ? "dealbreaker" : "not a dealbreaker");
      if (bits.length) previewItems.push(`~ ${cur}: ${bits.join("; ")}`);
    }
    for (const ref of Array.isArray(payload.remove) ? payload.remove : []) {
      previewItems.push(`− Factor: ${critName(ref)}`);
    }
  } else if (prop.action_type === "add_parked_thoughts") {
    for (const item of Array.isArray(payload.items) ? payload.items : []) {
      const txt = typeof item === "string" ? item : item?.text;
      if (txt) previewItems.push(`+ Parked: ${txt}`);
    }
  } else if (prop.action_type === "manage_parked") {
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
        previewItems.push(`~ ${parkedText(item)} → ${item.text || parkedText(item)}${item.kind ? ` (${item.kind})` : ""}`);
      }
    }
    for (const ref of Array.isArray(payload.resolve) ? payload.resolve : []) {
      previewItems.push(`✓ Resolve: ${parkedText(ref)}`);
    }
    for (const ref of Array.isArray(payload.reopen) ? payload.reopen : []) {
      previewItems.push(`↺ Reopen: ${parkedText(ref)}`);
    }
    for (const ref of Array.isArray(payload.remove) ? payload.remove : []) {
      previewItems.push(`− Remove: ${parkedText(ref)}`);
    }
  } else if (prop.action_type === "create_decision") {
    for (const o of payload.options || []) {
      if (o?.title) previewItems.push(`+ Option: ${o.title}`);
    }
    for (const c of payload.criteria || []) {
      if (c?.name) previewItems.push(`+ Factor: ${c.name}`);
    }
  }
  if (previewItems.length > 0) {
    const ul = document.createElement("ul");
    ul.className = "mini-list";
    for (const txt of previewItems.slice(0, 6)) {
      const li = document.createElement("li");
      li.textContent = txt;
      ul.append(li);
    }
    card.append(ul);
  }

  if (prop.status === "pending") {
    const acts = document.createElement("div");
    acts.className = "proposal-actions";
    const applyBtn = document.createElement("button");
    applyBtn.type = "button";
    applyBtn.className = "btn btn-primary btn-sm";
    applyBtn.textContent = "Apply";
    applyBtn.addEventListener("click", async () => {
      applyBtn.disabled = true;
      await applyProposalById(prop.id);
    });
    const dismissBtn = document.createElement("button");
    dismissBtn.type = "button";
    dismissBtn.className = "btn btn-ghost btn-sm";
    dismissBtn.textContent = "Dismiss";
    dismissBtn.addEventListener("click", async () => {
      dismissBtn.disabled = true;
      await dismissProposalById(prop.id);
    });
    acts.append(applyBtn, dismissBtn);
    card.append(acts);
  }
  return card;
}

async function applyProposalById(proposalId) {
  try {
    const resp = await api(`/api/advisor/proposals/${encodeURIComponent(proposalId)}/apply`, { method: "POST" });
    const idx = state.advisorProposals.findIndex((p) => p.id === proposalId);
    if (idx !== -1) state.advisorProposals[idx] = resp.proposal;
    if (resp.result?.decision && resp.result?.analysis) {
      setCurrentBundle(resp.result.decision, resp.result.analysis);
      setActiveTab("work");
      renderWorkbench();
      renderAdvisorQuickChips();
      syncUrlHash();
    }
    await refreshDecisions();
    renderAdvisorMessages();
    showToast(`Applied: ${resp.proposal.title}`);
  } catch (err) {
    showToast(err.message || "Could not apply proposal.");
  }
}

async function dismissProposalById(proposalId) {
  try {
    const resp = await api(`/api/advisor/proposals/${encodeURIComponent(proposalId)}/dismiss`, { method: "POST" });
    const idx = state.advisorProposals.findIndex((p) => p.id === proposalId);
    if (idx !== -1) state.advisorProposals[idx] = resp.proposal;
    renderAdvisorMessages();
  } catch (err) {
    showToast(err.message || "Could not dismiss proposal.");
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
        det.className = "chat-steps";
        const sum = document.createElement("summary");
        sum.textContent = `Checked ${msg.steps.length} context step${msg.steps.length === 1 ? "" : "s"}`;
        const ul = document.createElement("ul");
        for (const st of msg.steps) {
          const li = document.createElement("li");
          li.textContent = st.label || st.tool || "Step";
          ul.append(li);
        }
        det.append(sum, ul);
        bubble.append(det);
      }

      const { safeText, malformedBlocks } = sanitizeStreamingProposals(msg.content, PROPOSAL_FENCE, { isFinal: true });
      const md = document.createElement("div");
      md.className = "chat-md";
      renderMarkdown(md, safeText || "(Updated board proposals below)");
      bubble.append(md);

      for (const bad of malformedBlocks) {
        const det = document.createElement("details");
        det.className = "proposal-malformed";
        const s = document.createElement("summary");
        s.textContent = "Unparsed proposal draft";
        const pre = document.createElement("pre");
        pre.textContent = bad;
        det.append(s, pre);
        bubble.append(det);
      }

      const msgProps = propsByMsg.get(msg.id) || [];
      if (msgProps.length > 0) {
        const stack = document.createElement("div");
        stack.className = "proposals-stack";
        const pending = msgProps.filter((p) => p.status === "pending");
        if (pending.length >= 2) {
          const batchRow = document.createElement("div");
          batchRow.className = "proposal-actions";
          const allBtn = document.createElement("button");
          allBtn.type = "button";
          allBtn.className = "btn btn-primary btn-sm";
          allBtn.textContent = `Apply All (${pending.length})`;
          allBtn.addEventListener("click", async () => {
            for (const p of pending) await applyProposalById(p.id);
          });
          const disAllBtn = document.createElement("button");
          disAllBtn.type = "button";
          disAllBtn.className = "btn btn-ghost btn-sm";
          disAllBtn.textContent = "Dismiss All";
          disAllBtn.addEventListener("click", async () => {
            for (const p of pending) await dismissProposalById(p.id);
          });
          batchRow.append(allBtn, disAllBtn);
          stack.append(batchRow);
        }
        for (const p of msgProps) stack.append(buildProposalCard(p));
        bubble.append(stack);
      }

      const foot = document.createElement("div");
      foot.className = "chat-bubble-foot";
      const modelSpan = document.createElement("span");
      modelSpan.textContent = msg.model || "";
      const acts = document.createElement("div");
      acts.className = "chat-bubble-actions";
      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "btn btn-ghost btn-sm";
      copyBtn.textContent = "Copy";
      copyBtn.addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(safeText);
          copyBtn.textContent = "Copied ✓";
          window.setTimeout(() => {
            copyBtn.textContent = "Copy";
          }, 1400);
        } catch {
          // ignore
        }
      });
      acts.append(copyBtn);

      if (i === state.advisorMessages.length - 1) {
        const prevUser = [...state.advisorMessages].slice(0, i).reverse().find((m) => m.role === "user");
        if (prevUser) {
          const retryBtn = document.createElement("button");
          retryBtn.type = "button";
          retryBtn.className = "btn btn-ghost btn-sm";
          retryBtn.textContent = "Retry";
          retryBtn.addEventListener("click", () => sendAdvisorMessage(prevUser.content));
          acts.append(retryBtn);
        }
      }
      foot.append(modelSpan, acts);
      bubble.append(foot);
    }

    wrap.append(bubble);
  }
  wrap.scrollTop = wrap.scrollHeight;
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
  activityRow.className = "chat-live-activity";
  const actLabel = document.createElement("span");
  actLabel.textContent = "Thinking through this...";
  const actTimer = document.createElement("span");
  actTimer.className = "num";
  actTimer.textContent = "0s";
  activityRow.append(actLabel, actTimer);

  const stepsDet = document.createElement("details");
  stepsDet.className = "chat-steps";
  stepsDet.hidden = true;
  const stepsSum = document.createElement("summary");
  stepsSum.textContent = "Working...";
  const stepsUl = document.createElement("ul");
  stepsDet.append(stepsSum, stepsUl);

  const mdDiv = document.createElement("div");
  mdDiv.className = "chat-md";

  const pendingPropCard = document.createElement("div");
  pendingPropCard.className = "proposal-card proposal-pending";
  pendingPropCard.hidden = true;
  pendingPropCard.textContent = "Preparing 1-click board proposal...";

  liveBubble.append(activityRow, stepsDet, mdDiv, pendingPropCard);
  wrap.append(liveBubble);

  let autoScroll = true;
  const stopAutoScroll = () => {
    autoScroll = false;
  };
  wrap.addEventListener("wheel", stopAutoScroll, { passive: true });
  wrap.addEventListener("touchmove", stopAutoScroll, { passive: true });
  wrap.scrollTop = wrap.scrollHeight;

  const startedAt = Date.now();
  const clockInterval = window.setInterval(() => {
    actTimer.textContent = `${Math.floor((Date.now() - startedAt) / 1000)}s`;
  }, 500);

  let latestRaw = "";
  let pendingBuilding = false;
  let lastPendingKey = "";
  let throttleTimer = null;

  const flushRender = () => {
    throttleTimer = null;
    const { safeText, buildingProposal } = sanitizeStreamingProposals(latestRaw, PROPOSAL_FENCE, { isFinal: false });
    if (safeText) {
      if (stepsDet.open) stepsDet.open = false;
      renderMarkdown(mdDiv, safeText);
    }
    const isBuilding = pendingBuilding || buildingProposal;
    if (isBuilding) {
      const key = `${pendingBuilding}:${buildingProposal}`;
      if (key !== lastPendingKey) {
        pendingPropCard.hidden = false;
        lastPendingKey = key;
      }
    } else {
      pendingPropCard.hidden = true;
      lastPendingKey = "";
    }
    if (autoScroll) wrap.scrollTop = wrap.scrollHeight;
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
        const dataLine = chunk
          .split("\n")
          .find((ln) => ln.startsWith("data:"));
        if (!dataLine) continue;
        let ev;
        try {
          ev = JSON.parse(dataLine.slice(5).trim());
        } catch {
          continue;
        }
        if (ev.type === "delta") {
          latestRaw = ev.content || "";
          actLabel.textContent = "Writing response...";
          scheduleRender();
        } else if (ev.type === "proposal_building") {
          pendingBuilding = Boolean(ev.building ?? true);
          actLabel.textContent = "Drafting board update...";
          scheduleRender();
        } else if (ev.type === "step" && ev.step) {
          stepsDet.hidden = false;
          stepsSum.textContent = ev.step.label || "Reviewing decision context...";
          const li = document.createElement("li");
          li.textContent = ev.step.label || ev.step.tool || "Step";
          stepsUl.append(li);
          actLabel.textContent = ev.step.label || "Reviewing context...";
        } else if (ev.type === "done") {
          if (throttleTimer) clearTimeout(throttleTimer);
          await loadAdvisorThread(state.activeThreadId);
          const threadsData = await api("/api/advisor/threads");
          state.advisorThreads = threadsData.threads || state.advisorThreads;
          renderAdvisorThreadSelect();
        } else if (ev.type === "cancelled") {
          actLabel.textContent = "Stopped";
          pendingPropCard.hidden = true;
        } else if (ev.type === "error") {
          actLabel.textContent = "Error";
          pendingPropCard.hidden = true;
          mdDiv.textContent = ev.error || "AI Adviser encountered an error.";
        }
      }
    }
  } catch (err) {
    if (err.name !== "AbortError") {
      actLabel.textContent = "Error";
      pendingPropCard.hidden = true;
      mdDiv.textContent = err.message || "Could not reach AI Adviser.";
    }
  } finally {
    clearInterval(clockInterval);
    if (throttleTimer) clearTimeout(throttleTimer);
    wrap.removeEventListener("wheel", stopAutoScroll);
    wrap.removeEventListener("touchmove", stopAutoScroll);
    state.advisorStreaming = false;
    state.advisorAbortController = null;
    $("advisor-send-btn").disabled = false;
    $("advisor-cancel-btn").hidden = true;
  }
}

// ── Event Binding & Bootstrap ────────────────────────────────────────────────

function bindEvents() {
  setupDialogLightDismissFallback($("pairwise-dialog"));
  setupDialogLightDismissFallback($("outcome-dialog"));
  setupDialogLightDismissFallback($("confirm-dialog"));
  setupDialogLightDismissFallback($("shortcuts-dialog"));
  setupPopoverPositionFallback($("suite-switcher-btn"), $("suite-switcher-popover"));
  initToastEvents();
  initAdvisorResizer();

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

  // Sign out
  const doLogout = async () => {
    flushPendingDelete();
    try {
      if (navigator.serviceWorker?.controller) {
        navigator.serviceWorker.controller.postMessage({ type: "CLEAR_USER_CACHES" });
      }
      await api("/api/auth/logout", { method: "POST", allowUnauth: true });
    } catch {
      // ignore
    }
    showAuthGate();
  };
  $("suite-logout-btn").addEventListener("click", () => {
    hidePopoverSafe($("suite-switcher-popover"));
    doLogout();
  });

  // Keyboard shortcuts dialog
  $("suite-shortcuts-btn").addEventListener("click", () => {
    hidePopoverSafe($("suite-switcher-popover"));
    $("shortcuts-dialog").showModal();
  });
  $("shortcuts-dialog-close").addEventListener("click", () => $("shortcuts-dialog").close("cancel"));

  // Topbar actions
  $("toggle-advisor-btn").addEventListener("click", () => setAdvisorOpen(!state.advisorOpen));
  $("chat-close-btn").addEventListener("click", () => setAdvisorOpen(false));
  $("advisor-scrim").addEventListener("click", () => setAdvisorOpen(false));

  const openStartScreen = () => {
    state.currentDecision = null;
    state.currentAnalysis = null;
    setActiveTab("work");
    renderWorkbench();
    renderAdvisorQuickChips();
    syncUrlHash();
    $("start-dump")?.focus();
  };
  $("topbar-new-btn").addEventListener("click", openStartScreen);
  $("list-new-btn").addEventListener("click", openStartScreen);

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
        const act = b.dataset.startMode === state.startMode;
        b.classList.toggle("active", act);
        b.setAttribute("aria-pressed", String(act));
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
          ...(state.startMode === "guided" && dump.length <= 160 && !dump.includes("\n") ? { title: dump, brain_dump: "" } : {}),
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
        const act = b.dataset.listFilter === state.listFilter;
        b.classList.toggle("active", act);
        b.setAttribute("aria-pressed", String(act));
      });
      renderDecisionsList();
    });
  });
  $("list-search-input").addEventListener("input", (e) => {
    state.listSearch = e.target.value;
    renderDecisionsList();
  });

  // Pairwise dialog controls
  $("pairwise-close-btn").addEventListener("click", () => $("pairwise-dialog").close("cancel"));
  $("pairwise-cancel-btn").addEventListener("click", () => $("pairwise-dialog").close("cancel"));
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
      $("pairwise-dialog").close("ok");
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
  $("outcome-close-btn").addEventListener("click", () => $("outcome-dialog").close("cancel"));
  $("outcome-cancel-btn").addEventListener("click", () => $("outcome-dialog").close("cancel"));
  document.querySelectorAll("[data-outcome-rating]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-outcome-rating]").forEach((b) => {
        const act = b === btn;
        b.classList.toggle("active", act);
        b.setAttribute("aria-pressed", String(act));
      });
    });
  });
  document.querySelectorAll("[data-worry-happened]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-worry-happened]").forEach((b) => {
        const act = b === btn;
        b.classList.toggle("active", act);
        b.setAttribute("aria-pressed", String(act));
      });
    });
  });
  $("outcome-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const decId = $("outcome-decision-id").value;
    const ratingBtn = document.querySelector("[data-outcome-rating].active");
    const worryBtn = document.querySelector("[data-worry-happened].active");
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
      $("outcome-dialog").close("ok");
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
        const act = b.dataset.startMode === state.startMode;
        b.classList.toggle("active", act);
        b.setAttribute("aria-pressed", String(act));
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

  // Advisor thread controls & composer
  $("chat-reset-btn").addEventListener("click", async () => {
    if (state.advisorMessages.length === 0) {
      $("advisor-input").focus();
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
    $("advisor-input").focus();
  });
  $("chat-thread-select").addEventListener("change", (e) => loadAdvisorThread(e.target.value));
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.activeThreadId || state.advisorThreads.length <= 1) return;
    const ok = await confirmAction({
      title: "Delete Thread",
      message: "Delete this AI Adviser conversation?",
      okLabel: "Delete",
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
      await api("/api/advisor/cancel", { method: "POST" });
    } catch {
      // ignore
    }
  });
  $("advisor-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const input = $("advisor-input");
    const msg = input.value.trim();
    if (!msg) return;
    input.value = "";
    if (!CSS.supports("field-sizing", "content")) input.style.height = "";
    sendAdvisorMessage(msg);
  });

  // IME-safe Enter to send + fallback height auto-grow when field-sizing unsupported
  const advInput = $("advisor-input");
  advInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      $("advisor-form").requestSubmit();
    }
  });
  if (!CSS.supports("field-sizing", "content")) {
    advInput.addEventListener("input", () => {
      advInput.style.height = "auto";
      advInput.style.height = `${Math.min(220, advInput.scrollHeight)}px`;
    });
  }

  // Global keyboard shortcuts (guarded!)
  document.addEventListener("keydown", (e) => {
    const appShell = $("app-shell");
    if (appShell?.hidden) return;
    const tag = (e.target?.tagName || "").toLowerCase();
    const inEditable = tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable;
    const shortcutsDialog = $("shortcuts-dialog");
    if (e.key === "?" && !inEditable && !e.metaKey && !e.ctrlKey && !e.altKey && shortcutsDialog?.open) {
      e.preventDefault();
      shortcutsDialog.close("cancel");
      return;
    }
    if (document.querySelector("dialog:modal")) return;

    if ((e.metaKey || e.ctrlKey) && e.key === ".") {
      e.preventDefault();
      setAdvisorOpen(!state.advisorOpen);
      return;
    }
    if (e.key === "Escape" && state.advisorOpen && isMobileViewport()) {
      setAdvisorOpen(false);
      return;
    }

    if (inEditable) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;

    if (e.key === "a") {
      e.preventDefault();
      setAdvisorOpen(!state.advisorOpen);
    } else if (e.key === "1") {
      setActiveTab("work");
    } else if (e.key === "2") {
      setActiveTab("list");
    } else if (e.key === "3") {
      setActiveTab("journal");
    } else if (e.key === "4") {
      setActiveTab("settings");
    } else if (e.key === "n") {
      e.preventDefault();
      openStartScreen();
    } else if (e.key === "?") {
      e.preventDefault();
      hidePopoverSafe($("suite-switcher-popover"));
      shortcutsDialog?.showModal();
    }
  });

  window.addEventListener("hashchange", () => applyUrlHash({ resetDefaults: true }));
}

async function onAuthenticated(mePayload) {
  state.user = mePayload.user;
  state.profile = mePayload.profile || {};
  state.suite = mePayload.suite || null;
  state.today = mePayload.today || new Date().toISOString().slice(0, 10);
  state.startMode = state.profile.default_mode || "guided";

  document.querySelectorAll("[data-start-mode]").forEach((b) => {
    const act = b.dataset.startMode === state.startMode;
    b.classList.toggle("active", act);
    b.setAttribute("aria-pressed", String(act));
  });

  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  renderSuiteSwitcher();

  const [tplData] = await Promise.all([api("/api/templates"), refreshDecisions()]);
  state.templates = tplData.templates || [];
  renderTemplatesGrid();
  renderAdvisorQuickChips();

  // Restore saved advisor pane open state on desktop (closed by default on mobile)
  const wantOpen = !isMobileViewport() && storeGet("advisorOpen", "0") === "1";
  setAdvisorOpen(wantOpen, { persist: false });

  await applyUrlHash({ resetDefaults: false });
  renderWorkbench();
}

async function bootstrap() {
  bindEvents();
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  try {
    const me = await api("/api/auth/me", { allowUnauth: true });
    state.googleClientId = me.google_client_id || "";
    state.devBypass = Boolean(me.dev_bypass);
    if (me.authenticated) {
      await onAuthenticated(me);
    } else {
      showAuthGate();
    }
  } catch {
    showAuthGate();
  }
}

bootstrap();
