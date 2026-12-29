import {
  closeDialog,
  confirmDialog,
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
  showToast,
  showUndoToast,
  swapPanel,
  syncPendingProposalPlaceholder,
  tbIcon,
} from "toolbox-ui";

const LS = {
  advisorWidth: "picks.advisorWidthPx",
  advisorOpen: "picks.advisorOpen",
  medium: "picks.medium",
};

const PROPOSAL_FENCE = "picks-proposal";

const RATING_TIERS = [
  { value: "Great", emoji: "😁", tier: "great" },
  { value: "Good", emoji: "🙂", tier: "good" },
  { value: "Meh", emoji: "😐", tier: "meh" },
  { value: "Bad", emoji: "😬", tier: "bad" },
];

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
  advisorThreads: [],
  advisorThreadId: "",
  advisorMessages: [],
  advisorStreaming: false,
};

let _advisorThreadsInFlight = null;
let _gsiCtrl = null;
let _advisorDrawer = null;
let _chatAutoScroll = null;
let _addItemFile = null;
let _addItemAbort = null;
let _shortcutsCtrl = null;
let _syncPollTimer = null;

const ACCEPTED_ATTACHMENT_EXT_RE = /\.(png|jpe?g|webp|gif|heic|heif|pdf)$/i;
const ACCEPTED_ATTACHMENT_MIME_PREFIXES = ["image/", "application/pdf"];

const $ = (id) => document.getElementById(id);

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

