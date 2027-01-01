import { tbIcon } from "toolbox-ui";
import {
  formatDateRange,
  formatMoney,
  formatPlainDate,
  getTripTimingStatus,
} from "../dates.js";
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
  boardEmpty,
  boardPaneBar,
  chatBar,
  chatEmptyState,
  chatScroll,
  composerForm,
  flushPendingToastCommit,
  liveSyncPill,
  mobileStageBar,
  modelSelect,
  offlinePlanLink,
  pendingUpdatesHost,
  resetBoardScroll,
  showToast,
  sidebarActiveGroup,
  sidebarArtifactList,
  sidebarParticipants,
  sidebarTripCost,
  sidebarTripMeta,
  sidebarTripName,
  stageBar,
  topbarEl,
  tripListEl,
  uploadListEl,
} from "./dom.js";
import { closeDrawer, setBoardExpanded, setMobilePanel } from "./layout.js";
import {
  EXPANDED_STORAGE_KEY,
  STAGE_BADGE_LABELS,
  VALID_STAGES,
  fileTypeBadgeText,
  readHashState,
  state,
  syncUrlHash,
} from "./state.js";

const workspaceHandlers = {
  renderBoardPane: () => {},
};

export function configureWorkspaceHandlers(handlers = {}) {
  Object.assign(workspaceHandlers, handlers);
}

// ── Trips, Selection, URL Hash & Live EventSource ───────────────────────

export async function loadTrips(selectId = "") {
  const data = await apiJson("/api/trips");
  state.trips = data.trips || [];
  renderTripList();

  const hash = readHashState();
  const hashTrip = hash.trip && state.trips.some((t) => t.id === hash.trip) ? hash.trip : "";
  const targetId = selectId || state.activeTripId || hashTrip || state.trips[0]?.id || "";
  if (targetId && state.trips.some((t) => t.id === targetId)) {
    const useHash = !selectId && !state.activeTripId && Boolean(hashTrip);
    await selectTrip(targetId, { fromHash: useHash ? hash : null, pushHash: false });
  } else {
    state.activeTripId = "";
    state.tripDetail = null;
    closeEventSource();
    renderActiveTrip();
    syncUrlHash({ replace: true });
  }
}

export function renderTripList() {
  tripListEl.replaceChildren();
  if (!state.trips.length) {
    const li = document.createElement("li");
    li.className = "muted-small";
    li.textContent = state.me?.user?.role === "admin" ? "No trips yet." : "No trips shared with you yet.";
    tripListEl.append(li);
    return;
  }
  for (const t of state.trips) {
    const li = document.createElement("li");
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `trip-item-btn ${t.id === state.activeTripId ? "active" : ""}`;
    const title = document.createElement("strong");
    title.textContent = t.title;
    const previewLegs = t.legs_preview || [];
    const legsTxt = previewLegs.map((l) => l.name).filter(Boolean).join(" → ");
    const sub = document.createElement("span");
    sub.className = "trip-item-sub";
    sub.textContent = legsTxt || `Stage: ${t.current_stage}`;
    btn.append(title, sub);

    const firstStart = previewLegs.find((l) => l.start_date)?.start_date || "";
    const lastEnd = [...previewLegs].reverse().find((l) => l.end_date)?.end_date || "";
    const dateRange = formatDateRange(firstStart, lastEnd);
    const timing = getTripTimingStatus({ legs: previewLegs });
    if (dateRange || timing) {
      const datesRow = document.createElement("span");
      datesRow.className = "trip-item-dates-row";
      if (dateRange) {
        const dSpan = document.createElement("span");
        dSpan.className = "trip-item-sub num";
        dSpan.textContent = dateRange;
        datesRow.append(dSpan);
      }
      if (timing) {
        const pill = document.createElement("span");
        pill.className = `trip-countdown-pill num ${timing.mode}`;
        pill.textContent = timing.label;
        datesRow.append(pill);
      }
      btn.append(datesRow);
    }

    btn.addEventListener("click", () => {
      closeDrawer();
      selectTrip(t.id, { pushHash: true });
    });
    li.append(btn);
    tripListEl.append(li);
  }
}

