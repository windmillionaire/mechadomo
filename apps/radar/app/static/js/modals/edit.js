/* Radar — Edit Existing Place or Event Modal */

import { closeDialog, openDialog, showToast } from "toolbox-ui";
import { apiJson, ensureAllPlacesLoaded } from "../api.js";
import { $, populatePlaceLinkSelect, populateSelect, renderRatingPicker, setBtnLoading } from "../dom.js";
import { EVENT_CATEGORIES, PLACE_CATEGORIES, appHooks, state } from "../state.js";

let _activeEditLinkedPlace = null;

function _getLinkablePlaces() {
  if (Array.isArray(state.allPlaces)) return state.allPlaces;
  if (Array.isArray(state.gazetteerPlaces)) return state.gazetteerPlaces;
  return state.places || [];
}

function _refreshEditPlaceLinkSelect(selectedId = undefined) {
  populatePlaceLinkSelect($("edit-place-link-select"), _getLinkablePlaces(), {
    selectedId,
    linkedPlace: _activeEditLinkedPlace,
  });
}

function syncEditPlaceStatusMeta() {
  const isPlace = $("edit-entity-type").value !== "event";
  const status = $("edit-status-select").value || "want";
  const passWrap = $("edit-pass-reason-wrap");
  const lastWrap = $("edit-last-visited-wrap");
  const metaRow = $("edit-place-status-meta");
  if (!passWrap || !lastWrap || !metaRow) return;

  const showPass = isPlace && (status === "passed" || Boolean($("edit-pass-reason-input")?.value.trim()));
  const showLast = isPlace && (status === "visited" || Boolean($("edit-last-visited-input")?.value.trim()));
  passWrap.hidden = !showPass;
  lastWrap.hidden = !showLast;
  metaRow.hidden = !showPass && !showLast;
}

function syncEditEntityUi() {
  const kind = $("edit-entity-type").value === "event" ? "event" : "place";
  const isEvent = kind === "event";

  $("edit-name-label").textContent = isEvent ? "Event Title" : "Place Name";
  $("edit-event-venue-block").hidden = !isEvent;
  $("edit-event-dates-block").hidden = !isEvent;
  $("edit-place-extra-block").hidden = isEvent;

  const curCat = $("edit-category-select").value;
  populateSelect($("edit-category-select"), isEvent ? EVENT_CATEGORIES : PLACE_CATEGORIES, "", curCat);
  if (!$("edit-category-select").value) {
    $("edit-category-select").value = isEvent ? "Exhibit & Art" : "Restaurant";
  }

  const curStatus = $("edit-status-select").value;
  const stEl = $("edit-status-select");
  stEl.replaceChildren();
  const opts = isEvent
    ? [
        ["want", "Interested"],
        ["ticketed", "Going"],
        ["attended", "Attended"],
        ["missed", "Missed"],
        ["passed", "Passed"],
      ]
    : [
        ["want", "Want to Go"],
        ["visited", "Visited"],
        ["passed", "Passed"],
      ];
  for (const [val, lbl] of opts) {
    const o = document.createElement("option");
    o.value = val;
    o.textContent = lbl;
    stEl.append(o);
  }
  stEl.value = opts.some(([v]) => v === curStatus) ? curStatus : "want";

  if (isEvent) {
    _refreshEditPlaceLinkSelect();
  }

  syncEditPlaceStatusMeta();

  renderRatingPicker($("edit-rating-picker"), $("edit-rating").value, (next) => {
    $("edit-rating").value = next;
    syncEditEntityUi();
  });
}

