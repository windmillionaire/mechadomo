/* Radar — Tab 1: NOW Renderer (Mode-Aware: Nearby Saved Places + Events OR "Goings On" Dispatch) */

import { createCardActions, showToast } from "toolbox-ui";
import { apiJson } from "../api.js";
import { formatEventDateLabel, getEventDeadlineInfo, localTodayIso } from "../dates.js";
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

export function requestNowNearbyPlaces({ triggerBtn = null, silent = false, onSuccess = null } = {}) {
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
      await Promise.all([appHooks.loadNowData(), appHooks.loadPlaces(), appHooks.loadEvents()]);
      if (typeof onSuccess === "function") onSuccess();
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
  const titleBtn = document.createElement("button");
  titleBtn.type = "button";
  titleBtn.className = "shelf-item-title-btn";
  titleBtn.textContent = ev.title;
  titleBtn.addEventListener("click", () => appHooks.openEventDetailDialog?.(ev.id));
  head.append(titleBtn);

  const body = document.createElement("div");
  body.className = "shelf-item-body";
  const sub = document.createElement("div");
  sub.className = "muted tiny";
  sub.textContent = [formatEventDateLabel(ev), ev.venue_name, formatLocationLabel(ev)].filter(Boolean).join(" · ");
  body.append(sub);

  const drawer = document.createElement("div");
  drawer.className = "tb-card-drawer";
  drawer.hidden = true;

  const ratingStrip = document.createElement("div");
  ratingStrip.className = "rating-strip";
  ratingStrip.setAttribute("role", "group");
  ratingStrip.setAttribute("aria-label", `Rate ${ev.title}`);
  for (const tier of RATING_TIERS) {
    const btn = createRatingBtn(tier, { className: "rating-btn" });
    btn.title = `Mark Attended (${tier.label})`;
    btn.addEventListener("click", async () => {
      drawer.hidden = true;
      await apiJson(`/api/events/${encodeURIComponent(ev.id)}`, {
        method: "PATCH",
        body: JSON.stringify({ status: "attended", rating: tier.value, wrapup_dismissed: true }),
      });
      await appHooks.refreshAllData();
    });
    ratingStrip.append(btn);
  }
  drawer.append(ratingStrip);

  const actions = createCardActions({
    ariaLabel: `Wrap-up actions for ${ev.title}`,
    moreLabel: `More wrap-up actions for ${ev.title}`,
    primary: [
      {
        label: "Attended",
        variant: "primary",
        pressed: false,
        onClick: (_event, btn) => {
          drawer.hidden = !drawer.hidden;
          btn.setAttribute("aria-pressed", String(!drawer.hidden));
        },
      },
      {
        label: "Missed",
        onClick: async () => {
          await apiJson(`/api/events/${encodeURIComponent(ev.id)}`, {
            method: "PATCH",
            body: JSON.stringify({ status: "missed", wrapup_dismissed: true }),
          });
          await appHooks.refreshAllData();
        },
      },
    ],
    overflow: [
      {
        label: "Dismiss",
        icon: "ban",
        onSelect: async () => {
          await apiJson(`/api/events/${encodeURIComponent(ev.id)}`, {
            method: "PATCH",
            body: JSON.stringify({ wrapup_dismissed: true }),
          });
          await appHooks.loadNowData();
        },
      },
    ],
  });

  row.append(head, body, actions, drawer);
  return row;
}

function formatRadiusMiles(miles) {
  const num = Number(miles);
  const clean = Number.isFinite(num) && num >= 0.5 && num <= 50 ? num : 5;
  const label = Number.isInteger(clean) ? String(clean) : String(Number(clean.toFixed(1)));
  return { num: clean, label, unit: clean === 1 ? "mile" : "miles", titleUnit: clean === 1 ? "Mile" : "Miles" };
}

export function buildUrgentDispatchEvents(data, todayIso = "") {
  const effToday = todayIso || data?.today || localTodayIso();
  const byId = new Map();

  const addIfUrgent = (ev) => {
    if (!ev || !ev.id) return;
    if (!byId.has(ev.id)) byId.set(ev.id, ev);
  };

  for (const ev of data?.ticket_deadlines || []) addIfUrgent(ev);
  for (const ev of data?.closing_soon || []) addIfUrgent(ev);
  for (const ev of data?.coming_up || []) {
    const dl = getEventDeadlineInfo(ev, effToday);
    if (dl?.urgent || ev.closing_soon) addIfUrgent(ev);
  }

  const urgencyScore = (ev) => {
    const dl = getEventDeadlineInfo(ev, effToday);
    const dlDays = dl?.urgent ? dl.daysLeft : 999;
    const endDays = ev.closing_soon && typeof ev.days_until_end === "number" ? ev.days_until_end : 999;
    return Math.min(dlDays, endDays);
  };

  return Array.from(byId.values()).sort((a, b) => {
    const diff = urgencyScore(a) - urgencyScore(b);
    if (diff !== 0) return diff;
    return String(a.start_date || "9999-12-31").localeCompare(String(b.start_date || "9999-12-31"));
  });
}

