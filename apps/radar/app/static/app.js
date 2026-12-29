import {
  closeDialog,
  confirmDialog,
  disableAutofill,
  fetchBootstrap,
  flushPendingUndoCommits,
  focusIfFinePointer,
  initAdvisorDrawer,
  initChatAutoScroll,
  initChatComposer,
  initGoogleSignIn,
  initPaneResizer,
  initShortcutsDialog,
  observeResize,
  openDialog,
  preserveViewportState,
  purgeOnSignOut,
  renderLiveActivity,
  renderMarkdown,
  renderProposalBatchBar,
  renderProposalCard,
  renderTurnFooter,
  sanitizeStreamingProposals,
  showToast,
  swapPanel,
  syncPendingProposalPlaceholder,
  tbIcon,
} from "toolbox-ui";

const LS = {
  mode: "radar.mode",
  discoverLocation: "radar.discoverLocation",
  recentAreas: "radar.recentAreas",
  advisorWidth: "radar.advisorWidthPx",
  advisorOpen: "radar.advisorOpen",
};

const ANYWHERE_SENTINEL = "__anywhere__";

const SHARE_CACHE_NAME = "radar-pending-shares-v1";
const PROPOSAL_FENCE = "radar-proposal";

const ACCEPTED_ATTACHMENT_MIME_PREFIXES = ["image/", "application/pdf"];
const ACCEPTED_ATTACHMENT_EXT_RE = /\.(png|jpe?g|webp|gif|heic|heif|pdf)$/i;

const PLACE_CATEGORIES = [
  "Restaurant",
  "Cafe & Bakery",
  "Bar & Nightlife",
  "Museum & Art",
  "Park & Outdoors",
  "Shop & Market",
  "Venue & Theater",
  "Other",
];

const EVENT_CATEGORIES = [
  "Concert & Music",
  "Exhibit & Art",
  "Film & Theater",
  "Food & Pop-up",
  "Talk & Class",
  "Festival & Market",
  "Sports & Outdoors",
  "Other",
];

const RATING_TIERS = [
  { value: "Great", label: "Great", emoji: "😁", tier: "great" },
  { value: "Good", label: "Good", emoji: "🙂", tier: "good" },
  { value: "Meh", label: "Meh", emoji: "😐", tier: "meh" },
  { value: "Bad", label: "Bad", emoji: "😬", tier: "bad" },
];

function readSavedMode() {
  try {
    return localStorage.getItem(LS.mode) === "event" ? "event" : "place";
  } catch {
    return "place";
  }
}

function saveMode(mode) {
  try {
    localStorage.setItem(LS.mode, mode === "event" ? "event" : "place");
  } catch {
    // ignore storage failures
  }
}

function readRecentAreas() {
  try {
    const raw = localStorage.getItem(LS.recentAreas);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.filter((v) => typeof v === "string" && v.trim()) : [];
  } catch {
    return [];
  }
}

function writeRecentAreas(list) {
  try {
    localStorage.setItem(LS.recentAreas, JSON.stringify((list || []).slice(0, 12)));
  } catch {
    // ignore storage failures
  }
}

function readLastLocationRaw() {
  try {
    return localStorage.getItem(LS.discoverLocation);
  } catch {
    return null;
  }
}

function writeLastLocation(val) {
  try {
    localStorage.setItem(LS.discoverLocation, val ? String(val).trim() : ANYWHERE_SENTINEL);
  } catch {
    // ignore storage failures
  }
}

function createRatingBtn(tier, { className = "rating-btn", pressed = null } = {}) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = className;
  btn.dataset.ratingTier = tier.tier;
  if (pressed !== null) btn.setAttribute("aria-pressed", String(Boolean(pressed)));
  const em = document.createElement("span");
  em.className = "rating-emoji";
  em.setAttribute("aria-hidden", "true");
  em.textContent = tier.emoji;
  const lbl = document.createElement("span");
  lbl.textContent = tier.label;
  btn.append(em, lbl);
  return btn;
}

const state = {
  user: null,
  suite: null,
  publicConfig: null,
  capabilities: { google_places_configured: false, gemini_configured: false },
  preferences: { home_city: "", home_area: "", favorite_areas: [], taste_notes: "" },
  facets: null,
  mode: readSavedMode(), // "place" | "event"
  tab: "now", // "now" | "saved" | "discover"
  nearMe: { lat: null, lng: null, radiusMiles: 5, autoChecked: false },
  nowData: null,
  tasteSummary: null,
  places: [],
  placesView: "list",
  placeFilters: {
    status: "want",
    city: "",
    area: "",
    neighborhood: "",
    category: "",
    rating: "",
    tag: "",
    q: "",
  },
  events: [],
  eventFilters: {
    window: "active",
    month: "",
    city: "",
    area: "",
    category: "",
    status: "all",
    q: "",
  },
  discoverLocation: "",
  recentAreas: readRecentAreas(),
  discoverQuickFilter: "",
  discoverEventWindow: "active",
  discoverResult: null,
  discoverHistory: [],
  activeDetailPlaceId: "",
  activeDetailEventId: "",
  nearbyChooser: {
    lat: null,
    lng: null,
    accuracyM: null,
    radiusM: 75,
    source: "",
    filter: "all",
    places: [],
    loading: false,
    error: "",
  },
  incomingShareId: "",
  incomingShareError: "",
  incomingLegacyShareText: "",
  advisorThreads: [],
  advisorThreadId: "",
  advisorMessages: [],
  advisorStreaming: false,
  homeCityAppliedOnce: false,
};

let _gsiCtrl = null;
let _advisorDrawer = null;
let _chatAutoScroll = null;
let _shortcutsCtrl = null;
let _activeLeafletMap = null;
let _activeLeafletLayers = null;
let _activeLeafletCanvas = null;
let _activeLeafletResizeObs = null;
let _advisorThreadsInFlight = null;
let _addFile = null;
let _addAbort = null;
let _drainingShares = false;

const $ = (id) => document.getElementById(id);

// ── Location-Agnostic Calendar Date Utilities (Temporal-first, UTC-drift-free) ─

function localTodayIso() {
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal?.Now?.plainDateISO) {
    return globalThis.Temporal.Now.plainDateISO().toString();
  }
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function parsePlainDate(iso) {
  const clean = String(iso || "").trim().slice(0, 10);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(clean)) return null;
  if (typeof globalThis.Temporal !== "undefined" && globalThis.Temporal?.PlainDate?.from) {
    try {
      const pd = globalThis.Temporal.PlainDate.from(clean);
      return { year: pd.year, month: pd.month, day: pd.day, temporal: pd, iso: clean };
    } catch {
      return null;
    }
  }
  const [y, m, d] = clean.split("-").map(Number);
  return { year: y, month: m, day: d, temporal: null, iso: clean };
}

function formatPlainDate(iso, { includeYear = false } = {}) {
  const pd = parsePlainDate(iso);
  if (!pd) return "";
  if (pd.temporal && typeof pd.temporal.toLocaleString === "function") {
    try {
      return pd.temporal.toLocaleString(undefined, {
        weekday: "short",
        month: "short",
        day: "numeric",
        ...(includeYear ? { year: "numeric" } : {}),
      });
    } catch {
      // fall through
    }
  }
  const localMidnight = new Date(pd.year, pd.month - 1, pd.day);
  return localMidnight.toLocaleDateString(undefined, {
    weekday: "short",
    month: "short",
    day: "numeric",
    ...(includeYear ? { year: "numeric" } : {}),
  });
}

function formatTime12h(hhmm) {
  const clean = String(hhmm || "").trim();
  if (!/^\d{2}:\d{2}$/.test(clean)) return "";
  const [h, m] = clean.split(":").map(Number);
  const ampm = h >= 12 ? "PM" : "AM";
  const h12 = h % 12 || 12;
  return m === 0 ? `${h12} ${ampm}` : `${h12}:${String(m).padStart(2, "0")} ${ampm}`;
}

function formatEventDateLabel(ev) {
  const s = formatPlainDate(ev.start_date);
  const e = ev.end_date && ev.end_date !== ev.start_date ? formatPlainDate(ev.end_date) : "";
  const t = formatTime12h(ev.start_time);
  const parts = [];
  if (s && e) parts.push(`${s} - ${e}`);
  else if (s) parts.push(s);
  if (t) parts.push(t);
  if (!parts.length && ev.recurrence_note) parts.push(ev.recurrence_note);
  return parts.join(" · ") || "Date TBD";
}

function formatLocationLabel(item) {
  return [item.neighborhood, item.area, item.city].filter(Boolean).join(", ");
}

function formatDistanceShort(spot) {
  if (typeof spot.distance_meters === "number") {
    if (spot.distance_meters < 160) {
      const ft = Math.max(10, Math.round((spot.distance_meters * 3.28084) / 5) * 5);
      return `${ft} ft`;
    }
    return `${(spot.distance_meters / 1609.344).toFixed(2)} mi`;
  }
  if (typeof spot.distance_miles === "number") {
    if (spot.distance_miles < 0.15) {
      const ft = Math.max(10, Math.round((spot.distance_miles * 5280) / 5) * 5);
      return `${ft} ft`;
    }
    return `${spot.distance_miles.toFixed(1)} mi`;
  }
  return "";
}

function setCountBadge(el, count) {
  if (!el) return;
  const span = el.querySelector("span");
  if (span) span.textContent = String(count);
  else el.textContent = String(count);
}

function setBtnLoading(btn, loading) {
  if (!btn) return;
  btn.dataset.loading = String(Boolean(loading));
  btn.setAttribute("aria-busy", String(Boolean(loading)));
  if (loading) btn.setAttribute("aria-disabled", "true");
  else btn.removeAttribute("aria-disabled");
}

function formatShortCost(costNote) {
  const raw = String(costNote || "").trim();
  if (!raw) return "";
  if (/^free\b/i.test(raw)) return "Free";
  const priceMatch = raw.match(/\$\d+(?:\s*[-–]\s*\$?\d+)?/);
  if (priceMatch && raw.length > 20) return priceMatch[0];
  return raw.length <= 20 ? raw : `${raw.slice(0, 18)}...`;
}

function safeExternalEventUrl(url) {
  const clean = String(url || "").trim();
  if (!clean) return "";
  try {
    const parsed = new URL(clean);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "";
    if (parsed.hostname.toLowerCase() === "vertexaisearch.cloud.google.com") return "";
    return clean;
  } catch {
    return "";
  }
}

function googleMapsFallbackUrl(item) {
  if (item.google_maps_url) return item.google_maps_url;
  const q = [item.name || item.venue_name, item.address || formatLocationLabel(item)]
    .filter(Boolean)
    .join(" ");
  if (!q) return "";
  return `https://www.google.com/maps/search/?api=1&query=${encodeURIComponent(q)}`;
}

// ── Fetch Helper ─────────────────────────────────────────────────────────────

