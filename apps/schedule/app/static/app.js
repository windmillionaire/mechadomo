import { renderMarkdown } from "/static/markdown.js?v=4";
import {
  clearOfflineOps,
  enqueueOfflineOp,
  listOfflineOps,
  removeOfflineOp,
} from "/static/offline_queue.js?v=4";

const $ = (id) => document.getElementById(id);

const UI_ICON_PATHS = {
  "arrow-left": "M13 8H3M7 4L3 8l4 4",
  "arrow-right": "M3 8h10M9 4l4 4-4 4",
  "arrow-up": "M8 13V3M4 7l4-4 4 4",
  "arrow-down": "M8 3v10M4 9l4 4 4-4",
  "arrow-up-right": "M5 11L11 5M6 5h5v5",
  "chevron-left": "M10 3.5L5.5 8 10 12.5",
  "chevron-right": "M6 3.5L10.5 8 6 12.5",
  close: "M4 4l8 8M12 4l-8 8",
};

function makeUiIcon(kind, extraClass = "") {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  const cls = extraClass ? `ui-icon ${extraClass}` : "ui-icon";
  const isSm = extraClass.split(/\s+/).includes("ui-icon-sm");
  const size = isSm ? "12" : "14";
  svg.setAttribute("class", cls);
  svg.setAttribute("width", size);
  svg.setAttribute("height", size);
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

const SLOT_ORDER = ["morning", "afternoon", "evening", "anytime"];
const SLOT_LABELS = {
  morning: "Morning",
  afternoon: "Afternoon",
  evening: "Evening",
  anytime: "Anytime",
};
const TIER_LABELS = { must: "Must", should: "Should", want: "Want" };
const PROPOSAL_FENCE = "schedule-proposal";
const STORAGE_PREFIX = "schedule.";

const state = {
  user: null,
  suite: null,
  googleClientId: "",
  devBypass: false,
  today: "",
  boardStart: "",
  boardSpan: 3,
  mobileSelectedDate: "",
  backlogOpen: true,
  activeTab: "today",
  profile: null,
  activePreset: null,
  presets: [],
  carryover: [],
  todayDay: null,
  days: [],
  backlog: [],
  quickAddMins: 30,
  quickAddTier: "should",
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
  // Task modal autofill
  taskDialogMode: "autofill",
  taskAutofillFile: null,
  taskAutofillFileUrl: "",
  taskAutofillBusy: false,
  // Advisor
  advisorOpen: false,
  advisorThreads: [],
  activeThreadId: "",
  advisorRunning: false,
  advisorAbortController: null,
  // Modals & Undo
  movingTaskId: "",
  pendingDeletes: new Map(),
  toastTimer: null,
  toastPaused: false,
  toastRemainingMs: 0,
  toastStartedAt: 0,
  toastUndoHandler: null,
  dragTaskId: "",
  dragSourceDate: "",
};

let _advisorThreadsInFlight = null;
let _gsiInitialized = false;
let _darkModeMql = null;

// ── Utility Helpers ──────────────────────────────────────────────────────────

function disableAutofill(el) {
  if (!el) return el;
  el.setAttribute("autocomplete", "off");
  el.setAttribute("data-1p-ignore", "true");
  el.setAttribute("data-lpignore", "true");
  el.setAttribute("data-bwignore", "true");
  el.setAttribute("data-form-type", "other");
  return el;
}

function browserTimezone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "";
  } catch {
    return "";
  }
}

function formatMins(mins) {
  const m = Math.max(0, Math.round(Number(mins) || 0));
  if (m === 0) return "0m";
  const h = Math.floor(m / 60);
  const rem = m % 60;
  if (h && rem) return `${h}h ${rem}m`;
  if (h) return `${h}h`;
  return `${rem}m`;
}

function addDaysIso(iso, delta) {
  const [y, m, d] = String(iso).split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + delta));
  return dt.toISOString().slice(0, 10);
}

function formatDayLabel(iso, todayIso) {
  if (!iso) return "Backlog";
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  const wd = dt.toLocaleDateString(undefined, { weekday: "short", timeZone: "UTC" });
  const md = dt.toLocaleDateString(undefined, { month: "short", day: "numeric", timeZone: "UTC" });
  if (iso === todayIso) return `Today · ${wd}, ${md}`;
  if (todayIso && iso === addDaysIso(todayIso, 1)) return `Tomorrow · ${wd}, ${md}`;
  return `${wd}, ${md}`;
}

function formatShortDay(iso, todayIso) {
  if (!iso) return "Backlog";
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  const wd = dt.toLocaleDateString(undefined, { weekday: "short", timeZone: "UTC" });
  const dayNum = dt.getUTCDate();
  if (iso === todayIso) return `Today`;
  if (todayIso && iso === addDaysIso(todayIso, 1)) return `Tmrw`;
  return `${wd} ${dayNum}`;
}

function announceSr(text) {
  const clean = String(text || "").trim();
  if (!clean) return;
  if (typeof document.ariaNotify === "function") {
    try {
      document.ariaNotify(clean);
      return;
    } catch {
      // Fall through to live region
    }
  }
  const el = $("sr-live");
  if (!el) return;
  el.textContent = "";
  window.setTimeout(() => {
    el.textContent = clean;
  }, 40);
}

function allLoadedTasks() {
  const map = new Map();
  for (const t of state.carryover) map.set(t.id, t);
  if (state.todayDay) {
    for (const t of state.todayDay.tasks || []) map.set(t.id, t);
  }
  for (const d of state.days) {
    for (const t of d.tasks || []) map.set(t.id, t);
  }
  for (const t of state.backlog) map.set(t.id, t);
  return map;
}

function isNetworkOrSleepError(resp, err) {
  if (err) return true;
  if (!resp) return true;
  if (resp.type === "opaqueredirect") return true;
  if (resp.status === 530 || resp.status === 503 || resp.status >= 500 || resp.status === 0) return true;
  return false;
}

async function apiFetch(path, options = {}) {
  const headers = new Headers(options.headers || {});
  const tz = browserTimezone();
  if (tz) headers.set("X-Timezone", tz);
  if (options.body && typeof options.body === "object" && !(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
    options = { ...options, body: JSON.stringify(options.body) };
  }
  const resp = await fetch(path, {
    credentials: "same-origin",
    redirect: "manual",
    ...options,
    headers,
  });
  if (resp.type === "opaqueredirect" || resp.status === 530) {
    const e = new Error("Server is waking up or offline.");
    e.offline = true;
    throw e;
  }
  const isOfflineCached = resp.headers.get("X-Schedule-Offline-Cache") === "1";
  let data = null;
  const ct = resp.headers.get("Content-Type") || "";
  if (ct.includes("application/json")) {
    data = await resp.json().catch(() => null);
  }
  if (!resp.ok) {
    const msg = (data && (data.detail || data.error)) || `Request failed (${resp.status})`;
    const e = new Error(msg);
    e.status = resp.status;
    e.offline = resp.status === 503 || Boolean(data && data.offline);
    throw e;
  }
  if (isOfflineCached) {
    setOfflineStatus(true);
  } else if (state.offlineMode && state.pendingOfflineCount === 0) {
    setOfflineStatus(false);
  }
  return data;
}

// ── Offline Queue & Sync ─────────────────────────────────────────────────────

function setOfflineStatus(isOffline) {
  state.offlineMode = Boolean(isOffline);
  updateOfflineBanner();
}

function updateOfflineBanner() {
  const banner = $("offline-banner");
  const text = $("offline-banner-text");
  if (!banner || !text) return;
  if (!state.offlineMode && state.pendingOfflineCount === 0) {
    banner.hidden = true;
    return;
  }
  banner.hidden = false;
  if (state.pendingOfflineCount > 0) {
    text.textContent = `${state.pendingOfflineCount} offline change${state.pendingOfflineCount === 1 ? "" : "s"} queued — will sync automatically.`;
  } else {
    text.textContent = "Showing cached schedule while offline or waking host.";
  }
}

async function refreshOfflineQueueCount() {
  const ops = await listOfflineOps();
  state.pendingOfflineCount = ops.length;
  updateOfflineBanner();
}

async function flushOfflineQueue() {
  const ops = await listOfflineOps();
  if (!ops.length) {
    state.pendingOfflineCount = 0;
    updateOfflineBanner();
    return false;
  }
  let flushedAny = false;
  for (const op of ops) {
    try {
      await apiFetch(op.url, { method: op.method, body: op.body });
      await removeOfflineOp(op.op_id);
      flushedAny = true;
    } catch (err) {
      if (err && err.offline) {
        setOfflineStatus(true);
        break;
      }
      // Drop permanently invalid queued item (e.g. 404 deleted)
      if (err && err.status && err.status >= 400 && err.status < 500) {
        await removeOfflineOp(op.op_id);
      } else {
        break;
      }
    }
  }
  await refreshOfflineQueueCount();
  if (flushedAny) {
    setOfflineStatus(false);
    await loadBoard({ silent: true });
    showToast("Synced offline changes.");
  }
  return flushedAny;
}

// ── Persistent Toast (popover="manual") & 5-Second Undo ──────────────────────

function openPopoverSafe(el) {
  if (!el) return;
  if (typeof el.showPopover === "function") {
    try {
      if (!el.matches(":popover-open")) el.showPopover();
    } catch {
      el.classList.add(":popover-open");
    }
  } else {
    el.classList.add(":popover-open");
  }
}

function closePopoverSafe(el) {
  if (!el) return;
  if (typeof el.hidePopover === "function") {
    try {
      if (el.matches(":popover-open")) el.hidePopover();
    } catch {
      el.classList.remove(":popover-open");
    }
  } else {
    el.classList.remove(":popover-open");
  }
}

function clearToastTimer() {
  if (state.toastTimer) {
    window.clearTimeout(state.toastTimer);
    state.toastTimer = null;
  }
}

function dismissToast() {
  clearToastTimer();
  state.toastUndoHandler = null;
  const toast = $("undo-toast");
  closePopoverSafe(toast);
}

function scheduleToastHide(ms) {
  clearToastTimer();
  state.toastRemainingMs = ms;
  state.toastStartedAt = Date.now();
  state.toastTimer = window.setTimeout(() => {
    if (document.querySelector("dialog:modal") || state.toastPaused) {
      scheduleToastHide(1200);
      return;
    }
    dismissToast();
  }, ms);
}

function showToast(message, { undoLabel = "", onUndo = null, durationMs = 5000 } = {}) {
  const toast = $("undo-toast");
  const msgEl = $("toast-message");
  const undoBtn = $("toast-undo-btn");
  if (!toast || !msgEl || !undoBtn) return;

  msgEl.textContent = message;
  state.toastUndoHandler = typeof onUndo === "function" ? onUndo : null;
  if (state.toastUndoHandler) {
    undoBtn.textContent = undoLabel || "Undo";
    undoBtn.hidden = false;
  } else {
    undoBtn.hidden = true;
  }

  announceSr(state.toastUndoHandler ? `${message} Actions available.` : message);
  if (document.querySelector("dialog:modal")) {
    return;
  }
  openPopoverSafe(toast);
  scheduleToastHide(durationMs);
}

function flushPendingDeletes({ useKeepalive = false } = {}) {
  const entries = Array.from(state.pendingDeletes.entries());
  state.pendingDeletes.clear();
  for (const [, entry] of entries) {
    window.clearTimeout(entry.timer);
    fetch(entry.url, {
      method: "DELETE",
      credentials: "same-origin",
      keepalive: useKeepalive,
    }).catch(() => {});
  }
}

function scheduleTaskDelete(task) {
  const existing = state.pendingDeletes.get(task.id);
  if (existing) window.clearTimeout(existing.timer);

  // Optimistically remove from current UI arrays
  state.carryover = state.carryover.filter((t) => t.id !== task.id);
  state.backlog = state.backlog.filter((t) => t.id !== task.id);
  if (state.todayDay) {
    state.todayDay.tasks = (state.todayDay.tasks || []).filter((t) => t.id !== task.id);
  }
  for (const d of state.days) {
    d.tasks = (d.tasks || []).filter((t) => t.id !== task.id);
  }
  renderAllViews();

  const commitDelete = () => {
    const entry = state.pendingDeletes.get(task.id);
    if (!entry) return;
    state.pendingDeletes.delete(task.id);
    fetch(`/api/tasks/${encodeURIComponent(task.id)}`, {
      method: "DELETE",
      credentials: "same-origin",
      keepalive: true,
    })
      .then(() => loadBoard({ silent: true }))
      .catch(() => {});
  };

  const timer = window.setTimeout(commitDelete, 5200);
  state.pendingDeletes.set(task.id, {
    url: `/api/tasks/${encodeURIComponent(task.id)}`,
    timer,
    task,
  });

  showToast(`Deleted "${task.title}"`, {
    undoLabel: "Undo",
    durationMs: 5000,
    onUndo: () => {
      const entry = state.pendingDeletes.get(task.id);
      if (entry) {
        window.clearTimeout(entry.timer);
        state.pendingDeletes.delete(task.id);
      }
      dismissToast();
      loadBoard({ silent: true });
      announceSr(`Restored ${task.title}`);
    },
  });
}

// ── Native <dialog> Confirm & Safari Backdrop Fallback ───────────────────────

function setupDialogBackdrops() {
  if (!("closedBy" in HTMLDialogElement.prototype)) {
    const outside = (e, dialog) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
      let pressedOutside = false;
      dialog.addEventListener("pointerdown", (e) => {
        pressedOutside = outside(e, dialog);
      });
      dialog.addEventListener("pointerup", (e) => {
        if (pressedOutside && outside(e, dialog)) dialog.close();
      });
    }
  }
  for (const dialog of document.querySelectorAll("dialog")) {
    dialog.addEventListener("close", () => {
      dialog.returnValue = "";
    });
  }
}

function askConfirm({ title = "Confirm", message = "", okLabel = "Confirm", danger = true } = {}) {
  return new Promise((resolve) => {
    const dialog = $("confirm-dialog");
    const titleEl = $("confirm-title");
    const msgEl = $("confirm-message");
    const okBtn = $("confirm-ok-btn");
    if (!dialog || !titleEl || !msgEl || !okBtn) {
      resolve(false);
      return;
    }
    titleEl.textContent = title;
    msgEl.textContent = message;
    okBtn.textContent = okLabel;
    okBtn.className = danger ? "btn btn-danger" : "btn btn-primary";
    dialog.returnValue = "";
    const onClose = () => {
      const accepted = dialog.returnValue === "confirm";
      dialog.returnValue = "";
      resolve(accepted);
    };
    dialog.addEventListener("close", onClose, { once: true });
    dialog.showModal();
  });
}

// ── Auth & Dark-Mode Google Sign-In ──────────────────────────────────────────

function renderGoogleButton() {
  const slot = $("google-signin-slot");
  if (!slot || !state.googleClientId || !window.google?.accounts?.id) return;
  slot.replaceChildren();
  const isDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  window.google.accounts.id.renderButton(slot, {
    theme: isDark ? "filled_black" : "outline",
    size: "large",
    shape: "rectangular",
    width: 280,
  });
}

function initGoogleSignIn() {
  if (!state.googleClientId) return;
  if (!_darkModeMql) {
    _darkModeMql = window.matchMedia("(prefers-color-scheme: dark)");
    _darkModeMql.addEventListener("change", () => {
      if (!$("auth-view")?.hidden) renderGoogleButton();
    });
  }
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
          if (errEl) errEl.hidden = true;
          try {
            await apiFetch("/api/auth/google", {
              method: "POST",
              body: { credential: response.credential },
            });
            await bootstrapSession();
          } catch (err) {
            if (errEl) {
              errEl.textContent = err.message || "Sign in failed.";
              errEl.hidden = false;
            }
          }
        },
      });
      _gsiInitialized = true;
    }
    renderGoogleButton();
  };
  tryInit();
}

function showAuthGate(errorMsg = "") {
  state.user = null;
  state.suite = null;
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  $("dev-login-wrap").hidden = !state.devBypass;
  const errEl = $("auth-error");
  if (errorMsg) {
    errEl.textContent = errorMsg;
    errEl.hidden = false;
  } else {
    errEl.hidden = true;
  }
  initGoogleSignIn();
}

async function handleSignOut() {
  flushPendingDeletes({ useKeepalive: true });
  await clearOfflineOps();
  if (navigator.serviceWorker?.controller) {
    navigator.serviceWorker.controller.postMessage({ type: "CLEAR_USER_CACHES" });
  }
  try {
    await apiFetch("/api/auth/logout", { method: "POST" });
  } catch {
    // Ignore network failures on sign-out
  }
  showAuthGate();
}

// ── Suite Switcher Popover ───────────────────────────────────────────────────

function positionSuitePopoverFallback(btn, popover) {
  if (!btn || !popover || CSS.supports("position-area: block-end")) return;
  const rect = btn.getBoundingClientRect();
  popover.style.setProperty("--suite-pop-top", `${Math.round(rect.bottom + 6)}px`);
  popover.style.setProperty("--suite-pop-right", `${Math.max(8, Math.round(window.innerWidth - rect.right))}px`);
}

