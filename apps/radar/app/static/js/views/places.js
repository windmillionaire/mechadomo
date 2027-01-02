/* Radar — Tab 2 (Saved): Places List & Synchronized Split Map-List (RADAR-1) */

import {
  createCardActions,
  isFinePointer,
  observeResize,
  prefersReducedMotion,
  preserveViewportState,
  scrollIntoViewSafe,
  tbIcon,
} from "toolbox-ui";
import { apiJson } from "../api.js";
import { formatEventDateLabel, formatPlainDate, getEventDeadlineInfo } from "../dates.js";
import {
  $,
  formatDistanceShort,
  formatLocationLabel,
  formatShortCost,
  getCategoryPinCode,
  googleMapsFallbackUrl,
} from "../dom.js";
import { appHooks, state } from "../state.js";

let _activeLeafletMap = null;
let _activeLeafletLayers = null;
let _activeLeafletGpsLayer = null;
let _activeLeafletCanvas = null;
let _activeLeafletResizeObs = null;
let _activeTouchCleanup = null;
let _markersByKey = new Map();
let _lockedBounds = null;
let _hasManualPan = false;
let _programmaticMoveUntil = 0;
let _lastFitSignature = "";
let _lastFilterSignature = "";
let _hoveredKey = "";
let _mobileMapListOpen = false;

export function invalidateLeafletMap() {
  if (!_activeLeafletMap) return;
  try {
    _activeLeafletMap.invalidateSize();
  } catch {
    // ignore
  }
}

function _hasValidCoords(item) {
  return (
    typeof item?.lat === "number" &&
    typeof item?.lng === "number" &&
    !Number.isNaN(item.lat) &&
    !Number.isNaN(item.lng)
  );
}

function _normFilterText(val) {
  return String(val || "")
    .trim()
    .toLowerCase();
}