export function openEditDialog({ editPlace = null, editEvent = null } = {}) {
  $("edit-form").reset();
  if (editPlace) {
    _activeEditLinkedPlace = null;
    $("edit-dialog-title").textContent = "Edit Place";
    $("edit-id").value = editPlace.id;
    $("edit-entity-type").value = "place";
    syncEditEntityUi();
    $("edit-name-input").value = editPlace.name || "";
    $("edit-category-select").value = editPlace.category || "Restaurant";
    $("edit-status-select").value = editPlace.status || "want";
    $("edit-city-input").value = editPlace.city || "";
    $("edit-area-input").value = editPlace.area || "";
    $("edit-neighborhood-input").value = editPlace.neighborhood || "";
    $("edit-address-input").value = editPlace.address || "";
    $("edit-price-select").value = editPlace.price_level || "";
    $("edit-website-input").value = editPlace.website_url || "";
    $("edit-maps-url-input").value = editPlace.google_maps_url || "";
    $("edit-google-place-id").value = editPlace.google_place_id || "";
    $("edit-lat").value = editPlace.lat ?? "";
    $("edit-lng").value = editPlace.lng ?? "";
    $("edit-business-status").value = editPlace.business_status || "unknown";
    $("edit-rating").value = editPlace.rating || "";
    if ($("edit-pass-reason-input")) $("edit-pass-reason-input").value = editPlace.pass_reason || "";
    if ($("edit-last-visited-input")) $("edit-last-visited-input").value = editPlace.last_visited_at || "";
    $("edit-tags-input").value = (editPlace.tags || []).join(", ");
    $("edit-rec-by-input").value = editPlace.recommended_by || "";
    $("edit-description-input").value = editPlace.description || "";
    $("edit-notes-input").value = editPlace.notes || "";
  } else if (editEvent) {
    _activeEditLinkedPlace = editEvent.place_id
      ? {
          id: editEvent.place_id,
          name: editEvent.linked_place?.name || editEvent.venue_name || "Linked saved place",
          neighborhood: editEvent.linked_place?.neighborhood || editEvent.neighborhood || "",
          city: editEvent.linked_place?.city || editEvent.city || "",
        }
      : null;
    $("edit-dialog-title").textContent = "Edit Event";
    $("edit-id").value = editEvent.id;
    $("edit-entity-type").value = "event";
    syncEditEntityUi();
    $("edit-name-input").value = editEvent.title || "";
    $("edit-category-select").value = editEvent.category || "Exhibit & Art";
    $("edit-status-select").value = editEvent.status || "want";
    $("edit-venue-input").value = editEvent.venue_name || "";
    _refreshEditPlaceLinkSelect(editEvent.place_id || "");
    $("edit-city-input").value = editEvent.city || "";
    $("edit-area-input").value = editEvent.area || "";
    $("edit-neighborhood-input").value = editEvent.neighborhood || "";
    $("edit-address-input").value = editEvent.address || "";
    $("edit-lat").value = editEvent.lat ?? "";
    $("edit-lng").value = editEvent.lng ?? "";
    $("edit-start-date").value = editEvent.start_date || "";
    $("edit-end-date").value = editEvent.end_date || "";
    $("edit-start-time").value = editEvent.start_time || "";
    $("edit-end-time").value = editEvent.end_time || "";
    $("edit-recurrence-input").value = editEvent.recurrence_note || "";
    $("edit-ticket-deadline").value = editEvent.ticket_deadline || "";
    $("edit-cost-input").value = editEvent.cost_note || "";
    $("edit-ticket-url").value = editEvent.ticket_url || "";
    $("edit-info-url").value = editEvent.info_url || "";
    $("edit-rating").value = editEvent.rating || "";
    $("edit-tags-input").value = (editEvent.tags || []).join(", ");
    $("edit-rec-by-input").value = editEvent.recommended_by || "";
    $("edit-description-input").value = editEvent.description || "";
    $("edit-notes-input").value = editEvent.notes || "";
  } else {
    return;
  }

  syncEditEntityUi();
  setBtnLoading($("edit-save-btn"), false);
  openDialog($("edit-dialog"), { initialFocus: $("edit-name-input") });

  if (editEvent && !Array.isArray(state.allPlaces)) {
    const targetEditId = editEvent.id;
    void ensureAllPlacesLoaded().then((places) => {
      if (
        $("edit-dialog")?.open &&
        $("edit-entity-type")?.value === "event" &&
        $("edit-id")?.value === targetEditId
      ) {
        populatePlaceLinkSelect($("edit-place-link-select"), places, {
          selectedId: $("edit-place-link-select").value,
          linkedPlace: _activeEditLinkedPlace,
        });
      }
    });
  }
}

