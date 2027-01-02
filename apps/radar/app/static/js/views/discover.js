/* Radar — Tab 3: Discover (Mode-Aware Search, Area Chips, Choose Location Modal & Results) */

import { closeDialog, createCardActions, openDialog, safeHttpUrl, showToast, tbIcon } from "toolbox-ui";
import { apiJson } from "../api.js";
import { formatEventDateLabel, localTodayIso } from "../dates.js";
import {
  $,
  createRatingBtn,
  formatLocationLabel,
  googleMapsFallbackUrl,
  safeExternalEventUrl,
  setBtnLoading,
} from "../dom.js";
import {
  ANYWHERE_SENTINEL,
  RATING_TIERS,
  appHooks,
  readLastLocationRaw,
  state,
  writeLastLocation,
  writeRecentAreas,
} from "../state.js";
import { buildEventCard } from "./events.js";

const PLACE_QUICK_CHIPS = [
  { label: "Hidden Gem", query: "under-the-radar hidden gem" },
  { label: "Casual", query: "casual and unpretentious" },
  { label: "Date Night", query: "great for date night" },
  { label: "Outdoors", query: "outdoor seating or open air" },
];

const EVENT_QUICK_CHIPS = [
  { label: "This Week", window: "this_week" },
  { label: "This Month", window: "this_month" },
  { label: "Next Month", window: "next_month" },
];

function normAreaKey(val) {
  return String(val || "").trim().toLowerCase().replace(/\s+/g, " ");
}

function getDiscoverAreaEntries() {
  const seen = new Set();
  const entries = [];
  const push = (label, source, removable = false) => {
    const clean = String(label || "").trim();
    const key = normAreaKey(clean);
    if (!key || seen.has(key)) return;
    seen.add(key);
    entries.push({ label: clean, source, removable });
  };

  if (state.discoverLocation) {
    const isSaved = (state.preferences?.favorite_areas || []).some(
      (a) => normAreaKey(a) === normAreaKey(state.discoverLocation),
    );
    const isRecent = state.recentAreas.some((a) => normAreaKey(a) === normAreaKey(state.discoverLocation));
    push(state.discoverLocation, "Last used · active", isSaved || isRecent);
  }
  for (const a of state.preferences?.favorite_areas || []) {
    push(a, "Saved area", true);
  }
  for (const a of state.recentAreas || []) {
    push(a, "Recent area", true);
  }
  if (state.preferences?.home_area) {
    push(state.preferences.home_area, "Home area", false);
  }
  if (state.preferences?.home_city) {
    push(state.preferences.home_city, "Home city", false);
  }
  for (const areas of Object.values(state.facets?.areas_by_city || {})) {
    for (const a of areas || []) {
      push(a, "From your saved spots", false);
    }
  }
  for (const c of state.facets?.cities || []) {
    push(c, "From your saved spots", false);
  }
  return entries;
}

export function initDiscoverLocation() {
  const stored = readLastLocationRaw();
  if (stored === ANYWHERE_SENTINEL) {
    state.discoverLocation = "";
    return;
  }
  if (stored && stored.trim()) {
    state.discoverLocation = stored.trim();
    return;
  }
  const favs = state.preferences?.favorite_areas || [];
  if (favs.length) {
    state.discoverLocation = String(favs[0]).trim();
    return;
  }
  if (state.preferences?.home_area) {
    state.discoverLocation = state.preferences.home_area;
    return;
  }
  if (state.preferences?.home_city) {
    state.discoverLocation = state.preferences.home_city;
    return;
  }
  if (state.facets?.cities?.length) {
    state.discoverLocation = state.facets.cities[0];
  }
}

function rememberAreaLocally(area) {
  const clean = String(area || "").trim();
  if (!clean) return;
  const k = normAreaKey(clean);
  state.recentAreas = [clean, ...(state.recentAreas || []).filter((a) => normAreaKey(a) !== k)].slice(0, 10);
  writeRecentAreas(state.recentAreas);
}

async function persistFavoriteAreas(nextList) {
  const cleanList = nextList.slice(0, 12);
  state.preferences = { ...state.preferences, favorite_areas: cleanList };
  try {
    const res = await apiJson("/api/preferences", {
      method: "PATCH",
      body: JSON.stringify({ favorite_areas: cleanList }),
    });
    if (res?.preferences) state.preferences = res.preferences;
  } catch {
    // keep optimistic local state
  }
}

