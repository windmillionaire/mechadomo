/* Radar — Single `+` Add to Radar Modal (AI Autofill + Direct Places Autocomplete/Manual + Mobile Nearby) */

import {
  closeDialog,
  createQueryEpoch,
  flashAutofilled,
  focusIfFinePointer,
  getTimezoneHeaders,
  openDialog,
  safeHttpUrl,
  scrollIntoViewSafe,
  showToast,
  tbIcon,
} from "toolbox-ui";
import { apiJson, ensureAllPlacesLoaded } from "../api.js";
import {
  $,
  createRatingBtn,
  formatDistanceShort,
  formatLocationLabel,
  isAcceptedAttachment,
  populatePlaceLinkSelect,
  populateSelect,
  renderRatingPicker,
  setBtnLoading,
} from "../dom.js";
import {
  EVENT_CATEGORIES,
  PLACE_CATEGORIES,
  RATING_TIERS,
  appHooks,
  state,
} from "../state.js";

const AUTOCOMPLETE_DEBOUNCE_MS = 260;

const _acEpoch = createQueryEpoch();
const _detailsEpoch = createQueryEpoch();

let _addFile = null;
let _addAbort = null;
let _extractAbort = null;
let _acTimer = null;
let _acSuggestions = [];
let _acActiveIndex = -1;
let _acOpen = false;
let _acGoogleConfigured = null;

/**
 * Build query params for GET /api/places/autocomplete.
 * Pure helper exported for unit testing.
 */
export function buildAutocompleteQueryParams(query, { homeCity = "", lat = null, lng = null } = {}) {
  const clean = String(query || "").trim();
  const params = new URLSearchParams({ q: clean });
  if (homeCity && String(homeCity).trim()) {
    params.set("city", String(homeCity).trim());
  }
  if (typeof lat === "number" && typeof lng === "number" && !Number.isNaN(lat) && !Number.isNaN(lng)) {
    params.set("lat", String(lat));
    params.set("lng", String(lng));
  }
  return params;
}

/**
 * Normalize autocomplete/details or /api/extract payloads into manual form values.
 * Pure helper exported for unit testing.
 */
export function mapDetailsToManualFields(raw, { kind = "place" } = {}) {
  const src = raw && typeof raw === "object" ? raw : {};
  const isEvent = kind === "event";
  const tagsVal = Array.isArray(src.tags_list)
    ? src.tags_list.join(", ")
    : Array.isArray(src.tags)
      ? src.tags.join(", ")
      : String(src.tags || "").trim();

  const out = {
    name: isEvent ? String(src.title || src.name || "").trim() : String(src.name || "").trim(),
    venue_name: isEvent ? String(src.venue_name || src.name || "").trim() : "",
    category: String(src.category || src.suggested_category || "").trim(),
    city: String(src.city || "").trim(),
    area: String(src.area || "").trim(),
    neighborhood: String(src.neighborhood || "").trim(),
    address: String(src.address || "").trim(),
    price_level: String(src.price_level || "").trim(),
    website_url: safeHttpUrl(src.website_url),
    google_maps_url: safeHttpUrl(src.google_maps_url),
    google_place_id: String(src.google_place_id || "").trim(),
    lat: typeof src.lat === "number" && !Number.isNaN(src.lat) ? String(src.lat) : "",
    lng: typeof src.lng === "number" && !Number.isNaN(src.lng) ? String(src.lng) : "",
    business_status: String(src.business_status || "unknown").trim() || "unknown",
    start_date: String(src.start_date || "").trim(),
    end_date: String(src.end_date || "").trim(),
    start_time: String(src.start_time || "").trim(),
    end_time: String(src.end_time || "").trim(),
    recurrence_note: String(src.recurrence_note || "").trim(),
    ticket_deadline: String(src.ticket_deadline || "").trim(),
    cost_note: String(src.cost_note || "").trim(),
    ticket_url: safeHttpUrl(src.ticket_url),
    info_url: safeHttpUrl(src.info_url),
    tags: tagsVal,
    recommended_by: String(src.recommended_by || "").trim(),
    description: String(src.description || "").trim(),
    notes: String(src.notes || "").trim(),
  };
  return out;
}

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

// ── Autocomplete Dropdown Controller (POLISH-RADAR-1) ────────────────────────

function _setAcSpinner(loading) {
  const sp = $("add-place-ac-spinner");
  if (sp) sp.hidden = !loading;
}

function _syncAcHint() {
  const hint = $("add-place-search-hint");
  if (!hint) return;
  const configured =
    _acGoogleConfigured !== null
      ? _acGoogleConfigured
      : state.capabilities?.google_places_configured;
  if (configured === false) {
    hint.textContent = "Using OpenStreetMap search — or type details manually below.";
    hint.hidden = false;
  } else {
    hint.textContent = "";
    hint.hidden = true;
  }
}

function _syncAcClearBtn() {
  const btn = $("add-place-search-clear");
  const input = $("add-place-search-input");
  if (!btn || !input) return;
  btn.hidden = !input.value.trim();
}

