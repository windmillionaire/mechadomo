import { renderMarkdown } from "/static/markdown.js?v=3";

const ICON_PATHS = {
  "arrow-left": "M13 8H3M7 4L3 8l4 4",
  "arrow-right": "M3 8h10M9 4l4 4-4 4",
  "arrow-up": "M8 13V3M4 7l4-4 4 4",
  "arrow-down": "M8 3v10M4 9l4 4 4-4",
  "arrow-up-right": "M5 11L11 5M6 5h5v5",
  "chevron-left": "M10 3.5L5.5 8 10 12.5",
  "chevron-right": "M6 3.5L10.5 8 6 12.5",
  check: "M3.5 8.5L6.5 11.5L12.5 4.5",
  close: "M4 4l8 8M12 4l-8 8",
};

function makeIconSvg(kind, extraClass = "") {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  const isSm = extraClass.includes("ui-icon-sm");
  svg.setAttribute("class", extraClass ? `ui-icon ${extraClass}` : "ui-icon");
  svg.setAttribute("width", isSm ? "12" : "14");
  svg.setAttribute("height", isSm ? "12" : "14");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", kind === "check" ? "2.1" : "1.85");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", ICON_PATHS[kind] || ICON_PATHS["arrow-right"]);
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

function setLabelWithRobotIcon(btn, label) {
  const span = document.createElement("span");
  span.textContent = label;
  btn.replaceChildren(makeRobotIcon(14), span);
}

const LS = {
  advisorWidth: "picks.advisorWidthPx",
  advisorOpen: "picks.advisorOpen",
  medium: "picks.medium",
};

const PROPOSAL_FENCE = "picks-proposal";

const state = {
  user: null,
  suite: null,
  publicConfig: null,
  capabilities: { tmdb_configured: false, gemini_configured: false },
  sync: null,
  medium: localStorage.getItem(LS.medium) === "movie" ? "movie" : "book",
  tab: "explore",
  taste: null,
  trails: [],
  activeTrail: null,
  activeStepId: "",
  refiners: {
    length: "",
    era: "",
    familiarity: "",
    mood: "",
    include_shelf: false,
  },
  shelfStatus: "want",
  shelfRating: "",
  shelfGenre: "",
  shelfSearch: "",
  shelfItems: [],
  shelfGenres: null,
  advisorOpen: false,
  advisorThreads: [],
  advisorThreadId: "",
  advisorMessages: [],
  advisorStreaming: false,
  advisorAutoScroll: true,
  pendingDeletes: new Map(),
  toastTimer: null,
};

let _advisorThreadsInFlight = null;
let _gsiInitialized = false;
let _darkModeQuery = null;

const $ = (id) => document.getElementById(id);

function applyAutofillGuards(el) {
  el.setAttribute("autocomplete", "off");
  el.setAttribute("data-1p-ignore", "true");
  el.setAttribute("data-lpignore", "true");
  el.setAttribute("data-bwignore", "true");
  el.setAttribute("data-form-type", "other");
  return el;
}

// ── Popover & Dialog Fallbacks ───────────────────────────────────────────────

const HAS_NATIVE_POPOVER = Object.hasOwn(HTMLElement.prototype, "popover");

function showPopoverSafe(el) {
  if (!el) return;
  if (HAS_NATIVE_POPOVER && typeof el.showPopover === "function") {
    try {
      if (!el.matches(":popover-open")) el.showPopover();
    } catch {
      el.classList.add(":popover-open");
    }
  } else {
    el.classList.add(":popover-open");
  }
}

function hidePopoverSafe(el) {
  if (!el) return;
  if (HAS_NATIVE_POPOVER && typeof el.hidePopover === "function") {
    try {
      if (el.matches(":popover-open")) el.hidePopover();
    } catch {
      el.classList.remove(":popover-open");
    }
  } else {
    el.classList.remove(":popover-open");
  }
}

function wirePopoverAnchorFallback(btn, pop) {
  if (!btn || !pop) return;
  const position = () => {
    const rect = btn.getBoundingClientRect();
    pop.style.setProperty("--suite-pop-top", `${Math.round(rect.bottom + 6)}px`);
    pop.style.setProperty("--suite-pop-right", `${Math.max(8, Math.round(window.innerWidth - rect.right))}px`);
  };
  pop.addEventListener("toggle", (e) => {
    if (e.newState === "open") position();
  });
  window.addEventListener("resize", () => {
    if (pop.matches(":popover-open") || pop.classList.contains(":popover-open")) position();
  });
  if (!HAS_NATIVE_POPOVER) {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const open = pop.classList.toggle(":popover-open");
      if (open) position();
    });
    document.addEventListener("click", (e) => {
      if (!pop.contains(e.target) && e.target !== btn) {
        pop.classList.remove(":popover-open");
      }
    });
  }
}

function wireDialogLightDismissFallback(dialog) {
  if (!dialog || "closedBy" in HTMLDialogElement.prototype) return;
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

function confirmModal(title, message, okLabel = "Confirm") {
  const dlg = $("confirm-dialog");
  $("confirm-dialog-title").textContent = title;
  $("confirm-dialog-body").textContent = message;
  $("confirm-dialog-ok").querySelector("span").textContent = okLabel;
  dlg.returnValue = "";
  return new Promise((resolve) => {
    const onClose = () => {
      dlg.removeEventListener("close", onClose);
      const val = dlg.returnValue;
      dlg.returnValue = "";
      resolve(val === "confirm");
    };
    dlg.addEventListener("close", onClose);
    dlg.showModal();
  });
}

// ── Toast & Undo Delete Queue ────────────────────────────────────────────────

function showToast(message, { undoLabel = "", onUndo = null, durationMs = 4500 } = {}) {
  const pop = $("toast-popover");
  if (!pop) return;
  if (state.toastTimer) {
    clearTimeout(state.toastTimer);
    state.toastTimer = null;
  }
  pop.replaceChildren();
  const span = document.createElement("span");
  span.textContent = message;
  pop.append(span);

  if (undoLabel && typeof onUndo === "function") {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "toast-undo-btn";
    btn.textContent = undoLabel;
    btn.addEventListener("click", () => {
      if (state.toastTimer) clearTimeout(state.toastTimer);
      hidePopoverSafe(pop);
      onUndo();
    });
    pop.append(btn);
  }
  showPopoverSafe(pop);

  const scheduleHide = () => {
    state.toastTimer = window.setTimeout(() => {
      if (document.querySelector("dialog:modal")) {
        scheduleHide();
        return;
      }
      hidePopoverSafe(pop);
    }, durationMs);
  };
  pop.onmouseenter = () => {
    if (state.toastTimer) clearTimeout(state.toastTimer);
  };
  pop.onmouseleave = scheduleHide;
  scheduleHide();
}

function flushPendingDeletes() {
  const entries = Array.from(state.pendingDeletes.entries());
  state.pendingDeletes.clear();
  for (const [, entry] of entries) {
    clearTimeout(entry.timer);
    fetch(entry.url, { method: "DELETE", keepalive: true }).catch(() => undefined);
  }
}

function queueUndoDelete(key, url, label, restoreFn) {
  const timer = window.setTimeout(() => {
    state.pendingDeletes.delete(key);
    fetch(url, { method: "DELETE", keepalive: true }).catch(() => undefined);
  }, 5000);
  state.pendingDeletes.set(key, { url, timer });
  showToast(label, {
    undoLabel: "Undo",
    durationMs: 5000,
    onUndo: () => {
      const pending = state.pendingDeletes.get(key);
      if (pending) {
        clearTimeout(pending.timer);
        state.pendingDeletes.delete(key);
      }
      restoreFn();
    },
  });
}

// ── Fetch Helper ─────────────────────────────────────────────────────────────

async function apiJson(path, options = {}) {
  const opts = {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  };
  const res = await fetch(path, opts);
  if (res.status === 401) {
    showAuthGate();
    throw new Error("Sign in required.");
  }
  const text = await res.text();
  let data = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { detail: text };
  }
  if (!res.ok) {
    throw new Error(data.detail || data.error || `Request failed (${res.status})`);
  }
  return data;
}

// ── Auth & Suite Switcher ────────────────────────────────────────────────────

function renderGoogleButton() {
  const slot = $("google-signin-slot");
  const cid = state.publicConfig?.google_oauth_client_id;
  if (!slot || !cid || !window.google?.accounts?.id) return;
  slot.replaceChildren();
  const isDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  if (!_gsiInitialized) {
    window.google.accounts.id.initialize({
      client_id: cid,
      callback: async (resp) => {
        try {
          $("auth-error").hidden = true;
          const data = await apiJson("/api/auth/google", {
            method: "POST",
            body: JSON.stringify({ credential: resp.credential }),
          });
          await onSignedIn(data);
        } catch (err) {
          $("auth-error").textContent = err.message || "Sign-in failed.";
          $("auth-error").hidden = false;
        }
      },
    });
    _gsiInitialized = true;
  }
  window.google.accounts.id.renderButton(slot, {
    type: "standard",
    size: "large",
    theme: isDark ? "filled_black" : "outline",
    text: "signin_with",
    shape: "rectangular",
  });
}

function initGoogleSignIn() {
  if (!_darkModeQuery) {
    _darkModeQuery = window.matchMedia("(prefers-color-scheme: dark)");
    _darkModeQuery.addEventListener("change", () => {
      if (!$("auth-view").hidden) renderGoogleButton();
    });
  }
  const tryRender = () => {
    if (window.google?.accounts?.id) {
      renderGoogleButton();
    } else {
      window.setTimeout(tryRender, 180);
    }
  };
  tryRender();
}

function showAuthGate() {
  state.user = null;
  state.suite = null;
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  if (state.publicConfig?.dev_bypass_active) {
    $("dev-login-wrap").hidden = false;
  }
  initGoogleSignIn();
}

function renderSuiteSwitcher() {
  const list = $("suite-app-list");
  const footer = $("suite-popover-footer");
  const appsSection = $("suite-apps-section");
  if (!list) return;
  list.replaceChildren();
  footer.replaceChildren();
  footer.hidden = true;

  const apps = state.suite?.suite_apps || [];
  if (appsSection) appsSection.hidden = apps.length === 0;
  for (const app of apps) {
    const li = document.createElement("li");
    const a = document.createElement("a");
    a.className = "suite-app-link";
    a.href = app.url || "/";
    if (app.is_current || app.key === "picks") a.setAttribute("aria-current", "page");
    const dot = document.createElement("span");
    dot.className = "suite-dot";
    const dotLight = app.accent_light || app.accent?.light;
    const dotDark = app.accent_dark || app.accent?.dark;
    if (dotLight) dot.style.setProperty("--dot-light", dotLight);
    if (dotDark) dot.style.setProperty("--dot-dark", dotDark);
    const label = document.createElement("span");
    label.textContent = app.name || app.key;
    a.append(dot, label);
    li.append(a);
    list.append(li);
  }

  const wakeOrigin = state.suite?.wake_origin || "";
  if (wakeOrigin) {
    footer.hidden = false;
    const hub = document.createElement("a");
    hub.className = "suite-app-link";
    hub.href = wakeOrigin;
    hub.target = "_blank";
    hub.rel = "noopener noreferrer";
    const hubLbl = document.createElement("span");
    hubLbl.textContent = "Wake Hub";
    hub.append(hubLbl, makeIconSvg("arrow-up-right"));
    footer.append(hub);
    if (state.suite?.is_admin) {
      const adm = document.createElement("a");
      adm.className = "suite-app-link";
      adm.href = `${wakeOrigin}/admin`;
      adm.target = "_blank";
      adm.rel = "noopener noreferrer";
      const admLbl = document.createElement("span");
      admLbl.textContent = "Manage Allowlists";
      adm.append(admLbl, makeIconSvg("arrow-up-right"));
      footer.append(adm);
    }
  }
}