async function apiJson(path, options = {}) {
  const opts = {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  };
  const res = await fetch(path, opts);
  if (res.status === 401) {
    showAuthGate();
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

// ── Auth & Suite Switcher ────────────────────────────────────────────────────

function ensureGoogleSignIn() {
  const cid = state.publicConfig?.google_oauth_client_id;
  if (!cid) return;
  if (!_gsiCtrl) {
    _gsiCtrl = initGoogleSignIn({
      slot: "google-signin-slot",
      clientId: cid,
      onCredential: async (credential) => {
        try {
          $("auth-error").hidden = true;
          const data = await apiJson("/api/auth/google", {
            method: "POST",
            body: JSON.stringify({ credential }),
          });
          await onSignedIn(data);
        } catch (err) {
          $("auth-error").textContent = err.message || "Sign-in failed.";
          $("auth-error").hidden = false;
        }
      },
    });
  }
  let attempts = 0;
  const tryRender = () => {
    if ($("auth-view").hidden) return;
    if (_gsiCtrl.render() || attempts >= 30) return;
    attempts += 1;
    window.setTimeout(tryRender, 180);
  };
  tryRender();
}

function showAuthGate() {
  state.user = null;
  state.suite = null;
  $("app-shell").hidden = true;
  $("auth-view").hidden = false;
  if (state.publicConfig?.dev_bypass_active) {
    $("dev-login-wrap").hidden = false;
  }
  ensureGoogleSignIn();
}

async function onSignedIn(payload) {
  state.user = payload.user;
  state.suite = payload.suite || null;
  state.capabilities = payload.capabilities || state.capabilities;
  state.preferences = payload.preferences || state.preferences;
  state.facets = payload.facets || state.facets;

  $("auth-view").hidden = true;
  $("app-shell").hidden = false;

  const suiteMenu = $("suite-menu");
  if (suiteMenu && typeof suiteMenu.setSuite === "function") {
    suiteMenu.setSuite(state.suite || {}, state.user);
  }

  if (!state.homeCityAppliedOnce && state.preferences?.home_city) {
    state.placeFilters.city = state.preferences.home_city;
    state.homeCityAppliedOnce = true;
  }

  initDiscoverLocation();
  applyModeUi({ clearDiscover: false });

  if (_advisorDrawer?.isOpen()) {
    ensureAdvisorLoaded();
  }

  await refreshAllData();
  if (state.mode === "place") {
    tryAutoLocateNearbyPlaces();
  }
  await drainPendingShares();
}

async function signOut() {
  flushPendingUndoCommits({ keepalive: true });
  try {
    await fetch("/api/auth/logout", { method: "POST", credentials: "same-origin" });
  } catch {
    // ignore
  }
  if (typeof caches !== "undefined") {
    await caches.delete(SHARE_CACHE_NAME).catch(() => undefined);
  }
  await purgeOnSignOut({ dataCachePrefix: "radar-data-" });
  showAuthGate();
}

// ── Global Mode Switcher (Places | Events) & 3-Tab Navigation ────────────────

function updateSavedCountBadge() {
  const counts = state.nowData?.counts || {};
  const savedTotal =
    state.mode === "event"
      ? counts.events_active || 0
      : (counts.places_want || 0) + (counts.places_visited || 0);
  setCountBadge($("count-saved"), savedTotal);
}

function applyModeUi({ clearDiscover = true } = {}) {
  const isEvent = state.mode === "event";
  document.querySelectorAll("#mode-switch .mode-btn").forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.mode === state.mode));
  });

  $("now-places-view").hidden = isEvent;
  $("now-events-view").hidden = !isEvent;
  $("saved-places-view").hidden = isEvent;
  $("saved-events-view").hidden = !isEvent;

  updateSavedCountBadge();

  if (clearDiscover) {
    state.discoverResult = null;
  }
  syncDiscoverMeta();
  renderDiscoverResult();

  if (state.tab === "saved" && !isEvent && state.placesView === "map") {
    renderPlacesMap();
  } else if (isEvent) {
    destroyLeafletMap();
  }
}

function setMode(nextMode, { clearDiscover = true } = {}) {
  const valid = nextMode === "event" ? "event" : "place";
  if (state.mode === valid && clearDiscover) return;
  state.mode = valid;
  saveMode(valid);
  applyModeUi({ clearDiscover });
  if (state.tab === "discover") {
    loadDiscoverHistory();
  }
  if (valid === "place" && state.tab === "now" && state.nearMe.lat === null) {
    tryAutoLocateNearbyPlaces();
  }
}

function setActiveTab(nextTab) {
  const valid = ["now", "saved", "discover"].includes(nextTab) ? nextTab : "now";
  state.tab = valid;

  document.querySelectorAll(".desktop-tabs .tab-btn").forEach((btn) => {
    const active = btn.dataset.tab === valid;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  document.querySelectorAll(".mobile-nav-btn").forEach((btn) => {
    const active = btn.dataset.tab === valid;
    btn.classList.toggle("active", active);
    if (active) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  });

  swapPanel($("workspace-main"), () => {
    ["now", "saved", "discover"].forEach((t) => {
      $(`panel-${t}`).hidden = t !== valid;
    });
  });

  if (valid === "saved" && state.mode === "place" && state.placesView === "map") {
    renderPlacesMap();
  }
  if (valid === "discover") {
    loadDiscoverHistory();
    renderDiscoverHome();
  }
  if (valid === "now" && state.mode === "place" && state.nearMe.lat === null) {
    tryAutoLocateNearbyPlaces();
  }
}

// ── Shared Data Refresh ──────────────────────────────────────────────────────

async function refreshAllData() {
  await Promise.all([loadFacets(), loadNowData(), loadPlaces(), loadEvents(), loadTasteSummary()]);
}

async function loadTasteSummary() {
  try {
    state.tasteSummary = await apiJson("/api/taste");
    renderDiscoverHome();
  } catch {
    // ignore transient error
  }
}

async function loadFacets() {
  try {
    state.facets = await apiJson("/api/facets");
    renderFacetSelects();
    renderDiscoverAreaChips();
  } catch {
    // ignore transient error
  }
}

async function loadNowData() {
  const params = new URLSearchParams({ today: localTodayIso() });
  if (state.nearMe.lat !== null && state.nearMe.lng !== null) {
    params.set("lat", String(state.nearMe.lat));
    params.set("lng", String(state.nearMe.lng));
    params.set("radius_miles", String(state.nearMe.radiusMiles));
  }
  state.nowData = await apiJson(`/api/now?${params.toString()}`);
  renderNowTab();
}

async function loadPlaces() {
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
  renderPlacesList();
  if (state.placesView === "map" && state.tab === "saved" && state.mode === "place") {
    renderPlacesMap();
  }
}

async function loadEvents() {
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
  renderEventsTimeline();
}

// ── Zero-API-Cost Local Nearby Saved Places (5-mile radius) ──────────────────

async function tryAutoLocateNearbyPlaces() {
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

function requestNowNearbyPlaces({ triggerBtn = null, silent = false } = {}) {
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
      await Promise.all([loadNowData(), loadPlaces()]);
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

// ── Facet Dropdowns & Tag Chips ──────────────────────────────────────────────

function populateSelect(el, values, placeholder, selectedValue) {
  if (!el) return;
  el.replaceChildren();
  if (placeholder) {
    const def = document.createElement("option");
    def.value = "";
    def.textContent = placeholder;
    el.append(def);
  }
  for (const val of values || []) {
    const opt = document.createElement("option");
    opt.value = val;
    opt.textContent = val;
    el.append(opt);
  }
  el.value = (values || []).includes(selectedValue) ? selectedValue : "";
}

function renderFacetSelects() {
  const f = state.facets || {};
  const cities = f.cities || [];
  const pCity = state.placeFilters.city;
  const pAreas = pCity ? f.areas_by_city?.[pCity] || [] : Object.values(f.areas_by_city || {}).flat();
  const uniquePAreas = [...new Set(pAreas)].sort((a, b) => a.localeCompare(b));
  populateSelect($("places-city-select"), cities, "All cities", pCity);
  populateSelect($("places-area-select"), uniquePAreas, "All areas", state.placeFilters.area);

  const scopeKey = `${(pCity || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim()}|${(state.placeFilters.area || "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim()}`;
  let nbs = f.neighborhoods_by_scope?.[scopeKey] || [];
  if (!pCity) {
    nbs = [...new Set(Object.values(f.neighborhoods_by_scope || {}).flat())].sort((a, b) => a.localeCompare(b));
  }
  populateSelect($("places-neighborhood-select"), nbs, "All neighborhoods", state.placeFilters.neighborhood);
  populateSelect($("places-category-select"), PLACE_CATEGORIES, "All categories", state.placeFilters.category);

  const eCity = state.eventFilters.city;
  const eAreas = eCity ? f.areas_by_city?.[eCity] || [] : uniquePAreas;
  populateSelect($("events-city-select"), cities, "All cities", eCity);
  populateSelect($("events-area-select"), [...new Set(eAreas)], "All areas", state.eventFilters.area);
  populateSelect($("events-category-select"), EVENT_CATEGORIES, "All categories", state.eventFilters.category);

  // Place rating pills inside collapsible Filters drawer (Matches Picks)
  const pRatingWrap = $("places-rating-pills");
  if (pRatingWrap) {
    const showRating = state.placeFilters.status === "visited" || state.placeFilters.status === "all";
    if (!showRating && state.placeFilters.rating) state.placeFilters.rating = "";
    pRatingWrap.hidden = !showRating;
    pRatingWrap.replaceChildren();
    if (showRating) {
      for (const tier of RATING_TIERS) {
        const btn = createRatingBtn(tier, {
          className: "shelf-rating-chip",
          pressed: state.placeFilters.rating === tier.value,
        });
        btn.addEventListener("click", () => {
          state.placeFilters.rating = state.placeFilters.rating === tier.value ? "" : tier.value;
          renderFacetSelects();
          loadPlaces();
        });
        pRatingWrap.append(btn);
      }
    }
  }

  // Place tag filter chips
  const chipsWrap = $("places-tag-chips");
  const tags = (f.place_tags || []).slice(0, 18);
  chipsWrap.replaceChildren();
  if (tags.length) {
    chipsWrap.hidden = false;
    for (const t of tags) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "tb-chip";
      btn.setAttribute("aria-pressed", String(state.placeFilters.tag === t));
      const span = document.createElement("span");
      span.textContent = t;
      btn.append(span);
      btn.addEventListener("click", () => {
        state.placeFilters.tag = state.placeFilters.tag === t ? "" : t;
        renderFacetSelects();
        loadPlaces();
      });
      chipsWrap.append(btn);
    }
  } else {
    chipsWrap.hidden = true;
  }

  const pActiveCount = [
    state.placeFilters.city,
    state.placeFilters.area,
    state.placeFilters.neighborhood,
    state.placeFilters.category,
    state.placeFilters.rating,
    state.placeFilters.tag,
  ].filter(Boolean).length;
  const pToggleBtn = $("places-filters-toggle-btn");
  const pBadge = $("places-filters-badge");
  const pFooter = $("places-filters-footer");
  if (pToggleBtn) pToggleBtn.classList.toggle("has-filters", pActiveCount > 0);
  if (pBadge) {
    setCountBadge(pBadge, pActiveCount);
    pBadge.hidden = pActiveCount === 0;
  }
  if (pFooter) pFooter.hidden = pActiveCount === 0 && !state.placeFilters.q.trim();

  const eActiveCount = [
    state.eventFilters.month,
    state.eventFilters.city,
    state.eventFilters.area,
    state.eventFilters.category,
    state.eventFilters.status && state.eventFilters.status !== "all" ? state.eventFilters.status : "",
  ].filter(Boolean).length;
  const eToggleBtn = $("events-filters-toggle-btn");
  const eBadge = $("events-filters-badge");
  const eFooter = $("events-filters-footer");
  if (eToggleBtn) eToggleBtn.classList.toggle("has-filters", eActiveCount > 0);
  if (eBadge) {
    setCountBadge(eBadge, eActiveCount);
    eBadge.hidden = eActiveCount === 0;
  }
  if (eFooter) eFooter.hidden = eActiveCount === 0 && !state.eventFilters.q.trim();
}

// ── Tab 1: NOW Renderer (Mode-Aware: Nearby Saved Places OR Upcoming Events) ─

function renderNowTab() {
  const data = state.nowData;
  if (!data) return;

  const counts = data.counts || {};
  const pWant = counts.places_want || 0;
  const pVisited = counts.places_visited || 0;
  const pPassed = counts.places_passed || 0;
  const pTotal = pWant + pVisited + pPassed;

  updateSavedCountBadge();
  setCountBadge($("pill-places-want-count"), pWant);
  setCountBadge($("pill-places-visited-count"), pVisited);
  setCountBadge($("pill-places-passed-count"), pPassed);

  const pSub = $("places-subheading");
  if (pSub) pSub.textContent = `${pTotal} place${pTotal === 1 ? "" : "s"} tracked (${pVisited} visited, ${pWant} want to go)`;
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
      empty.textContent = "No saved places within 5 miles yet. Tap + to add a spot or check Discover.";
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
    empty.textContent = "No Want-to-Go places saved yet. Tap + in the top bar or try Discover.";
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
    empty.textContent = "No upcoming events saved yet. Tap + to add a flyer or link, or try Discover.";
    upList.append(empty);
  }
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
      await refreshAllData();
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
    await refreshAllData();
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
    await loadNowData();
  });

  actions.append(missBtn, dismissBtn);
  row.append(head, actions, body);
  return row;
}

// ── Tab 2 (Saved): PLACES List & Leaflet Map ─────────────────────────────────

function buildPlaceCard(place) {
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
  titleBtn.addEventListener("click", () => openPlaceDetailDialog(place.id));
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
      await refreshAllData();
      openPlaceDetailDialog(place.id);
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
    setMode("place");
    const loc = [place.area, place.city].filter(Boolean).join(", ");
    if (loc) selectDiscoverLocation(loc, { persistPrefs: false });
    $("discover-query-input").value = `Spots with a similar vibe to ${place.name}`;
    setActiveTab("discover");
    runDiscover();
  });
  actions.append(simBtn);

  const detailBtn = document.createElement("button");
  detailBtn.type = "button";
  detailBtn.className = "btn btn-ghost btn-sm";
  const detSp = document.createElement("span");
  detSp.textContent = "Details";
  detailBtn.append(detSp);
  detailBtn.addEventListener("click", () => openPlaceDetailDialog(place.id));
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

