import {
  ariaNotify,
  attachAutofillPane,
  checkServerAwake,
  closeDialog,
  confirmDialog,
  createOfflineQueue,
  disableAutofill,
  fetchBootstrap,
  flushPendingUndoCommits,
  focusIfFinePointer,
  initAdvisorDrawer,
  initChatAutoScroll,
  initChatComposer,
  initGoogleSignIn,
  initPaneResizer,
  initShortcutsDialog,
  openDialog,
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

const offlineQueue = createOfflineQueue("schedule-offline-v2", "pending_actions");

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
};

let _advisorThreadsInFlight = null;
let _gsiCtrl = null;
let _advisorDrawer = null;
let _chatAutoScroll = null;
let _chatComposer = null;
let _shortcutsCtrl = null;
let _taskAutofill = null;

// ── Utility Helpers ──────────────────────────────────────────────────────────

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
  if (iso === todayIso) return "Today";
  if (todayIso && iso === addDaysIso(todayIso, 1)) return "Tmrw";
  return `${wd} ${dayNum}`;
}

function setCountBadge(id, count, { hideZero = false } = {}) {
  const el = $(id);
  if (!el) return;
  const inner = el.querySelector("span") || el;
  inner.textContent = String(count);
  if (hideZero) el.hidden = count === 0;
}