function _normFilterKey(val) {
  return String(val || "")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

export function getPinStyleMeta(item) {
  if (item.kind === "event") {
    return {
      variant: "event",
      code: "E",
      badgeClass: item.urgent ? "badge pill-danger" : item.status === "ticketed" ? "badge pill-ok" : "badge pill-warn",
      badgeLabel: item.badgeLabel || "Event",
    };
  }
  const code = getCategoryPinCode(item.category, "place");
  if (item.status === "visited" && item.rating === "Great") {
    return { variant: "great", code, badgeClass: "badge pill-ok", badgeLabel: "Great" };
  }
  if (item.status === "visited") {
    return { variant: "visited", code, badgeClass: "badge badge-info", badgeLabel: item.rating || "Visited" };
  }
  if (item.status === "passed") {
    return { variant: "passed", code, badgeClass: "badge badge-quiet", badgeLabel: "Passed" };
  }
  return { variant: "want", code, badgeClass: "badge pill-accent", badgeLabel: "Want" };
}

/**
 * @param {any[]} places
 * @param {any[]} activeEvents
 * @param {{ showEvents?: boolean, placeFilters?: Record<string, any> }} [options]
 */
export function getMappedItems(places, activeEvents, { showEvents = true, placeFilters = {} } = {}) {
  const items = [];
  for (const p of places || []) {
    if (!_hasValidCoords(p)) continue;
    items.push({
      key: `place:${p.id}`,
      id: p.id,
      kind: "place",
      name: p.name,
      category: p.category || "Other",
      status: p.status || "want",
      rating: p.rating || "",
      price: p.price_level || "",
      city: p.city || "",
      area: p.area || "",
      neighborhood: p.neighborhood || "",
      distance_miles: typeof p.distance_miles === "number" ? p.distance_miles : null,
      note: p.notes || p.description || (p.recommended_by ? `Via ${p.recommended_by}` : ""),
      lat: p.lat,
      lng: p.lng,
      raw: p,
    });
  }

  const hasPlaceOnlyFacet = Boolean(
    _normFilterKey(placeFilters.category) ||
      _normFilterKey(placeFilters.tag) ||
      _normFilterKey(placeFilters.rating),
  );

  if (showEvents && !hasPlaceOnlyFacet) {
    const fCity = _normFilterKey(placeFilters.city);
    const fArea = _normFilterKey(placeFilters.area);
    const fNb = _normFilterKey(placeFilters.neighborhood);
    const fRec = _normFilterKey(placeFilters.recommended_by);
    const fQ = _normFilterText(placeFilters.q);

    for (const ev of activeEvents || []) {
      if (!_hasValidCoords(ev) || ev.is_past) continue;
      if (ev.status !== "want" && ev.status !== "ticketed") continue;
      if (fCity && _normFilterKey(ev.city) !== fCity) continue;
      if (fArea && _normFilterKey(ev.area) !== fArea) continue;
      if (fNb && _normFilterKey(ev.neighborhood) !== fNb) continue;
      if (fRec && _normFilterKey(ev.recommended_by) !== fRec) continue;
      if (fQ) {
        const hay = [
          ev.title,
          ev.category,
          ev.venue_name,
          ev.neighborhood,
          ev.area,
          ev.city,
          ev.recommended_by,
          ev.notes,
        ]
          .join(" ")
          .toLowerCase();
        if (!hay.includes(fQ)) continue;
      }
      const dl = getEventDeadlineInfo(ev);
      let badgeLabel = ev.status === "ticketed" ? "Going" : "Event";
      if (dl?.urgent) badgeLabel = dl.label;
      else if (ev.closing_soon) badgeLabel = ev.days_until_end === 0 ? "Ends today" : `Closes ${ev.days_until_end}d`;
      else if (ev.is_ongoing) badgeLabel = "Ongoing";

      items.push({
        key: `event:${ev.id}`,
        id: ev.id,
        kind: "event",
        name: ev.title,
        category: ev.category || "Event",
        status: ev.status || "want",
        rating: ev.rating || "",
        price: formatShortCost(ev.cost_note),
        city: ev.city || "",
        area: ev.area || "",
        neighborhood: ev.neighborhood || "",
        distance_miles: typeof ev.distance_miles === "number" ? ev.distance_miles : null,
        note: [formatEventDateLabel(ev), ev.venue_name].filter(Boolean).join(" · "),
        urgent: Boolean(dl?.urgent || ev.closing_soon),
        badgeLabel,
        lat: ev.lat,
        lng: ev.lng,
        raw: ev,
      });
    }
  }

  return items;
}

export function filterItemsByBounds(items, bounds) {
  if (!bounds || typeof bounds.contains !== "function") return items || [];
  return (items || []).filter((item) => {
    try {
      return Boolean(bounds.contains([item.lat, item.lng]));
    } catch {
      return true;
    }
  });
}

function _getActiveEventsForMap() {
  if (state.activeEvents?.length) return state.activeEvents;
  return (state.events || []).filter((e) => !e.is_past && (e.status === "want" || e.status === "ticketed"));
}

function _countGeocodedActiveEvents() {
  return getMappedItems([], _getActiveEventsForMap(), {
    showEvents: true,
    placeFilters: state.placeFilters,
  }).length;
}

export function buildPlaceCard(place) {
  const card = document.createElement("article");
  card.className = "shelf-item-card";
  if (place.business_status === "permanently_closed") {
    card.classList.add("is-closed");
  }

  const head = document.createElement("div");
  head.className = "shelf-item-head";

  const titleBtn = document.createElement("button");
  titleBtn.type = "button";
  titleBtn.className = "shelf-item-title-btn";
  const titleMain = document.createElement("span");
  titleMain.className = "shelf-item-title-main";
  const titleText = document.createElement("span");
  titleText.className = "shelf-item-title-text";
  titleText.textContent = place.name;
  titleMain.append(titleText);

  if (place.rating) {
    const rBadge = document.createElement("span");
    rBadge.className =
      place.rating === "Great" ? "badge pill-ok" : place.rating === "Bad" ? "badge pill-danger" : "badge";
    rBadge.textContent = place.rating;
    titleMain.append(rBadge);
  }
  if (place.status === "visited" && place.visit_count > 1) {
    const vPill = document.createElement("span");
    vPill.className = "badge badge-quiet";
    vPill.textContent = `Visited ${place.visit_count}x`;
    titleMain.append(vPill);
  }
  if (place.business_status === "permanently_closed") {
    const cPill = document.createElement("span");
    cPill.className = "badge pill-danger";
    cPill.textContent = "Permanently Closed";
    titleMain.append(cPill);
  } else if (place.business_status === "temporarily_closed") {
    const cPill = document.createElement("span");
    cPill.className = "badge pill-warn";
    cPill.textContent = "Temp. Closed";
    titleMain.append(cPill);
  }
  if (place.upcoming_events_count > 0) {
    const ePill = document.createElement("span");
    ePill.className = "badge pill-warn";
    ePill.textContent = `${place.upcoming_events_count} event${place.upcoming_events_count > 1 ? "s" : ""}`;
    titleMain.append(ePill);
  }

  titleBtn.append(titleMain);
  titleBtn.addEventListener("click", () => appHooks.openPlaceDetailDialog(place.id));
  head.append(titleBtn);

  const body = document.createElement("div");
  body.className = "shelf-item-body";

  const lastVisitedLabel = place.last_visited_at
    ? `Last visited ${formatPlainDate(place.last_visited_at, { includeYear: true }) || place.last_visited_at}`
    : "";
  const metaParts = [
    place.category,
    place.price_level,
    formatLocationLabel(place),
    typeof place.distance_miles === "number" ? formatDistanceShort({ distance_miles: place.distance_miles }) : "",
    lastVisitedLabel,
    ...(place.tags || []).slice(0, 3),
  ].filter(Boolean);
  const meta = document.createElement("div");
  meta.className = "muted tiny";
  meta.textContent = metaParts.join(" · ");
  if (place.recommended_by) {
    const mobileVia = document.createElement("span");
    mobileVia.className = "shelf-meta-via-mobile";
    mobileVia.textContent = `${metaParts.length ? " · " : ""}Via ${place.recommended_by}`;
    meta.append(mobileVia);
  }
  body.append(meta);

  if (place.pass_reason) {
    const passEl = document.createElement("div");
    passEl.className = "place-pass-reason muted tiny";
    passEl.textContent = `Pass reason: ${place.pass_reason}`;
    body.append(passEl);
  }

  const blurb = place.description || place.notes;
  if (blurb) {
    const desc = document.createElement("p");
    desc.className = "tiny";
    desc.textContent = blurb.length > 220 ? `${blurb.slice(0, 218)}...` : blurb;
    body.append(desc);
  }
  if (place.recommended_by) {
    const rec = document.createElement("div");
    rec.className = "muted tiny shelf-via-desktop";
    const viaPrefix = document.createTextNode("Via ");
    const viaBtn = document.createElement("button");
    viaBtn.type = "button";
    viaBtn.className = "inline-icon-link inline-link-btn via-source-btn";
    viaBtn.textContent = place.recommended_by;
    viaBtn.addEventListener("click", () => {
      appHooks.filterByRecommendedSource(place.recommended_by, { preferredMode: "place" });
    });
    rec.append(viaPrefix, viaBtn);
    body.append(rec);
  }

  /** @type {import("toolbox-ui").CardPrimaryAction[]} */
  const primaryActions = [];
  if (place.status === "want") {
    primaryActions.push({
      label: "Mark Visited",
      variant: "primary",
      onClick: async () => {
        await apiJson(`/api/places/${encodeURIComponent(place.id)}`, {
          method: "PATCH",
          body: JSON.stringify({ status: "visited" }),
        });
        await appHooks.refreshAllData();
        appHooks.openPlaceDetailDialog(place.id);
      },
    });
  }
  primaryActions.push({
    label: "Similar",
    onClick: () => {
      appHooks.setMode("place");
      const loc = [place.area, place.city].filter(Boolean).join(", ");
      if (loc) appHooks.selectDiscoverLocation(loc, { persistPrefs: false });
      $("discover-query-input").value = `Spots with a similar vibe to ${place.name}`;
      appHooks.setActiveTab("discover");
      appHooks.runDiscover();
    },
  });

  /** @type {import("toolbox-ui").ActionMenuItem[]} */
  const overflowActions = [];
  const mapsUrl = googleMapsFallbackUrl(place);
  if (mapsUrl) {
    overflowActions.push({
      label: "Google Maps",
      icon: "external",
      href: mapsUrl,
      target: "_blank",
    });
  }

  const actions = createCardActions({
    ariaLabel: `Actions for ${place.name}`,
    moreLabel: `More actions for ${place.name}`,
    primary: primaryActions,
    overflow: overflowActions,
  });

  card.addEventListener("click", (e) => {
    const target = /** @type {Element | null} */ (e.target instanceof Element ? e.target : null);
    if (target?.closest("button, a")) return;
    appHooks.openPlaceDetailDialog(place.id);
  });

  card.append(head, body, actions);
  return card;
}

function _hasActivePlaceFilters() {
  const f = state.placeFilters || {};
  return Boolean(
    f.city ||
      f.area ||
      f.neighborhood ||
      f.category ||
      f.rating ||
      f.tag ||
      f.recommended_by ||
      String(f.q || "").trim(),
  );
}

export function renderPlacesList() {
  const container = $("places-list");
  preserveViewportState(
    $("workspace-main"),
    () => {
      container.replaceChildren();
      if (!state.places.length) {
        const empty = document.createElement("div");
        empty.className = "empty-state";
        const msg = document.createElement("p");
        if (_hasActivePlaceFilters()) {
          msg.textContent = "No matching places.";
          empty.append(msg);
        } else {
          const status = state.placeFilters?.status || "want";
          if (status === "visited") {
            msg.textContent = "No visited places logged yet.";
          } else if (status === "passed") {
            msg.textContent = "No passed places yet.";
          } else {
            msg.textContent = "No places saved yet. Add a spot to start your list.";
          }
          empty.append(msg);
          if (status !== "passed") {
            const addBtn = document.createElement("button");
            addBtn.type = "button";
            addBtn.className = "btn btn-primary btn-sm";
            const sp = document.createElement("span");
            sp.textContent = "Add Place";
            addBtn.append(tbIcon("plus", "sm"), sp);
            addBtn.addEventListener("click", () => appHooks.openAddDialog({ kindHint: "place" }));
            empty.append(addBtn);
          }
        }
        container.append(empty);
        return;
      }
      for (const p of state.places) {
        container.append(buildPlaceCard(p));
      }
    },
    { focusContainer: container },
  );
}

export function destroyLeafletMap() {
  if (_activeTouchCleanup) {
    try {
      _activeTouchCleanup();
    } catch {
      // ignore
    }
    _activeTouchCleanup = null;
  }
  if (_activeLeafletResizeObs) {
    try {
      _activeLeafletResizeObs.disconnect();
    } catch {
      // ignore
    }
    _activeLeafletResizeObs = null;
  }
  if (_activeLeafletGpsLayer) {
    try {
      _activeLeafletGpsLayer.clearLayers();
    } catch {
      // ignore
    }
    _activeLeafletGpsLayer = null;
  }
  if (_activeLeafletLayers) {
    try {
      _activeLeafletLayers.clearLayers();
    } catch {
      // ignore
    }
    _activeLeafletLayers = null;
  }
  if (_activeLeafletMap) {
    try {
      _activeLeafletMap.remove();
    } catch {
      // ignore
    }
    _activeLeafletMap = null;
  }
  _activeLeafletCanvas = null;
  _markersByKey = new Map();
  _lockedBounds = null;
  _hasManualPan = false;
  _lastFitSignature = "";
  _lastFilterSignature = "";
  _hoveredKey = "";
}

function _markProgrammaticMove(ms = 450) {
  _programmaticMoveUntil = Math.max(_programmaticMoveUntil, Date.now() + ms);
}

function _openMapItemDetail(item) {
  if (!item) return;
  if (item.kind === "event") appHooks.openEventDetailDialog(item.id);
  else appHooks.openPlaceDetailDialog(item.id);
}

function _syncMarkerVisualStates(inBoundsKeySet) {
  for (const [key, entry] of _markersByKey.entries()) {
    const el = entry.marker.getElement?.();
    const selected = key === state.mapUi.selectedKey;
    const hovered = key === _hoveredKey;
    const dimmed = Boolean(state.mapUi.boundsFiltered && inBoundsKeySet && !inBoundsKeySet.has(key));

    entry.marker.setZIndexOffset?.(selected ? 600 : hovered ? 450 : entry.item.kind === "event" ? 200 : 0);
    if (el) {
      el.classList.toggle("is-selected", selected);
      el.classList.toggle("is-hovered", hovered);
      el.classList.toggle("is-dimmed", dimmed);
    }
  }
}

function _renderMobilePinSheet(selectedItem, visibleItems = []) {
  const sheet = $("map-mobile-pin-sheet");
  if (!sheet) return;
  sheet.replaceChildren();
  if (!selectedItem) {
    sheet.hidden = true;
    return;
  }
  sheet.hidden = false;

  const pinMeta = getPinStyleMeta(selectedItem);
  const top = document.createElement("div");
  top.className = "sync-card-top";

  const titleWrap = document.createElement("div");
  titleWrap.className = "mobile-pin-title-wrap";
  const st = document.createElement("strong");
  st.textContent = selectedItem.name;
  const badge = document.createElement("span");
  badge.className = pinMeta.badgeClass;
  badge.textContent = pinMeta.badgeLabel;
  titleWrap.append(st, badge);

  const idx = visibleItems.findIndex((i) => i.key === selectedItem.key);
  const countSpan = document.createElement("span");
  countSpan.className = "muted tiny num mobile-pin-counter";
  countSpan.textContent = visibleItems.length ? `${Math.max(1, idx + 1)} / ${visibleItems.length}` : "";
  top.append(titleWrap, countSpan);

  const distText =
    typeof selectedItem.distance_miles === "number"
      ? formatDistanceShort({ distance_miles: selectedItem.distance_miles })
      : "";
  const evSub =
    selectedItem.kind === "place" && selectedItem.raw?.upcoming_events_count > 0
      ? `${selectedItem.raw.upcoming_events_count} upcoming event${selectedItem.raw.upcoming_events_count > 1 ? "s" : ""}`
      : "";
  const metaLine = document.createElement("div");
  metaLine.className = "sync-card-meta";
  metaLine.textContent = [
    selectedItem.category,
    selectedItem.price,
    selectedItem.neighborhood || selectedItem.area,
    distText,
    evSub,
  ]
    .filter(Boolean)
    .join(" · ");

  sheet.append(top, metaLine);
  if (selectedItem.note) {
    const note = document.createElement("div");
    note.className = "sync-card-note";
    note.textContent = selectedItem.note.length > 140 ? `${selectedItem.note.slice(0, 138)}...` : selectedItem.note;
    sheet.append(note);
  }

  const actionsRow = document.createElement("div");
  actionsRow.className = "mobile-pin-actions";

  const openBtn = document.createElement("button");
  openBtn.type = "button";
  openBtn.className = "btn btn-primary btn-sm";
  const oSp = document.createElement("span");
  oSp.textContent = "Open Details";
  openBtn.append(oSp);
  openBtn.addEventListener("click", () => _openMapItemDetail(selectedItem));
  actionsRow.append(openBtn);

  if (visibleItems.length > 1) {
    const listToggleBtn = document.createElement("button");
    listToggleBtn.type = "button";
    listToggleBtn.className = "btn btn-secondary btn-sm";
    listToggleBtn.setAttribute("aria-expanded", String(_mobileMapListOpen));
    const lSp = document.createElement("span");
    lSp.textContent = _mobileMapListOpen ? "Hide List" : `All ${visibleItems.length} Mapped`;
    listToggleBtn.append(lSp);
    listToggleBtn.addEventListener("click", () => {
      _mobileMapListOpen = !_mobileMapListOpen;
      $("places-map-wrap")?.classList.toggle("is-mobile-list-open", _mobileMapListOpen);
      lSp.textContent = _mobileMapListOpen ? "Hide List" : `All ${visibleItems.length} Mapped`;
      listToggleBtn.setAttribute("aria-expanded", String(_mobileMapListOpen));
    });
    actionsRow.append(listToggleBtn);
  }

  sheet.append(actionsRow);
}

function _renderMapOverlayControls(allItems, visibleItems) {
  const evBtn = $("map-toggle-events-btn");
  const evLbl = $("map-toggle-events-label");
  const evCount = _countGeocodedActiveEvents();
  if (evBtn) evBtn.setAttribute("aria-pressed", String(Boolean(state.mapUi.showEvents)));
  if (evLbl) {
    evLbl.textContent = evCount ? `Events (${evCount})` : "Events";
  }

  const hasGps = state.nearMe.lat !== null && state.nearMe.lng !== null;
  const gpsBtn = $("map-toggle-gps-btn");
  const gpsLbl = $("map-toggle-gps-label");
  const radius = Number(state.nearMe.radiusMiles) || 5;
  const radiusLbl = Number.isInteger(radius) ? String(radius) : String(Number(radius.toFixed(1)));
  if (gpsBtn) gpsBtn.setAttribute("aria-pressed", String(Boolean(hasGps && state.mapUi.showGps)));
  if (gpsLbl) {
    gpsLbl.textContent = hasGps ? `GPS Radius (${radiusLbl} mi)` : "GPS Radius";
  }

  const boundsPill = $("map-bounds-filter-btn");
  const resetBtn = $("map-reset-area-btn");
  const listCount = $("map-list-count-label");
  const boundsStatus = $("map-bounds-status");

  if (boundsPill) boundsPill.hidden = !_hasManualPan;
  if (resetBtn) resetBtn.hidden = !state.mapUi.boundsFiltered;

  const placeCount = visibleItems.filter((i) => i.kind === "place").length;
  const eventCount = visibleItems.filter((i) => i.kind === "event").length;

  if (listCount) {
    listCount.replaceChildren();
    const strong = document.createElement("strong");
    strong.className = "num";
    strong.textContent = `${visibleItems.length} item${visibleItems.length === 1 ? "" : "s"}`;
    const suffix = document.createTextNode(state.mapUi.boundsFiltered ? " in map area" : " synced with map");
    listCount.append(strong, suffix);
  }

  if (boundsStatus) {
    if (!allItems.length) {
      boundsStatus.textContent = "No geocoded items";
    } else if (state.mapUi.boundsFiltered) {
      const parts = [`${placeCount} place${placeCount === 1 ? "" : "s"}`];
      if (eventCount) parts.push(`${eventCount} event${eventCount === 1 ? "" : "s"}`);
      boundsStatus.textContent = `Area filter (${parts.join(", ")})`;
    } else {
      boundsStatus.textContent = `All ${allItems.length} pin${allItems.length === 1 ? "" : "s"} in frame`;
    }
  }
}

function _renderSyncList(allItems, visibleItems) {
  const list = $("map-sync-list");
  if (!list) return;

  if (!visibleItems.some((i) => i.key === state.mapUi.selectedKey)) {
    state.mapUi.selectedKey = visibleItems[0]?.key || "";
  }

  const visibleKeySet = new Set(visibleItems.map((i) => i.key));
  _syncMarkerVisualStates(visibleKeySet);
  _renderMapOverlayControls(allItems, visibleItems);

  const selectedItem = visibleItems.find((i) => i.key === state.mapUi.selectedKey) || null;
  _renderMobilePinSheet(selectedItem, visibleItems);

  list.replaceChildren();
  if (!visibleItems.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state map-sync-empty";
    empty.textContent = state.mapUi.boundsFiltered
      ? "No pins inside this map frame. Pan out or reset area filter."
      : "No places or events have map coordinates yet.";
    list.append(empty);
    return;
  }

  for (const item of visibleItems) {
    const pinMeta = getPinStyleMeta(item);
    const isSelected = item.key === state.mapUi.selectedKey;

    const card = document.createElement("article");
    card.className = `sync-card${isSelected ? " is-selected" : ""}${item.kind === "event" ? " is-event" : ""}`;
    card.dataset.mapKey = item.key;
    card.setAttribute("role", "listitem");

    const top = document.createElement("div");
    top.className = "sync-card-top";

    const selectBtn = document.createElement("button");
    selectBtn.type = "button";
    selectBtn.className = "sync-card-select";
    selectBtn.setAttribute("aria-pressed", String(isSelected));
    const title = document.createElement("span");
    title.className = "sync-card-title";
    title.textContent = item.name;
    selectBtn.append(title);

    const badge = document.createElement("span");
    badge.className = pinMeta.badgeClass;
    badge.textContent = pinMeta.badgeLabel;

    top.append(selectBtn, badge);

    const distText =
      typeof item.distance_miles === "number" ? formatDistanceShort({ distance_miles: item.distance_miles }) : "";
    const meta = document.createElement("div");
    meta.className = "sync-card-meta";
    meta.textContent = [item.category, item.price, item.neighborhood || item.area || item.city, distText]
      .filter(Boolean)
      .join(" · ");

    const foot = document.createElement("div");
    foot.className = "sync-card-foot";
    if (item.note) {
      const note = document.createElement("div");
      note.className = "sync-card-note";
      note.textContent = item.note.length > 100 ? `${item.note.slice(0, 98)}...` : item.note;
      foot.append(note);
    }

    const detailsBtn = document.createElement("button");
    detailsBtn.type = "button";
    detailsBtn.className = "btn btn-ghost btn-sm sync-card-detail-btn";
    const dSp = document.createElement("span");
    dSp.textContent = "Details";
    detailsBtn.append(dSp);
    detailsBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      _openMapItemDetail(item);
    });
    foot.append(detailsBtn);

    const selectCard = () => {
      state.mapUi.selectedKey = item.key;
      _syncMarkerVisualStates(visibleKeySet);
      list.querySelectorAll(".sync-card").forEach((el) => {
        const active = el.getAttribute("data-map-key") === item.key;
        el.classList.toggle("is-selected", active);
        el.querySelector(".sync-card-select")?.setAttribute("aria-pressed", String(active));
      });
      _renderMobilePinSheet(item, visibleItems);
      if (_activeLeafletMap) {
        _markProgrammaticMove(550);
        try {
          _activeLeafletMap.panTo([item.lat, item.lng], { animate: !prefersReducedMotion() });
        } catch {
          // ignore
        }
      }
    };

    selectBtn.addEventListener("click", selectCard);
    card.addEventListener("click", (e) => {
      const target = /** @type {Element | null} */ (e.target instanceof Element ? e.target : null);
      if (target?.closest(".sync-card-detail-btn")) return;
      selectCard();
    });
    card.addEventListener("mouseenter", () => {
      if (!isFinePointer()) return;
      _hoveredKey = item.key;
      _syncMarkerVisualStates(visibleKeySet);
    });
    card.addEventListener("mouseleave", () => {
      if (!isFinePointer()) return;
      if (_hoveredKey === item.key) {
        _hoveredKey = "";
        _syncMarkerVisualStates(visibleKeySet);
      }
    });

    card.append(top, meta, foot);
    list.append(card);
  }
}

