/* Picks — Thin Entrypoint: Medium/Tab Routing, URL Hash Sync, Hook Wiring & Boot */

import { fetchBootstrap, initShortcutsDialog, swapPanel } from "toolbox-ui";
import {
  ensureAdvisorLoaded,
  initAdvisor,
  isAdvisorOpen,
  renderAdvisorPrompts,
  wireAdvisorEvents,
} from "./js/advisor.js";
import { apiJson, refreshAllData } from "./js/api.js";
import { onSignedIn, showAuthGate, signOut, wireAuthEvents } from "./js/auth.js";
import { $ } from "./js/dom.js";
import {
  initAddItemDialog,
  initCsvDialog,
  initEditItemDialog,
  openAddItemDialog,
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
  updateCountsUi,
  wireLibraryEvents,
} from "./js/views/library.js";
import {
  renderSyncBadges,
  renderTasteTab,
  startSyncPolling,
  wireSettingsEvents,
} from "./js/views/settings.js";

let _shortcutsCtrl = null;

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
    saveMedium(medium);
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
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".medium-btn")).forEach((btn) => {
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
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".tab-btn")).forEach((btn) => {
    const active = btn.dataset.tab === tab;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".mobile-nav-btn")).forEach((btn) => {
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
  saveMedium(medium);
  state.activeTrail = null;
  state.activeStepId = "";
  state.shelfGenre = "";
  state.shelfGenres = null;
  applyMediumUi();
  renderAdvisorPrompts();
  syncHash();
  await refreshAllData();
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
  loadShelf,
  renderSyncBadges,
  renderTasteTab,
  startSyncPolling,
  openItemDialog,
  isAdvisorOpen,
  ensureAdvisorLoaded,
});

// ── Shell Events & Bootstrap ─────────────────────────────────────────────────

function wireEvents() {
  initAddItemDialog();
  initEditItemDialog();
  initCsvDialog();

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

  initAdvisor();
  wireAuthEvents();
  wireExploreEvents();
  wireLibraryEvents();
  wireSettingsEvents();
  wireAdvisorEvents();

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".tab-btn, .mobile-nav-btn")).forEach((btn) => {
    btn.addEventListener("click", () => setActiveTab(btn.dataset.tab));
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