export function selectDiscoverLocation(nextLoc, { persistPrefs = false } = {}) {
  const clean = String(nextLoc || "").trim();
  state.discoverLocation = clean;
  writeLastLocation(clean);
  if (clean) {
    rememberAreaLocally(clean);
    if (persistPrefs) {
      const k = normAreaKey(clean);
      const current = state.preferences?.favorite_areas || [];
      const nextFavs = [clean, ...current.filter((a) => normAreaKey(a) !== k)];
      void persistFavoriteAreas(nextFavs);
    }
  }
  renderDiscoverAreaChips();
  if ($("location-dialog")?.open) {
    renderLocationModalList();
  }
}

function removeSavedArea(areaLabel) {
  const k = normAreaKey(areaLabel);
  state.recentAreas = (state.recentAreas || []).filter((a) => normAreaKey(a) !== k);
  writeRecentAreas(state.recentAreas);
  const current = state.preferences?.favorite_areas || [];
  if (current.some((a) => normAreaKey(a) === k)) {
    void persistFavoriteAreas(current.filter((a) => normAreaKey(a) !== k));
  }
  if (normAreaKey(state.discoverLocation) === k) {
    const fallback = getDiscoverAreaEntries().find((e) => normAreaKey(e.label) !== k);
    state.discoverLocation = fallback ? fallback.label : "";
    writeLastLocation(state.discoverLocation);
  }
  renderDiscoverAreaChips();
  renderLocationModalList();
}

export function renderDiscoverAreaChips() {
  const wrap = $("discover-area-chips");
  if (!wrap) return;
  wrap.replaceChildren();

  const activeKey = normAreaKey(state.discoverLocation);
  const visible = getDiscoverAreaEntries().slice(0, 1);

  for (const entry of visible) {
    const isActive = activeKey && normAreaKey(entry.label) === activeKey;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip area-chip";
    btn.setAttribute("aria-pressed", String(Boolean(isActive)));
    if (isActive) {
      btn.append(tbIcon("pin", "sm"));
    }
    const sp = document.createElement("span");
    sp.textContent = entry.label;
    btn.append(sp);
    btn.addEventListener("click", () => {
      selectDiscoverLocation(isActive ? "" : entry.label);
    });
    wrap.append(btn);
  }

  const addBtn = document.createElement("button");
  addBtn.type = "button";
  addBtn.id = "discover-add-location-btn";
  addBtn.className = "tb-chip";
  addBtn.setAttribute("aria-haspopup", "dialog");
  addBtn.append(tbIcon("plus", "sm"));
  const addSp = document.createElement("span");
  addSp.textContent = "Location";
  addBtn.append(addSp);
  addBtn.addEventListener("click", () => openLocationDialog());
  wrap.append(addBtn);
}

function renderLocationModalList() {
  const list = $("location-areas-list");
  const sec = $("location-areas-section");
  const anywhereBtn = $("location-anywhere-btn");
  if (!list) return;
  list.replaceChildren();

  const entries = getDiscoverAreaEntries();
  const activeKey = normAreaKey(state.discoverLocation);
  if (anywhereBtn) {
    anywhereBtn.classList.toggle("is-active", !activeKey);
  }
  if (sec) sec.hidden = entries.length === 0;

  for (const entry of entries) {
    const isActive = Boolean(activeKey) && normAreaKey(entry.label) === activeKey;
    const row = document.createElement("div");
    row.className = `location-area-row${isActive ? " is-active" : ""}`;

    const pickBtn = document.createElement("button");
    pickBtn.type = "button";
    pickBtn.className = "location-area-pick";
    const nameEl = document.createElement("span");
    nameEl.className = "location-area-name";
    nameEl.textContent = entry.label;
    const subEl = document.createElement("span");
    subEl.className = "muted tiny";
    subEl.textContent = isActive ? "Last used · active" : entry.source;
    pickBtn.append(nameEl, subEl);
    pickBtn.addEventListener("click", () => {
      selectDiscoverLocation(entry.label);
      closeDialog($("location-dialog"));
    });
    row.append(pickBtn);

    if (isActive) {
      const dot = document.createElement("span");
      dot.className = "location-area-dot";
      dot.setAttribute("aria-hidden", "true");
      row.append(dot);
    } else if (entry.removable) {
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn-icon";
      delBtn.setAttribute("aria-label", `Remove ${entry.label}`);
      delBtn.append(tbIcon("close", "sm"));
      delBtn.addEventListener("click", () => removeSavedArea(entry.label));
      row.append(delBtn);
    }

    list.append(row);
  }
}