function renderPlacesList() {
  const container = $("places-list");
  preserveViewportState($("workspace-main"), () => {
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
  }, { focusContainer: container });
}

function destroyLeafletMap() {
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

function renderPlacesMap() {
  const container = $("places-map-container");

  const valid = state.places.filter(
    (p) => typeof p.lat === "number" && typeof p.lng === "number" && !Number.isNaN(p.lat) && !Number.isNaN(p.lng),
  );
  if (!valid.length) {
    destroyLeafletMap();
    container.replaceChildren();
    const empty = document.createElement("div");
    empty.className = "map-empty";
    empty.textContent = "No places in this filter have coordinates yet. Add a place with + or click Refresh Places Info.";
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
      if (_activeLeafletMap) {
        try {
          _activeLeafletMap.invalidateSize();
        } catch {
          // ignore
        }
      }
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
    openBtn.addEventListener("click", () => openPlaceDetailDialog(p.id));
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

// ── Tab 2 (Saved): EVENTS Timeline ───────────────────────────────────────────

function buildEventCard(ev) {
  const card = document.createElement("article");
  card.className = "shelf-item-card";

  const head = document.createElement("div");
  head.className = "shelf-item-head";
  const titleBtn = document.createElement("button");
  titleBtn.type = "button";
  titleBtn.className = "shelf-item-title-btn";
  titleBtn.textContent = ev.title;
  titleBtn.addEventListener("click", () => openEventDetailDialog(ev.id));
  head.append(titleBtn);

  if (ev.closing_soon) {
    const pill = document.createElement("span");
    pill.className = "badge pill-danger";
    pill.textContent = ev.days_until_end === 0 ? "Ends today" : `Closes in ${ev.days_until_end}d`;
    head.append(pill);
  } else if (ev.is_ongoing) {
    const b = document.createElement("span");
    b.className = "badge pill-accent";
    b.textContent = "Ongoing";
    head.append(b);
  }
  if (ev.rating) {
    const rPill = document.createElement("span");
    rPill.className = ev.rating === "Great" ? "badge pill-ok" : ev.rating === "Bad" ? "badge pill-danger" : "badge";
    rPill.textContent = ev.rating;
    head.append(rPill);
  } else if (ev.status === "ticketed") {
    const gPill = document.createElement("span");
    gPill.className = "badge pill-ok";
    gPill.textContent = "Going";
    head.append(gPill);
  }
  const shortCost = formatShortCost(ev.cost_note);
  if (shortCost) {
    const cPill = document.createElement("span");
    cPill.className = "badge badge-quiet";
    cPill.textContent = shortCost;
    head.append(cPill);
  }

  const body = document.createElement("div");
  body.className = "shelf-item-body";

  const line = document.createElement("div");
  line.className = "shelf-item-meta";
  const datePart = document.createElement("span");
  datePart.textContent = formatEventDateLabel(ev);
  line.append(datePart);

  const locShort = [ev.neighborhood, ev.area].filter(Boolean).join(", ") || ev.city;
  if (ev.linked_place) {
    const sep = document.createElement("span");
    sep.textContent = "·";
    const linkBtn = document.createElement("button");
    linkBtn.type = "button";
    linkBtn.className = "inline-icon-link inline-link-btn";
    const sp = document.createElement("span");
    sp.textContent = ev.linked_place.name;
    linkBtn.append(tbIcon("pin", "sm"), sp);
    linkBtn.addEventListener("click", () => openPlaceDetailDialog(ev.linked_place.id));
    line.append(sep, linkBtn);
    if (locShort) {
      const rest = document.createElement("span");
      rest.textContent = `· ${locShort}`;
      line.append(rest);
    }
  } else {
    const restParts = [
      ev.venue_name,
      locShort,
      typeof ev.distance_miles === "number" ? formatDistanceShort({ distance_miles: ev.distance_miles }) : "",
    ].filter(Boolean);
    if (restParts.length) {
      const rest = document.createElement("span");
      rest.textContent = `· ${restParts.join(" · ")}`;
      line.append(rest);
    }
  }
  body.append(line);

  const evBlurb = ev.description || ev.notes;
  if (evBlurb) {
    const desc = document.createElement("p");
    desc.className = "tiny";
    desc.textContent = evBlurb.length > 220 ? `${evBlurb.slice(0, 218)}...` : evBlurb;
    body.append(desc);
  }

  const actions = document.createElement("div");
  actions.className = "shelf-item-actions";

  if (ev.status === "want") {
    const gBtn = document.createElement("button");
    gBtn.type = "button";
    gBtn.className = "btn btn-secondary btn-sm";
    const gSp = document.createElement("span");
    gSp.textContent = "Going";
    gBtn.append(gSp);
    gBtn.addEventListener("click", async () => {
      await apiJson(`/api/events/${encodeURIComponent(ev.id)}`, {
        method: "PATCH",
        body: JSON.stringify({ status: "ticketed" }),
      });
      await refreshAllData();
    });
    actions.append(gBtn);
  } else if (ev.status === "ticketed") {
    const aBtn = document.createElement("button");
    aBtn.type = "button";
    aBtn.className = "btn btn-secondary btn-sm";
    const aSp = document.createElement("span");
    aSp.textContent = "Attended";
    aBtn.append(aSp);
    aBtn.addEventListener("click", async () => {
      await apiJson(`/api/events/${encodeURIComponent(ev.id)}`, {
        method: "PATCH",
        body: JSON.stringify({ status: "attended" }),
      });
      await refreshAllData();
      openEventDetailDialog(ev.id);
    });
    actions.append(aBtn);
  }

  const detBtn = document.createElement("button");
  detBtn.type = "button";
  detBtn.className = "btn btn-ghost btn-sm";
  const dSp = document.createElement("span");
  dSp.textContent = "Details";
  detBtn.append(dSp);
  detBtn.addEventListener("click", () => openEventDetailDialog(ev.id));
  actions.append(detBtn);

  const extUrl = safeExternalEventUrl(ev.ticket_url) || safeExternalEventUrl(ev.info_url);
  if (extUrl) {
    const a = document.createElement("a");
    a.className = "btn btn-ghost btn-sm";
    a.href = extUrl;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    const sp = document.createElement("span");
    sp.textContent = "Info";
    a.append(sp, tbIcon("external", "sm"));
    actions.append(a);
  }

  card.append(head, actions, body);
  return card;
}

function renderEventsTimeline() {
  const wrap = $("events-timeline");
  preserveViewportState($("workspace-main"), () => {
    wrap.replaceChildren();
    if (!state.events.length) {
      const empty = document.createElement("div");
      empty.className = "empty-state";
      empty.textContent = "No matching events in this window. Tap + to add a flyer or link, or try Discover.";
      wrap.append(empty);
      return;
    }

    if (state.eventFilters.window === "archive" || state.eventFilters.month) {
      const list = document.createElement("div");
      list.className = "shelf-list";
      for (const ev of state.events) list.append(buildEventCard(ev));
      wrap.append(list);
      return;
    }

    const today = parsePlainDate(localTodayIso());
    const groups = {
      "This Week": [],
      "This Month": [],
      "Next Month": [],
      "Later & Ongoing": [],
    };

    for (const ev of state.events) {
      const sd = parsePlainDate(ev.start_date);
      if (!sd || !today) {
        groups["Later & Ongoing"].push(ev);
        continue;
      }
      const dStart = typeof ev.days_until_start === "number" ? ev.days_until_start : 999;
      if (dStart <= 7 || ev.closing_soon) {
        groups["This Week"].push(ev);
      } else if (sd.year === today.year && sd.month === today.month) {
        groups["This Month"].push(ev);
      } else if (
        (today.month === 12 && sd.year === today.year + 1 && sd.month === 1) ||
        (sd.year === today.year && sd.month === today.month + 1)
      ) {
        groups["Next Month"].push(ev);
      } else {
        groups["Later & Ongoing"].push(ev);
      }
    }

    for (const [label, items] of Object.entries(groups)) {
      if (!items.length) continue;
      const sec = document.createElement("div");
      sec.className = "timeline-group";
      const bar = document.createElement("div");
      bar.className = "section-bar";
      const h = document.createElement("h2");
      h.textContent = label;
      const cnt = document.createElement("span");
      cnt.className = "muted tiny num";
      cnt.textContent = String(items.length);
      bar.append(h, cnt);
      const list = document.createElement("div");
      list.className = "shelf-list";
      for (const ev of items) list.append(buildEventCard(ev));
      sec.append(bar, list);
      wrap.append(sec);
    }
  }, { focusContainer: wrap });
}

// ── Tab 3: DISCOVER (Mode-Aware via Topbar Switch + Area Chips & Location Modal) ─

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

function initDiscoverLocation() {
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
  state.preferences = { ...(state.preferences || {}), favorite_areas: cleanList };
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

function selectDiscoverLocation(nextLoc, { persistPrefs = false } = {}) {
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

function renderDiscoverAreaChips() {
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

function syncDiscoverMeta() {
  const isEvent = state.mode === "event";
  state.discoverQuickFilter = "";
  state.discoverEventWindow = "active";
  $("discover-submit-label").textContent = isEvent ? "Scout Events" : "Scout Places";
  $("discover-refiner-label").textContent = isEvent ? "When" : "Vibe";
  $("discover-surprise-btn").hidden = false;
  $("discover-include-saved-wrap").hidden = isEvent;
  $("discover-query-input").placeholder = isEvent
    ? "e.g. Interesting art gallery shows, jazz concerts, food pop-ups..."
    : "e.g. Good Jamaican restaurants, quiet cafes, natural wine bars...";
  renderDiscoverAreaChips();
  renderDiscoverQuickChips();
  renderDiscoverHome();
}

function renderDiscoverHome() {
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
}

async function loadDiscoverHistory() {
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

async function runDiscover({ surprise = false, reroll = false, refinement = "" } = {}) {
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
    ? "Searching Google for live upcoming events and matching against your list."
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
        category: "",
        window: isEvent ? state.discoverEventWindow || "active" : "active",
        surprise,
        include_saved: Boolean($("discover-include-saved").checked),
        live_web: true,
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

function renderDiscoverResult() {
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
      empty.textContent = "No new public events found for that query. Try broadening the location or timeframe.";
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
    empty.textContent = "No verified places returned for that query. Try Reroll or a wider neighborhood.";
    grid.append(empty);
    return;
  }
  for (const item of res.items) {
    grid.append(buildDiscoveredPlaceCard(item));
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

  const mapsUrl = googleMapsFallbackUrl(item);
  if (mapsUrl || item.website_url) {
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
    if (item.website_url) {
      const a = document.createElement("a");
      a.className = "inline-icon-link";
      a.href = item.website_url;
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
  const actions = document.createElement("div");
  actions.className = "pick-action-row";

  const moreBtn = document.createElement("button");
  moreBtn.type = "button";
  moreBtn.className = "btn btn-ai btn-sm";
  const msp = document.createElement("span");
  msp.textContent = "More like this";
  moreBtn.append(tbIcon("robot"), msp);
  moreBtn.addEventListener("click", () => {
    $("discover-query-input").value = `More places with the appeal of ${item.name}`;
    runDiscover();
  });
  actions.append(moreBtn);

  const ratingStrip = document.createElement("div");
  ratingStrip.className = "rating-strip";
  ratingStrip.hidden = true;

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
          google_maps_url: item.google_maps_url || "",
          website_url: item.website_url || "",
          price_level: item.price_level || "",
          business_status: item.business_status || "unknown",
          status,
          rating,
          source: "discover",
          description: item.description || "",
          notes: "",
        }),
      });
      await refreshAllData();
    };

    const wantBtn = document.createElement("button");
    wantBtn.type = "button";
    wantBtn.className = "btn btn-primary btn-sm";
    const wsp = document.createElement("span");
    wsp.textContent = "Add";
    wantBtn.append(wsp);
    wantBtn.addEventListener("click", async () => {
      await savePlaceWithStatus("want");
      wantBtn.className = "btn btn-secondary btn-sm";
      wantBtn.disabled = true;
      wsp.textContent = "Added";
      card.classList.add("is-logged");
    });

    const visBtn = document.createElement("button");
    visBtn.type = "button";
    visBtn.className = "btn btn-secondary btn-sm";
    const vSp = document.createElement("span");
    vSp.textContent = "Visited";
    visBtn.append(vSp);
    for (const tier of RATING_TIERS) {
      const rb = createRatingBtn(tier);
      rb.addEventListener("click", async () => {
        ratingStrip.hidden = true;
        await savePlaceWithStatus("visited", tier.value);
        card.classList.add("is-logged");
      });
      ratingStrip.append(rb);
    }
    visBtn.addEventListener("click", () => {
      ratingStrip.hidden = !ratingStrip.hidden;
    });

    const passBtn = document.createElement("button");
    passBtn.type = "button";
    passBtn.className = "btn btn-ghost btn-sm";
    const pSp = document.createElement("span");
    pSp.textContent = "Pass";
    passBtn.append(pSp);
    passBtn.addEventListener("click", async () => {
      await savePlaceWithStatus("passed");
      showToast(`Passed on "${item.name}".`, { tone: "accent" });
      card.remove();
    });

    actions.append(wantBtn, visBtn, passBtn);
  }

  footer.append(actions, ratingStrip);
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

  const url = safeExternalEventUrl(item.ticket_url) || safeExternalEventUrl(item.info_url);
  if (url) {
    const links = document.createElement("div");
    links.className = "pick-links";
    const a = document.createElement("a");
    a.className = "inline-icon-link";
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    const usp = document.createElement("span");
    usp.textContent = safeExternalEventUrl(item.ticket_url) ? "Tickets" : "Event Info";
    a.append(usp, tbIcon("external", "sm"));
    links.append(a);
    card.append(links);
  }

  const footer = document.createElement("footer");
  footer.className = "pick-footer";
  const actions = document.createElement("div");
  actions.className = "pick-action-row";

  const saveBtn = document.createElement("button");
  saveBtn.type = "button";
  saveBtn.className = "btn btn-primary btn-sm";
  const sp = document.createElement("span");
  sp.textContent = "Add Event";
  saveBtn.append(sp);
  saveBtn.addEventListener("click", async () => {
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
    saveBtn.className = "btn btn-secondary btn-sm";
    saveBtn.disabled = true;
    sp.textContent = "Added";
    card.classList.add("is-logged");
    await refreshAllData();
  });
  actions.append(saveBtn);

  footer.append(actions);
  card.append(footer);
  return card;
}

// ── Single `+` Add to Radar Modal (Picks One-Step Autofill + Mobile My Location) ─

function isAcceptedAttachment(file) {
  if (!file) return false;
  const mime = String(file.type || "").toLowerCase();
  if (ACCEPTED_ATTACHMENT_MIME_PREFIXES.some((p) => mime.startsWith(p))) return true;
  return ACCEPTED_ATTACHMENT_EXT_RE.test(String(file.name || ""));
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

function syncAddDialogUi() {
  const source = $("add-source-input").value === "location" ? "location" : "autofill";
  const kindHint = $("add-kind-input").value || "auto";
  const effectiveKind = kindHint === "auto" ? state.mode : kindHint;
  const status = $("add-status-input").value || "want";
  const rating = $("add-rating-input").value || "";
  const isEvent = effectiveKind === "event";
  const isLocation = source === "location";

  document.querySelectorAll("#add-source-toggle button").forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.addSource === source));
  });
  document.querySelectorAll("#add-kind-toggle button").forEach((btn) => {
    btn.setAttribute("aria-pressed", String(btn.dataset.addKind === kindHint));
  });
  document.querySelectorAll("#add-status-toggle button").forEach((btn) => {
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

function openAddDialog({ source = "autofill", prefillText = "", prefillFile = null, kindHint = "auto", statusNote = "" } = {}) {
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

  document.querySelectorAll("#nearby-chooser-filters button").forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.nearbyFilter === nc.filter));
  });
  $("nearby-widen-label").textContent = nc.radiusM >= 150 ? "Narrow to 75 m" : "Widen to 150 m";

  if (nc.loading) {
    $("nearby-chooser-sub").textContent = "Pinpointing visitable spots right where you are...";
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
        ? `No visitable places found within ${nc.radiusM} m. Tap 'Widen to 150 m' or switch to Autofill.`
        : "No visitable places matched that filter right here. Try 'All' or switch to Autofill.";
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
        openPlaceDetailDialog(spot.saved_place_id);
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
        await refreshAllData();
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

function initAddDialog() {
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

  document.querySelectorAll("#add-source-toggle button").forEach((btn) => {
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

  document.querySelectorAll("#add-kind-toggle button").forEach((btn) => {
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

  document.querySelectorAll("#add-status-toggle button").forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.dataset.addStatus || "want";
      $("add-status-input").value = next;
      if (next !== "visited") $("add-rating-input").value = "";
      syncAddDialogUi();
    });
  });

  document.querySelectorAll("#nearby-chooser-filters button").forEach((btn) => {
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
        body: fd,
        signal: _addAbort.signal,
      });
      if (resp.status === 401) {
        closeDialog(dlg);
        showAuthGate();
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
      await refreshAllData();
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

// ── Edit Existing Place or Event Dialog ──────────────────────────────────────

function renderRatingPicker(container, selectedValue, onSelect) {
  container.replaceChildren();
  for (const tier of RATING_TIERS) {
    const btn = createRatingBtn(tier, { pressed: selectedValue === tier.value });
    btn.addEventListener("click", () => {
      const next = selectedValue === tier.value ? "" : tier.value;
      onSelect(next);
    });
    container.append(btn);
  }
}

function syncEditEntityUi() {
  const kind = $("edit-entity-type").value === "event" ? "event" : "place";
  const isEvent = kind === "event";

  $("edit-name-label").textContent = isEvent ? "Event Title" : "Place Name";
  $("edit-event-venue-block").hidden = !isEvent;
  $("edit-event-dates-block").hidden = !isEvent;
  $("edit-place-extra-block").hidden = isEvent;

  const curCat = $("edit-category-select").value;
  populateSelect(
    $("edit-category-select"),
    isEvent ? EVENT_CATEGORIES : PLACE_CATEGORIES,
    "",
    curCat,
  );
  if (!$("edit-category-select").value) {
    $("edit-category-select").value = isEvent ? "Exhibit & Art" : "Restaurant";
  }

  const curStatus = $("edit-status-select").value;
  const stEl = $("edit-status-select");
  stEl.replaceChildren();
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
    stEl.append(o);
  }
  stEl.value = opts.some(([v]) => v === curStatus) ? curStatus : "want";

  if (isEvent) {
    const linkSel = $("edit-place-link-select");
    const curLink = linkSel.value;
    linkSel.replaceChildren();
    const standalone = document.createElement("option");
    standalone.value = "";
    standalone.textContent = "Standalone venue";
    linkSel.append(standalone);
    for (const p of state.places) {
      const o = document.createElement("option");
      o.value = p.id;
      o.textContent = `${p.name}${p.neighborhood ? ` (${p.neighborhood})` : ""}`;
      linkSel.append(o);
    }
    linkSel.value = curLink;
  }

  renderRatingPicker($("edit-rating-picker"), $("edit-rating").value, (next) => {
    $("edit-rating").value = next;
    syncEditEntityUi();
  });
}

function openEditDialog({ editPlace = null, editEvent = null } = {}) {
  $("edit-form").reset();
  if (editPlace) {
    $("edit-dialog-title").textContent = "Edit Place";
    $("edit-id").value = editPlace.id;
    $("edit-entity-type").value = "place";
    syncEditEntityUi();
    $("edit-name-input").value = editPlace.name || "";
    $("edit-category-select").value = editPlace.category || "Restaurant";
    $("edit-status-select").value = editPlace.status || "want";
    $("edit-city-input").value = editPlace.city || "";
    $("edit-area-input").value = editPlace.area || "";
    $("edit-neighborhood-input").value = editPlace.neighborhood || "";
    $("edit-address-input").value = editPlace.address || "";
    $("edit-price-select").value = editPlace.price_level || "";
    $("edit-website-input").value = editPlace.website_url || "";
    $("edit-maps-url-input").value = editPlace.google_maps_url || "";
    $("edit-google-place-id").value = editPlace.google_place_id || "";
    $("edit-lat").value = editPlace.lat ?? "";
    $("edit-lng").value = editPlace.lng ?? "";
    $("edit-business-status").value = editPlace.business_status || "unknown";
    $("edit-rating").value = editPlace.rating || "";
    $("edit-tags-input").value = (editPlace.tags || []).join(", ");
    $("edit-rec-by-input").value = editPlace.recommended_by || "";
    $("edit-description-input").value = editPlace.description || "";
    $("edit-notes-input").value = editPlace.notes || "";
  } else if (editEvent) {
    $("edit-dialog-title").textContent = "Edit Event";
    $("edit-id").value = editEvent.id;
    $("edit-entity-type").value = "event";
    syncEditEntityUi();
    $("edit-name-input").value = editEvent.title || "";
    $("edit-category-select").value = editEvent.category || "Exhibit & Art";
    $("edit-status-select").value = editEvent.status || "want";
    $("edit-venue-input").value = editEvent.venue_name || "";
    $("edit-place-link-select").value = editEvent.place_id || "";
    $("edit-city-input").value = editEvent.city || "";
    $("edit-area-input").value = editEvent.area || "";
    $("edit-neighborhood-input").value = editEvent.neighborhood || "";
    $("edit-address-input").value = editEvent.address || "";
    $("edit-lat").value = editEvent.lat ?? "";
    $("edit-lng").value = editEvent.lng ?? "";
    $("edit-start-date").value = editEvent.start_date || "";
    $("edit-end-date").value = editEvent.end_date || "";
    $("edit-start-time").value = editEvent.start_time || "";
    $("edit-end-time").value = editEvent.end_time || "";
    $("edit-recurrence-input").value = editEvent.recurrence_note || "";
    $("edit-ticket-deadline").value = editEvent.ticket_deadline || "";
    $("edit-cost-input").value = editEvent.cost_note || "";
    $("edit-ticket-url").value = editEvent.ticket_url || "";
    $("edit-info-url").value = editEvent.info_url || "";
    $("edit-rating").value = editEvent.rating || "";
    $("edit-tags-input").value = (editEvent.tags || []).join(", ");
    $("edit-rec-by-input").value = editEvent.recommended_by || "";
    $("edit-description-input").value = editEvent.description || "";
    $("edit-notes-input").value = editEvent.notes || "";
  } else {
    return;
  }

  syncEditEntityUi();
  setBtnLoading($("edit-save-btn"), false);
  openDialog($("edit-dialog"), { initialFocus: $("edit-name-input") });
}

// ── Place Detail & Visit Log Modal ───────────────────────────────────────────

async function openPlaceDetailDialog(placeId) {
  state.activeDetailPlaceId = placeId;
  try {
    const res = await apiJson(`/api/places/${encodeURIComponent(placeId)}`);
    renderPlaceDetail(res.place, res.events || []);
    openDialog($("place-detail-dialog"));
  } catch (err) {
    showToast(err.message || "Could not load place details.", { tone: "danger" });
  }
}

function renderPlaceDetail(place, linkedEvents) {
  $("place-detail-title").textContent = place.name;
  $("place-detail-sub").textContent = [place.category, place.price_level, formatLocationLabel(place)]
    .filter(Boolean)
    .join(" · ");

  const meta = $("place-detail-meta");
  meta.replaceChildren();
  if (place.address) {
    const a = document.createElement("div");
    a.className = "muted tiny";
    a.textContent = place.address;
    meta.append(a);
  }
  if (place.business_status === "permanently_closed") {
    const w = document.createElement("div");
    w.className = "badge pill-danger";
    w.textContent = "Google Places reports this location as Permanently Closed.";
    meta.append(w);
  } else if (place.business_status === "temporarily_closed") {
    const w = document.createElement("div");
    w.className = "badge pill-warn";
    w.textContent = "Google Places reports this location as Temporarily Closed.";
    meta.append(w);
  }
  if (place.description) {
    const d = document.createElement("p");
    d.className = "detail-description";
    d.textContent = place.description;
    meta.append(d);
  }
  if (place.recommended_by) {
    const r = document.createElement("div");
    r.className = "muted tiny";
    r.textContent = `Recommended by: ${place.recommended_by}`;
    meta.append(r);
  }
  if (place.tags?.length) {
    const tRow = document.createElement("div");
    tRow.className = "tb-chip-bar";
    for (const t of place.tags) {
      const b = document.createElement("span");
      b.className = "badge badge-quiet";
      b.textContent = t;
      tRow.append(b);
    }
    meta.append(tRow);
  }

  const links = $("place-detail-links");
  links.replaceChildren();
  const mapsUrl = googleMapsFallbackUrl(place);
  if (mapsUrl) {
    const a = document.createElement("a");
    a.className = "inline-icon-link";
    a.href = mapsUrl;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    const sp = document.createElement("span");
    sp.textContent = "Open in Google Maps";
    a.append(sp, tbIcon("external", "sm"));
    links.append(a);
  }
  if (place.website_url) {
    const a = document.createElement("a");
    a.className = "inline-icon-link";
    a.href = place.website_url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    const sp = document.createElement("span");
    sp.textContent = "Website";
    a.append(sp, tbIcon("external", "sm"));
    links.append(a);
  }

  document.querySelectorAll("#place-detail-status-row button").forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.detailStatus === place.status));
  });

  renderRatingPicker($("place-detail-rating-row"), place.rating, async (nextRating) => {
    const patch = { rating: nextRating };
    if (nextRating && place.status === "want") patch.status = "visited";
    const res = await apiJson(`/api/places/${encodeURIComponent(place.id)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    });
    renderPlaceDetail(res.place, linkedEvents);
    await refreshAllData();
  });

  // Personal notes (collapsible + Add Notes / Edit Notes)
  const notesDisplay = $("place-notes-display");
  const notesForm = $("place-notes-form");
  const notesInput = $("place-notes-input");
  const notesToggleLabel = $("place-notes-toggle-label");
  notesForm.hidden = true;
  notesInput.value = place.notes || "";
  if (place.notes) {
    notesDisplay.textContent = place.notes;
    notesDisplay.hidden = false;
    notesToggleLabel.textContent = "Edit Notes";
  } else {
    notesDisplay.textContent = "";
    notesDisplay.hidden = true;
    notesToggleLabel.textContent = "Add Notes";
  }

  const evSec = $("place-detail-events-section");
  const evList = $("place-detail-events-list");
  evList.replaceChildren();
  if (linkedEvents.length) {
    evSec.hidden = false;
    for (const ev of linkedEvents) {
      const row = document.createElement("div");
      row.className = "visit-row";
      const txt = document.createElement("div");
      const st = document.createElement("strong");
      st.textContent = ev.title;
      const sm = document.createElement("div");
      sm.className = "muted tiny";
      sm.textContent = `${formatEventDateLabel(ev)} · ${ev.status}`;
      txt.append(st, sm);
      row.append(txt);
      evList.append(row);
    }
  } else {
    evSec.hidden = true;
  }

  const visits = place.visits || [];
  const visitCount = visits.length || place.visit_count || 0;
  const countBadge = $("place-detail-visit-count");
  countBadge.textContent = `${visitCount} visit${visitCount === 1 ? "" : "s"}`;
  countBadge.hidden = visitCount === 0;
  $("place-visit-form").hidden = true;
  $("visit-date-input").value = localTodayIso();
  $("visit-notes-input").value = "";

  const vList = $("place-visits-list");
  vList.replaceChildren();
  if (visits.length) {
    for (const v of visits) {
      const row = document.createElement("div");
      row.className = "visit-row";
      const left = document.createElement("div");
      const dt = document.createElement("strong");
      dt.textContent = formatPlainDate(v.visited_on, { includeYear: true }) || v.visited_on;
      left.append(dt);
      if (v.notes) {
        const nt = document.createElement("div");
        nt.className = "muted tiny";
        nt.textContent = v.notes;
        left.append(nt);
      }
      const del = document.createElement("button");
      del.type = "button";
      del.className = "btn-icon btn-icon-danger";
      del.setAttribute("aria-label", "Delete visit log entry");
      del.append(tbIcon("trash", "sm"));
      del.addEventListener("click", async () => {
        const res = await apiJson(
          `/api/places/${encodeURIComponent(place.id)}/visits/${encodeURIComponent(v.id)}`,
          { method: "DELETE" },
        );
        renderPlaceDetail(res.place, linkedEvents);
        await refreshAllData();
      });
      row.append(left, del);
      vList.append(row);
    }
  }

  $("place-detail-edit-btn").onclick = () => {
    closeDialog($("place-detail-dialog"));
    openEditDialog({ editPlace: place });
  };
  $("place-detail-delete-btn").onclick = async () => {
    const ok = await confirmDialog({
      title: "Delete place",
      message: `Remove "${place.name}" and its visit log from Radar?`,
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    await apiJson(`/api/places/${encodeURIComponent(place.id)}`, { method: "DELETE" });
    closeDialog($("place-detail-dialog"));
    showToast(`Deleted "${place.name}".`, { tone: "accent" });
    await refreshAllData();
  };
}

// ── Event Details Modal (Mirrors Place Details) ──────────────────────────────

async function openEventDetailDialog(eventId) {
  state.activeDetailEventId = eventId;
  try {
    const res = await apiJson(`/api/events/${encodeURIComponent(eventId)}`);
    renderEventDetail(res.event);
    openDialog($("event-detail-dialog"));
  } catch (err) {
    showToast(err.message || "Could not load event details.", { tone: "danger" });
  }
}

function renderEventDetail(ev) {
  $("event-detail-title").textContent = ev.title;
  $("event-detail-sub").textContent = [
    ev.is_ongoing ? "Ongoing" : "",
    formatEventDateLabel(ev),
    ev.category,
  ]
    .filter(Boolean)
    .join(" · ");

  const meta = $("event-detail-meta");
  meta.replaceChildren();

  const venueLoc = [ev.venue_name, formatLocationLabel(ev)].filter(Boolean).join(" — ");
  if (ev.linked_place) {
    const vRow = document.createElement("div");
    vRow.className = "shelf-item-meta";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "inline-icon-link inline-link-btn";
    const sp = document.createElement("span");
    sp.textContent = ev.linked_place.name;
    btn.append(tbIcon("pin", "sm"), sp);
    btn.addEventListener("click", () => {
      closeDialog($("event-detail-dialog"));
      openPlaceDetailDialog(ev.linked_place.id);
    });
    vRow.append(btn);
    const locRest = formatLocationLabel(ev);
    if (locRest) {
      const rest = document.createElement("span");
      rest.textContent = `· ${locRest}`;
      vRow.append(rest);
    }
    meta.append(vRow);
  } else if (venueLoc) {
    const vDiv = document.createElement("div");
    vDiv.className = "muted tiny";
    vDiv.textContent = venueLoc;
    meta.append(vDiv);
  }

  if (ev.address) {
    const a = document.createElement("div");
    a.className = "muted tiny";
    a.textContent = ev.address;
    meta.append(a);
  }
  if (ev.cost_note) {
    const c = document.createElement("div");
    c.className = "muted tiny";
    c.textContent = `Cost: ${ev.cost_note}`;
    meta.append(c);
  }
  if (ev.ticket_deadline && !ev.is_past) {
    const d = document.createElement("div");
    d.className = "badge pill-warn";
    d.textContent = `RSVP by ${formatPlainDate(ev.ticket_deadline)}`;
    meta.append(d);
  }
  if (ev.description) {
    const desc = document.createElement("p");
    desc.className = "detail-description";
    desc.textContent = ev.description;
    meta.append(desc);
  }
  if (ev.recommended_by) {
    const r = document.createElement("div");
    r.className = "muted tiny";
    r.textContent = `Recommended by: ${ev.recommended_by}`;
    meta.append(r);
  }
  if (ev.tags?.length) {
    const tRow = document.createElement("div");
    tRow.className = "tb-chip-bar";
    for (const t of ev.tags) {
      const b = document.createElement("span");
      b.className = "badge badge-quiet";
      b.textContent = t;
      tRow.append(b);
    }
    meta.append(tRow);
  }

  const links = $("event-detail-links");
  links.replaceChildren();
  const ticketUrl = safeExternalEventUrl(ev.ticket_url);
  const infoUrl = safeExternalEventUrl(ev.info_url);
  if (ticketUrl) {
    const a = document.createElement("a");
    a.className = "inline-icon-link";
    a.href = ticketUrl;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    const sp = document.createElement("span");
    sp.textContent = "Tickets";
    a.append(sp, tbIcon("external", "sm"));
    links.append(a);
  }
  if (infoUrl && infoUrl !== ticketUrl) {
    const a = document.createElement("a");
    a.className = "inline-icon-link";
    a.href = infoUrl;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    const sp = document.createElement("span");
    sp.textContent = "Event Info";
    a.append(sp, tbIcon("external", "sm"));
    links.append(a);
  }
  if (ev.venue_name && !ev.place_id) {
    const svBtn = document.createElement("button");
    svBtn.type = "button";
    svBtn.className = "inline-icon-link inline-link-btn";
    const sp = document.createElement("span");
    sp.textContent = "Save Venue to Places";
    svBtn.append(tbIcon("plus", "sm"), sp);
    svBtn.addEventListener("click", async () => {
      try {
        const res = await apiJson(`/api/events/${encodeURIComponent(ev.id)}/save-venue`, { method: "POST" });
        if (res.event) renderEventDetail(res.event);
        await refreshAllData();
      } catch (err) {
        showToast(err.message || "Could not save venue.", { tone: "danger" });
      }
    });
    links.append(svBtn);
  }

  document.querySelectorAll("#event-detail-status-row button").forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.eventDetailStatus === ev.status));
  });

  renderRatingPicker($("event-detail-rating-row"), ev.rating, async (nextRating) => {
    const patch = { rating: nextRating };
    if (nextRating && (ev.status === "want" || ev.status === "ticketed")) patch.status = "attended";
    const res = await apiJson(`/api/events/${encodeURIComponent(ev.id)}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    });
    renderEventDetail(res.event);
    await refreshAllData();
  });

  const notesDisplay = $("event-notes-display");
  const notesForm = $("event-notes-form");
  const notesInput = $("event-notes-input");
  const notesToggleLabel = $("event-notes-toggle-label");
  notesForm.hidden = true;
  notesInput.value = ev.notes || "";
  if (ev.notes) {
    notesDisplay.textContent = ev.notes;
    notesDisplay.hidden = false;
    notesToggleLabel.textContent = "Edit Notes";
  } else {
    notesDisplay.textContent = "";
    notesDisplay.hidden = true;
    notesToggleLabel.textContent = "Add Notes";
  }

  $("event-detail-edit-btn").onclick = () => {
    closeDialog($("event-detail-dialog"));
    openEditDialog({ editEvent: ev });
  };
  $("event-detail-delete-btn").onclick = async () => {
    const ok = await confirmDialog({
      title: "Delete event",
      message: `Remove "${ev.title}" from Radar?`,
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    await apiJson(`/api/events/${encodeURIComponent(ev.id)}`, { method: "DELETE" });
    closeDialog($("event-detail-dialog"));
    showToast(`Deleted "${ev.title}".`, { tone: "accent" });
    await refreshAllData();
  };
}

// ── Android PWA Web Share Target Handling (Text/URL + Image/PDF) ─────────────

function combineSharedText(title, text, url) {
  const parts = [];
  for (const raw of [title, text, url]) {
    const clean = String(raw || "").trim();
    if (!clean) continue;
    if (parts.some((existing) => existing === clean || existing.includes(clean))) continue;
    parts.push(clean);
  }
  return parts.join("\n");
}

function captureShareQueryParams() {
  try {
    const url = new URL(window.location.href);
    const shareId = (url.searchParams.get("share_id") || "").trim();
    const shareErr = (url.searchParams.get("share_error") || "").trim();
    const legacyCombined = combineSharedText(
      url.searchParams.get("share_title"),
      url.searchParams.get("share_text"),
      url.searchParams.get("share_url"),
    );
    if (shareId) state.incomingShareId = shareId;
    if (shareErr) state.incomingShareError = shareErr;
    if (legacyCombined) state.incomingLegacyShareText = legacyCombined;

    const toStrip = ["share_id", "share_error", "share_title", "share_text", "share_url"];
    let touched = false;
    for (const k of toStrip) {
      if (url.searchParams.has(k)) {
        url.searchParams.delete(k);
        touched = true;
      }
    }
    if (touched) {
      history.replaceState(null, "", `${url.pathname}${url.search}${url.hash}`);
    }
  } catch {
    // ignore URL parse issues
  }
}

async function readAndDeleteCachedShare(shareId = "") {
  if (typeof caches === "undefined") return null;
  try {
    const cache = await caches.open(SHARE_CACHE_NAME);
    const keys = await cache.keys();
    const metaReqs = keys.filter((req) => {
      try {
        const p = new URL(req.url).pathname;
        return p.startsWith("/_share-cache/") && p.endsWith("/meta");
      } catch {
        return false;
      }
    });
    if (!metaReqs.length) return null;

    let targetReq = null;
    if (shareId) {
      const wantPath = `/_share-cache/${shareId}/meta`;
      targetReq = metaReqs.find((r) => new URL(r.url).pathname === wantPath) || null;
    }
    if (!targetReq) {
      targetReq = metaReqs[metaReqs.length - 1];
    }

    const metaResp = await cache.match(targetReq);
    if (!metaResp) return null;
    const meta = await metaResp.json().catch(() => null);
    await cache.delete(targetReq).catch(() => undefined);
    if (!meta) return null;

    let file = null;
    if (meta.file?.key) {
      const fileResp = await cache.match(meta.file.key);
      if (fileResp) {
        const blob = await fileResp.blob();
        const mime = meta.file.type || blob.type || "image/png";
        const fname = meta.file.name || "shared_image.png";
        file = new File([blob], fname, { type: mime });
      }
      await cache.delete(meta.file.key).catch(() => undefined);
    }
    return { meta, file };
  } catch {
    return null;
  }
}

async function drainPendingShares() {
  if (_drainingShares || !state.user) return;
  _drainingShares = true;
  try {
    if (state.incomingShareError) {
      const code = state.incomingShareError;
      state.incomingShareError = "";
      const errMap = {
        too_large: "Shared file exceeded the 12 MB upload limit.",
        empty: "Shared item didn't include text, a link, or a supported image/PDF.",
        sw_not_ready: "Radar just updated — please share it again.",
        read_failed: "Could not read the shared item — please try sharing it again.",
      };
      showToast(errMap[code] || "Could not receive the shared item.", { tone: "warm" });
    }

    const shareId = state.incomingShareId;
    state.incomingShareId = "";
    const cached = await readAndDeleteCachedShare(shareId);
    if (cached) {
      const { meta, file } = cached;
      const prefillText = combineSharedText(meta.title, meta.text, meta.url);
      const statusNote = meta.skipped_too_large
        ? "Shared image exceeded 12 MB and was skipped — text was still loaded."
        : "";
      openAddDialog({
        source: "autofill",
        prefillText,
        prefillFile: file,
        kindHint: "auto",
        statusNote,
      });
      return;
    }

    if (state.incomingLegacyShareText) {
      const text = state.incomingLegacyShareText;
      state.incomingLegacyShareText = "";
      openAddDialog({
        source: "autofill",
        prefillText: text,
        kindHint: "auto",
      });
    }
  } finally {
    _drainingShares = false;
  }
}

// ── AI Scout Drawer & Verified Proposal Cards ────────────────────────────────

function renderAdvisorStarterPrompts() {
  const wrap = $("advisor-prompts");
  wrap.replaceChildren();
  const home = state.preferences?.home_area || state.preferences?.home_city || "Brooklyn";
  const prompts = [
    `I'm in ${home} right now — what on my list should I check out?`,
    "What's going on next month?",
    `What are some good Jamaican restaurants in ${home}?`,
  ];
  for (const p of prompts) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip";
    const sp = document.createElement("span");
    sp.textContent = p;
    btn.append(sp);
    btn.addEventListener("click", () => sendAdvisorMessage(p));
    wrap.append(btn);
  }
}

