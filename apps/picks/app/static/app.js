/* Picks — Thin Entrypoint: Medium/Tab Routing, URL Hash Sync, Hook Wiring & Boot */

import {
  fetchBootstrap,
  initSettingsModal,
  initShortcutsDialog,
  initToolboxTimezone,
  swapPanel,
} from "toolbox-ui";
import {
  ensureAdvisorLoaded,
  initAdvisor,
  isAdvisorOpen,
  renderAdvisorPrompts,
  wireAdvisorEvents,
} from "./js/advisor.js";
import { apiJson, refreshAllData } from "./js/api.js";
import { onSignedIn, showAuthGate, signOut, wireAuthEvents } from "./js/auth.js";
import { $, resetMainScroll } from "./js/dom.js";
import {
  clearEnrichCache,
  initAddItemDialog,
  initCsvDialog,
  initEditItemDialog,
  initItemDetailDialog,
  openAddItemDialog,
  openCsvDialog,
  openItemDetailDialog,
  openItemDialog,
} from "./js/modals/items.js";
import { appHooks, saveMedium, state } from "./js/state.js";
import {
  openTrail,
  renderExploreView,
  startExploration,
  wireExploreEvents,
} from "./js/views/explore.js";
import {
  loadShelf,
  renderShelfFilterControls,
  renderShelfList,
  updateCountsUi,
  wireLibraryEvents,
} from "./js/views/library.js";
import {
  openSyncDialog,
  renderSyncBadges,
  startSyncPolling,
  wireSettingsEvents,
} from "./js/views/settings.js";

let _shortcutsCtrl = null;
let _lastAppliedUrl = "";

// ── URL Hash State ───────────────────────────────────────────────────────────

function buildHashUrl() {
  const params = new URLSearchParams();
  if (state.tab !== "explore") params.set("tab", state.tab);
  if (state.medium !== "book") params.set("m", state.medium);
  if (state.tab === "explore" && state.activeTrail) {
    params.set("trail", state.activeTrail.id);
    if (state.activeStepId) params.set("step", state.activeStepId);
  }
  const nextHash = params.toString() ? `#${params.toString()}` : "";
  return `${window.location.pathname}${nextHash}`;
}

function syncHash({ push = true } = {}) {
  const nextUrl = buildHashUrl();
  const currentUrl = `${window.location.pathname}${window.location.hash}`;
  _lastAppliedUrl = nextUrl;
  if (currentUrl !== nextUrl) {
    if (push) history.pushState({ url: nextUrl }, "", nextUrl);
    else history.replaceState({ url: nextUrl }, "", nextUrl);
  }
}

function applyHashState({ resetDefaults = true, force = false } = {}) {
  const currentUrl = `${window.location.pathname}${window.location.hash}`;
  if (!force && resetDefaults && currentUrl === _lastAppliedUrl) return;
  _lastAppliedUrl = currentUrl;

  const raw = window.location.hash.replace(/^#/, "");
  const params = new URLSearchParams(raw);
  const tab = params.get("tab") || (resetDefaults ? "explore" : state.tab);
  const rawMedium = params.get("m");
  const nextMedium =
    rawMedium === "book" || rawMedium === "movie"
      ? rawMedium
      : resetDefaults
        ? "book"
        : state.medium;
  const mediumChanged = nextMedium !== state.medium;
  if (mediumChanged) {
    state.medium = nextMedium;
    saveMedium(nextMedium);
    state.shelfGenre = "";
    state.shelfGenres = null;
    state.stackItems = [];
    state.unpinnedWantPool = [];
    state.drawItemIds = [];
    state.finishingItemId = "";
    state.finishingRating = "";
    state.finishingNote = "";
    applyMediumUi();
    renderAdvisorPrompts();
    resetMainScroll();
  }
  setActiveTab(["explore", "shelf"].includes(tab) ? tab : "explore", { updateHash: false });
  const trailId = params.get("trail");
  const restoringTrail = Boolean(trailId && state.tab === "explore");
  if (restoringTrail) {
    openTrail(trailId, params.get("step") || "", { updateHash: false, silentNotFound: true });
  } else if (resetDefaults) {
    state.activeTrail = null;
    state.activeStepId = "";
    renderExploreView();
  }
  if (!resetDefaults && !restoringTrail) {
    syncHash({ push: false });
  } else if (mediumChanged) {
    refreshAllData();
  }
}

// ── Medium & Tab Switching ───────────────────────────────────────────────────

function applyMediumUi() {
  const isBook = state.medium === "book";
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".medium-btn")).forEach((btn) => {
    const active = btn.dataset.medium === state.medium;
    btn.setAttribute("aria-pressed", String(active));
  });
  $("explore-hero-title").textContent = "Suggestions";
  $("seed-input").placeholder = "Genre, mood, or title...";
  $("shelf-heading").textContent = "Library";
  $("pill-consumed-label").textContent = isBook ? "Read" : "Watched";
  $("include-shelf-label").textContent = isBook
    ? "Include my unread books"
    : "Include my unwatched movies";
  const stackHeading = $("nightstand-heading");
  if (stackHeading) stackHeading.textContent = isBook ? "On the Nightstand" : "Up Next Queue";
  const shortLabel = $("draw-short-label");
  if (shortLabel) shortLabel.textContent = isBook ? "Under 250 pp." : "Under 1h 50m";
  const lenChip = $("refiner-length-chip");
  if (lenChip) {
    const nextVal = isBook ? "Short & tight" : "Under 2h";
    const nextLabel = isBook ? "Short" : "Under 2h";
    lenChip.dataset.value = nextVal;
    const sp = lenChip.querySelector("span");
    if (sp) sp.textContent = nextLabel;
    if (state.refiners.length) {
      state.refiners.length = nextVal;
    }
  }
}

