import { initSettingsModal, initToolboxTimezone } from "toolbox-ui";
import { apiJson } from "./js/api.js";
import {
  bootstrapApp,
  configureAuthHandlers,
  initShortcuts,
  logout,
} from "./js/auth.js";
import { boardCallbacks, renderBoardPane } from "./js/board_actions.js";
import {
  clearStreamingControllers,
  configureChatHandlers,
  handleFileUpload,
  initComposer,
  wireFileDropzone,
} from "./js/chat.js";
import { initDecisionDialog } from "./js/dialogs_decision.js";
import { initScheduleDialogs } from "./js/dialogs_schedule.js";
import {
  configureTripBoardDialogs,
  initTripAndBoardDialogs,
  openArtifactDialog,
  openTripDialog,
} from "./js/dialogs_trip_boards.js";
import {
  appShell,
  backToTripsBtn,
  composerForm,
  contextTripSettingsBtn,
  deleteTripBtn,
  editTripBtn,
  emptyNewTripBtn,
  fileInput,
  hubFilterBar,
  hubSearchInput,
  mobileBottomNav,
  newTripBtn,
  promptInput,
  showToast,
  stopBtn,
  suiteMenu,
  tripTabsBar,
  turnListEl,
} from "./js/dom.js";
import {
  closeChatDrawerIfMobile,
  initTravelShellLayout,
  openChatDrawer,
} from "./js/layout.js";
import {
  TAB_ORDER,
  initSentry,
  isTypingInField,
  state,
} from "./js/state.js";
import {
  applyHashState,
  applyScheduleBundle,
  closeEventSource,
  configureWorkspaceHandlers,
  deleteTripById,
  loadTrips,
  renderPendingUpdates,
  renderSidebarArtifacts,
  renderTripHeaderAndDetails,
  renderTripTabs,
  renderTripsHub,
  renderUploads,
  selectTrip,
  setActiveTripTab,
  showTripsHub,
} from "./js/workspace.js";

// ── Boot & Cross-Module Wiring ──────────────────────────────────────────

initSentry();
initTravelShellLayout();
const shortcutsCtrl = initShortcuts();
initSettingsModal({
  appShell,
  onSuiteSaved: (prefs) => {
    state.suitePrefs = prefs;
    initToolboxTimezone(prefs);
  },
  onDeepLink: (detail) => {
    if (detail.action === "open-trip-settings") {
      if (state.tripDetail?.trip) {
        openTripDialog(state.tripDetail.trip);
      } else {
        showToast("Select a trip first.", { tone: "warm" });
      }
    } else if (detail.action === "open-pocket-plan") {
      const tripId = state.activeTripId || state.tripDetail?.trip?.id || "";
      if (tripId) {
        window.location.assign(`/plan/${encodeURIComponent(tripId)}`);
      } else if (typeof detail.url === "string" && detail.url.startsWith("/plan")) {
        window.location.assign(detail.url);
      } else {
        window.location.assign("/plan");
      }
    }
  },
});
initComposer();
initTripAndBoardDialogs();
initDecisionDialog();
initScheduleDialogs();

configureAuthHandlers({
  closeEventSource,
  clearStreamingControllers,
  loadTrips,
});

configureChatHandlers({
  renderTripsHub,
  renderTripHeaderAndDetails,
  renderTripTabs,
  renderSidebarArtifacts,
  renderUploads,
  renderPendingUpdates,
  renderBoardPane,
  applyScheduleBundle,
  setActiveTripTab,
  ensureTripSelected: async () => {
    if (state.activeTripId) return true;
    const firstId = state.trips[0]?.id || "";
    if (!firstId) return false;
    await selectTrip(firstId, { pushHash: false });
    return Boolean(state.activeTripId);
  },
});

configureWorkspaceHandlers({
  renderBoardPane,
  openTripDialog,
});

configureTripBoardDialogs({
  renderBoardPane,
  createStarterChecklist: (presetKey) => boardCallbacks.createStarterChecklist(presetKey),
});

// ── Top-Level Shell Event Listeners ─────────────────────────────────────

suiteMenu?.addEventListener("tb-logout", logout);
suiteMenu?.addEventListener("tb-shortcuts", () => shortcutsCtrl.open());

newTripBtn?.addEventListener("click", () => openTripDialog(null));
emptyNewTripBtn?.addEventListener("click", () => openTripDialog(null));
backToTripsBtn?.addEventListener("click", () => {
  showTripsHub({ pushHash: true });
});
contextTripSettingsBtn?.addEventListener("click", () => openTripDialog(state.tripDetail?.trip));
editTripBtn?.addEventListener("click", () => openTripDialog(state.tripDetail?.trip));
deleteTripBtn?.addEventListener("click", () => {
  if (state.tripDetail?.trip) deleteTripById(state.tripDetail.trip);
});

// Trips Hub Filters & Search
hubFilterBar?.addEventListener("click", (ev) => {
  const btn = ev.target instanceof Element
    ? /** @type {HTMLElement | null} */ (ev.target.closest("[data-hub-filter]"))
    : null;
  if (!btn?.dataset.hubFilter) return;
  state.hubFilter = btn.dataset.hubFilter;
  renderTripsHub();
});

hubSearchInput?.addEventListener("input", () => {
  state.hubSearch = hubSearchInput.value || "";
  renderTripsHub();
});