function openLocationDialog() {
  $("location-new-input").value = "";
  setBtnLoading($("location-gps-btn"), false);
  renderLocationModalList();
  openDialog($("location-dialog"));
}

function initLocationDialog() {
  $("location-add-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const val = $("location-new-input").value.trim();
    if (!val) {
      $("location-new-input").focus();
      return;
    }
    selectDiscoverLocation(val, { persistPrefs: true });
    closeDialog($("location-dialog"));
  });

  $("location-gps-btn").addEventListener("click", () => {
    if (!navigator.geolocation) {
      showToast("Browser geolocation is unavailable on this device.", { tone: "warm" });
      return;
    }
    const btn = $("location-gps-btn");
    setBtnLoading(btn, true);
    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        try {
          const lat = Number(pos.coords.latitude.toFixed(6));
          const lng = Number(pos.coords.longitude.toFixed(6));
          const res = await apiJson(`/api/places/reverse-geocode?lat=${lat}&lng=${lng}`);
          const label = String(res.label || "").trim();
          if (label) {
            selectDiscoverLocation(label, { persistPrefs: true });
            closeDialog($("location-dialog"));
            showToast(`Location set to ${label}.`, { tone: "ok" });
          } else {
            showToast("Could not resolve a neighborhood name — type an area above.", { tone: "warm" });
          }
        } catch (err) {
          showToast(err.message || "Could not resolve current location.", { tone: "danger" });
        } finally {
          setBtnLoading(btn, false);
        }
      },
      (err) => {
        setBtnLoading(btn, false);
        showToast(err.message || "Location permission was denied.", { tone: "warm" });
      },
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 60000 },
    );
  });

  $("location-anywhere-btn").addEventListener("click", () => {
    selectDiscoverLocation("");
    closeDialog($("location-dialog"));
  });
}

function renderDiscoverQuickChips() {
  const wrap = $("discover-quick-chips");
  if (!wrap) return;
  wrap.replaceChildren();
  const defs = state.mode === "event" ? EVENT_QUICK_CHIPS : PLACE_QUICK_CHIPS;
  for (const chip of defs) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip";
    const active = chip.window
      ? state.discoverEventWindow === chip.window
      : state.discoverQuickFilter === chip.query;
    btn.setAttribute("aria-pressed", String(active));
    const sp = document.createElement("span");
    sp.textContent = chip.label;
    btn.append(sp);
    btn.addEventListener("click", () => {
      if (chip.window) {
        state.discoverEventWindow = state.discoverEventWindow === chip.window ? "active" : chip.window;
      } else {
        state.discoverQuickFilter = state.discoverQuickFilter === chip.query ? "" : chip.query;
      }
      renderDiscoverQuickChips();
    });
    wrap.append(btn);
  }
}

export function syncDiscoverMeta() {
  const isEvent = state.mode === "event";
  state.discoverQuickFilter = "";
  state.discoverEventWindow = "active";
  $("discover-submit-label").textContent = isEvent ? "Scout Events" : "Scout Places";
  $("discover-refiner-label").textContent = isEvent ? "When" : "Vibe";
  $("discover-surprise-btn").hidden = false;
  $("discover-include-saved-wrap").hidden = isEvent;
  $("discover-query-input").placeholder = isEvent
    ? "Exhibits, concerts, pop-ups"
    : "Cuisine, vibe, neighborhood";
  renderDiscoverAreaChips();
  renderDiscoverQuickChips();
  renderDiscoverHome();
}

export function renderDiscoverHome() {
  const isEvent = state.mode === "event";
  renderDiscoverAreaChips();

  const favSec = $("discover-favorites-section");
  const favWrap = $("discover-favorites-chips");
  if (favSec && favWrap) {
    favWrap.replaceChildren();
    const greats = isEvent
      ? state.tasteSummary?.great_events || []
      : state.tasteSummary?.great_places || [];
    if (greats.length) {
      favSec.hidden = false;
      for (const item of greats.slice(0, 10)) {
        const label = item.name || item.title;
        if (!label) continue;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "tb-chip";
        const sp = document.createElement("span");
        sp.textContent = label;
        btn.append(sp);
        btn.addEventListener("click", () => {
          $("discover-query-input").value = `Similar vibe to ${label}`;
          runDiscover();
        });
        favWrap.append(btn);
      }
    } else {
      favSec.hidden = true;
    }
  }

  appHooks.renderSourceHitRateIndex();
}