async function ensureAdvisorLoaded() {
  if (state.advisorThreadId && state.advisorThreads.length) return;
  if (_advisorThreadsInFlight) return _advisorThreadsInFlight;
  _advisorThreadsInFlight = (async () => {
    try {
      const res = await apiJson("/api/advisor/threads");
      state.advisorThreads = res.threads || [];
      if (!state.advisorThreads.length) {
        const created = await apiJson("/api/advisor/threads", {
          method: "POST",
          body: JSON.stringify({ title: "AI Scout" }),
        });
        state.advisorThreads = [created.thread];
      }
      state.advisorThreadId = state.advisorThreads[0].id;
      renderThreadSelect();
      await loadThreadMessages(state.advisorThreadId);
      renderAdvisorStarterPrompts();
    } finally {
      _advisorThreadsInFlight = null;
    }
  })();
  return _advisorThreadsInFlight;
}

function renderThreadSelect() {
  const bar = $("advisor-thread-bar");
  const sel = $("chat-thread-select");
  const delBtn = $("chat-delete-thread-btn");
  sel.replaceChildren();
  for (const t of state.advisorThreads) {
    const o = document.createElement("option");
    o.value = t.id;
    o.textContent = t.title || "AI Scout";
    sel.append(o);
  }
  sel.value = state.advisorThreadId;
  bar.hidden = state.advisorThreads.length <= 1;
  delBtn.hidden = state.advisorThreads.length <= 1;
}