document.getElementById("sidebar-new-artifact-btn")?.addEventListener("click", () => {
  openArtifactDialog({ stage: state.activeStage });
});
document.getElementById("composer-generate-btn")?.addEventListener("click", () => {
  openArtifactDialog({ stage: state.activeStage });
});
document.getElementById("sidebar-upload-btn")?.addEventListener("click", () => fileInput?.click());
document.getElementById("attach-btn")?.addEventListener("click", () => fileInput?.click());
fileInput?.addEventListener("change", () => {
  handleFileUpload(fileInput.files);
  fileInput.value = "";
});

// Primary 5 Tabs (Desktop Hairline Tabs + Mobile Bottom Nav)
const handleTabTriggerClick = (ev) => {
  const btn = ev.target instanceof Element
    ? /** @type {HTMLElement | null} */ (ev.target.closest("[data-trip-tab]"))
    : null;
  const nextTab = btn?.dataset.tripTab;
  if (!nextTab || !state.tripDetail) return;
  closeChatDrawerIfMobile();
  setActiveTripTab(nextTab, { pushHash: true, resetScroll: true });
};

tripTabsBar?.addEventListener("click", handleTabTriggerClick);
mobileBottomNav?.addEventListener("click", handleTabTriggerClick);

// Accessible arrow-key navigation across desktop tablist
tripTabsBar?.addEventListener("keydown", (ev) => {
  const tabs = Array.from(
    /** @type {NodeListOf<HTMLElement>} */ (tripTabsBar.querySelectorAll('[role="tab"]')),
  );
  if (!tabs.length) return;
  const curIdx = tabs.indexOf(/** @type {HTMLElement} */ (document.activeElement));
  if (curIdx < 0) return;
  let nextIdx = -1;
  if (ev.key === "ArrowRight") nextIdx = (curIdx + 1) % tabs.length;
  else if (ev.key === "ArrowLeft") nextIdx = (curIdx - 1 + tabs.length) % tabs.length;
  else if (ev.key === "Home") nextIdx = 0;
  else if (ev.key === "End") nextIdx = tabs.length - 1;
  if (nextIdx < 0) return;
  ev.preventDefault();
  const nextBtn = tabs[nextIdx];
  nextBtn.focus();
  if (nextBtn.dataset.tripTab && state.tripDetail) {
    setActiveTripTab(nextBtn.dataset.tripTab, { pushHash: true, resetScroll: true });
  }
});

// Clickable [Open Board](artifact://slug) buttons inside chat Markdown
turnListEl?.addEventListener("click", (ev) => {
  const btn =
    ev.target instanceof Element
      ? /** @type {HTMLElement | null} */ (ev.target.closest(".inline-artifact-link"))
      : null;
  if (!btn || !state.tripDetail) return;
  const slug = btn.dataset.artifactSlug;
  const art = (state.tripDetail.artifacts || []).find((a) => a.slug === slug);
  if (art) {
    state.activeArtifactId = art.id;
    if (art.stage === "schedule") state.scheduleSubTab = `art:${art.id}`;
    closeChatDrawerIfMobile();
    setActiveTripTab(art.stage, { pushHash: true, resetScroll: true, preserveArtifactId: true });
  }
});

// Starter cards inside Shared Trip Chat
for (const card of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".starter-card"))) {
  card.addEventListener("click", () => {
    const kind = card.dataset.starter;
    if (kind === "destinations") openArtifactDialog({ stage: "destinations", templateType: "destination_comparison" });
    else if (kind === "route") openArtifactDialog({ stage: "destinations", templateType: "route_options" });
    else if (kind === "stays") openArtifactDialog({ stage: "accommodations", templateType: "stay_comparison" });
  });
}

wireFileDropzone(composerForm, { attachToComposer: true });
wireFileDropzone(document.getElementById("sidebar-uploads-section"), { attachToComposer: false });

stopBtn?.addEventListener("click", async () => {
  if (!state.activeTripId) return;
  try {
    await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/cancel`, { method: "POST" });
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  }
});

window.addEventListener("keydown", (event) => {
  if (appShell.hidden) return;
  const openModal = document.querySelector("dialog:modal, dialog[open]");
  if (openModal) return;
  if (event.ctrlKey || event.metaKey || event.altKey) return;
  if (isTypingInField(event.target)) return;

  if (event.key === "/") {
    if (!state.activeTripId) return;
    event.preventDefault();
    openChatDrawer();
    promptInput?.focus();
    return;
  }

  if (["1", "2", "3", "4", "5"].includes(event.key) && state.tripDetail) {
    const nextTab = TAB_ORDER[Number(event.key) - 1];
    if (!nextTab) return;
    event.preventDefault();
    setActiveTripTab(nextTab, { pushHash: true, resetScroll: true });
  }
});

initToolboxTimezone();
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") initToolboxTimezone(state.suitePrefs);
});
let _lastNavUrl = "";
let _navDedupeTimer = 0;
const onHistoryNav = () => {
  const cur = `${window.location.pathname}${window.location.search}${window.location.hash}`;
  if (cur === _lastNavUrl) return;
  _lastNavUrl = cur;
  clearTimeout(_navDedupeTimer);
  _navDedupeTimer = window.setTimeout(() => {
    _lastNavUrl = "";
  }, 0);
  applyHashState();
};
window.addEventListener("popstate", onHistoryNav);
window.addEventListener("hashchange", onHistoryNav);
bootstrapApp();
