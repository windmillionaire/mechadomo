/* Radar — Thin Entrypoint: Mode/Tab Routing, Hook Wiring & Boot */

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
  renderAdvisorStarterPrompts,
  wireAdvisorEvents,
} from "./js/advisor.js";
import {
  ensureAllPlacesLoaded,
  loadEvents,
  loadGazetteerPlaces,
  loadNowData,
  loadPlaces,
  refreshAllData,
} from "./js/api.js";
import { onSignedIn, showAuthGate, signOut, wireAuthEvents } from "./js/auth.js";
import { $, isAcceptedAttachment, setCountBadge } from "./js/dom.js";
import { renderFacetSelects, wireFacetEvents } from "./js/facets.js";
import { initAddDialog, openAddDialog } from "./js/modals/add.js";
import { initEditDialog, openEditDialog } from "./js/modals/edit.js";
import { initEventDetailDialog, openEventDetailDialog } from "./js/modals/event_detail.js";
import { initPlaceDetailDialog, openPlaceDetailDialog } from "./js/modals/place_detail.js";
import {
  captureShareQueryParams,
  drainPendingShares,
  wireShareTargetEvents,
} from "./js/share_target.js";
import { appHooks, saveMode, state } from "./js/state.js";
import {
  initDiscoverLocation,
  loadDiscoverHistory,
  renderDiscoverAreaChips,
  renderDiscoverHome,
  renderDiscoverResult,
  runDiscover,
  selectDiscoverLocation,
  syncDiscoverMeta,
  wireDiscoverViewEvents,
} from "./js/views/discover.js";
import { renderEventsTimeline } from "./js/views/events.js";
import {
  renderNeighborhoodsView,
  wireNeighborhoodsViewEvents,
} from "./js/views/neighborhoods.js";
import {
  renderNowTab,
  requestNowNearbyPlaces,
  tryAutoLocateNearbyPlaces,
  updateWrapupBadges,
  wireNowViewEvents,
} from "./js/views/now.js";
import {
  destroyLeafletMap,
  invalidateLeafletMap,
  renderPlacesList,
  renderPlacesMap,
  setPlacesView,
  wirePlacesViewEvents,
} from "./js/views/places.js";
import {
  filterByRecommendedSource,
  initSourceHitRateTable,
  renderSourceHitRateIndex,
} from "./js/views/sources.js";

let _shortcutsCtrl = null;

// ── Global Mode Switcher (Places | Events) & 3-Tab Navigation ────────────────

function updateSavedCountBadge() {
  const counts = state.nowData?.counts || {};
  const savedTotal =
    state.mode === "event"
      ? counts.events_active || 0
      : (counts.places_want || 0) + (counts.places_visited || 0);
  setCountBadge($("count-saved"), savedTotal);
  setCountBadge($("mobile-saved-count"), savedTotal);
}

function applyModeUi({ clearDiscover = true } = {}) {
  const isEvent = state.mode === "event";
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#mode-switch .mode-btn")).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.mode === state.mode));
  });

  $("now-places-view").hidden = isEvent;
  $("now-events-view").hidden = !isEvent;
  $("saved-places-view").hidden = isEvent;
  $("saved-events-view").hidden = !isEvent;

  updateSavedCountBadge();
  updateWrapupBadges();

  if (clearDiscover) {
    state.discoverResult = null;
  }
  syncDiscoverMeta();
  renderDiscoverResult();

  if (state.tab === "saved" && !isEvent) {
    if (state.placesView === "map") {
      renderPlacesMap();
    } else if (state.placesView === "neighborhoods") {
      renderNeighborhoodsView();
    }
  } else if (isEvent) {
    destroyLeafletMap();
  }
}

function syncHash({ push = true } = {}) {
  const params = new URLSearchParams();
  if (state.tab !== "now") params.set("tab", state.tab);
  if (state.mode !== "place") params.set("m", state.mode);
  const nextHash = params.toString() ? `#${params.toString()}` : "";
  const nextUrl = `${window.location.pathname}${nextHash}`;
  const currentUrl = `${window.location.pathname}${window.location.hash}`;
  if (currentUrl !== nextUrl) {
    if (push) history.pushState(null, "", nextUrl);
    else history.replaceState(null, "", nextUrl);
  }
}