export function closeAutocompleteDropdown() {
  _acOpen = false;
  _acActiveIndex = -1;
  const list = $("add-place-suggestions");
  const input = $("add-place-search-input");
  if (list) list.hidden = true;
  if (input) {
    input.setAttribute("aria-expanded", "false");
    input.setAttribute("aria-activedescendant", "");
  }
}

function _setAcActiveIndex(nextIndex) {
  const list = $("add-place-suggestions");
  const input = $("add-place-search-input");
  if (!list || !input) return;
  const options = /** @type {HTMLElement[]} */ (Array.from(list.querySelectorAll('[role="option"]')));
  if (!options.length) {
    _acActiveIndex = -1;
    input.setAttribute("aria-activedescendant", "");
    return;
  }
  const wrapped = ((nextIndex % options.length) + options.length) % options.length;
  _acActiveIndex = wrapped;
  options.forEach((opt, idx) => {
    const active = idx === wrapped;
    opt.setAttribute("aria-selected", String(active));
    opt.classList.toggle("is-active", active);
  });
  const activeOpt = options[wrapped];
  if (activeOpt) {
    input.setAttribute("aria-activedescendant", activeOpt.id);
    scrollIntoViewSafe(activeOpt, { block: "nearest" });
  }
}

function _renderAcDropdown({ emptyMessage = "" } = {}) {
  const list = $("add-place-suggestions");
  const input = $("add-place-search-input");
  if (!list || !input) return;
  list.replaceChildren();
  _acActiveIndex = -1;
  input.setAttribute("aria-activedescendant", "");

  if (!_acSuggestions.length) {
    if (emptyMessage) {
      const empty = document.createElement("div");
      empty.className = "places-ac-empty muted tiny";
      empty.textContent = emptyMessage;
      list.append(empty);
      list.hidden = false;
      _acOpen = true;
      input.setAttribute("aria-expanded", "true");
    } else {
      closeAutocompleteDropdown();
    }
    return;
  }

  _acSuggestions.forEach((sug, idx) => {
    const opt = document.createElement("button");
    opt.type = "button";
    opt.id = `add-ac-opt-${idx}`;
    opt.className = "places-ac-option";
    opt.setAttribute("role", "option");
    opt.setAttribute("aria-selected", "false");

    const copy = document.createElement("span");
    copy.className = "places-ac-copy";
    const main = document.createElement("strong");
    main.className = "places-ac-main";
    main.textContent = sug.name || sug.label || "";
    copy.append(main);
    if (sug.subtitle) {
      const sub = document.createElement("span");
      sub.className = "places-ac-sub muted tiny";
      sub.textContent = sug.subtitle;
      copy.append(sub);
    }

    const srcBadge = document.createElement("span");
    srcBadge.className = "badge badge-quiet places-ac-source";
    srcBadge.textContent = sug.source === "google_places" ? "Places" : "OSM";

    opt.append(copy, srcBadge);

    // Prevent input blur before click registers on desktop & mobile browsers
    opt.addEventListener("mousedown", (e) => {
      e.preventDefault();
    });
    opt.addEventListener("click", () => {
      void selectAutocompleteSuggestion(sug);
    });
    list.append(opt);
  });

  list.hidden = false;
  _acOpen = true;
  input.setAttribute("aria-expanded", "true");
}

function _applyField(id, val, filledEls) {
  const el = $(id);
  if (!el) return;
  const clean = val === null || val === undefined ? "" : String(val);
  if (!clean) return;
  el.value = clean;
  if (el.tagName !== "INPUT" || el.type !== "hidden") {
    filledEls.push(el);
  }
}