function setLabelWithRobotIcon(btn, label) {
  const span = document.createElement("span");
  span.textContent = label;
  btn.replaceChildren(tbIcon("robot"), span);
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

function ensureGoogleSignIn() {
  const cid = state.publicConfig?.google_oauth_client_id;
  if (!cid) return;
  if (!_gsiCtrl) {
    _gsiCtrl = initGoogleSignIn({
      slot: "google-signin-slot",
      clientId: cid,
      onCredential: async (credential) => {
        try {
          $("auth-error").hidden = true;
          const data = await apiJson("/api/auth/google", {
            method: "POST",
            body: JSON.stringify({ credential }),
          });
          await onSignedIn(data);
        } catch (err) {
          $("auth-error").textContent = err.message || "Sign-in failed.";
          $("auth-error").hidden = false;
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
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  if (state.publicConfig?.dev_bypass_active) {
    $("dev-login-wrap").hidden = false;
  }
  ensureGoogleSignIn();
}

async function onSignedIn(payload) {
  state.user = payload.user;
  state.suite = payload.suite || null;
  state.capabilities = payload.capabilities || state.capabilities;
  state.sync = payload.sync || payload.raw?.sync || null;

  $("auth-view").hidden = true;
  $("app-shell").hidden = false;

  const suiteMenu = $("suite-menu");
  if (suiteMenu && typeof suiteMenu.setSuite === "function") {
    suiteMenu.setSuite(state.suite || {}, state.user);
  }

  applyMediumUi();
  applyHashState({ resetDefaults: false });
  if (_advisorDrawer?.isOpen()) {
    ensureAdvisorLoaded();
  }
  await refreshAllData();
  if (state.sync?.syncing) {
    startSyncPolling();
  }
}

async function signOut() {
  flushPendingUndoCommits({ keepalive: true });
  try {
    await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  } catch {
    // ignore logout transport error
  }
  await purgeOnSignOut({ dataCachePrefix: "picks-data-" });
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
  const medium = params.get("m") || state.medium;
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
    btn.setAttribute("aria-pressed", String(active));
  });
  $("explore-hero-title").textContent = "Suggestions";
  $("seed-input").placeholder = isBook
    ? "Something like The Hot Rock meets Pachinko, or tight 1970s crime..."
    : "Tight 95-minute Korean thriller, neon 80s noir, or dry comedy...";
  $("shelf-heading").textContent = "Library";
  $("pill-consumed-label").textContent = isBook ? "Read" : "Watched";
  $("taste-heading").textContent = "Settings";
  $("include-shelf-label").textContent = isBook
    ? "Include my unread books"
    : "Include my unwatched movies";
}

function setActiveTab(tab, { updateHash = true } = {}) {
  state.tab = tab;
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    const active = btn.dataset.tab === tab;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".mobile-nav-btn").forEach((btn) => {
    const active = btn.dataset.tab === tab;
    btn.classList.toggle("active", active);
    if (active) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  });
  const panelsRoot = $("panel-explore")?.parentElement || document.body;
  swapPanel(
    panelsRoot,
    () => {
      $("panel-explore").hidden = tab !== "explore";
      $("panel-shelf").hidden = tab !== "shelf";
      $("panel-taste").hidden = tab !== "taste";
    },
    { revealSelector: ".tab-panel" },
  );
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
    renderShelfFilterControls();
    updateCountsUi();
    if (state.tab === "shelf") {
      await loadShelf();
    }
  } catch (err) {
    showToast(err.message || "Failed to load data.", { tone: "danger" });
  }
}

function updateCountsUi() {
  const counts = state.taste?.counts || { want: 0, consumed: 0, passed: 0 };
  const wantBadge = $("desktop-want-badge");
  setCountBadge(wantBadge, counts.want);
  wantBadge.hidden = counts.want === 0;
  setCountBadge($("pill-want-count"), counts.want);
  setCountBadge($("pill-consumed-count"), counts.consumed);
  setCountBadge($("pill-passed-count"), counts.passed);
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
    cardBadge.className = "badge pill-warn";
    cardBadge.textContent = "Setup needed";
  } else if (s.syncing) {
    cardBadge.className = "badge pill-accent";
    cardBadge.textContent = "Syncing...";
  } else if (s.error_count > 0) {
    cardBadge.className = "badge pill-danger";
    cardBadge.textContent = `${s.error_count} sync error${s.error_count > 1 ? "s" : ""}`;
  } else if (s.pending_count > 0) {
    cardBadge.className = "badge pill-warn";
    cardBadge.textContent = `${s.pending_count} pending`;
  } else {
    cardBadge.className = "badge badge-quiet";
    cardBadge.dataset.tone = "ok";
    const dot = document.createElement("i");
    dot.className = "badge-dot";
    dot.setAttribute("aria-hidden", "true");
    const lbl = document.createElement("span");
    lbl.textContent = "Connected";
    cardBadge.replaceChildren(dot, lbl);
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
  if (hasTrail) renderTrailView();
  else renderExploreHome();
}

function renderExploreHome() {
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

  const favSec = $("favorites-seed-section");
  const favWrap = $("favorites-seed-chips");
  favWrap.replaceChildren();
  const greats = state.taste?.sample_greats || [];
  if (greats.length > 0) {
    favSec.hidden = false;
    for (const item of greats.slice(0, 10)) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "tb-chip";
      const lbl = document.createElement("span");
      lbl.textContent = item.title;
      btn.append(lbl);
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
    showToast(err.message || "Could not load trail.", { tone: "danger" });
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
    "Checking your ratings, filtering out what you've already seen, and verifying metadata.",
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
    showToast(err.message || "Could not generate picks.", { tone: "danger" });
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
    showToast(err.message || "Could not refine picks.", { tone: "danger" });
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

  const scroller = document.querySelector(".workspace-main");
  const panel = $("panel-explore");
  preserveViewportState(
    scroller,
    () => {
      $("trail-title").textContent = trail.title;
      $("trail-meta").textContent = `${trail.medium === "book" ? "Books" : "Movies"} · ${step.label}`;

      const crumbs = $("trail-breadcrumbs");
      crumbs.replaceChildren();
      const lineage = buildLineage(trail.steps || [], step);
      lineage.forEach((s, idx) => {
        if (idx > 0) {
          const sep = document.createElement("span");
          sep.className = "crumb-sep";
          sep.setAttribute("aria-hidden", "true");
          sep.append(tbIcon("chevron-right", "sm"));
          crumbs.append(sep);
        }
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `crumb-btn${s.id === step.id ? " active" : ""}`;
        btn.dataset.focusKey = `crumb:${s.id}`;
        btn.textContent = s.label;
        btn.addEventListener("click", () => {
          state.activeStepId = s.id;
          renderTrailView();
          syncHash();
        });
        crumbs.append(btn);
      });

      const pivotWrap = $("pivot-chips");
      pivotWrap.replaceChildren();
      for (const chip of step.pivot_chips || []) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "tb-chip";
        const span = document.createElement("span");
        span.textContent = chip;
        btn.append(span);
        btn.addEventListener("click", () => refineExploration({ steerPrompt: chip, label: chip }));
        pivotWrap.append(btn);
      }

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
        setLabelWithRobotIcon(rerollNow, "Reroll 4");
        rerollNow.addEventListener("click", () => refineExploration({ reroll: true }));
        empty.append(msg, rerollNow);
        grid.append(empty);
        return;
      }
      for (const pick of visiblePicks) {
        grid.append(buildPickCard(pick));
      }
    },
    { focusContainer: panel },
  );
}

function makePickCoverPlaceholder(isBook) {
  const ph = document.createElement("div");
  ph.className = "pick-cover-placeholder";
  ph.textContent = isBook ? "Book" : "Film";
  return ph;
}

function buildPickCard(pick) {
  const isBook = pick.medium === "book";
  const isAdded = Boolean(
    pick.on_shelf || pick._loggedStatus === "want" || pick.library_status === "want",
  );
  const card = document.createElement("article");
  card.className = "pick-card";
  if (isAdded) card.classList.add("is-logged");

  const top = document.createElement("div");
  top.className = "pick-top";

  if (pick.cover_url) {
    const img = document.createElement("img");
    img.className = "pick-cover";
    img.src = pick.cover_url;
    img.alt = `${pick.title} cover`;
    img.loading = "lazy";
    img.onerror = () => img.replaceWith(makePickCoverPlaceholder(isBook));
    top.append(img);
  } else {
    top.append(makePickCoverPlaceholder(isBook));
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
    shelfBadge.className = "badge pill-ok";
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
    a.append(lbl, tbIcon("external", "sm"));
    links.append(a);
    card.append(links);
  }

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
    }),
  );

  const addBtn = document.createElement("button");
  addBtn.type = "button";
  addBtn.className = isAdded ? "btn btn-secondary btn-sm" : "btn btn-primary btn-sm";
  addBtn.disabled = isAdded;
  const addSpan = document.createElement("span");
  addSpan.textContent = isAdded ? "Added" : "Add";
  addBtn.append(addSpan);
  addBtn.addEventListener("click", () => savePickAction(pick, "want", ""));

  const consumedBtn = document.createElement("button");
  consumedBtn.type = "button";
  consumedBtn.className = "btn btn-secondary btn-sm";
  const conSpan = document.createElement("span");
  conSpan.textContent = isBook ? "Read" : "Watched";
  consumedBtn.append(conSpan);

  const passBtn = document.createElement("button");
  passBtn.type = "button";
  passBtn.className = "btn btn-ghost btn-sm";
  const passSpan = document.createElement("span");
  passSpan.textContent = "Pass";
  passBtn.append(passSpan);

  actionRow.append(moreBtn, addBtn, consumedBtn, passBtn);
  footer.append(actionRow);

  const ratingStrip = document.createElement("div");
  ratingStrip.className = "rating-strip";
  ratingStrip.setAttribute("role", "group");
  ratingStrip.setAttribute("aria-label", isBook ? "Rate book" : "Rate movie");
  ratingStrip.hidden = true;
  for (const r of RATING_TIERS) {
    const rb = document.createElement("button");
    rb.type = "button";
    rb.className = "rating-btn";
    rb.dataset.ratingTier = r.tier;
    const em = document.createElement("span");
    em.className = "rating-emoji";
    em.setAttribute("aria-hidden", "true");
    em.textContent = r.emoji;
    const lbl = document.createElement("span");
    lbl.textContent = r.value;
    rb.append(em, lbl);
    rb.addEventListener("click", async () => {
      ratingStrip.hidden = true;
      await savePickAction(pick, "consumed", r.value);
    });
    ratingStrip.append(rb);
  }
  footer.append(ratingStrip);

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
      await savePickAction(pick, "passed", "", code);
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

async function savePickAction(pick, status, rating = "", passReason = "") {
  if (pick._saving) return;
  pick._saving = true;
  const prevState = {
    library_status: pick.library_status,
    _loggedStatus: pick._loggedStatus,
    on_shelf: pick.on_shelf,
  };
  pick.library_status = status;
  pick._loggedStatus = status;
  if (status === "want") pick.on_shelf = true;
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
      showToast(`Added "${pick.title}" to Library.`, { tone: "ok" });
    } else if (status === "consumed") {
      const verb = pick.medium === "book" ? "Read" : "Watched";
      const syncTarget = state.sync?.name || "connector";
      showToast(
        res.sync_queued
          ? `Logged "${pick.title}" (${rating || verb}) — syncing to ${syncTarget}.`
          : `Logged "${pick.title}" (${rating || verb}).`,
        { tone: "ok" },
      );
    } else {
      showToast(`Passed on "${pick.title}".`, { tone: "accent" });
    }
    const tasteData = await apiJson(`/api/taste?medium=${encodeURIComponent(state.medium)}`);
    state.taste = tasteData.taste;
    state.sync = tasteData.sync;
    updateCountsUi();
    renderSyncBadges();
  } catch (err) {
    pick.library_status = prevState.library_status;
    pick._loggedStatus = prevState._loggedStatus;
    pick.on_shelf = prevState.on_shelf;
    renderTrailView();
    showToast(err.message || "Could not save item.", { tone: "danger" });
  } finally {
    pick._saving = false;
  }
}