function renderSuiteSwitcher() {
  const list = $("suite-app-list");
  const footer = $("suite-popover-footer");
  const mobileUser = $("suite-account-user");
  if (!list || !footer) return;

  list.replaceChildren();
  const suite = state.suite || {};
  const apps = Array.isArray(suite.suite_apps) ? suite.suite_apps : [];
  for (const app of apps) {
    const li = document.createElement("li");
    const a = document.createElement("a");
    a.className = "suite-app-link";
    a.href = app.url || "/";
    if (app.is_current || app.key === "schedule") {
      a.setAttribute("aria-current", "page");
    }
    const main = document.createElement("span");
    main.className = "suite-app-main";
    const dot = document.createElement("span");
    dot.className = "suite-dot";
    if (app.accent_light) dot.style.setProperty("--dot-light", app.accent_light);
    if (app.accent_dark) dot.style.setProperty("--dot-dark", app.accent_dark);
    const label = document.createElement("span");
    label.textContent = app.name || app.key;
    main.append(dot, label);
    a.append(main);
    li.append(a);
    list.append(li);
  }
  $("suite-apps-section").hidden = apps.length === 0;

  footer.replaceChildren();
  if (suite.wake_origin) {
    const wakeLink = document.createElement("a");
    wakeLink.className = "suite-app-link";
    wakeLink.href = suite.wake_origin;
    wakeLink.target = "_blank";
    wakeLink.rel = "noopener noreferrer";
    const wakeLabel = document.createElement("span");
    wakeLabel.textContent = "Wake Hub";
    wakeLink.append(wakeLabel, makeUiIcon("arrow-up-right"));
    footer.append(wakeLink);
    if (suite.is_admin) {
      const adminLink = document.createElement("a");
      adminLink.className = "suite-app-link";
      adminLink.href = `${suite.wake_origin.replace(/\/$/, "")}/admin`;
      adminLink.target = "_blank";
      adminLink.rel = "noopener noreferrer";
      const adminLabel = document.createElement("span");
      adminLabel.textContent = "Manage Allowlists";
      adminLink.append(adminLabel, makeUiIcon("arrow-up-right"));
      footer.append(adminLink);
    }
    footer.hidden = false;
  } else {
    footer.hidden = true;
  }

  if (mobileUser && state.user) {
    const label = state.user.email || state.user.name || "";
    mobileUser.textContent = label;
    mobileUser.hidden = !label;
  }
}

function wirePopoverFallbacks() {
  const btn = $("suite-switcher-btn");
  const pop = $("suite-switcher-popover");
  if (!btn || !pop) return;
  const hasNativePopover = Object.hasOwn(HTMLElement.prototype, "popover");
  pop.addEventListener("toggle", (e) => {
    if (e.newState === "open") positionSuitePopoverFallback(btn, pop);
  });
  if (!hasNativePopover) {
    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const isOpen = pop.classList.toggle(":popover-open");
      if (isOpen) positionSuitePopoverFallback(btn, pop);
    });
    document.addEventListener("click", (e) => {
      if (pop.classList.contains(":popover-open") && !pop.contains(e.target) && !btn.contains(e.target)) {
        pop.classList.remove(":popover-open");
      }
    });
  }
  window.addEventListener("resize", () => {
    if (pop.matches(":popover-open") || pop.classList.contains(":popover-open")) {
      positionSuitePopoverFallback(btn, pop);
    }
  });
}

// ── Tab & URL Hash Routing ───────────────────────────────────────────────────

function syncHash() {
  const params = new URLSearchParams();
  if (state.activeTab && state.activeTab !== "today") params.set("tab", state.activeTab);
  if (state.boardSpan !== 3) params.set("span", String(state.boardSpan));
  const next = params.toString() ? `#${params.toString()}` : "";
  if (window.location.hash !== next) {
    window.history.replaceState(null, "", next || window.location.pathname);
  }
}

function readHash({ resetDefaults = false } = {}) {
  const raw = window.location.hash.replace(/^#/, "");
  const params = new URLSearchParams(raw);
  const tab = params.get("tab");
  if (tab && ["today", "days", "plan", "routine"].includes(tab)) {
    state.activeTab = tab;
  } else if (resetDefaults) {
    state.activeTab = "today";
  }
  const span = Number(params.get("span"));
  if ([3, 5, 7].includes(span)) {
    state.boardSpan = span;
  } else if (resetDefaults) {
    state.boardSpan = 3;
  }
}

function switchTab(tabName, { updateHash = true } = {}) {
  if (!["today", "days", "plan", "routine"].includes(tabName)) tabName = "today";
  state.activeTab = tabName;
  for (const btn of document.querySelectorAll(".tab-btn")) {
    const isActive = btn.dataset.tab === tabName;
    btn.classList.toggle("active", isActive);
    if (isActive) {
      btn.setAttribute("aria-current", "page");
      btn.scrollIntoView({ inline: "center", block: "nearest" });
    } else {
      btn.removeAttribute("aria-current");
    }
  }
  for (const panelId of ["tab-today", "tab-days", "tab-plan", "tab-routine"]) {
    const panel = $(panelId);
    if (panel) panel.hidden = panelId !== `tab-${tabName}`;
  }
  if (tabName === "plan" && !state.plan.sessionId) {
    initOrResumePlan();
  }
  if (updateHash) syncHash();
}

// ── Data Loading ─────────────────────────────────────────────────────────────

async function loadBoard({ silent = false } = {}) {
  const start = state.boardStart || state.today || "";
  const fetchDays = Math.max(7, state.boardSpan);
  const qs = new URLSearchParams({ days: String(fetchDays) });
  if (start) qs.set("start", start);
  try {
    const data = await apiFetch(`/api/board?${qs.toString()}`);
    state.today = data.today;
    state.boardStart = data.start_date;
    state.profile = data.profile;
    state.activePreset = data.active_preset;
    state.presets = data.presets || [];
    state.carryover = data.carryover || [];
    state.todayDay = data.today_day || null;
    state.days = data.days || [];
    state.backlog = data.backlog || [];
    if (!state.mobileSelectedDate || !state.days.some((d) => d.date === state.mobileSelectedDate)) {
      state.mobileSelectedDate = state.days[0]?.date || state.today;
    }
    renderAllViews();
  } catch (err) {
    if (err.status === 401) {
      showAuthGate();
      return;
    }
    if (!silent) {
      showToast(err.message || "Could not load schedule.");
    }
  }
}

function renderAllViews() {
  updateTabBadges();
  renderTodayView();
  renderDaysView();
  renderRoutineView();
  populateTagSelect();
}

function updateTabBadges() {
  const todayObj = state.todayDay || state.days.find((d) => d.date === state.today);
  const openToday = todayObj ? todayObj.summary.open_count : 0;
  const badgeToday = $("tab-badge-today");
  if (badgeToday) {
    badgeToday.textContent = String(openToday);
    badgeToday.hidden = openToday === 0;
  }
  const blCount = state.backlog.length;
  const badgeBl = $("tab-badge-backlog");
  if (badgeBl) {
    badgeBl.textContent = String(blCount);
    badgeBl.hidden = blCount === 0;
  }
  const boardBl = $("board-backlog-count");
  if (boardBl) boardBl.textContent = String(blCount);
  const colBl = $("backlog-col-count");
  if (colBl) colBl.textContent = String(blCount);
}

// ── Shared Capacity Bar Rendering ────────────────────────────────────────────

function applyCapacityBar(prefix, summary) {
  const bar = $(`${prefix}-bar`);
  const fMust = $(`${prefix}-fill-must`);
  const fShould = $(`${prefix}-fill-should`);
  const fWant = $(`${prefix}-fill-want`);
  if (!bar || !fMust || !fShould || !fWant) return;

  const usable = Math.max(1, summary.usable_mins || 0);
  const denom = Math.max(usable, summary.planned_mins || 0);
  const mPct = Math.min(100, Math.round(((summary.must_mins || 0) / denom) * 100));
  const sPct = Math.min(100 - mPct, Math.round(((summary.should_mins || 0) / denom) * 100));
  const wPct = Math.min(100 - mPct - sPct, Math.round(((summary.want_mins || 0) / denom) * 100));

  fMust.style.width = `${mPct}%`;
  fShould.style.width = `${sPct}%`;
  fWant.style.width = `${wPct}%`;
  bar.classList.toggle("over", summary.status === "over");
  bar.setAttribute("aria-valuenow", String(Math.min(100, summary.load_pct || 0)));
}

function statusBadgeMeta(status, overByMins) {
  if (status === "off") return { text: "Day Off", cls: "badge" };
  if (status === "empty") return { text: "Open", cls: "badge" };
  if (status === "over") return { text: `Over by ${formatMins(overByMins)}`, cls: "badge badge-warm" };
  if (status === "full") return { text: "Full", cls: "badge badge-must" };
  return { text: "Balanced", cls: "badge badge-ok" };
}

// ── Tab 1: Today View ────────────────────────────────────────────────────────

function renderCarryoverStrip() {
  const strip = $("carryover-strip");
  const list = $("carryover-list");
  const countNote = $("carryover-count-note");
  if (!strip || !list) return;

  if (!state.carryover.length) {
    strip.hidden = true;
    return;
  }
  strip.hidden = false;
  if (countNote) {
    const mins = state.carryover.reduce((acc, t) => acc + (t.est_minutes || 0), 0);
    countNote.textContent = ` · ${state.carryover.length} item${state.carryover.length === 1 ? "" : "s"} (${formatMins(mins)})`;
  }
  list.replaceChildren();
  for (const task of state.carryover) {
    const row = document.createElement("div");
    row.className = "carryover-item";

    const info = document.createElement("div");
    info.className = "carryover-item-info";
    const title = document.createElement("div");
    title.className = "carryover-item-title";
    title.textContent = task.title;
    const meta = document.createElement("div");
    meta.className = "muted tiny";
    meta.textContent = `${formatMins(task.est_minutes)} · from ${formatShortDay(task.scheduled_date, state.today)}`;
    info.append(title, meta);

    const actions = document.createElement("div");
    actions.className = "carryover-item-actions";
    const mkBtn = (label, action) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "task-mini-btn";
      b.textContent = label;
      b.addEventListener("click", () => performRollover([task.id], action));
      return b;
    };
    actions.append(
      mkBtn("Today", "today"),
      mkBtn("Tomorrow", "tomorrow"),
      mkBtn("Backlog", "backlog"),
      mkBtn("Drop", "drop"),
    );
    row.append(info, actions);
    list.append(row);
  }
}

function renderTodayView() {
  renderCarryoverStrip();
  const todayObj = state.todayDay || state.days.find((d) => d.date === state.today) || state.days[0];
  if (!todayObj) return;

  const cap = todayObj.capacity;
  const summ = todayObj.summary;
  $("today-heading").textContent = formatDayLabel(todayObj.date, state.today);
  const presetBadge = $("today-preset-badge");
  if (presetBadge) {
    presetBadge.textContent = state.activePreset ? state.activePreset.name : "Routine";
  }

  const anchorsRow = $("today-anchors-row");
  if (anchorsRow) {
    const parts = [];
    if (cap.anchors?.length) parts.push(`Fixed: ${cap.anchors.join(" · ")}`);
    if (cap.note) parts.push(cap.note);
    if (cap.energy && cap.energy !== "normal") parts.push(`${cap.energy === "light" ? "Light pace" : "High focus"}`);
    anchorsRow.textContent = parts.join(" · ");
    anchorsRow.hidden = parts.length === 0;
  }

  const labelEl = $("today-capacity-label");
  if (labelEl) {
    labelEl.textContent = cap.is_off
      ? `${formatMins(summ.total_mins)} planned · Day off`
      : `${formatMins(summ.total_mins)} / ${formatMins(cap.usable_mins)} usable`;
  }
  const statusEl = $("today-capacity-status");
  if (statusEl) {
    const meta = statusBadgeMeta(summ.status, summ.over_by_mins);
    statusEl.textContent = meta.text;
    statusEl.className = meta.cls;
  }
  $("today-rebalance-btn").hidden = summ.status !== "over";
  applyCapacityBar("today-capacity", summ);

  const bd = $("today-capacity-breakdown");
  if (bd) {
    const parts = [];
    if (summ.must_mins) parts.push(`Must ${formatMins(summ.must_mins)}`);
    if (summ.should_mins) parts.push(`Should ${formatMins(summ.should_mins)}`);
    if (summ.want_mins) parts.push(`Want ${formatMins(summ.want_mins)}`);
    if (!cap.is_off && summ.remaining_mins > 0) parts.push(`${formatMins(summ.remaining_mins)} room left`);
    if (cap.buffer_pct > 0 && !cap.is_off) parts.push(`${cap.buffer_pct}% buffer built in`);
    bd.textContent = parts.join(" · ");
  }

  const allTasks = todayObj.tasks || [];
  const openTasks = allTasks.filter((t) => t.status === "todo");
  const doneTasks = allTasks.filter((t) => t.status === "done");

  const groupsWrap = $("today-task-groups");
  groupsWrap.replaceChildren();
  $("today-empty").hidden = openTasks.length > 0 || doneTasks.length > 0;

  if (openTasks.length > 0) {
    const grouped = new Map();
    for (const s of SLOT_ORDER) grouped.set(s, []);
    for (const t of openTasks) {
      const slot = SLOT_ORDER.includes(t.time_slot) ? t.time_slot : "anytime";
      grouped.get(slot).push(t);
    }
    const nonEmptySlots = SLOT_ORDER.filter((s) => grouped.get(s).length > 0);
    const showHeaders = nonEmptySlots.length > 1 || (nonEmptySlots.length === 1 && nonEmptySlots[0] !== "anytime");

    for (const slot of nonEmptySlots) {
      const groupTasks = grouped.get(slot);
      const sec = document.createElement("section");
      sec.className = "slot-group";
      if (showHeaders) {
        const head = document.createElement("div");
        head.className = "slot-group-head";
        const lbl = document.createElement("span");
        lbl.className = "eyebrow";
        lbl.textContent = SLOT_LABELS[slot];
        const mins = document.createElement("span");
        mins.className = "muted tiny num";
        mins.textContent = formatMins(groupTasks.reduce((a, t) => a + t.est_minutes, 0));
        head.append(lbl, mins);
        sec.append(head);
      }
      const list = document.createElement("div");
      list.className = "task-list";
      groupTasks.forEach((task, idx) => {
        list.append(buildTodayTaskCard(task, idx, groupTasks, todayObj.date));
      });
      sec.append(list);
      groupsWrap.append(sec);
    }
  }

  const doneDetails = $("today-done-details");
  const doneSummary = $("today-done-summary");
  const doneList = $("today-done-list");
  if (doneTasks.length > 0) {
    doneDetails.hidden = false;
    doneSummary.textContent = `Completed today (${doneTasks.length} · ${formatMins(summ.done_mins)})`;
    doneList.replaceChildren();
    for (const task of doneTasks) {
      doneList.append(buildTodayTaskCard(task, 0, doneTasks, todayObj.date));
    }
  } else {
    doneDetails.hidden = true;
  }
}