function _resolveGpsColor() {
  try {
    const val = getComputedStyle(document.documentElement).getPropertyValue("--tb-series-1").trim();
    if (val) return val;
  } catch {
    // ignore
  }
  return "#1b5e91";
}

function _renderGpsOverlay(L) {
  if (!_activeLeafletGpsLayer) return;
  _activeLeafletGpsLayer.clearLayers();
  if (!state.mapUi.showGps || state.nearMe.lat === null || state.nearMe.lng === null) return;

  const color = _resolveGpsColor();
  const radiusMiles = Number(state.nearMe.radiusMiles) || 5;
  const radiusMeters = radiusMiles * 1609.344;
  L.circle([state.nearMe.lat, state.nearMe.lng], {
    radius: radiusMeters,
    color,
    weight: 1.5,
    dashArray: "6 5",
    fillColor: color,
    fillOpacity: 0.08,
    interactive: false,
  }).addTo(_activeLeafletGpsLayer);

  L.circleMarker([state.nearMe.lat, state.nearMe.lng], {
    radius: 6,
    color: "#ffffff",
    weight: 2,
    fillColor: color,
    fillOpacity: 1,
    interactive: false,
  }).addTo(_activeLeafletGpsLayer);
}

export function renderPlacesMap({ preserveViewport = false } = {}) {
  const container = $("places-map-container");
  if (!container) return;

  const filterSig = JSON.stringify(state.placeFilters || {});
  if (filterSig !== _lastFilterSignature) {
    _lastFilterSignature = filterSig;
    state.mapUi.boundsFiltered = false;
    _lockedBounds = null;
    _hasManualPan = false;
    _lastFitSignature = "";
  }

  const allItems = getMappedItems(state.places, _getActiveEventsForMap(), {
    showEvents: state.mapUi.showEvents,
    placeFilters: state.placeFilters,
  });

  if (!allItems.length) {
    destroyLeafletMap();
    container.replaceChildren();
    const empty = document.createElement("div");
    empty.className = "map-empty";
    empty.textContent = "No places here have coordinates yet. Open a place and refresh details.";
    container.append(empty);
    _renderSyncList([], []);
    return;
  }

  if (typeof window.L === "undefined") {
    destroyLeafletMap();
    container.replaceChildren();
    const fallback = document.createElement("div");
    fallback.className = "map-empty";
    fallback.textContent = "Map tiles unavailable offline. Browse synced items below.";
    container.append(fallback);
    _renderSyncList(allItems, allItems);
    return;
  }

  const L = window.L;
  let map = _activeLeafletMap;
  let layerGroup = _activeLeafletLayers;
  const canReuse = Boolean(map && layerGroup && _activeLeafletCanvas && container.contains(_activeLeafletCanvas));

  if (!canReuse) {
    destroyLeafletMap();
    container.replaceChildren();
    const canvas = document.createElement("div");
    canvas.className = "leaflet-canvas";
    container.append(canvas);

    const coarse =
      typeof window.matchMedia === "function" && window.matchMedia("(pointer: coarse)").matches;

    map = L.map(canvas, {
      scrollWheelZoom: false,
      dragging: !coarse,
    });
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 18,
      attribution: "&copy; OpenStreetMap contributors",
    }).addTo(map);
    const gpsGroup = L.layerGroup().addTo(map);
    layerGroup = L.layerGroup().addTo(map);

    if (coarse) {
      const onTouchStart = (e) => {
        if (e.touches && e.touches.length >= 2) {
          map.dragging?.enable();
        } else {
          map.dragging?.disable();
        }
      };
      const onTouchEnd = (e) => {
        if (!e.touches || e.touches.length < 2) {
          map.dragging?.disable();
        }
      };
      canvas.addEventListener("touchstart", onTouchStart, { passive: true });
      canvas.addEventListener("touchend", onTouchEnd, { passive: true });
      canvas.addEventListener("touchcancel", onTouchEnd, { passive: true });
      _activeTouchCleanup = () => {
        canvas.removeEventListener("touchstart", onTouchStart);
        canvas.removeEventListener("touchend", onTouchEnd);
        canvas.removeEventListener("touchcancel", onTouchEnd);
      };
    }

    const onUserPanOrZoom = () => {
      if (Date.now() < _programmaticMoveUntil) return;
      _hasManualPan = true;
      const pill = $("map-bounds-filter-btn");
      if (pill) pill.hidden = false;
    };
    map.on("dragend", onUserPanOrZoom);
    map.on("zoomend", onUserPanOrZoom);

    _activeLeafletMap = map;
    _activeLeafletLayers = layerGroup;
    _activeLeafletGpsLayer = gpsGroup;
    _activeLeafletCanvas = canvas;
    _activeLeafletResizeObs = observeResize(container, () => {
      invalidateLeafletMap();
    });
  } else {
    layerGroup.clearLayers();
  }

  _markersByKey = new Map();
  _renderGpsOverlay(L);

  const bounds = [];
  for (const item of allItems) {
    const pinMeta = getPinStyleMeta(item);
    const safeCode = /^[A-Z]$/.test(pinMeta.code) ? pinMeta.code : "O";
    const icon = L.divIcon({
      className: `radar-pin-wrap radar-pin-${pinMeta.variant}`,
      html: `<span class="radar-pin-shape"><span class="radar-pin-code">${safeCode}</span></span>`,
      iconSize: [44, 44],
      iconAnchor: [22, 22],
    });
    const marker = L.marker([item.lat, item.lng], {
      icon,
      title: item.name,
      alt: item.name,
      keyboard: true,
    }).addTo(layerGroup);

    const markerEl = marker.getElement?.();
    if (markerEl) {
      markerEl.setAttribute("role", "button");
      markerEl.setAttribute("aria-label", `${item.name}, ${item.category}`);
    }

    marker.on("click", () => {
      const wasDimmed =
        state.mapUi.boundsFiltered &&
        _lockedBounds &&
        !filterItemsByBounds([item], _lockedBounds).length;
      if (wasDimmed) {
        state.mapUi.boundsFiltered = false;
        _lockedBounds = null;
        _hasManualPan = false;
      }
      state.mapUi.selectedKey = item.key;
      const curVisible = state.mapUi.boundsFiltered
        ? filterItemsByBounds(allItems, _lockedBounds)
        : allItems;
      _renderSyncList(allItems, curVisible);
      const escKey =
        typeof CSS !== "undefined" && typeof CSS.escape === "function"
          ? CSS.escape(item.key)
          : String(item.key).replace(/["\\]/g, "\\$&");
      const cardEl = $("map-sync-list")?.querySelector(`[data-map-key="${escKey}"]`);
      if (cardEl) scrollIntoViewSafe(cardEl, { block: "nearest" });
    });

    _markersByKey.set(item.key, { marker, item });
    bounds.push([item.lat, item.lng]);
  }

  const fitSig = allItems.map((i) => i.key).join("|");
  if (!preserveViewport && !state.mapUi.boundsFiltered && fitSig !== _lastFitSignature) {
    _lastFitSignature = fitSig;
    _hasManualPan = false;
    _markProgrammaticMove(600);
    if (bounds.length === 1) {
      map.setView(bounds[0], 14);
    } else {
      map.fitBounds(bounds, { padding: [36, 36], maxZoom: 14 });
    }
  }

  const visibleItems = state.mapUi.boundsFiltered
    ? filterItemsByBounds(allItems, _lockedBounds)
    : allItems;
  _renderSyncList(allItems, visibleItems);

  requestAnimationFrame(() => {
    try {
      if (_activeLeafletMap === map) map.invalidateSize();
    } catch {
      // ignore
    }
  });
}

export function setPlacesView(nextView) {
  const valid = ["list", "neighborhoods", "map"].includes(nextView) ? nextView : "list";
  state.placesView = valid;

  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#places-view-toggle button")
  ).forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.placesView === valid));
  });

  const isMap = valid === "map";
  const isNb = valid === "neighborhoods";
  const isList = valid === "list";

  $("places-map-wrap").hidden = !isMap;
  $("places-neighborhoods-wrap").hidden = !isNb;
  $("places-list").hidden = !isList;
  const savedPlacesView = $("saved-places-view");
  if (savedPlacesView) {
    savedPlacesView.dataset.placesView = valid;
    if (!isNb) savedPlacesView.classList.remove("is-pocket-sheet-open");
  }
  if (!isMap) {
    _mobileMapListOpen = false;
    $("places-map-wrap")?.classList.remove("is-mobile-list-open");
  }
  const statusToggle = $("places-status-toggle");
  if (statusToggle) statusToggle.hidden = isNb;

  const prevRating = state.placeFilters.rating;
  appHooks.renderFacetSelects();
  const ratingCleared = Boolean(prevRating && !state.placeFilters.rating);

  if (isMap) {
    if (ratingCleared) void appHooks.loadPlaces();
    else renderPlacesMap();
  } else {
    destroyLeafletMap();
    if (isList && ratingCleared) void appHooks.loadPlaces();
  }

  if (isNb) {
    appHooks.renderNeighborhoodsView();
    if (state.placeFilters.status !== "all" && !state.gazetteerPlaces) {
      void appHooks.loadGazetteerPlaces();
    }
  }
}