// ── Library / Shelf Tab ──────────────────────────────────────────────────────

function renderShelfFilterControls() {
  const showRating = state.shelfStatus === "consumed" || state.shelfStatus === "all";
  if (!showRating && state.shelfRating) state.shelfRating = "";

  const ratingWrap = $("shelf-rating-pills");
  if (ratingWrap) {
    ratingWrap.hidden = !showRating;
    ratingWrap.replaceChildren();
    if (showRating) {
      for (const r of RATING_TIERS) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "shelf-rating-chip";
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
      btn.className = "tb-chip";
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
    setCountBadge(badge, activeCount);
    badge.hidden = activeCount === 0;
  }
  if (footer) footer.hidden = activeCount === 0;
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
    showToast(err.message || "Could not load library.", { tone: "danger" });
  }
}

function renderShelfList() {
  const scroller = document.querySelector(".workspace-main");
  const panel = $("panel-shelf");
  preserveViewportState(
    scroller,
    () => {
      const list = $("shelf-list");
      list.replaceChildren();
      if (!state.shelfItems.length) {
        const empty = document.createElement("div");
        empty.className = "empty-state";
        const msg = document.createElement("p");
        msg.textContent =
          state.shelfStatus === "want"
            ? "Your Next list is empty. Explore suggestions or import your library to fill it."
            : "No matching items in this view.";
        empty.append(msg);
        list.append(empty);
        return;
      }

      for (const item of state.shelfItems) {
        const card = document.createElement("article");
        card.className = "shelf-item-card";

        const body = document.createElement("div");
        body.className = "shelf-item-body";

        const head = document.createElement("div");
        head.className = "shelf-item-head";

        const title = document.createElement("span");
        title.className = "shelf-item-title";
        title.textContent = item.title;
        head.append(title);

        if (item.rating) {
          const rb = document.createElement("span");
          rb.className = item.rating === "Great" ? "badge pill-ok" : item.rating === "Bad" ? "badge pill-danger" : "badge";
          rb.textContent = item.rating;
          head.append(rb);
        }

        if (item.external_sync_status === "synced" && item.external_url) {
          const a = document.createElement("a");
          a.className = "badge pill-ok";
          a.href = item.external_url;
          a.target = "_blank";
          a.rel = "noopener noreferrer";
          const lbl = document.createElement("span");
          lbl.textContent = "Synced";
          a.append(lbl, tbIcon("external", "sm"));
          head.append(a);
        } else if (item.external_sync_status === "pending") {
          const pb = document.createElement("span");
          pb.className = "badge pill-warn";
          pb.textContent = "Sync pending";
          head.append(pb);
        } else if (item.external_sync_status === "error") {
          const eb = document.createElement("span");
          eb.className = "badge pill-danger";
          eb.title = item.external_sync_error || "Sync failed";
          eb.textContent = "Sync error";
          head.append(eb);
        }

        const metaParts = [
          item.creator,
          item.release_year ? String(item.release_year) : "",
          ...(item.genres || []),
          item.subgenre || "",
        ].filter(Boolean);
        const meta = document.createElement("div");
        meta.className = "muted tiny";
        meta.textContent = metaParts.join(" · ");
        body.append(meta);

        if (item.notes || item.description) {
          const desc = document.createElement("p");
          desc.className = "tiny";
          desc.textContent = item.notes || item.description;
          body.append(desc);
        }

        const actions = document.createElement("div");
        actions.className = "shelf-item-actions";

        if (item.status !== "consumed") {
          const markBtn = document.createElement("button");
          markBtn.type = "button";
          markBtn.className = "btn btn-primary btn-sm";
          markBtn.dataset.focusKey = `shelf-mark:${item.id}`;
          const ms = document.createElement("span");
          ms.textContent = item.medium === "book" ? "Mark Read" : "Mark Watched";
          markBtn.append(ms);
          markBtn.addEventListener("click", () => openItemDialog(item, { defaultStatus: "consumed" }));
          actions.append(markBtn);
        }

        const moreBtn = document.createElement("button");
        moreBtn.type = "button";
        moreBtn.className = "btn btn-ghost btn-sm";
        moreBtn.dataset.focusKey = `shelf-sim:${item.id}`;
        const simSpan = document.createElement("span");
        simSpan.textContent = "Similar";
        moreBtn.append(simSpan);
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
        editBtn.dataset.focusKey = `shelf-edit:${item.id}`;
        const edSpan = document.createElement("span");
        edSpan.textContent = "Edit";
        editBtn.append(edSpan);
        editBtn.addEventListener("click", () => openItemDialog(item));

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "btn-icon btn-icon-danger";
        delBtn.dataset.focusKey = `shelf-del:${item.id}`;
        delBtn.title = "Delete";
        delBtn.setAttribute("aria-label", `Delete ${item.title}`);
        delBtn.append(tbIcon("close"));
        delBtn.addEventListener("click", () => {
          const removed = item;
          state.shelfItems = state.shelfItems.filter((x) => x.id !== item.id);
          renderShelfList();
          showUndoToast(`Deleted "${item.title}"`, {
            durationMs: 5000,
            tone: "danger",
            keepaliveUrl: `/api/library/${encodeURIComponent(item.id)}`,
            keepaliveMethod: "DELETE",
            onUndo: () => {
              state.shelfItems.unshift(removed);
              renderShelfList();
            },
            onCommit: ({ keepalive } = {}) => {
              if (!keepalive) {
                apiJson(`/api/taste?medium=${encodeURIComponent(state.medium)}`)
                  .then((t) => {
                    state.taste = t.taste;
                    updateCountsUi();
                  })
                  .catch(() => undefined);
              }
            },
          });
        });

        actions.append(moreBtn, editBtn, delBtn);
        card.append(head, actions, body);
        list.append(card);
      }
    },
    { focusContainer: panel },
  );
}

// ── Taste & Sync Tab ─────────────────────────────────────────────────────────

