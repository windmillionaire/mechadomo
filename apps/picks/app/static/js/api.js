/* Picks — JSON Transport Helper & Full Workspace Data Refresh */

import { getTimezoneHeaders, showToast } from "toolbox-ui";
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
    appHooks.showAuthGate?.();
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
    const err = /** @type {Error & { status?: number }} */ (
      new Error(data.detail || data.error || `Request failed (${res.status})`)
    );
    err.status = res.status;
    throw err;
  }
  return data;
}

export async function refreshAllData() {
  try {
    const data = await apiJson(`/api/taste?medium=${encodeURIComponent(state.medium)}`);
    state.taste = data.taste;
    state.trails = data.trails || [];
    state.sync = data.sync || state.sync;
    if (state.activeTrail && !state.trails.some((t) => t.id === state.activeTrail.id)) {
      state.activeTrail = null;
      state.activeStepId = "";
      appHooks.syncHash?.({ push: false });
    }
    appHooks.renderSyncBadges?.();
    appHooks.renderExploreView?.();
    appHooks.renderShelfFilterControls?.();
    appHooks.updateCountsUi?.();
    if (state.tab === "shelf") {
      await appHooks.loadShelf?.();
    }
  } catch (err) {
    showToast(err.message || "Failed to load data.", { tone: "danger" });
  }
}