async function onSignedIn(payload) {
  state.user = payload.user;
  state.suite = payload.suite || null;
  state.capabilities = payload.capabilities || state.capabilities;
  state.sync = payload.sync || null;

  $("auth-view").hidden = true;
  $("app-shell").hidden = false;
  $("suite-account-user").textContent = state.user.email || "";
  $("suite-account-user").hidden = !state.user.email;

  renderSuiteSwitcher();
  applyMediumUi();
  restoreAdvisorState();
  applyHashState({ resetDefaults: false });
  await refreshAllData();
}

async function signOut() {
  flushPendingDeletes();
  try {
    await fetch("/api/auth/logout", { method: "POST" });
  } catch {
    // ignore
  }
  if (navigator.serviceWorker?.controller) {
    navigator.serviceWorker.controller.postMessage({ type: "CLEAR_CACHES" });
  }
  showAuthGate();
}

// ── URL Hash State ───────────────────────────────────────────────────────────

function syncHash() {
  const params = new URLSearchParams();
  if (state.tab !== "explore") params.set("tab", state.tab);
  if (state.medium !== "book") params.set("m", state.medium);
  if (state.tab === "explore" && state.activeTrail) {
    params.set("trail", state.activeTrail.id);
    if (state.activeStepId) params.set("step", state.activeStepId);
  }
  const next = params.toString() ? `#${params.toString()}` : "";
  if (window.location.hash !== next) {
    history.replaceState(null, "", next || window.location.pathname);
  }
}

function applyHashState({ resetDefaults = true } = {}) {
  const raw = window.location.hash.replace(/^#/, "");
  const params = new URLSearchParams(raw);
  const tab = params.get("tab") || (resetDefaults ? "explore" : state.tab);
  const medium = params.get("m") || (resetDefaults ? state.medium : state.medium);
  if (medium === "book" || medium === "movie") {
    state.medium = medium;
    localStorage.setItem(LS.medium, medium);
  }
  setActiveTab(["explore", "shelf", "taste"].includes(tab) ? tab : "explore", { updateHash: false });
  const trailId = params.get("trail");
  if (trailId && state.tab === "explore") {
    openTrail(trailId, params.get("step") || "");
  } else if (resetDefaults) {
    state.activeTrail = null;
    state.activeStepId = "";
    renderExploreView();
  }
}

// ── Medium & Tab Switching ───────────────────────────────────────────────────

function applyMediumUi() {
  const isBook = state.medium === "book";
  document.querySelectorAll(".medium-btn").forEach((btn) => {
    const active = btn.dataset.medium === state.medium;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
  $("explore-hero-title").textContent = "Suggestions";
  $("seed-input").placeholder = isBook
    ? "Something like The Hot Rock meets Pachinko, or tight 1970s crime..."
    : "Tight 95-minute Korean thriller, neon 80s noir, or dry comedy...";
  $("shelf-heading").textContent = "Library";
  $("pill-consumed-label").textContent = isBook ? "Read" : "Watched";
  $("taste-heading").textContent = "Settings";
  $("include-shelf-toggle").nextElementSibling.textContent = isBook
    ? "Include my unread books"
    : "Include my unwatched movies";
}

function setActiveTab(tab, { updateHash = true } = {}) {
  state.tab = tab;
  document.querySelectorAll(".tab-btn, .mobile-nav-btn").forEach((btn) => {
    const active = btn.dataset.tab === tab;
    btn.classList.toggle("active", active);
    if (active) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  });
  $("panel-explore").hidden = tab !== "explore";
  $("panel-shelf").hidden = tab !== "shelf";
  $("panel-taste").hidden = tab !== "taste";
  if (updateHash) syncHash();
  if (tab === "shelf") loadShelf();
  if (tab === "taste") renderTasteTab();
}

async function setMedium(medium) {
  if (medium !== "book" && medium !== "movie") return;
  if (state.medium === medium) return;
  state.medium = medium;
  localStorage.setItem(LS.medium, medium);
  state.activeTrail = null;
  state.activeStepId = "";
  state.shelfGenre = "";
  state.shelfGenres = null;
  applyMediumUi();
  syncHash();
  await refreshAllData();
}

// ── Data Loading ─────────────────────────────────────────────────────────────

async function refreshAllData() {
  try {
    const data = await apiJson(`/api/taste?medium=${encodeURIComponent(state.medium)}`);
    state.taste = data.taste;
    state.trails = data.trails || [];
    state.sync = data.sync || state.sync;
    renderSyncBadges();
    renderExploreView();
    renderTasteTab();
    populateShelfGenres();
    updateCountsUi();
    if (state.tab === "shelf") {
      await loadShelf();
    }
  } catch (err) {
    showToast(err.message || "Failed to load data.");
  }
}

function updateCountsUi() {
  const counts = state.taste?.counts || { want: 0, consumed: 0, passed: 0 };
  const wantBadge = $("desktop-want-badge");
  wantBadge.textContent = String(counts.want);
  wantBadge.hidden = counts.want === 0;
  $("pill-want-count").textContent = String(counts.want);
  $("pill-consumed-count").textContent = String(counts.consumed);
  $("pill-passed-count").textContent = String(counts.passed);
  const word = state.medium === "book" ? "books" : "movies";
  $("shelf-subheading").textContent = `${state.taste?.total || 0} ${word} tracked (${counts.consumed} ${state.medium === "book" ? "read" : "watched"}, ${counts.want} up next)`;
}

function renderSyncBadges() {
  const s = state.sync;
  const cardBadge = $("sync-status-badge");
  const cardTitle = $("sync-card-title");
  const metaRows = $("sync-meta-rows");
  const pendingList = $("sync-pending-list");
  const pullBtn = $("sync-pull-btn");
  const fullPullBtn = $("sync-full-pull-btn");
  const flushBtn = $("sync-flush-btn");

  if (!s || !s.configured) {
    cardTitle.textContent = "External Sync Connector";
    cardBadge.className = "badge";
    cardBadge.textContent = "Not configured";
    metaRows.textContent = "Optional: drop a personal connector hook in data/custom_sync_hook.py to enable automatic two-way sync.";
    pendingList.hidden = true;
    pullBtn.hidden = true;
    fullPullBtn.hidden = true;
    flushBtn.hidden = true;
    return;
  }

  cardTitle.textContent = s.name || "External Sync Connector";
  pullBtn.hidden = false;
  fullPullBtn.hidden = false;
  flushBtn.hidden = (s.pending_count + s.error_count) === 0;

  if (!s.ready) {
    cardBadge.className = "pill pill-warn";
    cardBadge.textContent = "Setup needed";
  } else if (s.syncing) {
    cardBadge.className = "pill pill-accent";
    cardBadge.textContent = "Syncing...";
  } else if (s.error_count > 0) {
    cardBadge.className = "pill pill-danger";
    cardBadge.textContent = `${s.error_count} sync error${s.error_count > 1 ? "s" : ""}`;
  } else if (s.pending_count > 0) {
    cardBadge.className = "pill pill-warn";
    cardBadge.textContent = `${s.pending_count} pending`;
  } else {
    cardBadge.className = "pill pill-ok";
    cardBadge.textContent = "Connected";
  }

  metaRows.replaceChildren();
  const lines = [];
  if (s.ready_detail && !s.ready) lines.push(s.ready_detail);
  lines.push(`Last pull: ${s.last_pull_at ? formatShortTime(s.last_pull_at) : "Never"}`);
  lines.push(`Last push: ${s.last_push_at ? formatShortTime(s.last_push_at) : "Never"}`);
  if (s.last_error) lines.push(`Last error: ${s.last_error}`);
  for (const line of lines) {
    const d = document.createElement("div");
    d.textContent = line;
    metaRows.append(d);
  }

  if ((s.pending_items || []).length > 0) {
    pendingList.hidden = false;
    pendingList.replaceChildren();
    for (const item of s.pending_items) {
      const row = document.createElement("div");
      row.textContent = `${item.title} (${item.rating || "unrated"}) — ${item.status}${item.error ? `: ${item.error}` : ""}`;
      pendingList.append(row);
    }
  } else {
    pendingList.hidden = true;
  }
}

function formatShortTime(iso) {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
  } catch {
    return iso;
  }
}

// ── Explore Home & Active Trail ──────────────────────────────────────────────

function renderExploreView() {
  const hasTrail = Boolean(state.activeTrail);
  $("explore-home").hidden = hasTrail;
  $("trail-view").hidden = !hasTrail;
  $("explore-loading").hidden = true;
  if (hasTrail) {
    renderTrailView();
  } else {
    renderExploreHome();
  }
}

function renderExploreHome() {
  // Genres Grid
  const grid = $("genres-grid");
  grid.replaceChildren();
  const genres = [...(state.taste?.genres || [])];
  for (const g of genres) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "genre-card";
    const top = document.createElement("div");
    top.className = "genre-card-top";
    const name = document.createElement("span");
    name.className = "genre-card-name";
    name.textContent = g.name;
    top.append(name);
    if (g.count > 0) {
      const count = document.createElement("span");
      count.className = "muted tiny num";
      count.textContent = String(g.count);
      top.append(count);
    }
    btn.append(top);
    if (g.sample_greats?.length) {
      const sub = document.createElement("div");
      sub.className = "genre-card-samples";
      sub.textContent = `Loved: ${g.sample_greats.join(", ")}`;
      btn.append(sub);
    }
    btn.addEventListener("click", () => startExploration({ genre: g.name }));
    grid.append(btn);
  }

  // Recent Trails
  const recentSec = $("recent-trails-section");
  const recentList = $("recent-trails-list");
  recentList.replaceChildren();
  if (state.trails.length > 0) {
    recentSec.hidden = false;
    for (const t of state.trails.slice(0, 6)) {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "trail-resume-card";
      const title = document.createElement("strong");
      title.textContent = t.title;
      const meta = document.createElement("span");
      meta.className = "muted tiny";
      meta.textContent = `${t.step_count || 1} step${(t.step_count || 1) === 1 ? "" : "s"} · ${formatShortTime(t.updated_at)}`;
      card.append(title, meta);
      card.addEventListener("click", () => openTrail(t.id));
      recentList.append(card);
    }
  } else {
    recentSec.hidden = true;
  }

  // Branch from Great favorites
  const favSec = $("favorites-seed-section");
  const favWrap = $("favorites-seed-chips");
  favWrap.replaceChildren();
  const greats = state.taste?.sample_greats || [];
  if (greats.length > 0) {
    favSec.hidden = false;
    for (const item of greats.slice(0, 10)) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "seed-fav-chip";
      btn.textContent = item.title;
      btn.addEventListener("click", () => {
        startExploration({
          query: `Books/movies with the craft and appeal of ${item.title} (${item.creator || "favorite"})`,
          genre: (item.genres && item.genres[0]) || "",
        });
      });
      favWrap.append(btn);
    }
  } else {
    favSec.hidden = true;
  }
}

async function openTrail(trailId, stepId = "") {
  try {
    const data = await apiJson(`/api/trails/${encodeURIComponent(trailId)}`);
    state.activeTrail = data.trail;
    const steps = data.trail.steps || [];
    state.activeStepId =
      (stepId && steps.some((s) => s.id === stepId) ? stepId : steps[steps.length - 1]?.id) || "";
    renderExploreView();
    syncHash();
  } catch (err) {
    showToast(err.message || "Could not load trail.");
  }
}

function setExploreLoading(loading, title = "Curating 4 picks...", sub = "") {
  $("explore-loading-title").textContent = title;
  if (sub) $("explore-loading-sub").textContent = sub;
  $("explore-loading").hidden = !loading;
  if (loading) {
    $("explore-home").hidden = true;
    $("trail-view").hidden = true;
  }
}