function renderTasteTab() {
  const taste = state.taste;
  if (!taste) return;
  $("taste-notes-input").value = taste.notes || "";

  const rWrap = $("taste-ratings-bars");
  rWrap.replaceChildren();
  const ratings = taste.ratings || {};
  const maxR = Math.max(1, ...Object.values(ratings));
  for (const label of ["Great", "Good", "Meh", "Bad"]) {
    rWrap.append(buildBarRow(label, ratings[label] || 0, maxR));
  }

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
      btn.className = "tb-chip";
      const lbl = document.createElement("span");
      lbl.textContent = `${c.name} (${c.count})`;
      btn.append(lbl);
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

// ── Add to Library (One-Step AI Research & Add) & Edit Item Modals ──────────

function isAcceptedAttachment(file) {
  if (!file) return false;
  const mime = String(file.type || "").toLowerCase();
  if (ACCEPTED_ATTACHMENT_MIME_PREFIXES.some((p) => mime.startsWith(p))) return true;
  return ACCEPTED_ATTACHMENT_EXT_RE.test(String(file.name || ""));
}

function setAddItemStatus(message, { tone = "ok" } = {}) {
  const el = $("add-item-status");
  if (!el) return;
  if (!message) {
    el.hidden = true;
    el.textContent = "";
    return;
  }
  el.dataset.tone = tone;
  el.textContent = String(message);
  el.hidden = false;
}

function renderAddItemChip() {
  const slot = $("add-item-chip-slot");
  if (!slot) return;
  slot.replaceChildren();
  if (!_addItemFile) {
    slot.hidden = true;
    return;
  }
  const chip = document.createElement("span");
  chip.className = "autofill-preview-chip";
  const nameSpan = document.createElement("span");
  nameSpan.className = "truncate";
  const kb = Math.max(1, Math.round((_addItemFile.size || 0) / 1024));
  nameSpan.textContent = `${_addItemFile.name || "attachment"} (${kb} KB)`;

  const removeBtn = document.createElement("button");
  removeBtn.type = "button";
  removeBtn.className = "btn-chip-close btn-icon-danger";
  removeBtn.setAttribute("aria-label", `Remove ${_addItemFile.name || "attachment"}`);
  removeBtn.append(tbIcon("close", "sm"));
  removeBtn.addEventListener("click", () => clearAddItemAttachment());

  chip.append(nameSpan, removeBtn);
  slot.append(chip);
  slot.hidden = false;
}

function setAddItemAttachment(file) {
  if (!file) return;
  if (!isAcceptedAttachment(file)) {
    setAddItemStatus("Unsupported file type. Use PNG, JPEG, WebP, GIF, HEIC, or PDF.", { tone: "danger" });
    return;
  }
  _addItemFile = file;
  renderAddItemChip();
  setAddItemStatus("");
}

function clearAddItemAttachment() {
  _addItemFile = null;
  const fi = $("add-item-file");
  if (fi) fi.value = "";
  renderAddItemChip();
}

function renderRatingButtons(container, selectedRating, onSelect) {
  container.replaceChildren();
  for (const r of RATING_TIERS) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "shelf-rating-chip";
    btn.dataset.ratingTier = r.tier;
    btn.setAttribute("aria-pressed", String(selectedRating === r.value));
    const em = document.createElement("span");
    em.className = "rating-emoji";
    em.setAttribute("aria-hidden", "true");
    em.textContent = r.emoji;
    const lbl = document.createElement("span");
    lbl.textContent = r.value;
    btn.append(em, lbl);
    btn.addEventListener("click", () => onSelect(selectedRating === r.value ? "" : r.value));
    container.append(btn);
  }
}

function syncAddItemDialogUi() {
  const mediumHint = $("add-medium-input").value || "auto";
  const effectiveMedium = mediumHint === "auto" ? state.medium : mediumHint;
  const status = $("add-status-input").value || "want";
  const rating = $("add-rating-input").value || "";
  const isBook = effectiveMedium === "book";

  $("add-status-want-label").textContent = isBook ? "To Read" : "To Watch";
  $("add-status-consumed-label").textContent = isBook ? "Read" : "Watched";

  document.querySelectorAll("#add-medium-toggle button").forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.addMedium === mediumHint));
  });
  document.querySelectorAll("#add-status-toggle button").forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.addStatus === status));
  });

  const ratingWrap = $("add-rating-picker");
  const showRating = status === "consumed";
  ratingWrap.hidden = !showRating;
  if (showRating) {
    renderRatingButtons(ratingWrap, rating, (nextRating) => {
      $("add-rating-input").value = nextRating;
      syncAddItemDialogUi();
    });
  } else {
    ratingWrap.replaceChildren();
  }
}

function resetAddItemDialog() {
  if (_addItemAbort) {
    _addItemAbort.abort();
    _addItemAbort = null;
  }
  $("add-item-text").value = "";
  clearAddItemAttachment();
  setAddItemStatus("");
  setBtnLoading($("add-item-submit"), false);
}

function openAddItemDialog() {
  resetAddItemDialog();
  $("add-medium-input").value = "auto";
  $("add-status-input").value = "want";
  $("add-rating-input").value = "";
  syncAddItemDialogUi();
  openDialog($("add-item-dialog"), { initialFocus: $("add-item-text") });
}