async function loadThreadMessages(threadId) {
  const res = await apiJson(`/api/advisor/threads/${encodeURIComponent(threadId)}/messages`);
  state.advisorMessages = res.messages || [];
  renderAdvisorMessages();
}

function buildToolTraceDetails(steps) {
  if (!Array.isArray(steps) || !steps.length) return null;
  const det = document.createElement("details");
  det.className = "tb-tool-trace";
  const sum = document.createElement("summary");
  sum.textContent = `${steps.length} tool step${steps.length === 1 ? "" : "s"}`;
  det.append(sum);
  const body = document.createElement("div");
  body.className = "tb-tool-body";
  for (const s of steps) {
    const row = document.createElement("div");
    row.textContent = typeof s === "string" ? s : s.label || s.name || s.tool || "Step";
    body.append(row);
  }
  det.append(body);
  return det;
}

function renderProposalGroup(container, proposals, malformedBlocks = []) {
  const validProps = Array.isArray(proposals) ? proposals : [];
  const cardEntries = [];
  let batchBar = null;

  const updateBatchVisibility = () => {
    if (!batchBar) return;
    const rem = cardEntries.filter((e) => (e.prop.status || "pending") === "pending").length;
    batchBar.hidden = rem < 2;
  };

  const applyOneProposal = async (prop) => {
    const res = await apiJson("/api/advisor/apply-proposal", {
      method: "POST",
      body: JSON.stringify({
        proposal_id: prop.id || "",
        id: prop.id || "",
        title: prop.title || "",
        action: prop.action,
        summary: prop.summary || "",
        payload: prop.payload || {},
      }),
    });
    if (res.proposal) Object.assign(prop, res.proposal);
    else prop.status = "applied";
    updateBatchVisibility();
    if (res.action === "run_discover") {
      const pl = res.payload || {};
      setMode(pl.kind === "event" ? "event" : "place");
      $("discover-query-input").value = pl.query || "";
      const loc = pl.location || [pl.neighborhood, pl.area, pl.city].filter(Boolean).join(", ");
      if (loc) selectDiscoverLocation(loc);
      setActiveTab("discover");
      runDiscover();
    } else {
      await refreshAllData();
      showToast(res.summary || `Applied "${prop.title || prop.action}".`, { tone: "ok" });
    }
  };

  const dismissOneProposal = async (prop) => {
    if (prop.id) {
      await apiJson("/api/advisor/proposals/dismiss", {
        method: "POST",
        body: JSON.stringify({ proposal_id: prop.id }),
      }).catch(() => undefined);
    }
    prop.status = "dismissed";
    updateBatchVisibility();
  };

  const undoOneProposal = async (prop) => {
    if (!prop.id) throw new Error("Missing proposal id for undo.");
    const res = await apiJson(`/api/advisor/proposals/${encodeURIComponent(prop.id)}/undo`, {
      method: "POST",
      body: JSON.stringify({}),
    });
    if (res.proposal) Object.assign(prop, res.proposal);
    else prop.status = "undone";
    await refreshAllData();
    showToast(res.summary || `Undid "${prop.title || prop.action}".`, { tone: "accent" });
  };

  const pendingItems = validProps.filter((p) => (p.status || "pending") === "pending");
  if (pendingItems.length >= 2) {
    batchBar = renderProposalBatchBar(pendingItems.length, {
      onApplyAll: async () => {
        const toApply = cardEntries.filter((e) => (e.prop.status || "pending") === "pending");
        if (!toApply.length) return;
        const res = await apiJson("/api/advisor/proposals/batch-apply", {
          method: "POST",
          body: JSON.stringify({
            proposal_ids: toApply.map((e) => e.prop.id).filter(Boolean),
            proposals: toApply.map((e) => e.prop),
          }),
        });
        const byId = new Map((res.applied || []).map((p) => [p.id, p]));
        for (const entry of toApply) {
          const upd = byId.get(entry.prop.id);
          if (upd) {
            Object.assign(entry.prop, upd);
            entry.card.setProposalState("applied");
          }
        }
        updateBatchVisibility();
        await refreshAllData();
        showToast(`Applied ${byId.size} proposal(s).`, { tone: "ok" });
      },
      onDismissAll: async () => {
        const toDismiss = cardEntries.filter((e) => (e.prop.status || "pending") === "pending");
        const ids = toDismiss.map((e) => e.prop.id).filter(Boolean);
        if (ids.length) {
          await apiJson("/api/advisor/proposals/dismiss", {
            method: "POST",
            body: JSON.stringify({ proposal_ids: ids }),
          }).catch(() => undefined);
        }
        for (const entry of toDismiss) {
          entry.prop.status = "dismissed";
          entry.card.setProposalState("dismissed");
        }
        updateBatchVisibility();
      },
    });
    container.append(batchBar);
  }

  for (const prop of validProps) {
    const canUndo = prop.action !== "run_discover";
    let undoWindowMs = canUndo ? 10000 : 0;
    if (canUndo && (prop.status || "pending") === "applied") {
      const exp = prop.meta?.undo_expires_at ? Date.parse(prop.meta.undo_expires_at) : 0;
      undoWindowMs = exp ? Math.max(0, exp - Date.now()) : 0;
    }
    const card = renderProposalCard(prop, {
      onApply: () => applyOneProposal(prop),
      onDismiss: () => dismissOneProposal(prop),
      onUndo: canUndo ? () => undoOneProposal(prop) : null,
      undoWindowMs,
    });
    if (prop.verification) {
      const vRow = document.createElement("div");
      vRow.className = "proposal-verify-row";
      const vPill = document.createElement("span");
      if (prop.verification.business_status === "permanently_closed") {
        vPill.className = "badge pill-danger";
        vPill.textContent = "Permanently Closed";
      } else if (prop.verification.verified) {
        vPill.className = "badge pill-ok";
        vPill.textContent =
          prop.verification.source === "google_places" ? "Google Places Verified" : "OSM Verified";
      } else {
        vPill.className = "badge pill-warn";
        vPill.textContent = "Unverified";
      }
      vRow.append(vPill);
      if (prop.verification.google_maps_url) {
        const a = document.createElement("a");
        a.className = "inline-icon-link";
        a.href = prop.verification.google_maps_url;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        const sp = document.createElement("span");
        sp.textContent = "Google Maps";
        a.append(sp, tbIcon("external", "sm"));
        vRow.append(a);
      }
      card.append(vRow);
    }
    cardEntries.push({ prop, card });
    container.append(card);
  }

  for (const rawBad of malformedBlocks || []) {
    container.append(
      renderProposalCard({
        state: "malformed",
        title: "Malformed AI proposal (click to inspect)",
        malformedRaw: rawBad,
      }),
    );
  }
}

