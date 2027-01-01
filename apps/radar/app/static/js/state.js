/* Radar — Shared Constants, LocalStorage Helpers, Mutable State & Acyclic Hook Registry */

export const LS = {
  mode: "radar.mode",
  discoverLocation: "radar.discoverLocation",
  recentAreas: "radar.recentAreas",
  advisorWidth: "radar.advisorWidthPx",
  advisorOpen: "radar.advisorOpen",
};

export const ANYWHERE_SENTINEL = "__anywhere__";

export const SHARE_CACHE_NAME = "radar-pending-shares-v1";
export const PROPOSAL_FENCE = "radar-proposal";

export const ACCEPTED_ATTACHMENT_MIME_PREFIXES = ["image/", "application/pdf"];
export const ACCEPTED_ATTACHMENT_EXT_RE = /\.(png|jpe?g|webp|gif|heic|heif|pdf)$/i;

export const PLACE_CATEGORIES = [
  "Restaurant",
  "Cafe & Bakery",
  "Bar & Nightlife",
  "Museum & Art",
  "Park & Outdoors",
  "Shop & Market",
  "Venue & Theater",
  "Other",
];

export const EVENT_CATEGORIES = [
  "Concert & Music",
  "Exhibit & Art",
  "Film & Theater",
  "Food & Pop-up",
  "Talk & Class",
  "Festival & Market",
  "Sports & Outdoors",
  "Other",
];

export const RATING_TIERS = [
  { value: "Great", label: "Great", emoji: "😁", tier: "great" },
  { value: "Good", label: "Good", emoji: "🙂", tier: "good" },
  { value: "Meh", label: "Meh", emoji: "😐", tier: "meh" },
  { value: "Bad", label: "Bad", emoji: "😬", tier: "bad" },
];

export const ARCHIVE_EVENT_STATUSES = new Set(["attended", "missed", "passed"]);

export function readSavedMode() {
  try {
    return localStorage.getItem(LS.mode) === "event" ? "event" : "place";
  } catch {
    return "place";
  }
}

export function saveMode(mode) {
  try {
    localStorage.setItem(LS.mode, mode === "event" ? "event" : "place");
  } catch {
    // ignore storage failures
  }
}

export function readRecentAreas() {
  try {
    const raw = localStorage.getItem(LS.recentAreas);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.filter((v) => typeof v === "string" && v.trim()) : [];
  } catch {
    return [];
  }
}

export function writeRecentAreas(list) {
  try {
    localStorage.setItem(LS.recentAreas, JSON.stringify((list || []).slice(0, 12)));
  } catch {
    // ignore storage failures
  }
}

export function readLastLocationRaw() {
  try {
    return localStorage.getItem(LS.discoverLocation);
  } catch {
    return null;
  }
}

export function writeLastLocation(val) {
  try {
    localStorage.setItem(LS.discoverLocation, val ? String(val).trim() : ANYWHERE_SENTINEL);
  } catch {
    // ignore storage failures
  }
}

export const state = {
  user: null,
  suite: null,
  suitePrefs: null,
  publicConfig: null,
  capabilities: { google_places_configured: false, gemini_configured: false },
  preferences: { home_city: "", home_area: "", favorite_areas: [], taste_notes: "", default_radius_miles: 5 },
  facets: null,
  mode: readSavedMode(), // "place" | "event"
  tab: "now", // "now" | "saved" | "discover"
  nearMe: { lat: null, lng: null, radiusMiles: 5, autoChecked: false },
  nowData: null,
  tasteSummary: null,
  places: [],
  allPlaces: null,
  gazetteerPlaces: null,
  placesView: "list",
  mapUi: {
    showEvents: true,
    showGps: true,
    selectedKey: "",
    boundsFiltered: false,
  },
  gazetteer: {
    selectedKeys: [],
    sheetOpen: false,
    includeFavorites: true,
    includeEvents: true,
  },
  placeFilters: {
    status: "want",
    city: "",
    area: "",
    neighborhood: "",
    category: "",
    rating: "",
    tag: "",
    recommended_by: "",
    q: "",
  },
  events: [],
  activeEvents: [],
  eventFilters: {
    window: "active",
    month: "",
    city: "",
    area: "",
    neighborhood: "",
    category: "",
    status: "all",
    rating: "",
    tag: "",
    recommended_by: "",
    q: "",
  },
  sourceIndexFilter: "all",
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
};

/**
 * Acyclic cross-module hook registry populated once at boot in ``app.js``.
 */
/** @type {Record<string, (...args: any[]) => any>} */
export const appHooks = {
  showAuthGate: () => {},
  applyModeUi: () => {},
  setMode: () => {},
  setActiveTab: () => {},
  updateSavedCountBadge: () => {},
  updateWrapupBadges: () => {},
  refreshAllData: async () => {},
  loadNowData: async () => {},
  loadPlaces: async () => {},
  ensureAllPlacesLoaded: async () => [],
  loadGazetteerPlaces: async () => {},
  loadEvents: async () => {},
  renderNowTab: () => {},
  renderPlacesList: () => {},
  renderPlacesMap: () => {},
  renderNeighborhoodsView: () => {},
  renderSourceHitRateIndex: () => {},
  filterByRecommendedSource: () => {},
  setPlacesView: () => {},
  requestNowNearbyPlaces: () => {},
  destroyLeafletMap: () => {},
  invalidateLeafletMap: () => {},
  renderEventsTimeline: () => {},
  renderFacetSelects: () => {},
  initDiscoverLocation: () => {},
  renderDiscoverAreaChips: () => {},
  renderDiscoverHome: () => {},
  renderDiscoverResult: () => {},
  selectDiscoverLocation: () => {},
  runDiscover: async () => {},
  openAddDialog: () => {},
  openEditDialog: () => {},
  openPlaceDetailDialog: async () => {},
  openEventDetailDialog: async () => {},
  tryAutoLocateNearbyPlaces: async () => {},
  isAdvisorOpen: () => false,
  ensureAdvisorLoaded: async () => {},
  drainPendingShares: async () => {},
};