export async function loadDiscoverHistory() {
  try {
    const res = await apiJson(`/api/discover/history?kind=${encodeURIComponent(state.mode)}`);
    state.discoverHistory = res.history || [];
    renderDiscoverHistory();
  } catch {
    // ignore
  }
}

function renderDiscoverHistory() {
  const bar = $("discover-history-bar");
  const list = $("discover-history-chips");
  list.replaceChildren();
  if (!state.discoverHistory.length) {
    bar.hidden = true;
    return;
  }
  bar.hidden = false;
  for (const run of state.discoverHistory.slice(0, 6)) {
    const card = document.createElement("button");
    card.type = "button";
    card.className = "trail-resume-card";
    const title = document.createElement("strong");
    title.textContent = run.title || run.query || "Recent search";
    const loc = [run.neighborhood, run.area, run.city].filter(Boolean).join(", ");
    const meta = document.createElement("span");
    meta.className = "muted tiny";
    meta.textContent = [loc, `${(run.items || []).length} results`].filter(Boolean).join(" · ");
    card.append(title, meta);
    card.addEventListener("click", () => {
      state.discoverResult = {
        ok: true,
        kind: run.kind,
        title: run.title,
        items: run.items || [],
        refinement_chips: run.refinement_chips || [],
        saved_matches: [],
        sources: [],
        live_web: run.kind === "event",
      };
      $("discover-query-input").value = run.query || "";
      if (loc) selectDiscoverLocation(loc);
      renderDiscoverResult();
    });
    list.append(card);
  }
}

export async function runDiscover({ surprise = false, reroll = false, refinement = "" } = {}) {
  const isEvent = state.mode === "event";
  const baseQuery = $("discover-query-input").value.trim();
  const quickMod = state.discoverQuickFilter;
  const composedBase =
    quickMod && !baseQuery.toLowerCase().includes(quickMod.toLowerCase())
      ? baseQuery
        ? `${baseQuery} (${quickMod})`
        : quickMod
      : baseQuery;
  const effectiveQuery = refinement
    ? composedBase
      ? `${composedBase} (${refinement})`
      : refinement
    : composedBase;
  if (refinement) $("discover-query-input").value = effectiveQuery;

  const excludeNames = reroll
    ? (state.discoverResult?.items || []).map((i) => i.name || i.title).filter(Boolean)
    : [];

  const activeBtn = surprise
    ? $("discover-surprise-btn")
    : reroll
      ? $("discover-reroll-btn")
      : $("discover-submit-btn");
  setBtnLoading(activeBtn, true);
  $("discover-loading-title").textContent = isEvent
    ? surprise
      ? "Scouting surprise events..."
      : "Scouting live events..."
    : surprise
      ? "Scouting surprise picks..."
      : "Scouting places...";
  $("discover-loading-sub").textContent = isEvent
    ? "Searching upcoming events and matching your list."
    : "Matching your taste profile and verifying addresses & status.";
  $("discover-home").hidden = true;
  $("discover-results-view").hidden = true;
  $("discover-loading").hidden = false;

  try {
    const res = await apiJson("/api/discover", {
      method: "POST",
      body: JSON.stringify({
        kind: state.mode,
        query: effectiveQuery,
        location: state.discoverLocation,
        window: isEvent ? state.discoverEventWindow || "active" : "active",
        surprise,
        include_saved: Boolean($("discover-include-saved").checked),
        exclude_names: excludeNames,
        today: localTodayIso(),
      }),
    });
    state.discoverResult = res;
    $("discover-loading").hidden = true;
    renderDiscoverResult();
    loadDiscoverHistory();
  } catch (err) {
    $("discover-loading").hidden = true;
    renderDiscoverResult();
    showToast(err.message || "Discovery failed.", { tone: "danger" });
  } finally {
    setBtnLoading(activeBtn, false);
  }
}

