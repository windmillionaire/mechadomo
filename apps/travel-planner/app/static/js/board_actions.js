import { focusIfFinePointer, preserveViewportState } from "toolbox-ui";
import { renderStageBoard } from "../boards.js";
import { formatPlainDate } from "../dates.js";
import { renderScheduleStage } from "../schedule.js";
import {
  buildItineraryDigest,
  buildStarterChecklistPayload,
  copyText,
  flashCopyButtonState,
  flashTemporaryLabel,
} from "../travel_utils.js";
import { apiJson } from "./api.js";
import { consumeSsePost, getComposerCtrl, getViewingContext } from "./chat.js";
import { openDecisionDialog } from "./dialogs_decision.js";
import { openLegDialog, openScheduleDialog } from "./dialogs_schedule.js";
import { openArtifactDialog, openManualOptionDialog } from "./dialogs_trip_boards.js";
import {
  appShell,
  boardContent,
  boardPaneLabel,
  boardPaneScroll,
  confirmAction,
  promptInput,
  resetBoardScroll,
  showToast,
} from "./dom.js";
import { setBoardExpanded, setMobilePanel } from "./layout.js";
import { VALID_STAGES, getDefaultCurrency, state, syncUrlHash } from "./state.js";
import {
  applyScheduleBundle,
  renderSidebarArtifacts,
  renderStageBar,
} from "./workspace.js";