function applyHashState({ resetDefaults = true } = {}) {
  const raw = window.location.hash.replace(/^#/, "");
  const params = new URLSearchParams(raw);
  const rawMode = params.get("m");
  const nextMode =
    rawMode === "place" || rawMode === "event"
      ? rawMode
      : resetDefaults
        ? "place"
        : state.mode;
  const rawTab = params.get("tab");
  const nextTab =
    rawTab && ["now", "saved", "discover"].includes(rawTab)
      ? rawTab
      : resetDefaults
        ? "now"
        : state.tab;

  if (nextMode !== state.mode) {
    setMode(nextMode, { clearDiscover: true, updateHash: false });
  }
  setActiveTab(nextTab, { updateHash: false });
  if (!resetDefaults) syncHash({ push: false });
}

function setMode(nextMode, { clearDiscover = true, updateHash = true } = {}) {
  const valid = nextMode === "event" ? "event" : "place";
  if (state.mode === valid && clearDiscover) return;
  state.mode = valid;
  saveMode(valid);
  applyModeUi({ clearDiscover });
  if (updateHash) syncHash({ push: true });
  if (state.tab === "discover") {
    loadDiscoverHistory();
  }
  if (valid === "place" && state.tab === "now" && state.nearMe.lat === null) {
    tryAutoLocateNearbyPlaces();
  }
}

function setActiveTab(nextTab, { updateHash = true } = {}) {
  const valid = ["now", "saved", "discover"].includes(nextTab) ? nextTab : "now";
  state.tab = valid;

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".desktop-tabs .tab-btn")).forEach((btn) => {
    const active = btn.dataset.tab === valid;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".mobile-nav-btn")).forEach((btn) => {
    const active = btn.dataset.tab === valid;
    btn.classList.toggle("active", active);
    if (active) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  });

  swapPanel($("workspace-main"), () => {
    ["now", "saved", "discover"].forEach((t) => {
      $(`panel-${t}`).hidden = t !== valid;
    });
  });

  if (updateHash) syncHash({ push: true });

  if (valid === "saved" && state.mode === "place") {
    if (state.placesView === "map") {
      renderPlacesMap();
    } else if (state.placesView === "neighborhoods") {
      renderNeighborhoodsView();
      if (state.placeFilters.status !== "all" && !state.gazetteerPlaces) {
        void loadGazetteerPlaces();
      }
    }
  }
  if (valid === "discover") {
    loadDiscoverHistory();
    renderDiscoverHome();
  }
  if (valid === "now" && state.mode === "place" && state.nearMe.lat === null) {
    tryAutoLocateNearbyPlaces();
  }
}

// ── Cross-Module Hook Wiring ─────────────────────────────────────────────────

Object.assign(appHooks, {
  showAuthGate,
  applyModeUi,
  applyHashState,
  syncHash,
  setMode,
  setActiveTab,
  updateSavedCountBadge,
  updateWrapupBadges,
  refreshAllData,
  loadNowData,
  loadPlaces,
  ensureAllPlacesLoaded,
  loadGazetteerPlaces,
  loadEvents,
  renderNowTab,
  renderPlacesList,
  renderPlacesMap,
  renderNeighborhoodsView,
  renderSourceHitRateIndex,
  filterByRecommendedSource,
  setPlacesView,
  requestNowNearbyPlaces,
  destroyLeafletMap,
  invalidateLeafletMap,
  renderEventsTimeline,
  renderFacetSelects,
  initDiscoverLocation,
  renderDiscoverAreaChips,
  renderDiscoverHome,
  renderDiscoverResult,
  selectDiscoverLocation,
  runDiscover,
  openAddDialog,
  openEditDialog,
  openPlaceDetailDialog,
  openEventDetailDialog,
  tryAutoLocateNearbyPlaces,
  isAdvisorOpen,
  ensureAdvisorLoaded,
  drainPendingShares,
});

// ── Global Shell Events & Boot ───────────────────────────────────────────────