function buildDiscoveredPlaceCard(item) {
  const card = document.createElement("article");
  card.className = "pick-card";

  const head = document.createElement("div");
  head.className = "pick-header";

  const badges = document.createElement("div");
  badges.className = "pick-badges";
  if (item.category) {
    const catB = document.createElement("span");
    catB.className = "badge";
    catB.textContent = item.category;
    badges.append(catB);
  }
  const vBadge = document.createElement("span");
  if (item.from_saved) {
    vBadge.className = "badge pill-accent";
    vBadge.textContent = "On Your List";
  } else if (item.verified) {
    vBadge.className = "badge badge-quiet";
    vBadge.dataset.tone = "ok";
    const dot = document.createElement("span");
    dot.className = "badge-dot";
    dot.setAttribute("aria-hidden", "true");
    const lbl = document.createElement("span");
    lbl.textContent = item.verification_source === "google_places" ? "Google Verified" : "Verified";
    vBadge.append(dot, lbl);
  } else {
    vBadge.className = "badge badge-quiet";
    vBadge.textContent = "Unverified";
  }
  badges.append(vBadge);
  head.append(badges);

  const h = document.createElement("h3");
  h.className = "pick-title";
  h.textContent = item.name;
  head.append(h);

  const byline = document.createElement("div");
  byline.className = "pick-byline";
  byline.textContent = [item.price_level, formatLocationLabel(item)].filter(Boolean).join(" · ");
  if (byline.textContent) head.append(byline);
  card.append(head);

  if (item.why_it_fits) {
    const why = document.createElement("p");
    why.className = "pick-why";
    why.textContent = item.why_it_fits;
    card.append(why);
  }

  if (item.description) {
    const desc = document.createElement("p");
    desc.className = "pick-desc";
    desc.textContent = item.description;
    card.append(desc);
  }

  const tags = [...(item.tags || []), ...(item.vibe_tags || [])].slice(0, 5);
  if (tags.length) {
    const vibes = document.createElement("div");
    vibes.className = "pick-vibe-line";
    vibes.textContent = tags.join(" · ");
    card.append(vibes);
  }

  const mapsUrl = safeHttpUrl(googleMapsFallbackUrl(item));
  const websiteUrl = safeHttpUrl(item.website_url);
  if (mapsUrl || websiteUrl) {
    const links = document.createElement("div");
    links.className = "pick-links";
    if (mapsUrl) {
      const a = document.createElement("a");
      a.className = "inline-icon-link";
      a.href = mapsUrl;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      const sp = document.createElement("span");
      sp.textContent = "Google Maps";
      a.append(sp, tbIcon("external", "sm"));
      links.append(a);
    }
    if (websiteUrl) {
      const a = document.createElement("a");
      a.className = "inline-icon-link";
      a.href = websiteUrl;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      const sp = document.createElement("span");
      sp.textContent = "Website";
      a.append(sp, tbIcon("external", "sm"));
      links.append(a);
    }
    card.append(links);
  }

  const footer = document.createElement("footer");
  footer.className = "pick-footer";

  const drawer = document.createElement("div");
  drawer.className = "tb-card-drawer";
  drawer.hidden = true;

  const ratingStrip = document.createElement("div");
  ratingStrip.className = "rating-strip";
  ratingStrip.hidden = true;
  drawer.append(ratingStrip);

  /** @type {import("toolbox-ui").CardPrimaryAction[]} */
  const primaryActions = [];
  /** @type {import("toolbox-ui").ActionMenuItem[]} */
  const overflowActions = [];

  const moreLikeThisItem = {
    label: "More like this",
    icon: "robot",
    tone: /** @type {const} */ ("accent"),
    onSelect: () => {
      $("discover-query-input").value = `More places with the appeal of ${item.name}`;
      runDiscover();
    },
  };

  if (!item.from_saved) {
    const savePlaceWithStatus = async (status, rating = "") => {
      await apiJson("/api/places", {
        method: "POST",
        body: JSON.stringify({
          name: item.name,
          category: item.category || "Restaurant",
          tags: item.tags || [],
          city: item.city || "",
          area: item.area || "",
          neighborhood: item.neighborhood || "",
          address: item.address || "",
          lat: item.lat ?? null,
          lng: item.lng ?? null,
          google_place_id: item.google_place_id || "",
          google_maps_url: safeHttpUrl(item.google_maps_url),
          website_url: safeHttpUrl(item.website_url),
          price_level: item.price_level || "",
          business_status: item.business_status || "unknown",
          status,
          rating,
          source: "discover",
          description: item.description || "",
          notes: "",
        }),
      });
      await appHooks.refreshAllData();
    };

    /** @type {HTMLButtonElement | null} */
    let visBtnRef = null;
    const syncDrawer = () => {
      drawer.hidden = ratingStrip.hidden;
      if (visBtnRef) visBtnRef.setAttribute("aria-pressed", String(!ratingStrip.hidden));
    };

    for (const tier of RATING_TIERS) {
      const rb = createRatingBtn(tier);
      rb.addEventListener("click", async () => {
        ratingStrip.hidden = true;
        syncDrawer();
        await savePlaceWithStatus("visited", tier.value);
        card.classList.add("is-logged");
      });
      ratingStrip.append(rb);
    }

    primaryActions.push({
      label: "Add",
      variant: "primary",
      onClick: async (_ev, btn) => {
        await savePlaceWithStatus("want");
        btn.classList.remove("is-primary");
        btn.disabled = true;
        btn.setAttribute("aria-disabled", "true");
        const lbl = btn.querySelector("span");
        if (lbl) lbl.textContent = "Added";
        card.classList.add("is-logged");
      },
    });

    primaryActions.push({
      label: "Visited",
      pressed: false,
      onClick: (_ev, btn) => {
        visBtnRef = btn;
        ratingStrip.hidden = !ratingStrip.hidden;
        syncDrawer();
      },
    });

    overflowActions.push(
      moreLikeThisItem,
      { divider: true },
      {
        label: "Pass",
        icon: "ban",
        tone: "danger",
        onSelect: async () => {
          await savePlaceWithStatus("passed");
          showToast(`Passed on "${item.name}".`, { tone: "accent" });
          card.remove();
        },
      },
    );
  } else {
    primaryActions.push({
      label: "More like this",
      icon: "robot",
      variant: "ai",
      onClick: () => {
        $("discover-query-input").value = `More places with the appeal of ${item.name}`;
        runDiscover();
      },
    });
  }

  footer.append(
    createCardActions({
      ariaLabel: `Actions for ${item.name}`,
      moreLabel: `More actions for ${item.name}`,
      primary: primaryActions,
      overflow: overflowActions,
    }),
    drawer,
  );
  card.append(footer);
  return card;
}