function initAddItemDialog() {
  const dlg = $("add-item-dialog");
  const textInput = $("add-item-text");

  $("add-item-browse-btn").addEventListener("click", () => {
    $("add-item-file").click();
  });

  $("add-item-file").addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    if (file) setAddItemAttachment(file);
  });

  dlg.addEventListener("paste", (e) => {
    const items = e.clipboardData?.items;
    if (!items) return;
    for (const item of items) {
      if (item.kind === "file") {
        const file = item.getAsFile();
        if (file && isAcceptedAttachment(file)) {
          e.preventDefault();
          setAddItemAttachment(file);
          return;
        }
      }
    }
  });

  dlg.addEventListener("dragover", (e) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    e.preventDefault();
    textInput.classList.add("is-dragover");
  });
  dlg.addEventListener("dragleave", (e) => {
    if (e.relatedTarget && dlg.contains(e.relatedTarget)) return;
    textInput.classList.remove("is-dragover");
  });
  dlg.addEventListener("drop", (e) => {
    const file = e.dataTransfer?.files?.[0];
    textInput.classList.remove("is-dragover");
    if (!file) return;
    e.preventDefault();
    setAddItemAttachment(file);
  });

  $("add-item-text").addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey || (!e.shiftKey && !$("add-item-text").value.includes("\n")))) {
      e.preventDefault();
      $("add-item-form").requestSubmit();
    }
  });

  document.querySelectorAll("#add-medium-toggle button").forEach((btn) => {
    btn.addEventListener("mousedown", (e) => {
      if (document.activeElement === textInput) e.preventDefault();
    });
    btn.addEventListener("click", (e) => {
      $("add-medium-input").value = btn.dataset.addMedium;
      syncAddItemDialogUi();
      if (e.detail > 0 && document.activeElement !== textInput) {
        focusIfFinePointer(textInput);
      }
    });
  });

  document.querySelectorAll("#add-status-toggle button").forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.dataset.addStatus;
      $("add-status-input").value = next;
      if (next !== "consumed") $("add-rating-input").value = "";
      syncAddItemDialogUi();
    });
  });

  $("add-item-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const rawText = $("add-item-text").value.trim();
    if (!rawText && !_addItemFile) {
      setAddItemStatus("Enter a title, URL, details, or attach a cover/poster image first.", { tone: "danger" });
      $("add-item-text").focus();
      return;
    }

    const submitBtn = $("add-item-submit");
    if (submitBtn.dataset.loading === "true") return;
    if (_addItemAbort) _addItemAbort.abort();
    _addItemAbort = new AbortController();

    setBtnLoading(submitBtn, true);
    setAddItemStatus("");

    try {
      const status = $("add-status-input").value || "want";
      const rating = status === "consumed" ? $("add-rating-input").value || "" : "";
      const fd = new FormData();
      fd.append("medium", $("add-medium-input").value || "auto");
      fd.append("status", status);
      if (rating) fd.append("rating", rating);
      if (rawText) fd.append("query", rawText);
      if (_addItemFile) fd.append("file", _addItemFile);

      const resp = await fetch("/api/library/quick-add", {
        method: "POST",
        credentials: "same-origin",
        body: fd,
        signal: _addItemAbort.signal,
      });
      if (resp.status === 401) {
        closeDialog(dlg);
        showAuthGate();
        return;
      }
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || data.error || `Could not add item (${resp.status})`);
      }

      closeDialog(dlg);
      const saved = data.item || {};
      const detail = [saved.creator, saved.release_year].filter(Boolean).join(", ");
      const displayTitle = detail ? `"${saved.title || rawText}" (${detail})` : `"${saved.title || rawText}"`;
      const destLabel =
        saved.medium && saved.medium !== state.medium
          ? ` to ${saved.medium === "movie" ? "Movies" : "Books"}`
          : "";
      const syncTarget = state.sync?.name || "connector";
      showToast(
        data.sync_queued
          ? `Added ${displayTitle}${destLabel} — syncing to ${syncTarget}.`
          : `Added ${displayTitle}${destLabel}.`,
        { tone: "ok" },
      );
      await refreshAllData();
    } catch (err) {
      if (err?.name === "AbortError") return;
      setAddItemStatus(err?.message || "Could not research and add item.", { tone: "danger" });
    } finally {
      setBtnLoading(submitBtn, false);
    }
  });

  dlg.addEventListener("close", () => {
    dlg.returnValue = "";
    resetAddItemDialog();
  });
}

function openItemDialog(item, { defaultStatus = "" } = {}) {
  if (!item?.id) {
    openAddItemDialog();
    return;
  }
  const medium = item.medium || state.medium;
  const status = defaultStatus || item.status || "want";
  const rating = status === "consumed" ? (item.rating || "") : "";

  $("item-dialog-title").textContent = `Edit "${item.title}"`;
  $("item-edit-id").value = item.id;
  $("item-medium-input").value = medium;
  $("item-status-input").value = status;
  $("item-rating-input").value = rating;
  $("item-cover-url-input").value = item.cover_url || "";
  $("item-length-input").value = item.runtime_or_pages || "";
  $("item-title-input").value = item.title || "";
  $("item-creator-input").value = item.creator || "";
  $("item-year-input").value = item.release_year || "";
  $("item-genres-input").value = (item.genres || []).join(", ");
  $("item-subgenre-input").value = item.subgenre || "";
  $("item-extra-input").value = medium === "book" ? item.translator || "" : item.trailer_url || "";
  $("item-desc-input").value = item.description || "";
  $("item-notes-input").value = item.notes || "";
  setBtnLoading($("item-dialog-submit"), false);

  syncItemDialogUi();
  openDialog($("item-dialog"), { initialFocus: $("item-title-input") });
}

function syncItemDialogUi() {
  const manualMedium = $("item-medium-input").value || "book";
  const status = $("item-status-input").value || "want";
  const rating = $("item-rating-input").value || "";
  const isBook = manualMedium === "book";

  $("item-status-want-label").textContent = isBook ? "To Read" : "To Watch";
  $("item-status-consumed-label").textContent = isBook ? "Read" : "Watched";
  $("item-title-input").placeholder = isBook ? "e.g. The Secret History" : "e.g. The Wailing";
  $("item-creator-label").textContent = isBook ? "Author" : "Director";
  $("item-extra-label").textContent = isBook ? "Translator" : "Trailer URL";

  document.querySelectorAll("#item-medium-toggle button").forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.itemMedium === manualMedium));
  });
  document.querySelectorAll("#item-status-toggle button").forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.itemStatus === status));
  });

  const ratingWrap = $("item-rating-picker");
  const showRating = status === "consumed";
  ratingWrap.hidden = !showRating;
  if (showRating) {
    renderRatingButtons(ratingWrap, rating, (nextRating) => {
      $("item-rating-input").value = nextRating;
      syncItemDialogUi();
    });
  } else {
    ratingWrap.replaceChildren();
  }
}

// ── AI Curator Split-Pane Advisor (D9 Shared Primitives + 10s Proposal Undo) ──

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
    btn.className = "tb-chip";
    const span = document.createElement("span");
    span.textContent = text;
    btn.append(span);
    btn.addEventListener("click", () => {
      $("advisor-input").value = text;
      sendAdvisorMessage(text);
    });
    wrap.append(btn);
  }
}

function buildToolTraceDetails(steps) {
  if (!Array.isArray(steps) || steps.length === 0) return null;
  const details = document.createElement("details");
  details.className = "tb-tool-trace";
  const summary = document.createElement("summary");
  const toolNames = Array.from(new Set(steps.map((s) => s.tool || s.label || "tool"))).slice(0, 3);
  const sumSpan = document.createElement("span");
  sumSpan.textContent = `Ran ${steps.length} tool${steps.length === 1 ? "" : "s"} · ${toolNames.join(", ")}`;
  summary.append(sumSpan);

  const body = document.createElement("div");
  body.className = "tb-tool-body";
  for (const s of steps) {
    const line = document.createElement("code");
    const dur = s.duration ? ` (${Number(s.duration).toFixed(1)}s)` : "";
    line.textContent = `${s.label || s.tool || "tool"}${dur}`;
    body.append(line);
  }
  details.append(summary, body);
  return details;
}