function buildTodayTaskCard(task, idx, siblings, dateIso) {
  const card = document.createElement("article");
  card.className = `task-card tier-${task.tier || "should"}${task.status === "done" ? " is-done" : ""}`;

  const checkLabel = document.createElement("label");
  checkLabel.className = "task-check-wrap";
  const cb = document.createElement("input");
  cb.type = "checkbox";
  cb.checked = task.status === "done";
  cb.setAttribute("aria-label", `Mark "${task.title}" ${task.status === "done" ? "not done" : "done"}`);
  cb.addEventListener("change", () => toggleTaskDone(task));
  checkLabel.append(cb);

  const main = document.createElement("div");
  main.className = "task-main";

  const titleBtn = document.createElement("button");
  titleBtn.type = "button";
  titleBtn.className = "task-title-btn task-title";
  titleBtn.textContent = task.title;
  titleBtn.addEventListener("click", () => openTaskDialog(task));
  main.append(titleBtn);

  const meta = document.createElement("div");
  meta.className = "task-meta-line";
  const tierBadge = document.createElement("span");
  tierBadge.className = `badge badge-${task.tier || "should"}`;
  tierBadge.textContent = TIER_LABELS[task.tier] || "Should";
  meta.append(tierBadge);

  const infoParts = [formatMins(task.est_minutes)];
  if (task.tag) infoParts.push(task.tag);
  if (task.effort === "deep") infoParts.push("Deep focus");
  if (task.due_date) infoParts.push(`Due ${formatShortDay(task.due_date, state.today)}`);
  const infoText = document.createElement("span");
  infoText.className = "num";
  infoText.textContent = infoParts.join(" · ");
  meta.append(infoText);

  if (task.status === "todo" && Number(task.rollover_count || 0) >= 3) {
    const splitBtn = document.createElement("button");
    splitBtn.type = "button";
    splitBtn.className = "stuck-split-btn";
    const splitLbl = document.createElement("span");
    splitLbl.textContent = `Moved ${task.rollover_count}× — split?`;
    splitBtn.append(makeRobotIcon(12), splitLbl);
    splitBtn.addEventListener("click", () => {
      openAdvisorWithPrompt(
        `I've rolled "${task.title}" (${task.est_minutes}m) over ${task.rollover_count} times. Break it into a tiny 10-15 minute starter step plus 1-2 short follow-up chunks.`,
      );
    });
    meta.append(splitBtn);
  }
  main.append(meta);

  const actions = document.createElement("div");
  actions.className = "task-actions";
  if (task.status === "todo") {
    const tmrwBtn = document.createElement("button");
    tmrwBtn.type = "button";
    tmrwBtn.className = "task-mini-btn";
    const tmrwLabel = document.createElement("span");
    tmrwLabel.textContent = "Tmrw";
    tmrwBtn.append(makeUiIcon("arrow-right"), tmrwLabel);
    tmrwBtn.title = "Move to tomorrow";
    tmrwBtn.addEventListener("click", () => moveTaskToDate(task, addDaysIso(state.today, 1)));

    const moveBtn = document.createElement("button");
    moveBtn.type = "button";
    moveBtn.className = "task-mini-btn";
    moveBtn.textContent = "Move…";
    moveBtn.addEventListener("click", () => openMoveDialog(task));

    const upBtn = document.createElement("button");
    upBtn.type = "button";
    upBtn.className = "btn-icon";
    upBtn.append(makeUiIcon("arrow-up"));
    upBtn.setAttribute("aria-label", `Move "${task.title}" up`);
    upBtn.disabled = idx === 0;
    upBtn.addEventListener("click", () => moveTaskInOrder(dateIso, siblings, idx, -1));

    const downBtn = document.createElement("button");
    downBtn.type = "button";
    downBtn.className = "btn-icon";
    downBtn.append(makeUiIcon("arrow-down"));
    downBtn.setAttribute("aria-label", `Move "${task.title}" down`);
    downBtn.disabled = idx >= siblings.length - 1;
    downBtn.addEventListener("click", () => moveTaskInOrder(dateIso, siblings, idx, 1));

    actions.append(tmrwBtn, moveBtn, upBtn, downBtn);
  }
  card.append(checkLabel, main, actions);
  return card;
}

// ── Tab 2: Rolling Multi-Day Board & Drag-and-Drop ───────────────────────────

function renderDaysView() {
  for (const btn of document.querySelectorAll("[data-board-span]")) {
    btn.classList.toggle("active", Number(btn.dataset.boardSpan) === state.boardSpan);
  }
  const wrap = $("days-board-wrap");
  wrap.classList.toggle("backlog-hidden", !state.backlogOpen);
  $("board-toggle-backlog-btn").setAttribute("aria-pressed", String(state.backlogOpen));

  const visibleDays = state.days.slice(0, state.boardSpan);
  if (!visibleDays.some((d) => d.date === state.mobileSelectedDate) && state.mobileSelectedDate !== "__backlog__") {
    state.mobileSelectedDate = visibleDays[0]?.date || state.today;
  }

  // Mobile Day Strip
  const strip = $("mobile-day-strip");
  strip.replaceChildren();
  for (const day of visibleDays) {
    const pill = document.createElement("button");
    pill.type = "button";
    pill.role = "tab";
    pill.className = `mobile-day-pill${state.mobileSelectedDate === day.date ? " active" : ""}`;
    pill.setAttribute("aria-selected", String(state.mobileSelectedDate === day.date));
    const lbl = document.createElement("span");
    lbl.textContent = formatShortDay(day.date, state.today);
    const cnt = document.createElement("span");
    cnt.className = "tiny muted num";
    cnt.textContent = formatMins(day.summary.planned_mins);
    const bar = document.createElement("span");
    bar.className = "mobile-day-pill-bar";
    const fill = document.createElement("span");
    fill.className = `mobile-day-pill-fill${day.summary.status === "over" ? " over" : ""}`;
    fill.style.width = `${Math.min(100, day.summary.load_pct)}%`;
    bar.append(fill);
    pill.append(lbl, cnt, bar);
    pill.addEventListener("click", () => {
      state.mobileSelectedDate = day.date;
      renderDaysView();
    });
    strip.append(pill);
  }
  // Backlog pill in mobile strip
  const blPill = document.createElement("button");
  blPill.type = "button";
  blPill.role = "tab";
  blPill.className = `mobile-day-pill${state.mobileSelectedDate === "__backlog__" ? " active" : ""}`;
  blPill.setAttribute("aria-selected", String(state.mobileSelectedDate === "__backlog__"));
  const blLbl = document.createElement("span");
  blLbl.textContent = "Backlog";
  const blCnt = document.createElement("span");
  blCnt.className = "tiny muted num";
  blCnt.textContent = `${state.backlog.length}`;
  blPill.append(blLbl, blCnt);
  blPill.addEventListener("click", () => {
    state.mobileSelectedDate = "__backlog__";
    state.backlogOpen = true;
    renderDaysView();
  });
  strip.append(blPill);

  // Day Columns
  const colsWrap = $("days-columns");
  colsWrap.replaceChildren();
  for (const day of visibleDays) {
    const col = document.createElement("section");
    col.className = `day-column${day.is_today ? " is-today" : ""}`;
    col.dataset.dropDate = day.date;
    col.dataset.mobileHidden = String(state.mobileSelectedDate !== day.date);
    wireColumnDropEvents(col, day.date);

    const head = document.createElement("div");
    head.className = "day-col-head";
    const headLeft = document.createElement("div");
    const titleRow = document.createElement("div");
    titleRow.className = "day-col-title-row";
    const h3 = document.createElement("h3");
    h3.textContent = formatShortDay(day.date, state.today);
    const meta = statusBadgeMeta(day.summary.status, day.summary.over_by_mins);
    const badge = document.createElement("span");
    badge.className = meta.cls;
    badge.textContent = day.summary.status === "empty" ? formatMins(day.capacity.usable_mins) : meta.text;
    titleRow.append(h3, badge);

    const sub = document.createElement("div");
    sub.className = "muted tiny num";
    sub.textContent = day.capacity.is_off
      ? "Day off"
      : `${formatMins(day.summary.planned_mins)} / ${formatMins(day.capacity.usable_mins)}`;
    headLeft.append(titleRow, sub);
    if (day.capacity.anchors?.length || day.capacity.note) {
      const noteEl = document.createElement("div");
      noteEl.className = "muted tiny";
      noteEl.textContent = [day.capacity.anchors?.join(", "), day.capacity.note].filter(Boolean).join(" · ");
      headLeft.append(noteEl);
    }

    const headRight = document.createElement("div");
    headRight.className = "inline-row";
    const adjBtn = document.createElement("button");
    adjBtn.type = "button";
    adjBtn.className = "btn-icon";
    adjBtn.textContent = "⚙";
    adjBtn.title = `Adjust time for ${day.date}`;
    adjBtn.setAttribute("aria-label", `Adjust time for ${day.date}`);
    adjBtn.addEventListener("click", () => openDayDialog(day));

    const addBtn = document.createElement("button");
    addBtn.type = "button";
    addBtn.className = "btn-icon";
    addBtn.textContent = "+";
    addBtn.title = `Add task on ${day.date}`;
    addBtn.setAttribute("aria-label", `Add task on ${day.date}`);
    addBtn.addEventListener("click", () => openTaskDialog(null, day.date));
    headRight.append(adjBtn, addBtn);
    head.append(headLeft, headRight);

    // Compact capacity bar
    const bar = document.createElement("div");
    bar.className = `capacity-bar${day.summary.status === "over" ? " over" : ""}`;
    const denom = Math.max(1, day.capacity.usable_mins || 1, day.summary.planned_mins || 0);
    const segM = document.createElement("div");
    segM.className = "capacity-seg seg-must";
    segM.style.width = `${Math.min(100, Math.round((day.summary.must_mins / denom) * 100))}%`;
    const segS = document.createElement("div");
    segS.className = "capacity-seg seg-should";
    segS.style.width = `${Math.min(100, Math.round((day.summary.should_mins / denom) * 100))}%`;
    const segW = document.createElement("div");
    segW.className = "capacity-seg seg-want";
    segW.style.width = `${Math.min(100, Math.round((day.summary.want_mins / denom) * 100))}%`;
    bar.append(segM, segS, segW);

    const list = document.createElement("div");
    list.className = "day-col-list";
    list.dataset.dropDate = day.date;

    const openTasks = (day.tasks || []).filter((t) => t.status === "todo");
    const doneTasks = (day.tasks || []).filter((t) => t.status === "done");
    if (!openTasks.length && !doneTasks.length) {
      const empty = document.createElement("div");
      empty.className = "day-col-empty";
      empty.textContent = "Drop a task here or tap +";
      list.append(empty);
    } else {
      openTasks.forEach((task, idx) => {
        list.append(buildBoardTaskCard(task, idx, openTasks, day.date));
      });
      for (const task of doneTasks) {
        list.append(buildBoardTaskCard(task, 0, doneTasks, day.date));
      }
    }
    col.append(head, bar, list);
    colsWrap.append(col);
  }

  // Backlog Column
  const blCol = $("backlog-column");
  blCol.dataset.mobileHidden = String(state.mobileSelectedDate !== "__backlog__");
  wireColumnDropEvents(blCol, "");
  const blList = $("backlog-list");
  blList.replaceChildren();
  if (!state.backlog.length) {
    const empty = document.createElement("div");
    empty.className = "day-col-empty";
    empty.textContent = "Unscheduled ideas & tasks live here";
    blList.append(empty);
  } else {
    state.backlog.forEach((task, idx) => {
      blList.append(buildBoardTaskCard(task, idx, state.backlog, ""));
    });
  }
}

function buildBoardTaskCard(task, idx, siblings, dateIso) {
  const card = document.createElement("article");
  card.className = `task-card board-card tier-${task.tier || "should"}${task.status === "done" ? " is-done" : ""}`;
  card.dataset.taskId = task.id;
  card.dataset.dateIso = dateIso;

  const isTodo = task.status === "todo";
  if (isTodo) {
    card.draggable = true;
    card.addEventListener("dragstart", (e) => {
      state.dragTaskId = task.id;
      state.dragSourceDate = dateIso;
      card.classList.add("dragging");
      if (e.dataTransfer) {
        e.dataTransfer.effectAllowed = "move";
        e.dataTransfer.setData("text/plain", task.id);
      }
    });
    card.addEventListener("dragend", () => {
      card.classList.remove("dragging");
      for (const el of document.querySelectorAll(".drag-over, .drop-before")) {
        el.classList.remove("drag-over", "drop-before");
      }
      state.dragTaskId = "";
      state.dragSourceDate = "";
    });
    card.addEventListener("dragover", (e) => {
      if (!state.dragTaskId || state.dragTaskId === task.id) return;
      e.preventDefault();
      card.classList.add("drop-before");
    });
    card.addEventListener("dragleave", () => {
      card.classList.remove("drop-before");
    });
    card.addEventListener("drop", async (e) => {
      if (!state.dragTaskId || state.dragTaskId === task.id) return;
      e.preventDefault();
      e.stopPropagation();
      card.classList.remove("drop-before");
      await handleDropTaskOnDate(state.dragTaskId, dateIso, task.id);
    });
  }

  const handle = document.createElement("span");
  handle.className = "drag-handle";
  handle.setAttribute("aria-hidden", "true");
  handle.textContent = "⋮⋮";

  const checkLabel = document.createElement("label");
  checkLabel.className = "task-check-wrap";
  const cb = document.createElement("input");
  cb.type = "checkbox";
  cb.checked = task.status === "done";
  cb.setAttribute("aria-label", `Mark "${task.title}" ${task.status === "done" ? "not done" : "done"}`);
  cb.addEventListener("change", () => toggleTaskDone(task));
  checkLabel.append(cb);

  const main = document.createElement("div");
  main.className = "task-main";

  const titleBtn = document.createElement("button");
  titleBtn.type = "button";
  titleBtn.className = "task-title-btn task-title";
  titleBtn.textContent = task.title;
  titleBtn.addEventListener("click", () => openTaskDialog(task));
  main.append(titleBtn);

  const meta = document.createElement("div");
  meta.className = "task-meta-line";
  const parts = [TIER_LABELS[task.tier] || "Should", formatMins(task.est_minutes)];
  if (task.time_slot && task.time_slot !== "anytime") parts.push(SLOT_LABELS[task.time_slot]);
  if (task.due_date) parts.push(`Due ${formatShortDay(task.due_date, state.today)}`);
  meta.textContent = parts.join(" · ");
  main.append(meta);

  if (isTodo) {
    const row = document.createElement("div");
    row.className = "task-actions-row";
    const moveBtn = document.createElement("button");
    moveBtn.type = "button";
    moveBtn.className = "task-mini-btn";
    moveBtn.textContent = dateIso ? "Move…" : "Schedule…";
    moveBtn.addEventListener("click", () => openMoveDialog(task));
    row.append(moveBtn);

    if (idx > 0) {
      const upBtn = document.createElement("button");
      upBtn.type = "button";
      upBtn.className = "task-mini-btn";
      upBtn.append(makeUiIcon("arrow-up"));
      upBtn.setAttribute("aria-label", `Move "${task.title}" up`);
      upBtn.addEventListener("click", () => moveTaskInOrder(dateIso, siblings, idx, -1));
      row.append(upBtn);
    }
    if (idx < siblings.length - 1) {
      const dnBtn = document.createElement("button");
      dnBtn.type = "button";
      dnBtn.className = "task-mini-btn";
      dnBtn.append(makeUiIcon("arrow-down"));
      dnBtn.setAttribute("aria-label", `Move "${task.title}" down`);
      dnBtn.addEventListener("click", () => moveTaskInOrder(dateIso, siblings, idx, 1));
      row.append(dnBtn);
    }
    main.append(row);
  }

  card.append(handle, checkLabel, main);
  return card;
}

function wireColumnDropEvents(col, targetDate) {
  if (col.dataset.dropWired === "1") return;
  col.dataset.dropWired = "1";
  col.addEventListener("dragover", (e) => {
    if (!state.dragTaskId) return;
    e.preventDefault();
    col.classList.add("drag-over");
  });
  col.addEventListener("dragleave", (e) => {
    if (!col.contains(e.relatedTarget)) {
      col.classList.remove("drag-over");
    }
  });
  col.addEventListener("drop", async (e) => {
    if (!state.dragTaskId) return;
    e.preventDefault();
    col.classList.remove("drag-over");
    await handleDropTaskOnDate(state.dragTaskId, targetDate, null);
  });
}

async function handleDropTaskOnDate(taskId, targetDate, beforeTaskId) {
  const targetTasks = targetDate
    ? ((state.days.find((d) => d.date === targetDate)?.tasks || []).filter((t) => t.status === "todo"))
    : [...state.backlog];
  const ids = targetTasks.map((t) => t.id).filter((id) => id !== taskId);
  if (beforeTaskId && ids.includes(beforeTaskId)) {
    ids.splice(ids.indexOf(beforeTaskId), 0, taskId);
  } else {
    ids.push(taskId);
  }
  const taskObj = allLoadedTasks().get(taskId);
  try {
    await apiFetch("/api/tasks/reorder", {
      method: "POST",
      body: { scheduled_date: targetDate, ordered_ids: ids },
    });
    announceSr(`Moved ${taskObj ? taskObj.title : "task"} to ${formatDayLabel(targetDate, state.today)}.`);
    await loadBoard({ silent: true });
  } catch (err) {
    showToast(err.message || "Could not reorder task.");
  }
}

async function moveTaskInOrder(dateIso, siblings, idx, delta) {
  const nextIdx = idx + delta;
  if (nextIdx < 0 || nextIdx >= siblings.length) return;
  const ids = siblings.map((t) => t.id);
  const [moved] = ids.splice(idx, 1);
  ids.splice(nextIdx, 0, moved);
  try {
    await apiFetch("/api/tasks/reorder", {
      method: "POST",
      body: { scheduled_date: dateIso, ordered_ids: ids },
    });
    announceSr(`Reordered ${siblings[idx].title}.`);
    await loadBoard({ silent: true });
  } catch (err) {
    showToast(err.message || "Could not reorder.");
  }
}

// ── Task CRUD & Offline Optimism ─────────────────────────────────────────────

