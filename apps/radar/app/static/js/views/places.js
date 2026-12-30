/* Radar — Tab 2 (Saved): Places List & Leaflet Map */

import { observeResize, preserveViewportState, tbIcon } from "toolbox-ui";
import { apiJson } from "../api.js";
import {
  $,
  formatDistanceShort,
  formatLocationLabel,
  googleMapsFallbackUrl,
} from "../dom.js";
import { appHooks, state } from "../state.js";

let _activeLeafletMap = null;
let _activeLeafletLayers = null;
let _activeLeafletCanvas = null;
let _activeLeafletResizeObs = null;

export function invalidateLeafletMap() {
  if (!_activeLeafletMap) return;
  try {
    _activeLeafletMap.invalidateSize();
  } catch {
    // ignore
  }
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
  titleBtn.textContent = place.name;
  titleBtn.addEventListener("click", () => appHooks.openPlaceDetailDialog(place.id));
  head.append(titleBtn);

  if (place.rating) {
    const rBadge = document.createElement("span");
    rBadge.className =
      place.rating === "Great" ? "badge pill-ok" : place.rating === "Bad" ? "badge pill-danger" : "badge";
    rBadge.textContent = place.rating;
    head.append(rBadge);
  }
  if (place.status === "visited" && place.visit_count > 1) {
    const vPill = document.createElement("span");
    vPill.className = "badge badge-quiet";
    vPill.textContent = `Visited ${place.visit_count}x`;
    head.append(vPill);
  }
  if (place.business_status === "permanently_closed") {
    const cPill = document.createElement("span");
    cPill.className = "badge pill-danger";
    cPill.textContent = "Permanently Closed";
    head.append(cPill);
  } else if (place.business_status === "temporarily_closed") {
    const cPill = document.createElement("span");
    cPill.className = "badge pill-warn";
    cPill.textContent = "Temp. Closed";
    head.append(cPill);
  }
  if (place.upcoming_events_count > 0) {
    const ePill = document.createElement("span");
    ePill.className = "badge pill-warn";
    ePill.textContent = `${place.upcoming_events_count} upcoming event${place.upcoming_events_count > 1 ? "s" : ""}`;
    head.append(ePill);
  }

  const body = document.createElement("div");
  body.className = "shelf-item-body";

  const metaParts = [
    place.category,
    place.price_level,
    formatLocationLabel(place),
    typeof place.distance_miles === "number" ? formatDistanceShort({ distance_miles: place.distance_miles }) : "",
    ...(place.tags || []).slice(0, 3),
  ].filter(Boolean);
  const meta = document.createElement("div");
  meta.className = "muted tiny";
  meta.textContent = metaParts.join(" · ");
  body.append(meta);

  const blurb = place.description || place.notes;
  if (blurb) {
    const desc = document.createElement("p");
    desc.className = "tiny";
    desc.textContent = blurb.length > 220 ? `${blurb.slice(0, 218)}...` : blurb;
    body.append(desc);
  }
  if (place.recommended_by) {
    const rec = document.createElement("div");
    rec.className = "muted tiny";
    rec.textContent = `Via ${place.recommended_by}`;
    body.append(rec);
  }

  const actions = document.createElement("div");
  actions.className = "shelf-item-actions";

  if (place.status === "want") {
    const visBtn = document.createElement("button");
    visBtn.type = "button";
    visBtn.className = "btn btn-primary btn-sm";
    const sp = document.createElement("span");
    sp.textContent = "Mark Visited";
    visBtn.append(sp);
    visBtn.addEventListener("click", async () => {
      await apiJson(`/api/places/${encodeURIComponent(place.id)}`, {
        method: "PATCH",
        body: JSON.stringify({ status: "visited" }),
      });
      await appHooks.refreshAllData();
      appHooks.openPlaceDetailDialog(place.id);
    });
    actions.append(visBtn);
  }

  const simBtn = document.createElement("button");
  simBtn.type = "button";
  simBtn.className = "btn btn-ghost btn-sm";
  const simSp = document.createElement("span");
  simSp.textContent = "Similar";
  simBtn.append(simSp);
  simBtn.addEventListener("click", () => {
    appHooks.setMode("place");
    const loc = [place.area, place.city].filter(Boolean).join(", ");
    if (loc) appHooks.selectDiscoverLocation(loc, { persistPrefs: false });
    $("discover-query-input").value = `Spots with a similar vibe to ${place.name}`;
    appHooks.setActiveTab("discover");
    appHooks.runDiscover();
  });
  actions.append(simBtn);

  const detailBtn = document.createElement("button");
  detailBtn.type = "button";
  detailBtn.className = "btn btn-ghost btn-sm";
  const detSp = document.createElement("span");
  detSp.textContent = "Details";
  detailBtn.append(detSp);
  detailBtn.addEventListener("click", () => appHooks.openPlaceDetailDialog(place.id));
  actions.append(detailBtn);

  const mapsUrl = googleMapsFallbackUrl(place);
  if (mapsUrl) {
    const a = document.createElement("a");
    a.className = "btn btn-ghost btn-sm";
    a.href = mapsUrl;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    const sp = document.createElement("span");
    sp.textContent = "Maps";
    a.append(sp, tbIcon("external", "sm"));
    actions.append(a);
  }

  card.append(head, actions, body);
  return card;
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
        empty.textContent = "No matching places yet. Use + to add a spot or try Discover.";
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
  if (_activeLeafletResizeObs) {
    try {
      _activeLeafletResizeObs.disconnect();
    } catch {
      // ignore
    }
    _activeLeafletResizeObs = null;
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
}

export function renderPlacesMap() {
  const container = $("places-map-container");

  const valid = state.places.filter(
    (p) => typeof p.lat === "number" && typeof p.lng === "number" && !Number.isNaN(p.lat) && !Number.isNaN(p.lng),
  );
  if (!valid.length) {
    destroyLeafletMap();
    container.replaceChildren();
    const empty = document.createElement("div");
    empty.className = "map-empty";
    empty.textContent =
      "No places in this filter have coordinates yet. Add a place with + or click Refresh Places Info.";
    container.append(empty);
    return;
  }
  if (typeof window.L === "undefined") {
    destroyLeafletMap();
    container.replaceChildren();
    const fallback = document.createElement("div");
    fallback.className = "map-empty";
    fallback.textContent = "Leaflet map tiles unavailable right now. Use the Maps links on each place card.";
    container.append(fallback);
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

    map = L.map(canvas, { scrollWheelZoom: false });
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 18,
      attribution: "&copy; OpenStreetMap contributors",
    }).addTo(map);
    layerGroup = L.layerGroup().addTo(map);

    _activeLeafletMap = map;
    _activeLeafletLayers = layerGroup;
    _activeLeafletCanvas = canvas;
    _activeLeafletResizeObs = observeResize(container, () => {
      invalidateLeafletMap();
    });
  } else {
    layerGroup.clearLayers();
  }

  const bounds = [];
  for (const p of valid) {
    const fill = p.status === "visited" ? (p.rating === "Great" ? "#1e663b" : "#0e6478") : "#9b1c31";
    const marker = L.circleMarker([p.lat, p.lng], {
      radius: p.rating === "Great" ? 9 : 7,
      fillColor: fill,
      color: "#ffffff",
      weight: 2,
      opacity: 1,
      fillOpacity: 0.92,
    }).addTo(layerGroup);

    const pop = document.createElement("div");
    pop.className = "map-popup";
    const strong = document.createElement("strong");
    strong.textContent = p.name;
    const sub = document.createElement("div");
    sub.className = "map-popup-sub";
    sub.textContent = [p.category, formatLocationLabel(p), p.rating].filter(Boolean).join(" · ");
    pop.append(strong, sub);

    const openBtn = document.createElement("button");
    openBtn.type = "button";
    openBtn.className = "btn btn-secondary btn-sm";
    const oSp = document.createElement("span");
    oSp.textContent = "Open Details";
    openBtn.append(oSp);
    openBtn.addEventListener("click", () => appHooks.openPlaceDetailDialog(p.id));
    pop.append(openBtn);

    marker.bindPopup(pop);
    bounds.push([p.lat, p.lng]);
  }

  if (bounds.length === 1) {
    map.setView(bounds[0], 14);
  } else {
    map.fitBounds(bounds, { padding: [36, 36], maxZoom: 14 });
  }
  requestAnimationFrame(() => {
    try {
      if (_activeLeafletMap === map) map.invalidateSize();
    } catch {
      // ignore
    }
  });
}

export function wirePlacesViewEvents() {
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#places-view-toggle button")).forEach((btn) => {
    btn.addEventListener("click", () => {
      state.placesView = btn.dataset.placesView;
      document.querySelectorAll("#places-view-toggle button").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
      const isMap = state.placesView === "map";
      $("places-map-wrap").hidden = !isMap;
      $("places-list").hidden = isMap;
      if (isMap) renderPlacesMap();
      else destroyLeafletMap();
    });
  });
}