export function initEditDialog() {
  $("edit-dialog")?.addEventListener("close", () => {
    _activeEditLinkedPlace = null;
  });

  $("edit-status-select")?.addEventListener("change", () => {
    syncEditPlaceStatusMeta();
  });

  $("edit-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("edit-id").value.trim();
    if (!editId) return;
    const kind = $("edit-entity-type").value === "event" ? "event" : "place";
    const name = $("edit-name-input").value.trim();
    if (!name) {
      $("edit-name-input").focus();
      return;
    }

    const saveBtn = $("edit-save-btn");
    setBtnLoading(saveBtn, true);

    const rawLat = $("edit-lat").value.trim();
    const rawLng = $("edit-lng").value.trim();
    const lat = rawLat !== "" ? Number(rawLat) : null;
    const lng = rawLng !== "" ? Number(rawLng) : null;

    try {
      if (kind === "place") {
        await apiJson(`/api/places/${encodeURIComponent(editId)}`, {
          method: "PATCH",
          body: JSON.stringify({
            name,
            category: $("edit-category-select").value,
            status: $("edit-status-select").value,
            city: $("edit-city-input").value.trim(),
            area: $("edit-area-input").value.trim(),
            neighborhood: $("edit-neighborhood-input").value.trim(),
            address: $("edit-address-input").value.trim(),
            lat: Number.isFinite(lat) ? lat : null,
            lng: Number.isFinite(lng) ? lng : null,
            google_place_id: $("edit-google-place-id").value.trim(),
            google_maps_url: $("edit-maps-url-input").value.trim(),
            website_url: $("edit-website-input").value.trim(),
            price_level: $("edit-price-select").value,
            business_status: $("edit-business-status").value || "unknown",
            rating: $("edit-rating").value,
            pass_reason: $("edit-pass-reason-input")?.value.trim() || "",
            last_visited_at: $("edit-last-visited-input")?.value || "",
            tags: $("edit-tags-input").value.trim(),
            recommended_by: $("edit-rec-by-input").value.trim(),
            description: $("edit-description-input").value.trim(),
            notes: $("edit-notes-input").value.trim(),
          }),
        });
      } else {
        await apiJson(`/api/events/${encodeURIComponent(editId)}`, {
          method: "PATCH",
          body: JSON.stringify({
            title: name,
            category: $("edit-category-select").value,
            status: $("edit-status-select").value,
            venue_name: $("edit-venue-input").value.trim(),
            place_id: $("edit-place-link-select").value,
            city: $("edit-city-input").value.trim(),
            area: $("edit-area-input").value.trim(),
            neighborhood: $("edit-neighborhood-input").value.trim(),
            address: $("edit-address-input").value.trim(),
            lat: Number.isFinite(lat) ? lat : null,
            lng: Number.isFinite(lng) ? lng : null,
            start_date: $("edit-start-date").value,
            end_date: $("edit-end-date").value,
            start_time: $("edit-start-time").value,
            end_time: $("edit-end-time").value,
            recurrence_note: $("edit-recurrence-input").value.trim(),
            ticket_deadline: $("edit-ticket-deadline").value,
            cost_note: $("edit-cost-input").value.trim(),
            ticket_url: $("edit-ticket-url").value.trim(),
            info_url: $("edit-info-url").value.trim(),
            rating: $("edit-rating").value,
            tags: $("edit-tags-input").value.trim(),
            recommended_by: $("edit-rec-by-input").value.trim(),
            description: $("edit-description-input").value.trim(),
            notes: $("edit-notes-input").value.trim(),
          }),
        });
      }
      closeDialog($("edit-dialog"));
      const tasks = [appHooks.refreshAllData()];
      if (kind === "place" && $("place-detail-dialog")?.open && state.activeDetailPlaceId === editId) {
        tasks.push(appHooks.openPlaceDetailDialog(editId));
      } else if (kind === "event" && $("event-detail-dialog")?.open && state.activeDetailEventId === editId) {
        tasks.push(appHooks.openEventDetailDialog(editId));
      }
      await Promise.all(tasks);
    } catch (err) {
      showToast(err.message || "Could not update item.", { tone: "danger" });
    } finally {
      setBtnLoading(saveBtn, false);
    }
  });
}
