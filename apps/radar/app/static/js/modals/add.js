/* Radar — Single `+` Add to Radar Modal (Multimodal Autofill + Mobile My Location Chooser) */

import {
  closeDialog,
  focusIfFinePointer,
  getTimezoneHeaders,
  openDialog,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { apiJson } from "../api.js";
import {
  $,
  createRatingBtn,
  formatDistanceShort,
  formatLocationLabel,
  isAcceptedAttachment,
  setBtnLoading,
} from "../dom.js";
import { RATING_TIERS, appHooks, state } from "../state.js";

let _addFile = null;
let _addAbort = null;

function setAddStatus(message, { tone = "ok" } = {}) {
  const el = $("add-status");
  if (!el) return;
  if (!message) {
    el.hidden = true;
    el.textContent = "";
    return;
  }
  el.dataset.tone = tone;
  el.textContent = String(message);
  el.hidden = false;
}

function renderAddChip() {
  const slot = $("add-chip-slot");
  if (!slot) return;
  slot.replaceChildren();
  if (!_addFile) {
    slot.hidden = true;
    return;
  }
  const chip = document.createElement("span");
  chip.className = "autofill-preview-chip";
  const nameSpan = document.createElement("span");
  nameSpan.className = "truncate";
  const kb = Math.max(1, Math.round((_addFile.size || 0) / 1024));
  nameSpan.textContent = `${_addFile.name || "attachment"} (${kb} KB)`;

  const removeBtn = document.createElement("button");
  removeBtn.type = "button";
  removeBtn.className = "btn-chip-close btn-icon-danger";
  removeBtn.setAttribute("aria-label", `Remove ${_addFile.name || "attachment"}`);
  removeBtn.append(tbIcon("close", "sm"));
  removeBtn.addEventListener("click", () => clearAddAttachment());

  chip.append(nameSpan, removeBtn);
  slot.append(chip);
  slot.hidden = false;
}

function setAddAttachment(file) {
  if (!file) return;
  if (!isAcceptedAttachment(file)) {
    setAddStatus("Unsupported file type. Use PNG, JPEG, WebP, GIF, HEIC, or PDF.", { tone: "danger" });
    return;
  }
  _addFile = file;
  renderAddChip();
  setAddStatus("");
}

function clearAddAttachment() {
  _addFile = null;
  const fi = $("add-file");
  if (fi) fi.value = "";
  renderAddChip();
}

function renderAddRatingButtons(container, selectedRating, onSelect) {
  container.replaceChildren();
  for (const tier of RATING_TIERS) {
    const btn = createRatingBtn(tier, {
      className: "shelf-rating-chip",
      pressed: selectedRating === tier.value,
    });
    btn.addEventListener("click", () => onSelect(selectedRating === tier.value ? "" : tier.value));
    container.append(btn);
  }
}

function syncAddDialogUi() {
  const source = $("add-source-input").value === "location" ? "location" : "autofill";
  const kindHint = $("add-kind-input").value || "auto";
  const effectiveKind = kindHint === "auto" ? state.mode : kindHint;
  const status = $("add-status-input").value || "want";
  const rating = $("add-rating-input").value || "";
  const isEvent = effectiveKind === "event";
  const isLocation = source === "location";

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#add-source-toggle button")).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.addSource === source));
  });
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#add-kind-toggle button")).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.addKind === kindHint));
  });
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#add-status-toggle button")).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.addStatus === status));
  });

  $("add-autofill-pane").hidden = isLocation;
  $("add-location-pane").hidden = !isLocation;
  $("add-submit-btn").hidden = isLocation;
  const cancelLabel = $("add-cancel-btn").querySelector("span");
  if (cancelLabel) cancelLabel.textContent = isLocation ? "Close" : "Cancel";

  $("add-status-want-label").textContent = isEvent ? "Interested" : "Want to Go";
  $("add-status-done-label").textContent = isEvent ? "Attended" : "Visited";

  const ratingWrap = $("add-rating-picker");
  const showRating = !isLocation && status === "visited";
  ratingWrap.hidden = !showRating;
  if (showRating) {
    renderAddRatingButtons(ratingWrap, rating, (nextRating) => {
      $("add-rating-input").value = nextRating;
      syncAddDialogUi();
    });
  } else {
    ratingWrap.replaceChildren();
  }
}