function setButtonLoading(btn, loading) {
  if (!btn) return;
  btn.dataset.loading = loading ? "true" : "false";
  btn.disabled = Boolean(loading);
  if (loading) {
    btn.setAttribute("aria-busy", "true");
  } else {
    btn.removeAttribute("aria-busy");
  }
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

async function apiFetch(path, options = {}) {
  const headers = new Headers(options.headers || {});
  const tz = browserTimezone();
  if (tz) headers.set("X-Timezone", tz);
  if (options.body && typeof options.body === "object" && !(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
    options = { ...options, body: JSON.stringify(options.body) };
  }
  let resp;
  try {
    resp = await fetch(path, {
      credentials: "same-origin",
      redirect: "manual",
      ...options,
      headers,
    });
  } catch (err) {
    if (err.name === "AbortError") throw err;
    const offline = new Error("Server unavailable.", { cause: err });
    offline.offline = true;
    throw offline;
  }
  if (resp.type === "opaqueredirect" || resp.status === 530) {
    const e = new Error("Server is waking up or offline.");
    e.offline = true;
    throw e;
  }
  const isOfflineCached =
    resp.headers.get("X-Toolbox-Offline-Cache") === "1" ||
    resp.headers.get("X-Schedule-Offline-Cache") === "1";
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
  const ops = await offlineQueue.list();
  state.pendingOfflineCount = ops.length;
  updateOfflineBanner();
}

async function queueHttpOp(method, url, body, owner) {
  await offlineQueue.enqueue("http", { method, url, body }, "", owner);
  await refreshOfflineQueueCount();
  setOfflineStatus(true);
}

async function flushOfflineQueue() {
  const ops = await offlineQueue.list();
  if (!ops.length) {
    state.pendingOfflineCount = 0;
    updateOfflineBanner();
    return false;
  }
  const awake = await checkServerAwake();
  if (!awake) {
    setOfflineStatus(true);
    return false;
  }
  let flushedAny = false;
  for (const op of ops) {
    const req = op.payload || {};
    try {
      const result = await apiFetch(req.url, {
        method: req.method || "POST",
        headers: { "X-Toolbox-Queue-Owner": op.user_scope },
        body: req.body,
      });
      if (!result?.task?.id) break;
      await offlineQueue.remove([op.client_id], op.user_scope);
      flushedAny = true;
    } catch (err) {
      if (err && err.offline) {
        setOfflineStatus(true);
        break;
      }
      if (err.status === 401 || err.status === 403) {
        showToast("Sign in again to sync your queued changes.", { tone: "warn" });
        break;
      }
      // Preserve rejected edits, but don't let stale task references block other tasks.
      if (![400, 404, 422].includes(err.status)) break;
      showToast("A queued edit was rejected and is still saved locally.", { tone: "warn" });
    }
  }
  await refreshOfflineQueueCount();
  if (flushedAny) {
    if (!state.pendingOfflineCount) setOfflineStatus(false);
    await loadBoard({ silent: true });
    if (!state.pendingOfflineCount) showToast("Synced offline changes.", { tone: "ok" });
  }
  return flushedAny;
}

// ── Destructive 5-Second Undo Delete ─────────────────────────────────────────

function scheduleTaskDelete(task) {
  state.carryover = state.carryover.filter((t) => t.id !== task.id);
  state.backlog = state.backlog.filter((t) => t.id !== task.id);
  if (state.todayDay) {
    state.todayDay.tasks = (state.todayDay.tasks || []).filter((t) => t.id !== task.id);
  }
  for (const d of state.days) {
    d.tasks = (d.tasks || []).filter((t) => t.id !== task.id);
  }
  renderAllViews();

  showUndoToast(`Deleted "${task.title}"`, {
    durationMs: 5000,
    keepaliveUrl: `/api/tasks/${encodeURIComponent(task.id)}`,
    keepaliveMethod: "DELETE",
    onCommit: () => {
      loadBoard({ silent: true });
    },
    onUndo: () => {
      loadBoard({ silent: true });
      ariaNotify(`Restored ${task.title}`);
    },
  });
}

// ── Auth & Suite Switcher ────────────────────────────────────────────────────

function mountGoogleSignIn() {
  if (!state.googleClientId) return;
  if (_gsiCtrl) {
    _gsiCtrl.destroy();
    _gsiCtrl = null;
  }
  _gsiCtrl = initGoogleSignIn({
    slot: $("google-signin-slot"),
    clientId: state.googleClientId,
    onCredential: async (credential) => {
      const errEl = $("auth-error");
      if (errEl) errEl.hidden = true;
      try {
        await apiFetch("/api/auth/google", {
          method: "POST",
          body: { credential },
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
  if (!window.google?.accounts?.id) {
    const retry = window.setInterval(() => {
      if (_gsiCtrl && _gsiCtrl.render()) window.clearInterval(retry);
    }, 250);
    window.setTimeout(() => window.clearInterval(retry), 10000);
  }
}

function showAuthGate(errorMsg = "") {
  state.user = null;
  offlineQueue.setUserScope(state.user?.id);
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
  mountGoogleSignIn();
}

async function handleSignOut() {
  flushPendingUndoCommits();
  await purgeOnSignOut({ queue: offlineQueue, dataCachePrefix: "schedule-data-" });
  try {
    await apiFetch("/api/auth/logout", { method: "POST" });
  } catch {
    // Ignore network failures on sign-out
  }
  showAuthGate();
}

function renderSuiteSwitcher() {
  const menu = $("suite-menu");
  if (!menu) return;
  menu.setSuite(state.suite || {}, state.user || null);
  menu.setUtilities([
    {
      label: "Export JSON",
      icon: "download",
      onClick: () => {
        window.location.href = "/api/export?format=json";
      },
    },
  ]);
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
    btn.setAttribute("aria-selected", String(isActive));
    if (isActive) {
      scrollIntoViewSafe(btn, { inline: "center", block: "nearest" });
    }
  }
  swapPanel($("workspace-main"), () => {
    for (const panelId of ["tab-today", "tab-days", "tab-plan", "tab-routine"]) {
      const panel = $(panelId);
      if (panel) panel.hidden = panelId !== `tab-${tabName}`;
    }
  });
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
    if (
      !state.mobileSelectedDate ||
      (state.mobileSelectedDate !== "__backlog__" && !state.days.some((d) => d.date === state.mobileSelectedDate))
    ) {
      state.mobileSelectedDate = state.days[0]?.date || state.today;
    }
    renderAllViews();
  } catch (err) {
    if (err.status === 401) {
      showAuthGate();
      return;
    }
    if (!silent) {
      showToast(err.message || "Could not load schedule.", { tone: "danger" });
    }
  }
}

function renderAllViews() {
  const skel = $("today-skeleton");
  const hero = $("today-hero-card");
  if (skel) skel.hidden = true;
  if (hero) hero.hidden = false;

  updateTabBadges();
  renderTodayView();
  renderDaysView();
  renderRoutineView();
  populateTagSelect();
}

function updateTabBadges() {
  const todayObj = state.todayDay || state.days.find((d) => d.date === state.today);
  const openToday = todayObj ? todayObj.summary.open_count : 0;
  setCountBadge("tab-badge-today", openToday, { hideZero: true });
  const blCount = state.backlog.length;
  setCountBadge("tab-badge-backlog", blCount, { hideZero: true });
  setCountBadge("board-backlog-count", blCount);
  setCountBadge("backlog-col-count", blCount);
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

  fMust.style.setProperty("--seg-start", "0%");
  fMust.style.setProperty("--seg-scale", String(mPct / 100));
  fShould.style.setProperty("--seg-start", `${mPct}%`);
  fShould.style.setProperty("--seg-scale", String(sPct / 100));
  fWant.style.setProperty("--seg-start", `${mPct + sPct}%`);
  fWant.style.setProperty("--seg-scale", String(wPct / 100));
  bar.classList.toggle("over", summary.status === "over");
  bar.setAttribute("aria-valuenow", String(Math.min(100, summary.load_pct || 0)));
}

function statusBadgeMeta(status, overByMins) {
  if (status === "off") return { text: "Day Off", cls: "badge" };
  if (status === "empty") return { text: "Open", cls: "badge" };
  if (status === "over") return { text: `Over by ${formatMins(overByMins)}`, cls: "badge badge-warn" };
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
    if (cap.energy && cap.energy !== "normal") parts.push(cap.energy === "light" ? "Light pace" : "High focus");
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
    splitLbl.textContent = `Moved ${task.rollover_count}x — split?`;
    splitBtn.append(tbIcon("robot", "sm"), splitLbl);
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
    tmrwBtn.append(tbIcon("arrow-right", "sm"), tmrwLabel);
    tmrwBtn.title = "Move to tomorrow";
    tmrwBtn.addEventListener("click", () => moveTaskToDate(task, addDaysIso(state.today, 1)));

    const moveBtn = document.createElement("button");
    moveBtn.type = "button";
    moveBtn.className = "task-mini-btn";
    moveBtn.textContent = "Move...";
    moveBtn.addEventListener("click", () => openMoveDialog(task));

    const upBtn = document.createElement("button");
    upBtn.type = "button";
    upBtn.className = "btn-icon";
    upBtn.append(tbIcon("chevron-down", { className: "ui-icon-up" }));
    upBtn.setAttribute("aria-label", `Move "${task.title}" up`);
    upBtn.disabled = idx === 0;
    upBtn.addEventListener("click", () => moveTaskInOrder(dateIso, siblings, idx, -1));

    const downBtn = document.createElement("button");
    downBtn.type = "button";
    downBtn.className = "btn-icon";
    downBtn.append(tbIcon("chevron-down"));
    downBtn.setAttribute("aria-label", `Move "${task.title}" down`);
    downBtn.disabled = idx >= siblings.length - 1;
    downBtn.addEventListener("click", () => moveTaskInOrder(dateIso, siblings, idx, 1));

    actions.append(tmrwBtn, moveBtn, upBtn, downBtn);
  }
  card.append(checkLabel, main, actions);
  return card;
}

// ── Tab 2: Rolling Multi-Day Board & Drag-and-Drop ───────────────────────────

function syncMobileSelectedDayUi() {
  const strip = $("mobile-day-strip");
  if (strip) {
    for (const pill of strip.querySelectorAll(".mobile-day-pill")) {
      const isActive = pill.dataset.mobileDate === state.mobileSelectedDate;
      pill.classList.toggle("active", isActive);
      pill.setAttribute("aria-selected", String(isActive));
      if (isActive) {
        scrollIntoViewSafe(pill, { inline: "center", block: "nearest" });
      }
    }
  }
  const colsWrap = $("days-columns");
  if (colsWrap) {
    for (const col of colsWrap.querySelectorAll(".day-column")) {
      col.dataset.mobileHidden = String(state.mobileSelectedDate !== col.dataset.dropDate);
    }
  }
  const blCol = $("backlog-column");
  if (blCol) {
    blCol.dataset.mobileHidden = String(state.mobileSelectedDate !== "__backlog__");
  }
  const wrap = $("days-board-wrap");
  if (wrap) {
    wrap.classList.toggle("backlog-hidden", !state.backlogOpen);
  }
  $("board-toggle-backlog-btn")?.setAttribute("aria-pressed", String(state.backlogOpen));
}

function renderDaysView() {
  for (const btn of document.querySelectorAll("[data-board-span]")) {
    const active = Number(btn.dataset.boardSpan) === state.boardSpan;
    btn.setAttribute("aria-pressed", String(active));
  }
  const wrap = $("days-board-wrap");
  wrap.classList.toggle("backlog-hidden", !state.backlogOpen);
  $("board-toggle-backlog-btn").setAttribute("aria-pressed", String(state.backlogOpen));

  const visibleDays = state.days.slice(0, state.boardSpan);
  if (!visibleDays.some((d) => d.date === state.mobileSelectedDate) && state.mobileSelectedDate !== "__backlog__") {
    state.mobileSelectedDate = visibleDays[0]?.date || state.today;
  }

  const strip = $("mobile-day-strip");
  const mainScroller = $("workspace-main");

  preserveViewportState(
    mainScroller,
    () => {
      preserveViewportState(strip, () => {
        // Mobile Day Strip
        strip.replaceChildren();
        for (const day of visibleDays) {
          const pill = document.createElement("button");
          pill.type = "button";
          pill.role = "tab";
          pill.dataset.mobileDate = day.date;
          pill.dataset.focusKey = `day-pill:${day.date}`;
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
          fill.style.setProperty("--load-scale", String(Math.min(1, Math.max(0, (day.summary.load_pct || 0) / 100))));
          bar.append(fill);
          pill.append(lbl, cnt, bar);
          pill.addEventListener("click", () => {
            if (state.mobileSelectedDate === day.date) return;
            state.mobileSelectedDate = day.date;
            syncMobileSelectedDayUi();
          });
          strip.append(pill);
        }

        const blPill = document.createElement("button");
        blPill.type = "button";
        blPill.role = "tab";
        blPill.dataset.mobileDate = "__backlog__";
        blPill.dataset.focusKey = "day-pill:__backlog__";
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
          syncMobileSelectedDayUi();
        });
        strip.append(blPill);
      });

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
        adjBtn.append(tbIcon("settings"));
        adjBtn.title = `Adjust time for ${day.date}`;
        adjBtn.setAttribute("aria-label", `Adjust time for ${day.date}`);
        adjBtn.addEventListener("click", () => openDayDialog(day));

        const addBtn = document.createElement("button");
        addBtn.type = "button";
        addBtn.className = "btn-icon";
        addBtn.append(tbIcon("plus"));
        addBtn.title = `Add task on ${day.date}`;
        addBtn.setAttribute("aria-label", `Add task on ${day.date}`);
        addBtn.addEventListener("click", () => openTaskDialog(null, day.date));
        headRight.append(adjBtn, addBtn);
        head.append(headLeft, headRight);

        const bar = document.createElement("div");
        bar.className = `capacity-bar${day.summary.status === "over" ? " over" : ""}`;
        const denom = Math.max(1, day.capacity.usable_mins || 1, day.summary.planned_mins || 0);
        const mPct = Math.min(100, Math.round(((day.summary.must_mins || 0) / denom) * 100));
        const sPct = Math.min(100 - mPct, Math.round(((day.summary.should_mins || 0) / denom) * 100));
        const wPct = Math.min(100 - mPct - sPct, Math.round(((day.summary.want_mins || 0) / denom) * 100));
        const segM = document.createElement("div");
        segM.className = "capacity-seg seg-must";
        segM.style.setProperty("--seg-start", "0%");
        segM.style.setProperty("--seg-scale", String(mPct / 100));
        const segS = document.createElement("div");
        segS.className = "capacity-seg seg-should";
        segS.style.setProperty("--seg-start", `${mPct}%`);
        segS.style.setProperty("--seg-scale", String(sPct / 100));
        const segW = document.createElement("div");
        segW.className = "capacity-seg seg-want";
        segW.style.setProperty("--seg-start", `${mPct + sPct}%`);
        segW.style.setProperty("--seg-scale", String(wPct / 100));
        bar.append(segM, segS, segW);

        const list = document.createElement("div");
        list.className = "day-col-list";
        list.dataset.dropDate = day.date;

        const openTasks = (day.tasks || []).filter((t) => t.status === "todo");
        const doneTasks = (day.tasks || []).filter((t) => t.status === "done");
        if (!openTasks.length && !doneTasks.length) {
          const empty = document.createElement("div");
          empty.className = "day-col-empty";
          empty.textContent = "Drop a task here or add one";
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
    },
    { focusContainer: wrap },
  );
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
  handle.append(tbIcon("more", "sm"));

  const checkLabel = document.createElement("label");
  checkLabel.className = "task-check-wrap";
  const cb = document.createElement("input");
  cb.type = "checkbox";
  cb.checked = task.status === "done";
  cb.dataset.focusKey = `board-check:${task.id}`;
  cb.setAttribute("aria-label", `Mark "${task.title}" ${task.status === "done" ? "not done" : "done"}`);
  cb.addEventListener("change", () => toggleTaskDone(task));
  checkLabel.append(cb);

  const main = document.createElement("div");
  main.className = "task-main";

  const titleBtn = document.createElement("button");
  titleBtn.type = "button";
  titleBtn.className = "task-title-btn task-title";
  titleBtn.dataset.focusKey = `board-title:${task.id}`;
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
    moveBtn.dataset.focusKey = `board-move:${task.id}`;
    moveBtn.textContent = dateIso ? "Move..." : "Schedule...";
    moveBtn.addEventListener("click", () => openMoveDialog(task));
    row.append(moveBtn);

    if (idx > 0) {
      const upBtn = document.createElement("button");
      upBtn.type = "button";
      upBtn.className = "task-mini-btn";
      upBtn.dataset.focusKey = `board-up:${task.id}`;
      upBtn.append(tbIcon("chevron-down", { size: "sm", className: "ui-icon-up" }));
      upBtn.setAttribute("aria-label", `Move "${task.title}" up`);
      upBtn.addEventListener("click", () => moveTaskInOrder(dateIso, siblings, idx, -1));
      row.append(upBtn);
    }
    if (idx < siblings.length - 1) {
      const dnBtn = document.createElement("button");
      dnBtn.type = "button";
      dnBtn.className = "task-mini-btn";
      dnBtn.dataset.focusKey = `board-dn:${task.id}`;
      dnBtn.append(tbIcon("chevron-down", "sm"));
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
    ? (state.days.find((d) => d.date === targetDate)?.tasks || []).filter((t) => t.status === "todo")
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
    ariaNotify(`Moved ${taskObj ? taskObj.title : "task"} to ${formatDayLabel(targetDate, state.today)}.`);
    await loadBoard({ silent: true });
  } catch (err) {
    showToast(err.message || "Could not reorder task.", { tone: "danger" });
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
    ariaNotify(`Reordered ${siblings[idx].title}.`);
    await loadBoard({ silent: true });
  } catch (err) {
    showToast(err.message || "Could not reorder.", { tone: "danger" });
  }
}

// ── Task CRUD & Offline Optimism ─────────────────────────────────────────────

async function createQuickTask(e) {
  const owner = state.user?.id || "";
  const headers = { "X-Toolbox-Queue-Owner": owner };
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
    await apiFetch("/api/tasks", { method: "POST", headers, body: payload });
    await loadBoard({ silent: true });
    ariaNotify(`Added ${title} to Today.`);
  } catch (err) {
    if (err.offline) {
      await queueHttpOp("POST", "/api/tasks", payload, owner);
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
      showToast("Saved offline — will sync automatically.", { tone: "warn" });
    } else {
      input.value = title;
      showToast(err.message || "Could not add task.", { tone: "danger" });
    }
  }
}

async function toggleTaskDone(task) {
  const owner = state.user?.id || "";
  const headers = { "X-Toolbox-Queue-Owner": owner };
  const nextStatus = task.status === "done" ? "todo" : "done";
  const prevStatus = task.status;
  task.status = nextStatus;
  renderAllViews();

  try {
    await apiFetch(`/api/tasks/${encodeURIComponent(task.id)}`, {
      method: "PATCH",
      headers,
      body: { status: nextStatus },
    });
    await loadBoard({ silent: true });
    ariaNotify(nextStatus === "done" ? `Completed ${task.title}` : `Reopened ${task.title}`);
  } catch (err) {
    if (err.offline) {
      await queueHttpOp("PATCH", `/api/tasks/${encodeURIComponent(task.id)}`, { status: nextStatus }, owner);
      showToast("Queued offline — will sync automatically.", { tone: "warn" });
    } else {
      task.status = prevStatus;
      renderAllViews();
      showToast(err.message || "Could not update task.", { tone: "danger" });
    }
  }
}

async function moveTaskToDate(task, targetDate, slot = null) {
  const owner = state.user?.id || "";
  const headers = { "X-Toolbox-Queue-Owner": owner };
  const body = { scheduled_date: targetDate };
  if (slot) body.time_slot = slot;
  try {
    await apiFetch(`/api/tasks/${encodeURIComponent(task.id)}`, { method: "PATCH", headers, body });
    await loadBoard({ silent: true });
    showToast(`Moved "${task.title}" to ${formatDayLabel(targetDate, state.today)}.`, { tone: "ok" });
  } catch (err) {
    if (err.offline) {
      await queueHttpOp("PATCH", `/api/tasks/${encodeURIComponent(task.id)}`, body, owner);
      showToast("Move queued offline — will sync automatically.", { tone: "warn" });
    } else {
      showToast(err.message || "Could not move task.", { tone: "danger" });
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
      { tone: "ok" },
    );
  } catch (err) {
    showToast(err.message || "Could not update rollover tasks.", { tone: "danger" });
  }
}

// ── Modals: Task (Shared attachAutofillPane), Move, Day, Preset ──────────────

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
  removeBtn.append(tbIcon("close", "sm"));
  removeBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    onRemove();
  });

  chip.append(nameSpan, sizeSpan, removeBtn);
  container.append(chip);
  container.hidden = false;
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
    showToast(check.error, { tone: "danger" });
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

function initTaskAutofillController() {
  const dialog = $("task-dialog");
  if (!dialog) return;
  _taskAutofill = attachAutofillPane(dialog, {
    endpoint: "/api/tasks/extract",
    mode: "autofill",
    buildRequest: ({ text, file, signal }) => {
      const headers = {};
      const tz = browserTimezone();
      if (tz) headers["X-Timezone"] = tz;
      if (file) {
        const fd = new FormData();
        if (text) fd.append("text", text);
        if (state.today) fd.append("today", state.today);
        fd.append("file", file, file.name || "attachment");
        return { method: "POST", credentials: "same-origin", headers, body: fd, signal };
      }
      return {
        method: "POST",
        credentials: "same-origin",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({ text, today: state.today || "" }),
        signal,
      };
    },
    onExtracted: (res) => {
      const data = res?.task || res?.fields || res || {};
      const touched = [];
      if (data.title) {
        $("td-title").value = data.title;
        touched.push($("td-title"));
      }
      if (["must", "should", "want"].includes(data.tier)) {
        $("td-tier").value = data.tier;
        touched.push($("td-tier"));
      }
      if (data.est_minutes) {
        $("td-mins").value = String(data.est_minutes);
        touched.push($("td-mins"));
      }
      if (data.scheduled_date) {
        $("td-date").value = data.scheduled_date;
        touched.push($("td-date"));
      }
      const slotVal = data.slot || data.time_slot || "";
      if (["anytime", "morning", "afternoon", "evening"].includes(slotVal)) {
        $("td-slot").value = slotVal;
        touched.push($("td-slot"));
      }
      if (["light", "medium", "deep"].includes(data.effort)) {
        $("td-effort").value = data.effort;
        touched.push($("td-effort"));
      }
      const tagSel = $("td-tag");
      if (tagSel && data.tag !== undefined) {
        const hasOpt = Array.from(tagSel.options).some((opt) => opt.value === data.tag);
        tagSel.value = hasOpt ? data.tag : "";
        if (hasOpt && data.tag) touched.push(tagSel);
      }
      if (data.due_date !== undefined) {
        $("td-due").value = data.due_date || "";
        if (data.due_date) touched.push($("td-due"));
      }
      if (data.notes !== undefined) {
        $("td-notes").value = data.notes || "";
        if (data.notes) touched.push($("td-notes"));
      }
      ariaNotify("Autofilled task details. Review and save.");
      return touched;
    },
  });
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

  if (_taskAutofill) {
    _taskAutofill.reset();
    _taskAutofill.setMode(task ? "manual" : "autofill", { animate: false });
  }
  openDialog(dialog, { initialFocus: task ? $("td-title") : $("td-af-text") });
}

async function saveTaskDialog(e) {
  e.preventDefault();
  if (!$("td-autofill-pane").hidden) {
    $("td-af-extract-btn")?.click();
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
  if (!payload.title) {
    $("td-title")?.focus();
    return;
  }
  const saveBtn = $("td-save-btn");
  setButtonLoading(saveBtn, true);
  try {
    if (id) {
      await apiFetch(`/api/tasks/${encodeURIComponent(id)}`, { method: "PATCH", body: payload });
    } else {
      await apiFetch("/api/tasks", { method: "POST", body: payload });
    }
    closeDialog($("task-dialog"));
    await loadBoard({ silent: true });
    showToast(id ? "Task updated." : "Task added.", { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Could not save task.", { tone: "danger" });
  } finally {
    setButtonLoading(saveBtn, false);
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
      closeDialog($("move-dialog"));
      await moveTaskToDate(task, day.date, slot);
    });
    opts.append(btn);
  }
  openDialog($("move-dialog"));
}

function openDayDialog(dayObj) {
  $("day-dialog-title").textContent = `Adjust ${formatDayLabel(dayObj.date, state.today)}`;
  $("dd-date").value = dayObj.date;
  $("dd-mins-input").value = String(dayObj.capacity.raw_mins);
  $("dd-energy").value = dayObj.capacity.energy || "normal";
  $("dd-anchors").value = (dayObj.setting?.anchors || []).join("\n");
  $("dd-note").value = dayObj.setting?.note || "";
  highlightDayMinsChip(dayObj.capacity.raw_mins);
  openDialog($("day-dialog"));
}

function highlightDayMinsChip(mins) {
  for (const chip of document.querySelectorAll("[data-dd-mins]")) {
    chip.setAttribute("aria-pressed", String(Number(chip.dataset.ddMins) === Number(mins)));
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
    closeDialog($("day-dialog"));
    await loadBoard({ silent: true });
    showToast(`Updated ${formatShortDay(dateIso, state.today)}.`, { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Could not update day.", { tone: "danger" });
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
    showToast(err.message || "Could not open guided planner.", { tone: "danger" });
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
    btn.setAttribute("aria-pressed", String(Number(btn.dataset.horizonDays) === Number(state.plan.horizonDays)));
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
    chips.className = "tb-chip-bar";
    for (const mins of [0, 60, 120, 180, 240, 300, 360]) {
      const c = document.createElement("button");
      c.type = "button";
      c.className = "tb-chip";
      c.setAttribute("aria-pressed", String(rawMins === mins));
      const sp = document.createElement("span");
      sp.textContent = mins === 0 ? "Off" : `${mins / 60}h`;
      c.append(sp);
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

  const hintsEl = $("plan-day-hints");
  if (state.plan.dayHints.length > 0) {
    hintsEl.hidden = false;
    hintsEl.textContent =
      "Noted commitments: " +
      state.plan.dayHints.map((h) => `${formatShortDay(h.date, state.today)}: ${h.anchor}`).join(" · ");
  } else {
    hintsEl.hidden = true;
  }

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
    rmBtn.append(tbIcon("close"));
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
    badge.className = "badge badge-warn";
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
    stat.className = `badge num${totalMins > usable ? " badge-warn" : " badge-ok"}`;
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
    showToast(err.message || "Could not save horizon.", { tone: "danger" });
  }
}

async function runPlanParseDump() {
  const dump = $("plan-brain-dump").value.trim();
  const blIds = Array.from(state.plan.selectedBacklogIds);
  const attachedFile = state.plan.dumpFile;
  if (!dump && !blIds.length && !attachedFile) {
    showToast("Type a few tasks, attach a photo/PDF, or select from Backlog first.", { tone: "warn" });
    return;
  }
  state.plan.brainDump = dump;
  const btn = $("plan-parse-btn");
  const statusEl = $("plan-parse-status");
  setButtonLoading(btn, true);
  statusEl.textContent = attachedFile
    ? "Reading attachment and estimating durations..."
    : "Estimating durations and splitting big items...";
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
    showToast(err.message || "Could not unpack list.", { tone: "danger" });
  } finally {
    setButtonLoading(btn, false);
  }
}

async function runPlanRealityCheck() {
  if (!state.plan.tasks.length && ($("plan-brain-dump").value.trim() || state.plan.dumpFile)) {
    await runPlanParseDump();
  }
  const btn = $("plan-to-step3-btn");
  setButtonLoading(btn, true);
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
    showToast(err.message || "Could not run reality check.", { tone: "danger" });
  } finally {
    setButtonLoading(btn, false);
  }
}

async function runPlanDraft() {
  const btn = $("plan-to-step4-btn");
  setButtonLoading(btn, true);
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
    showToast(err.message || "Could not draft schedule.", { tone: "danger" });
  } finally {
    setButtonLoading(btn, false);
  }
}

async function runPlanApply() {
  const draft = state.plan.draft;
  if (!draft) return;
  const items = [...(draft.placed || []), ...(draft.overflow || [])];
  const btn = $("plan-apply-btn");
  setButtonLoading(btn, true);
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
    showToast(res.replayed ? "This plan was already applied." : `Added ${res.created_count + res.updated_count} tasks to your schedule.`, { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Could not apply plan.", { tone: "danger" });
  } finally {
    setButtonLoading(btn, false);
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
          showToast(`Switched routine to ${preset.name}.`, { tone: "ok" });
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
  openDialog($("preset-dialog"));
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
    closeDialog($("preset-dialog"));
    await loadBoard({ silent: true });
    showToast("Routine saved.", { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Could not save routine.", { tone: "danger" });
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
    showToast("Preferences saved.", { tone: "ok" });
  } catch (err) {
    showToast(err.message || "Could not save preferences.", { tone: "danger" });
  }
}

// ── AI Advisor Split-Pane, Streaming & 5-State Canonical Proposals ───────────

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
      showToast(err.message || "Could not load Advisor.", { tone: "danger" });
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
    btn.className = "tb-chip";
    const span = document.createElement("span");
    span.textContent = text;
    btn.append(span);
    btn.addEventListener("click", () => sendAdvisorMessage(text));
    wrap.append(btn);
  }
}

function buildToolTraceDetails(steps, { open = false } = {}) {
  const cleanSteps = Array.isArray(steps) ? steps.filter(Boolean) : [];
  if (!cleanSteps.length) return null;
  const details = document.createElement("details");
  details.className = "tb-tool-trace";
  if (open) details.open = true;

  const summary = document.createElement("summary");
  summary.textContent = `${cleanSteps.length} tool step${cleanSteps.length === 1 ? "" : "s"}`;
  const ul = document.createElement("ul");
  ul.className = "tb-tool-trace-list";
  for (const st of cleanSteps) {
    const li = document.createElement("li");
    const label = typeof st === "string" ? st : st.label || st.tool || st.summary || "Tool call";
    const dur = typeof st === "object" && Number.isFinite(Number(st.duration_ms)) ? ` (${Math.round(st.duration_ms)}ms)` : "";
    li.textContent = `${label}${dur}`;
    ul.append(li);
  }
  details.append(summary, ul);
  return details;
}

function summarizeProposalPreview(prop) {
  const action = prop.action || prop.action_type || "";
  const payload = prop.payload || {};
  const items = [];
  if (action === "add_tasks") {
    for (const t of (payload.tasks || []).slice(0, 6)) {
      items.push(
        `${t.title} (${formatMins(t.est_minutes || 30)}${t.scheduled_date ? ` · ${formatShortDay(t.scheduled_date, state.today)}` : " · Backlog"})`,
      );
    }
  } else if (action === "break_down_task") {
    for (const ch of (payload.chunks || []).slice(0, 6)) {
      items.push(
        `${ch.title} (${formatMins(ch.est_minutes || 30)}${ch.scheduled_date ? ` · ${formatShortDay(ch.scheduled_date, state.today)}` : ""})`,
      );
    }
  } else if (action === "rebalance_days") {
    for (const mv of (payload.moves || []).slice(0, 6)) {
      const target = mv.scheduled_date ? formatShortDay(mv.scheduled_date, state.today) : "Backlog";
      items.push(`${mv.task_title || mv.task_id} to ${target}`);
    }
  } else if (action === "update_day_capacity") {
    for (const d of (payload.days || []).slice(0, 5)) {
      const minsTxt = d.available_mins !== undefined ? formatMins(d.available_mins) : "";
      items.push(`${formatShortDay(d.date, state.today)}: ${[minsTxt, d.energy, d.note].filter(Boolean).join(" · ")}`);
    }
  } else if (action === "park_to_backlog") {
    for (const t of (payload.tasks || payload.task_ids || []).slice(0, 6)) {
      items.push(typeof t === "string" ? t : t.task_title || t.title || t.task_id);
    }
  }
  return items;
}

function decorateProposalPreview(card, prop) {
  const previews = summarizeProposalPreview(prop);
  if (!previews.length) return;
  const inject = () => {
    if (card.dataset.state === "building" || card.querySelector(".proposal-preview-list")) return;
    const ul = document.createElement("ul");
    ul.className = "proposal-preview-list";
    for (const line of previews) {
      const li = document.createElement("li");
      li.textContent = line;
      ul.append(li);
    }
    const anchor = card.querySelector(".tb-proposal-actions, .tb-proposal-undo-bar");
    if (anchor) card.insertBefore(ul, anchor);
    else card.append(ul);
  };
  inject();
  const obs = new MutationObserver(() => inject());
  obs.observe(card, { childList: true });
}

function createScheduleProposalCard(prop, onBatchStateChange = null) {
  const normalized = {
    ...prop,
    action: prop.action || prop.action_type || "update",
  };
  const card = renderProposalCard(normalized, {
    undoWindowMs: 10000,
    onApply: async (p) => {
      const res = await apiFetch(`/api/advisor/proposals/${encodeURIComponent(p.id)}/apply`, {
        method: "POST",
      });
      if (res?.proposal) {
        Object.assign(p, res.proposal);
        Object.assign(prop, res.proposal);
      }
      await loadBoard({ silent: true });
      showToast(res?.summary || "Schedule updated.", { tone: "ok" });
      if (typeof onBatchStateChange === "function") onBatchStateChange();
    },
    onDismiss: async (p) => {
      const res = await apiFetch(`/api/advisor/proposals/${encodeURIComponent(p.id)}/dismiss`, {
        method: "POST",
      });
      if (res?.proposal) {
        Object.assign(p, res.proposal);
        Object.assign(prop, res.proposal);
      }
      if (typeof onBatchStateChange === "function") onBatchStateChange();
    },
    onUndo: async (p) => {
      const res = await apiFetch(`/api/advisor/proposals/${encodeURIComponent(p.id)}/undo`, {
        method: "POST",
      });
      if (res?.proposal) {
        Object.assign(p, res.proposal);
        Object.assign(prop, res.proposal);
      }
      await loadBoard({ silent: true });
      showToast(res?.summary || "Change undone.", { tone: "ok" });
    },
  });
  decorateProposalPreview(card, normalized);
  return card;
}

function renderAdvisorThread(thread) {
  const wrap = $("advisor-messages");
  wrap.replaceChildren();
  const msgs = thread.messages || [];
  state.activeThreadMessages = msgs;

  const propsByMsg = new Map();
  for (const p of thread.proposals || []) {
    if (!propsByMsg.has(p.message_id)) propsByMsg.set(p.message_id, []);
    propsByMsg.get(p.message_id).push(p);
  }

  if (!msgs.length) {
    const empty = document.createElement("div");
    empty.className = "muted tiny";
    empty.textContent =
      "Tell me what you need or want to get done, how much energy you have, or what ran late — I'll draft 1-click updates you can apply or undo.";
    wrap.append(empty);
  }

  let lastUserPrompt = "";
  for (const msg of msgs) {
    if (msg.role === "user") lastUserPrompt = msg.content || "";
    const el = buildMessageElement(msg, propsByMsg.get(msg.id) || [], {
      retryPrompt: msg.role === "assistant" ? lastUserPrompt : "",
    });
    wrap.append(el);
  }
  renderAdvisorPromptChips();
  _chatAutoScroll?.reset();
}

function buildMessageElement(msg, proposals = [], { retryPrompt = "" } = {}) {
  const wrap = document.createElement("div");
  wrap.className = `chat-msg chat-msg-${msg.role}`;

  if (msg.role === "user") {
    const bubble = document.createElement("div");
    bubble.className = "chat-bubble";
    bubble.textContent = msg.content;
    wrap.append(bubble);
    return wrap;
  }

  const bubble = document.createElement("div");
  bubble.className = "chat-bubble";

  const trace = buildToolTraceDetails(msg.steps, { open: false });
  if (trace) bubble.append(trace);

  const md = document.createElement("div");
  md.className = "chat-markdown";
  const sanitized = sanitizeStreamingProposals(msg.content || "", PROPOSAL_FENCE, { isFinal: true });
  const cleanText = sanitized.text || (proposals.length ? "Here is a proposed schedule update:" : "");
  renderMarkdown(md, cleanText);
  bubble.append(md);

  for (const rawMalformed of sanitized.malformedBlocks || []) {
    bubble.append(renderProposalCard({ state: "malformed", malformedRaw: rawMalformed }));
  }

  const footer = renderTurnFooter({
    text: cleanText,
    model: msg.model || "",
    onRetry: retryPrompt && !state.advisorRunning ? () => sendAdvisorMessage(retryPrompt) : null,
  });
  bubble.append(footer);
  wrap.append(bubble);

  if (proposals.length > 0) {
    const propHost = document.createElement("div");
    propHost.className = "tb-proposal-list";
    const cardMap = new Map();
    let batchBar = null;

    const refreshBatchBar = () => {
      const stillPending = proposals.filter((p) => (p.status || "pending") === "pending");
      if (stillPending.length <= 1 && batchBar) {
        batchBar.remove();
        batchBar = null;
      }
    };

    const pendingProps = proposals.filter((p) => (p.status || "pending") === "pending");
    if (pendingProps.length > 1) {
      batchBar = renderProposalBatchBar(pendingProps.length, {
        onApplyAll: async () => {
          const ids = proposals.filter((p) => (p.status || "pending") === "pending").map((p) => p.id);
          if (!ids.length) return;
          try {
            const res = await apiFetch("/api/advisor/proposals/batch-apply", {
              method: "POST",
              body: { proposal_ids: ids },
            });
            for (const updated of res?.applied || []) {
              const target = proposals.find((p) => p.id === updated.id);
              if (target) Object.assign(target, updated);
              const card = cardMap.get(updated.id);
              card?.setProposalState?.("applied");
            }
            for (const failed of res?.failed || []) {
              const card = cardMap.get(failed.id);
              card?.setProposalState?.("failed");
            }
            refreshBatchBar();
            await loadBoard({ silent: true });
            const n = (res?.applied || []).length;
            showToast(`Applied ${n} schedule update${n === 1 ? "" : "s"}.`, { tone: "ok" });
          } catch (err) {
            showToast(err.message || "Could not apply all proposals.", { tone: "danger" });
          }
        },
        onDismissAll: async () => {
          const ids = proposals.filter((p) => (p.status || "pending") === "pending").map((p) => p.id);
          if (!ids.length) return;
          try {
            await apiFetch("/api/advisor/proposals/dismiss", {
              method: "POST",
              body: { proposal_ids: ids },
            });
            for (const pid of ids) {
              const target = proposals.find((p) => p.id === pid);
              if (target) target.status = "dismissed";
              cardMap.get(pid)?.setProposalState?.("dismissed");
            }
            refreshBatchBar();
          } catch (err) {
            showToast(err.message || "Could not dismiss proposals.", { tone: "danger" });
          }
        },
      });
      propHost.append(batchBar);
    }

    for (const p of proposals) {
      const card = createScheduleProposalCard(p, refreshBatchBar);
      cardMap.set(p.id, card);
      propHost.append(card);
    }
    wrap.append(propHost);
  }
  return wrap;
}

async function openAdvisorWithPrompt(promptText) {
  _advisorDrawer?.setOpen(true);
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
  wrap.append(buildMessageElement({ role: "user", content: message }));

  const liveMsg = document.createElement("div");
  liveMsg.className = "chat-msg chat-msg-assistant";
  const bubble = document.createElement("div");
  bubble.className = "chat-bubble";

  const activity = document.createElement("div");
  const liveStartedAt = performance.now();
  let activityHandle = renderLiveActivity(activity, {
    text: "Thinking through your schedule...",
    startedAt: liveStartedAt,
    active: true,
  });

  const liveToolsDetails = document.createElement("details");
  liveToolsDetails.className = "tb-tool-trace";
  liveToolsDetails.open = true;
  liveToolsDetails.hidden = true;
  const liveToolsSummary = document.createElement("summary");
  const liveToolsList = document.createElement("ul");
  liveToolsList.className = "tb-tool-trace-list";
  liveToolsDetails.append(liveToolsSummary, liveToolsList);

  const md = document.createElement("div");
  md.className = "chat-markdown";

  bubble.append(activity, liveToolsDetails, md);
  liveMsg.append(bubble);
  wrap.append(liveMsg);
  _chatAutoScroll?.scrollToBottom(true);

  const liveSteps = [];
  let latestRaw = "";
  let renderPending = false;
  let lastRenderAt = 0;

  const updateActivityText = (txt) => {
    activityHandle.stop();
    activityHandle = renderLiveActivity(activity, {
      text: txt,
      startedAt: liveStartedAt,
      active: true,
    });
  };

  const addLiveToolStep = (label) => {
    liveSteps.push(label);
    liveToolsDetails.hidden = false;
    liveToolsSummary.textContent = `${liveSteps.length} tool step${liveSteps.length === 1 ? "" : "s"}`;
    const li = document.createElement("li");
    li.textContent = label;
    liveToolsList.append(li);
  };

  const flushLiveRender = () => {
    renderPending = false;
    lastRenderAt = Date.now();
    const sanitized = sanitizeStreamingProposals(latestRaw, PROPOSAL_FENCE, { isFinal: false });
    if (sanitized.text) {
      activityHandle.stop();
      activity.hidden = true;
      renderMarkdown(md, sanitized.text);
    }
    syncPendingProposalPlaceholder(liveMsg, sanitized);
    _chatAutoScroll?.scrollToBottom(false);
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
        if (ev.type === "text_delta") {
          if (typeof ev.content === "string" && ev.content.length >= latestRaw.length) {
            latestRaw = ev.content;
          } else if (typeof ev.delta === "string") {
            latestRaw += ev.delta;
          }
          scheduleLiveRender();
        } else if (ev.type === "delta") {
          latestRaw = ev.content || "";
          scheduleLiveRender();
        } else if (ev.type === "tool_start") {
          const toolName = ev.tool || ev.label || "Running tool";
          updateActivityText(`Using ${toolName}...`);
          addLiveToolStep(toolName);
          _chatAutoScroll?.scrollToBottom(false);
        } else if (ev.type === "step" && ev.step?.label) {
          updateActivityText(ev.step.label);
          addLiveToolStep(ev.step.label);
          _chatAutoScroll?.scrollToBottom(false);
        } else if (ev.type === "proposal_building") {
          syncPendingProposalPlaceholder(liveMsg, {
            buildingProposal: Boolean(ev.building),
            pendingCount: ev.count || 1,
            titles: ev.title ? [ev.title] : [],
          });
        } else if (ev.type === "done") {
          activityHandle.stop();
          await loadAdvisorThread(state.activeThreadId);
        } else if (ev.type === "cancelled") {
          activityHandle.stop();
          activity.hidden = true;
          liveToolsDetails.open = false;
          syncPendingProposalPlaceholder(liveMsg, { buildingProposal: false });
          if (ev.content) renderMarkdown(md, ev.content);
        } else if (ev.type === "error") {
          activityHandle.stop();
          activity.hidden = true;
          liveToolsDetails.open = false;
          syncPendingProposalPlaceholder(liveMsg, { buildingProposal: false });
          renderMarkdown(md, `**Advisor error:** ${ev.error || ev.message || "Unknown error"}`);
        }
      }
    }
  } catch (err) {
    if (err.name !== "AbortError") {
      activityHandle.stop();
      activity.hidden = true;
      liveToolsDetails.open = false;
      syncPendingProposalPlaceholder(liveMsg, { buildingProposal: false });
      renderMarkdown(md, `**Could not reach Advisor:** ${err.message || "Network error"}`);
    }
  } finally {
    activityHandle.stop();
    state.advisorRunning = false;
    state.advisorAbortController = null;
    $("advisor-send-btn").disabled = false;
    $("advisor-cancel-btn").hidden = true;
  }
}

// ── Wiring Events & Keyboard Shortcuts ───────────────────────────────────────

function wireEvents() {
  initTaskAutofillController();

  _advisorDrawer = initAdvisorDrawer({
    layout: $("workspace-layout"),
    pane: $("advisor-pane"),
    scrim: $("advisor-scrim"),
    toggleBtn: $("toggle-advisor-btn"),
    closeBtn: $("chat-close-btn"),
    appShell: $("app-shell"),
    storageKeyOpen: `${STORAGE_PREFIX}advisorOpen`,
    onOpen: () => ensureAdvisorThreadsLoaded(),
  });

  initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    storageKey: `${STORAGE_PREFIX}advisorWidthPx`,
  });

  _chatAutoScroll = initChatAutoScroll($("advisor-messages"));
  _chatComposer = initChatComposer({
    textarea: $("advisor-input"),
    form: $("advisor-form"),
    onSubmit: (val) => {
      const msg = String(val || "").trim();
      if (!msg) return;
      $("advisor-input").value = "";
      _chatComposer.resize();
      sendAdvisorMessage(msg);
    },
  });

  _shortcutsCtrl = initShortcutsDialog({
    appShell: $("app-shell"),
    shortcuts: [
      { keys: ["Ctrl/Cmd+.", "a"], label: "Toggle AI Advisor" },
      { keys: ["1", "2", "3", "4"], label: "Switch tabs (Today, Days, Plan, Routine)" },
      { keys: ["n"], label: "Quick-add task" },
      { keys: ["p"], label: "Open Guided Plan" },
      { keys: ["?"], label: "Keyboard shortcuts" },
      { keys: ["Esc"], label: "Close drawer or dialog" },
    ],
  });

  // Suite menu events
  const suiteMenu = $("suite-menu");
  suiteMenu?.addEventListener("tb-shortcuts", () => _shortcutsCtrl?.open());
  suiteMenu?.addEventListener("tb-logout", () => handleSignOut());

  // Auth buttons
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      await apiFetch("/api/auth/dev", { method: "POST" });
      await bootstrapSession();
    } catch (err) {
      showAuthGate(err.message || "Dev login failed.");
    }
  });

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
    openAdvisorWithPrompt(
      "I have unfinished items from earlier days. Help me decide what belongs Today and move the rest so Today stays realistic.",
    );
  });
  $("today-adjust-btn").addEventListener("click", () => {
    const todayObj = state.todayDay || state.days.find((d) => d.date === state.today);
    if (todayObj) openDayDialog(todayObj);
  });
  $("today-rebalance-btn").addEventListener("click", () => {
    openAdvisorWithPrompt(
      "Today is over my usable time budget. Suggest which tasks to move to tomorrow or Backlog so today fits comfortably.",
    );
  });
  $("today-start-plan-btn").addEventListener("click", () => switchTab("plan"));
  $("today-open-days-btn").addEventListener("click", () => switchTab("days"));

  // Quick-Add
  $("today-quick-add-form").addEventListener("submit", createQuickTask);
  for (const chip of document.querySelectorAll("[data-qa-mins]")) {
    chip.addEventListener("click", () => {
      state.quickAddMins = Number(chip.dataset.qaMins);
      for (const c of document.querySelectorAll("[data-qa-mins]")) {
        c.setAttribute("aria-pressed", String(c === chip));
      }
    });
  }
  for (const chip of document.querySelectorAll("[data-qa-tier]")) {
    chip.addEventListener("click", () => {
      state.quickAddTier = chip.dataset.qaTier;
      for (const c of document.querySelectorAll("[data-qa-tier]")) {
        c.setAttribute("aria-pressed", String(c === chip));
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
      focusIfFinePointer(ta);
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
  $("td-delete-btn").addEventListener("click", () => {
    const id = $("td-id").value;
    const task = allLoadedTasks().get(id);
    closeDialog($("task-dialog"));
    if (task) scheduleTaskDelete(task);
  });
  $("td-split-ai-btn").addEventListener("click", () => {
    const id = $("td-id").value;
    const task = allLoadedTasks().get(id);
    closeDialog($("task-dialog"));
    if (task) {
      openAdvisorWithPrompt(
        `Break "${task.title}" (${task.est_minutes}m) into 2-4 concrete 20-45 minute chunks across the next few days.`,
      );
    }
  });

  // Move Modal
  $("move-backlog-btn").addEventListener("click", async () => {
    const task = allLoadedTasks().get(state.movingTaskId);
    closeDialog($("move-dialog"));
    if (task) await moveTaskToDate(task, "", "anytime");
  });
  $("move-custom-date-btn").addEventListener("click", async () => {
    const task = allLoadedTasks().get(state.movingTaskId);
    const d = $("move-custom-date").value;
    const slot = $("move-slot-select").value;
    closeDialog($("move-dialog"));
    if (task && d) await moveTaskToDate(task, d, slot);
  });

  // Day Adjust Modal
  $("day-dialog-form").addEventListener("submit", saveDayDialog);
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
      closeDialog($("day-dialog"));
      await loadBoard({ silent: true });
      showToast("Reset day to routine default.", { tone: "ok" });
    } catch (err) {
      showToast(err.message || "Could not reset day.", { tone: "danger" });
    }
  });

  // Preset Modal
  $("preset-dialog-form").addEventListener("submit", savePresetDialog);
  $("pd-delete-btn").addEventListener("click", async () => {
    const id = $("pd-id").value;
    closeDialog($("preset-dialog"));
    const ok = await confirmDialog({
      title: "Delete routine preset?",
      message: "Your scheduled tasks will stay intact.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    try {
      await apiFetch(`/api/presets/${encodeURIComponent(id)}`, { method: "DELETE" });
      await loadBoard({ silent: true });
      showToast("Routine deleted.", { tone: "ok" });
    } catch (err) {
      showToast(err.message || "Could not delete routine.", { tone: "danger" });
    }
  });

  // Advisor Controls
  $("advisor-cancel-btn").addEventListener("click", async () => {
    if (state.advisorAbortController) state.advisorAbortController.abort();
    if (state.activeThreadId) {
      apiFetch(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}/cancel`, { method: "POST" }).catch(
        () => {},
      );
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
      showToast(err.message || "Could not start new chat.", { tone: "danger" });
    }
  });
  $("chat-thread-select").addEventListener("change", (e) => {
    if (e.target.value) loadAdvisorThread(e.target.value);
  });
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    const ok = await confirmDialog({
      title: "Delete chat thread?",
      message: "This removes the conversation history (your schedule tasks are untouched).",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    await apiFetch(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}`, { method: "DELETE" });
    state.activeThreadId = "";
    await ensureAdvisorThreadsLoaded();
  });

  // Clipboard image/PDF paste for Guided Plan Step 2 (Task Modal paste is handled by attachAutofillPane)
  document.addEventListener("paste", (e) => {
    if ($("app-shell")?.hidden) return;
    if (!document.querySelector("dialog:modal") && state.activeTab === "plan" && state.plan.step === 2) {
      const file = extractPastedMediaFile(e.clipboardData);
      if (file) {
        e.preventDefault();
        setPlanDumpFile(file);
      }
    }
  });

  // Global Keyboard Shortcuts (Ctrl/Cmd+., a, Esc, ? handled by initAdvisorDrawer & initShortcutsDialog)
  document.addEventListener("keydown", (e) => {
    if ($("app-shell")?.hidden) return;
    if (document.querySelector("dialog:modal")) return;
    const tag = (document.activeElement?.tagName || "").toLowerCase();
    const inEditable =
      tag === "input" || tag === "textarea" || tag === "select" || document.activeElement?.isContentEditable;
    if (inEditable || e.metaKey || e.ctrlKey || e.altKey) return;

    if (e.key === "1") {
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
        $("quick-add-title")?.focus();
      } else {
        openTaskDialog(null, state.today);
      }
    } else if (e.key === "p") {
      e.preventDefault();
      switchTab("plan");
    }
  });
}