export function wirePlacesViewEvents() {
  /** @type {NodeListOf<HTMLElement>} */ (
    document.querySelectorAll("#places-view-toggle button")
  ).forEach((btn) => {
    btn.addEventListener("click", () => setPlacesView(btn.dataset.placesView));
  });

  $("map-toggle-events-btn")?.addEventListener("click", () => {
    state.mapUi.showEvents = !state.mapUi.showEvents;
    renderPlacesMap({ preserveViewport: true });
  });

  $("map-toggle-gps-btn")?.addEventListener("click", () => {
    const hasGps = state.nearMe.lat !== null && state.nearMe.lng !== null;
    if (!hasGps) {
      state.mapUi.showGps = true;
      appHooks.requestNowNearbyPlaces({
        triggerBtn: $("map-toggle-gps-btn"),
        onSuccess: () => renderPlacesMap({ preserveViewport: true }),
      });
      return;
    }
    state.mapUi.showGps = !state.mapUi.showGps;
    renderPlacesMap({ preserveViewport: true });
  });

  $("map-bounds-filter-btn")?.addEventListener("click", () => {
    if (!_activeLeafletMap) return;
    _lockedBounds = _activeLeafletMap.getBounds();
    state.mapUi.boundsFiltered = true;
    _hasManualPan = false;
    const allItems = getMappedItems(state.places, _getActiveEventsForMap(), {
      showEvents: state.mapUi.showEvents,
      placeFilters: state.placeFilters,
    });
    const visible = filterItemsByBounds(allItems, _lockedBounds);
    _renderSyncList(allItems, visible);
  });

  $("map-reset-area-btn")?.addEventListener("click", () => {
    _lockedBounds = null;
    state.mapUi.boundsFiltered = false;
    _hasManualPan = false;
    _lastFitSignature = "";
    renderPlacesMap({ preserveViewport: false });
  });

  $("map-mobile-filters-btn")?.addEventListener("click", () => {
    $("places-filters-toggle-btn")?.click();
  });
}