function resetAddDialog() {
  if (_addAbort) {
    _addAbort.abort();
    _addAbort = null;
  }
  $("add-text").value = "";
  clearAddAttachment();
  setAddStatus("");
  setBtnLoading($("add-submit-btn"), false);
}

export function openAddDialog({
  source = "autofill",
  prefillText = "",
  prefillFile = null,
  kindHint = "auto",
  statusNote = "",
} = {}) {
  resetAddDialog();
  $("add-source-input").value = source === "location" ? "location" : "autofill";
  $("add-kind-input").value = ["auto", "place", "event"].includes(kindHint) ? kindHint : "auto";
  $("add-status-input").value = "want";
  $("add-rating-input").value = "";

  if (prefillText) {
    $("add-text").value = prefillText;
  }
  if (prefillFile) {
    setAddAttachment(prefillFile);
  }
  if (statusNote) {
    setAddStatus(statusNote, { tone: "warm" });
  }

  syncAddDialogUi();
  openDialog($("add-dialog"), { initialFocus: source === "location" ? null : $("add-text") });

  if (source === "location") {
    loadMyLocationSpots(state.nearbyChooser.radiusM || 75);
  }
}

function spotMatchesNearbyFilter(spot, filterKey) {
  if (!filterKey || filterKey === "all") return true;
  const cat = String(spot.category || "").toLowerCase();
  if (filterKey === "food") {
    return cat.includes("restaurant") || cat.includes("cafe") || cat.includes("bar");
  }
  if (filterKey === "culture") {
    return cat.includes("museum") || cat.includes("venue") || cat.includes("shop");
  }
  if (filterKey === "outdoors") {
    return cat.includes("park") || cat.includes("outdoor");
  }
  return true;
}