function buildDiscoveredEventCard(item) {
  const card = document.createElement("article");
  card.className = "pick-card";

  const head = document.createElement("div");
  head.className = "pick-header";

  const badges = document.createElement("div");
  badges.className = "pick-badges";
  if (item.category) {
    const cb = document.createElement("span");
    cb.className = "badge";
    cb.textContent = item.category;
    badges.append(cb);
  }
  const badge = document.createElement("span");
  badge.className = "badge badge-quiet";
  badge.dataset.tone = "ok";
  const dot = document.createElement("span");
  dot.className = "badge-dot";
  dot.setAttribute("aria-hidden", "true");
  const bl = document.createElement("span");
  bl.textContent = "Live Web";
  badge.append(dot, bl);
  badges.append(badge);
  head.append(badges);

  const h = document.createElement("h3");
  h.className = "pick-title";
  h.textContent = item.title;
  head.append(h);

  const byline = document.createElement("div");
  byline.className = "pick-byline";
  byline.textContent = [formatEventDateLabel(item), item.venue_name, formatLocationLabel(item), item.cost_note]
    .filter(Boolean)
    .join(" · ");
  head.append(byline);
  card.append(head);

  if (item.why_it_fits) {
    const why = document.createElement("p");
    why.className = "pick-why";
    why.textContent = item.why_it_fits;
    card.append(why);
  }

  if (item.description) {
    const d = document.createElement("p");
    d.className = "pick-desc";
    d.textContent = item.description;
    card.append(d);
  }

  const ticketUrl = safeExternalEventUrl(item.ticket_url);
  const infoUrl = safeExternalEventUrl(item.info_url);
  const url = ticketUrl || infoUrl;
  if (url) {
    const links = document.createElement("div");
    links.className = "pick-links";
    const a = document.createElement("a");
    a.className = "inline-icon-link";
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    const usp = document.createElement("span");
    usp.textContent = ticketUrl ? "Tickets" : "Event Info";
    a.append(usp, tbIcon("external", "sm"));
    links.append(a);
    card.append(links);
  }

  const footer = document.createElement("footer");
  footer.className = "pick-footer";
  footer.append(
    createCardActions({
      ariaLabel: `Actions for ${item.title}`,
      primary: [
        {
          label: "Add Event",
          variant: "primary",
          onClick: async (_ev, btn) => {
            await apiJson("/api/events", {
              method: "POST",
              body: JSON.stringify({
                title: item.title,
                category: item.category || "Exhibit & Art",
                tags: item.tags || [],
                venue_name: item.venue_name || "",
                city: item.city || "",
                area: item.area || "",
                neighborhood: item.neighborhood || "",
                start_date: item.start_date || "",
                end_date: item.end_date || "",
                start_time: item.start_time || "",
                cost_note: item.cost_note || "",
                ticket_url: safeExternalEventUrl(item.ticket_url),
                info_url: safeExternalEventUrl(item.info_url),
                status: "want",
                source: "discover_web",
                description: item.description || "",
                notes: "",
              }),
            });
            btn.classList.remove("is-primary");
            btn.disabled = true;
            btn.setAttribute("aria-disabled", "true");
            const lbl = btn.querySelector("span");
            if (lbl) lbl.textContent = "Added";
            card.classList.add("is-logged");
            await appHooks.refreshAllData();
          },
        },
      ],
    }),
  );
  card.append(footer);
  return card;
}