async function createQuickTask(e) {
  e.preventDefault();
  const input = $("quick-add-title");
  const title = (input.value || "").trim();
  if (!title) return;
  const slot = $("quick-add-slot").value || "anytime";
  const clientId = `qa_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
  const payload = {
    title,
    tier: state.quickAddTier,
    est_minutes: state.quickAddMins,
    scheduled_date: state.today,
    time_slot: slot,
    client_id: clientId,
  };
  input.value = "";

  try {
    await apiFetch("/api/tasks", { method: "POST", body: payload });
    await loadBoard({ silent: true });
    announceSr(`Added ${title} to Today.`);
  } catch (err) {
    if (err.offline) {
      await enqueueOfflineOp({ method: "POST", url: "/api/tasks", body: payload });
      await refreshOfflineQueueCount();
      setOfflineStatus(true);
      const todayObj = state.todayDay || state.days.find((d) => d.date === state.today);
      if (todayObj) {
        const optimistic = {
          id: clientId,
          ...payload,
          tag: "",
          effort: "medium",
          due_date: "",
          notes: "",
          status: "todo",
          rollover_count: 0,
        };
        todayObj.tasks.push(optimistic);
        const dayEntry = state.days.find((d) => d.date === state.today);
        if (dayEntry && dayEntry !== todayObj) dayEntry.tasks.push(optimistic);
        renderAllViews();
      }
      showToast("Saved offline — will sync automatically.");
    } else {
      input.value = title;
      showToast(err.message || "Could not add task.");
    }
  }
}

async function toggleTaskDone(task) {
  const nextStatus = task.status === "done" ? "todo" : "done";
  const prevStatus = task.status;
  task.status = nextStatus;
  renderAllViews();

  try {
    await apiFetch(`/api/tasks/${encodeURIComponent(task.id)}`, {
      method: "PATCH",
      body: { status: nextStatus },
    });
    await loadBoard({ silent: true });
    announceSr(nextStatus === "done" ? `Completed ${task.title}` : `Reopened ${task.title}`);
  } catch (err) {
    if (err.offline && !String(task.id).startsWith("qa_")) {
      await enqueueOfflineOp({
        method: "PATCH",
        url: `/api/tasks/${encodeURIComponent(task.id)}`,
        body: { status: nextStatus },
      });
      await refreshOfflineQueueCount();
      setOfflineStatus(true);
      showToast("Queued offline — will sync automatically.");
    } else {
      task.status = prevStatus;
      renderAllViews();
      showToast(err.message || "Could not update task.");
    }
  }
}

async function moveTaskToDate(task, targetDate, slot = null) {
  const body = { scheduled_date: targetDate };
  if (slot) body.time_slot = slot;
  try {
    await apiFetch(`/api/tasks/${encodeURIComponent(task.id)}`, { method: "PATCH", body });
    await loadBoard({ silent: true });
    showToast(`Moved "${task.title}" to ${formatDayLabel(targetDate, state.today)}.`);
  } catch (err) {
    if (err.offline) {
      await enqueueOfflineOp({
        method: "PATCH",
        url: `/api/tasks/${encodeURIComponent(task.id)}`,
        body,
      });
      await refreshOfflineQueueCount();
      setOfflineStatus(true);
      showToast("Move queued offline — will sync automatically.");
    } else {
      showToast(err.message || "Could not move task.");
    }
  }
}

async function performRollover(taskIds, action, targetDate = "") {
  if (!taskIds.length) return;
  try {
    await apiFetch("/api/tasks/rollover", {
      method: "POST",
      body: { action, task_ids: taskIds, target_date: targetDate },
    });
    await loadBoard({ silent: true });
    const labelMap = { today: "Today", tomorrow: "Tomorrow", backlog: "Backlog", drop: "dropped" };
    showToast(
      action === "drop"
        ? `Dropped ${taskIds.length} item${taskIds.length === 1 ? "" : "s"}.`
        : `Moved ${taskIds.length} item${taskIds.length === 1 ? "" : "s"} to ${labelMap[action] || targetDate}.`,
    );
  } catch (err) {
    showToast(err.message || "Could not update rollover tasks.");
  }
}

// ── Modals: Task, Move, Day, Preset ──────────────────────────────────────────

function populateTagSelect() {
  const sel = $("td-tag");
  if (!sel) return;
  const cur = sel.value;
  sel.replaceChildren();
  const noneOpt = document.createElement("option");
  noneOpt.value = "";
  noneOpt.textContent = "None";
  sel.append(noneOpt);
  for (const tag of state.profile?.tags || ["School", "Work", "Project", "Errand", "Fun", "Rest"]) {
    const opt = document.createElement("option");
    opt.value = tag;
    opt.textContent = tag;
    sel.append(opt);
  }
  sel.value = cur;
}

const MAX_UPLOAD_BYTES = 12 * 1024 * 1024;
const ALLOWED_UPLOAD_MIMES = new Set([
  "image/png",
  "image/jpeg",
  "image/jpg",
  "image/webp",
  "image/gif",
  "image/heic",
  "image/heif",
  "application/pdf",
]);
const ALLOWED_UPLOAD_EXTS = [".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic", ".heif", ".pdf"];

function validateUploadFile(file) {
  if (!file) return { ok: false, error: "No file selected." };
  if (file.size > MAX_UPLOAD_BYTES) {
    return { ok: false, error: "File is too large (12 MB max)." };
  }
  const mime = String(file.type || "").toLowerCase().split(";")[0].trim();
  const name = String(file.name || "").toLowerCase();
  const mimeOk = ALLOWED_UPLOAD_MIMES.has(mime);
  const extOk = ALLOWED_UPLOAD_EXTS.some((ext) => name.endsWith(ext));
  if (!mimeOk && !extOk) {
    return { ok: false, error: "Unsupported file type. Use PNG, JPEG, WebP, GIF, HEIC, or PDF." };
  }
  return { ok: true, error: "" };
}

function formatFileSize(bytes) {
  const n = Number(bytes) || 0;
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.max(1, Math.round(n / 1024))} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

function extractPastedMediaFile(clipboardData) {
  if (!clipboardData) return null;
  const types = Array.from(clipboardData.types || []);
  if (types.includes("text/html")) {
    const html = clipboardData.getData("text/html") || "";
    if (/<table\b/i.test(html)) return null;
  }
  const items = Array.from(clipboardData.items || []);
  for (const item of items) {
    if (item.kind === "file") {
      const f = item.getAsFile();
      if (f && validateUploadFile(f).ok) return f;
    }
  }
  const files = Array.from(clipboardData.files || []);
  for (const f of files) {
    if (validateUploadFile(f).ok) return f;
  }
  return null;
}

function renderAttachmentPreview(container, file, objectUrl, onRemove) {
  if (!container) return;
  container.replaceChildren();
  if (!file) {
    container.hidden = true;
    return;
  }
  const chip = document.createElement("div");
  chip.className = "attach-chip";

  const isPdf = String(file.type || "").toLowerCase() === "application/pdf" || /\.pdf$/i.test(file.name || "");
  if (!isPdf && objectUrl && String(file.type || "").toLowerCase().startsWith("image/")) {
    const img = document.createElement("img");
    img.className = "attach-chip-thumb";
    img.src = objectUrl;
    img.alt = "";
    chip.append(img);
  } else {
    const badge = document.createElement("span");
    badge.className = "attach-chip-badge";
    badge.textContent = isPdf ? "PDF" : "IMG";
    chip.append(badge);
  }

  const nameSpan = document.createElement("span");
  nameSpan.className = "attach-chip-name";
  nameSpan.textContent = file.name || (isPdf ? "document.pdf" : "pasted-image.png");
  nameSpan.title = nameSpan.textContent;

  const sizeSpan = document.createElement("span");
  sizeSpan.className = "attach-chip-size num";
  sizeSpan.textContent = formatFileSize(file.size);

  const removeBtn = document.createElement("button");
  removeBtn.type = "button";
  removeBtn.className = "btn-chip-close btn-icon-danger";
  removeBtn.setAttribute("aria-label", `Remove ${nameSpan.textContent}`);
  removeBtn.append(makeUiIcon("close", "ui-icon-sm"));
  removeBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    onRemove();
  });

  chip.append(nameSpan, sizeSpan, removeBtn);
  container.append(chip);
  container.hidden = false;
}

function clearTaskAutofillFile() {
  if (state.taskAutofillFileUrl) {
    URL.revokeObjectURL(state.taskAutofillFileUrl);
    state.taskAutofillFileUrl = "";
  }
  state.taskAutofillFile = null;
  const input = $("td-af-file");
  if (input) input.value = "";
  renderAttachmentPreview($("td-af-preview"), null, "", clearTaskAutofillFile);
}

function setTaskAutofillFile(file) {
  const errEl = $("td-af-error");
  if (errEl) errEl.hidden = true;
  const check = validateUploadFile(file);
  if (!check.ok) {
    if (errEl) {
      errEl.textContent = check.error;
      errEl.hidden = false;
    } else {
      showToast(check.error);
    }
    return false;
  }
  if (state.taskAutofillFileUrl) {
    URL.revokeObjectURL(state.taskAutofillFileUrl);
    state.taskAutofillFileUrl = "";
  }
  state.taskAutofillFile = file;
  if (String(file.type || "").toLowerCase().startsWith("image/")) {
    state.taskAutofillFileUrl = URL.createObjectURL(file);
  }
  renderAttachmentPreview($("td-af-preview"), file, state.taskAutofillFileUrl, clearTaskAutofillFile);
  return true;
}

function clearPlanDumpFile() {
  if (state.plan.dumpFileUrl) {
    URL.revokeObjectURL(state.plan.dumpFileUrl);
    state.plan.dumpFileUrl = "";
  }
  state.plan.dumpFile = null;
  const input = $("plan-dump-file");
  if (input) input.value = "";
  renderAttachmentPreview($("plan-dump-preview"), null, "", clearPlanDumpFile);
}

function setPlanDumpFile(file) {
  const check = validateUploadFile(file);
  if (!check.ok) {
    showToast(check.error);
    return false;
  }
  if (state.plan.dumpFileUrl) {
    URL.revokeObjectURL(state.plan.dumpFileUrl);
    state.plan.dumpFileUrl = "";
  }
  state.plan.dumpFile = file;
  if (String(file.type || "").toLowerCase().startsWith("image/")) {
    state.plan.dumpFileUrl = URL.createObjectURL(file);
  }
  renderAttachmentPreview($("plan-dump-preview"), file, state.plan.dumpFileUrl, clearPlanDumpFile);
  return true;
}

function setTaskDialogMode(mode, { focusField = false } = {}) {
  const next = mode === "autofill" ? "autofill" : "manual";
  state.taskDialogMode = next;
  const isAf = next === "autofill";

  const afBtn = $("td-mode-autofill");
  const manBtn = $("td-mode-manual");
  if (afBtn) {
    afBtn.classList.toggle("active", isAf);
    afBtn.setAttribute("aria-pressed", String(isAf));
  }
  if (manBtn) {
    manBtn.classList.toggle("active", !isAf);
    manBtn.setAttribute("aria-pressed", String(!isAf));
  }
  $("td-autofill-pane").hidden = !isAf;
  $("td-manual-pane").hidden = isAf;
  $("td-save-btn").hidden = isAf;
  $("td-title").required = !isAf;

  if (focusField) {
    const target = isAf ? $("td-af-text") : $("td-title");
    target?.focus();
  }
}

async function runTaskAutofillExtract() {
  if (state.taskAutofillBusy) return;
  const textVal = ($("td-af-text").value || "").trim();
  const fileVal = state.taskAutofillFile;
  const errEl = $("td-af-error");
  const statusEl = $("td-af-status");
  const btn = $("td-af-extract-btn");

  if (errEl) errEl.hidden = true;
  if (!textVal && !fileVal) {
    if (errEl) {
      errEl.textContent = "Paste task text or attach a screenshot, photo, or PDF first.";
      errEl.hidden = false;
    }
    $("td-af-text")?.focus();
    return;
  }

  const fd = new FormData();
  if (textVal) fd.append("text", textVal);
  if (state.today) fd.append("today", state.today);
  if (fileVal) fd.append("file", fileVal, fileVal.name || "attachment");

  state.taskAutofillBusy = true;
  btn.disabled = true;
  statusEl.textContent = "Extracting task details…";
  try {
    const res = await apiFetch("/api/tasks/extract", { method: "POST", body: fd });
    const data = res?.task || res || {};

    if (data.title) $("td-title").value = data.title;
    if (["must", "should", "want"].includes(data.tier)) $("td-tier").value = data.tier;
    if (data.est_minutes) $("td-mins").value = String(data.est_minutes);
    if (data.scheduled_date) $("td-date").value = data.scheduled_date;
    const slotVal = data.slot || data.time_slot || "";
    if (["anytime", "morning", "afternoon", "evening"].includes(slotVal)) $("td-slot").value = slotVal;
    if (["light", "medium", "deep"].includes(data.effort)) $("td-effort").value = data.effort;

    const tagSel = $("td-tag");
    if (tagSel && data.tag !== undefined) {
      const hasOpt = Array.from(tagSel.options).some((opt) => opt.value === data.tag);
      tagSel.value = hasOpt ? data.tag : "";
    }
    if (data.due_date !== undefined) $("td-due").value = data.due_date || "";
    if (data.notes !== undefined) $("td-notes").value = data.notes || "";

    statusEl.textContent = "";
    $("td-autofilled-banner").hidden = false;
    setTaskDialogMode("manual", { focusField: true });
    announceSr("Autofilled task details. Review and save.");
  } catch (err) {
    statusEl.textContent = "";
    if (errEl) {
      errEl.textContent = err.message || "Could not extract task details.";
      errEl.hidden = false;
    } else {
      showToast(err.message || "Could not extract task details.");
    }
  } finally {
    state.taskAutofillBusy = false;
    btn.disabled = false;
  }
}

function openTaskDialog(task = null, defaultDate = "") {
  populateTagSelect();
  const dialog = $("task-dialog");
  $("task-dialog-title").textContent = task ? "Edit Task" : "New Task";
  $("td-id").value = task ? task.id : "";
  $("td-title").value = task ? task.title : "";
  $("td-tier").value = task ? task.tier : "should";
  $("td-mins").value = String(task ? task.est_minutes : 30);
  $("td-date").value = task ? (task.scheduled_date || "") : defaultDate;
  $("td-slot").value = task ? (task.time_slot || "anytime") : "anytime";
  $("td-effort").value = task ? (task.effort || "medium") : "medium";
  $("td-tag").value = task ? (task.tag || "") : "";
  $("td-due").value = task ? (task.due_date || "") : "";
  $("td-notes").value = task ? (task.notes || "") : "";
  $("td-delete-btn").hidden = !task;
  $("td-split-ai-btn").hidden = !task || task.status !== "todo";

  $("td-af-text").value = "";
  $("td-af-status").textContent = "";
  $("td-af-error").hidden = true;
  $("td-autofilled-banner").hidden = true;
  clearTaskAutofillFile();

  const initialMode = task ? "manual" : "autofill";
  setTaskDialogMode(initialMode);
  dialog.showModal();
  if (initialMode === "autofill") {
    $("td-af-text")?.focus();
  } else {
    $("td-title")?.focus();
  }
}

async function saveTaskDialog(e) {
  e.preventDefault();
  if (state.taskDialogMode === "autofill") {
    await runTaskAutofillExtract();
    return;
  }
  const id = $("td-id").value.trim();
  const payload = {
    title: $("td-title").value.trim(),
    tier: $("td-tier").value,
    est_minutes: Math.max(5, Math.min(480, Number($("td-mins").value) || 30)),
    scheduled_date: $("td-date").value.trim(),
    time_slot: $("td-slot").value,
    effort: $("td-effort").value,
    tag: $("td-tag").value,
    due_date: $("td-due").value.trim(),
    notes: $("td-notes").value.trim(),
  };
  if (!payload.title) return;
  try {
    if (id) {
      await apiFetch(`/api/tasks/${encodeURIComponent(id)}`, { method: "PATCH", body: payload });
    } else {
      await apiFetch("/api/tasks", { method: "POST", body: payload });
    }
    $("task-dialog").close();
    await loadBoard({ silent: true });
    showToast(id ? "Task updated." : "Task added.");
  } catch (err) {
    showToast(err.message || "Could not save task.");
  }
}

function openMoveDialog(task) {
  state.movingTaskId = task.id;
  $("move-task-label").textContent = `"${task.title}" (${formatMins(task.est_minutes)})`;
  $("move-slot-select").value = task.time_slot || "anytime";
  $("move-custom-date").value = task.scheduled_date || addDaysIso(state.today, 1);

  const opts = $("move-day-options");
  opts.replaceChildren();
  for (const day of state.days.slice(0, 5)) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "move-day-btn";
    const left = document.createElement("span");
    left.textContent = formatDayLabel(day.date, state.today);
    const right = document.createElement("span");
    right.className = "muted tiny num";
    right.textContent = day.capacity.is_off
      ? "Day off"
      : `${formatMins(day.summary.remaining_mins)} free`;
    btn.append(left, right);
    btn.addEventListener("click", async () => {
      const slot = $("move-slot-select").value;
      $("move-dialog").close();
      await moveTaskToDate(task, day.date, slot);
    });
    opts.append(btn);
  }
  $("move-dialog").showModal();
}

function openDayDialog(dayObj) {
  $("day-dialog-title").textContent = `Adjust ${formatDayLabel(dayObj.date, state.today)}`;
  $("dd-date").value = dayObj.date;
  $("dd-mins-input").value = String(dayObj.capacity.raw_mins);
  $("dd-energy").value = dayObj.capacity.energy || "normal";
  $("dd-anchors").value = (dayObj.setting?.anchors || []).join("\n");
  $("dd-note").value = dayObj.setting?.note || "";
  highlightDayMinsChip(dayObj.capacity.raw_mins);
  $("day-dialog").showModal();
}

function highlightDayMinsChip(mins) {
  for (const chip of document.querySelectorAll("[data-dd-mins]")) {
    chip.classList.toggle("active", Number(chip.dataset.ddMins) === Number(mins));
  }
}

async function saveDayDialog(e) {
  e.preventDefault();
  const dateIso = $("dd-date").value;
  const mins = Math.max(0, Math.min(720, Number($("dd-mins-input").value) || 0));
  const energy = $("dd-energy").value;
  const anchors = $("dd-anchors").value
    .split("\n")
    .map((s) => s.trim())
    .filter(Boolean);
  const note = $("dd-note").value.trim();
  try {
    await apiFetch(`/api/days/${encodeURIComponent(dateIso)}`, {
      method: "PUT",
      body: { available_mins: mins, energy, anchors, note },
    });
    $("day-dialog").close();
    await loadBoard({ silent: true });
    showToast(`Updated ${formatShortDay(dateIso, state.today)}.`);
  } catch (err) {
    showToast(err.message || "Could not update day.");
  }
}

// ── Tab 3: Guided 4-Step Planning Flow ───────────────────────────────────────

async function initOrResumePlan({ forceNew = false } = {}) {
  if (forceNew) clearPlanDumpFile();
  try {
    if (!forceNew) {
      const res = await apiFetch("/api/plan/active");
      if (res.session) {
        hydratePlanFromSession(res.session);
        renderPlanView();
        return;
      }
    }
    const created = await apiFetch("/api/plan/sessions", {
      method: "POST",
      body: { horizon_start: state.today, horizon_days: 3 },
    });
    hydratePlanFromSession(created.session);
    renderPlanView();
  } catch (err) {
    showToast(err.message || "Could not open guided planner.");
  }
}

function hydratePlanFromSession(session) {
  const st = session.state || {};
  state.plan.sessionId = session.id;
  state.plan.step = session.current_step || 1;
  state.plan.horizonStart = session.horizon_start || state.today;
  state.plan.horizonDays = session.horizon_days || 3;
  state.plan.brainDump = session.brain_dump || "";
  state.plan.dayOverrides = st.day_overrides || {};
  state.plan.tasks = Array.isArray(st.tasks) ? st.tasks : [];
  state.plan.dayHints = Array.isArray(st.day_hints) ? st.day_hints : [];
  state.plan.analysis = st.analysis || null;
  state.plan.realityNote = st.reality_note || null;
  state.plan.draft = st.draft || null;
  state.plan.planNote = st.plan_note || "";
}

function planHorizonDates() {
  const start = state.plan.horizonStart || state.today;
  const count = Math.max(1, Math.min(7, Number(state.plan.horizonDays) || 3));
  const out = [];
  for (let i = 0; i < count; i += 1) {
    out.push(addDaysIso(start, i));
  }
  return out;
}

function effectivePlanDayRawMins(dateIso) {
  const ov = state.plan.dayOverrides[dateIso];
  if (ov && ov.available_mins !== undefined && ov.available_mins !== null) {
    return Number(ov.available_mins);
  }
  const boardDay = state.days.find((d) => d.date === dateIso);
  if (boardDay) return boardDay.capacity.raw_mins;
  return state.profile?.default_daily_mins || 240;
}

function effectivePlanDayUsableMins(dateIso) {
  const raw = effectivePlanDayRawMins(dateIso);
  if (raw <= 0) return 0;
  const buf = state.activePreset?.buffer_pct ?? state.profile?.buffer_pct ?? 20;
  return Math.max(15, Math.round((raw * (100 - buf)) / 100));
}

function renderPlanView() {
  const step = state.plan.step;
  for (const pill of document.querySelectorAll("[data-plan-step]")) {
    const s = Number(pill.dataset.planStep);
    pill.classList.toggle("active", s === step);
    pill.classList.toggle("done", s < step);
  }
  for (let i = 1; i <= 4; i += 1) {
    const card = $(`plan-step-${i}`);
    if (card) card.hidden = i !== step;
  }

  if (step === 1) renderPlanStep1();
  if (step === 2) renderPlanStep2();
  if (step === 3) renderPlanStep3();
  if (step === 4) renderPlanStep4();
}

function renderPlanStep1() {
  for (const btn of document.querySelectorAll("[data-horizon-days]")) {
    btn.classList.toggle("active", Number(btn.dataset.horizonDays) === Number(state.plan.horizonDays));
  }
  $("plan-start-date").value = state.plan.horizonStart || state.today;

  const container = $("plan-day-cards");
  container.replaceChildren();
  let totalUsable = 0;
  const dates = planHorizonDates();

  for (const dIso of dates) {
    const rawMins = effectivePlanDayRawMins(dIso);
    const usable = effectivePlanDayUsableMins(dIso);
    totalUsable += usable;
    const ov = state.plan.dayOverrides[dIso] || {};
    const boardDay = state.days.find((d) => d.date === dIso);
    const energy = ov.energy || boardDay?.capacity.energy || "normal";
    const note = ov.note !== undefined ? ov.note : (boardDay?.setting?.note || "");

    const row = document.createElement("div");
    row.className = "plan-day-row";

    const top = document.createElement("div");
    top.className = "plan-day-row-top";
    const title = document.createElement("strong");
    title.textContent = formatDayLabel(dIso, state.today);
    const usableLbl = document.createElement("span");
    usableLbl.className = "badge num";
    usableLbl.textContent = rawMins === 0 ? "Day Off" : `${formatMins(usable)} usable`;
    top.append(title, usableLbl);

    const controls = document.createElement("div");
    controls.className = "plan-day-row-controls";

    const chips = document.createElement("div");
    chips.className = "chip-group";
    for (const mins of [0, 60, 120, 180, 240, 300, 360]) {
      const c = document.createElement("button");
      c.type = "button";
      c.className = `chip-btn${rawMins === mins ? " active" : ""}`;
      c.textContent = mins === 0 ? "Off" : `${mins / 60}h`;
      c.addEventListener("click", () => {
        state.plan.dayOverrides[dIso] = { ...(state.plan.dayOverrides[dIso] || {}), available_mins: mins };
        renderPlanStep1();
      });
      chips.append(c);
    }

    const energySel = document.createElement("select");
    energySel.className = "compact-select";
    energySel.setAttribute("aria-label", `Pace for ${dIso}`);
    for (const [val, lbl] of [["light", "Light pace"], ["normal", "Normal"], ["high", "High focus"]]) {
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = lbl;
      energySel.append(opt);
    }
    energySel.value = energy;
    energySel.addEventListener("change", () => {
      state.plan.dayOverrides[dIso] = { ...(state.plan.dayOverrides[dIso] || {}), energy: energySel.value };
    });

    const noteInput = disableAutofill(document.createElement("input"));
    noteInput.type = "text";
    noteInput.className = "plan-day-note-input";
    noteInput.placeholder = "Fixed plan or note (e.g. dinner 6pm)";
    noteInput.value = note;
    noteInput.setAttribute("aria-label", `Note for ${dIso}`);
    noteInput.addEventListener("input", () => {
      state.plan.dayOverrides[dIso] = { ...(state.plan.dayOverrides[dIso] || {}), note: noteInput.value };
    });

    controls.append(chips, energySel, noteInput);
    row.append(top, controls);
    container.append(row);
  }

  $("plan-step1-total").textContent = `Total buffered room: ${formatMins(totalUsable)} across ${dates.length} day${dates.length === 1 ? "" : "s"}`;
}

function renderPlanStep2() {
  const dumpEl = $("plan-brain-dump");
  if (dumpEl.value !== state.plan.brainDump && document.activeElement !== dumpEl) {
    dumpEl.value = state.plan.brainDump;
  }

  // Backlog pull-in checkboxes
  const blWrap = $("plan-backlog-pull");
  const blChecks = $("plan-backlog-checks");
  if (state.backlog.length > 0) {
    blWrap.hidden = false;
    blChecks.replaceChildren();
    for (const t of state.backlog.slice(0, 12)) {
      const lbl = document.createElement("label");
      lbl.className = "backlog-check-chip";
      const cb = document.createElement("input");
      cb.type = "checkbox";
      cb.checked = state.plan.selectedBacklogIds.has(t.id);
      cb.addEventListener("change", () => {
        if (cb.checked) state.plan.selectedBacklogIds.add(t.id);
        else state.plan.selectedBacklogIds.delete(t.id);
      });
      const sp = document.createElement("span");
      sp.textContent = `${t.title} (${formatMins(t.est_minutes)})`;
      lbl.append(cb, sp);
      blChecks.append(lbl);
    }
  } else {
    blWrap.hidden = true;
  }

  // Day hints
  const hintsEl = $("plan-day-hints");
  if (state.plan.dayHints.length > 0) {
    hintsEl.hidden = false;
    hintsEl.textContent = "Noted commitments: " + state.plan.dayHints.map((h) => `${formatShortDay(h.date, state.today)}: ${h.anchor}`).join(" · ");
  } else {
    hintsEl.hidden = true;
  }

  // Editable candidate cards
  const list = $("plan-candidates-list");
  list.replaceChildren();
  const dates = planHorizonDates();

  state.plan.tasks.forEach((task, idx) => {
    const card = document.createElement("div");
    card.className = "candidate-card";

    const row1 = document.createElement("div");
    row1.className = "candidate-row-1";
    const titleInput = disableAutofill(document.createElement("input"));
    titleInput.type = "text";
    titleInput.className = "candidate-title-input";
    titleInput.value = task.title || "";
    titleInput.placeholder = "Task title";
    titleInput.setAttribute("aria-label", "Task title");
    titleInput.addEventListener("input", () => {
      task.title = titleInput.value;
    });
    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn-icon btn-icon-danger";
    rmBtn.append(makeUiIcon("close"));
    rmBtn.setAttribute("aria-label", "Remove item");
    rmBtn.addEventListener("click", () => {
      state.plan.tasks.splice(idx, 1);
      renderPlanStep2();
    });
    row1.append(titleInput, rmBtn);

    const row2 = document.createElement("div");
    row2.className = "candidate-row-2";

    const tierSel = document.createElement("select");
    tierSel.className = "compact-select";
    tierSel.setAttribute("aria-label", "Priority tier");
    for (const [v, l] of [["must", "Must"], ["should", "Should"], ["want", "Want"]]) {
      const o = document.createElement("option");
      o.value = v;
      o.textContent = l;
      tierSel.append(o);
    }
    tierSel.value = task.tier || "should";
    tierSel.addEventListener("change", () => {
      task.tier = tierSel.value;
    });

    const minsInput = disableAutofill(document.createElement("input"));
    minsInput.type = "number";
    minsInput.min = "5";
    minsInput.max = "300";
    minsInput.step = "5";
    minsInput.value = String(task.est_minutes || 30);
    minsInput.setAttribute("aria-label", "Estimated minutes");
    minsInput.addEventListener("input", () => {
      task.est_minutes = Math.max(5, Number(minsInput.value) || 30);
    });
    const minLbl = document.createElement("span");
    minLbl.className = "muted tiny";
    minLbl.textContent = "min";

    const daySel = document.createElement("select");
    daySel.className = "compact-select";
    daySel.setAttribute("aria-label", "Preferred day");
    const autoOpt = document.createElement("option");
    autoOpt.value = "";
    autoOpt.textContent = "Auto-place day";
    daySel.append(autoOpt);
    for (const d of dates) {
      const o = document.createElement("option");
      o.value = d;
      o.textContent = formatShortDay(d, state.today);
      daySel.append(o);
    }
    daySel.value = task.preferred_date || "";
    daySel.addEventListener("change", () => {
      task.preferred_date = daySel.value;
    });

    row2.append(tierSel, minsInput, minLbl, daySel);
    card.append(row1, row2);

    if (task.estimate_note) {
      const note = document.createElement("div");
      note.className = "muted tiny";
      note.textContent = task.estimate_note;
      card.append(note);
    }

    if (Array.isArray(task.split_suggestion) && task.split_suggestion.length >= 2) {
      const spBox = document.createElement("div");
      spBox.className = "candidate-split-box";
      const spTxt = document.createElement("span");
      spTxt.textContent = `Large item — split into ${task.split_suggestion.length} shorter chunks?`;
      const spBtn = document.createElement("button");
      spBtn.type = "button";
      spBtn.className = "btn btn-secondary btn-sm";
      spBtn.textContent = `Split (${task.split_suggestion.length})`;
      spBtn.addEventListener("click", () => {
        const chunks = task.split_suggestion.map((ch, cIdx) => ({
          draft_id: `${task.draft_id}_s${cIdx + 1}`,
          title: ch.title,
          tier: task.tier,
          tag: task.tag,
          effort: ch.effort || task.effort || "medium",
          est_minutes: ch.est_minutes || 30,
          due_date: task.due_date || "",
          preferred_date: "",
          preferred_slot: "anytime",
          estimate_note: "",
          split_suggestion: [],
          included: true,
          source: "split",
        }));
        state.plan.tasks.splice(idx, 1, ...chunks);
        renderPlanStep2();
      });
      spBox.append(spTxt, spBtn);
      card.append(spBox);
    }

    list.append(card);
  });
}

function renderPlanStep3() {
  const analysis = state.plan.analysis;
  const note = state.plan.realityNote;
  if (!analysis) return;

  // Live recompute numbers as user toggles items
  const active = state.plan.tasks.filter((t) => t.included !== false);
  const candMins = active.reduce((acc, t) => acc + (Number(t.est_minutes) || 30), 0);
  const mustMins = active.filter((t) => t.tier === "must").reduce((a, t) => a + (Number(t.est_minutes) || 30), 0);
  const shouldMins = active.filter((t) => t.tier === "should").reduce((a, t) => a + (Number(t.est_minutes) || 30), 0);
  const wantMins = active.filter((t) => t.tier === "want").reduce((a, t) => a + (Number(t.est_minutes) || 30), 0);
  const freeMins = analysis.total_free_mins || 0;
  const gap = candMins - freeMins;

  $("plan-reality-headline").textContent = note?.headline || "Capacity check";
  const badge = $("plan-reality-badge");
  if (gap > 15) {
    badge.textContent = `Over by ${formatMins(gap)}`;
    badge.className = "badge badge-warm";
  } else if (freeMins > 0 && candMins >= freeMins * 0.85) {
    badge.textContent = "Tight Fit";
    badge.className = "badge badge-must";
  } else {
    badge.textContent = "Balanced";
    badge.className = "badge badge-ok";
  }

  $("plan-reality-numbers").textContent = `${formatMins(candMins)} planned / ${formatMins(freeMins)} open room`;
  $("plan-reality-gap").textContent = gap > 0 ? `${formatMins(gap)} over` : `${formatMins(Math.abs(gap))} margin`;

  applyCapacityBar("plan-reality", {
    usable_mins: freeMins,
    planned_mins: candMins,
    must_mins: mustMins,
    should_mins: shouldMins,
    want_mins: wantMins,
    load_pct: freeMins > 0 ? Math.round((candMins / freeMins) * 100) : 100,
    status: gap > 15 ? "over" : "comfortable",
  });

  $("plan-reality-observation").textContent = note?.observation || "";
  const suggEl = $("plan-reality-suggestions");
  suggEl.replaceChildren();
  for (const s of note?.suggestions || []) {
    const li = document.createElement("li");
    li.textContent = s;
    suggEl.append(li);
  }

  const list = $("plan-reality-list");
  list.replaceChildren();
  for (const task of state.plan.tasks) {
    const included = task.included !== false;
    const row = document.createElement("div");
    row.className = `reality-item${included ? "" : " excluded"}`;

    const left = document.createElement("label");
    left.className = "reality-item-left";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = included;
    cb.addEventListener("change", () => {
      task.included = cb.checked;
      renderPlanStep3();
    });
    const title = document.createElement("span");
    title.textContent = task.title;
    left.append(cb, title);

    const right = document.createElement("div");
    right.className = "inline-row";
    const tBadge = document.createElement("span");
    tBadge.className = `badge badge-${task.tier || "should"}`;
    tBadge.textContent = TIER_LABELS[task.tier] || "Should";
    const mLbl = document.createElement("span");
    mLbl.className = "muted tiny num";
    mLbl.textContent = formatMins(task.est_minutes);
    right.append(tBadge, mLbl);

    row.append(left, right);
    list.append(row);
  }
}

function renderPlanStep4() {
  const draft = state.plan.draft;
  if (!draft) return;
  $("plan-draft-note").textContent = state.plan.planNote || "";

  const dates = (draft.days || []).map((d) => d.date);
  const allItems = [...(draft.placed || []), ...(draft.overflow || [])];
  const byDate = new Map(dates.map((d) => [d, []]));
  const overflow = [];
  for (const item of allItems) {
    if (item.scheduled_date && byDate.has(item.scheduled_date)) {
      byDate.get(item.scheduled_date).push(item);
    } else {
      overflow.push(item);
    }
  }

  const wrap = $("plan-draft-days");
  wrap.replaceChildren();

  for (const dObj of draft.days || []) {
    const items = byDate.get(dObj.date) || [];
    const draftMins = items.reduce((a, t) => a + (Number(t.est_minutes) || 30), 0);
    const totalMins = (dObj.already_planned_mins || 0) + draftMins;
    const usable = dObj.capacity.usable_mins || 0;

    const box = document.createElement("div");
    box.className = "draft-day-box";

    const head = document.createElement("div");
    head.className = "plan-day-row-top";
    const title = document.createElement("strong");
    title.textContent = formatDayLabel(dObj.date, state.today);
    const stat = document.createElement("span");
    stat.className = `badge num${totalMins > usable ? " badge-warm" : " badge-ok"}`;
    stat.textContent = `${formatMins(totalMins)} / ${formatMins(usable)}`;
    head.append(title, stat);
    box.append(head);

    if (!items.length) {
      const p = document.createElement("p");
      p.className = "muted tiny";
      p.textContent = dObj.already_planned_mins ? "Only previously scheduled items on this day." : "Open day.";
      box.append(p);
    } else {
      for (const item of items) {
        box.append(buildDraftTaskRow(item, dates));
      }
    }
    wrap.append(box);
  }

  const ovWrap = $("plan-draft-overflow");
  const ovList = $("plan-draft-overflow-list");
  if (overflow.length > 0) {
    ovWrap.hidden = false;
    ovList.replaceChildren();
    for (const item of overflow) {
      ovList.append(buildDraftTaskRow(item, dates));
    }
  } else {
    ovWrap.hidden = true;
  }
}

function buildDraftTaskRow(item, dates) {
  const row = document.createElement("div");
  row.className = "draft-task-row";

  const left = document.createElement("div");
  const t = document.createElement("strong");
  t.textContent = item.title;
  const sub = document.createElement("div");
  sub.className = "muted tiny num";
  sub.textContent = `${TIER_LABELS[item.tier] || "Should"} · ${formatMins(item.est_minutes)}${item.time_slot && item.time_slot !== "anytime" ? ` · ${SLOT_LABELS[item.time_slot]}` : ""}`;
  left.append(t, sub);

  const sel = document.createElement("select");
  sel.className = "compact-select";
  sel.setAttribute("aria-label", `Assign day for ${item.title}`);
  for (const d of dates) {
    const o = document.createElement("option");
    o.value = d;
    o.textContent = formatShortDay(d, state.today);
    sel.append(o);
  }
  const blOpt = document.createElement("option");
  blOpt.value = "";
  blOpt.textContent = "Backlog";
  sel.append(blOpt);
  sel.value = item.scheduled_date || "";
  sel.addEventListener("change", () => {
    item.scheduled_date = sel.value;
    renderPlanStep4();
  });

  row.append(left, sel);
  return row;
}

async function runPlanStep1Next() {
  if (!state.plan.sessionId) await initOrResumePlan({ forceNew: true });
  try {
    await apiFetch(`/api/plan/sessions/${encodeURIComponent(state.plan.sessionId)}`, {
      method: "PATCH",
      body: {
        horizon_start: state.plan.horizonStart,
        horizon_days: state.plan.horizonDays,
        current_step: 2,
        state: { day_overrides: state.plan.dayOverrides },
      },
    });
    state.plan.step = 2;
    renderPlanView();
  } catch (err) {
    showToast(err.message || "Could not save horizon.");
  }
}

async function runPlanParseDump() {
  const dump = $("plan-brain-dump").value.trim();
  const blIds = Array.from(state.plan.selectedBacklogIds);
  const attachedFile = state.plan.dumpFile;
  if (!dump && !blIds.length && !attachedFile) {
    showToast("Type a few tasks, attach a photo/PDF, or select from Backlog first.");
    return;
  }
  state.plan.brainDump = dump;
  const btn = $("plan-parse-btn");
  const statusEl = $("plan-parse-status");
  btn.disabled = true;
  statusEl.textContent = attachedFile
    ? "Reading attachment and estimating durations…"
    : "Estimating durations and splitting big items…";
  try {
    let bodyPayload;
    if (attachedFile) {
      const fd = new FormData();
      if (dump) fd.append("brain_dump", dump);
      if (blIds.length) fd.append("include_backlog_ids", JSON.stringify(blIds));
      fd.append("file", attachedFile, attachedFile.name || "attachment");
      bodyPayload = fd;
    } else {
      bodyPayload = { brain_dump: dump, include_backlog_ids: blIds };
    }
    const res = await apiFetch(`/api/plan/sessions/${encodeURIComponent(state.plan.sessionId)}/parse`, {
      method: "POST",
      body: bodyPayload,
    });
    state.plan.tasks = res.tasks || [];
    state.plan.dayHints = res.day_hints || [];
    statusEl.textContent = `Drafted ${state.plan.tasks.length} item${state.plan.tasks.length === 1 ? "" : "s"}. Edit or split anything below.`;
    renderPlanStep2();
  } catch (err) {
    statusEl.textContent = "";
    showToast(err.message || "Could not unpack list.");
  } finally {
    btn.disabled = false;
  }
}

async function runPlanRealityCheck() {
  if (!state.plan.tasks.length && ($("plan-brain-dump").value.trim() || state.plan.dumpFile)) {
    await runPlanParseDump();
  }
  const btn = $("plan-to-step3-btn");
  btn.disabled = true;
  try {
    const res = await apiFetch(`/api/plan/sessions/${encodeURIComponent(state.plan.sessionId)}/reality-check`, {
      method: "POST",
      body: { tasks: state.plan.tasks, day_overrides: state.plan.dayOverrides },
    });
    state.plan.analysis = res.analysis;
    state.plan.realityNote = res.reality_note;
    state.plan.step = 3;
    renderPlanView();
  } catch (err) {
    showToast(err.message || "Could not run reality check.");
  } finally {
    btn.disabled = false;
  }
}

async function runPlanDraft() {
  const btn = $("plan-to-step4-btn");
  btn.disabled = true;
  try {
    const res = await apiFetch(`/api/plan/sessions/${encodeURIComponent(state.plan.sessionId)}/draft`, {
      method: "POST",
      body: { tasks: state.plan.tasks, day_overrides: state.plan.dayOverrides },
    });
    state.plan.draft = res.draft;
    state.plan.planNote = res.plan_note || "";
    state.plan.step = 4;
    renderPlanView();
  } catch (err) {
    showToast(err.message || "Could not draft schedule.");
  } finally {
    btn.disabled = false;
  }
}

async function runPlanApply() {
  const draft = state.plan.draft;
  if (!draft) return;
  const items = [...(draft.placed || []), ...(draft.overflow || [])];
  const btn = $("plan-apply-btn");
  btn.disabled = true;
  try {
    const res = await apiFetch(`/api/plan/sessions/${encodeURIComponent(state.plan.sessionId)}/apply`, {
      method: "POST",
      body: { tasks: items, day_overrides: state.plan.dayOverrides },
    });
    state.plan.sessionId = "";
    state.plan.tasks = [];
    state.plan.draft = null;
    state.plan.brainDump = "";
    clearPlanDumpFile();
    state.plan.selectedBacklogIds.clear();
    await loadBoard({ silent: true });
    switchTab("today");
    showToast(`Added ${res.created_count + res.updated_count} tasks to your schedule.`);
  } catch (err) {
    showToast(err.message || "Could not apply plan.");
  } finally {
    btn.disabled = false;
  }
}

// ── Tab 4: Routine & Settings ────────────────────────────────────────────────

function renderRoutineView() {
  const grid = $("presets-grid");
  if (grid) {
    grid.replaceChildren();
    for (const preset of state.presets) {
      const isActive = preset.id === state.profile?.active_preset_id;
      const card = document.createElement("div");
      card.className = `preset-card${isActive ? " active" : ""}`;

      const head = document.createElement("div");
      head.className = "preset-card-head";
      const name = document.createElement("strong");
      name.textContent = preset.name;
      const badge = document.createElement("span");
      badge.className = isActive ? "badge badge-must" : "badge";
      badge.textContent = isActive ? "Active" : `${preset.buffer_pct}% Buffer`;
      head.append(name, badge);

      const summary = document.createElement("div");
      summary.className = "muted tiny num";
      const wd = preset.weekday_mins || {};
      summary.textContent = `Mon–Fri: ${formatMins(wd["0"] ?? 240)} · Sat–Sun: ${formatMins(wd["5"] ?? 240)} · Buffer ${preset.buffer_pct}%`;

      const anc = document.createElement("div");
      anc.className = "muted tiny";
      anc.textContent = preset.anchors?.length
        ? `Fixed: ${preset.anchors.map((a) => a.title).join(", ")}`
        : "No fixed recurring blocks";

      const actions = document.createElement("div");
      actions.className = "preset-card-actions";
      if (!isActive) {
        const useBtn = document.createElement("button");
        useBtn.type = "button";
        useBtn.className = "btn btn-primary btn-sm";
        useBtn.textContent = "Switch to this";
        useBtn.addEventListener("click", async () => {
          await apiFetch(`/api/presets/${encodeURIComponent(preset.id)}/activate`, { method: "POST" });
          await loadBoard({ silent: true });
          showToast(`Switched routine to ${preset.name}.`);
        });
        actions.append(useBtn);
      }
      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "btn btn-secondary btn-sm";
      editBtn.textContent = "Edit";
      editBtn.addEventListener("click", () => openPresetDialog(preset));
      actions.append(editBtn);

      card.append(head, summary, anc, actions);
      grid.append(card);
    }
  }

  if (state.profile) {
    $("prof-buffer").value = String(state.profile.buffer_pct ?? 20);
    $("prof-timezone").value = state.profile.timezone || "";
    $("prof-tags").value = (state.profile.tags || []).join(", ");
    $("prof-notes").value = state.profile.notes || "";
  }
}

function openPresetDialog(preset = null) {
  $("preset-dialog-title").textContent = preset ? "Edit Routine" : "New Routine";
  $("pd-id").value = preset ? preset.id : "";
  $("pd-name").value = preset ? preset.name : "";
  $("pd-kind").value = preset ? preset.kind : "custom";
  $("pd-buffer").value = String(preset ? preset.buffer_pct : 20);
  const wd = preset?.weekday_mins || {};
  for (let i = 0; i < 7; i += 1) {
    const inp = $(`pd-wd-${i}`);
    if (inp) inp.value = String(wd[String(i)] ?? 240);
  }
  $("pd-anchors").value = (preset?.anchors || []).map((a) => a.title).join("\n");
  $("pd-delete-btn").hidden = !preset || state.presets.length <= 1;
  $("preset-dialog").showModal();
}

async function savePresetDialog(e) {
  e.preventDefault();
  const id = $("pd-id").value.trim();
  const weekday_mins = {};
  for (let i = 0; i < 7; i += 1) {
    weekday_mins[String(i)] = Math.max(0, Math.min(720, Number($(`pd-wd-${i}`).value) || 0));
  }
  const anchors = $("pd-anchors").value
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((title) => ({ title, days: [0, 1, 2, 3, 4], start_time: "", end_time: "", note: "" }));

  const payload = {
    name: $("pd-name").value.trim(),
    kind: $("pd-kind").value,
    buffer_pct: Math.max(0, Math.min(50, Number($("pd-buffer").value) || 20)),
    weekday_mins,
    anchors,
  };
  try {
    if (id) {
      await apiFetch(`/api/presets/${encodeURIComponent(id)}`, { method: "PATCH", body: payload });
    } else {
      await apiFetch("/api/presets", { method: "POST", body: { ...payload, activate: true } });
    }
    $("preset-dialog").close();
    await loadBoard({ silent: true });
    showToast("Routine saved.");
  } catch (err) {
    showToast(err.message || "Could not save routine.");
  }
}

async function saveProfileForm(e) {
  e.preventDefault();
  const tags = $("prof-tags").value
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  try {
    await apiFetch("/api/profile", {
      method: "PATCH",
      body: {
        buffer_pct: Math.max(0, Math.min(50, Number($("prof-buffer").value) || 20)),
        timezone: $("prof-timezone").value.trim(),
        tags,
        notes: $("prof-notes").value.trim(),
      },
    });
    await loadBoard({ silent: true });
    showToast("Preferences saved.");
  } catch (err) {
    showToast(err.message || "Could not save preferences.");
  }
}

// ── Group A Resizable Left AI Advisor Split-Pane ─────────────────────────────

function isMobileViewport() {
  return window.matchMedia("(max-width: 960px)").matches;
}

function clampAdvisorWidth(px) {
  const W = window.innerWidth || 1440;
  const maxW = Math.max(460, Math.min(Math.floor(0.72 * W), W - 360));
  return Math.max(340, Math.min(maxW, Math.round(px)));
}

function applyAdvisorWidth(px) {
  const layout = $("workspace-layout");
  if (!layout) return;
  if (px) {
    layout.style.setProperty("--advisor-width", `${clampAdvisorWidth(px)}px`);
  } else {
    layout.style.removeProperty("--advisor-width");
  }
}

function setAdvisorOpen(open, { persist = true } = {}) {
  state.advisorOpen = Boolean(open);
  const layout = $("workspace-layout");
  const scrim = $("advisor-scrim");
  const btn = $("toggle-advisor-btn");
  if (layout) layout.classList.toggle("advisor-collapsed", !state.advisorOpen);
  if (scrim) scrim.hidden = !(state.advisorOpen && isMobileViewport());
  if (btn) {
    btn.setAttribute("aria-expanded", String(state.advisorOpen));
    btn.setAttribute("aria-label", state.advisorOpen ? "Close AI Advisor" : "Open AI Advisor");
    btn.title = state.advisorOpen ? "Close AI Advisor (Ctrl/⌘+. or A)" : "AI Advisor (Ctrl/⌘+. or A)";
  }
  if (persist && !isMobileViewport()) {
    try {
      localStorage.setItem(`${STORAGE_PREFIX}advisorOpen`, state.advisorOpen ? "1" : "0");
    } catch {
      // Ignore storage errors
    }
  }
  if (state.advisorOpen) {
    ensureAdvisorThreadsLoaded();
  }
}

function wireAdvisorResizer() {
  const resizer = $("advisor-resizer");
  const layout = $("workspace-layout");
  if (!resizer || !layout) return;

  try {
    const savedW = Number(localStorage.getItem(`${STORAGE_PREFIX}advisorWidthPx`));
    if (savedW >= 340) applyAdvisorWidth(savedW);
  } catch {
    // Ignore storage errors
  }

  let activePointerId = null;
  const endDrag = () => {
    if (activePointerId === null) return;
    activePointerId = null;
    resizer.classList.remove("dragging");
  };

  resizer.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || isMobileViewport()) return;
    activePointerId = e.pointerId;
    resizer.setPointerCapture(e.pointerId);
    resizer.classList.add("dragging");
  });
  resizer.addEventListener("pointermove", (e) => {
    if (e.pointerId !== activePointerId) return;
    const width = clampAdvisorWidth(e.clientX);
    applyAdvisorWidth(width);
    try {
      localStorage.setItem(`${STORAGE_PREFIX}advisorWidthPx`, String(width));
    } catch {
      // Ignore
    }
  });
  resizer.addEventListener("pointerup", endDrag);
  resizer.addEventListener("pointercancel", endDrag);
  resizer.addEventListener("dblclick", () => {
    applyAdvisorWidth(0);
    try {
      localStorage.removeItem(`${STORAGE_PREFIX}advisorWidthPx`);
    } catch {
      // Ignore
    }
  });
  resizer.addEventListener("keydown", (e) => {
    const current = $("advisor-pane").getBoundingClientRect().width;
    let next = null;
    if (e.key === "ArrowLeft") next = current - 24;
    else if (e.key === "ArrowRight") next = current + 24;
    else if (e.key === "Home") next = 340;
    else if (e.key === "End") next = 640;
    if (next !== null) {
      e.preventDefault();
      const clamped = clampAdvisorWidth(next);
      applyAdvisorWidth(clamped);
      try {
        localStorage.setItem(`${STORAGE_PREFIX}advisorWidthPx`, String(clamped));
      } catch {
        // Ignore
      }
    }
  });
}

// ── Zero-Leak Streaming Proposals & Advisor Chat ─────────────────────────────

function sanitizeStreamingProposals(rawText, fenceTag = PROPOSAL_FENCE, { isFinal = false } = {}) {
  let text = String(rawText || "");
  let buildingProposal = false;
  const completeRe = new RegExp("```" + fenceTag + "[ \\t]*(?:\\r?\\n|(?=\\{))[\\s\\S]*?```", "gi");
  text = text.replace(completeRe, "");

  const openRe = new RegExp("```" + fenceTag + "\\b[\\s\\S]*$", "i");
  if (openRe.test(text)) {
    if (isFinal) {
      const m = text.match(openRe);
      text = text.replace(openRe, "");
      return { cleanText: text.trim(), buildingProposal: false, malformed: m ? m[0] : "" };
    }
    text = text.replace(openRe, "");
    buildingProposal = true;
  } else if (!isFinal) {
    const target = "```" + fenceTag;
    const maxCheck = Math.min(text.length, target.length - 1);
    for (let len = maxCheck; len >= 1; len -= 1) {
      const tail = text.slice(-len).toLowerCase();
      if (target.toLowerCase().startsWith(tail)) {
        text = text.slice(0, -len);
        if (len >= 4) buildingProposal = true;
        break;
      }
    }
  }
  return { cleanText: text.trim(), buildingProposal, malformed: "" };
}

async function ensureAdvisorThreadsLoaded() {
  if (_advisorThreadsInFlight) return _advisorThreadsInFlight;
  _advisorThreadsInFlight = (async () => {
    try {
      const res = await apiFetch("/api/advisor/threads");
      state.advisorThreads = res.threads || [];
      if (!state.advisorThreads.length) {
        const created = await apiFetch("/api/advisor/threads", {
          method: "POST",
          body: { title: "New planning chat" },
        });
        state.advisorThreads = [created.thread];
        state.activeThreadId = created.thread.id;
        renderAdvisorThread(created.thread);
      } else {
        if (!state.activeThreadId || !state.advisorThreads.some((t) => t.id === state.activeThreadId)) {
          state.activeThreadId = state.advisorThreads[0].id;
        }
        await loadAdvisorThread(state.activeThreadId);
      }
      renderAdvisorThreadSelector();
    } catch (err) {
      showToast(err.message || "Could not load Advisor.");
    } finally {
      _advisorThreadsInFlight = null;
    }
  })();
  return _advisorThreadsInFlight;
}

async function loadAdvisorThread(threadId) {
  const res = await apiFetch(`/api/advisor/threads/${encodeURIComponent(threadId)}`);
  state.activeThreadId = threadId;
  renderAdvisorThread(res.thread);
  renderAdvisorThreadSelector();
}

function renderAdvisorThreadSelector() {
  const bar = $("advisor-thread-bar");
  const sel = $("chat-thread-select");
  const delBtn = $("chat-delete-thread-btn");
  if (!bar || !sel || !delBtn) return;

  sel.replaceChildren();
  for (const th of state.advisorThreads) {
    const opt = document.createElement("option");
    opt.value = th.id;
    opt.textContent = th.title || "Planning chat";
    sel.append(opt);
  }
  sel.value = state.activeThreadId;
  bar.hidden = state.advisorThreads.length <= 1;
  delBtn.hidden = state.advisorThreads.length <= 1;
}

function renderAdvisorPromptChips() {
  const wrap = $("advisor-prompts");
  if (!wrap) return;
  wrap.replaceChildren();
  const prompts = [
    "Help me figure out a realistic plan for today and tomorrow",
    "Today feels too packed — rebalance the next 3 days",
    "Help me fit in something fun without falling behind",
    "Break my biggest task into 20–30 min pieces",
  ];
  for (const text of prompts) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "prompt-chip";
    btn.textContent = text;
    btn.addEventListener("click", () => sendAdvisorMessage(text));
    wrap.append(btn);
  }
}