function renderNearbyChooserList() {
  const nc = state.nearbyChooser;
  const list = $("nearby-chooser-list");
  list.replaceChildren();

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#nearby-chooser-filters button")).forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.nearbyFilter === nc.filter));
  });
  $("nearby-widen-label").textContent = nc.radiusM >= 150 ? "Narrow to 75 m" : "Widen to 150 m";

  if (nc.loading) {
    $("nearby-chooser-sub").textContent = "Finding spots near you...";
    for (let i = 0; i < 2; i += 1) {
      const sk = document.createElement("div");
      sk.className = "nearby-spot-card tb-skeleton";
      sk.setAttribute("aria-busy", "true");
      const line1 = document.createElement("strong");
      line1.textContent = "Looking up nearby spot...";
      const line2 = document.createElement("div");
      line2.className = "muted tiny";
      line2.textContent = "Checking immediate restaurants, cafes, parks, and venues";
      sk.append(line1, line2);
      list.append(sk);
    }
    return;
  }

  if (nc.error) {
    $("nearby-chooser-sub").textContent = nc.error;
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = nc.error;
    list.append(empty);
    return;
  }

  const accTxt = nc.accuracyM ? `±${Math.round(nc.accuracyM)} m` : "GPS";
  const srcTxt = nc.source === "google_places" ? "Google Places" : nc.source === "osm" ? "OpenStreetMap" : "Nearby";
  $("nearby-chooser-sub").textContent = `Precise location (${accTxt}) · within ${nc.radiusM} m · ${srcTxt}`;

  const visible = (nc.places || []).filter((s) => spotMatchesNearbyFilter(s, nc.filter));
  if (!visible.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent =
      nc.radiusM < 150
        ? `No places found within ${nc.radiusM} m. Widen radius or use Autofill.`
        : "No places match this filter here. Try All or use Autofill.";
    list.append(empty);
    return;
  }

  for (const spot of visible) {
    const card = document.createElement("div");
    card.className = "nearby-spot-card";

    const head = document.createElement("div");
    head.className = "nearby-spot-head";
    const title = document.createElement("strong");
    title.textContent = spot.name;
    head.append(title);

    const dist = formatDistanceShort(spot);
    if (dist) {
      const dBadge = document.createElement("span");
      dBadge.className = "badge badge-quiet";
      dBadge.textContent = dist;
      head.append(dBadge);
    }
    card.append(head);

    const meta = document.createElement("div");
    meta.className = "muted tiny";
    meta.textContent = [
      spot.primary_type || spot.category,
      spot.price_level,
      formatLocationLabel(spot) || spot.address,
    ]
      .filter(Boolean)
      .join(" · ");
    card.append(meta);

    const actions = document.createElement("div");
    actions.className = "nearby-spot-actions";

    if (spot.already_saved && spot.saved_place_id) {
      const badge = document.createElement("span");
      badge.className = "badge pill-accent";
      badge.textContent = spot.saved_rating
        ? `Saved · ${spot.saved_rating}`
        : `On Your List (${spot.saved_status || "want"})`;
      const openBtn = document.createElement("button");
      openBtn.type = "button";
      openBtn.className = "btn btn-primary btn-sm";
      const oSp = document.createElement("span");
      oSp.textContent = "Open / Log Visit";
      openBtn.append(oSp);
      openBtn.addEventListener("click", () => {
        closeDialog($("add-dialog"));
        appHooks.openPlaceDetailDialog(spot.saved_place_id);
      });
      actions.append(badge, openBtn);
      card.append(actions);
    } else {
      const saveNearbySpot = async (status, rating = "") => {
        await apiJson("/api/places", {
          method: "POST",
          body: JSON.stringify({
            name: spot.name,
            category: spot.category || "Restaurant",
            city: spot.city || "",
            area: spot.area || "",
            neighborhood: spot.neighborhood || "",
            address: spot.address || "",
            lat: spot.lat ?? null,
            lng: spot.lng ?? null,
            google_place_id: spot.google_place_id || "",
            google_maps_url: spot.google_maps_url || "",
            website_url: spot.website_url || "",
            price_level: spot.price_level || "",
            business_status: spot.business_status || "open",
            status,
            rating,
            source: "current_location",
          }),
        });
        await appHooks.refreshAllData();
      };

      const wantBtn = document.createElement("button");
      wantBtn.type = "button";
      wantBtn.className = "btn btn-primary btn-sm";
      const wSp = document.createElement("span");
      wSp.textContent = "Add";
      wantBtn.append(wSp);
      wantBtn.addEventListener("click", async () => {
        await saveNearbySpot("want");
        closeDialog($("add-dialog"));
      });

      const rateWrap = document.createElement("div");
      rateWrap.className = "rating-strip";
      rateWrap.hidden = true;
      for (const tier of RATING_TIERS) {
        const rb = createRatingBtn(tier, { className: "rating-btn rating-btn-sm" });
        rb.addEventListener("click", async () => {
          await saveNearbySpot("visited", tier.value);
          closeDialog($("add-dialog"));
        });
        rateWrap.append(rb);
      }

      const visBtn = document.createElement("button");
      visBtn.type = "button";
      visBtn.className = "btn btn-secondary btn-sm";
      const vSp = document.createElement("span");
      vSp.textContent = "Visited";
      visBtn.append(vSp);
      visBtn.addEventListener("click", () => {
        rateWrap.hidden = !rateWrap.hidden;
      });

      actions.append(wantBtn, visBtn);
      card.append(actions, rateWrap);
    }

    list.append(card);
  }
}

