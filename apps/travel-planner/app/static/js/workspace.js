import { createCardActions, tbIcon } from "toolbox-ui";
import {
  formatDateRange,
  formatMoney,
  formatPlainDate,
  getTripTimingStatus,
} from "../dates.js";
import { invalidateMapSize } from "../map_view.js";
import { makeUiIcon } from "../travel_utils.js";
import { apiFetch, apiJson } from "./api.js";
import {
  clearStreamingControllers,
  handleTurnDelta,
  handleTurnDone,
  handleTurnStarted,
  handleTurnStep,
  renderPendingAttachments,
  renderTurns,
  updateRunningState,
} from "./chat.js";
import {
  activeTripTitleEl,
  boardContent,
  boardCostChip,
  confirmAction,
  detailsTripDesc,
  flushPendingToastCommit,
  hubFilterBar,
  liveSyncPill,
  mobileBottomNav,
  offlinePlanLink,
  pendingUpdatesHost,
  resetBoardScroll,
  setChatBadgeCount,
  showToast,
  sidebarArtifactList,
  sidebarParticipants,
  sidebarTripMeta,
  sidebarTripName,
  topbarEl,
  tripContextMetaEl,
  tripDetailsPanel,
  tripTabsBar,
  tripWorkspaceView,
  tripsHubEmpty,
  tripsHubGrid,
  tripsHubView,
  uploadListEl,
} from "./dom.js";
import { closeChatDrawerIfMobile, setHubLayoutMode } from "./layout.js";
import {
  STAGE_BADGE_LABELS,
  VALID_STAGES,
  VALID_TABS,
  fileTypeBadgeText,
  readHashState,
  state,
  syncUrlHash,
} from "./state.js";

const HUB_STAGE_META = [
  { key: "destinations", label: "Destinations" },
  { key: "flights", label: "Flights" },
  { key: "accommodations", label: "Stays" },
  { key: "schedule", label: "Schedule" },
];

const workspaceHandlers = {
  renderBoardPane: () => {},
  openTripDialog: (_trip = null) => {},
};

export function configureWorkspaceHandlers(handlers = {}) {
  Object.assign(workspaceHandlers, handlers);
}

// ── Trips Hub (Master), Selection, URL Hash & Live EventSource ──────────

export async function loadTrips(selectId = "") {
  const data = await apiJson("/api/trips");
  state.trips = data.trips || [];

  const hash = readHashState();
  const hashTrip = hash.trip && state.trips.some((t) => t.id === hash.trip) ? hash.trip : "";
  const targetId = selectId || (state.activeTripId && state.trips.some((t) => t.id === state.activeTripId) ? state.activeTripId : "") || hashTrip;

  if (targetId && state.trips.some((t) => t.id === targetId)) {
    const useHash = !selectId && !state.activeTripId && Boolean(hashTrip);
    renderTripsHub();
    await selectTrip(targetId, { fromHash: useHash ? hash : null, pushHash: false });
  } else {
    await showTripsHub({ replaceHash: true });
  }
}

export async function showTripsHub({ pushHash = false, replaceHash = false } = {}) {
  await flushPendingToastCommit();
  closeEventSource();
  clearStreamingControllers();
  state.completedTurnIds.clear();
  state.pendingAttachments = [];
  state.activeTripId = "";
  state.tripDetail = null;
  setChatBadgeCount(0);
  setHubLayoutMode(true);

  topbarEl?.classList.remove("has-active-trip");
  if (offlinePlanLink) {
    offlinePlanLink.hidden = true;
    offlinePlanLink.href = "/plan";
  }
  if (tripsHubView) tripsHubView.hidden = false;
  if (tripWorkspaceView) tripWorkspaceView.hidden = true;
  if (pendingUpdatesHost) {
    pendingUpdatesHost.hidden = true;
    pendingUpdatesHost.replaceChildren();
  }
  if (boardContent) boardContent.replaceChildren();

  renderTripsHub();
  resetBoardScroll();
  if (pushHash) {
    syncUrlHash({ replace: false });
  } else if (replaceHash) {
    syncUrlHash({ replace: true });
  }
}

export async function deleteTripById(tripObj) {
  const tid = tripObj?.id || "";
  if (!tid) return;
  const tripTitle = tripObj?.title || "this trip";
  const ok = await confirmAction({
    title: `Delete "${tripTitle}"?`,
    body: "This permanently removes the trip, all stage boards, shared chat history, schedule items, and uploaded files.",
    confirmLabel: "Delete trip",
    danger: true,
  });
  if (!ok) return;
  try {
    await apiJson(`/api/trips/${encodeURIComponent(tid)}`, { method: "DELETE" });
    if (state.activeTripId === tid) {
      state.activeTripId = "";
      state.tripDetail = null;
    }
    await loadTrips("");
  } catch (err) {
    showToast(err.message, { tone: "danger" });
  }
}