function _populateManualFromDetails(details, { mode = "place", isExtract = false } = {}) {
  const isEvent = mode === "event";
  const mapped = mapDetailsToManualFields(details, { kind: mode });
  /** @type {HTMLElement[]} */
  const filled = [];

  if (isEvent) {
    if (isExtract && mapped.name) {
      _applyField("add-manual-name", mapped.name, filled);
    }
    if (mapped.venue_name) {
      _applyField("add-manual-venue", mapped.venue_name, filled);
    }
    if (isExtract && mapped.category && EVENT_CATEGORIES.includes(mapped.category)) {
      _applyField("add-manual-category", mapped.category, filled);
    }
    if (isExtract) {
      _applyField("add-manual-start-date", mapped.start_date, filled);
      _applyField("add-manual-end-date", mapped.end_date, filled);
      _applyField("add-manual-start-time", mapped.start_time, filled);
      _applyField("add-manual-end-time", mapped.end_time, filled);
      _applyField("add-manual-recurrence", mapped.recurrence_note, filled);
      _applyField("add-manual-ticket-deadline", mapped.ticket_deadline, filled);
      _applyField("add-manual-cost", mapped.cost_note, filled);
      _applyField("add-manual-ticket-url", mapped.ticket_url, filled);
      _applyField("add-manual-info-url", mapped.info_url, filled);
    }
  } else {
    if (mapped.name) _applyField("add-manual-name", mapped.name, filled);
    if (mapped.category && PLACE_CATEGORIES.includes(mapped.category)) {
      _applyField("add-manual-category", mapped.category, filled);
    }
    if (mapped.price_level) _applyField("add-manual-price", mapped.price_level, filled);
    if (mapped.website_url) _applyField("add-manual-website", mapped.website_url, filled);
    if (mapped.google_maps_url) _applyField("add-manual-maps-url", mapped.google_maps_url, filled);
    if ($("add-manual-google-place-id")) $("add-manual-google-place-id").value = mapped.google_place_id;
    if ($("add-manual-business-status")) $("add-manual-business-status").value = mapped.business_status || "unknown";
  }

  _applyField("add-manual-city", mapped.city, filled);
  _applyField("add-manual-area", mapped.area, filled);
  _applyField("add-manual-neighborhood", mapped.neighborhood, filled);
  _applyField("add-manual-address", mapped.address, filled);
  if ($("add-manual-lat")) $("add-manual-lat").value = mapped.lat;
  if ($("add-manual-lng")) $("add-manual-lng").value = mapped.lng;

  if (isExtract) {
    _applyField("add-manual-tags", mapped.tags, filled);
    _applyField("add-manual-rec-by", mapped.recommended_by, filled);
    _applyField("add-manual-description", mapped.description, filled);
    _applyField("add-manual-notes", mapped.notes, filled);
  }

  // Auto-open "More details" disclosure when any secondary detail was populated
  const hasSecondary = Boolean(
    mapped.price_level ||
      mapped.website_url ||
      mapped.google_maps_url ||
      mapped.ticket_url ||
      mapped.info_url ||
      mapped.description,
  );
  const moreDetails = $("add-manual-more-details");
  if (moreDetails && hasSecondary) {
    moreDetails.open = true;
  }

  if (filled.length) {
    flashAutofilled(filled);
  }
  return { filled, mapped };
}

export async function selectAutocompleteSuggestion(suggestion) {
  if (!suggestion) return;
  closeAutocompleteDropdown();

  const searchInput = $("add-place-search-input");
  if (searchInput) {
    searchInput.value = suggestion.name || suggestion.label || "";
    _syncAcClearBtn();
  }

  const manualKind = $("add-manual-kind-input")?.value === "event" ? "event" : "place";
  const token = _detailsEpoch.next();

  // 1. OSM Nominatim fallback suggestions already carry resolved place fields
  if (suggestion.resolved && typeof suggestion.resolved === "object") {
    _populateManualFromDetails(suggestion.resolved, { mode: manualKind, isExtract: false });
    setAddStatus("Filled from OpenStreetMap — review and save.", { tone: "ok" });
    return;
  }

  // 2. Google Places suggestion -> fetch canonical Essentials/Pro details
  if (suggestion.google_place_id && suggestion.source === "google_places") {
    _setAcSpinner(true);
    setAddStatus("Loading place details...", { tone: "ok" });
    try {
      const res = await apiJson(
        `/api/places/google-details?place_id=${encodeURIComponent(suggestion.google_place_id)}`,
        { signal: token.signal },
      );
      if (!token.isCurrent()) return;
      const details = res?.details || {};
      const { mapped } = _populateManualFromDetails(details, { mode: manualKind, isExtract: false });
      if (mapped.business_status === "permanently_closed") {
        setAddStatus("Google Places reports this location as permanently closed.", { tone: "danger" });
      } else if (mapped.business_status === "temporarily_closed") {
        setAddStatus("Google Places reports this location as temporarily closed.", { tone: "warm" });
      } else {
        setAddStatus("Filled from Google Places — review and save.", { tone: "ok" });
      }
    } catch (err) {
      if (err?.name === "AbortError" || !token.isCurrent()) return;
      // Graceful fallback: populate basic name & address from the autocomplete prediction
      _populateManualFromDetails(
        { name: suggestion.name, venue_name: suggestion.name, address: suggestion.subtitle || "" },
        { mode: manualKind, isExtract: false },
      );
      setAddStatus("Filled basic name — complete any remaining details below.", { tone: "warm" });
    } finally {
      if (token.isCurrent()) _setAcSpinner(false);
    }
    return;
  }

  // 3. Plain fallback suggestion
  _populateManualFromDetails(
    { name: suggestion.name, venue_name: suggestion.name, address: suggestion.subtitle || "" },
    { mode: manualKind, isExtract: false },
  );
  setAddStatus("Filled basic details — review and save.", { tone: "ok" });
}