// ── Bootstrap & Service Worker ───────────────────────────────────────────────

async function bootstrapSession() {
  try {
    const pub = await apiFetch("/api/public-config").catch(() => null);
    if (pub) {
      state.googleClientId = pub.google_oauth_client_id || pub.google_client_id || "";
      state.devBypass = Boolean(pub.dev_bypass_active);
    }

    const boot = await fetchBootstrap();
    if (!boot.authenticated) {
      if (boot.status === 0 && boot.error) {
        setOfflineStatus(true);
        showToast("Host appears asleep or offline.", { tone: "warn" });
        return;
      }
      showAuthGate();
      return;
    }

    state.user = boot.user;
    offlineQueue.setUserScope(state.user?.id);
    await offlineQueue.claimUnowned(state.user.email);
    state.suite = boot.suite || {};
    $("auth-view").hidden = true;
    $("app-shell").hidden = false;
    renderSuiteSwitcher();

    readHash();
    await refreshOfflineQueueCount();
    await loadBoard();
    switchTab(state.activeTab, { updateHash: false });
    if (_advisorDrawer?.isOpen()) {
      ensureAdvisorThreadsLoaded();
    }
    flushOfflineQueue();
  } catch (err) {
    if (err.offline) {
      setOfflineStatus(true);
      showToast("Host appears asleep or offline.", { tone: "warn" });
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