export function renderDiscoverResult() {
  const res = state.discoverResult;
  const home = $("discover-home");
  const view = $("discover-results-view");
  const pivotBar = $("discover-pivot-bar");
  const chipsWrap = $("discover-refinement-chips");
  const grid = $("discover-results-grid");
  const savedEvSec = $("discover-saved-events-section");
  const savedEvList = $("discover-saved-events-list");
  const sourcesWrap = $("discover-sources-wrap");
  const sourcesList = $("discover-sources-list");

  grid.replaceChildren();
  chipsWrap.replaceChildren();
  savedEvList.replaceChildren();
  sourcesList.replaceChildren();

  if (!res) {
    home.hidden = false;
    view.hidden = true;
    renderDiscoverHome();
    return;
  }

  home.hidden = true;
  view.hidden = false;
  $("discover-results-title").textContent = res.title || "Results";

  const chips = res.refinement_chips || [];
  if (chips.length) {
    pivotBar.hidden = false;
    for (const c of chips) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "tb-chip";
      const sp = document.createElement("span");
      sp.textContent = c;
      btn.append(sp);
      btn.addEventListener("click", () => runDiscover({ refinement: c }));
      chipsWrap.append(btn);
    }
  } else {
    pivotBar.hidden = true;
  }

  if (res.kind === "event") {
    if (res.saved_matches?.length) {
      savedEvSec.hidden = false;
      for (const ev of res.saved_matches) savedEvList.append(buildEventCard(ev));
    } else {
      savedEvSec.hidden = true;
    }

    if (res.items?.length) {
      for (const item of res.items) grid.append(buildDiscoveredEventCard(item));
    } else {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "No matching events found. Try a wider area or timeframe.";
      grid.append(empty);
    }

    if (res.sources?.length) {
      const cleanSources = res.sources.filter((src) => Boolean(safeExternalEventUrl(src?.url)));
      if (cleanSources.length) {
        sourcesWrap.hidden = false;
        for (const src of cleanSources) {
          const a = document.createElement("a");
          a.className = "inline-icon-link";
          a.href = safeExternalEventUrl(src.url);
          a.target = "_blank";
          a.rel = "noopener noreferrer";
          const sp = document.createElement("span");
          sp.textContent = src.title || src.url;
          a.append(sp, tbIcon("external", "sm"));
          sourcesList.append(a);
        }
      } else {
        sourcesWrap.hidden = true;
      }
    } else {
      sourcesWrap.hidden = true;
    }
    return;
  }

  savedEvSec.hidden = true;
  sourcesWrap.hidden = true;

  if (!res.items?.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "No verified places found. Try Reroll or a wider area.";
    grid.append(empty);
    return;
  }
  for (const item of res.items) {
    grid.append(buildDiscoveredPlaceCard(item));
  }
}

export function wireDiscoverViewEvents() {
  $("discover-back-btn").addEventListener("click", () => {
    state.discoverResult = null;
    renderDiscoverResult();
  });
  $("discover-form").addEventListener("submit", (e) => {
    e.preventDefault();
    runDiscover();
  });
  $("discover-surprise-btn").addEventListener("click", () => runDiscover({ surprise: true }));
  $("discover-reroll-btn").addEventListener("click", () => runDiscover({ reroll: true }));
  initLocationDialog();
}