async function startExploration({ genre = "", query = "", surprise = false } = {}) {
  const label = genre || (surprise ? "a surprise direction" : query.slice(0, 40) || state.medium);
  setExploreLoading(
    true,
    `Curating 4 ${state.medium === "book" ? "books" : "movies"} for ${label}...`,
    "Checking your ratings, filtering out what you've already seen, and verifying metadata."
  );
  try {
    const data = await apiJson("/api/explore/start", {
      method: "POST",
      body: JSON.stringify({
        medium: state.medium,
        genre,
        query,
        surprise,
        refiners: { ...state.refiners },
      }),
    });
    state.activeTrail = data.trail;
    state.activeStepId = data.active_step?.id || "";
    const listData = await apiJson(`/api/trails?medium=${encodeURIComponent(state.medium)}`);
    state.trails = listData.trails || state.trails;
    renderExploreView();
    syncHash();
  } catch (err) {
    renderExploreView();
    showToast(err.message || "Could not generate picks.");
  }
}

async function refineExploration({
  steerPrompt = "",
  label = "",
  anchorTitle = "",
  anchorCreator = "",
  reroll = false,
} = {}) {
  if (!state.activeTrail) return;
  const targetDesc = anchorTitle
    ? `more like ${anchorTitle}`
    : reroll
      ? "4 fresh alternatives"
      : label || steerPrompt || "refined picks";
  setExploreLoading(true, `Dealing ${targetDesc}...`, "Keeping your trail history so nothing repeats.");
  try {
    const data = await apiJson("/api/explore/refine", {
      method: "POST",
      body: JSON.stringify({
        trail_id: state.activeTrail.id,
        parent_step_id: state.activeStepId,
        label,
        steer_prompt: steerPrompt,
        anchor_title: anchorTitle,
        anchor_creator: anchorCreator,
        reroll,
        refiners: { ...state.refiners },
      }),
    });
    state.activeTrail = data.trail;
    state.activeStepId = data.active_step?.id || "";
    renderExploreView();
    syncHash();
  } catch (err) {
    renderExploreView();
    showToast(err.message || "Could not refine picks.");
  }
}

function getActiveStep() {
  const steps = state.activeTrail?.steps || [];
  return steps.find((s) => s.id === state.activeStepId) || steps[steps.length - 1] || null;
}

function buildLineage(steps, activeStep) {
  if (!activeStep) return [];
  const byId = new Map(steps.map((s) => [s.id, s]));
  const chain = [];
  let cur = activeStep;
  const guard = new Set();
  while (cur && !guard.has(cur.id)) {
    guard.add(cur.id);
    chain.push(cur);
    cur = cur.parent_step_id ? byId.get(cur.parent_step_id) : null;
  }
  return chain.reverse();
}

function renderTrailView() {
  const trail = state.activeTrail;
  const step = getActiveStep();
  if (!trail || !step) return;

  $("trail-title").textContent = trail.title;
  $("trail-meta").textContent = `${trail.medium === "book" ? "Books" : "Movies"} · ${step.label}`;

  // Breadcrumbs
  const crumbs = $("trail-breadcrumbs");
  crumbs.replaceChildren();
  const lineage = buildLineage(trail.steps || [], step);
  lineage.forEach((s, idx) => {
    if (idx > 0) {
      const sep = document.createElement("span");
      sep.className = "crumb-sep";
      sep.setAttribute("aria-hidden", "true");
      sep.append(makeIconSvg("chevron-right", "ui-icon-sm"));
      crumbs.append(sep);
    }
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `crumb-btn${s.id === step.id ? " active" : ""}`;
    btn.textContent = s.label;
    btn.addEventListener("click", () => {
      state.activeStepId = s.id;
      renderTrailView();
      syncHash();
    });
    crumbs.append(btn);
  });

  // Pivot chips
  const pivotWrap = $("pivot-chips");
  pivotWrap.replaceChildren();
  for (const chip of step.pivot_chips || []) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "pivot-chip";
    btn.textContent = chip;
    btn.addEventListener("click", () => refineExploration({ steerPrompt: chip, label: chip }));
    pivotWrap.append(btn);
  }

  // Picks Grid (hide cards already marked Read/Watched or Passed)
  const grid = $("picks-grid");
  grid.replaceChildren();
  const visiblePicks = (step.picks || []).filter((p) => {
    const st = p._loggedStatus || p.library_status || "";
    return st !== "consumed" && st !== "passed";
  });
  if (!visiblePicks.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    const msg = document.createElement("p");
    msg.textContent = "All suggestions in this round are handled — deal 4 fresh picks or refine above.";
    const rerollNow = document.createElement("button");
    rerollNow.type = "button";
    rerollNow.className = "btn btn-ai btn-sm";
    rerollNow.style.marginTop = "0.75rem";
    setLabelWithRobotIcon(rerollNow, "Reroll 4");
    rerollNow.addEventListener("click", () => refineExploration({ reroll: true }));
    empty.append(msg, rerollNow);
    grid.append(empty);
    return;
  }
  for (const pick of visiblePicks) {
    grid.append(buildPickCard(pick));
  }
}

function buildPickCard(pick) {
  const isBook = pick.medium === "book";
  const isAdded = Boolean(
    pick.on_shelf || pick._loggedStatus === "want" || pick.library_status === "want"
  );
  const card = document.createElement("article");
  card.className = "pick-card";
  if (isAdded) {
    card.classList.add("is-logged");
  }

  const top = document.createElement("div");
  top.className = "pick-top";

  if (pick.cover_url) {
    const img = document.createElement("img");
    img.className = "pick-cover";
    img.src = pick.cover_url;
    img.alt = `${pick.title} cover`;
    img.loading = "lazy";
    img.onerror = () => img.remove();
    top.append(img);
  } else {
    const ph = document.createElement("div");
    ph.className = "pick-cover-placeholder";
    ph.textContent = isBook ? "Book" : "Film";
    top.append(ph);
  }

  const head = document.createElement("header");
  head.className = "pick-header";

  const badges = document.createElement("div");
  badges.className = "pick-badges";
  for (const g of (pick.genres || []).slice(0, 2)) {
    const b = document.createElement("span");
    b.className = "badge";
    b.textContent = g;
    badges.append(b);
  }
  if (isAdded) {
    const shelfBadge = document.createElement("span");
    shelfBadge.className = "pill pill-ok";
    shelfBadge.textContent = "In Library";
    badges.append(shelfBadge);
  }
  head.append(badges);

  const h3 = document.createElement("h3");
  h3.className = "pick-title";
  h3.textContent = pick.title;
  head.append(h3);

  const bylineParts = [
    pick.creator,
    pick.release_year ? String(pick.release_year) : "",
    pick.runtime_or_pages || "",
  ].filter(Boolean);
  const byline = document.createElement("div");
  byline.className = "pick-byline";
  byline.textContent = bylineParts.join(" · ");
  head.append(byline);

  if (pick.subgenre) {
    const subg = document.createElement("div");
    subg.className = "muted tiny";
    subg.textContent = pick.subgenre;
    head.append(subg);
  }

  top.append(head);
  card.append(top);

  if (pick.why_it_fits) {
    const why = document.createElement("p");
    why.className = "pick-why";
    why.textContent = pick.why_it_fits;
    card.append(why);
  }

  if (pick.description) {
    const desc = document.createElement("p");
    desc.className = "pick-desc";
    desc.textContent = pick.description;
    card.append(desc);
  }

  if (pick.vibe_tags?.length) {
    const vibes = document.createElement("div");
    vibes.className = "pick-vibe-line";
    vibes.textContent = pick.vibe_tags.join(" · ");
    card.append(vibes);
  }

  if (!isBook && pick.trailer_url) {
    const links = document.createElement("div");
    links.className = "pick-links";
    const a = document.createElement("a");
    a.href = pick.trailer_url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    const lbl = document.createElement("span");
    lbl.textContent = "Trailer";
    a.append(lbl, makeIconSvg("arrow-up-right", "ui-icon-sm"));
    links.append(a);
    card.append(links);
  }

  // Footer Actions
  const footer = document.createElement("footer");
  footer.className = "pick-footer";

  const actionRow = document.createElement("div");
  actionRow.className = "pick-action-row";

  const moreBtn = document.createElement("button");
  moreBtn.type = "button";
  moreBtn.className = "btn btn-ai btn-sm";
  setLabelWithRobotIcon(moreBtn, "More like this");
  moreBtn.addEventListener("click", () =>
    refineExploration({
      anchorTitle: pick.title,
      anchorCreator: pick.creator || "",
      label: `Like ${pick.title}`,
      steerPrompt: `Find 4 picks with the specific appeal of ${pick.title}`,
    })
  );

  const addBtn = document.createElement("button");
  addBtn.type = "button";
  addBtn.className = isAdded ? "btn btn-secondary btn-sm" : "btn btn-primary btn-sm";
  addBtn.disabled = isAdded;
  addBtn.textContent = isAdded ? "Added" : "Add";
  addBtn.addEventListener("click", () => savePickAction(pick, card, "want", ""));

  const consumedBtn = document.createElement("button");
  consumedBtn.type = "button";
  consumedBtn.className = "btn btn-secondary btn-sm";
  consumedBtn.textContent = isBook ? "Read" : "Watched";

  const passBtn = document.createElement("button");
  passBtn.type = "button";
  passBtn.className = "btn btn-ghost btn-sm";
  passBtn.textContent = "Pass";

  actionRow.append(moreBtn, addBtn, consumedBtn, passBtn);
  footer.append(actionRow);

  // Inline 1-tap Rating Strip (appears on Read / Watched)
  const ratingStrip = document.createElement("div");
  ratingStrip.className = "rating-strip";
  ratingStrip.setAttribute("role", "group");
  ratingStrip.setAttribute("aria-label", isBook ? "Rate book" : "Rate movie");
  ratingStrip.hidden = true;
  for (const [rating, emoji, tier] of [
    ["Great", "😁", "great"],
    ["Good", "🙂", "good"],
    ["Meh", "😐", "meh"],
    ["Bad", "😬", "bad"],
  ]) {
    const rb = document.createElement("button");
    rb.type = "button";
    rb.className = "rating-btn";
    rb.dataset.ratingTier = tier;
    const em = document.createElement("span");
    em.className = "rating-emoji";
    em.setAttribute("aria-hidden", "true");
    em.textContent = emoji;
    const lbl = document.createElement("span");
    lbl.textContent = rating;
    rb.append(em, lbl);
    rb.addEventListener("click", async () => {
      ratingStrip.hidden = true;
      await savePickAction(pick, card, "consumed", rating);
    });
    ratingStrip.append(rb);
  }
  footer.append(ratingStrip);

  // Inline Pass Reason Strip
  const passStrip = document.createElement("div");
  passStrip.className = "pass-strip";
  passStrip.hidden = true;
  const pLabel = document.createElement("span");
  pLabel.className = "muted tiny";
  pLabel.textContent = "Why pass?";
  passStrip.append(pLabel);
  for (const [code, label] of [
    ["not_mood", "Not the mood"],
    ["not_taste", "Not my taste"],
    ["too_long", "Too long"],
  ]) {
    const pb = document.createElement("button");
    pb.type = "button";
    pb.className = "rating-btn";
    pb.textContent = label;
    pb.addEventListener("click", async () => {
      passStrip.hidden = true;
      await savePickAction(pick, card, "passed", "", code);
    });
    passStrip.append(pb);
  }
  footer.append(passStrip);

  consumedBtn.addEventListener("click", () => {
    passStrip.hidden = true;
    ratingStrip.hidden = !ratingStrip.hidden;
  });
  passBtn.addEventListener("click", () => {
    ratingStrip.hidden = true;
    passStrip.hidden = !passStrip.hidden;
  });

  card.append(footer);
  return card;
}