export function updateWrapupBadges() {
  const wrapCount = state.nowData?.counts?.needs_wrapup || 0;
  const isEvent = state.mode === "event";
  const nowBadge = $("count-wrapup");
  if (nowBadge) {
    setCountBadge(nowBadge, wrapCount);
    nowBadge.hidden = wrapCount === 0 || !isEvent;
  }
  const mobileNowBadge = $("mobile-count-wrapup");
  if (mobileNowBadge) {
    setCountBadge(mobileNowBadge, wrapCount);
    mobileNowBadge.hidden = wrapCount === 0 || !isEvent;
  }
  const modeBadge = $("mode-events-wrapup");
  if (modeBadge) {
    setCountBadge(modeBadge, wrapCount);
    modeBadge.hidden = wrapCount === 0 || isEvent;
  }
}

export function renderNowTab() {
  const data = state.nowData;
  if (!data) return;

  const radius = formatRadiusMiles(state.nearMe.radiusMiles);
  const promptText = $("now-location-prompt-text");
  if (promptText) {
    promptText.textContent = `Show saved places within ${radius.label} ${radius.unit} (checked locally on device).`;
  }
  const nearHeading = $("now-nearby-heading");
  if (nearHeading) {
    nearHeading.textContent = `Saved Places Within ${radius.label} ${radius.titleUnit}`;
  }

  const counts = data.counts || {};
  const pWant = counts.places_want || 0;
  const pVisited = counts.places_visited || 0;
  const pPassed = counts.places_passed || 0;
  const pSaved = pWant + pVisited;

  appHooks.updateSavedCountBadge();
  setCountBadge($("pill-places-want-count"), pWant);
  setCountBadge($("pill-places-visited-count"), pVisited);
  setCountBadge($("pill-places-passed-count"), pPassed);

  const pSub = $("places-subheading");
  if (pSub) {
    const subParts = [
      pSaved > 0 ? `${pSaved} saved (${pWant} want to go, ${pVisited} visited)` : "0 saved",
    ];
    if (pPassed > 0) subParts.push(`${pPassed} passed`);
    pSub.textContent = subParts.join(" · ");
  }
  const eSub = $("events-subheading");
  if (eSub) {
    const activeEv = counts.events_active || 0;
    const goingEv = counts.events_ticketed || 0;
    eSub.textContent = `${activeEv} upcoming/ongoing event${activeEv === 1 ? "" : "s"}${goingEv ? ` (${goingEv} going)` : ""}`;
  }

  updateWrapupBadges();

  // ── Now: Places View ──
  const hasLoc = state.nearMe.lat !== null && state.nearMe.lng !== null;
  $("now-location-prompt").hidden = hasLoc;
  $("now-nearby-section").hidden = !hasLoc;
  const locateBtn = $("now-locate-btn");
  if (locateBtn) locateBtn.hidden = !hasLoc;
  $("now-locate-label").textContent = "Refresh";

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

  // Dormant data.nearby_events surfaced in Places mode (RADAR-2)
  const nearEvSec = $("now-nearby-events-section");
  const nearEvList = $("now-nearby-events-list");
  const nearEvMeta = $("now-nearby-events-meta");
  if (nearEvSec && nearEvList) {
    const nearEvents = hasLoc ? data.nearby_events || [] : [];
    nearEvList.replaceChildren();
    if (nearEvents.length) {
      nearEvSec.hidden = false;
      if (nearEvMeta) {
        nearEvMeta.textContent = `${nearEvents.length} active event${nearEvents.length === 1 ? "" : "s"} within ${radius.label} ${radius.unit}`;
      }
      for (const ev of nearEvents) {
        nearEvList.append(buildEventCard(ev, { showPairAction: true }));
      }
    } else {
      nearEvSec.hidden = true;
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

  // ── Now: Events View ("Goings On" Cultural Dispatch) ──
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

  const urgentEvents = buildUrgentDispatchEvents(data);
  const urgentIds = new Set(urgentEvents.map((e) => e.id));

  const closeSec = $("now-closing-section");
  const closeList = $("now-closing-list");
  const closeMeta = $("now-closing-meta");
  closeList.replaceChildren();
  if (urgentEvents.length) {
    closeSec.hidden = false;
    if (closeMeta) {
      closeMeta.textContent = "RSVP cutoffs ≤7d & runs ending ≤14d";
    }
    for (const ev of urgentEvents) {
      closeList.append(buildEventCard(ev, { showPairAction: true }));
    }
  } else {
    closeSec.hidden = true;
  }

  const upSec = $("now-upcoming-section");
  const upList = $("now-upcoming-list");
  const upMeta = $("now-upcoming-meta");
  upList.replaceChildren();
  const remainingUpcoming = (data.coming_up || []).filter((ev) => !urgentIds.has(ev.id));
  if (remainingUpcoming.length) {
    if (upSec) upSec.hidden = false;
    if (upMeta) {
      upMeta.textContent = `${remainingUpcoming.length} scheduled`;
    }
    for (const ev of remainingUpcoming) {
      upList.append(buildEventCard(ev, { showPairAction: true }));
    }
  } else if (urgentEvents.length) {
    if (upSec) upSec.hidden = true;
  } else {
    if (upSec) upSec.hidden = false;
    if (upMeta) upMeta.textContent = "";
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
