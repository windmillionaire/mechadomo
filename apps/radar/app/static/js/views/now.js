/* Radar — Tab 1: NOW Renderer (Mode-Aware: Nearby Saved Places OR Upcoming Events) */

import { showToast, tbIcon } from "toolbox-ui";
import { apiJson } from "../api.js";
import { formatEventDateLabel } from "../dates.js";
import {
  $,
  createRatingBtn,
  formatLocationLabel,
  setBtnLoading,
  setCountBadge,
} from "../dom.js";
import { RATING_TIERS, appHooks, state } from "../state.js";
import { buildEventCard } from "./events.js";
import { buildPlaceCard } from "./places.js";

export async function tryAutoLocateNearbyPlaces() {
  if (state.nearMe.autoChecked || state.nearMe.lat !== null) return;
  state.nearMe.autoChecked = true;
  if (!navigator.geolocation || !navigator.permissions?.query) return;
  try {
    const perm = await navigator.permissions.query({ name: "geolocation" });
    if (perm.state === "granted") {
      requestNowNearbyPlaces({ silent: true });
    }
  } catch {
    // browser does not support geolocation permission query — wait for user tap
  }
}

export function requestNowNearbyPlaces({ triggerBtn = null, silent = false } = {}) {
  if (!navigator.geolocation) {
    if (!silent) showToast("Browser geolocation is unavailable on this device.", { tone: "warm" });
    return;
  }
  if (triggerBtn) setBtnLoading(triggerBtn, true);
  navigator.geolocation.getCurrentPosition(
    async (pos) => {
      state.nearMe.lat = Number(pos.coords.latitude.toFixed(6));
      state.nearMe.lng = Number(pos.coords.longitude.toFixed(6));
      if (triggerBtn) setBtnLoading(triggerBtn, false);
      await Promise.all([appHooks.loadNowData(), appHooks.loadPlaces()]);
    },
    (err) => {
      if (triggerBtn) setBtnLoading(triggerBtn, false);
      if (!silent) {
        showToast(err.message || "Location permission was denied.", { tone: "warm" });
      }
    },
    { enableHighAccuracy: false, timeout: 10000, maximumAge: 60000 },
  );
}

function buildWrapupRow(ev) {
  const row = document.createElement("article");
  row.className = "shelf-item-card is-wrapup";

  const head = document.createElement("div");
  head.className = "shelf-item-head";
  const title = document.createElement("span");
  title.className = "shelf-item-title";
  title.textContent = ev.title;
  head.append(title);

  const body = document.createElement("div");
  body.className = "shelf-item-body";
  const sub = document.createElement("div");
  sub.className = "muted tiny";
  sub.textContent = [formatEventDateLabel(ev), ev.venue_name, formatLocationLabel(ev)].filter(Boolean).join(" · ");
  body.append(sub);

  const actions = document.createElement("div");
  actions.className = "shelf-item-actions";

  for (const tier of RATING_TIERS) {
    const btn = createRatingBtn(tier, { className: "rating-btn rating-btn-sm" });
    btn.title = `Mark Attended (${tier.label})`;
    btn.addEventListener("click", async () => {
      await apiJson(`/api/events/${encodeURIComponent(ev.id)}`, {
        method: "PATCH",
        body: JSON.stringify({ status: "attended", rating: tier.value, wrapup_dismissed: true }),
      });
      await appHooks.refreshAllData();
    });
    actions.append(btn);
  }

  const missBtn = document.createElement("button");
  missBtn.type = "button";
  missBtn.className = "btn btn-ghost btn-sm";
  const mSp = document.createElement("span");
  mSp.textContent = "Missed";
  missBtn.append(mSp);
  missBtn.addEventListener("click", async () => {
    await apiJson(`/api/events/${encodeURIComponent(ev.id)}`, {
      method: "PATCH",
      body: JSON.stringify({ status: "missed", wrapup_dismissed: true }),
    });
    showToast(`Marked "${ev.title}" as Missed.`, { tone: "accent" });
    await appHooks.refreshAllData();
  });

  const dismissBtn = document.createElement("button");
  dismissBtn.type = "button";
  dismissBtn.className = "btn-icon";
  dismissBtn.setAttribute("aria-label", `Dismiss wrap-up for ${ev.title}`);
  dismissBtn.append(tbIcon("close", "sm"));
  dismissBtn.addEventListener("click", async () => {
    await apiJson(`/api/events/${encodeURIComponent(ev.id)}`, {
      method: "PATCH",
      body: JSON.stringify({ wrapup_dismissed: true }),
    });
    await appHooks.loadNowData();
  });

  actions.append(missBtn, dismissBtn);
  row.append(head, actions, body);
  return row;
}