async function savePickAction(pick, card, status, rating = "", passReason = "") {
  if (pick._saving) return;
  pick._saving = true;
  const prevState = {
    library_status: pick.library_status,
    _loggedStatus: pick._loggedStatus,
    on_shelf: pick.on_shelf,
  };
  // Apply optimistic UI update immediately so cards vanish / disable without waiting on network RTT
  pick.library_status = status;
  pick._loggedStatus = status;
  if (status === "want") {
    pick.on_shelf = true;
  }
  renderTrailView();

  try {
    const res = await apiJson("/api/library", {
      method: "POST",
      body: JSON.stringify({
        medium: pick.medium,
        title: pick.title,
        creator: pick.creator || "",
        translator: pick.translator || "",
        release_year: pick.release_year || null,
        genres: pick.genres || [],
        subgenre: pick.subgenre || "",
        description: pick.description || "",
        cover_url: pick.cover_url || "",
        trailer_url: pick.trailer_url || "",
        runtime_or_pages: pick.runtime_or_pages || "",
        status,
        rating,
        pass_reason: passReason,
        source: "explore",
        item_id: pick.library_id || null,
      }),
    });
    pick.library_id = res.item.id;
    if (status === "want") {
      showToast(`Added "${pick.title}" to Library.`);
    } else if (status === "consumed") {
      const verb = pick.medium === "book" ? "Read" : "Watched";
      const syncTarget = state.sync?.name || "connector";
      showToast(
        res.sync_queued
          ? `Logged "${pick.title}" (${rating || verb}) — syncing to ${syncTarget}.`
          : `Logged "${pick.title}" (${rating || verb}).`
      );
    } else {
      showToast(`Passed on "${pick.title}".`);
    }
    const tasteData = await apiJson(`/api/taste?medium=${encodeURIComponent(state.medium)}`);
    state.taste = tasteData.taste;
    state.sync = tasteData.sync;
    updateCountsUi();
    renderSyncBadges();
  } catch (err) {
    // Roll back optimistic state on error
    pick.library_status = prevState.library_status;
    pick._loggedStatus = prevState._loggedStatus;
    pick.on_shelf = prevState.on_shelf;
    renderTrailView();
    showToast(err.message || "Could not save item.");
  } finally {
    pick._saving = false;
  }
}

// ── Shelf & Library Tab ──────────────────────────────────────────────────────

const RATING_TIERS = [
  { value: "Great", emoji: "😁", tier: "great" },
  { value: "Good", emoji: "🙂", tier: "good" },
  { value: "Meh", emoji: "😐", tier: "meh" },
  { value: "Bad", emoji: "😬", tier: "bad" },
];

function renderShelfFilterControls() {
  const showRating = state.shelfStatus === "consumed" || state.shelfStatus === "all";
  if (!showRating && state.shelfRating) {
    state.shelfRating = "";
  }

  const ratingWrap = $("shelf-rating-pills");
  if (ratingWrap) {
    ratingWrap.hidden = !showRating;
    ratingWrap.replaceChildren();
    if (showRating) {
      for (const r of RATING_TIERS) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `shelf-rating-chip${state.shelfRating === r.value ? " active" : ""}`;
        btn.dataset.ratingTier = r.tier;
        btn.setAttribute("aria-pressed", String(state.shelfRating === r.value));
        const em = document.createElement("span");
        em.className = "rating-emoji";
        em.setAttribute("aria-hidden", "true");
        em.textContent = r.emoji;
        const lbl = document.createElement("span");
        lbl.textContent = r.value;
        btn.append(em, lbl);
        btn.addEventListener("click", () => {
          state.shelfRating = state.shelfRating === r.value ? "" : r.value;
          renderShelfFilterControls();
          loadShelf();
        });
        ratingWrap.append(btn);
      }
    }
  }

  const genreWrap = $("shelf-genre-pills");
  if (genreWrap) {
    genreWrap.replaceChildren();
    const rawGenres = Array.isArray(state.shelfGenres)
      ? state.shelfGenres
      : state.taste?.genres_by_status?.[state.shelfStatus] || [];
    const genres = [...rawGenres];
    if (state.shelfGenre && !genres.some((g) => g.name === state.shelfGenre)) {
      genres.unshift({ name: state.shelfGenre, count: 0 });
    }
    genreWrap.hidden = genres.length === 0;
    for (const g of genres) {
      const btn = document.createElement("button");
      btn.type = "button";
      const active = state.shelfGenre === g.name;
      btn.className = `shelf-genre-chip${active ? " active" : ""}`;
      btn.setAttribute("aria-pressed", String(active));
      const lbl = document.createElement("span");
      lbl.textContent = g.name;
      const cnt = document.createElement("span");
      cnt.className = "genre-chip-count num";
      cnt.textContent = String(g.count);
      btn.append(lbl, cnt);
      btn.addEventListener("click", () => {
        state.shelfGenre = state.shelfGenre === g.name ? "" : g.name;
        renderShelfFilterControls();
        loadShelf();
      });
      genreWrap.append(btn);
    }
  }

  const activeCount = (state.shelfRating ? 1 : 0) + (state.shelfGenre ? 1 : 0);
  const hasAnyFilterChoices = showRating || (genreWrap && !genreWrap.hidden);
  const toggleBtn = $("shelf-filters-toggle-btn");
  const drawer = $("shelf-filters-drawer");
  const badge = $("shelf-filters-badge");
  const footer = $("shelf-filters-footer");
  if (toggleBtn) {
    toggleBtn.classList.toggle("has-filters", activeCount > 0);
    toggleBtn.disabled = !hasAnyFilterChoices;
    if (!hasAnyFilterChoices && drawer && !drawer.hidden) {
      drawer.hidden = true;
      toggleBtn.setAttribute("aria-expanded", "false");
    }
  }
  if (badge) {
    badge.textContent = String(activeCount);
    badge.hidden = activeCount === 0;
  }
  if (footer) footer.hidden = activeCount === 0;
}

function populateShelfGenres() {
  renderShelfFilterControls();
}

async function loadShelf() {
  const params = new URLSearchParams({ medium: state.medium, limit: "300" });
  if (state.shelfStatus !== "all") params.set("status", state.shelfStatus);
  if (state.shelfRating) params.set("rating", state.shelfRating);
  if (state.shelfGenre) params.set("genre", state.shelfGenre);
  if (state.shelfSearch.trim()) params.set("search", state.shelfSearch.trim());
  try {
    const data = await apiJson(`/api/library?${params.toString()}`);
    state.shelfItems = data.items || [];
    state.shelfGenres = data.genres || [];
    renderShelfFilterControls();
    renderShelfList();
  } catch (err) {
    showToast(err.message || "Could not load library.");
  }
}

function renderShelfList() {
  const list = $("shelf-list");
  list.replaceChildren();
  if (!state.shelfItems.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent =
      state.shelfStatus === "want"
        ? "Your Next list is empty. Explore suggestions or import your library to fill it."
        : "No matching items in this view.";
    list.append(empty);
    return;
  }

  for (const item of state.shelfItems) {
    const card = document.createElement("article");
    card.className = "shelf-item-card";

    const main = document.createElement("div");
    main.className = "shelf-item-main";

    const head = document.createElement("div");
    head.className = "shelf-item-head";

    const title = document.createElement("span");
    title.className = "shelf-item-title";
    title.textContent = item.title;
    head.append(title);

    if (item.rating) {
      const rb = document.createElement("span");
      rb.className = item.rating === "Great" ? "pill pill-ok" : item.rating === "Bad" ? "pill pill-danger" : "badge";
      rb.textContent = item.rating;
      head.append(rb);
    }

    if (item.external_sync_status === "synced" && item.external_url) {
      const a = document.createElement("a");
      a.className = "pill pill-ok";
      a.href = item.external_url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      const lbl = document.createElement("span");
      lbl.textContent = "Synced";
      a.append(lbl, makeIconSvg("arrow-up-right", "ui-icon-sm"));
      head.append(a);
    } else if (item.external_sync_status === "pending") {
      const pb = document.createElement("span");
      pb.className = "pill pill-warn";
      pb.textContent = "Sync pending";
      head.append(pb);
    } else if (item.external_sync_status === "error") {
      const eb = document.createElement("span");
      eb.className = "pill pill-danger";
      eb.title = item.external_sync_error || "Sync failed";
      eb.textContent = "Sync error";
      head.append(eb);
    }
    main.append(head);

    const metaParts = [
      item.creator,
      item.release_year ? String(item.release_year) : "",
      ...(item.genres || []),
      item.subgenre || "",
    ].filter(Boolean);
    const meta = document.createElement("div");
    meta.className = "muted tiny";
    meta.textContent = metaParts.join(" · ");
    main.append(meta);

    if (item.notes || item.description) {
      const desc = document.createElement("p");
      desc.className = "tiny";
      desc.textContent = item.notes || item.description;
      main.append(desc);
    }

    const actions = document.createElement("div");
    actions.className = "shelf-item-actions";

    if (item.status !== "consumed") {
      const markBtn = document.createElement("button");
      markBtn.type = "button";
      markBtn.className = "btn btn-primary btn-sm";
      markBtn.textContent = item.medium === "book" ? "Mark Read" : "Mark Watched";
      markBtn.addEventListener("click", () => openItemDialog(item, { defaultStatus: "consumed" }));
      actions.append(markBtn);
    }

    const moreBtn = document.createElement("button");
    moreBtn.type = "button";
    moreBtn.className = "btn btn-ghost btn-sm";
    moreBtn.textContent = "Similar";
    moreBtn.addEventListener("click", () => {
      setActiveTab("explore");
      startExploration({
        query: `Recommendations inspired by ${item.title} (${item.creator || ""})`,
        genre: (item.genres && item.genres[0]) || "",
      });
    });

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.className = "btn btn-ghost btn-sm";
    editBtn.textContent = "Edit";
    editBtn.addEventListener("click", () => openItemDialog(item));

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-danger";
    delBtn.title = "Delete";
    delBtn.setAttribute("aria-label", `Delete ${item.title}`);
    delBtn.append(makeIconSvg("close"));
    delBtn.addEventListener("click", () => {
      const removed = item;
      state.shelfItems = state.shelfItems.filter((x) => x.id !== item.id);
      renderShelfList();
      queueUndoDelete(
        item.id,
        `/api/library/${encodeURIComponent(item.id)}`,
        `Deleted "${item.title}"`,
        () => {
          state.shelfItems.unshift(removed);
          renderShelfList();
        }
      );
    });

    actions.append(moreBtn, editBtn, delBtn);
    card.append(main, actions);
    list.append(card);
  }
}

// ── Taste & Sync Tab ─────────────────────────────────────────────────────────

function renderTasteTab() {
  const taste = state.taste;
  if (!taste) return;
  $("taste-notes-input").value = taste.notes || "";

  // Rating bars
  const rWrap = $("taste-ratings-bars");
  rWrap.replaceChildren();
  const ratings = taste.ratings || {};
  const maxR = Math.max(1, ...Object.values(ratings));
  for (const label of ["Great", "Good", "Meh", "Bad"]) {
    const val = ratings[label] || 0;
    rWrap.append(buildBarRow(label, val, maxR));
  }

  // Genre bars
  const gWrap = $("taste-genres-bars");
  gWrap.replaceChildren();
  const topGenres = (taste.genres || []).filter((g) => g.count > 0).slice(0, 8);
  const maxG = Math.max(1, ...topGenres.map((g) => g.count));
  if (!topGenres.length) {
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = "No rated items yet.";
    gWrap.append(p);
  } else {
    for (const g of topGenres) {
      gWrap.append(buildBarRow(g.name, g.count, maxG));
    }
  }

  // Top creators
  const cWrap = $("taste-creators-chips");
  cWrap.replaceChildren();
  const creators = taste.top_creators || [];
  if (!creators.length) {
    const p = document.createElement("p");
    p.className = "muted tiny";
    p.textContent = "Rate a few favorites to surface your top creators.";
    cWrap.append(p);
  } else {
    for (const c of creators) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "creator-chip";
      btn.textContent = `${c.name} (${c.count})`;
      btn.addEventListener("click", () => {
        setActiveTab("explore");
        startExploration({ query: `Works with the voice or craft of ${c.name}` });
      });
      cWrap.append(btn);
    }
  }

  renderSyncBadges();
}