function getLastUserMessageText() {
  for (let i = state.advisorMessages.length - 1; i >= 0; i -= 1) {
    if (state.advisorMessages[i].role === "user") return state.advisorMessages[i].content || "";
  }
  return "";
}

function buildMessageBubble(msg, { allowRetry = false } = {}) {
  const el = document.createElement("div");
  el.className = `chat-msg ${msg.role === "assistant" ? "chat-msg-assistant" : "chat-msg-user"}`;

  if (msg.role === "assistant" && msg.tool_trace?.length) {
    const trace = buildToolTraceDetails(msg.tool_trace);
    if (trace) el.append(trace);
  }

  const body = document.createElement("div");
  body.className = msg.role === "assistant" ? "chat-md" : "chat-body";
  if (msg.role === "assistant") {
    renderMarkdown(body, msg.content || "");
  } else {
    body.textContent = msg.content || "";
  }
  el.append(body);

  if (msg.proposals?.length) {
    const stack = document.createElement("div");
    stack.className = "chat-proposals-stack";
    renderProposalGroup(stack, msg.proposals, []);
    el.append(stack);
  }

  if (msg.role === "assistant") {
    const retryPrompt = allowRetry ? getLastUserMessageText() : "";
    el.append(
      renderTurnFooter({
        text: msg.content || "",
        model: msg.model || "",
        onRetry: retryPrompt ? () => sendAdvisorMessage(retryPrompt) : null,
      }),
    );
  }
  return el;
}

