/* Radar — Event Details Modal (with Walkable Saved-Place Outing Pairing) */

import {
  closeDialog,
  confirmDialog,
  createQueryEpoch,
  focusIfFinePointer,
  openDialog,
  openShareModal,
  scrollIntoViewSafe,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { apiJson } from "../api.js";
import { formatEventDateLabel, getEventDeadlineInfo } from "../dates.js";
import {
  $,
  estimateWalkMinutes,
  formatLocationLabel,
  renderRatingPicker,
  safeExternalEventUrl,
} from "../dom.js";
import { ARCHIVE_EVENT_STATUSES, appHooks, state } from "../state.js";

const WALKABLE_MAX_FETCH_MILES = 0.65;
const _walkableEpoch = createQueryEpoch();

let _walkableAll = [];
let _walkableFilter = "all"; // "all" | "want" | "visited"
let _walkableMaxMiles = 0.65;
let _walkableLoading = false;

export function filterWalkablePlaces(places, { filter = "all", maxMiles = 0.65, excludePlaceId = "" } = {}) {
  return (places || []).filter((p) => {
    if (!p) return false;
    if (excludePlaceId && p.id === excludePlaceId) return false;
    if (p.status === "passed" || p.business_status === "permanently_closed") return false;
    if (typeof p.distance_miles === "number" && p.distance_miles > maxMiles) return false;
    if (filter === "want") return p.status === "want";
    if (filter === "visited") {
      return p.status === "visited" && (!p.rating || p.rating === "Great" || p.rating === "Good");
    }
    return true;
  });
}

function renderWalkablePlaces() {
  const list = $("event-walkable-list");
  const countEl = $("event-walkable-count");
  if (!list || !countEl) return;

  list.replaceChildren();
  if (_walkableLoading) {
    countEl.textContent = "Checking nearby spots...";
    const sk = document.createElement("div");
    sk.className = "muted tiny";
    sk.textContent = "Looking up saved places within walking distance...";
    list.append(sk);
    return;
  }

  const items = filterWalkablePlaces(_walkableAll, {
    filter: _walkableFilter,
    maxMiles: _walkableMaxMiles,
  });
  const radiusLabel = _walkableMaxMiles <= 0.35 ? "0.35 mi" : "0.65 mi";
  countEl.textContent = `${items.length} spot${items.length === 1 ? "" : "s"} within ${radiusLabel}`;

  if (!items.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state walkable-empty";
    empty.textContent =
      _walkableFilter === "all"
        ? `No saved places within ${_walkableMaxMiles <= 0.35 ? "7" : "12"} min walk.`
        : "No matching saved places in this walk radius.";
    list.append(empty);
    return;
  }

  for (const p of items.slice(0, 12)) {
    const row = document.createElement("article");
    row.className = "pair-row";

    const walk = document.createElement("div");
    walk.className = "walk-pill num";
    const mins = estimateWalkMinutes(p.distance_miles);
    const strong = document.createElement("strong");
    strong.textContent = mins !== null ? `${mins} min` : "Near";
    const subMi = document.createElement("span");
    subMi.textContent = typeof p.distance_miles === "number" ? `${p.distance_miles.toFixed(2)} mi` : "";
    walk.append(strong, subMi);

    const info = document.createElement("div");
    info.className = "pair-info";

    const top = document.createElement("div");
    top.className = "pair-name-row";
    const nameEl = document.createElement("span");
    nameEl.className = "pair-name";
    nameEl.textContent = p.name;
    const badge = document.createElement("span");
    if (p.rating === "Great") {
      badge.className = "badge pill-ok";
      badge.textContent = "Great";
    } else if (p.status === "visited") {
      badge.className = "badge badge-quiet";
      badge.textContent = p.rating || "Visited";
    } else {
      badge.className = "badge pill-accent";
      badge.textContent = "Want to Go";
    }
    top.append(nameEl, badge);

    const sub = document.createElement("div");
    sub.className = "pair-sub";
    sub.textContent = [p.category, p.price_level, p.neighborhood].filter(Boolean).join(" · ");
    info.append(top, sub);

    const blurb = p.notes || p.description;
    if (blurb) {
      const note = document.createElement("div");
      note.className = "pair-note";
      note.textContent = blurb.length > 120 ? `${blurb.slice(0, 118)}...` : blurb;
      info.append(note);
    }

    const actions = document.createElement("div");
    actions.className = "pair-actions";
    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "btn btn-ghost btn-sm";
    const oSp = document.createElement("span");
    oSp.textContent = "Open Place";
    openBtn.append(oSp);
    openBtn.addEventListener("click", () => {
      closeDialog($("event-detail-dialog"));
      appHooks.openPlaceDetailDialog(p.id);
    });
    actions.append(openBtn);

    row.append(walk, info, actions);
    list.append(row);
  }
}

async function loadWalkablePlacesForEvent(ev) {
  const sec = $("event-detail-walkable-section");
  if (!sec) return;
  const hasCoords =
    typeof ev?.lat === "number" &&
    typeof ev?.lng === "number" &&
    !Number.isNaN(ev.lat) &&
    !Number.isNaN(ev.lng);
  if (!hasCoords) {
    _walkableEpoch.abort();
    _walkableAll = [];
    sec.hidden = true;
    return;
  }

  sec.hidden = false;
  _walkableLoading = true;
  renderWalkablePlaces();

  const token = _walkableEpoch.next();
  try {
    const params = new URLSearchParams({
      status: "all",
      lat: String(ev.lat),
      lng: String(ev.lng),
      radius_miles: String(WALKABLE_MAX_FETCH_MILES),
    });
    const res = await apiJson(`/api/places?${params.toString()}`, { signal: token.signal });
    if (!token.isCurrent()) return;
    _walkableAll = filterWalkablePlaces(res.places || [], {
      filter: "all",
      maxMiles: WALKABLE_MAX_FETCH_MILES,
      excludePlaceId: ev.place_id || "",
    });
    _walkableLoading = false;
    renderWalkablePlaces();
  } catch {
    if (!token.isCurrent()) return;
    _walkableAll = [];
    _walkableLoading = false;
    renderWalkablePlaces();
  }
}

function renderEventDetail(ev, { fetchWalkable = false } = {}) {
  $("event-detail-title").textContent = ev.title;
  $("event-detail-sub").textContent = [ev.is_ongoing ? "Ongoing" : "", formatEventDateLabel(ev), ev.category]
    .filter(Boolean)
    .join(" · ");

  const meta = $("event-detail-meta");
  meta.replaceChildren();

  const venueLoc = [ev.venue_name, formatLocationLabel(ev)].filter(Boolean).join(" — ");
  if (ev.linked_place) {
    const vDiv = document.createElement("div");
    vDiv.className = "muted tiny";
    vDiv.textContent = [ev.linked_place.name, formatLocationLabel(ev)].filter(Boolean).join(" · ");
    meta.append(vDiv);
  } else if (venueLoc) {
    const vDiv = document.createElement("div");
    vDiv.className = "muted tiny";
    vDiv.textContent = venueLoc;
    meta.append(vDiv);
  }

  if (ev.address) {
    const a = document.createElement("div");
    a.className = "muted tiny";
    a.textContent = ev.address;
    meta.append(a);
  }
  if (ev.cost_note) {
    const c = document.createElement("div");
    c.className = "muted tiny";
    c.textContent = `Cost: ${ev.cost_note}`;
    meta.append(c);
  }
  const deadline = getEventDeadlineInfo(ev);
  if (deadline) {
    const d = document.createElement("div");
    d.className = !deadline.isWant
      ? "badge badge-quiet"
      : deadline.urgent
        ? "badge pill-danger"
        : "badge pill-warn";
    d.textContent = deadline.label;
    meta.append(d);
  }
  if (ev.description) {
    const desc = document.createElement("p");
    desc.className = "detail-description";
    desc.textContent = ev.description;
    meta.append(desc);
  }
  if (ev.tags?.length) {
    const tRow = document.createElement("div");
    tRow.className = "tb-chip-bar";
    for (const t of ev.tags) {
      const b = document.createElement("span");
      b.className = "badge badge-quiet";
      b.textContent = t;
      tRow.append(b);
    }
    meta.append(tRow);
  }

  const links = $("event-detail-links");
  links.replaceChildren();
  if (ev.linked_place) {
    const vpBtn = document.createElement("button");
    vpBtn.type = "button";
    vpBtn.className = "detail-action-pill";
    const sp = document.createElement("span");
    sp.textContent = ev.linked_place.name;
    vpBtn.append(tbIcon("pin", "sm"), sp);
    vpBtn.addEventListener("click", () => {
      closeDialog($("event-detail-dialog"));
      appHooks.openPlaceDetailDialog(ev.linked_place.id);
    });
    links.append(vpBtn);
  }
  const ticketUrl = safeExternalEventUrl(ev.ticket_url);
  const infoUrl = safeExternalEventUrl(ev.info_url);
  if (ticketUrl) {
    const a = document.createElement("a");
    a.className = "detail-action-pill";
    a.href = ticketUrl;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    const sp = document.createElement("span");
    sp.textContent = "Tickets";
    a.append(tbIcon("external", "sm"), sp);
    links.append(a);
  }
  if (infoUrl && infoUrl !== ticketUrl) {
    const a = document.createElement("a");
    a.className = "detail-action-pill";
    a.href = infoUrl;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    const sp = document.createElement("span");
    sp.textContent = "Event Info";
    a.append(tbIcon("external", "sm"), sp);
    links.append(a);
  }
  if (ev.venue_name && !ev.place_id) {
    const svBtn = document.createElement("button");
    svBtn.type = "button";
    svBtn.className = "detail-action-pill";
    const sp = document.createElement("span");
    sp.textContent = "Save Venue to Places";
    svBtn.append(tbIcon("plus", "sm"), sp);
    svBtn.addEventListener("click", async () => {
      try {
        const res = await apiJson(`/api/events/${encodeURIComponent(ev.id)}/save-venue`, { method: "POST" });
        if (res.event) renderEventDetail(res.event, { fetchWalkable: true });
        await appHooks.refreshAllData();
      } catch (err) {
        showToast(err.message || "Could not save venue.", { tone: "danger" });
      }
    });
    links.append(svBtn);
  }
  if (ev.recommended_by) {
    const rBtn = document.createElement("button");
    rBtn.type = "button";
    rBtn.className = "detail-action-pill";
    rBtn.setAttribute("aria-label", `Filter saved items recommended by ${ev.recommended_by}`);
    const sp = document.createElement("span");
    sp.textContent = `Via ${ev.recommended_by}`;
    rBtn.append(tbIcon("bookmark", "sm"), sp);
    rBtn.addEventListener("click", () => {
      closeDialog($("event-detail-dialog"));
      appHooks.filterByRecommendedSource(ev.recommended_by, { preferredMode: "event" });
    });
    links.append(rBtn);
  }
  links.hidden = links.childElementCount === 0;

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#event-detail-status-row button")).forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.eventDetailStatus === ev.status));
  });

  renderRatingPicker($("event-detail-rating-row"), ev.rating, async (nextRating) => {
    const patch = { rating: nextRating };
    if (nextRating && (ev.status === "want" || ev.status === "ticketed")) patch.status = "attended";
    const res = await apiJson(`/api/events/${encodeURIComponent(ev.id)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    });
    renderEventDetail(res.event);
    await appHooks.refreshAllData();
  });

  const notesDisplay = $("event-notes-display");
  const notesForm = $("event-notes-form");
  const notesInput = $("event-notes-input");
  const notesToggleLabel = $("event-notes-toggle-label");
  const notesToggleIcon =
    $("event-notes-toggle-icon") || $("event-notes-toggle-btn")?.querySelector?.("tb-icon");
  notesForm.hidden = true;
  notesInput.value = ev.notes || "";
  if (ev.notes) {
    notesDisplay.textContent = ev.notes;
    notesDisplay.hidden = false;
    notesToggleLabel.textContent = "Edit Notes";
    notesToggleIcon?.setAttribute("name", "edit");
  } else {
    notesDisplay.textContent = "";
    notesDisplay.hidden = true;
    notesToggleLabel.textContent = "Add Notes";
    notesToggleIcon?.setAttribute("name", "plus");
  }

  const shareBtn = $("event-detail-share-btn");
  if (shareBtn) {
    shareBtn.hidden = !state.capabilities?.share_enabled;
    shareBtn.onclick = () => {
      closeDialog($("event-detail-dialog"));
      void openShareModal({
        itemType: "event",
        itemId: ev.id,
        itemTitle: ev.title,
        itemSubtitle: [formatEventDateLabel(ev), ev.venue_name || formatLocationLabel(ev)]
          .filter(Boolean)
          .join(" · "),
        apiFetch: apiJson,
      });
    };
  }

  $("event-detail-edit-btn").onclick = () => {
    appHooks.openEditDialog({ editEvent: ev });
  };
  $("event-detail-delete-btn").onclick = async () => {
    const ok = await confirmDialog({
      title: "Delete event",
      message: `Remove "${ev.title}" from Radar?`,
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    await apiJson(`/api/events/${encodeURIComponent(ev.id)}`, { method: "DELETE" });
    closeDialog($("event-detail-dialog"));
    await appHooks.refreshAllData();
  };

  if (fetchWalkable) {
    void loadWalkablePlacesForEvent(ev);
  }
}

export async function openEventDetailDialog(eventId, { scrollToWalkable = false } = {}) {
  state.activeDetailEventId = eventId;
  _walkableFilter = "all";
  _walkableMaxMiles = WALKABLE_MAX_FETCH_MILES;
  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#event-walkable-status-filters button")
  ).forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.walkFilter === "all"));
  });
  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#event-walkable-radius-toggle button")
  ).forEach((b) => {
    b.setAttribute("aria-pressed", String(Number(b.dataset.walkMax) === WALKABLE_MAX_FETCH_MILES));
  });

  try {
    const res = await apiJson(`/api/events/${encodeURIComponent(eventId)}`);
    renderEventDetail(res.event, { fetchWalkable: true });
    openDialog($("event-detail-dialog"));
    if (scrollToWalkable) {
      const sec = $("event-detail-walkable-section");
      if (sec && !sec.hidden) {
        requestAnimationFrame(() => scrollIntoViewSafe(sec, { block: "start" }));
      }
    }
  } catch (err) {
    showToast(err.message || "Could not load event details.", { tone: "danger" });
  }
}

export function initEventDetailDialog() {
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#event-detail-status-row button")).forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!state.activeDetailEventId) return;
      const nextStatus = btn.dataset.eventDetailStatus;
      /** @type {Record<string, any>} */
      const patch = { status: nextStatus };
      if (ARCHIVE_EVENT_STATUSES.has(nextStatus)) {
        patch.wrapup_dismissed = true;
      }
      const res = await apiJson(`/api/events/${encodeURIComponent(state.activeDetailEventId)}`, {
        method: "PATCH",
        body: JSON.stringify(patch),
      });
      renderEventDetail(res.event);
      await appHooks.refreshAllData();
    });
  });

  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#event-walkable-status-filters button")
  ).forEach((btn) => {
    btn.addEventListener("click", () => {
      _walkableFilter = btn.dataset.walkFilter || "all";
      document.querySelectorAll("#event-walkable-status-filters button").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
      renderWalkablePlaces();
    });
  });

  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#event-walkable-radius-toggle button")
  ).forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = Number(btn.dataset.walkMax);
      _walkableMaxMiles = Number.isFinite(next) && next > 0 ? next : WALKABLE_MAX_FETCH_MILES;
      document.querySelectorAll("#event-walkable-radius-toggle button").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
      renderWalkablePlaces();
    });
  });

  $("event-detail-dialog")?.addEventListener("close", () => {
    _walkableEpoch.abort();
  });

  $("event-notes-toggle-btn").addEventListener("click", () => {
    const form = $("event-notes-form");
    const open = form.hidden;
    form.hidden = !open;
    if (open) focusIfFinePointer($("event-notes-input"));
  });
  $("event-notes-cancel-btn").addEventListener("click", () => {
    $("event-notes-form").hidden = true;
  });
  $("event-notes-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.activeDetailEventId) return;
    const res = await apiJson(`/api/events/${encodeURIComponent(state.activeDetailEventId)}`, {
      method: "PATCH",
      body: JSON.stringify({ notes: $("event-notes-input").value.trim() }),
    });
    renderEventDetail(res.event);
    await appHooks.refreshAllData();
  });
}