export async function runAutocompleteQuery(rawQuery) {
  const q = String(rawQuery || "").trim();
  if (q.length < 2) {
    _acEpoch.abort();
    _acSuggestions = [];
    _setAcSpinner(false);
    closeAutocompleteDropdown();
    return;
  }

  const token = _acEpoch.next();
  _setAcSpinner(true);
  try {
    const params = buildAutocompleteQueryParams(q, {
      homeCity: state.preferences?.home_city || "",
      lat: state.nearMe?.lat,
      lng: state.nearMe?.lng,
    });
    const res = await apiJson(`/api/places/autocomplete?${params.toString()}`, {
      signal: token.signal,
    });
    if (!token.isCurrent()) return;
    if (typeof res.google_places_configured === "boolean") {
      _acGoogleConfigured = res.google_places_configured;
      _syncAcHint();
    }
    _acSuggestions = Array.isArray(res.suggestions) ? res.suggestions : [];
    _renderAcDropdown({
      emptyMessage: _acSuggestions.length ? "" : "No matches found — enter details manually below.",
    });
  } catch (err) {
    if (err?.name === "AbortError" || !token.isCurrent()) return;
    _acSuggestions = [];
    _renderAcDropdown({ emptyMessage: "Search unavailable — enter details manually below." });
  } finally {
    if (token.isCurrent()) _setAcSpinner(false);
  }
}

// ── Manual Form Sync & Extract via POST /api/extract ─────────────────────────

function syncManualStatusFields() {
  const isEvent = $("add-manual-kind-input")?.value === "event";
  const status = $("add-manual-status")?.value || "want";
  const ratingWrap = $("add-manual-rating-wrap");
  const passWrap = $("add-manual-pass-reason-wrap");
  const lastVisWrap = $("add-manual-last-visited-wrap");

  const showRating = isEvent ? status === "attended" : status === "visited";
  if (ratingWrap) {
    ratingWrap.hidden = !showRating;
    if (showRating && $("add-manual-rating-picker")) {
      renderRatingPicker($("add-manual-rating-picker"), $("add-manual-rating").value, (next) => {
        $("add-manual-rating").value = next;
        syncManualStatusFields();
      });
    } else if ($("add-manual-rating-picker")) {
      $("add-manual-rating").value = "";
      $("add-manual-rating-picker").replaceChildren();
    }
  }
  if (passWrap) passWrap.hidden = isEvent || status !== "passed";
  if (lastVisWrap) lastVisWrap.hidden = isEvent || status !== "visited";
}

function syncManualEntityUi() {
  const kind = $("add-manual-kind-input")?.value === "event" ? "event" : "place";
  const isEvent = kind === "event";

  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#add-manual-kind-toggle button")
  ).forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.manualKind === kind));
  });

  if ($("add-place-search-label")) {
    $("add-place-search-label").textContent = isEvent ? "Find Venue (optional)" : "Find a Place";
  }
  if ($("add-place-search-input")) {
    $("add-place-search-input").placeholder = isEvent ? "Search venue name" : "Search name or address";
  }
  if ($("add-manual-name-label")) {
    $("add-manual-name-label").textContent = isEvent ? "Event Title" : "Place Name";
  }
  if ($("add-manual-name")) {
    $("add-manual-name").placeholder = isEvent ? "Event title" : "Place name";
  }

  if ($("add-manual-event-venue-block")) $("add-manual-event-venue-block").hidden = !isEvent;
  if ($("add-manual-event-dates-block")) $("add-manual-event-dates-block").hidden = !isEvent;
  if ($("add-manual-place-extra-block")) $("add-manual-place-extra-block").hidden = isEvent;
  if ($("add-manual-event-links-block")) $("add-manual-event-links-block").hidden = !isEvent;

  const catSel = $("add-manual-category");
  if (catSel) {
    const curCat = catSel.value;
    populateSelect(catSel, isEvent ? EVENT_CATEGORIES : PLACE_CATEGORIES, "", curCat);
    if (!catSel.value) catSel.value = isEvent ? "Exhibit & Art" : "Restaurant";
  }

  const stSel = $("add-manual-status");
  if (stSel) {
    const curSt = stSel.value;
    stSel.replaceChildren();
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
      stSel.append(o);
    }
    stSel.value = opts.some(([v]) => v === curSt) ? curSt : "want";
  }

  if (isEvent && $("add-manual-place-link")) {
    const linkSel = $("add-manual-place-link");
    const linkablePlaces = Array.isArray(state.allPlaces)
      ? state.allPlaces
      : Array.isArray(state.gazetteerPlaces)
        ? state.gazetteerPlaces
        : state.places || [];
    populatePlaceLinkSelect(linkSel, linkablePlaces);
    if (!Array.isArray(state.allPlaces)) {
      void ensureAllPlacesLoaded().then((places) => {
        if (
          $("add-dialog")?.open &&
          $("add-source-input")?.value === "manual" &&
          $("add-manual-kind-input")?.value === "event"
        ) {
          populatePlaceLinkSelect($("add-manual-place-link"), places);
        }
      });
    }
  }

  syncManualStatusFields();
  _syncAcHint();
}