async function fetchNearbyChooserSpots(lat, lng, radiusM, triggerBtn = null) {
  state.nearbyChooser.loading = true;
  state.nearbyChooser.error = "";
  renderNearbyChooserList();
  if (triggerBtn) setBtnLoading(triggerBtn, true);
  try {
    const params = new URLSearchParams({
      lat: String(lat),
      lng: String(lng),
      radius_m: String(radiusM),
    });
    const res = await apiJson(`/api/places/nearby?${params.toString()}`);
    state.nearbyChooser.lat = lat;
    state.nearbyChooser.lng = lng;
    state.nearbyChooser.radiusM = radiusM;
    state.nearbyChooser.source = res.source || "";
    state.nearbyChooser.places = res.places || [];
    state.nearbyChooser.error = "";
  } catch (err) {
    state.nearbyChooser.error = err.message || "Could not look up nearby places.";
    showToast(state.nearbyChooser.error, { tone: "danger" });
  } finally {
    state.nearbyChooser.loading = false;
    if (triggerBtn) setBtnLoading(triggerBtn, false);
    renderNearbyChooserList();
  }
}

function loadMyLocationSpots(radiusM = 75, triggerBtn = null) {
  if (!navigator.geolocation) {
    state.nearbyChooser.loading = false;
    state.nearbyChooser.error = "GPS geolocation is unavailable on this device.";
    renderNearbyChooserList();
    return;
  }
  state.nearbyChooser.loading = true;
  state.nearbyChooser.error = "";
  renderNearbyChooserList();
  if (triggerBtn) setBtnLoading(triggerBtn, true);
  navigator.geolocation.getCurrentPosition(
    async (pos) => {
      const acc = pos.coords.accuracy || null;
      state.nearbyChooser.accuracyM = acc;
      state.nearbyChooser.filter = "all";
      const lat = Number(pos.coords.latitude.toFixed(6));
      const lng = Number(pos.coords.longitude.toFixed(6));
      const effectiveRadius =
        radiusM <= 75 && acc && acc > 55 ? Math.min(120, Math.round(acc * 1.4)) : radiusM;
      await fetchNearbyChooserSpots(lat, lng, effectiveRadius, triggerBtn);
    },
    (err) => {
      state.nearbyChooser.loading = false;
      state.nearbyChooser.error = err.message || "Precise location permission was denied.";
      if (triggerBtn) setBtnLoading(triggerBtn, false);
      renderNearbyChooserList();
    },
    { enableHighAccuracy: true, timeout: 12000, maximumAge: 0 },
  );
}