export const boardCallbacks = {
  selectArtifact(id) {
    state.activeArtifactId = id;
    state.boardExpandedOptId = "";
    renderSidebarArtifacts();
    renderBoardPane();
    syncUrlHash({ replace: false });
  },
  goToStage(stage) {
    if (!stage || !VALID_STAGES.has(stage) || !state.tripDetail) return;
    state.activeStage = stage;
    state.viewMode = "list";
    state.boardSort = "default";
    state.boardSortDir = "descending";
    state.boardHideNo = false;
    state.boardExpandedOptId = "";
    const stageArt = (state.tripDetail.artifacts || []).find((a) => a.stage === stage);
    state.activeArtifactId = stage === "schedule" ? "" : (stageArt ? stageArt.id : "");
    if (stage === "schedule") state.scheduleSubTab = "timeline";
    renderStageBar();
    renderSidebarArtifacts();
    renderBoardPane();
    resetBoardScroll();
    syncUrlHash({ replace: false });
  },
  toggleViewMode(mode) {
    state.viewMode = mode;
    renderBoardPane();
  },
  setBoardSort(sortKey, sortDir = undefined, { rerender = true } = {}) {
    const key = String(sortKey || "default");
    state.boardSort = key;
    if (sortDir === "ascending" || sortDir === "descending") {
      state.boardSortDir = sortDir;
    } else {
      state.boardSortDir = key === "consensus" ? "descending" : "ascending";
    }
    if (rerender) renderBoardPane();
  },
  toggleBoardHideNo() {
    state.boardHideNo = !state.boardHideNo;
    renderBoardPane();
  },
  toggleBoardExpandedOption(optId) {
    state.boardExpandedOptId = state.boardExpandedOptId === optId ? "" : String(optId || "");
    renderBoardPane();
  },
  setScheduleSubTab(tab, artId = "") {
    state.scheduleSubTab = tab;
    if (artId) state.activeArtifactId = artId;
    state.spreadSelectedItemId = "";
    renderBoardPane();
    syncUrlHash({ replace: true });
  },
  setScheduleTimelineLayout(layout) {
    const next = layout === "spread" ? "spread" : "timeline";
    if (state.scheduleTimelineLayout === next) return;
    state.scheduleTimelineLayout = next;
    state.spreadSelectedItemId = "";
    renderBoardPane();
    syncUrlHash({ replace: true });
  },
  setSpreadSelectedItem(itemId) {
    const next = String(itemId || "");
    state.spreadSelectedItemId = state.spreadSelectedItemId === next ? "" : next;
    renderBoardPane();
  },
  setSpreadActiveSnapDay(dayKey) {
    state.spreadActiveSnapDay = String(dayKey || "");
  },
  setScheduleFilter(filter) {
    state.scheduleFilter = filter || "all";
    renderBoardPane();
  },
  toggleScheduleMobileFilters(forceVal = undefined) {
    state.scheduleMobileFiltersOpen =
      typeof forceVal === "boolean" ? forceVal : !state.scheduleMobileFiltersOpen;
    renderBoardPane();
  },
  setScheduleMapOptions({ day = undefined, showStays = undefined, showIdeas = undefined } = {}) {
    if (day !== undefined) state.scheduleMapDay = day;
    if (showStays !== undefined) state.scheduleMapShowStays = Boolean(showStays);
    if (showIdeas !== undefined) state.scheduleMapShowIdeas = Boolean(showIdeas);
    renderBoardPane();
  },
  toggleChecklistHideChecked() {
    state.checklistHideChecked = !state.checklistHideChecked;
    renderBoardPane();
  },
  async copyValue(value, label = "") {
    const ok = await copyText(value);
    showToast(
      ok
        ? `Copied ${label ? `${label}: ` : ""}${value}`
        : "Copy failed — please select and copy manually.",
      { tone: ok ? "ok" : "danger", durationMs: 2600 },
    );
    return ok;
  },
  async copyItinerary(triggerBtn = null) {
    if (!state.tripDetail) return;
    const digest = buildItineraryDigest(state.tripDetail);
    const ok = await copyText(digest);
    if (triggerBtn) {
      flashCopyButtonState(triggerBtn, ok);
      if (ok) {
        flashTemporaryLabel(triggerBtn, "Copied", 1600);
      }
    }
    showToast(
      ok ? "Copied itinerary digest to clipboard." : "Copy failed — please try again.",
      { tone: ok ? "ok" : "danger", durationMs: 2800 },
    );
  },
  async createStarterChecklist(presetKey) {
    if (!state.activeTripId) return;
    const payload = buildStarterChecklistPayload(presetKey);
    if (!payload) return;
    try {
      const res = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/artifacts`, {
        method: "POST",
        body: JSON.stringify(payload),
      });
      const art = res.artifact;
      if (art && state.tripDetail) {
        const list = state.tripDetail.artifacts || [];
        const idx = list.findIndex((a) => a.id === art.id);
        if (idx >= 0) list[idx] = art;
        else list.unshift(art);
        state.tripDetail.artifacts = list;
        state.activeStage = "schedule";
        state.activeArtifactId = art.id;
        state.scheduleSubTab = `art:${art.id}`;
        state.checklistHideChecked = false;
        setMobilePanel("board");
        renderStageBar();
        renderSidebarArtifacts();
        renderBoardPane();
        syncUrlHash({ replace: false });
        showToast(`Created "${art.title}" (ready offline in /plan).`, { tone: "ok" });
      }
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  },
  openGenerateArtifact({ stage = state.activeStage, templateType = "", artifact = null } = {}) {
    openArtifactDialog({ stage, templateType, artifact });
  },
  openManualOptionDialog(artifact, opts = {}) {
    openManualOptionDialog(artifact, opts);
  },
  openDecisionDialog({ stage = state.activeStage, artifact = null, option = null, decision = null } = {}) {
    openDecisionDialog({ stage, artifact, option, decision });
  },
  openLegDialog(leg) {
    openLegDialog(leg);
  },
  openScheduleDialog(itemOrDefaults) {
    openScheduleDialog(itemOrDefaults);
  },
  openScheduleDialogFromOption(artifact, opt) {
    openScheduleDialog({
      title: opt.name || opt.title || "",
      category: opt.category || "sight",
      time_slot: opt.best_time || "anytime",
      location_name: opt.neighborhood || "",
      address: opt.address || "",
      local_address: opt.local_address || "",
      lat: opt.lat,
      lng: opt.lng,
      notes: [opt.why_go, opt.tips].filter(Boolean).join(" — "),
      booking_status: opt.reservation_needed ? "to_book" : "idea",
      booking_url: opt.booking_url || "",
      estimated_cost: opt.estimated_cost,
      currency: opt.currency || getDefaultCurrency(),
      source_artifact_id: artifact.id,
      source_option_id: opt.id,
    });
  },
  async toggleApproval(artifactId, optionId, vote = "yes") {
    try {
      const res = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/artifacts/${encodeURIComponent(artifactId)}/approvals/toggle`, {
        method: "POST",
        body: JSON.stringify({ option_id: optionId, vote }),
      });
      const art = state.tripDetail.artifacts.find((a) => a.id === artifactId);
      if (art) {
        art.approvals = res.approvals;
        renderBoardPane();
      }
    } catch (err) {
      showToast(err.message);
    }
  },
  async addComment(artifactId, optionId, body) {
    try {
      const res = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/artifacts/${encodeURIComponent(artifactId)}/comments`, {
        method: "POST",
        body: JSON.stringify({ option_id: optionId, body }),
      });
      const art = state.tripDetail.artifacts.find((a) => a.id === artifactId);
      if (art && !art.comments.some((c) => c.id === res.comment.id)) {
        art.comments.push(res.comment);
        renderBoardPane();
      }
    } catch (err) {
      showToast(err.message);
    }
  },
  async deleteComment(artifactId, commentId) {
    try {
      await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/artifacts/${encodeURIComponent(artifactId)}/comments/${encodeURIComponent(commentId)}`, {
        method: "DELETE",
      });
      const art = state.tripDetail.artifacts.find((a) => a.id === artifactId);
      if (art) {
        art.comments = art.comments.filter((c) => c.id !== commentId);
        renderBoardPane();
      }
    } catch (err) {
      showToast(err.message);
    }
  },
  async deleteArtifact(artifactId) {
    const art = (state.tripDetail?.artifacts || []).find((a) => a.id === artifactId);
    const ok = await confirmAction({
      title: "Delete stage board?",
      body: `Delete "${art?.title || "this board"}" and all its comments and approvals? This cannot be undone.`,
      confirmLabel: "Delete board",
      danger: true,
    });
    if (!ok) return;
    try {
      await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/artifacts/${encodeURIComponent(artifactId)}`, {
        method: "DELETE",
      });
      state.tripDetail.artifacts = state.tripDetail.artifacts.filter((a) => a.id !== artifactId);
      if (state.activeArtifactId === artifactId) state.activeArtifactId = "";
      renderSidebarArtifacts();
      renderBoardPane();
      syncUrlHash({ replace: true });
      showToast(`Deleted "${art?.title || "board"}".`);
    } catch (err) {
      showToast(err.message);
    }
  },
  async deleteDecision(decisionId) {
    const dec = (state.tripDetail?.decisions || []).find((d) => d.id === decisionId);
    const ok = await confirmAction({
      title: "Remove saved decision?",
      body: `Unlock and remove "${dec?.title || "this saved decision"}" from the trip plan?`,
      confirmLabel: "Remove decision",
      danger: true,
    });
    if (!ok) return;
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/decisions/${encodeURIComponent(decisionId)}`, {
        method: "DELETE",
      });
      applyScheduleBundle(bundle);
      showToast("Decision removed.");
    } catch (err) {
      showToast(err.message);
    }
  },
  async toggleChecklistItem(artifact, groupId, itemId, checked) {
    try {
      const res = await apiJson(
        `/api/trips/${encodeURIComponent(state.activeTripId)}/artifacts/${encodeURIComponent(artifact.id)}/checklist-item`,
        {
          method: "PATCH",
          body: JSON.stringify({ group_id: groupId, item_id: itemId, checked: Boolean(checked) }),
        },
      );
      const idx = state.tripDetail.artifacts.findIndex((a) => a.id === artifact.id);
      if (idx >= 0) state.tripDetail.artifacts[idx] = res.artifact;
      renderBoardPane();
    } catch (err) {
      showToast(err.message);
    }
  },
  deleteChecklistItem(artifact, groupId, item) {
    if (!state.tripDetail || !state.activeTripId || !item) return;
    const tripId = state.activeTripId;
    const artIdx = state.tripDetail.artifacts.findIndex((a) => a.id === artifact.id);
    if (artIdx < 0) return;
    const prevData = structuredClone(state.tripDetail.artifacts[artIdx].data || {});
    const nextData = structuredClone(prevData);
    for (const grp of nextData.groups || []) {
      if (grp.id === groupId) {
        grp.items = (grp.items || []).filter((it) => it.id !== item.id);
      }
    }
    state.tripDetail.artifacts[artIdx].data = nextData;
    renderBoardPane();
    showToast(`Removed "${item.text || "checklist item"}"`, {
      tone: "warm",
      durationMs: 5000,
      onUndo() {
        const idx = state.tripDetail?.artifacts?.findIndex((a) => a.id === artifact.id) ?? -1;
        if (state.activeTripId === tripId && idx >= 0) {
          state.tripDetail.artifacts[idx].data = prevData;
          renderBoardPane();
        }
      },
      async onCommit({ keepalive = false } = {}) {
        const res = await apiJson(
          `/api/trips/${encodeURIComponent(tripId)}/artifacts/${encodeURIComponent(artifact.id)}`,
          { method: "PATCH", body: JSON.stringify({ data: nextData }), keepalive: Boolean(keepalive) },
        );
        if (!keepalive && state.activeTripId === tripId && state.tripDetail) {
          const idx = state.tripDetail.artifacts.findIndex((a) => a.id === artifact.id);
          if (idx >= 0) state.tripDetail.artifacts[idx] = res.artifact;
          renderBoardPane();
        }
      },
    });
  },
  deleteBoardOption(artifact, opt) {
    if (!state.tripDetail || !state.activeTripId || !opt) return;
    const tripId = state.activeTripId;
    const artIdx = state.tripDetail.artifacts.findIndex((a) => a.id === artifact.id);
    if (artIdx < 0) return;
    const prevData = structuredClone(state.tripDetail.artifacts[artIdx].data || {});
    const nextData = structuredClone(prevData);
    nextData.options = (nextData.options || []).filter((o) => o.id !== opt.id);
    state.tripDetail.artifacts[artIdx].data = nextData;
    renderBoardPane();
    const label = opt.name || opt.title || opt.route_label || "option";
    showToast(`Removed "${label}"`, {
      tone: "warm",
      durationMs: 5000,
      onUndo() {
        const idx = state.tripDetail?.artifacts?.findIndex((a) => a.id === artifact.id) ?? -1;
        if (state.activeTripId === tripId && idx >= 0) {
          state.tripDetail.artifacts[idx].data = prevData;
          renderBoardPane();
        }
      },
      async onCommit({ keepalive = false } = {}) {
        const res = await apiJson(
          `/api/trips/${encodeURIComponent(tripId)}/artifacts/${encodeURIComponent(artifact.id)}`,
          { method: "PATCH", body: JSON.stringify({ data: nextData }), keepalive: Boolean(keepalive) },
        );
        if (!keepalive && state.activeTripId === tripId && state.tripDetail) {
          const idx = state.tripDetail.artifacts.findIndex((a) => a.id === artifact.id);
          if (idx >= 0) state.tripDetail.artifacts[idx] = res.artifact;
          renderBoardPane();
        }
      },
    });
  },
  async reorderLegs(legIds) {
    if (!state.activeTripId || !Array.isArray(legIds) || !legIds.length) return;
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/legs/reorder`, {
        method: "POST",
        body: JSON.stringify({ leg_ids: legIds }),
      });
      applyScheduleBundle(bundle);
    } catch (err) {
      showToast(err.message);
    }
  },
  async applyProposal(artifactId, dayId, replaceUnbooked) {
    if (!state.activeTripId) return;
    if (replaceUnbooked) {
      const art = (state.tripDetail?.artifacts || []).find((a) => a.id === artifactId);
      const targetDays = (art?.data?.days || []).filter((d) => !dayId || d.id === dayId);
      const targetDates = new Set(targetDays.map((d) => String(d.day_date || "").trim()).filter(Boolean));
      const targetIndices = new Set(
        targetDays
          .filter((d) => !String(d.day_date || "").trim() && d.day_index !== null && d.day_index !== undefined)
          .map((d) => Number(d.day_index)),
      );
      const isAdmin = state.me?.user?.role === "admin";
      const myEmail = String(state.me?.user?.email || "").toLowerCase();
      const existingUnbooked = (state.tripDetail?.schedule_items || []).filter((it) => {
        if (it.booking_status === "booked") return false;
        if (!isAdmin && String(it.created_by_email || "").toLowerCase() !== myEmail) return false;
        const dDate = String(it.day_date || "").trim();
        if (dDate && targetDates.has(dDate)) return true;
        if (!dDate && it.day_index !== null && it.day_index !== undefined && targetIndices.has(Number(it.day_index))) {
          return true;
        }
        return false;
      });
      if (existingUnbooked.length > 0) {
        const ok = await confirmAction({
          title: "Replace unbooked schedule items?",
          body: `Applying this plan will replace ${existingUnbooked.length} unbooked item${existingUnbooked.length === 1 ? "" : "s"} on these days. Booked reservations will be kept.`,
          confirmLabel: "Replace unbooked & apply",
          cancelLabel: "Cancel",
        });
        if (!ok) return;
      }
    }
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/apply-proposal`, {
        method: "POST",
        body: JSON.stringify({
          artifact_id: artifactId,
          day_id: dayId,
          replace_unbooked: Boolean(replaceUnbooked),
        }),
      });
      applyScheduleBundle(bundle);
      state.activeStage = "schedule";
      state.scheduleSubTab = "timeline";
      renderStageBar();
      renderBoardPane();
      syncUrlHash({ replace: false });
      const added = Number(bundle.added_count || 0);
      const updated = Number(bundle.updated_count || 0);
      if (added > 0 && updated > 0) {
        showToast(`Added ${added} and updated ${updated} schedule item(s).`);
      } else if (added > 0) {
        showToast(`Added ${added} item(s) to schedule.`);
      } else if (updated > 0) {
        showToast(`Updated ${updated} schedule item(s).`);
      } else {
        showToast("Schedule is already up to date with this plan.");
      }
    } catch (err) {
      showToast(err.message);
    }
  },
  async shiftTripStartDate(startDate, shiftScheduleItems = false) {
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/legs/shift-dates`, {
        method: "POST",
        body: JSON.stringify({ start_date: startDate, shift_schedule_items: Boolean(shiftScheduleItems) }),
      });
      applyScheduleBundle(bundle);
      const shiftedCount = Number(bundle.shifted_items_count || 0);
      showToast(
        shiftedCount > 0
          ? `Updated trip leg dates and shifted ${shiftedCount} dated schedule item(s).`
          : "Updated trip leg dates.",
      );
    } catch (err) {
      showToast(err.message);
    }
  },
  async toggleScheduleApproval(itemId, vote = "yes") {
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/items/${encodeURIComponent(itemId)}/approvals/toggle`, {
        method: "POST",
        body: JSON.stringify({ vote }),
      });
      applyScheduleBundle(bundle);
    } catch (err) {
      showToast(err.message);
    }
  },
  async addScheduleComment(itemId, body) {
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/items/${encodeURIComponent(itemId)}/comments`, {
        method: "POST",
        body: JSON.stringify({ body }),
      });
      applyScheduleBundle(bundle);
    } catch (err) {
      showToast(err.message);
    }
  },
  async deleteScheduleComment(itemId, commentId) {
    try {
      const bundle = await apiJson(
        `/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/items/${encodeURIComponent(itemId)}/comments/${encodeURIComponent(commentId)}`,
        { method: "DELETE" },
      );
      applyScheduleBundle(bundle);
    } catch (err) {
      showToast(err.message);
    }
  },
  async reorderScheduleItems(itemIds) {
    if (!state.activeTripId || !Array.isArray(itemIds) || !itemIds.length) return;
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/reorder`, {
        method: "POST",
        body: JSON.stringify({ item_ids: itemIds }),
      });
      applyScheduleBundle(bundle);
    } catch (err) {
      showToast(err.message);
    }
  },
  deleteScheduleItem(itemOrId) {
    if (!state.tripDetail || !state.activeTripId) return;
    const itemId = typeof itemOrId === "string" ? itemOrId : itemOrId?.id;
    if (!itemId) return;
    const itemObj = typeof itemOrId === "object"
      ? itemOrId
      : (state.tripDetail.schedule_items || []).find((it) => it.id === itemId);
    const title = itemObj?.title || "schedule item";
    const tripId = state.activeTripId;

    const snapshot = {
      schedule_items: [...(state.tripDetail.schedule_items || [])],
      days: (state.tripDetail.days || []).map((d) => ({ ...d, items: [...(d.items || [])] })),
      ideas_pool: [...(state.tripDetail.ideas_pool || [])],
    };

    state.tripDetail.schedule_items = snapshot.schedule_items.filter((it) => it.id !== itemId);
    state.tripDetail.days = snapshot.days.map((d) => ({ ...d, items: d.items.filter((it) => it.id !== itemId) }));
    state.tripDetail.ideas_pool = snapshot.ideas_pool.filter((it) => it.id !== itemId);
    renderBoardPane();

    showToast(`Removed "${title}"`, {
      tone: "warm",
      durationMs: 5000,
      onUndo() {
        if (state.activeTripId === tripId && state.tripDetail) {
          state.tripDetail.schedule_items = snapshot.schedule_items;
          state.tripDetail.days = snapshot.days;
          state.tripDetail.ideas_pool = snapshot.ideas_pool;
          renderBoardPane();
        }
      },
      async onCommit({ keepalive = false } = {}) {
        const bundle = await apiJson(
          `/api/trips/${encodeURIComponent(tripId)}/schedule/items/${encodeURIComponent(itemId)}`,
          { method: "DELETE", keepalive: Boolean(keepalive) },
        );
        if (!keepalive && state.activeTripId === tripId) {
          applyScheduleBundle(bundle);
        }
      },
    });
  },
  async quickCreateScheduleItem(parsed) {
    if (!state.activeTripId || !parsed?.title) return false;
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/items`, {
        method: "POST",
        body: JSON.stringify({
          title: parsed.title,
          leg_id: parsed.leg_id || "",
          day_date: parsed.day_date || "",
          day_index: parsed.day_index ?? null,
          time_slot: parsed.time_slot || "anytime",
          start_time: parsed.start_time || "",
          end_time: parsed.end_time || "",
          category: parsed.category || "sight",
          booking_status: parsed.booking_status || "idea",
          location_name: parsed.location_name || "",
          confirmation_code: parsed.confirmation_code || "",
          estimated_cost: parsed.estimated_cost ?? null,
          currency: parsed.currency || getDefaultCurrency(),
        }),
      });
      applyScheduleBundle(bundle);
      const verb = parsed.booking_status === "booked" ? "Booked" : "Added";
      if (parsed.day_date) showToast(`${verb} "${parsed.title}" on ${formatPlainDate(parsed.day_date)}.`);
      else if (parsed.day_index !== null) showToast(`${verb} "${parsed.title}" on Day ${parsed.day_index}.`);
      else showToast(`Added "${parsed.title}" to Ideas Pool.`);
      return true;
    } catch (err) {
      showToast(err.message);
      return false;
    }
  },
  async moveScheduleItemToDay(item, targetVal, orderedIdsAfterMove = null, { timeSlot = "" } = {}) {
    await this.quickMoveScheduleItem(item, targetVal, { timeSlot });
    if (Array.isArray(orderedIdsAfterMove) && orderedIdsAfterMove.length > 1) {
      await this.reorderScheduleItems(orderedIdsAfterMove);
    }
  },
  async quickMoveScheduleItem(item, targetVal, { timeSlot = "" } = {}) {
    const body = {};
    if (targetVal === "pool") {
      body.clear_day = true;
    } else if (targetVal && targetVal.startsWith("date:")) {
      const [, dd, legId] = targetVal.split(":");
      body.day_date = dd;
      if (legId) body.leg_id = legId;
    } else if (targetVal && targetVal.startsWith("idx:")) {
      const [, idx, legId] = targetVal.split(":");
      body.day_date = "";
      body.day_index = Number(idx);
      if (legId) body.leg_id = legId;
    }
    if (timeSlot && ["morning", "afternoon", "evening", "dinner", "anytime"].includes(timeSlot)) {
      body.time_slot = timeSlot;
    }
    if (!Object.keys(body).length) return;
    try {
      const bundle = await apiJson(`/api/trips/${encodeURIComponent(state.activeTripId)}/schedule/items/${encodeURIComponent(item.id)}`, {
        method: "PATCH",
        body: JSON.stringify(body),
      });
      state.spreadSelectedItemId = "";
      applyScheduleBundle(bundle);
      if (targetVal === "pool") showToast(`Moved "${item.title}" to Ideas Pool.`);
      else if (body.day_date) showToast(`Moved "${item.title}" to ${formatPlainDate(body.day_date)}${timeSlot ? ` (${timeSlot})` : ""}.`);
      else if (body.day_index !== undefined) showToast(`Moved "${item.title}" to Day ${body.day_index}${timeSlot ? ` (${timeSlot})` : ""}.`);
      else if (timeSlot) showToast(`Moved "${item.title}" to ${timeSlot}.`);
    } catch (err) {
      showToast(err.message);
    }
  },
  async sendQuickPrompt(promptText, { artifact = null } = {}) {
    if (!state.activeTripId || !promptText?.trim()) return;
    if (appShell.classList.contains("board-expanded")) {
      setBoardExpanded(false);
    }
    setMobilePanel("chat");
    const viewCtx = artifact
      ? `Stage=${state.activeStage}, Open Board="${artifact.title}" (slug=${artifact.slug}, template=${artifact.template_type})`
      : getViewingContext();
    try {
      await consumeSsePost(`/api/trips/${encodeURIComponent(state.activeTripId)}/turns`, {
        prompt: promptText.trim(),
        attachments: [],
        stage_context: state.activeStage,
        viewing_context: viewCtx,
      });
    } catch (err) {
      showToast(err.message);
    }
  },
  suggestForDay(day) {
    const label = day.day_date ? `Day ${day.day_index} (${formatPlainDate(day.day_date)})` : `Day ${day.day_index}`;
    const stay = (day.stays || [])[0]?.title;
    if (appShell.classList.contains("board-expanded")) {
      setBoardExpanded(false);
    }
    promptInput.value = `Suggest 3–4 great exploratory ideas (sights, food, or neighborhood walks) for ${label} in ${day.leg_name || "this stop"}${stay ? ` near ${stay}` : ""}, factoring in what's already on our schedule.`;
    getComposerCtrl()?.resize();
    setMobilePanel("chat");
    focusIfFinePointer(promptInput);
  },
};