function renderAdvisorThread(thread) {
  const wrap = $("advisor-messages");
  wrap.replaceChildren();
  const msgs = thread.messages || [];
  const propsByMsg = new Map();
  for (const p of thread.proposals || []) {
    if (!propsByMsg.has(p.message_id)) propsByMsg.set(p.message_id, []);
    propsByMsg.get(p.message_id).push(p);
  }

  if (!msgs.length) {
    const empty = document.createElement("div");
    empty.className = "muted tiny";
    empty.textContent = "Tell me what you need or want to get done, how much energy you have, or what ran late — I'll draft 1-click updates you can apply or dismiss.";
    wrap.append(empty);
  }

  for (const msg of msgs) {
    const el = buildMessageElement(msg, propsByMsg.get(msg.id) || []);
    wrap.append(el);
  }
  renderAdvisorPromptChips();
  wrap.scrollTop = wrap.scrollHeight;
}

function buildMessageElement(msg, proposals = []) {
  const wrap = document.createElement("div");
  wrap.className = `chat-msg chat-msg-${msg.role}`;

  const bubble = document.createElement("div");
  bubble.className = "chat-bubble";

  if (msg.role === "user") {
    bubble.textContent = msg.content;
    wrap.append(bubble);
    return wrap;
  }

  const md = document.createElement("div");
  md.className = "chat-markdown";
  const { cleanText, malformed } = sanitizeStreamingProposals(msg.content || "", PROPOSAL_FENCE, { isFinal: true });
  renderMarkdown(md, cleanText || (proposals.length ? "Here is a proposed schedule update:" : ""));
  bubble.append(md);

  if (malformed) {
    const det = document.createElement("details");
    det.className = "proposal-malformed";
    const sum = document.createElement("summary");
    sum.className = "tiny muted";
    sum.textContent = "Unparsed proposal block";
    const pre = document.createElement("pre");
    pre.textContent = malformed;
    det.append(sum, pre);
    bubble.append(det);
  }

  const footer = document.createElement("div");
  footer.className = "chat-msg-footer";
  const modelSpan = document.createElement("span");
  modelSpan.textContent = msg.model ? msg.model : "";
  const actions = document.createElement("div");
  actions.className = "chat-msg-actions";
  const copyBtn = document.createElement("button");
  copyBtn.type = "button";
  copyBtn.className = "chat-action-btn";
  copyBtn.textContent = "Copy";
  copyBtn.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(cleanText);
      copyBtn.textContent = "Copied ✓";
      window.setTimeout(() => {
        copyBtn.textContent = "Copy";
      }, 1500);
    } catch {
      // Ignore clipboard failure
    }
  });
  actions.append(copyBtn);
  footer.append(modelSpan, actions);
  bubble.append(footer);
  wrap.append(bubble);

  if (proposals.length > 0) {
    const pendingProps = proposals.filter((p) => p.status === "pending");
    if (pendingProps.length > 1) {
      const batch = document.createElement("div");
      batch.className = "proposal-batch-bar";
      const applyAll = document.createElement("button");
      applyAll.type = "button";
      applyAll.className = "btn btn-primary btn-sm";
      applyAll.textContent = `Apply All (${pendingProps.length})`;
      applyAll.addEventListener("click", async () => {
        for (const p of pendingProps) {
          await applyProposalById(p.id);
        }
      });
      const dismissAll = document.createElement("button");
      dismissAll.type = "button";
      dismissAll.className = "btn btn-ghost btn-sm";
      dismissAll.textContent = "Dismiss All";
      dismissAll.addEventListener("click", async () => {
        for (const p of pendingProps) {
          await dismissProposalById(p.id);
        }
      });
      batch.append(applyAll, dismissAll);
      wrap.append(batch);
    }
    for (const p of proposals) {
      wrap.append(buildProposalCard(p));
    }
  }
  return wrap;
}

