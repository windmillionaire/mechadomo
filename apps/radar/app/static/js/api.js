/* Radar — JSON Fetch Wrapper & Shared Data Loaders */

import { getTimezoneHeaders } from "toolbox-ui";
import { localTodayIso } from "./dates.js";
import { appHooks, state } from "./state.js";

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
  if (f.q.trim()) params.set("q", f.q.trim());
  if (state.nearMe.lat !== null && state.nearMe.lng !== null) {
    params.set("lat", String(state.nearMe.lat));
    params.set("lng", String(state.nearMe.lng));
  }
  const data = await apiJson(`/api/places?${params.toString()}`);
  state.places = data.places || [];
  appHooks.renderPlacesList();
  if (state.placesView === "map" && state.tab === "saved" && state.mode === "place") {
    appHooks.renderPlacesMap();
  }
}

export async function loadEvents() {
  const f = state.eventFilters;
  const params = new URLSearchParams({
    today: localTodayIso(),
    window: f.month ? "all" : f.window || "active",
  });
  if (f.month) params.set("month", f.month);
  if (f.city) params.set("city", f.city);
  if (f.area) params.set("area", f.area);
  if (f.category) params.set("category", f.category);
  if (f.status && f.status !== "all") params.set("status", f.status);
  if (f.q.trim()) params.set("q", f.q.trim());
  const data = await apiJson(`/api/events?${params.toString()}`);
  state.events = data.events || [];
  appHooks.renderEventsTimeline();
}

export async function refreshAllData() {
  await Promise.all([loadFacets(), loadNowData(), loadPlaces(), loadEvents(), loadTasteSummary()]);
}