export async function selectTrip(tripId, { fromHash = null, pushHash = false } = {}) {
  await flushPendingToastCommit();
  state.activeTripId = tripId;
  state.pendingAttachments = [];
  clearStreamingControllers();
  state.completedTurnIds.clear();
  renderTripList();
  try {
    state.tripDetail = await apiJson(`/api/trips/${encodeURIComponent(tripId)}`);
  } catch (err) {
    showToast(err.message);
    return;
  }
  const hashStage = fromHash?.stage && VALID_STAGES.has(fromHash.stage) ? fromHash.stage : "";
  state.activeStage = hashStage || state.tripDetail.trip.current_stage || "destinations";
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
      if (!hashStage) state.activeStage = matchedArt.stage;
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
  renderActiveTrip();
  resetBoardScroll();
  syncUrlHash({ replace: !pushHash });
}

export async function applyHashState() {
  if (!state.me || !state.trips.length) return;
  const hash = readHashState();
  if (hash.trip && hash.trip !== state.activeTripId && state.trips.some((t) => t.id === hash.trip)) {
    await selectTrip(hash.trip, { fromHash: hash, pushHash: false });
    return;
  }
  if (!state.tripDetail) return;
  let changed = false;
  const nextStage = (hash.stage && VALID_STAGES.has(hash.stage))
    ? hash.stage
    : (state.tripDetail.trip?.current_stage || "destinations");
  if (nextStage !== state.activeStage) {
    state.activeStage = nextStage;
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
  if (changed) {
    renderStageBar();
    renderSidebarArtifacts();
    workspaceHandlers.renderBoardPane();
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
    liveSyncPill.textContent = "Live";
    liveSyncPill.classList.remove("reconnecting");
  });

  es.onerror = () => {
    liveSyncPill.textContent = "Reconnecting…";
    liveSyncPill.classList.add("reconnecting");
  };

  es.addEventListener("access_revoked", () => {
    showToast("Your access to this trip was updated.");
    closeEventSource();
    loadTrips();
  });

  es.addEventListener("trip_updated", (ev) => {
    if (!state.tripDetail) return;
    const { trip } = JSON.parse(ev.data);
    state.tripDetail.trip = trip;
    const idx = state.trips.findIndex((t) => t.id === trip.id);
    if (idx >= 0) state.trips[idx] = trip;
    renderTripList();
    renderTripHeaderAndSidebar();
  });

  es.addEventListener("artifact_updated", (ev) => {
    if (!state.tripDetail) return;
    const { artifact } = JSON.parse(ev.data);
    const list = state.tripDetail.artifacts || [];
    const idx = list.findIndex((a) => a.id === artifact.id);
    if (idx >= 0) list[idx] = artifact;
    else list.unshift(artifact);
    renderSidebarArtifacts();
    workspaceHandlers.renderBoardPane();
  });

  es.addEventListener("artifact_deleted", (ev) => {
    if (!state.tripDetail) return;
    const { artifact_id } = JSON.parse(ev.data);
    state.tripDetail.artifacts = (state.tripDetail.artifacts || []).filter((a) => a.id !== artifact_id);
    if (state.activeArtifactId === artifact_id) state.activeArtifactId = "";
    renderSidebarArtifacts();
    workspaceHandlers.renderBoardPane();
  });

  es.addEventListener("comment_added", (ev) => {
    if (!state.tripDetail) return;
    const { artifact_id, comment } = JSON.parse(ev.data);
    const art = (state.tripDetail.artifacts || []).find((a) => a.id === artifact_id);
    if (art && !(art.comments || []).some((c) => c.id === comment.id)) {
      art.comments.push(comment);
      workspaceHandlers.renderBoardPane();
    }
  });

  es.addEventListener("comment_deleted", (ev) => {
    if (!state.tripDetail) return;
    const { artifact_id, comment_id } = JSON.parse(ev.data);
    const art = (state.tripDetail.artifacts || []).find((a) => a.id === artifact_id);
    if (art) {
      art.comments = (art.comments || []).filter((c) => c.id !== comment_id);
      workspaceHandlers.renderBoardPane();
    }
  });

  es.addEventListener("approval_toggled", (ev) => {
    if (!state.tripDetail) return;
    const { artifact_id, approvals } = JSON.parse(ev.data);
    const art = (state.tripDetail.artifacts || []).find((a) => a.id === artifact_id);
    if (art) {
      art.approvals = approvals;
      workspaceHandlers.renderBoardPane();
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
  if (bundle.legs) {
    state.tripDetail.legs = bundle.legs;
    const tripEntry = state.trips.find((t) => t.id === state.activeTripId);
    if (tripEntry) {
      tripEntry.legs_preview = bundle.legs;
      renderTripList();
    }
  }
  if (bundle.decisions) state.tripDetail.decisions = bundle.decisions;
  if (bundle.schedule_items) state.tripDetail.schedule_items = bundle.schedule_items;
  if (bundle.days) state.tripDetail.days = bundle.days;
  if (bundle.ideas_pool) state.tripDetail.ideas_pool = bundle.ideas_pool;
  if (bundle.cost_rollup) state.tripDetail.cost_rollup = bundle.cost_rollup;
  renderTripHeaderAndSidebar();
  renderStageBar();
  workspaceHandlers.renderBoardPane();
}

// ── Active Trip, Sidebar, Pending Updates & Uploads Rendering ───────────

export function renderActiveTrip() {
  const detail = state.tripDetail;
  if (!detail) {
    setBoardExpanded(false, { persist: false });
    topbarEl?.classList.remove("has-active-trip");
    activeTripTitleEl.textContent = "";
    stageBar.hidden = true;
    mobileStageBar.hidden = true;
    sidebarActiveGroup.hidden = true;
    chatBar.hidden = true;
    chatScroll.hidden = true;
    composerForm.hidden = true;
    chatEmptyState.hidden = false;
    boardPaneBar.hidden = true;
    boardEmpty.hidden = false;
    pendingUpdatesHost.hidden = true;
    pendingUpdatesHost.replaceChildren();
    boardContent.hidden = true;
    offlinePlanLink.href = "/plan";
    return;
  }

  try {
    setBoardExpanded(localStorage.getItem(EXPANDED_STORAGE_KEY) === "1", { persist: false });
  } catch {
    setBoardExpanded(false, { persist: false });
  }

  topbarEl?.classList.add("has-active-trip");
  stageBar.hidden = false;
  mobileStageBar.hidden = false;
  sidebarActiveGroup.hidden = false;
  chatBar.hidden = false;
  chatScroll.hidden = false;
  composerForm.hidden = false;
  chatEmptyState.hidden = true;
  boardPaneBar.hidden = false;
  boardEmpty.hidden = true;
  boardContent.hidden = false;

  const planUrl = `/plan/${encodeURIComponent(detail.trip.id)}`;
  offlinePlanLink.href = planUrl;

  if (state.selectedModel !== null) {
    modelSelect.value = state.selectedModel;
  } else {
    modelSelect.value = detail.trip.model || "";
  }

  renderTripHeaderAndSidebar();
  renderStageBar();
  renderTurns();
  renderPendingAttachments();
  renderPendingUpdates();
  workspaceHandlers.renderBoardPane();
  updateRunningState(detail.active_turn);
}

export function renderPendingUpdates() {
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
          if (res.applied?.current_stage) {
            state.activeStage = res.applied.current_stage;
            renderStageBar();
            workspaceHandlers.renderBoardPane();
          }
          renderPendingUpdates();
          showToast(`Applied: ${res.applied?.summary || "trip update"}`);
        } catch (err) {
          approveBtn.disabled = false;
          showToast(err.message);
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
          showToast("Pending update dismissed.");
        } catch (err) {
          dismissBtn.disabled = false;
          showToast(err.message);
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
  pendingUpdatesHost.hidden = false;
}

export function renderTripCostSummary() {
  const rollup = state.tripDetail?.cost_rollup || {};
  const entries = Object.entries(rollup).filter(([, totals]) => Number(totals?.total || 0) > 0);
  if (sidebarTripCost) {
    sidebarTripCost.replaceChildren();
    for (const [cur, totals] of entries) {
      const chip = document.createElement("span");
      chip.className = "mini-chip num";
      chip.textContent = `Est. ${formatMoney(totals.total, cur)}`;
      chip.title = `Flights ${formatMoney(totals.flights, cur) || 0} · Stays ${formatMoney(totals.accommodations, cur) || 0} · Activities ${formatMoney(totals.activities, cur) || 0}`;
      sidebarTripCost.append(chip);
    }
    sidebarTripCost.hidden = entries.length === 0;
  }
  if (boardCostChip) {
    if (!entries.length) {
      boardCostChip.hidden = true;
      boardCostChip.textContent = "";
    } else {
      boardCostChip.textContent = `Est. ${entries.map(([cur, totals]) => formatMoney(totals.total, cur)).join(" + ")}`;
      boardCostChip.title = entries
        .map(([cur, totals]) => `${cur}: Flights ${formatMoney(totals.flights, cur) || 0} · Stays ${formatMoney(totals.accommodations, cur) || 0} · Activities ${formatMoney(totals.activities, cur) || 0}`)
        .join(" | ");
      boardCostChip.hidden = false;
    }
  }
}

export function renderTripHeaderAndSidebar() {
  const trip = state.tripDetail?.trip;
  if (!trip) return;
  activeTripTitleEl.textContent = trip.title;
  sidebarTripName.textContent = trip.title;
  const legs = state.tripDetail?.legs || [];
  const days = state.tripDetail?.days || [];
  const firstStart = legs.find((l) => l.start_date)?.start_date || days.find((d) => d.day_date)?.day_date || "";
  const lastEnd = [...legs].reverse().find((l) => l.end_date)?.end_date || [...days].reverse().find((d) => d.day_date)?.day_date || "";
  const dateRange = formatDateRange(firstStart, lastEnd);
  const timing = getTripTimingStatus({ days, legs });
  sidebarTripMeta.textContent = [
    dateRange,
    timing ? timing.longLabel : "",
    trip.home_origin ? `From ${trip.home_origin}` : "",
    trip.budget_notes,
  ].filter(Boolean).join(" · ");
  renderTripCostSummary();

  sidebarParticipants.replaceChildren();
  for (const m of trip.members || []) {
    const chip = document.createElement("span");
    chip.className = "mini-chip";
    chip.textContent = m.name || m.email;
    chip.title = m.email;
    sidebarParticipants.append(chip);
  }
  if (!(trip.members || []).length) {
    const chip = document.createElement("span");
    chip.className = "muted-small";
    chip.textContent = "Admin only (no members invited yet)";
    sidebarParticipants.append(chip);
  }

  renderSidebarArtifacts();
  renderUploads();
}

export function renderStageBar() {
  const detail = state.tripDetail;
  if (!detail) return;
  const decidedStages = new Set((detail.decisions || []).map((d) => d.stage));
  const hasSchedule = (detail.schedule_items || []).some((it) => it.day_date || it.day_index !== null);

  for (const btn of /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll(".stage-pill"))) {
    const st = btn.dataset.stage;
    btn.classList.toggle("active", st === state.activeStage);
    const isDecided = st === "schedule" ? hasSchedule : decidedStages.has(st);
    btn.classList.toggle("decided", isDecided);
    const statusEl = btn.querySelector(`[data-stage-status="${st}"]`);
    if (statusEl) {
      statusEl.replaceChildren(...(isDecided ? [tbIcon("check", "sm")] : []));
    }
  }
}

export function renderSidebarArtifacts() {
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
    btn.className = `sidebar-art-btn ${a.id === state.activeArtifactId ? "active" : ""}`;
    const strong = document.createElement("strong");
    strong.textContent = a.title;
    const sub = document.createElement("span");
    sub.className = "trip-item-sub";
    sub.textContent = `${a.stage} · v${a.version}`;
    btn.append(strong, sub);
    btn.addEventListener("click", () => {
      state.activeStage = a.stage;
      state.activeArtifactId = a.id;
      if (a.stage === "schedule") state.scheduleSubTab = `art:${a.id}`;
      closeDrawer();
      setMobilePanel("board");
      renderStageBar();
      renderSidebarArtifacts();
      workspaceHandlers.renderBoardPane();
      resetBoardScroll();
      syncUrlHash({ replace: false });
    });
    li.append(btn);
    sidebarArtifactList.append(li);
  }
}

export function renderUploads() {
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
        showToast(err.message);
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