function setActiveTab(tab, { updateHash = true } = {}) {
  if (tab !== "explore" && tab !== "shelf") return;
  const sameTab = state.tab === tab;
  if (sameTab && tab === "explore" && state.activeTrail && updateHash) {
    state.activeTrail = null;
    state.activeStepId = "";
    renderExploreView();
    resetMainScroll();
    syncHash({ push: true });
    return;
  }
  state.tab = tab;
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#tabs-bar .tab-btn[data-tab]")).forEach((btn) => {
    const active = btn.dataset.tab === tab;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#mobile-bottom-nav .mobile-nav-btn[data-tab]")).forEach((btn) => {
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
    },
    { revealSelector: ".tab-panel" },
  );
  if (!sameTab) {
    resetMainScroll();
  }
  if (updateHash) syncHash({ push: true });
  if (tab === "shelf") loadShelf();
}

async function setMedium(medium) {
  if (medium !== "book" && medium !== "movie") return;
  if (state.medium === medium) return;
  state.medium = medium;
  saveMedium(medium);
  state.activeTrail = null;
  state.activeStepId = "";
  state.shelfGenre = "";
  state.shelfGenres = null;
  state.stackItems = [];
  state.unpinnedWantPool = [];
  state.drawItemIds = [];
  state.finishingItemId = "";
  state.finishingRating = "";
  state.finishingNote = "";
  applyMediumUi();
  renderAdvisorPrompts();
  resetMainScroll();
  syncHash();
  await refreshAllData();
  resetMainScroll();
}

// ── Cross-Module Hook Wiring ─────────────────────────────────────────────────

Object.assign(appHooks, {
  showAuthGate,
  applyMediumUi,
  applyHashState,
  syncHash,
  setActiveTab,
  refreshAllData,
  renderExploreView,
  startExploration,
  updateCountsUi,
  renderShelfFilterControls,
  renderShelfList,
  loadShelf,
  renderSyncBadges,
  startSyncPolling,
  openItemDialog,
  openItemDetailDialog,
  clearEnrichCache,
  isAdvisorOpen,
  ensureAdvisorLoaded,
  renderAdvisorPrompts,
});

// ── Shell Events & Bootstrap ─────────────────────────────────────────────────

function wireEvents() {
  initAddItemDialog();
  initEditItemDialog();
  initItemDetailDialog();
  initCsvDialog();

  _shortcutsCtrl = initShortcutsDialog({
    appShell: $("app-shell"),
    shortcuts: [
      { description: "Toggle AI Curator", keys: ["Ctrl/Cmd", ".", "or", "a"] },
      { description: "Suggestions / Library", keys: ["1", "2"] },
      { description: "Switch Books / Movies", keys: ["b", "m"] },
      { description: "Add Book or Movie", keys: ["n"] },
      { description: "Open Settings", keys: [","] },
      { description: "Shortcuts help", keys: ["?"] },
      { description: "Close drawer / dialog", keys: ["Esc"] },
    ],
  });

  initSettingsModal({
    appShell: $("app-shell"),
    onSuiteSaved: (suitePrefs) => {
      state.suitePrefs = suitePrefs;
      initToolboxTimezone(suitePrefs);
      renderSyncBadges();
      renderExploreView();
    },
    onAppSaved: () => {
      void refreshAllData();
    },
    onDeepLink: (detail) => {
      if (detail.action === "import_csv") {
        openCsvDialog();
        return;
      }
      if (detail.action === "external_sync") {
        openSyncDialog();
        return;
      }
      if (detail.tab && ["explore", "shelf"].includes(detail.tab)) {
        setActiveTab(detail.tab);
      }
    },
  });

  const suiteMenu = $("suite-menu");
  if (suiteMenu) {
    suiteMenu.addEventListener("tb-shortcuts", () => _shortcutsCtrl.open());
    suiteMenu.addEventListener("tb-logout", () => signOut());
  }

  initAdvisor();
  wireAuthEvents();
  wireExploreEvents();
  wireLibraryEvents();
  wireSettingsEvents();
  wireAdvisorEvents();

  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#tabs-bar .tab-btn[data-tab], #mobile-bottom-nav .mobile-nav-btn[data-tab]")
  ).forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!btn.dataset.tab) return;
      setActiveTab(btn.dataset.tab);
    });
  });
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".medium-btn")).forEach((btn) => {
    btn.addEventListener("click", () => setMedium(btn.dataset.medium));
  });
  $("topbar-add-btn").addEventListener("click", () => openAddItemDialog());

  // App-specific keyboard shortcuts (Ctrl/Cmd+., a, Esc, and ? handled by shared drawer/shortcuts)
  document.addEventListener("keydown", (e) => {
    if ($("app-shell").hidden) return;
    if (document.querySelector("dialog:modal")) return;
    const target = /** @type {HTMLElement | null} */ (e.target);
    const tag = (target?.tagName || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || target?.isContentEditable) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "1") setActiveTab("explore");
    else if (e.key === "2") setActiveTab("shelf");
    else if (e.key === "b") setMedium("book");
    else if (e.key === "m") setMedium("movie");
    else if (e.key === "n") {
      e.preventDefault();
      openAddItemDialog();
    }
  });

  window.addEventListener("popstate", () => applyHashState({ resetDefaults: true }));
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