function formatRadiusMiles(miles) {
  const num = Number(miles);
  const clean = Number.isFinite(num) && num >= 0.5 && num <= 50 ? num : 5;
  const label = Number.isInteger(clean) ? String(clean) : String(Number(clean.toFixed(1)));
  return { num: clean, label, unit: clean === 1 ? "mile" : "miles", titleUnit: clean === 1 ? "Mile" : "Miles" };
}

export function renderNowTab() {
  const data = state.nowData;
  if (!data) return;

  const radius = formatRadiusMiles(state.nearMe.radiusMiles);
  const promptText = $("now-location-prompt-text");
  if (promptText) {
    promptText.textContent = `Share your location to show saved places within ${radius.label} ${radius.unit} (checked locally, no external calls).`;
  }
  const nearHeading = $("now-nearby-heading");
  if (nearHeading) {
    nearHeading.textContent = `Within ${radius.label} ${radius.titleUnit}`;
  }

  const counts = data.counts || {};
  const pWant = counts.places_want || 0;
  const pVisited = counts.places_visited || 0;
  const pPassed = counts.places_passed || 0;
  const pTotal = pWant + pVisited + pPassed;

  appHooks.updateSavedCountBadge();
  setCountBadge($("pill-places-want-count"), pWant);
  setCountBadge($("pill-places-visited-count"), pVisited);
  setCountBadge($("pill-places-passed-count"), pPassed);

  const pSub = $("places-subheading");
  if (pSub) {
    pSub.textContent = `${pTotal} place${pTotal === 1 ? "" : "s"} tracked (${pVisited} visited, ${pWant} want to go)`;
  }
  const eSub = $("events-subheading");
  if (eSub) {
    const activeEv = counts.events_active || 0;
    const goingEv = counts.events_ticketed || 0;
    eSub.textContent = `${activeEv} upcoming/ongoing event${activeEv === 1 ? "" : "s"}${goingEv ? ` (${goingEv} going)` : ""}`;
  }

  const wrapCount = counts.needs_wrapup || 0;
  setCountBadge($("count-wrapup"), wrapCount);
  $("count-wrapup").hidden = wrapCount === 0;

  // ── Now: Places View ──
  const hasLoc = state.nearMe.lat !== null && state.nearMe.lng !== null;
  $("now-location-prompt").hidden = hasLoc;
  $("now-nearby-section").hidden = !hasLoc;
  $("now-locate-label").textContent = hasLoc ? "Refresh" : "Find Nearby";

  const nearList = $("now-nearby-list");
  nearList.replaceChildren();
  if (hasLoc) {
    const nearPlaces = data.nearby_places || [];
    $("now-nearby-meta").textContent = `${nearPlaces.length} saved place${nearPlaces.length === 1 ? "" : "s"}`;
    if (!nearPlaces.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = `No saved places within ${radius.label} ${radius.unit}.`;
      nearList.append(empty);
    } else {
      for (const p of nearPlaces) {
        nearList.append(buildPlaceCard(p));
      }
    }
  }

  const recentList = $("now-recent-places-list");
  recentList.replaceChildren();
  const recentWant = data.recent_want_places || [];
  if (recentWant.length) {
    for (const p of recentWant) {
      recentList.append(buildPlaceCard(p));
    }
  } else {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "No Want-to-Go places saved yet.";
    recentList.append(empty);
  }

  // ── Now: Events View ──
  const wrapSec = $("now-wrapup-section");
  const wrapList = $("now-wrapup-list");
  wrapList.replaceChildren();
  if (data.needs_wrapup?.length) {
    wrapSec.hidden = false;
    for (const ev of data.needs_wrapup) {
      wrapList.append(buildWrapupRow(ev));
    }
  } else {
    wrapSec.hidden = true;
  }

  const closeSec = $("now-closing-section");
  const closeList = $("now-closing-list");
  closeList.replaceChildren();
  if (data.closing_soon?.length) {
    closeSec.hidden = false;
    for (const ev of data.closing_soon) {
      closeList.append(buildEventCard(ev));
    }
  } else {
    closeSec.hidden = true;
  }

  const upList = $("now-upcoming-list");
  upList.replaceChildren();
  if (data.coming_up?.length) {
    for (const ev of data.coming_up) {
      upList.append(buildEventCard(ev));
    }
  } else {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "No upcoming events saved yet.";
    upList.append(empty);
  }
}

export function wireNowViewEvents() {
  $("now-locate-btn").addEventListener("click", () => {
    requestNowNearbyPlaces({ triggerBtn: $("now-locate-btn") });
  });
  $("now-enable-loc-btn").addEventListener("click", () => {
    requestNowNearbyPlaces({ triggerBtn: $("now-enable-loc-btn") });
  });
  $("now-see-all-places-btn").addEventListener("click", () => {
    appHooks.setMode("place", { clearDiscover: false });
    appHooks.setActiveTab("saved");
  });
  $("now-see-all-events-btn").addEventListener("click", () => {
    appHooks.setMode("event", { clearDiscover: false });
    appHooks.setActiveTab("saved");
  });
}