function syncAddDialogUi() {
  const rawSource = $("add-source-input").value;
  const source = ["autofill", "manual", "location"].includes(rawSource) ? rawSource : "autofill";
  const kindHint = $("add-kind-input").value || "auto";
  const effectiveKind = kindHint === "auto" ? state.mode : kindHint;
  const status = $("add-status-input").value || "want";
  const rating = $("add-rating-input").value || "";
  const isEvent = effectiveKind === "event";
  const isAutofill = source === "autofill";
  const isManual = source === "manual";
  const isLocation = source === "location";

  const addDlg = $("add-dialog");
  if (addDlg) addDlg.dataset.addSource = source;

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#add-source-toggle button")).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.addSource === source));
  });
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#add-kind-toggle button")).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.addKind === kindHint));
  });
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#add-status-toggle button")).forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.addStatus === status));
  });

  $("add-autofill-pane").hidden = !isAutofill;
  if ($("add-manual-pane")) $("add-manual-pane").hidden = !isManual;
  $("add-location-pane").hidden = !isLocation;

  const extractBtn = $("add-extract-btn");
  if (extractBtn) {
    extractBtn.hidden = !isAutofill;
  }
  $("add-submit-btn").hidden = isLocation;

  const submitIcon = $("add-submit-icon");
  const submitLabel = $("add-submit-label");
  if (isManual) {
    const manualIsEvent = $("add-manual-kind-input")?.value === "event";
    if (submitIcon) submitIcon.hidden = true;
    if (submitLabel) submitLabel.textContent = manualIsEvent ? "Save Event" : "Save Place";
  } else {
    if (submitIcon) submitIcon.hidden = false;
    if (submitLabel) submitLabel.textContent = "Research & Add";
  }

  const cancelLabel = $("add-cancel-btn").querySelector("span");
  if (cancelLabel) cancelLabel.textContent = isLocation ? "Close" : "Cancel";

  $("add-status-want-label").textContent = isEvent ? "Interested" : "Want to Go";
  $("add-status-done-label").textContent = isEvent ? "Attended" : "Visited";

  const ratingWrap = $("add-rating-picker");
  const showRating = isAutofill && status === "visited";
  ratingWrap.hidden = !showRating;
  if (showRating) {
    renderAddRatingButtons(ratingWrap, rating, (nextRating) => {
      $("add-rating-input").value = nextRating;
      syncAddDialogUi();
    });
  } else {
    ratingWrap.replaceChildren();
  }

  if (isManual) {
    syncManualEntityUi();
  } else {
    closeAutocompleteDropdown();
  }
}

function resetManualForm() {
  const clearIds = [
    "add-place-search-input",
    "add-manual-name",
    "add-manual-venue",
    "add-manual-city",
    "add-manual-area",
    "add-manual-neighborhood",
    "add-manual-address",
    "add-manual-tags",
    "add-manual-rec-by",
    "add-manual-notes",
    "add-manual-price",
    "add-manual-website",
    "add-manual-maps-url",
    "add-manual-ticket-url",
    "add-manual-info-url",
    "add-manual-description",
    "add-manual-pass-reason",
    "add-manual-last-visited",
    "add-manual-start-date",
    "add-manual-end-date",
    "add-manual-start-time",
    "add-manual-end-time",
    "add-manual-ticket-deadline",
    "add-manual-cost",
    "add-manual-recurrence",
    "add-manual-google-place-id",
    "add-manual-lat",
    "add-manual-lng",
    "add-manual-rating",
  ];
  for (const id of clearIds) {
    const el = $(id);
    if (el) {
      el.value = "";
      el.removeAttribute("aria-invalid");
    }
  }
  if ($("add-manual-business-status")) $("add-manual-business-status").value = "unknown";
  if ($("add-manual-city") && state.preferences?.home_city) {
    $("add-manual-city").value = state.preferences.home_city;
  }
  if ($("add-manual-more-details")) $("add-manual-more-details").open = false;
  _syncAcClearBtn();
}

function resetAddDialog() {
  if (_addAbort) {
    _addAbort.abort();
    _addAbort = null;
  }
  if (_extractAbort) {
    _extractAbort.abort();
    _extractAbort = null;
  }
  if (_acTimer) {
    clearTimeout(_acTimer);
    _acTimer = null;
  }
  _acEpoch.abort();
  _detailsEpoch.abort();
  _acSuggestions = [];
  _setAcSpinner(false);
  closeAutocompleteDropdown();
  $("add-text").value = "";
  clearAddAttachment();
  resetManualForm();
  setAddStatus("");
  setBtnLoading($("add-submit-btn"), false);
  setBtnLoading($("add-extract-btn"), false);
}

