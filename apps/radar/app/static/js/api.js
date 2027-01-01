/* Radar — JSON Fetch Wrapper & Shared Data Loaders */

import { createQueryEpoch, getTimezoneHeaders } from "toolbox-ui";
import { localTodayIso } from "./dates.js";
import { ARCHIVE_EVENT_STATUSES, appHooks, state } from "./state.js";

const _placesEpoch = createQueryEpoch();
const _allPlacesEpoch = createQueryEpoch();
const _gazetteerEpoch = createQueryEpoch();
const _eventsEpoch = createQueryEpoch();
/** @type {Promise<any[]> | null} */
let _allPlacesInFlight = null;

export async function apiJson(path, options = {}) {
  /** @type {RequestInit} */
  const opts = {
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      ...getTimezoneHeaders(state.suitePrefs),
      ...options.headers,
    },
    ...options,
  };
  const res = await fetch(path, opts);
  if (res.status === 401) {
    appHooks.showAuthGate();
    throw new Error("Sign in required.");
  }
  const text = await res.text();
  let data = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { detail: text };
  }
  if (!res.ok) {
    throw new Error(data.detail || data.error || `Request failed (${res.status})`);
  }
  return data;
}

export async function loadTasteSummary() {
  try {
    state.tasteSummary = await apiJson("/api/taste");
    appHooks.renderDiscoverHome();
    if (state.placesView === "neighborhoods" && state.tab === "saved" && state.mode === "place") {
      appHooks.renderNeighborhoodsView();
    }
  } catch {
    // ignore transient error
  }
}

export async function loadFacets() {
  try {
    state.facets = await apiJson("/api/facets");
    appHooks.renderFacetSelects();
    appHooks.renderDiscoverAreaChips();
  } catch {
    // ignore transient error
  }
}

export async function loadNowData() {
  const params = new URLSearchParams({ today: localTodayIso() });
  if (state.nearMe.lat !== null && state.nearMe.lng !== null) {
    params.set("lat", String(state.nearMe.lat));
    params.set("lng", String(state.nearMe.lng));
    params.set("radius_miles", String(state.nearMe.radiusMiles));
  }
  state.nowData = await apiJson(`/api/now?${params.toString()}`);
  appHooks.renderNowTab();
}

function _isUnfilteredPlaceFacets(f) {
  return (
    !f.city &&
    !f.area &&
    !f.neighborhood &&
    !f.category &&
    !f.rating &&
    !f.tag &&
    !f.recommended_by &&
    !String(f.q || "").trim()
  );
}

export async function ensureAllPlacesLoaded({ force = false } = {}) {
  if (!force && Array.isArray(state.allPlaces)) {
    return state.allPlaces;
  }
  if (!force && _allPlacesInFlight) {
    return _allPlacesInFlight;
  }
  const token = _allPlacesEpoch.next();
  const req = (async () => {
    try {
      const data = await apiJson("/api/places?status=all", { signal: token.signal });
      if (token.isCurrent() && Array.isArray(data?.places)) {
        state.allPlaces = data.places;
        return state.allPlaces;
      }
    } catch {
      // Offline / transient fallback: preserve best cached places
    } finally {
      if (_allPlacesInFlight === req) _allPlacesInFlight = null;
    }
    const byId = new Map();
    for (const p of [...(state.allPlaces || []), ...(state.gazetteerPlaces || []), ...(state.places || [])]) {
      if (p?.id && !byId.has(p.id)) byId.set(p.id, p);
    }
    return Array.from(byId.values());
  })();
  _allPlacesInFlight = req;
  return req;
}

export async function loadGazetteerPlaces() {
  const f = state.placeFilters;
  const params = new URLSearchParams({ status: "all" });
  if (f.city) params.set("city", f.city);
  if (f.area) params.set("area", f.area);
  if (f.neighborhood) params.set("neighborhood", f.neighborhood);
  if (f.category) params.set("category", f.category);
  if (f.rating) params.set("rating", f.rating);
  if (f.tag) params.set("tag", f.tag);
  if (f.recommended_by) params.set("recommended_by", f.recommended_by);
  if (f.q.trim()) params.set("q", f.q.trim());
  if (state.nearMe.lat !== null && state.nearMe.lng !== null) {
    params.set("lat", String(state.nearMe.lat));
    params.set("lng", String(state.nearMe.lng));
  }
  const token = _gazetteerEpoch.next();
  try {
    const data = await apiJson(`/api/places?${params.toString()}`, { signal: token.signal });
    if (!token.isCurrent()) return;
    state.gazetteerPlaces = data.places || [];
    if (_isUnfilteredPlaceFacets(f)) {
      state.allPlaces = state.gazetteerPlaces;
    }
  } catch {
    if (!token.isCurrent()) return;
    // Offline fallback: retain existing gazetteerPlaces or synthesize from cached state
  }
  if (state.placesView === "neighborhoods" && state.tab === "saved" && state.mode === "place") {
    appHooks.renderNeighborhoodsView();
  }
}