function buildBarRow(label, count, maxVal) {
  const row = document.createElement("div");
  row.className = "bar-row";
  const lbl = document.createElement("span");
  lbl.textContent = label;
  const track = document.createElement("div");
  track.className = "bar-track";
  const fill = document.createElement("div");
  fill.className = "bar-fill";
  fill.style.width = `${Math.round((count / maxVal) * 100)}%`;
  track.append(fill);
  const num = document.createElement("span");
  num.className = "num muted";
  num.textContent = String(count);
  row.append(lbl, track, num);
  return row;
}

// ── Add / Edit Modal (Autofill | Manual) ─────────────────────────────────────

const ITEM_EXTRACTABLE_EXT_RE = /\.(png|jpe?g|webp|gif|heic|heif|pdf)$/i;
let _itemDialogMode = "autofill";
let _itemAutofillFile = null;
let _itemAutofillThumbUrl = "";
let _itemAutofillAbort = null;
let _itemDragDepth = 0;

function isItemExtractableFile(file) {
  if (!file) return false;
  if (file.type && (file.type.startsWith("image/") || file.type === "application/pdf")) return true;
  return ITEM_EXTRACTABLE_EXT_RE.test(file.name || "");
}

function clearItemAutofillFile() {
  _itemAutofillFile = null;
  if (_itemAutofillThumbUrl) {
    URL.revokeObjectURL(_itemAutofillThumbUrl);
    _itemAutofillThumbUrl = "";
  }
  const chip = $("item-autofill-preview-chip");
  const thumb = $("item-autofill-thumb");
  const badge = $("item-autofill-file-badge");
  const nameEl = $("item-autofill-filename");
  const fileEl = $("item-autofill-file");
  if (chip) chip.hidden = true;
  if (thumb) {
    thumb.hidden = true;
    thumb.removeAttribute("src");
  }
  if (badge) badge.hidden = true;
  if (nameEl) nameEl.textContent = "";
  if (fileEl) fileEl.value = "";
}

function setItemAutofillFile(file) {
  clearItemAutofillFile();
  if (!file) return;
  if (!isItemExtractableFile(file)) {
    const errEl = $("item-autofill-error");
    errEl.textContent = "Please attach a PNG, JPEG, WebP, GIF, HEIC image or PDF.";
    errEl.hidden = false;
    return;
  }
  $("item-autofill-error").hidden = true;
  _itemAutofillFile = file;
  const chip = $("item-autofill-preview-chip");
  const thumb = $("item-autofill-thumb");
  const badge = $("item-autofill-file-badge");
  const nameEl = $("item-autofill-filename");
  nameEl.textContent = file.name || (file.type === "application/pdf" ? "document.pdf" : "pasted-image.png");
  if (file.type && file.type.startsWith("image/")) {
    _itemAutofillThumbUrl = URL.createObjectURL(file);
    thumb.src = _itemAutofillThumbUrl;
    thumb.hidden = false;
    badge.hidden = true;
  } else {
    thumb.hidden = true;
    badge.textContent = (file.name || "").toLowerCase().endsWith(".pdf") || file.type === "application/pdf" ? "PDF" : "IMG";
    badge.hidden = false;
  }
  chip.hidden = false;
}

function flashItemAutofilledFields(elements) {
  for (const el of elements) {
    if (!el) continue;
    el.classList.remove("autofilled-flash");
    void el.offsetWidth;
    el.classList.add("autofilled-flash");
  }
}

function resetItemAutofillState() {
  if (_itemAutofillAbort) {
    _itemAutofillAbort.abort();
    _itemAutofillAbort = null;
  }
  _itemDragDepth = 0;
  clearItemAutofillFile();
  $("item-autofill-dropzone")?.classList.remove("drag-over");
  $("item-autofill-text").value = "";
  $("item-autofill-error").hidden = true;
  $("item-autofill-error").textContent = "";
  $("item-autofilled-banner").hidden = true;
  $("item-autofilled-cover").hidden = true;
  $("item-autofilled-cover").removeAttribute("src");
  const afBtn = $("item-autofill-submit-btn");
  afBtn.disabled = false;
  setLabelWithRobotIcon(afBtn, "Research & Fill");
}

function setItemDialogMode(mode, { focusField = false } = {}) {
  const isEdit = Boolean($("item-edit-id").value.trim());
  const nextMode = isEdit ? "manual" : (mode === "manual" ? "manual" : "autofill");
  _itemDialogMode = nextMode;
  const isAutofill = nextMode === "autofill";

  $("item-dialog").classList.toggle("modal-dialog-compact", isAutofill);
  $("item-mode-toggle").hidden = isEdit;
  $("item-autofill-pane").hidden = !isAutofill;
  $("item-manual-top").hidden = isAutofill;
  $("item-advanced-fields").hidden = isAutofill;
  $("item-autofill-submit-btn").hidden = !isAutofill;
  $("item-dialog-submit").hidden = isAutofill;
  $("item-title-input").required = !isAutofill;

  document.querySelectorAll("#item-mode-toggle .modal-seg-btn").forEach((btn) => {
    const active = btn.dataset.itemMode === nextMode;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });

  syncItemDialogUi();
  if (focusField) {
    if (isAutofill) $("item-autofill-text").focus();
    else $("item-title-input").focus();
  }
}

function openItemDialog(item = null, { defaultStatus = "" } = {}) {
  const dlg = $("item-dialog");
  const isEdit = Boolean(item?.id);
  const medium = item?.medium || state.medium;
  const status = defaultStatus || item?.status || "want";
  const rating = status === "consumed" ? (item?.rating || "") : "";

  resetItemAutofillState();
  $("item-dialog-title").textContent = isEdit ? `Edit "${item.title}"` : "Add to Library";
  $("item-edit-id").value = item?.id || "";
  $("item-medium-input").value = medium;
  $("item-autofill-medium-input").value = "auto";
  $("item-status-input").value = status;
  $("item-rating-input").value = rating;
  $("item-cover-url-input").value = item?.cover_url || "";
  $("item-length-input").value = item?.runtime_or_pages || "";
  $("item-title-input").value = item?.title || "";
  $("item-creator-input").value = item?.creator || "";
  $("item-year-input").value = item?.release_year || "";
  $("item-genres-input").value = (item?.genres || []).join(", ");
  $("item-subgenre-input").value = item?.subgenre || "";
  $("item-extra-input").value = medium === "book" ? item?.translator || "" : item?.trailer_url || "";
  $("item-desc-input").value = item?.description || "";
  $("item-notes-input").value = item?.notes || "";

  const submitBtn = $("item-dialog-submit");
  submitBtn.disabled = false;
  submitBtn.querySelector("span").textContent = "Save";

  setItemDialogMode(isEdit ? "manual" : "autofill");
  dlg.showModal();
  if (isEdit) {
    $("item-title-input").focus();
  } else {
    $("item-autofill-text").focus();
  }
}