export function openAddDialog({
  source = "",
  prefillText = "",
  prefillFile = null,
  kindHint = "auto",
  statusNote = "",
} = {}) {
  resetAddDialog();
  let resolvedSource = source;
  if (!["autofill", "manual", "location"].includes(resolvedSource)) {
    if (prefillFile) {
      resolvedSource = "autofill";
    } else if (state.capabilities?.gemini_configured === false) {
      resolvedSource = "manual";
    } else {
      resolvedSource = "autofill";
    }
  }

  const validHint = ["auto", "place", "event"].includes(kindHint) ? kindHint : "auto";
  const manualKind = validHint === "auto" ? (state.mode === "event" ? "event" : "place") : validHint;

  $("add-source-input").value = resolvedSource;
  $("add-kind-input").value = validHint;
  $("add-manual-kind-input").value = manualKind;
  $("add-status-input").value = "want";
  $("add-rating-input").value = "";

  if (prefillText) {
    $("add-text").value = prefillText;
    if (resolvedSource === "manual" && $("add-manual-name")) {
      $("add-manual-name").value = prefillText.split("\n")[0].slice(0, 140);
    }
  }
  if (prefillFile) {
    setAddAttachment(prefillFile);
  }
  if (statusNote) {
    setAddStatus(statusNote, { tone: "warm" });
  }

  syncAddDialogUi();
  const initialFocusEl =
    resolvedSource === "location"
      ? null
      : resolvedSource === "manual"
        ? $("add-place-search-input")
        : $("add-text");
  openDialog($("add-dialog"), { initialFocus: initialFocusEl });

  if (resolvedSource === "location") {
    loadMyLocationSpots(state.nearbyChooser.radiusM || 75);
  }
}

export async function runExtractToManual() {
  const textInput = $("add-text");
  const rawText = String(textInput?.value || "").trim();
  if (!rawText && !_addFile) {
    setAddStatus("Enter a place or event name, link, details, or attach a photo/PDF first.", { tone: "danger" });
    textInput?.focus();
    return;
  }

  const btn = $("add-extract-btn");
  if (btn?.dataset.loading === "true") return;
  if (_extractAbort) _extractAbort.abort();
  _extractAbort = new AbortController();

  setBtnLoading(btn, true);
  setAddStatus("");

  try {
    const entityHint = $("add-kind-input")?.value || "auto";
    /** @type {RequestInit} */
    let fetchOpts;
    if (_addFile) {
      const fd = new FormData();
      fd.append("entity_hint", entityHint);
      if (rawText) fd.append("text", rawText);
      fd.append("file", _addFile);
      fetchOpts = {
        method: "POST",
        credentials: "same-origin",
        headers: getTimezoneHeaders(state.suitePrefs),
        body: fd,
        signal: _extractAbort.signal,
      };
    } else {
      fetchOpts = {
        method: "POST",
        credentials: "same-origin",
        headers: {
          "Content-Type": "application/json",
          ...getTimezoneHeaders(state.suitePrefs),
        },
        body: JSON.stringify({ text: rawText, entity_hint: entityHint }),
        signal: _extractAbort.signal,
      };
    }

    const resp = await fetch("/api/extract", fetchOpts);
    if (resp.status === 401) {
      closeDialog($("add-dialog"));
      appHooks.showAuthGate();
      return;
    }
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.detail || data.error || `Extraction failed (${resp.status})`);
    }

    const fields = data.fields && typeof data.fields === "object" ? data.fields : {};
    const kindHint = $("add-kind-input")?.value || "auto";
    const resolvedKind =
      kindHint === "place" || kindHint === "event"
        ? kindHint
        : fields.entity_type === "event"
          ? "event"
          : "place";

    // Carry over status/rating chosen in Autofill pane
    const afStatus = $("add-status-input")?.value || "want";
    const afRating = afStatus === "visited" ? $("add-rating-input")?.value || "" : "";

    resetManualForm();
    $("add-manual-kind-input").value = resolvedKind;
    $("add-source-input").value = "manual";
    syncAddDialogUi();

    if ($("add-manual-status")) {
      $("add-manual-status").value =
        resolvedKind === "event" ? (afStatus === "visited" ? "attended" : "want") : afStatus;
    }
    if (afRating && $("add-manual-rating")) {
      $("add-manual-rating").value = afRating;
    }
    syncManualStatusFields();

    const { filled } = _populateManualFromDetails(fields, { mode: resolvedKind, isExtract: true });
    const warn = Array.isArray(data.warnings) && data.warnings[0] ? String(data.warnings[0]) : "";
    if (warn) {
      setAddStatus(`${warn} Review fields below and save.`, { tone: "warm" });
    } else {
      setAddStatus(
        filled.length
          ? `Extracted ${filled.length} field${filled.length === 1 ? "" : "s"} — review and save.`
          : "Extraction complete — review and save.",
        { tone: "ok" },
      );
    }
    focusIfFinePointer($("add-manual-name"));
  } catch (err) {
    if (err?.name === "AbortError") return;
    setAddStatus(err?.message || "Could not extract details.", { tone: "danger" });
  } finally {
    setBtnLoading(btn, false);
  }
}