function renderProposalGroup(container, proposals, malformedBlocks = []) {
  if (!container) return;
  const validProps = Array.isArray(proposals) ? proposals : [];
  const cardEntries = [];
  let batchBar = null;

  const updateBatchVisibility = () => {
    if (!batchBar) return;
    const pendingLeft = cardEntries.filter((e) => (e.prop.status || "pending") === "pending").length;
    batchBar.hidden = pendingLeft < 2;
  };

  const applyOneProposal = async (prop) => {
    const res = await apiJson("/api/advisor/apply-proposal", {
      method: "POST",
      body: JSON.stringify({
        proposal_id: prop.id || "",
        id: prop.id || "",
        title: prop.title || "",
        action: prop.action,
        summary: prop.summary || "",
        payload: prop.payload || {},
      }),
    });
    if (res.proposal) Object.assign(prop, res.proposal);
    else prop.status = "applied";
    updateBatchVisibility();
    if (res.action === "start_trail") {
      setActiveTab("explore");
      startExploration({
        query: res.payload?.query || "",
        genre: res.payload?.genre || "",
      });
    } else {
      await refreshAllData();
      showToast(res.summary || `Applied "${prop.title || prop.action}".`, { tone: "ok" });
    }
  };

  const dismissOneProposal = async (prop) => {
    if (prop.id) {
      await apiJson("/api/advisor/proposals/dismiss", {
        method: "POST",
        body: JSON.stringify({ proposal_id: prop.id }),
      }).catch(() => undefined);
    }
    prop.status = "dismissed";
    updateBatchVisibility();
  };

  const undoOneProposal = async (prop) => {
    if (!prop.id) throw new Error("Missing proposal id for undo.");
    const res = await apiJson(`/api/advisor/proposals/${encodeURIComponent(prop.id)}/undo`, {
      method: "POST",
      body: JSON.stringify({}),
    });
    if (res.proposal) Object.assign(prop, res.proposal);
    else prop.status = "undone";
    await refreshAllData();
    showToast(res.summary || `Undid "${prop.title || prop.action}".`, { tone: "accent" });
  };

  const pendingItems = validProps.filter((p) => (p.status || "pending") === "pending");
  if (pendingItems.length >= 2) {
    batchBar = renderProposalBatchBar(pendingItems.length, {
      onApplyAll: async () => {
        const toApply = cardEntries.filter((e) => (e.prop.status || "pending") === "pending");
        if (!toApply.length) return;
        try {
          const res = await apiJson("/api/advisor/proposals/batch-apply", {
            method: "POST",
            body: JSON.stringify({
              proposal_ids: toApply.map((e) => e.prop.id).filter(Boolean),
              proposals: toApply.map((e) => e.prop),
            }),
          });
          const byId = new Map((res.applied || []).map((p) => [p.id, p]));
          const failedIds = new Set((res.failed || []).map((p) => p?.id).filter(Boolean));
          let launchTrail = null;
          for (const entry of toApply) {
            const updated = byId.get(entry.prop.id);
            if (updated) {
              Object.assign(entry.prop, updated);
              entry.card.setProposalState("applied");
              if (updated.action === "start_trail") launchTrail = updated.payload || {};
            } else if (failedIds.has(entry.prop.id)) {
              entry.prop.status = "failed";
              entry.card.setProposalState("failed");
            }
          }
          updateBatchVisibility();
          await refreshAllData();
          if (launchTrail) {
            setActiveTab("explore");
            startExploration({ query: launchTrail.query || "", genre: launchTrail.genre || "" });
          }
          const appliedCount = res.count || byId.size;
          if (failedIds.size > 0) {
            showToast(`Applied ${appliedCount}, ${failedIds.size} failed.`, { tone: "warm" });
          } else {
            showToast(`Applied ${appliedCount} proposals.`, { tone: "ok" });
          }
        } catch (err) {
          showToast(err.message || "Could not apply all proposals.", { tone: "danger" });
        }
      },
      onDismissAll: async () => {
        const toDismiss = cardEntries.filter((e) => (e.prop.status || "pending") === "pending");
        if (!toDismiss.length) return;
        const ids = toDismiss.map((e) => e.prop.id).filter(Boolean);
        if (ids.length) {
          await apiJson("/api/advisor/proposals/dismiss", {
            method: "POST",
            body: JSON.stringify({ proposal_ids: ids }),
          }).catch(() => undefined);
        }
        for (const entry of toDismiss) {
          entry.prop.status = "dismissed";
          entry.card.setProposalState("dismissed");
        }
        updateBatchVisibility();
      },
    });
    container.append(batchBar);
  }

  for (const prop of validProps) {
    const canUndo = prop.action === "save_want" || prop.action === "log_consumed";
    let undoWindowMs = canUndo ? 10000 : 0;
    if (canUndo && (prop.status || "pending") === "applied") {
      const expiresAt = prop.meta?.undo_expires_at ? Date.parse(prop.meta.undo_expires_at) : 0;
      undoWindowMs = expiresAt ? Math.max(0, expiresAt - Date.now()) : 0;
    }
    const card = renderProposalCard(prop, {
      onApply: () => applyOneProposal(prop),
      onDismiss: () => dismissOneProposal(prop),
      onUndo: canUndo ? () => undoOneProposal(prop) : null,
      undoWindowMs,
    });
    cardEntries.push({ prop, card });
    container.append(card);
  }

  for (const rawBad of malformedBlocks || []) {
    container.append(
      renderProposalCard({
        state: "malformed",
        title: "Malformed AI proposal (click to inspect)",
        malformedRaw: rawBad,
      }),
    );
  }
}

function getLastUserMessageText() {
  for (let i = state.advisorMessages.length - 1; i >= 0; i -= 1) {
    if (state.advisorMessages[i].role === "user") {
      return state.advisorMessages[i].content || "";
    }
  }
  return "";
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
  const lastAssistantIdx = state.advisorMessages.reduce(
    (acc, m, idx) => (m.role === "assistant" ? idx : acc),
    -1,
  );
  state.advisorMessages.forEach((msg, idx) => {
    box.append(buildMessageBubble(msg, { allowRetry: idx === lastAssistantIdx }));
  });
  _chatAutoScroll?.reset();
}

function buildMessageBubble(msg, { allowRetry = false } = {}) {
  const el = document.createElement("div");
  el.className = `chat-msg ${msg.role === "assistant" ? "chat-msg-assistant" : "chat-msg-user"}`;

  if (msg.role === "assistant" && msg.steps?.length) {
    const trace = buildToolTraceDetails(msg.steps);
    if (trace) el.append(trace);
  }

  const body = document.createElement("div");
  body.className = msg.role === "assistant" ? "chat-md" : "chat-body";
  if (msg.role === "assistant") {
    renderMarkdown(body, msg.content || "");
  } else {
    body.textContent = msg.content || "";
  }
  el.append(body);

  if (msg.proposals?.length || msg.malformed_proposals?.length) {
    const stack = document.createElement("div");
    stack.className = "chat-proposals-stack";
    renderProposalGroup(stack, msg.proposals || [], msg.malformed_proposals || []);
    el.append(stack);
  }

  if (msg.role === "assistant") {
    const retryPrompt = allowRetry ? getLastUserMessageText() : "";
    el.append(
      renderTurnFooter({
        text: msg.content || "",
        model: msg.model_used || "",
        onRetry: retryPrompt ? () => sendAdvisorMessage(retryPrompt) : null,
      }),
    );
  }
  return el;
}

