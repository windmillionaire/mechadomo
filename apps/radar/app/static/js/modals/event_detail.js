/* Radar — Event Details Modal */

import {
  closeDialog,
  confirmDialog,
  focusIfFinePointer,
  openDialog,
  openShareModal,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { apiJson } from "../api.js";
import { formatEventDateLabel, formatPlainDate } from "../dates.js";
import {
  $,
  formatLocationLabel,
  renderRatingPicker,
  safeExternalEventUrl,
} from "../dom.js";
import { appHooks, state } from "../state.js";

function renderEventDetail(ev) {
  $("event-detail-title").textContent = ev.title;
  $("event-detail-sub").textContent = [ev.is_ongoing ? "Ongoing" : "", formatEventDateLabel(ev), ev.category]
    .filter(Boolean)
    .join(" · ");

  const meta = $("event-detail-meta");
  meta.replaceChildren();

  const venueLoc = [ev.venue_name, formatLocationLabel(ev)].filter(Boolean).join(" — ");
  if (ev.linked_place) {
    const vRow = document.createElement("div");
    vRow.className = "shelf-item-meta";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "inline-icon-link inline-link-btn";
    const sp = document.createElement("span");
    sp.textContent = ev.linked_place.name;
    btn.append(tbIcon("pin", "sm"), sp);
    btn.addEventListener("click", () => {
      closeDialog($("event-detail-dialog"));
      appHooks.openPlaceDetailDialog(ev.linked_place.id);
    });
    vRow.append(btn);
    const locRest = formatLocationLabel(ev);
    if (locRest) {
      const rest = document.createElement("span");
      rest.textContent = `· ${locRest}`;
      vRow.append(rest);
    }
    meta.append(vRow);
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
  if (ev.ticket_deadline && !ev.is_past) {
    const d = document.createElement("div");
    d.className = "badge pill-warn";
    d.textContent = `RSVP by ${formatPlainDate(ev.ticket_deadline)}`;
    meta.append(d);
  }
  if (ev.description) {
    const desc = document.createElement("p");
    desc.className = "detail-description";
    desc.textContent = ev.description;
    meta.append(desc);
  }
  if (ev.recommended_by) {
    const r = document.createElement("div");
    r.className = "muted tiny";
    r.textContent = `Recommended by: ${ev.recommended_by}`;
    meta.append(r);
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
  const ticketUrl = safeExternalEventUrl(ev.ticket_url);
  const infoUrl = safeExternalEventUrl(ev.info_url);
  if (ticketUrl) {
    const a = document.createElement("a");
    a.className = "inline-icon-link";
    a.href = ticketUrl;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    const sp = document.createElement("span");
    sp.textContent = "Tickets";
    a.append(sp, tbIcon("external", "sm"));
    links.append(a);
  }
  if (infoUrl && infoUrl !== ticketUrl) {
    const a = document.createElement("a");
    a.className = "inline-icon-link";
    a.href = infoUrl;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    const sp = document.createElement("span");
    sp.textContent = "Event Info";
    a.append(sp, tbIcon("external", "sm"));
    links.append(a);
  }
  if (ev.venue_name && !ev.place_id) {
    const svBtn = document.createElement("button");
    svBtn.type = "button";
    svBtn.className = "inline-icon-link inline-link-btn";
    const sp = document.createElement("span");
    sp.textContent = "Save Venue to Places";
    svBtn.append(tbIcon("plus", "sm"), sp);
    svBtn.addEventListener("click", async () => {
      try {
        const res = await apiJson(`/api/events/${encodeURIComponent(ev.id)}/save-venue`, { method: "POST" });
        if (res.event) renderEventDetail(res.event);
        await appHooks.refreshAllData();
      } catch (err) {
        showToast(err.message || "Could not save venue.", { tone: "danger" });
      }
    });
    links.append(svBtn);
  }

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
  notesForm.hidden = true;
  notesInput.value = ev.notes || "";
  if (ev.notes) {
    notesDisplay.textContent = ev.notes;
    notesDisplay.hidden = false;
    notesToggleLabel.textContent = "Edit Notes";
  } else {
    notesDisplay.textContent = "";
    notesDisplay.hidden = true;
    notesToggleLabel.textContent = "Add Notes";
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
    closeDialog($("event-detail-dialog"));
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
    showToast(`Deleted "${ev.title}".`, { tone: "accent" });
    await appHooks.refreshAllData();
  };
}

export async function openEventDetailDialog(eventId) {
  state.activeDetailEventId = eventId;
  try {
    const res = await apiJson(`/api/events/${encodeURIComponent(eventId)}`);
    renderEventDetail(res.event);
    openDialog($("event-detail-dialog"));
  } catch (err) {
    showToast(err.message || "Could not load event details.", { tone: "danger" });
  }
}

export function initEventDetailDialog() {
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#event-detail-status-row button")).forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!state.activeDetailEventId) return;
      const nextStatus = btn.dataset.eventDetailStatus;
      const res = await apiJson(`/api/events/${encodeURIComponent(state.activeDetailEventId)}`, {
        method: "PATCH",
        body: JSON.stringify({ status: nextStatus }),
      });
      renderEventDetail(res.event);
      await appHooks.refreshAllData();
    });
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