function summarizeProposalPreview(prop) {
  const payload = prop.payload || {};
  const items = [];
  if (prop.action_type === "add_tasks") {
    for (const t of (payload.tasks || []).slice(0, 6)) {
      items.push(`${t.title} (${formatMins(t.est_minutes || 30)}${t.scheduled_date ? ` · ${formatShortDay(t.scheduled_date, state.today)}` : " · Backlog"})`);
    }
  } else if (prop.action_type === "break_down_task") {
    for (const ch of (payload.chunks || []).slice(0, 6)) {
      items.push(`${ch.title} (${formatMins(ch.est_minutes || 30)}${ch.scheduled_date ? ` · ${formatShortDay(ch.scheduled_date, state.today)}` : ""})`);
    }
  } else if (prop.action_type === "rebalance_days") {
    for (const mv of (payload.moves || []).slice(0, 6)) {
      const target = mv.scheduled_date ? formatShortDay(mv.scheduled_date, state.today) : "Backlog";
      items.push(`${mv.task_title || mv.task_id} → ${target}`);
    }
  } else if (prop.action_type === "update_day_capacity") {
    for (const d of (payload.days || []).slice(0, 5)) {
      const minsTxt = d.available_mins !== undefined ? formatMins(d.available_mins) : "";
      items.push(`${formatShortDay(d.date, state.today)}: ${[minsTxt, d.energy, d.note].filter(Boolean).join(" · ")}`);
    }
  } else if (prop.action_type === "park_to_backlog") {
    for (const t of (payload.tasks || payload.task_ids || []).slice(0, 6)) {
      items.push(typeof t === "string" ? t : (t.task_title || t.title || t.task_id));
    }
  }
  return items;
}