function syncItemDialogUi() {
  const autofillMedium = $("item-autofill-medium-input").value || "auto";
  const manualMedium = $("item-medium-input").value || "book";
  const effectiveMedium = _itemDialogMode === "autofill"
    ? (autofillMedium === "auto" ? state.medium : autofillMedium)
    : manualMedium;
  const status = $("item-status-input").value || "want";
  const rating = $("item-rating-input").value || "";
  const isBook = effectiveMedium === "book";

  $("item-status-want-label").textContent = isBook ? "To Read" : "To Watch";
  $("item-status-consumed-label").textContent = isBook ? "Read" : "Watched";
  $("item-title-input").placeholder = manualMedium === "book" ? "e.g. The Secret History" : "e.g. The Wailing";
  $("item-creator-label").textContent = manualMedium === "book" ? "Author" : "Director";
  $("item-extra-label").textContent = manualMedium === "book" ? "Translator" : "Trailer URL";
  $("item-research-hint").textContent = isBook
    ? "Looks up author, year, genres, summary & cover, then flips to Manual to review and save."
    : "Looks up director, year, genres, summary, cover & trailer, then flips to Manual to review and save.";

  document.querySelectorAll("#item-autofill-medium-toggle .modal-seg-btn").forEach((btn) => {
    const active = btn.dataset.autofillMedium === autofillMedium;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
  document.querySelectorAll("#item-medium-toggle .modal-seg-btn").forEach((btn) => {
    const active = btn.dataset.itemMedium === manualMedium;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
  document.querySelectorAll("#item-status-toggle .modal-seg-btn").forEach((btn) => {
    const active = btn.dataset.itemStatus === status;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
  });

  const ratingWrap = $("item-rating-picker");
  const showRating = status === "consumed";
  ratingWrap.hidden = !showRating;
  ratingWrap.replaceChildren();
  if (showRating) {
    for (const r of RATING_TIERS) {
      const btn = document.createElement("button");
      btn.type = "button";
      const active = rating === r.value;
      btn.className = `shelf-rating-chip${active ? " active" : ""}`;
      btn.dataset.ratingTier = r.tier;
      btn.setAttribute("aria-pressed", String(active));
      const em = document.createElement("span");
      em.className = "rating-emoji";
      em.setAttribute("aria-hidden", "true");
      em.textContent = r.emoji;
      const lbl = document.createElement("span");
      lbl.textContent = r.value;
      btn.append(em, lbl);
      btn.addEventListener("click", () => {
        $("item-rating-input").value = rating === r.value ? "" : r.value;
        syncItemDialogUi();
      });
      ratingWrap.append(btn);
    }
  }
}

async function runItemAutofill() {
  const query = $("item-autofill-text").value.trim();
  const file = _itemAutofillFile;
  const errEl = $("item-autofill-error");
  errEl.hidden = true;
  errEl.textContent = "";

  if (!query && !file) {
    errEl.textContent = "Type a title/URL or paste a book cover, movie poster, or screenshot first.";
    errEl.hidden = false;
    $("item-autofill-text").focus();
    return;
  }

  if (_itemAutofillAbort) _itemAutofillAbort.abort();
  const ctrl = new AbortController();
  _itemAutofillAbort = ctrl;

  const afBtn = $("item-autofill-submit-btn");
  afBtn.disabled = true;
  setLabelWithRobotIcon(afBtn, "Researching...");

  const form = new FormData();
  form.append("medium", $("item-autofill-medium-input").value || "auto");
  if (query) form.append("query", query);
  if (file) form.append("file", file);

  try {
    const res = await fetch("/api/library/research-preview", {
      method: "POST",
      credentials: "same-origin",
      body: form,
      signal: ctrl.signal,
    });
    if (res.status === 401) {
      showAuthGate();
      return;
    }
    const raw = await res.text();
    let data = {};
    try {
      data = raw ? JSON.parse(raw) : {};
    } catch {
      data = { detail: raw };
    }
    if (!res.ok) {
      throw new Error(data.detail || data.error || `Autofill failed (${res.status})`);
    }
    if (ctrl.signal.aborted || !$("item-dialog").open) return;

    const found = data.item || {};
    const resolvedMedium = found.medium === "movie" ? "movie" : "book";
    $("item-medium-input").value = resolvedMedium;

    const filled = [];
    const setField = (id, val) => {
      const el = $(id);
      const clean = val === null || val === undefined ? "" : String(val).trim();
      el.value = clean;
      if (clean) filled.push(el);
    };

    setField("item-title-input", found.title || query);
    setField("item-creator-input", found.creator || "");
    setField("item-year-input", found.release_year || "");
    setField("item-genres-input", Array.isArray(found.genres) ? found.genres.join(", ") : "");
    setField("item-subgenre-input", found.subgenre || "");
    setField("item-extra-input", resolvedMedium === "book" ? (found.translator || "") : (found.trailer_url || ""));
    setField("item-desc-input", found.description || "");
    $("item-cover-url-input").value = found.cover_url || "";
    $("item-length-input").value = found.runtime_or_pages || "";

    const banner = $("item-autofilled-banner");
    const bannerText = $("item-autofilled-banner-text");
    const coverImg = $("item-autofilled-cover");
    const extras = [found.runtime_or_pages, found.verified ? "verified" : ""].filter(Boolean).join(" · ");
    bannerText.textContent = extras
      ? `Autofilled (${extras}) — review & save`
      : "Autofilled — review & save";
    if (found.cover_url) {
      coverImg.src = found.cover_url;
      coverImg.hidden = false;
    } else {
      coverImg.hidden = true;
      coverImg.removeAttribute("src");
    }
    banner.hidden = false;

    setItemDialogMode("manual");
    flashItemAutofilledFields(filled);
    if ($("item-title-input").value.trim()) {
      $("item-dialog-submit").focus();
    } else {
      $("item-title-input").focus();
    }
  } catch (err) {
    if (err?.name === "AbortError") return;
    errEl.textContent = err?.message || "Could not autofill details.";
    errEl.hidden = false;
  } finally {
    if (_itemAutofillAbort === ctrl) _itemAutofillAbort = null;
    afBtn.disabled = false;
    setLabelWithRobotIcon(afBtn, "Research & Fill");
  }
}

// ── AI Curator Split-Pane & Zero-Leak Proposal Streaming ─────────────────────

function sanitizeStreamingProposals(rawText, fenceTag, { isFinal = false } = {}) {
  const openFence = "```" + fenceTag;
  const completeRe = new RegExp("```" + fenceTag + "[\\s\\S]*?```", "g");
  let text = String(rawText || "").replace(completeRe, "");
  let buildingProposal = false;

  const unclosedIdx = text.indexOf(openFence);
  if (unclosedIdx !== -1) {
    if (!isFinal) {
      text = text.slice(0, unclosedIdx);
      buildingProposal = true;
    } else {
      const malformed = text.slice(unclosedIdx);
      text = text.slice(0, unclosedIdx);
      return { cleanText: text.trim(), buildingProposal: false, malformedBlock: malformed };
    }
  } else if (!isFinal) {
    // Hold back trailing partial prefix of ```picks-proposal
    for (let len = Math.min(openFence.length - 1, text.length); len >= 1; len -= 1) {
      const tail = text.slice(text.length - len);
      if (openFence.startsWith(tail)) {
        text = text.slice(0, text.length - len);
        if (len >= 5) buildingProposal = true;
        break;
      }
    }
  }
  return { cleanText: text.trim(), buildingProposal, malformedBlock: "" };
}

function restoreAdvisorState() {
  const savedWidth = Number(localStorage.getItem(LS.advisorWidth) || 0);
  if (savedWidth >= 340 && savedWidth <= 900) {
    document.documentElement.style.setProperty("--advisor-width", `${savedWidth}px`);
  }
  const isNarrow = window.innerWidth <= 960;
  const wantOpen = !isNarrow && localStorage.getItem(LS.advisorOpen) === "true";
  setAdvisorOpen(wantOpen, { persist: false });
}

function setAdvisorOpen(open, { persist = true } = {}) {
  state.advisorOpen = Boolean(open);
  const layout = $("workspace-layout");
  layout.classList.toggle("advisor-collapsed", !state.advisorOpen);
  const isNarrow = window.innerWidth <= 960;
  $("advisor-scrim").hidden = !(state.advisorOpen && isNarrow);
  const advBtn = $("toggle-advisor-btn");
  advBtn.setAttribute("aria-expanded", String(state.advisorOpen));
  advBtn.setAttribute("aria-label", state.advisorOpen ? "Close AI Curator" : "Open AI Curator");
  advBtn.title = state.advisorOpen ? "Close AI Curator (Ctrl/⌘+. or A)" : "AI Curator (Ctrl/⌘+. or A)";
  if (persist && !isNarrow) {
    localStorage.setItem(LS.advisorOpen, String(state.advisorOpen));
  }
  if (state.advisorOpen) {
    ensureAdvisorLoaded();
  }
}

async function ensureAdvisorLoaded() {
  if (_advisorThreadsInFlight) return _advisorThreadsInFlight;
  _advisorThreadsInFlight = (async () => {
    try {
      const data = await apiJson("/api/advisor/threads");
      state.advisorThreads = data.threads || [];
      if (!state.advisorThreads.length) {
        const created = await apiJson("/api/advisor/threads", {
          method: "POST",
          body: JSON.stringify({ medium: state.medium, title: "Curator Chat" }),
        });
        state.advisorThreads = [created.thread];
      }
      if (!state.advisorThreadId || !state.advisorThreads.some((t) => t.id === state.advisorThreadId)) {
        state.advisorThreadId = state.advisorThreads[0].id;
      }
      renderAdvisorThreads();
      await loadAdvisorThread(state.advisorThreadId);
    } catch {
      // ignore initial load error
    } finally {
      _advisorThreadsInFlight = null;
    }
  })();
  return _advisorThreadsInFlight;
}

function renderAdvisorThreads() {
  const bar = $("advisor-thread-bar");
  const sel = $("chat-thread-select");
  const delBtn = $("chat-delete-thread-btn");
  sel.replaceChildren();
  for (const t of state.advisorThreads) {
    const opt = document.createElement("option");
    opt.value = t.id;
    opt.textContent = t.title;
    if (t.id === state.advisorThreadId) opt.selected = true;
    sel.append(opt);
  }
  bar.hidden = state.advisorThreads.length <= 1;
  delBtn.hidden = state.advisorThreads.length <= 1;
}

async function loadAdvisorThread(threadId) {
  const data = await apiJson(`/api/advisor/threads/${encodeURIComponent(threadId)}`);
  state.advisorThreadId = threadId;
  state.advisorMessages = data.thread.messages || [];
  renderAdvisorMessages();
  renderAdvisorPrompts();
}

function renderAdvisorPrompts() {
  const wrap = $("advisor-prompts");
  wrap.replaceChildren();
  const isBook = state.medium === "book";
  const prompts = isBook
    ? [
        "Find blind spots in my book taste",
        "Recommend 3 short novels under 220 pages",
        "Compare my favorite crime authors",
      ]
    : [
        "Plan a 3-film weekend marathon",
        "Recommend great non-English thrillers",
        "What patterns unite my Great movies?",
      ];
  for (const text of prompts) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "pivot-chip";
    btn.textContent = text;
    btn.addEventListener("click", () => {
      $("advisor-input").value = text;
      sendAdvisorMessage(text);
    });
    wrap.append(btn);
  }
}

function renderAdvisorMessages() {
  const box = $("advisor-messages");
  box.replaceChildren();
  if (!state.advisorMessages.length) {
    const empty = document.createElement("p");
    empty.className = "muted tiny";
    empty.textContent = "Ask the AI Curator to compare picks, analyze your ratings, or craft a themed reading/watch run.";
    box.append(empty);
    return;
  }
  for (const msg of state.advisorMessages) {
    box.append(buildMessageBubble(msg));
  }
  box.scrollTop = box.scrollHeight;
}

function buildMessageBubble(msg) {
  const el = document.createElement("div");
  el.className = `chat-msg ${msg.role}`;
  const body = document.createElement("div");
  body.className = "chat-body";
  if (msg.role === "assistant") {
    renderMarkdown(body, msg.content || "");
  } else {
    body.textContent = msg.content || "";
  }
  el.append(body);

  if (msg.proposals?.length) {
    for (const prop of msg.proposals) {
      el.append(buildProposalCard(prop));
    }
  }
  return el;
}

function buildProposalCard(prop) {
  const card = document.createElement("div");
  card.className = "proposal-card";
  const title = document.createElement("strong");
  title.className = "tiny";
  title.textContent = prop.summary || prop.action;
  card.append(title);

  const actions = document.createElement("div");
  actions.className = "proposal-actions";
  const applyBtn = document.createElement("button");
  applyBtn.type = "button";
  applyBtn.className = "btn btn-primary btn-sm";
  applyBtn.textContent = "Apply";
  const dismissBtn = document.createElement("button");
  dismissBtn.type = "button";
  dismissBtn.className = "btn btn-ghost btn-sm";
  dismissBtn.textContent = "Dismiss";

  applyBtn.addEventListener("click", async () => {
    applyBtn.disabled = true;
    try {
      const res = await apiJson("/api/advisor/apply-proposal", {
        method: "POST",
        body: JSON.stringify({ action: prop.action, payload: prop.payload || {} }),
      });
      applyBtn.textContent = "Applied";
      dismissBtn.hidden = true;
      if (res.action === "start_trail") {
        setActiveTab("explore");
        startExploration({
          query: res.payload?.query || "",
          genre: res.payload?.genre || "",
        });
      } else {
        await refreshAllData();
      }
    } catch (err) {
      applyBtn.disabled = false;
      showToast(err.message || "Could not apply proposal.");
    }
  });
  dismissBtn.addEventListener("click", () => card.remove());
  actions.append(applyBtn, dismissBtn);
  card.append(actions);
  return card;
}

async function sendAdvisorMessage(rawText) {
  const text = String(rawText || "").trim();
  if (!text || state.advisorStreaming) return;
  await ensureAdvisorLoaded();
  if (!state.advisorThreadId) return;

  $("advisor-input").value = "";
  state.advisorStreaming = true;
  state.advisorAutoScroll = true;
  $("advisor-send-btn").disabled = true;
  $("advisor-cancel-btn").hidden = false;

  const box = $("advisor-messages");
  if (!state.advisorMessages.length) box.replaceChildren();
  state.advisorMessages.push({ role: "user", content: text });
  box.append(buildMessageBubble({ role: "user", content: text }));

  const liveBubble = document.createElement("div");
  liveBubble.className = "chat-msg assistant";
  const activity = document.createElement("div");
  activity.className = "chat-live-activity";
  const startMs = Date.now();
  activity.textContent = "Thinking... 0s";
  const liveBody = document.createElement("div");
  liveBody.className = "chat-body";
  const pendingProp = document.createElement("div");
  pendingProp.className = "proposal-card proposal-pending";
  pendingProp.textContent = "Drafting structured action...";
  pendingProp.hidden = true;
  liveBubble.append(activity, liveBody, pendingProp);
  box.append(liveBubble);
  box.scrollTop = box.scrollHeight;

  const secTimer = window.setInterval(() => {
    const elapsed = Math.floor((Date.now() - startMs) / 1000);
    activity.textContent = `Thinking... ${elapsed}s`;
  }, 1000);

  let rawAccum = "";
  let lastPaint = 0;
  let paintScheduled = false;

  const paintLive = (isFinal = false) => {
    const { cleanText, buildingProposal, malformedBlock } = sanitizeStreamingProposals(
      rawAccum,
      PROPOSAL_FENCE,
      { isFinal }
    );
    renderMarkdown(liveBody, cleanText);
    if (buildingProposal) {
      pendingProp.hidden = false;
    } else {
      pendingProp.hidden = true;
    }
    if (isFinal && malformedBlock) {
      const det = document.createElement("details");
      det.className = "proposal-malformed";
      const sum = document.createElement("summary");
      sum.textContent = "Unparsed action block";
      const pre = document.createElement("pre");
      pre.textContent = malformedBlock;
      det.append(sum, pre);
      liveBubble.append(det);
    }
    if (state.advisorAutoScroll) {
      box.scrollTop = box.scrollHeight;
    }
  };

  try {
    const res = await fetch(`/api/advisor/threads/${encodeURIComponent(state.advisorThreadId)}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: text,
        medium: state.medium,
        trail_id: state.activeTrail?.id || "",
      }),
    });
    if (!res.ok || !res.body) throw new Error(`Curator failed (${res.status})`);
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const frames = buffer.split("\n\n");
      buffer = frames.pop() || "";
      for (const frame of frames) {
        let evName = "message";
        let evData = "";
        for (const line of frame.split("\n")) {
          if (line.startsWith("event:")) evName = line.slice(6).trim();
          else if (line.startsWith("data:")) evData += line.slice(5).trim();
        }
        if (!evData) continue;
        let payload = {};
        try {
          payload = JSON.parse(evData);
        } catch {
          continue;
        }
        if (evName === "delta") {
          rawAccum += payload.text || "";
          const now = Date.now();
          if (now - lastPaint >= 65) {
            lastPaint = now;
            paintLive(false);
          } else if (!paintScheduled) {
            paintScheduled = true;
            window.setTimeout(() => {
              paintScheduled = false;
              lastPaint = Date.now();
              paintLive(false);
            }, 65);
          }
        } else if (evName === "proposal_building") {
          pendingProp.hidden = false;
        } else if (evName === "step" && payload.step?.label) {
          activity.textContent = payload.step.label;
        } else if (evName === "error") {
          activity.textContent = payload.message || "Curator error";
        } else if (evName === "done" && payload.message) {
          rawAccum = payload.message.content || rawAccum;
          paintLive(true);
          activity.hidden = true;
          pendingProp.hidden = true;
          for (const prop of payload.message.proposals || []) {
            liveBubble.append(buildProposalCard(prop));
          }
          state.advisorMessages.push(payload.message);
        }
      }
    }
  } catch (err) {
    activity.textContent = err.message || "Stream interrupted.";
  } finally {
    clearInterval(secTimer);
    state.advisorStreaming = false;
    $("advisor-send-btn").disabled = false;
    $("advisor-cancel-btn").hidden = true;
  }
}

function wireAdvisorResizer() {
  const resizer = $("advisor-resizer");
  if (!resizer) return;
  let dragging = false;
  const clampWidth = (px) => {
    const w = window.innerWidth;
    const maxW = Math.max(460, Math.min(Math.floor(0.72 * w), w - 360));
    return Math.max(340, Math.min(Math.round(px), maxW));
  };
  const setWidth = (px) => {
    const clamped = clampWidth(px);
    document.documentElement.style.setProperty("--advisor-width", `${clamped}px`);
    localStorage.setItem(LS.advisorWidth, String(clamped));
  };
  resizer.addEventListener("pointerdown", (e) => {
    dragging = true;
    resizer.classList.add("dragging");
    resizer.setPointerCapture(e.pointerId);
  });
  resizer.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    setWidth(e.clientX);
  });
  const stopDrag = () => {
    dragging = false;
    resizer.classList.remove("dragging");
  };
  resizer.addEventListener("pointerup", stopDrag);
  resizer.addEventListener("pointercancel", stopDrag);
  resizer.addEventListener("dblclick", () => {
    localStorage.removeItem(LS.advisorWidth);
    document.documentElement.style.removeProperty("--advisor-width");
  });
  resizer.addEventListener("keydown", (e) => {
    const cur = $("advisor-pane").getBoundingClientRect().width;
    if (e.key === "ArrowLeft") setWidth(cur - 24);
    else if (e.key === "ArrowRight") setWidth(cur + 24);
    else if (e.key === "Home") setWidth(340);
    else if (e.key === "End") setWidth(640);
  });
}

// ── Event Wiring & Bootstrap ─────────────────────────────────────────────────

function wireEvents() {
  wirePopoverAnchorFallback($("suite-switcher-btn"), $("suite-switcher-popover"));
  wireDialogLightDismissFallback($("item-dialog"));
  wireDialogLightDismissFallback($("csv-dialog"));
  wireDialogLightDismissFallback($("confirm-dialog"));
  wireDialogLightDismissFallback($("shortcuts-dialog"));
  wireAdvisorResizer();

  $("dev-login-btn").addEventListener("click", async () => {
    try {
      const me = await apiJson("/api/me");
      await onSignedIn(me);
    } catch (err) {
      $("auth-error").textContent = err.message || "Dev login unavailable.";
      $("auth-error").hidden = false;
    }
  });

  $("suite-logout-btn").addEventListener("click", () => {
    hidePopoverSafe($("suite-switcher-popover"));
    signOut();
  });

  $("suite-shortcuts-btn").addEventListener("click", () => {
    hidePopoverSafe($("suite-switcher-popover"));
    $("shortcuts-dialog").showModal();
  });
  $("shortcuts-dialog-close").addEventListener("click", () => $("shortcuts-dialog").close("cancel"));

  // Tabs & Medium
  document.querySelectorAll(".tab-btn, .mobile-nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => setActiveTab(btn.dataset.tab));
  });
  document.querySelectorAll(".medium-btn").forEach((btn) => {
    btn.addEventListener("click", () => setMedium(btn.dataset.medium));
  });

  // Topbar & Suite shortcuts
  $("toggle-advisor-btn").addEventListener("click", () => setAdvisorOpen(!state.advisorOpen));
  $("chat-close-btn").addEventListener("click", () => setAdvisorOpen(false));
  $("advisor-scrim").addEventListener("click", () => setAdvisorOpen(false));
  $("topbar-add-btn").addEventListener("click", () => openItemDialog());
  $("suite-export-btn").addEventListener("click", () => {
    hidePopoverSafe($("suite-switcher-popover"));
    window.location.href = "/api/export?format=json";
  });

  // Explore Home actions
  $("seed-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = $("seed-input").value.trim();
    if (!q) return;
    startExploration({ query: q });
  });
  $("surprise-btn").addEventListener("click", () => startExploration({ surprise: true }));

  document.querySelectorAll(".refiner-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const key = chip.dataset.refiner;
      const val = chip.dataset.value;
      if (state.refiners[key] === val) {
        state.refiners[key] = "";
        chip.classList.remove("active");
      } else {
        document.querySelectorAll(`.refiner-chip[data-refiner="${key}"]`).forEach((c) => c.classList.remove("active"));
        state.refiners[key] = val;
        chip.classList.add("active");
      }
    });
  });

  $("include-shelf-toggle").addEventListener("change", (e) => {
    state.refiners.include_shelf = Boolean(e.target.checked);
  });

  // Trail actions
  $("back-to-home-btn").addEventListener("click", () => {
    state.activeTrail = null;
    state.activeStepId = "";
    renderExploreView();
    syncHash();
  });
  $("reroll-btn").addEventListener("click", () => refineExploration({ reroll: true }));
  $("delete-trail-btn").addEventListener("click", async () => {
    if (!state.activeTrail) return;
    const ok = await confirmModal("Delete trail", `Delete exploration trail "${state.activeTrail.title}"?`, "Delete");
    if (!ok) return;
    await apiJson(`/api/trails/${encodeURIComponent(state.activeTrail.id)}`, { method: "DELETE" });
    state.activeTrail = null;
    state.activeStepId = "";
    await refreshAllData();
    syncHash();
  });
  $("custom-steer-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const steer = $("custom-steer-input").value.trim();
    if (!steer) return;
    $("custom-steer-input").value = "";
    refineExploration({ steerPrompt: steer, label: steer.slice(0, 34) });
  });

  // Shelf filters
  document.querySelectorAll(".filter-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.shelfStatus = btn.dataset.shelfStatus;
      state.shelfGenres = null;
      if (state.shelfStatus !== "consumed" && state.shelfStatus !== "all") {
        state.shelfRating = "";
      }
      document.querySelectorAll(".filter-pill").forEach((b) => b.classList.toggle("active", b === btn));
      renderShelfFilterControls();
      loadShelf();
    });
  });
  let searchTimer = null;
  $("shelf-search-input").addEventListener("input", (e) => {
    state.shelfSearch = e.target.value;
    clearTimeout(searchTimer);
    searchTimer = window.setTimeout(loadShelf, 180);
  });
  $("shelf-filters-toggle-btn").addEventListener("click", () => {
    const drawer = $("shelf-filters-drawer");
    const open = drawer.hidden;
    drawer.hidden = !open;
    $("shelf-filters-toggle-btn").setAttribute("aria-expanded", String(open));
  });
  $("shelf-filters-clear-btn").addEventListener("click", () => {
    state.shelfRating = "";
    state.shelfGenre = "";
  state.shelfGenres = null;
    renderShelfFilterControls();
    loadShelf();
  });
  renderShelfFilterControls();

  // Taste notes & exports & sync
  $("taste-notes-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const notes = $("taste-notes-input").value;
    try {
      await apiJson("/api/taste/notes", {
        method: "PUT",
        body: JSON.stringify({ medium: state.medium, notes }),
      });
      $("taste-notes-status").textContent = "Saved";
      window.setTimeout(() => ($("taste-notes-status").textContent = ""), 2000);
    } catch (err) {
      showToast(err.message || "Could not save notes.");
    }
  });
  $("export-json-btn").addEventListener("click", () => {
    window.location.href = "/api/export?format=json";
  });
  $("export-csv-btn").addEventListener("click", () => {
    window.location.href = `/api/export?format=csv&medium=${encodeURIComponent(state.medium)}`;
  });

  $("sync-pull-btn").addEventListener("click", () => runSyncPull(false));
  $("sync-full-pull-btn").addEventListener("click", () => runSyncPull(true));
  $("sync-flush-btn").addEventListener("click", async () => {
    const fb = $("sync-feedback-msg");
    fb.hidden = false;
    fb.textContent = "Pushing pending ratings...";
    try {
      const res = await apiJson("/api/sync/flush", { method: "POST" });
      state.sync = res.sync;
      renderSyncBadges();
      fb.textContent = res.result?.ok
        ? `Pushed ${res.result.synced || 0} item(s).`
        : res.result?.error || "Push finished with errors.";
      if (state.tab === "shelf") await loadShelf();
    } catch (err) {
      fb.textContent = err.message || "Push failed.";
    }
  });

  // Item modal (Autofill | Manual)
  document.querySelectorAll("#item-mode-toggle .modal-seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.dataset.itemMode;
      if (next === "manual" && !$("item-title-input").value.trim()) {
        const draft = $("item-autofill-text").value.trim();
        if (draft && !/^https?:\/\//i.test(draft) && !draft.includes("\n")) {
          $("item-title-input").value = draft;
        }
      }
      setItemDialogMode(next, { focusField: true });
    });
  });
  document.querySelectorAll("#item-autofill-medium-toggle .modal-seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const val = btn.dataset.autofillMedium;
      $("item-autofill-medium-input").value = val;
      if (val === "book" || val === "movie") {
        $("item-medium-input").value = val;
      }
      syncItemDialogUi();
    });
  });
  document.querySelectorAll("#item-medium-toggle .modal-seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("item-medium-input").value = btn.dataset.itemMedium;
      syncItemDialogUi();
    });
  });
  document.querySelectorAll("#item-status-toggle .modal-seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.dataset.itemStatus;
      $("item-status-input").value = next;
      if (next !== "consumed") {
        $("item-rating-input").value = "";
      }
      syncItemDialogUi();
    });
  });

  $("item-autofill-browse-btn").addEventListener("click", () => $("item-autofill-file").click());
  $("item-autofill-file").addEventListener("change", () => {
    const f = $("item-autofill-file").files?.[0];
    if (f) setItemAutofillFile(f);
  });
  $("item-autofill-clear-file").addEventListener("click", () => clearItemAutofillFile());
  $("item-autofill-submit-btn").addEventListener("click", () => runItemAutofill());
  $("item-autofill-text").addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey || (!e.shiftKey && !$("item-autofill-text").value.includes("\n")))) {
      e.preventDefault();
      runItemAutofill();
    }
  });

  const itemDlg = $("item-dialog");
  const itemDropzone = $("item-autofill-dropzone");
  window.addEventListener("paste", (e) => {
    if (!itemDlg.open || _itemDialogMode !== "autofill") return;
    const dt = e.clipboardData;
    if (!dt) return;
    let file = null;
    for (const item of dt.items || []) {
      if (item.kind === "file") {
        const cand = item.getAsFile();
        if (isItemExtractableFile(cand)) {
          file = cand;
          break;
        }
      }
    }
    if (!file) {
      for (const cand of dt.files || []) {
        if (isItemExtractableFile(cand)) {
          file = cand;
          break;
        }
      }
    }
    if (file) {
      e.preventDefault();
      setItemAutofillFile(file);
    }
  });
  itemDlg.addEventListener("dragenter", (e) => {
    if (_itemDialogMode !== "autofill") return;
    if (!Array.from(e.dataTransfer?.types || []).includes("Files")) return;
    e.preventDefault();
    _itemDragDepth += 1;
    itemDropzone.classList.add("drag-over");
  });
  itemDlg.addEventListener("dragover", (e) => {
    if (_itemDialogMode !== "autofill") return;
    if (!Array.from(e.dataTransfer?.types || []).includes("Files")) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "copy";
  });
  itemDlg.addEventListener("dragleave", (e) => {
    if (_itemDialogMode !== "autofill") return;
    if (!Array.from(e.dataTransfer?.types || []).includes("Files")) return;
    _itemDragDepth = Math.max(0, _itemDragDepth - 1);
    if (_itemDragDepth === 0) itemDropzone.classList.remove("drag-over");
  });
  itemDlg.addEventListener("drop", (e) => {
    if (_itemDialogMode !== "autofill") return;
    const files = e.dataTransfer?.files;
    if (!files?.length) return;
    e.preventDefault();
    _itemDragDepth = 0;
    itemDropzone.classList.remove("drag-over");
    const cand = Array.from(files).find(isItemExtractableFile);
    if (cand) setItemAutofillFile(cand);
    else {
      const errEl = $("item-autofill-error");
      errEl.textContent = "Please drop a PNG, JPEG, WebP, GIF, HEIC image or PDF.";
      errEl.hidden = false;
    }
  });
  itemDlg.addEventListener("close", () => {
    resetItemAutofillState();
  });

  $("item-dialog-close").addEventListener("click", () => $("item-dialog").close());
  $("item-dialog-cancel").addEventListener("click", () => $("item-dialog").close());
  $("item-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (_itemDialogMode === "autofill") {
      await runItemAutofill();
      return;
    }
    const editId = $("item-edit-id").value.trim();
    const medium = $("item-medium-input").value;
    const status = $("item-status-input").value;
    const title = $("item-title-input").value.trim();
    const rating = status === "consumed" ? $("item-rating-input").value : "";
    if (!title) {
      $("item-title-input").focus();
      return;
    }

    const submitBtn = $("item-dialog-submit");
    const submitLabel = submitBtn.querySelector("span");
    const prevLabel = submitLabel.textContent;
    submitBtn.disabled = true;
    submitLabel.textContent = "Saving...";

    const payload = {
      medium,
      status,
      title,
      creator: $("item-creator-input").value.trim(),
      release_year: $("item-year-input").value.trim() || null,
      genres: $("item-genres-input").value.trim(),
      subgenre: $("item-subgenre-input").value.trim(),
      rating,
      translator: medium === "book" ? $("item-extra-input").value.trim() : "",
      trailer_url: medium === "movie" ? $("item-extra-input").value.trim() : "",
      cover_url: $("item-cover-url-input").value.trim(),
      runtime_or_pages: $("item-length-input").value.trim(),
      description: $("item-desc-input").value.trim(),
      notes: $("item-notes-input").value.trim(),
    };

    try {
      if (editId) {
        await apiJson(`/api/library/${encodeURIComponent(editId)}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
        $("item-dialog").close();
        showToast(`Saved "${title}".`);
      } else {
        const res = await apiJson("/api/library", {
          method: "POST",
          body: JSON.stringify({ ...payload, source: "manual" }),
        });
        $("item-dialog").close();
        const saved = res.item || {};
        const detail = [saved.creator, saved.release_year].filter(Boolean).join(", ");
        const displayTitle = detail ? `"${saved.title || title}" (${detail})` : `"${saved.title || title}"`;
        const syncTarget = state.sync?.name || "connector";
        showToast(
          res.sync_queued
            ? `Added ${displayTitle} — syncing to ${syncTarget}.`
            : `Added ${displayTitle}.`
        );
      }
      await refreshAllData();
    } catch (err) {
      showToast(err.message || "Could not save item.");
    } finally {
      submitBtn.disabled = false;
      submitLabel.textContent = prevLabel;
    }
  });

  // CSV modal
  $("open-csv-btn").addEventListener("click", () => {
    $("csv-medium-select").value = state.medium;
    $("csv-file-input").value = "";
    $("csv-status").textContent = "";
    $("csv-dialog").showModal();
  });
  $("csv-dialog-close").addEventListener("click", () => $("csv-dialog").close());
  $("csv-dialog-cancel").addEventListener("click", () => $("csv-dialog").close());
  $("csv-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const file = $("csv-file-input").files?.[0];
    if (!file) {
      $("csv-status").textContent = "Choose a CSV file first.";
      return;
    }
    $("csv-status").textContent = "Importing...";
    try {
      const csvText = await file.text();
      const res = await apiJson("/api/library/import-csv", {
        method: "POST",
        body: JSON.stringify({ medium: $("csv-medium-select").value, csv_text: csvText }),
      });
      $("csv-dialog").close();
      showToast(`Imported ${res.created} new, updated ${res.updated}.`);
      await refreshAllData();
    } catch (err) {
      $("csv-status").textContent = err.message || "Import failed.";
    }
  });

  // AI Curator events
  $("chat-reset-btn").addEventListener("click", async () => {
    const created = await apiJson("/api/advisor/threads", {
      method: "POST",
      body: JSON.stringify({ medium: state.medium, title: "Curator Chat" }),
    });
    state.advisorThreads.unshift(created.thread);
    state.advisorThreadId = created.thread.id;
    renderAdvisorThreads();
    await loadAdvisorThread(state.advisorThreadId);
  });
  $("chat-thread-select").addEventListener("change", (e) => loadAdvisorThread(e.target.value));
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.advisorThreadId) return;
    const ok = await confirmModal("Delete thread", "Delete this Curator conversation?", "Delete");
    if (!ok) return;
    await apiJson(`/api/advisor/threads/${encodeURIComponent(state.advisorThreadId)}`, {
      method: "DELETE",
    });
    state.advisorThreadId = "";
    await ensureAdvisorLoaded();
  });
  $("advisor-cancel-btn").addEventListener("click", () => {
    if (state.advisorThreadId) {
      apiJson(`/api/advisor/threads/${encodeURIComponent(state.advisorThreadId)}/cancel`, {
        method: "POST",
      }).catch(() => undefined);
    }
  });
  $("advisor-form").addEventListener("submit", (e) => {
    e.preventDefault();
    sendAdvisorMessage($("advisor-input").value);
  });
  $("advisor-input").addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendAdvisorMessage($("advisor-input").value);
    }
  });
  $("advisor-messages").addEventListener("wheel", () => {
    state.advisorAutoScroll = false;
  }, { passive: true });
  $("advisor-messages").addEventListener("touchmove", () => {
    state.advisorAutoScroll = false;
  }, { passive: true });

  // Global keyboard shortcuts
  document.addEventListener("keydown", (e) => {
    if ($("app-shell").hidden) return;
    const tag = (e.target?.tagName || "").toLowerCase();
    const inEditable = tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable;
    const shortcutsDialog = $("shortcuts-dialog");
    if (e.key === "?" && !inEditable && !e.metaKey && !e.ctrlKey && !e.altKey && shortcutsDialog?.open) {
      e.preventDefault();
      shortcutsDialog.close("cancel");
      return;
    }
    if (document.querySelector("dialog:modal")) return;
    if (e.key === "Escape" && state.advisorOpen && window.innerWidth <= 960) {
      setAdvisorOpen(false);
      return;
    }
    if ((e.metaKey || e.ctrlKey) && e.key === ".") {
      e.preventDefault();
      setAdvisorOpen(!state.advisorOpen);
      return;
    }
    if (inEditable) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "a") {
      e.preventDefault();
      setAdvisorOpen(!state.advisorOpen);
    } else if (e.key === "1") {
      setActiveTab("explore");
    } else if (e.key === "2") {
      setActiveTab("shelf");
    } else if (e.key === "3") {
      setActiveTab("taste");
    } else if (e.key === "b") {
      setMedium("book");
    } else if (e.key === "m") {
      setMedium("movie");
    } else if (e.key === "n") {
      e.preventDefault();
      openItemDialog();
    } else if (e.key === "?") {
      e.preventDefault();
      hidePopoverSafe($("suite-switcher-popover"));
      shortcutsDialog?.showModal();
    }
  });

  window.addEventListener("hashchange", () => applyHashState({ resetDefaults: true }));
  window.addEventListener("beforeunload", flushPendingDeletes);

  // Autofill fallback guard on any dynamically generated elements if needed
  if (!CSS.supports("field-sizing", "content")) {
    const ta = $("advisor-input");
    ta.addEventListener("input", () => {
      ta.style.height = "auto";
      ta.style.height = `${Math.min(220, ta.scrollHeight)}px`;
    });
  }
  applyAutofillGuards($("advisor-input"));
}