function renderAdvisorMessages() {
  const box = $("advisor-messages");
  box.replaceChildren();
  if (!state.advisorMessages.length) {
    const empty = document.createElement("p");
    empty.className = "muted tiny";
    empty.textContent = "Ask AI Scout what's near a neighborhood, what's coming up next month, or for taste-matched recommendations.";
    box.append(empty);
    return;
  }
  const lastIdx = state.advisorMessages.reduce((acc, m, idx) => (m.role === "assistant" ? idx : acc), -1);
  state.advisorMessages.forEach((msg, idx) => {
    box.append(buildMessageBubble(msg, { allowRetry: idx === lastIdx }));
  });
  _chatAutoScroll?.reset();
}

async function sendAdvisorMessage(rawText) {
  const text = String(rawText || "").trim();
  if (!text || state.advisorStreaming) return;
  await ensureAdvisorLoaded();
  if (!state.advisorThreadId) return;

  $("advisor-input").value = "";
  state.advisorStreaming = true;
  $("advisor-send-btn").disabled = true;
  $("advisor-cancel-btn").hidden = false;

  const box = $("advisor-messages");
  if (!state.advisorMessages.length) box.replaceChildren();
  state.advisorMessages.push({ role: "user", content: text });
  box.append(buildMessageBubble({ role: "user", content: text }));

  const liveBubble = document.createElement("div");
  liveBubble.className = "chat-msg chat-msg-assistant";
  const activityEl = document.createElement("div");
  const traceSlot = document.createElement("div");
  const liveBody = document.createElement("div");
  liveBody.className = "chat-md";
  const proposalSlot = document.createElement("div");
  proposalSlot.className = "chat-proposals-stack";
  const footerSlot = document.createElement("div");
  liveBubble.append(activityEl, traceSlot, liveBody, proposalSlot, footerSlot);
  box.append(liveBubble);
  _chatAutoScroll?.maybeScroll();

  renderLiveActivity(activityEl, "Scouting your radar...");

  let rawAccum = "";
  let donePayload = null;

  try {
    const res = await fetch("/api/advisor/stream", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: text,
        thread_id: state.advisorThreadId,
        active_tab: `${state.tab}:${state.mode}`,
        today: localTodayIso(),
      }),
    });
    if (!res.ok || !res.body) {
      throw new Error(`AI Scout failed (${res.status})`);
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";

      for (const line of lines) {
        if (!line.startsWith("data:")) continue;
        const jsonStr = line.slice(5).trim();
        if (!jsonStr) continue;
        let ev;
        try {
          ev = JSON.parse(jsonStr);
        } catch {
          continue;
        }
        if (ev.type === "status") {
          renderLiveActivity(activityEl, ev.message || "Working...");
        } else if (ev.type === "text_delta" || ev.type === "text" || ev.type === "delta") {
          rawAccum += ev.text || "";
          const { visibleText, pendingTitle } = sanitizeStreamingProposals(rawAccum, PROPOSAL_FENCE);
          renderMarkdown(liveBody, visibleText);
          syncPendingProposalPlaceholder(proposalSlot, pendingTitle);
          _chatAutoScroll?.maybeScroll();
        } else if (ev.type === "done") {
          donePayload = ev;
        } else if (ev.type === "error") {
          throw new Error(ev.error || ev.message || "AI Scout error.");
        }
      }
    }

    activityEl.replaceChildren();
    if (donePayload) {
      const saved = donePayload.message || {
        role: "assistant",
        content: donePayload.clean_text || "",
        proposals: donePayload.proposals || [],
        tool_trace: donePayload.steps || [],
        model: donePayload.model || "",
      };
      state.advisorMessages.push(saved);
      if (donePayload.thread) {
        const existing = state.advisorThreads.find((t) => t.id === donePayload.thread.id);
        if (existing) existing.title = donePayload.thread.title;
        renderThreadSelect();
      }
      renderMarkdown(liveBody, saved.content || "");
      proposalSlot.replaceChildren();
      if (saved.proposals?.length) {
        renderProposalGroup(proposalSlot, saved.proposals, donePayload.malformed_proposals || []);
      }
      if (saved.tool_trace?.length) {
        const trace = buildToolTraceDetails(saved.tool_trace);
        if (trace) traceSlot.replaceChildren(trace);
      }
      footerSlot.replaceChildren(
        renderTurnFooter({
          text: saved.content || "",
          model: saved.model || "",
          onRetry: () => sendAdvisorMessage(text),
        }),
      );
    }
  } catch (err) {
    activityEl.replaceChildren();
    liveBody.textContent = err.message || "Could not reach AI Scout.";
    showToast(err.message || "AI Scout stream failed.", { tone: "danger" });
  } finally {
    state.advisorStreaming = false;
    $("advisor-send-btn").disabled = false;
    $("advisor-cancel-btn").hidden = true;
    _chatAutoScroll?.maybeScroll();
  }
}

// ── Event Listeners & Initialization ─────────────────────────────────────────

