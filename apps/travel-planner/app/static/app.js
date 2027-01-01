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
  boardExpandBtn,
  composerForm,
  confirmAction,
  deleteTripBtn,
  editTripBtn,
  emptyNewTripBtn,
  fileInput,
  newTripBtn,
  promptInput,
  resetBoardScroll,
  showToast,
  stopBtn,
  suiteMenu,
  turnListEl,
  workspaceEl,
} from "./js/dom.js";
import {
  closeDrawer,
  initStudioSplit,
  setBoardExpanded,
  setMobilePanel,
} from "./js/layout.js";
import {
  STAGE_ORDER,
  initSentry,
  isTypingInField,
  state,
  syncUrlHash,
} from "./js/state.js";
import {
  applyHashState,
  applyScheduleBundle,
  closeEventSource,
  configureWorkspaceHandlers,
  loadTrips,
  renderPendingUpdates,
  renderSidebarArtifacts,
  renderStageBar,
  renderTripHeaderAndSidebar,
  renderTripList,
  renderUploads,
} from "./js/workspace.js";

// ── Boot & Cross-Module Wiring ──────────────────────────────────────────

initSentry();
initStudioSplit("travel", 42);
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
        showToast("Select a trip first.");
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
  renderTripList,
  renderTripHeaderAndSidebar,
  renderStageBar,
  renderSidebarArtifacts,
  renderUploads,
  renderPendingUpdates,
  renderBoardPane,
  applyScheduleBundle,
});

configureWorkspaceHandlers({
  renderBoardPane,
});

configureTripBoardDialogs({
  renderBoardPane,
  createStarterChecklist: (presetKey) => boardCallbacks.createStarterChecklist(presetKey),
});

// ── Top-Level Shell Event Listeners ─────────────────────────────────────

suiteMenu?.addEventListener("tb-logout", logout);
suiteMenu?.addEventListener("tb-shortcuts", () => shortcutsCtrl.open());

newTripBtn.addEventListener("click", () => { closeDrawer(); openTripDialog(null); });
emptyNewTripBtn.addEventListener("click", () => openTripDialog(null));
editTripBtn.addEventListener("click", () => { closeDrawer(); openTripDialog(state.tripDetail?.trip); });
deleteTripBtn.addEventListener("click", async () => {
  if (!state.activeTripId) return;
  const tripTitle = state.tripDetail?.trip?.title || "this trip";
  const ok = await confirmAction({
    title: `Delete "${tripTitle}"?`,
    body: "This permanently removes the trip, all stage boards, shared chat history, schedule items, and uploaded files.",
    confirmLabel: "Delete trip",
    danger: true,
  });
  if (!ok) return;
  try {
    await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}`, { method: "DELETE" });
    state.activeTripId = "";
    await loadTrips();
    showToast(`Deleted "${tripTitle}".`);
  } catch (err) {
    showToast(err.message);
  }
});

document.getElementById("sidebar-new-artifact-btn").addEventListener("click", () => {
  closeDrawer();
  openArtifactDialog({ stage: state.activeStage });
});
document.getElementById("composer-generate-btn").addEventListener("click", () => {
  openArtifactDialog({ stage: state.activeStage });
});
document.getElementById("sidebar-upload-btn").addEventListener("click", () => fileInput.click());
document.getElementById("attach-btn").addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", () => {
  handleFileUpload(fileInput.files);
  fileInput.value = "";
});

// Stage Bar navigation
for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".stage-pill"))) {
  btn.addEventListener("click", () => {
    const st = btn.dataset.stage;
    if (!st || !state.tripDetail) return;
    state.activeStage = st;
    state.viewMode = "list";
    state.boardSort = "default";
    state.boardSortDir = "descending";
    state.boardHideNo = false;
    state.boardExpandedOptId = "";
    const stageArt = (state.tripDetail.artifacts || []).find((a) => a.stage === st);
    state.activeArtifactId = stageArt ? stageArt.id : "";
    renderStageBar();
    renderSidebarArtifacts();
    renderBoardPane();
    resetBoardScroll();
    syncUrlHash({ replace: false });
  });
}

// Clickable [Open Board](artifact://slug) buttons inside chat Markdown
turnListEl.addEventListener("click", (ev) => {
  const btn =
    ev.target instanceof Element
      ? /** @type {HTMLElement | null} */ (ev.target.closest(".inline-artifact-link"))
      : null;
  if (!btn || !state.tripDetail) return;
  const slug = btn.dataset.artifactSlug;
  const art = (state.tripDetail.artifacts || []).find((a) => a.slug === slug);
  if (art) {
    state.activeStage = art.stage;
    state.activeArtifactId = art.id;
    if (art.stage === "schedule") state.scheduleSubTab = `art:${art.id}`;
    setMobilePanel("board");
    renderStageBar();
    renderSidebarArtifacts();
    renderBoardPane();
    resetBoardScroll();
    syncUrlHash({ replace: false });
  }
});

// Starter cards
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

stopBtn.addEventListener("click", async () => {
  if (!state.activeTripId) return;
  try {
    await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/cancel`, { method: "POST" });
  } catch (err) {
    showToast(err.message);
  }
});

document.getElementById("drawer-close").addEventListener("click", closeDrawer);
for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".mobile-tabs .tab-btn"))) {
  btn.addEventListener("click", () => setMobilePanel(btn.dataset.mobilePanel));
}

boardExpandBtn.addEventListener("click", () => {
  setBoardExpanded(!appShell.classList.contains("board-expanded"));
});

window.addEventListener("keydown", (event) => {
  if (appShell.hidden) return;
  const openModal = document.querySelector("dialog:modal, dialog[open]");
  if (openModal) return;
  if (event.key === "Escape") {
    if (workspaceEl.classList.contains("drawer-open")) return;
    if (appShell.classList.contains("board-expanded")) {
      setBoardExpanded(false);
    }
    return;
  }
  if (event.ctrlKey || event.metaKey || event.altKey) return;
  if (isTypingInField(event.target)) return;

  if (event.key === "/") {
    if (!state.activeTripId || composerForm.hidden) return;
    event.preventDefault();
    if (appShell.classList.contains("board-expanded")) {
      setBoardExpanded(false);
    }
    setMobilePanel("chat");
    promptInput.focus();
    return;
  }

  if (["1", "2", "3", "4"].includes(event.key) && state.tripDetail) {
    const nextStage = STAGE_ORDER[Number(event.key) - 1];
    if (!nextStage) return;
    event.preventDefault();
    state.activeStage = nextStage;
    state.viewMode = "list";
    state.boardSort = "default";
    state.boardSortDir = "descending";
    state.boardHideNo = false;
    state.boardExpandedOptId = "";
    const stageArt = (state.tripDetail.artifacts || []).find((a) => a.stage === nextStage);
    state.activeArtifactId = stageArt ? stageArt.id : "";
    renderStageBar();
    renderSidebarArtifacts();
    renderBoardPane();
    resetBoardScroll();
    syncUrlHash({ replace: false });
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