let _syncPollTimer = null;

function stopSyncPolling() {
  if (_syncPollTimer) {
    clearInterval(_syncPollTimer);
    _syncPollTimer = null;
  }
}

function startSyncPolling() {
  stopSyncPolling();
  const fb = $("sync-feedback-msg");
  _syncPollTimer = window.setInterval(async () => {
    try {
      const res = await apiJson("/api/sync/status");
      state.sync = res.sync;
      renderSyncBadges();
      if (res.sync?.syncing) {
        fb.hidden = false;
        fb.textContent = res.sync.progress || "Syncing from external library...";
      } else {
        stopSyncPolling();
        const r = res.sync?.last_pull_result;
        if (r) {
          fb.hidden = false;
          fb.textContent = r.ok === false
            ? r.error || "Pull failed."
            : `Pulled ${r.fetched || 0} record(s): ${r.created || 0} new, ${r.updated || 0} updated.`;
        }
        await refreshAllData();
      }
    } catch {
      stopSyncPolling();
    }
  }, 1500);
}

async function runSyncPull(full) {
  const fb = $("sync-feedback-msg");
  fb.hidden = false;
  const syncTarget = state.sync?.name || "connector";
  fb.textContent = full
    ? `Starting full backfill from ${syncTarget}...`
    : "Pulling recent updates...";
  try {
    const res = await apiJson("/api/sync/pull", {
      method: "POST",
      body: JSON.stringify({ full }),
    });
    state.sync = res.sync;
    renderSyncBadges();
    const r = res.result || {};
    if (r.started && r.background) {
      fb.textContent = res.sync?.progress || "Fetching your library in the background...";
      startSyncPolling();
      return;
    }
    fb.textContent = r.ok === false
      ? r.error || "Pull failed."
      : `Pulled ${r.fetched || 0} record(s): ${r.created || 0} new, ${r.updated || 0} updated.`;
    await refreshAllData();
  } catch (err) {
    fb.textContent = err.message || "Pull failed.";
  }
}

async function bootstrap() {
  wireEvents();
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => undefined);
  }
  try {
    state.publicConfig = await apiJson("/api/public-config");
  } catch {
    state.publicConfig = { app_key: "picks", app_name: "Picks" };
  }
  try {
    const me = await apiJson("/api/me");
    await onSignedIn(me);
  } catch {
    showAuthGate();
  }
}

bootstrap();