export function renderBoardPane() {
  const detail = state.tripDetail;
  if (!detail) return;
  const stageLabels = {
    destinations: "Stage 1 · Destinations",
    flights: "Stage 2 · Flights & Transit",
    accommodations: "Stage 3 · Accommodations",
    schedule: "Stage 4 · Schedule & Reservations",
  };
  boardPaneLabel.textContent = stageLabels[state.activeStage] || "Stage Workspace";
  const viewState = {
    stage: state.activeStage,
    user: state.me?.user,
    trip: detail.trip,
    legs: detail.legs || [],
    decisions: detail.decisions || [],
    artifacts: detail.artifacts || [],
    scheduleItems: detail.schedule_items || [],
    days: detail.days || [],
    ideasPool: detail.ideas_pool || [],
    costRollup: detail.cost_rollup || {},
    activeArtifactId: state.activeArtifactId,
    viewMode: state.viewMode,
    boardSort: state.boardSort,
    boardSortDir: state.boardSortDir,
    boardHideNo: state.boardHideNo,
    boardExpandedOptId: state.boardExpandedOptId,
    scheduleSubTab: state.scheduleSubTab,
    scheduleTimelineLayout: state.scheduleTimelineLayout,
    spreadSelectedItemId: state.spreadSelectedItemId,
    spreadActiveSnapDay: state.spreadActiveSnapDay,
    scheduleFilter: state.scheduleFilter,
    scheduleMobileFiltersOpen: state.scheduleMobileFiltersOpen,
    scheduleMapDay: state.scheduleMapDay,
    scheduleMapShowStays: state.scheduleMapShowStays,
    scheduleMapShowIdeas: state.scheduleMapShowIdeas,
    checklistHideChecked: state.checklistHideChecked,
  };
  preserveViewportState(boardPaneScroll, () => {
    if (state.activeStage === "schedule") {
      renderScheduleStage(boardContent, viewState, boardCallbacks);
    } else {
      renderStageBoard(boardContent, viewState, boardCallbacks);
    }
  });
}