async function sendAdvisorMessage(rawText) {
  const text = String(rawText || "").trim();
  if (!text || state.advisorStreaming) return;
  await ensureAdvisorLoaded();
  if (!state.advisorThreadId) return;

  $("advisor-input").value = "";
  state.advisorStreaming = true;
  $("advisor-send-btn").disabled = true;
  $("advisor-cancel-btn").hidden = false;

  const box = $("advisor-messages");
  if (!state.advisorMessages.length) box.replaceChildren();
  state.advisorMessages.push({ role: "user", content: text });
  box.append(buildMessageBubble({ role: "user", content: text }));

  const liveBubble = document.createElement("div");
  liveBubble.className = "chat-msg chat-msg-assistant";
  const activityEl = document.createElement("div");
  const traceSlot = document.createElement("div");
  const liveBody = document.createElement("div");
  liveBody.className = "chat-md";
  const proposalSlot = document.createElement("div");
  proposalSlot.className = "chat-proposals-stack";
  const footerSlot = document.createElement("div");
  liveBubble.append(activityEl, traceSlot, liveBody, proposalSlot, footerSlot);
  box.append(liveBubble);
  _chatAutoScroll?.reset();

  const startedAt = performance.now();
  let activityCtrl = renderLiveActivity(activityEl, { text: "Thinking...", startedAt, active: true });
  const liveSteps = [];
  let rawAccum = "";
  let lastPaint = 0;
  let paintTimerId = null;

  const cancelPendingPaint = () => {
    if (paintTimerId !== null) {
      window.clearTimeout(paintTimerId);
      paintTimerId = null;
    }
  };

  const paintLive = () => {
    const sanitized = sanitizeStreamingProposals(rawAccum, PROPOSAL_FENCE, { isFinal: false });
    renderMarkdown(liveBody, sanitized.text);
    syncPendingProposalPlaceholder(proposalSlot, sanitized);
    _chatAutoScroll?.scrollToBottom();
  };

  const refreshLiveTrace = () => {
    traceSlot.replaceChildren();
    const trace = buildToolTraceDetails(liveSteps);
    if (trace) traceSlot.append(trace);
  };

  try {
    const res = await fetch(`/api/advisor/threads/${encodeURIComponent(state.advisorThreadId)}/chat`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: text,
        medium: state.medium,
        trail_id: state.activeTrail?.id || "",
        active_tab: state.tab,
      }),
    });
    if (res.status === 401) {
      showAuthGate();
      return;
    }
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
        const kind = payload.type || evName;
        if (kind === "text_delta" || kind === "delta") {
          rawAccum += payload.text || "";
          const now = Date.now();
          if (now - lastPaint >= 65) {
            cancelPendingPaint();
            lastPaint = now;
            paintLive();
          } else if (paintTimerId === null) {
            paintTimerId = window.setTimeout(() => {
              paintTimerId = null;
              lastPaint = Date.now();
              paintLive();
            }, 65);
          }
        } else if (kind === "proposal_building") {
          syncPendingProposalPlaceholder(proposalSlot, {
            buildingProposal: Boolean(payload.building),
            pendingCount: payload.count || 1,
            titles: payload.titles || [],
          });
        } else if (kind === "tool_start" || kind === "tool_end" || kind === "step") {
          const step = payload.step || { tool: payload.tool, label: payload.detail || payload.tool };
          const idx = typeof step.index === "number" ? step.index : liveSteps.length;
          liveSteps[idx] = step;
          refreshLiveTrace();
          activityCtrl = renderLiveActivity(activityEl, {
            text: step.label || step.tool || "Working...",
            startedAt,
            active: true,
          });
        } else if (kind === "status" && payload.status === "cancelled") {
          cancelPendingPaint();
          activityCtrl.stop();
          renderLiveActivity(activityEl, { active: false });
          showToast("Cancelled AI Curator turn.", { tone: "warm" });
        } else if (kind === "error") {
          cancelPendingPaint();
          activityCtrl.stop();
          renderLiveActivity(activityEl, { active: false });
          const errP = document.createElement("p");
          errP.className = "error-banner";
          errP.textContent = payload.message || payload.error || "Curator error";
          liveBody.append(errP);
        } else if (kind === "done") {
          cancelPendingPaint();
          activityCtrl.stop();
          renderLiveActivity(activityEl, { active: false });
          const fallbackSanitized = sanitizeStreamingProposals(rawAccum, PROPOSAL_FENCE, { isFinal: true });
          const saved = payload.message || {
            role: "assistant",
            content: payload.clean_text || fallbackSanitized.text,
            proposals: payload.proposals || [],
            steps: payload.steps || liveSteps,
            model_used: payload.model || "",
          };
          const finalText = saved.content || fallbackSanitized.text;
          renderMarkdown(liveBody, finalText);
          proposalSlot.replaceChildren();
          const malformed = Array.isArray(payload.malformed_proposals)
            ? payload.malformed_proposals
            : fallbackSanitized.malformedBlocks;
          renderProposalGroup(proposalSlot, saved.proposals || [], malformed);
          if (saved.steps?.length) {
            traceSlot.replaceChildren();
            const trace = buildToolTraceDetails(saved.steps);
            if (trace) traceSlot.append(trace);
          }
          footerSlot.replaceChildren(
            renderTurnFooter({
              text: finalText,
              model: saved.model_used || payload.model || "",
              onRetry: () => sendAdvisorMessage(text),
            }),
          );
          state.advisorMessages.push(saved);
          const activeThread = state.advisorThreads.find((t) => t.id === state.advisorThreadId);
          if (activeThread && activeThread.title === "Curator Chat") {
            activeThread.title = text.slice(0, 60);
            renderAdvisorThreads();
          }
          _chatAutoScroll?.scrollToBottom();
        }
      }
    }
  } catch (err) {
    cancelPendingPaint();
    activityCtrl.stop();
    renderLiveActivity(activityEl, { active: false });
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = err.message || "Stream interrupted.";
    liveBody.append(errP);
  } finally {
    cancelPendingPaint();
    activityCtrl.stop();
    state.advisorStreaming = false;
    $("advisor-send-btn").disabled = false;
    $("advisor-cancel-btn").hidden = true;
  }
}

// ── External Sync Actions ────────────────────────────────────────────────────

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