async function submitManualAdd() {
  const kind = $("add-manual-kind-input")?.value === "event" ? "event" : "place";
  const nameInput = $("add-manual-name");
  const name = String(nameInput?.value || "").trim();
  if (!name) {
    nameInput?.setAttribute("aria-invalid", "true");
    setAddStatus(kind === "event" ? "Enter an event title first." : "Enter a place name first.", {
      tone: "danger",
    });
    nameInput?.focus();
    return;
  }
  nameInput?.removeAttribute("aria-invalid");

  const submitBtn = $("add-submit-btn");
  if (submitBtn.dataset.loading === "true") return;
  setBtnLoading(submitBtn, true);
  setAddStatus("");

  const rawLat = $("add-manual-lat")?.value.trim() || "";
  const rawLng = $("add-manual-lng")?.value.trim() || "";
  const lat = rawLat !== "" ? Number(rawLat) : null;
  const lng = rawLng !== "" ? Number(rawLng) : null;
  const status = $("add-manual-status")?.value || "want";
  const rating = $("add-manual-rating")?.value || "";

  try {
    if (kind === "place") {
      const lastVisited = status === "visited" ? $("add-manual-last-visited")?.value || "" : "";
      const passReason = status === "passed" ? $("add-manual-pass-reason")?.value.trim() || "" : "";
      await apiJson("/api/places", {
        method: "POST",
        body: JSON.stringify({
          name,
          category: $("add-manual-category")?.value || "Restaurant",
          status,
          rating: status === "visited" ? rating : "",
          pass_reason: passReason,
          last_visited_at: lastVisited,
          city: $("add-manual-city")?.value.trim() || "",
          area: $("add-manual-area")?.value.trim() || "",
          neighborhood: $("add-manual-neighborhood")?.value.trim() || "",
          address: $("add-manual-address")?.value.trim() || "",
          lat: Number.isFinite(lat) ? lat : null,
          lng: Number.isFinite(lng) ? lng : null,
          google_place_id: $("add-manual-google-place-id")?.value.trim() || "",
          google_maps_url: $("add-manual-maps-url")?.value.trim() || "",
          website_url: $("add-manual-website")?.value.trim() || "",
          price_level: $("add-manual-price")?.value || "",
          business_status: $("add-manual-business-status")?.value || "unknown",
          tags: $("add-manual-tags")?.value.trim() || "",
          recommended_by: $("add-manual-rec-by")?.value.trim() || "",
          description: $("add-manual-description")?.value.trim() || "",
          notes: $("add-manual-notes")?.value.trim() || "",
          source: "manual",
          verify: false,
          log_visit_date: lastVisited,
        }),
      });
    } else {
      await apiJson("/api/events", {
        method: "POST",
        body: JSON.stringify({
          title: name,
          category: $("add-manual-category")?.value || "Exhibit & Art",
          status,
          rating: status === "attended" ? rating : "",
          venue_name: $("add-manual-venue")?.value.trim() || "",
          place_id: $("add-manual-place-link")?.value || "",
          city: $("add-manual-city")?.value.trim() || "",
          area: $("add-manual-area")?.value.trim() || "",
          neighborhood: $("add-manual-neighborhood")?.value.trim() || "",
          address: $("add-manual-address")?.value.trim() || "",
          lat: Number.isFinite(lat) ? lat : null,
          lng: Number.isFinite(lng) ? lng : null,
          start_date: $("add-manual-start-date")?.value || "",
          end_date: $("add-manual-end-date")?.value || "",
          start_time: $("add-manual-start-time")?.value || "",
          end_time: $("add-manual-end-time")?.value || "",
          recurrence_note: $("add-manual-recurrence")?.value.trim() || "",
          ticket_deadline: $("add-manual-ticket-deadline")?.value || "",
          cost_note: $("add-manual-cost")?.value.trim() || "",
          ticket_url: $("add-manual-ticket-url")?.value.trim() || "",
          info_url: $("add-manual-info-url")?.value.trim() || "",
          tags: $("add-manual-tags")?.value.trim() || "",
          recommended_by: $("add-manual-rec-by")?.value.trim() || "",
          description: $("add-manual-description")?.value.trim() || "",
          notes: $("add-manual-notes")?.value.trim() || "",
          source: "manual",
        }),
      });
    }

    closeDialog($("add-dialog"));
    showToast(`Added "${name}".`, { tone: "ok" });
    await appHooks.refreshAllData();
  } catch (err) {
    setAddStatus(err?.message || "Could not save item.", { tone: "danger" });
  } finally {
    setBtnLoading(submitBtn, false);
  }
}

// ── Mobile Nearby Spot Chooser ───────────────────────────────────────────────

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
        ? `No places found within ${nc.radiusM} m. Widen radius or use Manual.`
        : "No places match this filter here. Try All or use Manual.";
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

// ── Event Wiring ─────────────────────────────────────────────────────────────