export function initAddDialog() {
  const dlg = $("add-dialog");
  const textInput = $("add-text");

  $("add-browse-btn").addEventListener("click", () => {
    $("add-file").click();
  });

  $("add-file").addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    if (file) setAddAttachment(file);
  });

  dlg.addEventListener("paste", (e) => {
    if ($("add-source-input").value === "location") return;
    const items = e.clipboardData?.items;
    if (!items) return;
    for (const item of items) {
      if (item.kind === "file") {
        const file = item.getAsFile();
        if (file && isAcceptedAttachment(file)) {
          e.preventDefault();
          setAddAttachment(file);
          return;
        }
      }
    }
  });

  dlg.addEventListener("dragover", (e) => {
    if ($("add-source-input").value === "location") return;
    if (!e.dataTransfer?.types?.includes("Files")) return;
    e.preventDefault();
    textInput.classList.add("is-dragover");
  });
  dlg.addEventListener("dragleave", (e) => {
    if (e.relatedTarget && dlg.contains(e.relatedTarget)) return;
    textInput.classList.remove("is-dragover");
  });
  dlg.addEventListener("drop", (e) => {
    const file = e.dataTransfer?.files?.[0];
    textInput.classList.remove("is-dragover");
    if (!file || $("add-source-input").value === "location") return;
    e.preventDefault();
    setAddAttachment(file);
  });

  textInput.addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey || (!e.shiftKey && !textInput.value.includes("\n")))) {
      e.preventDefault();
      $("add-form").requestSubmit();
    }
  });

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#add-source-toggle button")).forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.dataset.addSource === "location" ? "location" : "autofill";
      $("add-source-input").value = next;
      syncAddDialogUi();
      if (next === "location") {
        if (!state.nearbyChooser.places.length || state.nearbyChooser.lat === null) {
          loadMyLocationSpots(state.nearbyChooser.radiusM || 75);
        } else {
          renderNearbyChooserList();
        }
      } else {
        focusIfFinePointer(textInput);
      }
    });
  });

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#add-kind-toggle button")).forEach((btn) => {
    btn.addEventListener("mousedown", (e) => {
      if (document.activeElement === textInput) e.preventDefault();
    });
    btn.addEventListener("click", (e) => {
      $("add-kind-input").value = btn.dataset.addKind || "auto";
      syncAddDialogUi();
      if (e.detail > 0 && document.activeElement !== textInput) {
        focusIfFinePointer(textInput);
      }
    });
  });

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#add-status-toggle button")).forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.dataset.addStatus || "want";
      $("add-status-input").value = next;
      if (next !== "visited") $("add-rating-input").value = "";
      syncAddDialogUi();
    });
  });

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#nearby-chooser-filters button")).forEach((btn) => {
    btn.addEventListener("click", () => {
      state.nearbyChooser.filter = btn.dataset.nearbyFilter || "all";
      renderNearbyChooserList();
    });
  });
  $("nearby-widen-btn").addEventListener("click", () => {
    const nc = state.nearbyChooser;
    if (nc.lat === null || nc.lng === null) {
      loadMyLocationSpots(150, $("nearby-widen-btn"));
      return;
    }
    const nextRadius = nc.radiusM >= 150 ? 75 : 150;
    fetchNearbyChooserSpots(nc.lat, nc.lng, nextRadius, $("nearby-widen-btn"));
  });
  $("nearby-refresh-gps-btn").addEventListener("click", () => {
    loadMyLocationSpots(state.nearbyChooser.radiusM || 75, $("nearby-refresh-gps-btn"));
  });

  $("add-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if ($("add-source-input").value === "location") return;

    const rawText = textInput.value.trim();
    if (!rawText && !_addFile) {
      setAddStatus("Enter a place or event name, link, details, or attach a photo/PDF first.", { tone: "danger" });
      textInput.focus();
      return;
    }

    const submitBtn = $("add-submit-btn");
    if (submitBtn.dataset.loading === "true") return;
    if (_addAbort) _addAbort.abort();
    _addAbort = new AbortController();

    setBtnLoading(submitBtn, true);
    setAddStatus("");

    try {
      const status = $("add-status-input").value || "want";
      const rating = status === "visited" ? $("add-rating-input").value || "" : "";
      const fd = new FormData();
      fd.append("entity_hint", $("add-kind-input").value || "auto");
      fd.append("status", status);
      if (rating) fd.append("rating", rating);
      if (rawText) fd.append("query", rawText);
      if (_addFile) fd.append("file", _addFile);

      const resp = await fetch("/api/quick-add", {
        method: "POST",
        credentials: "same-origin",
        headers: getTimezoneHeaders(state.suitePrefs),
        body: fd,
        signal: _addAbort.signal,
      });
      if (resp.status === 401) {
        closeDialog(dlg);
        appHooks.showAuthGate();
        return;
      }
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        throw new Error(data.detail || data.error || `Could not add item (${resp.status})`);
      }

      closeDialog(dlg);
      const savedType = data.entity_type === "event" ? "event" : "place";
      const saved = savedType === "event" ? data.event || {} : data.place || {};
      const title = saved.title || saved.name || rawText || "Item";
      const warn = data.warnings?.[0];
      if (warn) {
        showToast(`Added "${title}" (${warn})`, { tone: "warm" });
      }
      await appHooks.refreshAllData();
    } catch (err) {
      if (err?.name === "AbortError") return;
      setAddStatus(err?.message || "Could not research and add item.", { tone: "danger" });
    } finally {
      setBtnLoading(submitBtn, false);
    }
  });

  dlg.addEventListener("close", () => {
    dlg.returnValue = "";
    resetAddDialog();
  });
}
