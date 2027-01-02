/* Radar — Place Detail & Visit Log Modal */

import {
  closeDialog,
  confirmDialog,
  focusIfFinePointer,
  openDialog,
  openShareModal,
  safeHttpUrl,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { apiJson } from "../api.js";
import { formatEventDateLabel, formatPlainDate, localTodayIso } from "../dates.js";
import {
  $,
  formatLocationLabel,
  googleMapsFallbackUrl,
  renderRatingPicker,
  setBtnLoading,
} from "../dom.js";
import { appHooks, state } from "../state.js";

function renderPlaceDetail(place, linkedEvents) {
  $("place-detail-title").textContent = place.name;
  const lastVisitedLabel = place.last_visited_at
    ? `Last visited ${formatPlainDate(place.last_visited_at, { includeYear: true }) || place.last_visited_at}`
    : "";
  $("place-detail-sub").textContent = [place.category, place.price_level, formatLocationLabel(place), lastVisitedLabel]
    .filter(Boolean)
    .join(" · ");

  const meta = $("place-detail-meta");
  meta.replaceChildren();
  if (place.address) {
    const a = document.createElement("div");
    a.className = "muted tiny";
    a.textContent = place.address;
    meta.append(a);
  }
  if (place.business_status === "permanently_closed") {
    const w = document.createElement("div");
    w.className = "badge pill-danger";
    w.textContent = "Google Places reports this location as Permanently Closed.";
    meta.append(w);
  } else if (place.business_status === "temporarily_closed") {
    const w = document.createElement("div");
    w.className = "badge pill-warn";
    w.textContent = "Google Places reports this location as Temporarily Closed.";
    meta.append(w);
  }
  if (place.pass_reason) {
    const pr = document.createElement("div");
    pr.className = "badge badge-quiet place-pass-reason-badge";
    pr.textContent = `Pass reason: ${place.pass_reason}`;
    meta.append(pr);
  }
  if (place.description) {
    const d = document.createElement("p");
    d.className = "detail-description";
    d.textContent = place.description;
    meta.append(d);
  }
  if (place.tags?.length) {
    const tRow = document.createElement("div");
    tRow.className = "tb-chip-bar";
    for (const t of place.tags) {
      const b = document.createElement("span");
      b.className = "badge badge-quiet";
      b.textContent = t;
      tRow.append(b);
    }
    meta.append(tRow);
  }

  const links = $("place-detail-links");
  links.replaceChildren();
  const mapsUrl = safeHttpUrl(googleMapsFallbackUrl(place));
  if (mapsUrl) {
    const a = document.createElement("a");
    a.className = "detail-action-pill";
    a.href = mapsUrl;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    const sp = document.createElement("span");
    sp.textContent = "Google Maps";
    a.append(tbIcon("external", "sm"), sp);
    links.append(a);
  }
  const websiteUrl = safeHttpUrl(place.website_url);
  if (websiteUrl) {
    const a = document.createElement("a");
    a.className = "detail-action-pill";
    a.href = websiteUrl;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    const sp = document.createElement("span");
    sp.textContent = "Website";
    a.append(tbIcon("external", "sm"), sp);
    links.append(a);
  }
  if (place.recommended_by) {
    const rBtn = document.createElement("button");
    rBtn.type = "button";
    rBtn.className = "detail-action-pill";
    rBtn.setAttribute("aria-label", `Filter saved items recommended by ${place.recommended_by}`);
    const sp = document.createElement("span");
    sp.textContent = `Via ${place.recommended_by}`;
    rBtn.append(tbIcon("bookmark", "sm"), sp);
    rBtn.addEventListener("click", () => {
      closeDialog($("place-detail-dialog"));
      appHooks.filterByRecommendedSource(place.recommended_by, { preferredMode: "place" });
    });
    links.append(rBtn);
  }
  links.hidden = links.childElementCount === 0;

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#place-detail-status-row button")).forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.detailStatus === place.status));
  });

  renderRatingPicker($("place-detail-rating-row"), place.rating, async (nextRating) => {
    const patch = { rating: nextRating };
    if (nextRating && place.status === "want") patch.status = "visited";
    const res = await apiJson(`/api/places/${encodeURIComponent(place.id)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    });
    renderPlaceDetail(res.place, linkedEvents);
    await appHooks.refreshAllData();
  });

  // Inline Pass Reason editor (shown when status is "passed" or pass_reason is set)
  const passForm = $("place-pass-reason-form");
  const passInput = $("place-pass-reason-input");
  if (passForm && passInput) {
    const showPassForm = place.status === "passed" || Boolean(place.pass_reason);
    passForm.hidden = !showPassForm;
    passInput.value = place.pass_reason || "";
  }

  // Personal notes (collapsible + Add Notes / Edit Notes)
  const notesDisplay = $("place-notes-display");
  const notesForm = $("place-notes-form");
  const notesInput = $("place-notes-input");
  const notesToggleLabel = $("place-notes-toggle-label");
  const notesToggleIcon =
    $("place-notes-toggle-icon") || $("place-notes-toggle-btn")?.querySelector?.("tb-icon");
  notesForm.hidden = true;
  notesInput.value = place.notes || "";
  if (place.notes) {
    notesDisplay.textContent = place.notes;
    notesDisplay.hidden = false;
    notesToggleLabel.textContent = "Edit Notes";
    notesToggleIcon?.setAttribute("name", "edit");
  } else {
    notesDisplay.textContent = "";
    notesDisplay.hidden = true;
    notesToggleLabel.textContent = "Add Notes";
    notesToggleIcon?.setAttribute("name", "plus");
  }

  const evSec = $("place-detail-events-section");
  const evList = $("place-detail-events-list");
  evList.replaceChildren();
  if (linkedEvents.length) {
    evSec.hidden = false;
    for (const ev of linkedEvents) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "visit-row visit-row-btn";
      const txt = document.createElement("div");
      txt.className = "visit-row-copy";
      const st = document.createElement("strong");
      st.textContent = ev.title;
      const sm = document.createElement("div");
      sm.className = "muted tiny";
      sm.textContent = `${formatEventDateLabel(ev)} · ${ev.status}`;
      txt.append(st, sm);
      row.append(txt, tbIcon("chevron-right", "sm"));
      row.addEventListener("click", () => {
        closeDialog($("place-detail-dialog"));
        appHooks.openEventDetailDialog(ev.id);
      });
      evList.append(row);
    }
  } else {
    evSec.hidden = true;
  }

  const visits = place.visits || [];
  const visitCount = visits.length || place.visit_count || 0;
  const countBadge = $("place-detail-visit-count");
  const visitMetaParts = [];
  if (visitCount > 0) visitMetaParts.push(`${visitCount} visit${visitCount === 1 ? "" : "s"}`);
  if (place.last_visited_at) {
    const shortLast =
      formatPlainDate(place.last_visited_at, { includeYear: true, includeWeekday: false }) || place.last_visited_at;
    visitMetaParts.push(`Last ${shortLast}`);
  }
  countBadge.textContent = visitMetaParts.join(" · ");
  countBadge.hidden = visitMetaParts.length === 0;
  $("place-visit-form").hidden = true;
  $("visit-date-input").value = localTodayIso();
  $("visit-notes-input").value = "";

  const vList = $("place-visits-list");
  vList.replaceChildren();
  if (visits.length) {
    for (const v of visits) {
      const row = document.createElement("div");
      row.className = "visit-row";
      const left = document.createElement("div");
      const dt = document.createElement("strong");
      dt.textContent = formatPlainDate(v.visited_on, { includeYear: true }) || v.visited_on;
      left.append(dt);
      if (v.notes) {
        const nt = document.createElement("div");
        nt.className = "muted tiny";
        nt.textContent = v.notes;
        left.append(nt);
      }
      const del = document.createElement("button");
      del.type = "button";
      del.className = "btn-icon btn-icon-danger";
      del.setAttribute("aria-label", "Delete visit log entry");
      del.append(tbIcon("trash", "sm"));
      del.addEventListener("click", async () => {
        const res = await apiJson(
          `/api/places/${encodeURIComponent(place.id)}/visits/${encodeURIComponent(v.id)}`,
          { method: "DELETE" },
        );
        renderPlaceDetail(res.place, linkedEvents);
        await appHooks.refreshAllData();
      });
      row.append(left, del);
      vList.append(row);
    }
  }

  const shareBtn = $("place-detail-share-btn");
  if (shareBtn) {
    shareBtn.hidden = !state.capabilities?.share_enabled;
    shareBtn.onclick = () => {
      closeDialog($("place-detail-dialog"));
      void openShareModal({
        itemType: "place",
        itemId: place.id,
        itemTitle: place.name,
        itemSubtitle: [formatLocationLabel(place), place.price_level].filter(Boolean).join(" · "),
        apiFetch: apiJson,
      });
    };
  }

  $("place-detail-edit-btn").onclick = () => {
    appHooks.openEditDialog({ editPlace: place });
  };
  $("place-detail-delete-btn").onclick = async () => {
    const ok = await confirmDialog({
      title: "Delete place",
      message: `Remove "${place.name}" and its visit log from Radar?`,
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    await apiJson(`/api/places/${encodeURIComponent(place.id)}`, { method: "DELETE" });
    closeDialog($("place-detail-dialog"));
    await appHooks.refreshAllData();
  };
}

export async function openPlaceDetailDialog(placeId) {
  state.activeDetailPlaceId = placeId;
  try {
    const res = await apiJson(`/api/places/${encodeURIComponent(placeId)}`);
    renderPlaceDetail(res.place, res.events || []);
    openDialog($("place-detail-dialog"));
  } catch (err) {
    showToast(err.message || "Could not load place details.", { tone: "danger" });
  }
}

export function initPlaceDetailDialog() {
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#place-detail-status-row button")).forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!state.activeDetailPlaceId) return;
      const nextStatus = btn.dataset.detailStatus;
      await apiJson(`/api/places/${encodeURIComponent(state.activeDetailPlaceId)}`, {
        method: "PATCH",
        body: JSON.stringify({ status: nextStatus }),
      });
      const detail = await apiJson(`/api/places/${encodeURIComponent(state.activeDetailPlaceId)}`);
      renderPlaceDetail(detail.place, detail.events || []);
      if (nextStatus === "passed" && $("place-pass-reason-input")) {
        focusIfFinePointer($("place-pass-reason-input"));
      }
      await appHooks.refreshAllData();
    });
  });

  $("place-pass-reason-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.activeDetailPlaceId) return;
    try {
      await apiJson(`/api/places/${encodeURIComponent(state.activeDetailPlaceId)}`, {
        method: "PATCH",
        body: JSON.stringify({ pass_reason: $("place-pass-reason-input").value.trim() }),
      });
      const detail = await apiJson(`/api/places/${encodeURIComponent(state.activeDetailPlaceId)}`);
      renderPlaceDetail(detail.place, detail.events || []);
      await appHooks.refreshAllData();
    } catch (err) {
      showToast(err?.message || "Could not save pass reason.", { tone: "danger" });
    }
  });

  $("place-detail-verify-btn").addEventListener("click", async () => {
    if (!state.activeDetailPlaceId) return;
    const btn = $("place-detail-verify-btn");
    setBtnLoading(btn, true);
    try {
      const res = await apiJson(`/api/places/${encodeURIComponent(state.activeDetailPlaceId)}/verify`, {
        method: "POST",
      });
      const detail = await apiJson(`/api/places/${encodeURIComponent(state.activeDetailPlaceId)}`);
      renderPlaceDetail(detail.place, detail.events || []);
      if (res.warning) {
        showToast(res.warning, { tone: "warm" });
      } else if (!res.verified) {
        showToast("Could not verify location.", { tone: "warm" });
      }
      await appHooks.refreshAllData();
    } catch (err) {
      showToast(err.message || "Refresh failed.", { tone: "danger" });
    } finally {
      setBtnLoading(btn, false);
    }
  });

  $("place-notes-toggle-btn").addEventListener("click", () => {
    const form = $("place-notes-form");
    const open = form.hidden;
    form.hidden = !open;
    if (open) focusIfFinePointer($("place-notes-input"));
  });
  $("place-notes-cancel-btn").addEventListener("click", () => {
    $("place-notes-form").hidden = true;
  });
  $("place-notes-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.activeDetailPlaceId) return;
    await apiJson(`/api/places/${encodeURIComponent(state.activeDetailPlaceId)}`, {
      method: "PATCH",
      body: JSON.stringify({ notes: $("place-notes-input").value.trim() }),
    });
    const detail = await apiJson(`/api/places/${encodeURIComponent(state.activeDetailPlaceId)}`);
    renderPlaceDetail(detail.place, detail.events || []);
    await appHooks.refreshAllData();
  });

  $("visit-toggle-btn").addEventListener("click", () => {
    const form = $("place-visit-form");
    const open = form.hidden;
    form.hidden = !open;
    if (open) {
      $("visit-date-input").value = localTodayIso();
      $("visit-notes-input").value = "";
      focusIfFinePointer($("visit-date-input"));
    }
  });
  $("visit-cancel-btn").addEventListener("click", () => {
    $("place-visit-form").hidden = true;
  });

  $("place-visit-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.activeDetailPlaceId) return;
    await apiJson(`/api/places/${encodeURIComponent(state.activeDetailPlaceId)}/visits`, {
      method: "POST",
      body: JSON.stringify({
        visited_on: $("visit-date-input").value || localTodayIso(),
        notes: $("visit-notes-input").value.trim(),
      }),
    });
    const detail = await apiJson(`/api/places/${encodeURIComponent(state.activeDetailPlaceId)}`);
    renderPlaceDetail(detail.place, detail.events || []);
    await appHooks.refreshAllData();
  });
}