export function initAddDialog() {
  const dlg = $("add-dialog");
  const textInput = $("add-text");
  const acInput = $("add-place-search-input");
  const acWrap = $("add-place-ac-wrap");

  $("add-browse-btn").addEventListener("click", () => {
    $("add-file").click();
  });

  $("add-file").addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    if (file) setAddAttachment(file);
  });

  dlg.addEventListener("paste", (e) => {
    if ($("add-source-input").value !== "autofill") return;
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
    if ($("add-source-input").value !== "autofill") return;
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
    if (!file || $("add-source-input").value !== "autofill") return;
    e.preventDefault();
    setAddAttachment(file);
  });

  // Escape closes autocomplete dropdown first without dismissing the dialog
  dlg.addEventListener("cancel", (e) => {
    if (_acOpen) {
      e.preventDefault();
      closeAutocompleteDropdown();
    }
  });

  textInput.addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey || (!e.shiftKey && !textInput.value.includes("\n")))) {
      e.preventDefault();
      $("add-form").requestSubmit();
    }
  });

  // Direct Places Autocomplete Combobox events (POLISH-RADAR-1)
  if (acInput) {
    acInput.addEventListener("input", (e) => {
      const val = e.target.value;
      _syncAcClearBtn();
      if (_acTimer) clearTimeout(_acTimer);
      if (String(val || "").trim().length < 2) {
        _acEpoch.abort();
        _acSuggestions = [];
        _setAcSpinner(false);
        closeAutocompleteDropdown();
        return;
      }
      _acTimer = window.setTimeout(() => {
        void runAutocompleteQuery(val);
      }, AUTOCOMPLETE_DEBOUNCE_MS);
    });

    acInput.addEventListener("focus", () => {
      if (_acSuggestions.length && acInput.value.trim().length >= 2) {
        _renderAcDropdown();
      }
    });

    acInput.addEventListener("blur", () => {
      window.setTimeout(() => {
        const active = document.activeElement;
        if (!active || !acWrap?.contains(active)) {
          closeAutocompleteDropdown();
        }
      }, 120);
    });

    acInput.addEventListener("keydown", (e) => {
      if (e.isComposing || e.keyCode === 229) return;
      if (e.key === "ArrowDown") {
        if (!_acOpen && _acSuggestions.length) _renderAcDropdown();
        if (_acOpen && _acSuggestions.length) {
          e.preventDefault();
          _setAcActiveIndex(_acActiveIndex < 0 ? 0 : _acActiveIndex + 1);
        }
      } else if (e.key === "ArrowUp") {
        if (_acOpen && _acSuggestions.length) {
          e.preventDefault();
          _setAcActiveIndex(_acActiveIndex <= 0 ? _acSuggestions.length - 1 : _acActiveIndex - 1);
        }
      } else if (e.key === "Home" && _acOpen && _acSuggestions.length) {
        e.preventDefault();
        _setAcActiveIndex(0);
      } else if (e.key === "End" && _acOpen && _acSuggestions.length) {
        e.preventDefault();
        _setAcActiveIndex(_acSuggestions.length - 1);
      } else if (e.key === "Enter") {
        e.preventDefault();
        if (_acOpen && _acActiveIndex >= 0 && _acSuggestions[_acActiveIndex]) {
          void selectAutocompleteSuggestion(_acSuggestions[_acActiveIndex]);
        } else if (_acOpen && _acSuggestions.length > 0) {
          void selectAutocompleteSuggestion(_acSuggestions[0]);
        } else if (acInput.value.trim().length >= 2) {
          if (_acTimer) {
            clearTimeout(_acTimer);
            _acTimer = null;
          }
          void runAutocompleteQuery(acInput.value);
        }
      } else if (e.key === "Escape" && _acOpen) {
        e.preventDefault();
        e.stopPropagation();
        closeAutocompleteDropdown();
      }
    });
  }

  $("add-place-search-clear")?.addEventListener("click", () => {
    if (_acTimer) clearTimeout(_acTimer);
    _acEpoch.abort();
    _detailsEpoch.abort();
    _acSuggestions = [];
    _setAcSpinner(false);
    if (acInput) {
      acInput.value = "";
      focusIfFinePointer(acInput);
    }
    _syncAcClearBtn();
    closeAutocompleteDropdown();
  });

  $("add-manual-name")?.addEventListener("input", () => {
    $("add-manual-name")?.removeAttribute("aria-invalid");
  });

  $("add-manual-status")?.addEventListener("change", () => {
    syncManualStatusFields();
  });

  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#add-manual-kind-toggle button")
  ).forEach((btn) => {
    btn.addEventListener("click", () => {
      $("add-manual-kind-input").value = btn.dataset.manualKind === "event" ? "event" : "place";
      syncAddDialogUi();
    });
  });

  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#add-source-toggle button")).forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = ["autofill", "manual", "location"].includes(btn.dataset.addSource)
        ? btn.dataset.addSource
        : "autofill";
      $("add-source-input").value = next;
      setAddStatus("");
      syncAddDialogUi();
      if (next === "location") {
        if (!state.nearbyChooser.places.length || state.nearbyChooser.lat === null) {
          loadMyLocationSpots(state.nearbyChooser.radiusM || 75);
        } else {
          renderNearbyChooserList();
        }
      } else if (next === "manual") {
        focusIfFinePointer(acInput);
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

  $("add-extract-btn")?.addEventListener("click", () => {
    void runExtractToManual();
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
    const source = $("add-source-input").value;
    if (source === "location") return;
    if (source === "manual") {
      await submitManualAdd();
      return;
    }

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