export async function loadPlaces() {
  const f = state.placeFilters;
  const params = new URLSearchParams();
  if (f.status) params.set("status", f.status);
  if (f.city) params.set("city", f.city);
  if (f.area) params.set("area", f.area);
  if (f.neighborhood) params.set("neighborhood", f.neighborhood);
  if (f.category) params.set("category", f.category);
  if (f.rating) params.set("rating", f.rating);
  if (f.tag) params.set("tag", f.tag);
  if (f.recommended_by) params.set("recommended_by", f.recommended_by);
  if (f.q.trim()) params.set("q", f.q.trim());
  if (state.nearMe.lat !== null && state.nearMe.lng !== null) {
    params.set("lat", String(state.nearMe.lat));
    params.set("lng", String(state.nearMe.lng));
  }
  const token = _placesEpoch.next();
  const data = await apiJson(`/api/places?${params.toString()}`, { signal: token.signal });
  if (!token.isCurrent()) return;
  state.places = data.places || [];
  if (f.status === "all") {
    state.gazetteerPlaces = state.places;
    if (_isUnfilteredPlaceFacets(f)) {
      state.allPlaces = state.places;
    }
  } else {
    state.gazetteerPlaces = null;
  }
  appHooks.renderPlacesList();
  if (state.tab === "saved" && state.mode === "place") {
    if (state.placesView === "map") {
      appHooks.renderPlacesMap();
    } else if (state.placesView === "neighborhoods") {
      if (f.status === "all") appHooks.renderNeighborhoodsView();
      else void loadGazetteerPlaces();
    }
  }
}

function _isDefaultActiveEventFilter(f) {
  return (
    !f.month &&
    (f.window || "active") === "active" &&
    !f.city &&
    !f.area &&
    !f.neighborhood &&
    !f.category &&
    (!f.status || f.status === "all") &&
    !f.rating &&
    !f.tag &&
    !f.recommended_by &&
    !String(f.q || "").trim()
  );
}

export async function loadEvents() {
  const f = state.eventFilters;
  const curWindow = f.window || "active";
  const isArchiveStatus = ARCHIVE_EVENT_STATUSES.has(f.status);
  const expandWindowForAttr =
    Boolean(f.rating || f.recommended_by || isArchiveStatus) && curWindow !== "archive";
  const effWindow = f.month ? "all" : expandWindowForAttr ? "all" : curWindow;
  const params = new URLSearchParams({
    today: localTodayIso(),
    window: effWindow,
  });
  if (f.month) params.set("month", f.month);
  if (f.city) params.set("city", f.city);
  if (f.area) params.set("area", f.area);
  if (f.neighborhood) params.set("neighborhood", f.neighborhood);
  if (f.category) params.set("category", f.category);
  if (f.status && f.status !== "all") params.set("status", f.status);
  if (f.rating) params.set("rating", f.rating);
  if (f.tag) params.set("tag", f.tag);
  if (f.recommended_by) params.set("recommended_by", f.recommended_by);
  if (f.q.trim()) params.set("q", f.q.trim());
  if (state.nearMe.lat !== null && state.nearMe.lng !== null) {
    params.set("lat", String(state.nearMe.lat));
    params.set("lng", String(state.nearMe.lng));
  }
  const token = _eventsEpoch.next();
  const data = await apiJson(`/api/events?${params.toString()}`, { signal: token.signal });
  if (!token.isCurrent()) return;
  state.events = data.events || [];
  if (_isDefaultActiveEventFilter(f)) {
    state.activeEvents = state.events;
  }
  appHooks.renderEventsTimeline();
  if (state.tab === "saved" && state.mode === "place") {
    if (state.placesView === "map") appHooks.renderPlacesMap();
    else if (state.placesView === "neighborhoods") appHooks.renderNeighborhoodsView();
  }
}

export async function refreshAllData() {
  state.allPlaces = null;
  _allPlacesInFlight = null;
  _allPlacesEpoch.abort();
  const tasks = [loadFacets(), loadNowData(), loadPlaces(), loadEvents(), loadTasteSummary()];
  if (state.placesView === "neighborhoods" && state.placeFilters.status !== "all") {
    tasks.push(loadGazetteerPlaces());
  }
  await Promise.all(tasks);
}