function buildProposalCard(prop) {
  const card = document.createElement("div");
  card.className = `proposal-card${prop.status === "applied" ? " proposal-applied" : ""}${prop.status === "dismissed" ? " proposal-dismissed" : ""}`;

  const head = document.createElement("div");
  head.className = "proposal-head";
  const title = document.createElement("strong");
  title.textContent = prop.title || "Schedule update";
  const statusBadge = document.createElement("span");
  statusBadge.className = prop.status === "applied" ? "badge badge-ok" : "badge";
  statusBadge.textContent = prop.status === "applied" ? "Applied" : prop.status === "dismissed" ? "Dismissed" : "Proposed";
  head.append(title, statusBadge);
  card.append(head);

  if (prop.summary) {
    const sum = document.createElement("p");
    sum.className = "tiny muted";
    sum.textContent = prop.summary;
    card.append(sum);
  }

  const previews = summarizeProposalPreview(prop);
  if (previews.length) {
    const ul = document.createElement("ul");
    ul.className = "proposal-preview-list";
    for (const line of previews) {
      const li = document.createElement("li");
      li.textContent = line;
      ul.append(li);
    }
    card.append(ul);
  }

  if (prop.status === "pending") {
    const actions = document.createElement("div");
    actions.className = "proposal-actions";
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
    actions.append(applyBtn, dismissBtn);
    card.append(actions);
  }
  return card;
}

async function applyProposalById(proposalId) {
  try {
    await apiFetch(`/api/advisor/proposals/${encodeURIComponent(proposalId)}/apply`, { method: "POST" });
    await Promise.all([loadBoard({ silent: true }), loadAdvisorThread(state.activeThreadId)]);
    showToast("Schedule updated.");
  } catch (err) {
    showToast(err.message || "Could not apply proposal.");
  }
}

async function dismissProposalById(proposalId) {
  try {
    await apiFetch(`/api/advisor/proposals/${encodeURIComponent(proposalId)}/dismiss`, { method: "POST" });
    await loadAdvisorThread(state.activeThreadId);
  } catch (err) {
    showToast(err.message || "Could not dismiss proposal.");
  }
}

async function openAdvisorWithPrompt(promptText) {
  setAdvisorOpen(true);
  await ensureAdvisorThreadsLoaded();
  await sendAdvisorMessage(promptText);
}