function wireGlobalEvents() {
  const suiteMenu = $("suite-menu");
  suiteMenu.addEventListener("tb-logout", () => signOut());
  suiteMenu.addEventListener("tb-shortcuts", () => _shortcutsCtrl?.open());

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#mode-switch .mode-btn")).forEach((btn) => {
    btn.addEventListener("click", () => setMode(btn.dataset.mode));
  });

  $("topbar-add-btn").addEventListener("click", () => {
    openAddDialog({ kindHint: "auto" });
  });

  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll(".desktop-tabs .tab-btn, .mobile-nav-btn")
  ).forEach((btn) => {
    btn.addEventListener("click", () => setActiveTab(btn.dataset.tab));
  });

  // Pasting an image/PDF anywhere on the page opens the Add dialog with it attached
  document.addEventListener("paste", (e) => {
    if ($("app-shell").hidden || document.querySelector("dialog[open]")) return;
    const target = /** @type {HTMLElement | null} */ (e.target);
    const tag = target?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || target?.isContentEditable) return;
    const items = e.clipboardData?.items;
    if (!items) return;
    for (const item of items) {
      if (item.kind === "file") {
        const file = item.getAsFile();
        if (file && isAcceptedAttachment(file)) {
          e.preventDefault();
          openAddDialog({ source: "autofill", prefillFile: file, kindHint: "auto" });
          return;
        }
      }
    }
  });

  document.addEventListener("keydown", (e) => {
    const target = /** @type {HTMLElement | null} */ (e.target);
    const tag = target?.tagName;
    const editable = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target?.isContentEditable;
    if (editable || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "n" && !$("app-shell").hidden) {
      e.preventDefault();
      openAddDialog({ kindHint: "auto" });
    }
  });

  let lastNavUrl = "";
  let navDedupeTimer = 0;
  const onHistoryNav = () => {
    const cur = `${window.location.pathname}${window.location.search}${window.location.hash}`;
    if (cur === lastNavUrl) return;
    lastNavUrl = cur;
    clearTimeout(navDedupeTimer);
    navDedupeTimer = window.setTimeout(() => {
      lastNavUrl = "";
    }, 0);
    applyHashState({ resetDefaults: true });
  };
  window.addEventListener("popstate", onHistoryNav);
  window.addEventListener("hashchange", onHistoryNav);
}

async function init() {
  captureShareQueryParams();
  initAdvisor();

  _shortcutsCtrl = initShortcutsDialog({
    appShell: $("app-shell"),
    shortcuts: [
      { keys: ["Ctrl/Cmd + .", "A"], label: "Toggle AI Scout drawer" },
      { keys: ["N"], label: "Add Place or Event" },
      { keys: [","], label: "Open Settings" },
      { keys: ["?"], label: "Show keyboard shortcuts" },
    ],
  });

  initSettingsModal({
    appShell: $("app-shell"),
    onSuiteSaved: (suitePrefs) => {
      state.suitePrefs = suitePrefs;
      initToolboxTimezone(suitePrefs);
      state.preferences = {
        ...state.preferences,
        home_city: String(suitePrefs?.home_city || ""),
        home_area: String(suitePrefs?.home_area || ""),
      };
      renderAdvisorStarterPrompts();
      void refreshAllData();
    },
    onAppSaved: (resp) => {
      const nextRadius = Number(resp?.values?.default_radius_miles);
      if (Number.isFinite(nextRadius) && nextRadius >= 0.5 && nextRadius <= 50) {
        state.nearMe.radiusMiles = nextRadius;
        state.preferences = { ...state.preferences, default_radius_miles: nextRadius };
      }
      if (typeof resp?.ai_notes === "string") {
        state.preferences = { ...state.preferences, taste_notes: resp.ai_notes };
      }
      void refreshAllData();
    },
  });

  wireGlobalEvents();
  wireAuthEvents();
  wireNowViewEvents();
  wirePlacesViewEvents();
  wireNeighborhoodsViewEvents();
  wireFacetEvents();
  wireDiscoverViewEvents();
  initSourceHitRateTable();
  initAddDialog();
  initEditDialog();
  initPlaceDetailDialog();
  initEventDetailDialog();
  wireAdvisorEvents();
  wireShareTargetEvents();

  applyModeUi({ clearDiscover: false });

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => undefined);
    navigator.serviceWorker.addEventListener("message", (event) => {
      const msg = event?.data || {};
      if (msg.type === "OPEN_URL" && typeof msg.url === "string") {
        try {
          const parsed = new URL(msg.url, window.location.origin);
          if (parsed.origin === window.location.origin && parsed.hash) {
            window.location.hash = parsed.hash;
            applyHashState({ resetDefaults: true });
          }
        } catch {
          // ignore malformed SW url
        }
      }
    });
  }

  try {
    state.publicConfig = await fetch("/api/public-config", { credentials: "same-origin" }).then((r) => r.json());
  } catch {
    state.publicConfig = {};
  }

  try {
    const boot = await fetchBootstrap();
    if (boot?.authenticated) {
      await onSignedIn(boot);
    } else {
      showAuthGate();
    }
  } catch {
    showAuthGate();
  }
}

init();