// ── Event Wiring & Bootstrap ─────────────────────────────────────────────────

function wireEvents() {
  initAddItemDialog();

  _shortcutsCtrl = initShortcutsDialog({
    appShell: $("app-shell"),
    shortcuts: [
      { description: "Toggle AI Curator", keys: ["Ctrl/Cmd", ".", "or", "a"] },
      { description: "Suggestions / Library / Settings", keys: ["1", "2", "3"] },
      { description: "Switch Books / Movies", keys: ["b", "m"] },
      { description: "Add Book or Movie", keys: ["n"] },
      { description: "Shortcuts help", keys: ["?"] },
      { description: "Close drawer / dialog", keys: ["Esc"] },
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
    suiteMenu.addEventListener("tb-shortcuts", () => _shortcutsCtrl.open());
    suiteMenu.addEventListener("tb-logout", () => signOut());
  }

  initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    cssVar: "--advisor-width",
    storageKey: LS.advisorWidth,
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
    storageKeyOpen: LS.advisorOpen,
    breakpointPx: 960,
    onOpen: () => {
      $("toggle-advisor-btn").setAttribute("aria-label", "Close AI Curator");
      ensureAdvisorLoaded();
    },
    onClose: () => {
      $("toggle-advisor-btn").setAttribute("aria-label", "Open AI Curator");
    },
  });
  $("toggle-advisor-btn").setAttribute(
    "aria-label",
    _advisorDrawer.isOpen() ? "Close AI Curator" : "Open AI Curator",
  );

  _chatAutoScroll = initChatAutoScroll($("advisor-messages"));

  initChatComposer({
    textarea: $("advisor-input"),
    form: $("advisor-form"),
    onSubmit: (val) => sendAdvisorMessage(val),
  });
  disableAutofill($("advisor-input"));

  $("dev-login-btn").addEventListener("click", async () => {
    try {
      const boot = await fetchBootstrap();
      if (!boot.authenticated) throw new Error("Dev login unavailable.");
      await onSignedIn(boot);
    } catch (err) {
      $("auth-error").textContent = err.message || "Dev login unavailable.";
      $("auth-error").hidden = false;
    }
  });

  document.querySelectorAll(".tab-btn, .mobile-nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => setActiveTab(btn.dataset.tab));
  });
  document.querySelectorAll(".medium-btn").forEach((btn) => {
    btn.addEventListener("click", () => setMedium(btn.dataset.medium));
  });
  $("topbar-add-btn").addEventListener("click", () => openAddItemDialog());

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
        chip.setAttribute("aria-pressed", "false");
      } else {
        document.querySelectorAll(`.refiner-chip[data-refiner="${key}"]`).forEach((c) => {
          c.setAttribute("aria-pressed", "false");
        });
        state.refiners[key] = val;
        chip.setAttribute("aria-pressed", "true");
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
    const ok = await confirmDialog({
      title: "Delete trail",
      message: `Delete exploration trail "${state.activeTrail.title}"?`,
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    await apiJson(`/api/trails/${encodeURIComponent(state.activeTrail.id)}`, { method: "DELETE" });
    state.activeTrail = null;
    state.activeStepId = "";
    await refreshAllData();
    syncHash();
    showToast("Deleted trail.", { tone: "accent" });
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
      document.querySelectorAll(".filter-pill").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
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
    swapPanel(
      $("panel-shelf"),
      () => {
        drawer.hidden = !open;
      },
      { revealSelector: "#shelf-filters-drawer" },
    );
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

  // Taste notes, exports & sync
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
      showToast(err.message || "Could not save notes.", { tone: "danger" });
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

  // Edit item modal toggles & submit
  document.querySelectorAll("#item-medium-toggle button").forEach((btn) => {
    btn.addEventListener("click", () => {
      $("item-medium-input").value = btn.dataset.itemMedium;
      syncItemDialogUi();
    });
  });
  document.querySelectorAll("#item-status-toggle button").forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.dataset.itemStatus;
      $("item-status-input").value = next;
      if (next !== "consumed") $("item-rating-input").value = "";
      syncItemDialogUi();
    });
  });

  $("item-form").addEventListener("submit", async (e) => {
    e.preventDefault();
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
    setBtnLoading(submitBtn, true);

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
        closeDialog($("item-dialog"));
        showToast(`Saved "${title}".`, { tone: "ok" });
      }
      await refreshAllData();
    } catch (err) {
      showToast(err.message || "Could not save item.", { tone: "danger" });
    } finally {
      setBtnLoading(submitBtn, false);
    }
  });

  // CSV modal
  $("open-csv-btn").addEventListener("click", () => {
    $("csv-medium-select").value = state.medium;
    $("csv-file-input").value = "";
    $("csv-status").textContent = "";
    openDialog($("csv-dialog"));
  });
  $("csv-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const file = $("csv-file-input").files?.[0];
    if (!file) {
      $("csv-status").textContent = "Choose a CSV file first.";
      return;
    }
    const btn = $("csv-submit-btn");
    setBtnLoading(btn, true);
    $("csv-status").textContent = "Importing...";
    try {
      const csvText = await file.text();
      const res = await apiJson("/api/library/import-csv", {
        method: "POST",
        body: JSON.stringify({ medium: $("csv-medium-select").value, csv_text: csvText }),
      });
      closeDialog($("csv-dialog"));
      showToast(`Imported ${res.created} new, updated ${res.updated}.`, { tone: "ok" });
      await refreshAllData();
    } catch (err) {
      $("csv-status").textContent = err.message || "Import failed.";
    } finally {
      setBtnLoading(btn, false);
    }
  });

  // AI Curator thread controls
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
    const ok = await confirmDialog({
      title: "Delete thread",
      message: "Delete this Curator conversation?",
      confirmLabel: "Delete",
      danger: true,
    });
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

  // App-specific keyboard shortcuts (Ctrl/Cmd+., a, Esc, and ? handled by shared drawer/shortcuts)
  document.addEventListener("keydown", (e) => {
    if ($("app-shell").hidden) return;
    if (document.querySelector("dialog:modal")) return;
    const tag = (e.target?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "1") setActiveTab("explore");
    else if (e.key === "2") setActiveTab("shelf");
    else if (e.key === "3") setActiveTab("taste");
    else if (e.key === "b") setMedium("book");
    else if (e.key === "m") setMedium("movie");
    else if (e.key === "n") {
      e.preventDefault();
      openAddItemDialog();
    }
  });

  window.addEventListener("hashchange", () => applyHashState({ resetDefaults: true }));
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
  const boot = await fetchBootstrap();
  if (boot.authenticated) {
    await onSignedIn(boot);
  } else {
    showAuthGate();
  }
}

bootstrap();