async function sendAdvisorMessage(rawMessage) {
  const message = String(rawMessage || "").trim();
  if (!message || state.advisorRunning) return;
  await ensureAdvisorThreadsLoaded();
  if (!state.activeThreadId) return;

  state.advisorRunning = true;
  $("advisor-send-btn").disabled = true;
  $("advisor-cancel-btn").hidden = false;

  const wrap = $("advisor-messages");
  // User bubble
  wrap.append(buildMessageElement({ role: "user", content: message }));

  // Live assistant bubble (single DOM node updated at 65ms throttle)
  const liveMsg = document.createElement("div");
  liveMsg.className = "chat-msg chat-msg-assistant";
  const bubble = document.createElement("div");
  bubble.className = "chat-bubble";

  const activity = document.createElement("div");
  activity.className = "chat-live-activity";
  const actLabel = document.createElement("span");
  actLabel.textContent = "Thinking through your schedule…";
  const actTimer = document.createElement("span");
  actTimer.className = "num";
  actTimer.textContent = "0s";
  activity.append(actLabel, actTimer);

  const md = document.createElement("div");
  md.className = "chat-markdown";

  const pendingProp = document.createElement("div");
  pendingProp.className = "proposal-card proposal-pending";
  pendingProp.textContent = "Drafting schedule update…";
  pendingProp.hidden = true;

  bubble.append(activity, md);
  liveMsg.append(bubble, pendingProp);
  wrap.append(liveMsg);

  let userScrolledUp = false;
  const onUserScroll = () => {
    userScrolledUp = true;
  };
  wrap.addEventListener("wheel", onUserScroll, { passive: true });
  wrap.addEventListener("touchmove", onUserScroll, { passive: true });
  wrap.scrollTop = wrap.scrollHeight;

  const startedAt = Date.now();
  const secInterval = window.setInterval(() => {
    actTimer.textContent = `${Math.floor((Date.now() - startedAt) / 1000)}s`;
  }, 500);

  let latestRaw = "";
  let renderPending = false;
  let lastRenderAt = 0;

  const flushLiveRender = () => {
    renderPending = false;
    lastRenderAt = Date.now();
    const { cleanText, buildingProposal } = sanitizeStreamingProposals(latestRaw, PROPOSAL_FENCE, { isFinal: false });
    if (cleanText) {
      activity.hidden = true;
      renderMarkdown(md, cleanText);
    }
    if (buildingProposal) {
      pendingProp.hidden = false;
    } else {
      pendingProp.hidden = true;
    }
    if (!userScrolledUp) {
      wrap.scrollTop = wrap.scrollHeight;
    }
  };

  const scheduleLiveRender = () => {
    if (renderPending) return;
    const wait = Math.max(0, 65 - (Date.now() - lastRenderAt));
    renderPending = true;
    window.setTimeout(flushLiveRender, wait);
  };

  const controller = new AbortController();
  state.advisorAbortController = controller;

  try {
    const headers = { "Content-Type": "application/json" };
    const tz = browserTimezone();
    if (tz) headers["X-Timezone"] = tz;

    const resp = await fetch(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}/messages`, {
      method: "POST",
      credentials: "same-origin",
      headers,
      body: JSON.stringify({ message, active_tab: state.activeTab }),
      signal: controller.signal,
    });
    if (!resp.ok || !resp.body) {
      const errBody = await resp.json().catch(() => ({}));
      throw new Error(errBody.detail || `Advisor error (${resp.status})`);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const parts = buf.split("\n\n");
      buf = parts.pop() || "";
      for (const block of parts) {
        const line = block.split("\n").find((l) => l.startsWith("data: "));
        if (!line) continue;
        let ev = null;
        try {
          ev = JSON.parse(line.slice(6));
        } catch {
          continue;
        }
        if (ev.type === "delta") {
          latestRaw = ev.content || "";
          scheduleLiveRender();
        } else if (ev.type === "step" && ev.step?.label) {
          actLabel.textContent = ev.step.label;
        } else if (ev.type === "proposal_building") {
          pendingProp.hidden = !ev.building;
        } else if (ev.type === "done") {
          await loadAdvisorThread(state.activeThreadId);
        } else if (ev.type === "cancelled") {
          activity.hidden = true;
          pendingProp.hidden = true;
          if (ev.content) renderMarkdown(md, ev.content);
        } else if (ev.type === "error") {
          activity.hidden = true;
          pendingProp.hidden = true;
          renderMarkdown(md, `**Advisor error:** ${ev.error || "Unknown error"}`);
        }
      }
    }
  } catch (err) {
    if (err.name !== "AbortError") {
      activity.hidden = true;
      pendingProp.hidden = true;
      renderMarkdown(md, `**Could not reach Advisor:** ${err.message || "Network error"}`);
    }
  } finally {
    window.clearInterval(secInterval);
    wrap.removeEventListener("wheel", onUserScroll);
    wrap.removeEventListener("touchmove", onUserScroll);
    state.advisorRunning = false;
    state.advisorAbortController = null;
    $("advisor-send-btn").disabled = false;
    $("advisor-cancel-btn").hidden = true;
  }
}

// ── Wiring Events & Keyboard Shortcuts ───────────────────────────────────────

function wireEvents() {
  wirePopoverFallbacks();
  setupDialogBackdrops();
  wireAdvisorResizer();

  // Auth buttons
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      await apiFetch("/api/auth/dev", { method: "POST" });
      await bootstrapSession();
    } catch (err) {
      showAuthGate(err.message || "Dev login failed.");
    }
  });
  $("suite-logout-btn").addEventListener("click", () => {
    closePopoverSafe($("suite-switcher-popover"));
    handleSignOut();
  });

  // Keyboard shortcuts dialog
  $("suite-shortcuts-btn").addEventListener("click", () => {
    closePopoverSafe($("suite-switcher-popover"));
    $("shortcuts-dialog").showModal();
  });
  $("shortcuts-dialog-close").addEventListener("click", () => $("shortcuts-dialog").close("cancel"));

  // Topbar & Drawer Actions
  $("toggle-advisor-btn").addEventListener("click", () => setAdvisorOpen(!state.advisorOpen));
  $("chat-close-btn").addEventListener("click", () => setAdvisorOpen(false));
  $("advisor-scrim").addEventListener("click", () => setAdvisorOpen(false));

  // Tabs
  for (const btn of document.querySelectorAll(".tab-btn")) {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  }
  window.addEventListener("hashchange", () => {
    readHash({ resetDefaults: true });
    switchTab(state.activeTab, { updateHash: false });
    renderDaysView();
  });

  // Offline Sync
  $("offline-sync-btn").addEventListener("click", () => flushOfflineQueue());
  window.addEventListener("online", () => flushOfflineQueue());
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && state.user) {
      flushOfflineQueue();
    }
  });

  // Today View Controls
  $("carryover-all-today-btn").addEventListener("click", () => {
    performRollover(state.carryover.map((t) => t.id), "today");
  });
  $("carryover-rebalance-btn").addEventListener("click", () => {
    openAdvisorWithPrompt("I have unfinished items from earlier days. Help me decide what belongs Today and move the rest so Today stays realistic.");
  });
  $("today-adjust-btn").addEventListener("click", () => {
    const todayObj = state.todayDay || state.days.find((d) => d.date === state.today);
    if (todayObj) openDayDialog(todayObj);
  });
  $("today-rebalance-btn").addEventListener("click", () => {
    openAdvisorWithPrompt("Today is over my usable time budget. Suggest which tasks to move to tomorrow or Backlog so today fits comfortably.");
  });
  $("today-start-plan-btn").addEventListener("click", () => switchTab("plan"));
  $("today-open-days-btn").addEventListener("click", () => switchTab("days"));

  // Quick-Add
  $("today-quick-add-form").addEventListener("submit", createQuickTask);
  for (const chip of document.querySelectorAll("[data-qa-mins]")) {
    chip.addEventListener("click", () => {
      state.quickAddMins = Number(chip.dataset.qaMins);
      for (const c of document.querySelectorAll("[data-qa-mins]")) {
        c.classList.toggle("active", c === chip);
      }
    });
  }
  for (const chip of document.querySelectorAll("[data-qa-tier]")) {
    chip.addEventListener("click", () => {
      state.quickAddTier = chip.dataset.qaTier;
      for (const c of document.querySelectorAll("[data-qa-tier]")) {
        c.classList.toggle("active", c === chip);
      }
    });
  }

  // Days Board Controls
  for (const btn of document.querySelectorAll("[data-board-span]")) {
    btn.addEventListener("click", () => {
      state.boardSpan = Number(btn.dataset.boardSpan);
      syncHash();
      loadBoard({ silent: true });
    });
  }
  $("board-prev-btn").addEventListener("click", () => {
    state.boardStart = addDaysIso(state.boardStart || state.today, -state.boardSpan);
    loadBoard({ silent: true });
  });
  $("board-today-btn").addEventListener("click", () => {
    state.boardStart = state.today;
    state.mobileSelectedDate = state.today;
    loadBoard({ silent: true });
  });
  $("board-next-btn").addEventListener("click", () => {
    state.boardStart = addDaysIso(state.boardStart || state.today, state.boardSpan);
    loadBoard({ silent: true });
  });
  $("board-toggle-backlog-btn").addEventListener("click", () => {
    state.backlogOpen = !state.backlogOpen;
    renderDaysView();
  });
  $("board-add-task-btn").addEventListener("click", () => openTaskDialog(null, state.today));
  $("backlog-quick-add-btn").addEventListener("click", () => openTaskDialog(null, ""));

  // Guided Plan Controls
  $("plan-reset-btn").addEventListener("click", () => initOrResumePlan({ forceNew: true }));
  for (const pill of document.querySelectorAll("[data-plan-step]")) {
    pill.addEventListener("click", () => {
      const target = Number(pill.dataset.planStep);
      if (target <= state.plan.step || (target === 2 && state.plan.sessionId)) {
        state.plan.step = target;
        renderPlanView();
      }
    });
  }
  for (const btn of document.querySelectorAll("[data-horizon-days]")) {
    btn.addEventListener("click", () => {
      state.plan.horizonDays = Number(btn.dataset.horizonDays);
      renderPlanStep1();
    });
  }
  $("plan-start-date").addEventListener("change", (e) => {
    if (e.target.value) {
      state.plan.horizonStart = e.target.value;
      renderPlanStep1();
    }
  });
  $("plan-to-step2-btn").addEventListener("click", runPlanStep1Next);
  $("plan-back-step1-btn").addEventListener("click", () => {
    state.plan.step = 1;
    renderPlanView();
  });
  for (const chip of document.querySelectorAll("[data-dump-prompt]")) {
    chip.addEventListener("click", () => {
      const ta = $("plan-brain-dump");
      const prefix = ta.value.trim() ? `${ta.value.trim()}\n` : "";
      ta.value = prefix + chip.dataset.dumpPrompt;
      state.plan.brainDump = ta.value;
      ta.focus();
    });
  }
  $("plan-brain-dump").addEventListener("input", (e) => {
    state.plan.brainDump = e.target.value;
  });
  $("plan-dump-pick-btn").addEventListener("click", () => $("plan-dump-file").click());
  $("plan-dump-file").addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    if (f) setPlanDumpFile(f);
  });
  const planDropzone = $("plan-dump-dropzone");
  planDropzone.addEventListener("dragover", (e) => {
    if (e.dataTransfer?.types && Array.from(e.dataTransfer.types).includes("Files")) {
      e.preventDefault();
      planDropzone.classList.add("is-dragover");
    }
  });
  planDropzone.addEventListener("dragleave", (e) => {
    if (!planDropzone.contains(e.relatedTarget)) {
      planDropzone.classList.remove("is-dragover");
    }
  });
  planDropzone.addEventListener("drop", (e) => {
    planDropzone.classList.remove("is-dragover");
    const f = e.dataTransfer?.files?.[0];
    if (f) {
      e.preventDefault();
      setPlanDumpFile(f);
    }
  });
  $("plan-parse-btn").addEventListener("click", runPlanParseDump);
  $("plan-add-manual-candidate-btn").addEventListener("click", () => {
    state.plan.tasks.push({
      draft_id: `m_${Date.now()}`,
      title: "",
      tier: "should",
      tag: "",
      effort: "medium",
      est_minutes: 30,
      due_date: "",
      preferred_date: "",
      preferred_slot: "anytime",
      estimate_note: "",
      split_suggestion: [],
      included: true,
      source: "manual",
    });
    renderPlanStep2();
  });
  $("plan-to-step3-btn").addEventListener("click", runPlanRealityCheck);
  $("plan-back-step2-btn").addEventListener("click", () => {
    state.plan.step = 2;
    renderPlanView();
  });
  $("plan-to-step4-btn").addEventListener("click", runPlanDraft);
  $("plan-repack-btn").addEventListener("click", runPlanDraft);
  $("plan-back-step3-btn").addEventListener("click", () => {
    state.plan.step = 3;
    renderPlanView();
  });
  $("plan-apply-btn").addEventListener("click", runPlanApply);

  // Routine & Profile
  $("preset-new-btn").addEventListener("click", () => openPresetDialog(null));
  $("profile-form").addEventListener("submit", saveProfileForm);

  // Task Modal
  $("task-dialog-form").addEventListener("submit", saveTaskDialog);
  $("task-dialog-close").addEventListener("click", () => $("task-dialog").close());
  $("td-cancel-btn").addEventListener("click", () => $("task-dialog").close());
  $("task-dialog").addEventListener("close", () => {
    clearTaskAutofillFile();
  });
  $("td-mode-autofill").addEventListener("click", () => setTaskDialogMode("autofill", { focusField: true }));
  $("td-mode-manual").addEventListener("click", () => setTaskDialogMode("manual", { focusField: true }));
  $("td-af-extract-btn").addEventListener("click", runTaskAutofillExtract);
  $("td-af-text").addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      if (e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      runTaskAutofillExtract();
    }
  });
  $("td-af-pick-btn").addEventListener("click", () => $("td-af-file").click());
  $("td-af-file").addEventListener("change", (e) => {
    const f = e.target.files?.[0];
    if (f) setTaskAutofillFile(f);
  });
  const tdDropzone = $("td-af-dropzone");
  tdDropzone.addEventListener("dragover", (e) => {
    if (e.dataTransfer?.types && Array.from(e.dataTransfer.types).includes("Files")) {
      e.preventDefault();
      tdDropzone.classList.add("is-dragover");
    }
  });
  tdDropzone.addEventListener("dragleave", (e) => {
    if (!tdDropzone.contains(e.relatedTarget)) {
      tdDropzone.classList.remove("is-dragover");
    }
  });
  tdDropzone.addEventListener("drop", (e) => {
    tdDropzone.classList.remove("is-dragover");
    const f = e.dataTransfer?.files?.[0];
    if (f) {
      e.preventDefault();
      setTaskAutofillFile(f);
    }
  });
  $("td-delete-btn").addEventListener("click", () => {
    const id = $("td-id").value;
    const task = allLoadedTasks().get(id);
    $("task-dialog").close();
    if (task) scheduleTaskDelete(task);
  });
  $("td-split-ai-btn").addEventListener("click", () => {
    const id = $("td-id").value;
    const task = allLoadedTasks().get(id);
    $("task-dialog").close();
    if (task) {
      openAdvisorWithPrompt(`Break "${task.title}" (${task.est_minutes}m) into 2-4 concrete 20-45 minute chunks across the next few days.`);
    }
  });

  // Move Modal
  $("move-dialog-close").addEventListener("click", () => $("move-dialog").close());
  $("move-cancel-btn").addEventListener("click", () => $("move-dialog").close());
  $("move-backlog-btn").addEventListener("click", async () => {
    const task = allLoadedTasks().get(state.movingTaskId);
    $("move-dialog").close();
    if (task) await moveTaskToDate(task, "", "anytime");
  });
  $("move-custom-date-btn").addEventListener("click", async () => {
    const task = allLoadedTasks().get(state.movingTaskId);
    const d = $("move-custom-date").value;
    const slot = $("move-slot-select").value;
    $("move-dialog").close();
    if (task && d) await moveTaskToDate(task, d, slot);
  });

  // Day Adjust Modal
  $("day-dialog-form").addEventListener("submit", saveDayDialog);
  $("day-dialog-close").addEventListener("click", () => $("day-dialog").close());
  $("dd-cancel-btn").addEventListener("click", () => $("day-dialog").close());
  for (const chip of document.querySelectorAll("[data-dd-mins]")) {
    chip.addEventListener("click", () => {
      const m = Number(chip.dataset.ddMins);
      $("dd-mins-input").value = String(m);
      highlightDayMinsChip(m);
    });
  }
  $("dd-mins-input").addEventListener("input", (e) => highlightDayMinsChip(Number(e.target.value)));
  $("dd-reset-btn").addEventListener("click", async () => {
    const dateIso = $("dd-date").value;
    try {
      await apiFetch(`/api/days/${encodeURIComponent(dateIso)}`, {
        method: "PUT",
        body: { clear_available_mins: true, energy: "normal" },
      });
      $("day-dialog").close();
      await loadBoard({ silent: true });
      showToast("Reset day to routine default.");
    } catch (err) {
      showToast(err.message || "Could not reset day.");
    }
  });

  // Preset Modal
  $("preset-dialog-form").addEventListener("submit", savePresetDialog);
  $("preset-dialog-close").addEventListener("click", () => $("preset-dialog").close());
  $("pd-cancel-btn").addEventListener("click", () => $("preset-dialog").close());
  $("pd-delete-btn").addEventListener("click", async () => {
    const id = $("pd-id").value;
    $("preset-dialog").close();
    const ok = await askConfirm({
      title: "Delete routine preset?",
      message: "Your scheduled tasks will stay intact.",
      okLabel: "Delete",
    });
    if (!ok) return;
    try {
      await apiFetch(`/api/presets/${encodeURIComponent(id)}`, { method: "DELETE" });
      await loadBoard({ silent: true });
      showToast("Routine deleted.");
    } catch (err) {
      showToast(err.message || "Could not delete routine.");
    }
  });

  // Advisor Controls & IME-Safe Composer
  $("advisor-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const input = $("advisor-input");
    const msg = input.value.trim();
    if (!msg) return;
    input.value = "";
    if (!CSS.supports("field-sizing", "content")) input.style.height = "auto";
    sendAdvisorMessage(msg);
  });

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

  $("advisor-cancel-btn").addEventListener("click", async () => {
    if (state.advisorAbortController) state.advisorAbortController.abort();
    if (state.activeThreadId) {
      apiFetch(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}/cancel`, { method: "POST" }).catch(() => {});
    }
  });
  $("chat-reset-btn").addEventListener("click", async () => {
    try {
      const created = await apiFetch("/api/advisor/threads", {
        method: "POST",
        body: { title: "New planning chat" },
      });
      state.advisorThreads.unshift(created.thread);
      state.activeThreadId = created.thread.id;
      renderAdvisorThread(created.thread);
      renderAdvisorThreadSelector();
    } catch (err) {
      showToast(err.message || "Could not start new chat.");
    }
  });
  $("chat-thread-select").addEventListener("change", (e) => {
    if (e.target.value) loadAdvisorThread(e.target.value);
  });
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    const ok = await askConfirm({
      title: "Delete chat thread?",
      message: "This removes the conversation history (your schedule tasks are untouched).",
      okLabel: "Delete",
    });
    if (!ok) return;
    await apiFetch(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}`, { method: "DELETE" });
    state.activeThreadId = "";
    await ensureAdvisorThreadsLoaded();
  });

  // Toast pause/resume & undo button
  const toast = $("undo-toast");
  toast.addEventListener("mouseenter", () => {
    state.toastPaused = true;
    clearToastTimer();
  });
  toast.addEventListener("mouseleave", () => {
    state.toastPaused = false;
    if (toast.matches(":popover-open")) scheduleToastHide(2400);
  });
  toast.addEventListener("focusin", () => {
    state.toastPaused = true;
    clearToastTimer();
  });
  toast.addEventListener("focusout", () => {
    state.toastPaused = false;
    if (toast.matches(":popover-open")) scheduleToastHide(2400);
  });
  $("toast-undo-btn").addEventListener("click", () => {
    if (state.toastUndoHandler) state.toastUndoHandler();
  });
  $("toast-close-btn").addEventListener("click", () => dismissToast());

  // Clipboard image/PDF paste for Task Autofill & Guided Plan Step 2
  document.addEventListener("paste", (e) => {
    if ($("app-shell")?.hidden) return;
    const taskDialog = $("task-dialog");
    if (taskDialog?.open && state.taskDialogMode === "autofill") {
      const file = extractPastedMediaFile(e.clipboardData);
      if (file) {
        e.preventDefault();
        setTaskAutofillFile(file);
      }
      return;
    }
    if (!document.querySelector("dialog:modal") && state.activeTab === "plan" && state.plan.step === 2) {
      const file = extractPastedMediaFile(e.clipboardData);
      if (file) {
        e.preventDefault();
        setPlanDumpFile(file);
      }
    }
  });

  // Global Keyboard Shortcuts
  document.addEventListener("keydown", (e) => {
    if ($("app-shell")?.hidden) return;
    const tag = (document.activeElement?.tagName || "").toLowerCase();
    const inEditable = tag === "input" || tag === "textarea" || tag === "select" || document.activeElement?.isContentEditable;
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
    if (inEditable || e.metaKey || e.ctrlKey || e.altKey) return;

    if (e.key === "a") {
      e.preventDefault();
      setAdvisorOpen(!state.advisorOpen);
    } else if (e.key === "1") {
      switchTab("today");
    } else if (e.key === "2") {
      switchTab("days");
    } else if (e.key === "3") {
      switchTab("plan");
    } else if (e.key === "4") {
      switchTab("routine");
    } else if (e.key === "n") {
      e.preventDefault();
      if (state.activeTab === "today") {
        $("quick-add-title").focus();
      } else {
        openTaskDialog(null, state.today);
      }
    } else if (e.key === "p") {
      e.preventDefault();
      switchTab("plan");
    } else if (e.key === "?") {
      e.preventDefault();
      closePopoverSafe($("suite-switcher-popover"));
      shortcutsDialog?.showModal();
    }
  });
}

// ── Bootstrap & Service Worker ───────────────────────────────────────────────

async function bootstrapSession() {
  try {
    const me = await apiFetch("/api/auth/me");
    state.googleClientId = me.google_client_id || "";
    state.devBypass = Boolean(me.dev_bypass);
    if (!me.authenticated) {
      showAuthGate();
      return;
    }
    state.user = me.user;
    state.suite = me.suite || {};
    $("auth-view").hidden = true;
    $("app-shell").hidden = false;
    renderSuiteSwitcher();

    readHash();
    await refreshOfflineQueueCount();
    await loadBoard();
    switchTab(state.activeTab, { updateHash: false });

    if (!isMobileViewport()) {
      try {
        const savedOpen = localStorage.getItem(`${STORAGE_PREFIX}advisorOpen`);
        setAdvisorOpen(savedOpen === "1", { persist: false });
      } catch {
        setAdvisorOpen(false, { persist: false });
      }
    } else {
      setAdvisorOpen(false, { persist: false });
    }
    flushOfflineQueue();
  } catch (err) {
    if (err.offline) {
      setOfflineStatus(true);
      showToast("Host appears asleep or offline.");
    } else {
      showAuthGate(err.message || "Could not verify session.");
    }
  }
}

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  });
}

wireEvents();
bootstrapSession();