export function renderTripsHub() {
  if (!tripsHubGrid || !tripsHubEmpty) return;

  if (hubFilterBar) {
    for (const chip of /** @type {NodeListOf<HTMLElement>} */ (hubFilterBar.querySelectorAll("[data-hub-filter]"))) {
      const active = chip.dataset.hubFilter === state.hubFilter;
      chip.setAttribute("aria-pressed", String(active));
    }
  }

  if (!state.trips.length) {
    tripsHubEmpty.hidden = false;
    tripsHubGrid.hidden = true;
    tripsHubGrid.replaceChildren();
    return;
  }

  tripsHubEmpty.hidden = true;
  tripsHubGrid.hidden = false;
  tripsHubGrid.replaceChildren();

  const isAdmin = state.me?.user?.role === "admin";
  const q = state.hubSearch.trim().toLowerCase();

  const filtered = state.trips.filter((t) => {
    const previewLegs = t.legs_preview || [];
    const timing = getTripTimingStatus({ legs: previewLegs });
    if (state.hubFilter === "upcoming" && timing?.mode === "past") return false;
    if (state.hubFilter === "past" && timing?.mode !== "past") return false;
    if (q) {
      const legText = previewLegs.map((l) => `${l.name || ""} ${l.country || ""}`).join(" ");
      const memberText = (t.members || []).map((m) => `${m.name || ""} ${m.email || ""}`).join(" ");
      const hay = `${t.title || ""} ${t.description || ""} ${t.home_origin || ""} ${t.budget_notes || ""} ${legText} ${memberText}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  if (!filtered.length) {
    const emptyCard = document.createElement("div");
    emptyCard.className = "card hub-empty-filter";
    const p = document.createElement("p");
    p.className = "muted";
    p.textContent = q
      ? "No trips match that search."
      : state.hubFilter === "past"
        ? "No completed trips yet."
        : "No trips in this view.";
    const resetBtn = document.createElement("button");
    resetBtn.type = "button";
    resetBtn.className = "btn btn-secondary btn-sm";
    resetBtn.textContent = "Show All Trips";
    resetBtn.addEventListener("click", () => {
      state.hubFilter = "all";
      state.hubSearch = "";
      const searchEl = /** @type {HTMLInputElement | null} */ (document.getElementById("hub-search-input"));
      if (searchEl) searchEl.value = "";
      renderTripsHub();
    });
    emptyCard.append(p, resetBtn);
    tripsHubGrid.append(emptyCard);
    return;
  }

  for (const t of filtered) {
    const card = document.createElement("article");
    card.className = "trip-hub-card";

    const main = document.createElement("div");
    main.className = "trip-hub-main";

    const previewLegs = t.legs_preview || [];
    const firstStart = previewLegs.find((l) => l.start_date)?.start_date || "";
    const lastEnd = [...previewLegs].reverse().find((l) => l.end_date)?.end_date || "";
    const dateRange = formatDateRange(firstStart, lastEnd);
    const timing = getTripTimingStatus({ legs: previewLegs });

    // Top row: countdown / timing pill + date range
    const topMeta = document.createElement("div");
    topMeta.className = "trip-hub-top-meta";
    if (timing) {
      const pill = document.createElement("span");
      pill.className = `trip-countdown-pill num ${timing.mode}`;
      pill.textContent = timing.label;
      topMeta.append(pill);
    } else {
      const pill = document.createElement("span");
      pill.className = "badge";
      pill.textContent = "Planning";
      topMeta.append(pill);
    }
    if (dateRange) {
      const dEl = document.createElement("span");
      dEl.className = "muted-small num";
      dEl.textContent = dateRange;
      topMeta.append(dEl);
    }
    main.append(topMeta);

    // Title with full-card stretched clickable link
    const titleH3 = document.createElement("h3");
    titleH3.className = "trip-hub-title";
    const titleBtn = document.createElement("button");
    titleBtn.type = "button";
    titleBtn.className = "card-link trip-hub-link";
    titleBtn.textContent = t.title;
    titleBtn.addEventListener("click", () => {
      selectTrip(t.id, { pushHash: true });
    });
    titleH3.append(titleBtn);
    main.append(titleH3);

    // Route & Origin line
    const legsTxt = previewLegs.map((l) => l.name).filter(Boolean).join(" → ");
    const routeBits = [];
    if (t.home_origin) routeBits.push(`From ${t.home_origin}`);
    if (legsTxt) routeBits.push(legsTxt);
    if (routeBits.length) {
      const routeEl = document.createElement("div");
      routeEl.className = "trip-hub-route muted-small";
      routeEl.textContent = routeBits.join(" · ");
      main.append(routeEl);
    }

    // Stage completion summary
    const stagesRow = document.createElement("div");
    stagesRow.className = "trip-hub-stages";
    stagesRow.setAttribute("aria-label", "Stage progress");
    const decCounts = t.decision_counts || {};
    for (const meta of HUB_STAGE_META) {
      const isDone = meta.key === "schedule"
        ? Number(t.schedule_count || 0) > 0
        : Number(decCounts[meta.key] || 0) > 0;
      const item = document.createElement("span");
      item.className = `trip-hub-stage${isDone ? " is-done" : ""}`;
      const lbl = document.createElement("span");
      lbl.textContent = meta.label;
      item.append(lbl);
      if (isDone) item.append(tbIcon("check", "sm"));
      stagesRow.append(item);
    }
    main.append(stagesRow);

    // Travelers chips
    const members = t.members || [];
    if (members.length) {
      const travelersRow = document.createElement("div");
      travelersRow.className = "participant-chips trip-hub-travelers";
      const visible = members.slice(0, 4);
      for (const m of visible) {
        const chip = document.createElement("span");
        chip.className = "mini-chip";
        chip.textContent = m.name || m.email;
        chip.title = m.email;
        travelersRow.append(chip);
      }
      if (members.length > visible.length) {
        const extra = document.createElement("span");
        extra.className = "mini-chip num";
        extra.textContent = `+${members.length - visible.length}`;
        travelersRow.append(extra);
      }
      main.append(travelersRow);
    }

    // Budget note
    if (t.budget_notes) {
      const budgetEl = document.createElement("p");
      budgetEl.className = "trip-hub-budget muted-small";
      budgetEl.textContent = t.budget_notes;
      main.append(budgetEl);
    }

    // Flush Card Footer Actions
    const planHref = `/plan/${encodeURIComponent(t.id)}`;
    /** @type {import("toolbox-ui").CardPrimaryAction[]} */
    const primary = [
      {
        label: "Open",
        icon: "arrow-right",
        onClick: () => selectTrip(t.id, { pushHash: true }),
      },
    ];
    /** @type {import("toolbox-ui").ActionMenuItem[]} */
    const overflow = [];

    if (isAdmin) {
      overflow.push(
        {
          label: "Trip Settings",
          icon: "edit",
          onSelect: () => workspaceHandlers.openTripDialog(t),
        },
        {
          label: "Pocket Plan",
          icon: "external",
          onSelect: () => window.location.assign(planHref),
        },
        { divider: true },
        {
          label: "Delete Trip",
          icon: "trash",
          tone: "danger",
          onSelect: () => deleteTripById(t),
        },
      );
    } else {
      primary.push({
        label: "Pocket Plan",
        icon: "external",
        onClick: () => window.location.assign(planHref),
      });
    }

    const actionsBar = createCardActions({
      ariaLabel: `Actions for ${t.title}`,
      moreLabel: `More actions for ${t.title}`,
      primary,
      overflow,
    });

    card.append(main, actionsBar);
    tripsHubGrid.append(card);
  }
}

export async function selectTrip(tripId, { fromHash = null, pushHash = false } = {}) {
  await flushPendingToastCommit();
  state.activeTripId = tripId;
  state.pendingAttachments = [];
  clearStreamingControllers();
  state.completedTurnIds.clear();
  try {
    state.tripDetail = await apiJson(`/api/trips/${encodeURIComponent(tripId)}`);
  } catch (err) {
    state.activeTripId = "";
    state.tripDetail = null;
    showToast(err.message, { tone: "danger" });
    return;
  }

  const tripStage = VALID_STAGES.has(state.tripDetail.trip?.current_stage)
    ? state.tripDetail.trip.current_stage
    : "destinations";
  const hashStageRaw = fromHash?.stage || "";
  if (hashStageRaw === "details") {
    state.activeStage = tripStage;
    state.activeTab = "details";
  } else {
    state.activeStage = VALID_STAGES.has(hashStageRaw) ? hashStageRaw : tripStage;
    state.activeTab = state.activeStage;
  }

  state.activeArtifactId = "";
  state.viewMode = "list";
  state.boardSort = "default";
  state.boardSortDir = "descending";
  state.boardHideNo = false;
  state.boardExpandedOptId = "";
  state.scheduleSubTab = "timeline";
  state.scheduleTimelineLayout = "timeline";
  state.spreadSelectedItemId = "";
  state.spreadActiveSnapDay = "";
  state.scheduleFilter = "all";
  state.scheduleMobileFiltersOpen = false;
  state.scheduleMapDay = "all";
  state.checklistHideChecked = false;

  if (fromHash?.board) {
    const matchedArt = (state.tripDetail.artifacts || []).find(
      (a) => a.slug === fromHash.board || a.id === fromHash.board,
    );
    if (matchedArt) {
      state.activeArtifactId = matchedArt.id;
      if (!VALID_STAGES.has(hashStageRaw) && hashStageRaw !== "details") {
        state.activeStage = matchedArt.stage;
        state.activeTab = matchedArt.stage;
      }
      if (matchedArt.stage === "schedule") state.scheduleSubTab = `art:${matchedArt.id}`;
    }
  }
  if (state.activeStage === "schedule" && fromHash?.sub) {
    if (["timeline", "ideas", "map"].includes(fromHash.sub) || fromHash.sub.startsWith("art:")) {
      state.scheduleSubTab = fromHash.sub;
      if (fromHash.sub.startsWith("art:")) state.activeArtifactId = fromHash.sub.slice(4);
    }
  }
  if (state.activeStage === "schedule" && fromHash?.layout === "spread") {
    state.scheduleTimelineLayout = "spread";
  }

  connectEventSource(tripId);
  setHubLayoutMode(false);
  renderActiveTrip();
  resetBoardScroll();
  syncUrlHash({ replace: !pushHash });
}

export function setActiveTripTab(tab, { pushHash = false, resetScroll = true, preserveArtifactId = false } = {}) {
  if (!state.tripDetail || !VALID_TABS.has(tab)) return;
  state.activeTab = tab;

  if (tab !== "details") {
    state.activeStage = tab;
    state.viewMode = "list";
    state.boardSort = "default";
    state.boardSortDir = "descending";
    state.boardHideNo = false;
    state.boardExpandedOptId = "";
    if (!preserveArtifactId) {
      if (tab === "schedule") {
        const curArt = (state.tripDetail.artifacts || []).find((a) => a.id === state.activeArtifactId);
        if (!curArt || curArt.stage !== "schedule") {
          state.activeArtifactId = "";
        }
      } else {
        const stageArt = (state.tripDetail.artifacts || []).find((a) => a.stage === tab);
        state.activeArtifactId = stageArt ? stageArt.id : "";
      }
    }
  }

  const isDetails = tab === "details";
  if (boardContent) boardContent.hidden = isDetails;
  if (tripDetailsPanel) tripDetailsPanel.hidden = !isDetails;
  if (pendingUpdatesHost) {
    const hasPending = Boolean((state.tripDetail.pending_plan_updates || []).length);
    pendingUpdatesHost.hidden = isDetails || !hasPending;
  }

  renderTripTabs();
  renderSidebarArtifacts();
  if (!isDetails) {
    workspaceHandlers.renderBoardPane();
  }
  invalidateMapSize();
  if (resetScroll) resetBoardScroll();
  syncUrlHash({ replace: !pushHash });
}

export async function applyHashState() {
  if (!state.me) return;
  const hash = readHashState();
  if (!hash.trip) {
    if (state.activeTripId) {
      await showTripsHub({ replaceHash: false });
    }
    return;
  }
  if (hash.trip !== state.activeTripId && state.trips.some((t) => t.id === hash.trip)) {
    await selectTrip(hash.trip, { fromHash: hash, pushHash: false });
    return;
  }
  if (!state.tripDetail) return;

  let changed = false;
  const rawStage = hash.stage || "";
  if (rawStage === "details") {
    if (state.activeTab !== "details") {
      state.activeTab = "details";
      changed = true;
    }
  } else {
    const fallbackStage = VALID_STAGES.has(state.tripDetail.trip?.current_stage)
      ? state.tripDetail.trip.current_stage
      : "destinations";
    const nextStage = VALID_STAGES.has(rawStage) ? rawStage : fallbackStage;
    if (nextStage !== state.activeStage || state.activeTab !== nextStage) {
      state.activeStage = nextStage;
      state.activeTab = nextStage;
      state.viewMode = "list";
      changed = true;
    }
    if (state.activeStage === "schedule") {
      const rawSub = hash.sub || "";
      const validSub = ["timeline", "ideas", "map"].includes(rawSub) || rawSub.startsWith("art:");
      const nextSub = validSub ? rawSub : "timeline";
      if (nextSub !== state.scheduleSubTab) {
        state.scheduleSubTab = nextSub;
        changed = true;
      }
      const nextLayout = hash.layout === "spread" ? "spread" : "timeline";
      if (nextLayout !== state.scheduleTimelineLayout) {
        state.scheduleTimelineLayout = nextLayout;
        changed = true;
      }
      const nextArtId = nextSub.startsWith("art:") ? nextSub.slice(4) : "";
      if (nextArtId !== state.activeArtifactId) {
        state.activeArtifactId = nextArtId;
        changed = true;
      }
    } else {
      const stageArts = (state.tripDetail.artifacts || []).filter((a) => a.stage === state.activeStage);
      const matched = hash.board
        ? stageArts.find((a) => a.slug === hash.board || a.id === hash.board)
        : null;
      const nextArtId = matched ? matched.id : (stageArts[0]?.id || "");
      if (nextArtId !== state.activeArtifactId) {
        state.activeArtifactId = nextArtId;
        changed = true;
      }
    }
  }

  if (changed) {
    setActiveTripTab(state.activeTab, { pushHash: false, resetScroll: false, preserveArtifactId: true });
  }
}

export function closeEventSource() {
  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
  }
}

export function connectEventSource(tripId) {
  closeEventSource();
  const es = new EventSource(`/api/trips/${encodeURIComponent(tripId)}/events`);
  state.eventSource = es;

  es.addEventListener("connected", () => {
    if (liveSyncPill) {
      liveSyncPill.textContent = "Live";
      liveSyncPill.classList.remove("reconnecting");
    }
  });

  es.onerror = () => {
    if (liveSyncPill) {
      liveSyncPill.textContent = "Reconnecting…";
      liveSyncPill.classList.add("reconnecting");
    }
  };

  es.addEventListener("access_revoked", () => {
    showToast("Your access to this trip was updated.");
    closeEventSource();
    state.activeTripId = "";
    loadTrips("");
  });

  es.addEventListener("trip_updated", (ev) => {
    if (!state.tripDetail) return;
    const { trip } = JSON.parse(ev.data);
    state.tripDetail.trip = trip;
    const idx = state.trips.findIndex((t) => t.id === trip.id);
    if (idx >= 0) state.trips[idx] = trip;
    renderTripsHub();
    renderTripHeaderAndDetails();
  });

  es.addEventListener("artifact_updated", (ev) => {
    if (!state.tripDetail) return;
    const { artifact } = JSON.parse(ev.data);
    const list = state.tripDetail.artifacts || [];
    const idx = list.findIndex((a) => a.id === artifact.id);
    if (idx >= 0) list[idx] = artifact;
    else list.unshift(artifact);
    renderSidebarArtifacts();
    if (state.activeTab !== "details") workspaceHandlers.renderBoardPane();
  });

  es.addEventListener("artifact_deleted", (ev) => {
    if (!state.tripDetail) return;
    const { artifact_id } = JSON.parse(ev.data);
    state.tripDetail.artifacts = (state.tripDetail.artifacts || []).filter((a) => a.id !== artifact_id);
    if (state.activeArtifactId === artifact_id) state.activeArtifactId = "";
    renderSidebarArtifacts();
    if (state.activeTab !== "details") workspaceHandlers.renderBoardPane();
  });

  es.addEventListener("comment_added", (ev) => {
    if (!state.tripDetail) return;
    const { artifact_id, comment } = JSON.parse(ev.data);
    const art = (state.tripDetail.artifacts || []).find((a) => a.id === artifact_id);
    if (art && !(art.comments || []).some((c) => c.id === comment.id)) {
      art.comments.push(comment);
      if (state.activeTab !== "details") workspaceHandlers.renderBoardPane();
    }
  });

  es.addEventListener("comment_deleted", (ev) => {
    if (!state.tripDetail) return;
    const { artifact_id, comment_id } = JSON.parse(ev.data);
    const art = (state.tripDetail.artifacts || []).find((a) => a.id === artifact_id);
    if (art) {
      art.comments = (art.comments || []).filter((c) => c.id !== comment_id);
      if (state.activeTab !== "details") workspaceHandlers.renderBoardPane();
    }
  });

  es.addEventListener("approval_toggled", (ev) => {
    if (!state.tripDetail) return;
    const { artifact_id, approvals } = JSON.parse(ev.data);
    const art = (state.tripDetail.artifacts || []).find((a) => a.id === artifact_id);
    if (art) {
      art.approvals = approvals;
      if (state.activeTab !== "details") workspaceHandlers.renderBoardPane();
    }
  });

  es.addEventListener("decision_updated", (ev) => {
    if (!state.tripDetail) return;
    applyScheduleBundle(JSON.parse(ev.data));
  });

  es.addEventListener("schedule_updated", (ev) => {
    if (!state.tripDetail) return;
    applyScheduleBundle(JSON.parse(ev.data));
  });

  es.addEventListener("pending_updates_changed", (ev) => {
    if (!state.tripDetail) return;
    state.tripDetail.pending_plan_updates = JSON.parse(ev.data).pending_plan_updates || [];
    renderPendingUpdates();
  });

  es.addEventListener("uploads_updated", (ev) => {
    if (!state.tripDetail) return;
    state.tripDetail.uploads = JSON.parse(ev.data).uploads || [];
    renderUploads();
  });

  // Live streaming of another participant's AI turn
  es.addEventListener("turn_started", (ev) => {
    const payload = JSON.parse(ev.data);
    if (state.streamingTurns.has(payload.turn_id)) return;
    handleTurnStarted(payload, { isMine: false });
  });
  es.addEventListener("turn_delta", (ev) => {
    const payload = JSON.parse(ev.data);
    if (payload.turn_id === state.liveTurnId) return;
    handleTurnDelta(payload);
  });
  es.addEventListener("turn_step", (ev) => {
    const payload = JSON.parse(ev.data);
    if (payload.turn_id === state.liveTurnId) return;
    handleTurnStep(payload);
  });
  es.addEventListener("turn_done", (ev) => {
    const payload = JSON.parse(ev.data);
    if (payload.turn_id === state.liveTurnId) return;
    handleTurnDone(payload);
  });
}

export function applyScheduleBundle(bundle) {
  if (!state.tripDetail) return;
  const tripEntry = state.trips.find((t) => t.id === state.activeTripId);
  if (bundle.legs) {
    state.tripDetail.legs = bundle.legs;
    if (tripEntry) tripEntry.legs_preview = bundle.legs;
  }
  if (bundle.decisions) {
    state.tripDetail.decisions = bundle.decisions;
    if (tripEntry) {
      const counts = {};
      for (const d of bundle.decisions) {
        counts[d.stage] = (counts[d.stage] || 0) + 1;
      }
      tripEntry.decision_counts = counts;
    }
  }
  if (bundle.schedule_items) {
    state.tripDetail.schedule_items = bundle.schedule_items;
    if (tripEntry) {
      tripEntry.schedule_count = bundle.schedule_items.filter(
        (it) => it.day_date || it.day_index !== null,
      ).length;
    }
  }
  if (bundle.days) state.tripDetail.days = bundle.days;
  if (bundle.ideas_pool) state.tripDetail.ideas_pool = bundle.ideas_pool;
  if (bundle.cost_rollup) state.tripDetail.cost_rollup = bundle.cost_rollup;
  renderTripHeaderAndDetails();
  renderTripTabs();
  if (state.activeTab !== "details") workspaceHandlers.renderBoardPane();
}

// ── Active Trip Rendering (Detail Workspace) ────────────────────────────

export function renderActiveTrip() {
  const detail = state.tripDetail;
  if (!detail) {
    showTripsHub({ replaceHash: true });
    return;
  }

  topbarEl?.classList.add("has-active-trip");
  if (tripsHubView) tripsHubView.hidden = true;
  if (tripWorkspaceView) tripWorkspaceView.hidden = false;

  const planUrl = `/plan/${encodeURIComponent(detail.trip.id)}`;
  if (offlinePlanLink) {
    offlinePlanLink.href = planUrl;
    offlinePlanLink.hidden = false;
  }

  renderTripHeaderAndDetails();
  renderTurns();
  renderPendingAttachments();
  renderPendingUpdates();
  setActiveTripTab(state.activeTab, { pushHash: false, resetScroll: false, preserveArtifactId: true });
  updateRunningState(detail.active_turn);
}

export function renderPendingUpdates() {
  if (!pendingUpdatesHost) return;
  pendingUpdatesHost.replaceChildren();
  pendingUpdatesHost.classList.remove("is-mobile-expanded");
  const detail = state.tripDetail;
  const list = detail?.pending_plan_updates || [];
  if (!detail || !list.length) {
    pendingUpdatesHost.hidden = true;
    return;
  }
  const isAdmin = state.me?.user?.role === "admin";
  const tid = detail.trip.id;

  // Compact 1-line mobile summary pill (expands full approval cards on tap)
  const firstSummary = String(list[0]?.summary || "Proposed trip plan update").trim();
  const mobilePill = document.createElement("button");
  mobilePill.type = "button";
  mobilePill.className = "pending-update-mobile-pill";
  mobilePill.setAttribute("aria-expanded", "false");
  const pillText = document.createElement("span");
  pillText.className = "pending-update-mobile-pill-text";
  const pillStrong = document.createElement("strong");
  pillStrong.textContent = `${list.length} pending update${list.length === 1 ? "" : "s"}`;
  pillText.append(pillStrong, document.createTextNode(` · ${firstSummary}`));
  const pillIcon = tbIcon("chevron-right", "sm");
  mobilePill.append(pillText, pillIcon);
  mobilePill.addEventListener("click", () => {
    const expanded = pendingUpdatesHost.classList.toggle("is-mobile-expanded");
    mobilePill.setAttribute("aria-expanded", String(expanded));
  });
  pendingUpdatesHost.append(mobilePill);

  const cardsWrap = document.createElement("div");
  cardsWrap.className = "pending-updates-cards";

  for (const upd of list) {
    const card = document.createElement("section");
    card.className = "pending-update-card";

    const head = document.createElement("div");
    head.className = "pending-update-head";

    const titleWrap = document.createElement("div");
    const kicker = document.createElement("span");
    kicker.className = "kicker";
    kicker.textContent = "Pending Confirmed Plan Update";
    const h3 = document.createElement("h3");
    h3.textContent = upd.summary || "Proposed trip plan update";
    const sub = document.createElement("div");
    sub.className = "muted-small";
    sub.textContent = `Proposed by ${upd.proposed_by_name || upd.proposed_by_email}`;
    titleWrap.append(kicker, h3, sub);

    const actions = document.createElement("div");
    actions.className = "pending-update-actions";
    if (isAdmin) {
      const approveBtn = document.createElement("button");
      approveBtn.type = "button";
      approveBtn.className = "btn btn-primary btn-sm";
      const approveLbl = document.createElement("span");
      approveLbl.textContent = "Approve & Apply";
      approveBtn.append(tbIcon("check", "sm"), approveLbl);
      approveBtn.addEventListener("click", async () => {
        approveBtn.disabled = true;
        try {
          const res = await apiJson(
            `/api/trips/${encodeURIComponent(tid)}/pending-updates/${encodeURIComponent(upd.id)}/approve`,
            { method: "POST" },
          );
          state.tripDetail.pending_plan_updates = res.pending_plan_updates || [];
          if (res.trip) state.tripDetail.trip = res.trip;
          applyScheduleBundle(res);
          if (res.applied?.current_stage && VALID_STAGES.has(res.applied.current_stage)) {
            setActiveTripTab(res.applied.current_stage, { pushHash: false, resetScroll: false });
          }
          renderPendingUpdates();
          showToast(`Applied: ${res.applied?.summary || "trip update"}`, { tone: "ok" });
        } catch (err) {
          approveBtn.disabled = false;
          showToast(err.message, { tone: "danger" });
        }
      });

      const dismissBtn = document.createElement("button");
      dismissBtn.type = "button";
      dismissBtn.className = "btn btn-sm";
      dismissBtn.textContent = "Dismiss";
      dismissBtn.addEventListener("click", async () => {
        dismissBtn.disabled = true;
        try {
          const res = await apiJson(
            `/api/trips/${encodeURIComponent(tid)}/pending-updates/${encodeURIComponent(upd.id)}/dismiss`,
            { method: "POST" },
          );
          state.tripDetail.pending_plan_updates = res.pending_plan_updates || [];
          renderPendingUpdates();
        } catch (err) {
          dismissBtn.disabled = false;
          showToast(err.message, { tone: "danger" });
        }
      });
      actions.append(approveBtn, dismissBtn);
    } else {
      const pill = document.createElement("span");
      pill.className = "tag-chip warm";
      pill.textContent = "Pending Admin Approval";
      actions.append(pill);
    }
    head.append(titleWrap, actions);
    card.append(head);

    const itemsUl = document.createElement("ul");
    itemsUl.className = "pending-update-list";
    const p = upd.payload || {};

    for (const leg of p.legs || []) {
      const li = document.createElement("li");
      const badge = document.createElement("span");
      badge.className = "mini-chip";
      badge.textContent = "Stop";
      const dates = leg.start_date
        ? ` · ${formatDateRange(leg.start_date, leg.end_date)}`
        : leg.nights
          ? ` · ${leg.nights}n`
          : "";
      li.append(badge, document.createTextNode(` ${leg.name}${dates}${leg.notes ? ` — ${leg.notes}` : ""}`));
      itemsUl.append(li);
    }

    for (const dec of p.decisions || []) {
      const li = document.createElement("li");
      const badge = document.createElement("span");
      badge.className = "mini-chip";
      badge.textContent = STAGE_BADGE_LABELS[dec.stage] || dec.stage;
      const bits = [dec.title];
      if (dec.confirmation_code) bits.push(`Conf: ${dec.confirmation_code}`);
      if (dec.summary) bits.push(dec.summary);
      li.append(badge, document.createTextNode(` ${bits.join(" · ")}`));
      if (dec.attachment_filename) {
        const a = document.createElement("a");
        a.className = "tag-chip";
        a.href = `/api/trips/${encodeURIComponent(tid)}/uploads/${encodeURIComponent(dec.attachment_filename)}`;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        const aLbl = document.createElement("span");
        aLbl.textContent = dec.attachment_filename;
        a.append(tbIcon("download", "sm"), aLbl);
        li.append(document.createTextNode(" "), a);
      }
      itemsUl.append(li);
    }

    for (const it of p.schedule_items || []) {
      const li = document.createElement("li");
      const badge = document.createElement("span");
      badge.className = "mini-chip";
      badge.textContent = it.day_date ? formatPlainDate(it.day_date) : "Schedule";
      const bits = [it.title];
      if (it.start_time) bits.push(it.start_time);
      if (it.confirmation_code) bits.push(`Conf: ${it.confirmation_code}`);
      li.append(badge, document.createTextNode(` ${bits.join(" · ")}`));
      itemsUl.append(li);
    }

    if (itemsUl.childElementCount) card.append(itemsUl);
    cardsWrap.append(card);
  }
  pendingUpdatesHost.append(cardsWrap);
  pendingUpdatesHost.hidden = state.activeTab === "details";
}

export function renderTripCostSummary() {
  if (!boardCostChip) return;
  const rollup = state.tripDetail?.cost_rollup || {};
  const entries = Object.entries(rollup).filter(([, totals]) => Number(totals?.total || 0) > 0);
  // On Stage 4, the schedule header renders the full category breakdown;
  // hide #board-cost-chip there so trip cost appears once per screen.
  if (!entries.length || (state.activeTab !== "details" && state.activeStage === "schedule")) {
    boardCostChip.hidden = true;
    boardCostChip.textContent = "";
    boardCostChip.title = "";
    return;
  }
  boardCostChip.textContent = `Est. ${entries.map(([cur, totals]) => formatMoney(totals.total, cur)).join(" + ")}`;
  boardCostChip.title = entries
    .map(([cur, totals]) => `${cur}: Flights ${formatMoney(totals.flights, cur) || 0} · Stays ${formatMoney(totals.accommodations, cur) || 0} · Activities ${formatMoney(totals.activities, cur) || 0}`)
    .join(" | ");
  boardCostChip.hidden = false;
}

export function renderTripHeaderAndDetails() {
  const trip = state.tripDetail?.trip;
  if (!trip) return;
  const legs = state.tripDetail?.legs || [];
  const days = state.tripDetail?.days || [];
  const firstStart = legs.find((l) => l.start_date)?.start_date || days.find((d) => d.day_date)?.day_date || "";
  const lastEnd = [...legs].reverse().find((l) => l.end_date)?.end_date || [...days].reverse().find((d) => d.day_date)?.day_date || "";
  const dateRange = formatDateRange(firstStart, lastEnd);
  const timing = getTripTimingStatus({ days, legs });
  const members = trip.members || [];
  const travelerCount = members.length;
  const travelerLabel = travelerCount > 0 ? `${travelerCount} ${travelerCount === 1 ? "traveler" : "travelers"}` : "";

  if (activeTripTitleEl) activeTripTitleEl.textContent = trip.title;
  if (tripContextMetaEl) {
    const contextBits = [
      dateRange,
      travelerLabel,
      !dateRange && trip.home_origin ? `From ${trip.home_origin}` : "",
    ].filter(Boolean);
    tripContextMetaEl.textContent = contextBits.join(" · ");
    tripContextMetaEl.hidden = !contextBits.length;
  }

  if (sidebarTripName) sidebarTripName.textContent = trip.title;
  if (sidebarTripMeta) {
    sidebarTripMeta.textContent = [
      dateRange,
      timing ? timing.longLabel : "",
      trip.home_origin ? `From ${trip.home_origin}` : "",
      trip.budget_notes,
    ].filter(Boolean).join(" · ");
  }
  if (detailsTripDesc) {
    detailsTripDesc.textContent = trip.description || "";
    detailsTripDesc.hidden = !trip.description;
  }
  renderTripCostSummary();

  if (sidebarParticipants) {
    sidebarParticipants.replaceChildren();
    for (const m of members) {
      const chip = document.createElement("span");
      chip.className = "mini-chip";
      chip.textContent = m.name || m.email;
      chip.title = m.email;
      sidebarParticipants.append(chip);
    }
    if (!members.length) {
      const chip = document.createElement("span");
      chip.className = "muted-small";
      chip.textContent = "Admin only (no members invited yet)";
      sidebarParticipants.append(chip);
    }
  }

  renderSidebarArtifacts();
  renderUploads();
}

export function renderTripTabs() {
  const detail = state.tripDetail;
  if (!detail) return;
  const decidedStages = new Set((detail.decisions || []).map((d) => d.stage));
  const hasSchedule = (detail.schedule_items || []).some((it) => it.day_date || it.day_index !== null);

  if (tripTabsBar) {
    for (const btn of /** @type {NodeListOf<HTMLElement>} */ (tripTabsBar.querySelectorAll("[data-trip-tab]"))) {
      const tab = btn.dataset.tripTab || "";
      const isActive = tab === state.activeTab;
      btn.setAttribute("aria-selected", String(isActive));
      btn.classList.toggle("active", isActive);
      const isDone = tab === "schedule" ? hasSchedule : decidedStages.has(tab);
      const checkEl = btn.querySelector(`[data-tab-check="${tab}"]`);
      if (checkEl) {
        checkEl.classList.toggle("is-done", isDone);
        checkEl.replaceChildren(...(isDone ? [tbIcon("check", "sm")] : []));
      }
      if (isActive && typeof btn.scrollIntoView === "function") {
        btn.scrollIntoView({ block: "nearest", inline: "nearest" });
      }
    }
  }

  if (mobileBottomNav) {
    for (const btn of /** @type {NodeListOf<HTMLElement>} */ (mobileBottomNav.querySelectorAll("[data-trip-tab]"))) {
      const tab = btn.dataset.tripTab || "";
      const isActive = tab === state.activeTab;
      btn.classList.toggle("active", isActive);
      if (isActive) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
      const isDone = tab === "schedule" ? hasSchedule : decidedStages.has(tab);
      const checkEl = btn.querySelector(`[data-mobile-check="${tab}"]`);
      if (checkEl) {
        checkEl.classList.toggle("is-done", isDone);
      }
    }
  }

  renderTripCostSummary();
}

export function renderSidebarArtifacts() {
  if (!sidebarArtifactList) return;
  sidebarArtifactList.replaceChildren();
  const arts = state.tripDetail?.artifacts || [];
  if (!arts.length) {
    const li = document.createElement("li");
    li.className = "muted-small";
    li.textContent = "No boards yet";
    sidebarArtifactList.append(li);
    return;
  }
  for (const a of arts) {
    const li = document.createElement("li");
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `sidebar-art-btn ${a.id === state.activeArtifactId && state.activeTab === a.stage ? "active" : ""}`;
    const strong = document.createElement("strong");
    strong.textContent = a.title;
    const sub = document.createElement("span");
    sub.className = "trip-item-sub";
    sub.textContent = `${STAGE_BADGE_LABELS[a.stage] || a.stage} · v${a.version}`;
    btn.append(strong, sub);
    btn.addEventListener("click", () => {
      state.activeArtifactId = a.id;
      if (a.stage === "schedule") state.scheduleSubTab = `art:${a.id}`;
      closeChatDrawerIfMobile();
      setActiveTripTab(a.stage, { pushHash: true, resetScroll: true, preserveArtifactId: true });
    });
    li.append(btn);
    sidebarArtifactList.append(li);
  }
}

export function renderUploads() {
  if (!uploadListEl) return;
  uploadListEl.replaceChildren();
  const uploads = state.tripDetail?.uploads || [];
  if (!uploads.length) {
    const li = document.createElement("li");
    li.className = "muted-small";
    li.textContent = "No files yet — drop images or PDFs here";
    uploadListEl.append(li);
    return;
  }
  for (const u of uploads) {
    const li = document.createElement("li");
    li.className = "upload-row";
    const fileUrl = `/api/trips/${encodeURIComponent(state.activeTripId)}/uploads/${encodeURIComponent(u.filename)}`;
    if (u.mime_type?.startsWith("image/")) {
      const thumb = document.createElement("img");
      thumb.className = "upload-thumb";
      thumb.src = fileUrl;
      thumb.alt = "";
      thumb.loading = "lazy";
      li.append(thumb);
    } else {
      const badge = document.createElement("span");
      badge.className = "file-type-badge";
      badge.textContent = fileTypeBadgeText(u.original_name || u.filename, u.mime_type);
      li.append(badge);
    }

    const a = document.createElement("a");
    a.className = "upload-name";
    a.href = fileUrl;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.textContent = u.original_name || u.filename;
    a.title = `${u.original_name} (${Math.round(u.size_bytes / 1024)} KB)`;

    const offlineBtn = document.createElement("button");
    offlineBtn.type = "button";
    offlineBtn.className = `upload-offline-btn ${u.offline_include ? "is-saved" : ""}`;
    const offlineLbl = document.createElement("span");
    offlineLbl.textContent = u.offline_include ? "Saved Offline" : "Save Offline";
    if (u.offline_include) offlineBtn.append(tbIcon("check", "sm"), offlineLbl);
    else offlineBtn.append(offlineLbl);
    offlineBtn.setAttribute("aria-pressed", String(Boolean(u.offline_include)));
    offlineBtn.title = u.offline_include
      ? "Included in offline /plan cache (click to remove)"
      : "Include this file in offline /plan cache";
    offlineBtn.addEventListener("click", async () => {
      try {
        await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/uploads/${encodeURIComponent(u.id)}`, {
          method: "PATCH",
          body: JSON.stringify({ offline_include: !u.offline_include }),
        });
      } catch (err) {
        showToast(err.message, { tone: "danger" });
      }
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn-icon btn-icon-ghost btn-icon-danger";
    delBtn.append(makeUiIcon("close"));
    delBtn.title = "Delete file";
    delBtn.setAttribute("aria-label", `Delete ${u.original_name || u.filename}`);
    delBtn.addEventListener("click", () => {
      const tripIdSnapshot = state.activeTripId;
      const prevUploads = [...(state.tripDetail?.uploads || [])];
      state.tripDetail.uploads = prevUploads.filter((x) => x.id !== u.id);
      renderUploads();
      showToast(`Deleted "${u.original_name || u.filename}"`, {
        tone: "warm",
        onUndo: () => {
          if (state.activeTripId === tripIdSnapshot && state.tripDetail) {
            state.tripDetail.uploads = prevUploads;
            renderUploads();
          }
        },
        onCommit: async ({ keepalive = false } = {}) => {
          await apiFetch(`/api/trips/${encodeURIComponent(tripIdSnapshot)}/uploads/${encodeURIComponent(u.id)}`, {
            method: "DELETE",
            keepalive,
          });
        },
      });
    });

    li.append(a, offlineBtn, delBtn);
    uploadListEl.append(li);
  }
}