function wireEvents() {
  // Dev login
  $("dev-login-btn").addEventListener("click", async () => {
    try {
      const data = await apiJson("/api/auth/dev", { method: "POST", body: JSON.stringify({}) });
      await onSignedIn(data);
    } catch (err) {
      $("auth-error").textContent = err.message || "Dev sign-in failed.";
      $("auth-error").hidden = false;
    }
  });

  // Suite menu events
  const suiteMenu = $("suite-menu");
  suiteMenu.addEventListener("tb-logout", () => signOut());
  suiteMenu.addEventListener("tb-shortcuts", () => _shortcutsCtrl?.open());

  // Topbar Places / Events mode switch
  document.querySelectorAll("#mode-switch .mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => setMode(btn.dataset.mode));
  });

  // Single + Add button
  $("topbar-add-btn").addEventListener("click", () => {
    openAddDialog({ source: "autofill", kindHint: "auto" });
  });

  // Tab navigation (desktop + mobile)
  document.querySelectorAll(".desktop-tabs .tab-btn, .mobile-nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => setActiveTab(btn.dataset.tab));
  });

  // Now tab buttons
  $("now-locate-btn").addEventListener("click", () => {
    requestNowNearbyPlaces({ triggerBtn: $("now-locate-btn") });
  });
  $("now-enable-loc-btn").addEventListener("click", () => {
    requestNowNearbyPlaces({ triggerBtn: $("now-enable-loc-btn") });
  });
  $("now-see-all-places-btn").addEventListener("click", () => {
    setMode("place", { clearDiscover: false });
    setActiveTab("saved");
  });
  $("now-see-all-events-btn").addEventListener("click", () => {
    setMode("event", { clearDiscover: false });
    setActiveTab("saved");
  });

  // Pasting an image/PDF anywhere on the page opens the Add dialog with it attached
  document.addEventListener("paste", (e) => {
    if ($("app-shell").hidden || document.querySelector("dialog[open]")) return;
    const tag = e.target?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || e.target?.isContentEditable) return;
    const items = e.clipboardData?.items;
    if (!items) return;
    for (const item of items) {
      if (item.kind === "file") {
        const file = item.getAsFile();
        if (file && isAcceptedAttachment(file)) {
          e.preventDefault();
          openAddDialog({ source: "autofill", prefillFile: file, kindHint: "auto" });
          return;
        }
      }
    }
  });

  // Saved Places filters & view toggle
  document.querySelectorAll("#places-status-toggle button").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.placeFilters.status = btn.dataset.placeStatus;
      document.querySelectorAll("#places-status-toggle button").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
      renderFacetSelects();
      loadPlaces();
    });
  });

  $("places-filters-toggle-btn").addEventListener("click", () => {
    const drawer = $("places-filters-drawer");
    const open = drawer.hidden;
    swapPanel(drawer.parentElement, () => {
      drawer.hidden = !open;
    }, { revealSelector: "#places-filters-drawer" });
    $("places-filters-toggle-btn").setAttribute("aria-expanded", String(open));
  });

  document.querySelectorAll("#places-view-toggle button").forEach((btn) => {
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

  let placeSearchTimer = null;
  $("places-search-input").addEventListener("input", (e) => {
    state.placeFilters.q = e.target.value;
    clearTimeout(placeSearchTimer);
    placeSearchTimer = window.setTimeout(() => {
      renderFacetSelects();
      loadPlaces();
    }, 180);
  });
  $("places-city-select").addEventListener("change", (e) => {
    state.placeFilters.city = e.target.value;
    state.placeFilters.area = "";
    state.placeFilters.neighborhood = "";
    renderFacetSelects();
    loadPlaces();
  });
  $("places-area-select").addEventListener("change", (e) => {
    state.placeFilters.area = e.target.value;
    state.placeFilters.neighborhood = "";
    renderFacetSelects();
    loadPlaces();
  });
  $("places-neighborhood-select").addEventListener("change", (e) => {
    state.placeFilters.neighborhood = e.target.value;
    renderFacetSelects();
    loadPlaces();
  });
  $("places-category-select").addEventListener("change", (e) => {
    state.placeFilters.category = e.target.value;
    renderFacetSelects();
    loadPlaces();
  });
  $("places-clear-filters-btn").addEventListener("click", () => {
    state.placeFilters = {
      status: state.placeFilters.status,
      city: "",
      area: "",
      neighborhood: "",
      category: "",
      rating: "",
      tag: "",
      q: "",
    };
    $("places-search-input").value = "";
    renderFacetSelects();
    loadPlaces();
  });

  // Saved Events filters
  $("events-filters-toggle-btn").addEventListener("click", () => {
    const drawer = $("events-filters-drawer");
    const open = drawer.hidden;
    swapPanel(drawer.parentElement, () => {
      drawer.hidden = !open;
    }, { revealSelector: "#events-filters-drawer" });
    $("events-filters-toggle-btn").setAttribute("aria-expanded", String(open));
  });
  document.querySelectorAll("#events-window-chips button").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.eventFilters.window = btn.dataset.eventWindow;
      state.eventFilters.month = "";
      $("events-month-input").value = "";
      document.querySelectorAll("#events-window-chips button").forEach((b) => {
        b.setAttribute("aria-pressed", String(b === btn));
      });
      renderFacetSelects();
      loadEvents();
    });
  });

  let evSearchTimer = null;
  $("events-search-input").addEventListener("input", (e) => {
    state.eventFilters.q = e.target.value;
    clearTimeout(evSearchTimer);
    evSearchTimer = window.setTimeout(() => {
      renderFacetSelects();
      loadEvents();
    }, 180);
  });
  $("events-month-input").addEventListener("change", (e) => {
    state.eventFilters.month = e.target.value;
    renderFacetSelects();
    loadEvents();
  });
  $("events-city-select").addEventListener("change", (e) => {
    state.eventFilters.city = e.target.value;
    state.eventFilters.area = "";
    renderFacetSelects();
    loadEvents();
  });
  $("events-area-select").addEventListener("change", (e) => {
    state.eventFilters.area = e.target.value;
    renderFacetSelects();
    loadEvents();
  });
  $("events-category-select").addEventListener("change", (e) => {
    state.eventFilters.category = e.target.value;
    renderFacetSelects();
    loadEvents();
  });
  $("events-status-select").addEventListener("change", (e) => {
    state.eventFilters.status = e.target.value;
    renderFacetSelects();
    loadEvents();
  });
  $("events-clear-filters-btn").addEventListener("click", () => {
    state.eventFilters = {
      window: "active",
      month: "",
      city: "",
      area: "",
      category: "",
      status: "all",
      q: "",
    };
    $("events-search-input").value = "";
    $("events-month-input").value = "";
    $("events-status-select").value = "all";
    document.querySelectorAll("#events-window-chips button").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.eventWindow === "active"));
    });
    renderFacetSelects();
    loadEvents();
  });

  // Discover controls & Choose Location modal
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

  // Add dialog (Autofill + Mobile My Location)
  initAddDialog();

  // Edit dialog submit
  $("edit-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const editId = $("edit-id").value.trim();
    if (!editId) return;
    const kind = $("edit-entity-type").value === "event" ? "event" : "place";
    const name = $("edit-name-input").value.trim();
    if (!name) {
      $("edit-name-input").focus();
      return;
    }

    const saveBtn = $("edit-save-btn");
    setBtnLoading(saveBtn, true);

    const rawLat = $("edit-lat").value.trim();
    const rawLng = $("edit-lng").value.trim();
    const lat = rawLat !== "" ? Number(rawLat) : null;
    const lng = rawLng !== "" ? Number(rawLng) : null;

    try {
      if (kind === "place") {
        await apiJson(`/api/places/${encodeURIComponent(editId)}`, {
          method: "PATCH",
          body: JSON.stringify({
            name,
            category: $("edit-category-select").value,
            status: $("edit-status-select").value,
            city: $("edit-city-input").value.trim(),
            area: $("edit-area-input").value.trim(),
            neighborhood: $("edit-neighborhood-input").value.trim(),
            address: $("edit-address-input").value.trim(),
            lat: Number.isFinite(lat) ? lat : null,
            lng: Number.isFinite(lng) ? lng : null,
            google_place_id: $("edit-google-place-id").value.trim(),
            google_maps_url: $("edit-maps-url-input").value.trim(),
            website_url: $("edit-website-input").value.trim(),
            price_level: $("edit-price-select").value,
            business_status: $("edit-business-status").value || "unknown",
            rating: $("edit-rating").value,
            tags: $("edit-tags-input").value.trim(),
            recommended_by: $("edit-rec-by-input").value.trim(),
            description: $("edit-description-input").value.trim(),
            notes: $("edit-notes-input").value.trim(),
          }),
        });
      } else {
        await apiJson(`/api/events/${encodeURIComponent(editId)}`, {
          method: "PATCH",
          body: JSON.stringify({
            title: name,
            category: $("edit-category-select").value,
            status: $("edit-status-select").value,
            venue_name: $("edit-venue-input").value.trim(),
            place_id: $("edit-place-link-select").value,
            city: $("edit-city-input").value.trim(),
            area: $("edit-area-input").value.trim(),
            neighborhood: $("edit-neighborhood-input").value.trim(),
            address: $("edit-address-input").value.trim(),
            lat: Number.isFinite(lat) ? lat : null,
            lng: Number.isFinite(lng) ? lng : null,
            start_date: $("edit-start-date").value,
            end_date: $("edit-end-date").value,
            start_time: $("edit-start-time").value,
            end_time: $("edit-end-time").value,
            recurrence_note: $("edit-recurrence-input").value.trim(),
            ticket_deadline: $("edit-ticket-deadline").value,
            cost_note: $("edit-cost-input").value.trim(),
            ticket_url: $("edit-ticket-url").value.trim(),
            info_url: $("edit-info-url").value.trim(),
            rating: $("edit-rating").value,
            tags: $("edit-tags-input").value.trim(),
            recommended_by: $("edit-rec-by-input").value.trim(),
            description: $("edit-description-input").value.trim(),
            notes: $("edit-notes-input").value.trim(),
          }),
        });
      }
      closeDialog($("edit-dialog"));
      showToast(`Updated "${name}".`, { tone: "ok" });
      await refreshAllData();
    } catch (err) {
      showToast(err.message || "Could not update item.", { tone: "danger" });
    } finally {
      setBtnLoading(saveBtn, false);
    }
  });

  // Place Detail controls
  document.querySelectorAll("#place-detail-status-row button").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!state.activeDetailPlaceId) return;
      const nextStatus = btn.dataset.detailStatus;
      await apiJson(`/api/places/${encodeURIComponent(state.activeDetailPlaceId)}`, {
        method: "PATCH",
        body: JSON.stringify({ status: nextStatus }),
      });
      const detail = await apiJson(`/api/places/${encodeURIComponent(state.activeDetailPlaceId)}`);
      renderPlaceDetail(detail.place, detail.events || []);
      await refreshAllData();
    });
  });

  $("place-detail-verify-btn").addEventListener("click", async () => {
    if (!state.activeDetailPlaceId) return;
    const btn = $("place-detail-verify-btn");
    setBtnLoading(btn, true);
    try {
      const res = await apiJson(`/api/places/${encodeURIComponent(state.activeDetailPlaceId)}/verify`, {
        method: "POST",
      });
      const detail = await apiJson(`/api/places/${encodeURIComponent(state.activeDetailPlaceId)}`);
      renderPlaceDetail(detail.place, detail.events || []);
      showToast(
        res.warning || (res.verified ? "Refreshed place details." : "Could not verify location."),
        { tone: res.warning ? "warm" : res.verified ? "ok" : "accent" },
      );
      await refreshAllData();
    } catch (err) {
      showToast(err.message || "Refresh failed.", { tone: "danger" });
    } finally {
      setBtnLoading(btn, false);
    }
  });

  $("place-notes-toggle-btn").addEventListener("click", () => {
    const form = $("place-notes-form");
    const open = form.hidden;
    form.hidden = !open;
    if (open) focusIfFinePointer($("place-notes-input"));
  });
  $("place-notes-cancel-btn").addEventListener("click", () => {
    $("place-notes-form").hidden = true;
  });
  $("place-notes-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.activeDetailPlaceId) return;
    await apiJson(`/api/places/${encodeURIComponent(state.activeDetailPlaceId)}`, {
      method: "PATCH",
      body: JSON.stringify({ notes: $("place-notes-input").value.trim() }),
    });
    const detail = await apiJson(`/api/places/${encodeURIComponent(state.activeDetailPlaceId)}`);
    renderPlaceDetail(detail.place, detail.events || []);
    await refreshAllData();
  });

  // Event Detail controls
  document.querySelectorAll("#event-detail-status-row button").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!state.activeDetailEventId) return;
      const nextStatus = btn.dataset.eventDetailStatus;
      const res = await apiJson(`/api/events/${encodeURIComponent(state.activeDetailEventId)}`, {
        method: "PATCH",
        body: JSON.stringify({ status: nextStatus }),
      });
      renderEventDetail(res.event);
      await refreshAllData();
    });
  });

  $("event-notes-toggle-btn").addEventListener("click", () => {
    const form = $("event-notes-form");
    const open = form.hidden;
    form.hidden = !open;
    if (open) focusIfFinePointer($("event-notes-input"));
  });
  $("event-notes-cancel-btn").addEventListener("click", () => {
    $("event-notes-form").hidden = true;
  });
  $("event-notes-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.activeDetailEventId) return;
    const res = await apiJson(`/api/events/${encodeURIComponent(state.activeDetailEventId)}`, {
      method: "PATCH",
      body: JSON.stringify({ notes: $("event-notes-input").value.trim() }),
    });
    renderEventDetail(res.event);
    await refreshAllData();
  });

  $("visit-toggle-btn").addEventListener("click", () => {
    const form = $("place-visit-form");
    const open = form.hidden;
    form.hidden = !open;
    if (open) {
      $("visit-date-input").value = localTodayIso();
      $("visit-notes-input").value = "";
      focusIfFinePointer($("visit-date-input"));
    }
  });
  $("visit-cancel-btn").addEventListener("click", () => {
    $("place-visit-form").hidden = true;
  });

  $("place-visit-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.activeDetailPlaceId) return;
    await apiJson(`/api/places/${encodeURIComponent(state.activeDetailPlaceId)}/visits`, {
      method: "POST",
      body: JSON.stringify({
        visited_on: $("visit-date-input").value || localTodayIso(),
        notes: $("visit-notes-input").value.trim(),
      }),
    });
    const detail = await apiJson(`/api/places/${encodeURIComponent(state.activeDetailPlaceId)}`);
    renderPlaceDetail(detail.place, detail.events || []);
    await refreshAllData();
  });

  // Event Detail controls
  document.querySelectorAll("#event-detail-status-row button").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!state.activeDetailEventId) return;
      const nextStatus = btn.dataset.eventDetailStatus;
      const res = await apiJson(`/api/events/${encodeURIComponent(state.activeDetailEventId)}`, {
        method: "PATCH",
        body: JSON.stringify({ status: nextStatus }),
      });
      renderEventDetail(res.event);
      await refreshAllData();
    });
  });

  $("event-notes-toggle-btn").addEventListener("click", () => {
    const form = $("event-notes-form");
    const open = form.hidden;
    form.hidden = !open;
    if (open) focusIfFinePointer($("event-notes-input"));
  });
  $("event-notes-cancel-btn").addEventListener("click", () => {
    $("event-notes-form").hidden = true;
  });
  $("event-notes-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.activeDetailEventId) return;
    const res = await apiJson(`/api/events/${encodeURIComponent(state.activeDetailEventId)}`, {
      method: "PATCH",
      body: JSON.stringify({ notes: $("event-notes-input").value.trim() }),
    });
    renderEventDetail(res.event);
    await refreshAllData();
  });

  // AI Scout advisor controls
  $("chat-reset-btn").addEventListener("click", async () => {
    const res = await apiJson("/api/advisor/threads", {
      method: "POST",
      body: JSON.stringify({ title: "AI Scout" }),
    });
    state.advisorThreads.unshift(res.thread);
    state.advisorThreadId = res.thread.id;
    state.advisorMessages = [];
    renderThreadSelect();
    renderAdvisorMessages();
    focusIfFinePointer($("advisor-input"));
  });
  $("chat-thread-select").addEventListener("change", async (e) => {
    state.advisorThreadId = e.target.value;
    await loadThreadMessages(state.advisorThreadId);
  });
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (state.advisorThreads.length <= 1) return;
    await apiJson(`/api/advisor/threads/${encodeURIComponent(state.advisorThreadId)}`, { method: "DELETE" });
    state.advisorThreads = state.advisorThreads.filter((t) => t.id !== state.advisorThreadId);
    state.advisorThreadId = state.advisorThreads[0].id;
    renderThreadSelect();
    await loadThreadMessages(state.advisorThreadId);
  });
  $("advisor-cancel-btn").addEventListener("click", async () => {
    await apiJson("/api/advisor/cancel", {
      method: "POST",
      body: JSON.stringify({ thread_id: state.advisorThreadId }),
    }).catch(() => undefined);
  });
  $("advisor-form").addEventListener("submit", (e) => {
    e.preventDefault();
    sendAdvisorMessage($("advisor-input").value);
  });

  // Re-drain pending Android shares if PWA returns to foreground
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && state.user) {
      drainPendingShares();
    }
  });

  // Keyboard shortcuts
  document.addEventListener("keydown", (e) => {
    const tag = e.target?.tagName;
    const editable = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || e.target?.isContentEditable;
    if (editable || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === "n" && !$("app-shell").hidden) {
      e.preventDefault();
      openAddDialog({ source: "autofill", kindHint: "auto" });
    }
  });
}

async function init() {
  void disableAutofill;
  captureShareQueryParams();

  initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    cssVar: "--advisor-width",
    storageKey: LS.advisorWidth,
    onResize: () => {
      if (_activeLeafletMap) _activeLeafletMap.invalidateSize();
    },
  });

  _advisorDrawer = initAdvisorDrawer({
    layout: $("workspace-layout"),
    pane: $("advisor-pane"),
    scrim: $("advisor-scrim"),
    toggleBtn: $("toggle-advisor-btn"),
    closeBtn: $("chat-close-btn"),
    appShell: $("app-shell"),
    storageKeyOpen: LS.advisorOpen,
    onOpen: () => {
      ensureAdvisorLoaded();
      requestAnimationFrame(() => _activeLeafletMap?.invalidateSize());
    },
    onClose: () => {
      requestAnimationFrame(() => _activeLeafletMap?.invalidateSize());
    },
  });

  _chatAutoScroll = initChatAutoScroll($("advisor-messages"));
  initChatComposer({
    form: $("advisor-form"),
    textarea: $("advisor-input"),
  });

  _shortcutsCtrl = initShortcutsDialog([
    { keys: ["A"], label: "Toggle AI Scout drawer" },
    { keys: ["Ctrl/Cmd", "."], label: "Toggle AI Scout drawer" },
    { keys: ["N"], label: "Add Place or Event" },
    { keys: ["?"], label: "Show keyboard shortcuts" },
  ]);

  wireEvents();
  applyModeUi({ clearDiscover: false });

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => undefined);
  }

  try {
    state.publicConfig = await fetch("/api/public-config", { credentials: "same-origin" }).then((r) => r.json());
  } catch {
    state.publicConfig = {};
  }

  try {
    const boot = await fetchBootstrap();
    if (boot?.authenticated) {
      await onSignedIn(boot);
    } else {
      showAuthGate();
    }
  } catch {
    showAuthGate();
  }
}

init();
