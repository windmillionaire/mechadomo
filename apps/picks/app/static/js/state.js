/* Picks — Shared Frontend State, Constants & Cross-Module Hook Registry */

export const LS = {
  advisorWidth: "picks.advisorWidthPx",
  advisorOpen: "picks.advisorOpen",
  medium: "picks.medium",
};

export const PROPOSAL_FENCE = "picks-proposal";

export const RATING_TIERS = [
  { value: "Great", emoji: "😁", tier: "great" },
  { value: "Good", emoji: "🙂", tier: "good" },
  { value: "Meh", emoji: "😐", tier: "meh" },
  { value: "Bad", emoji: "😬", tier: "bad" },
];

export const STACK_CAPS = {
  book: 3,
  movie: 5,
};

export const SHORT_LIMITS = {
  book: 250,
  movie: 110,
};

export const ACCEPTED_ATTACHMENT_EXT_RE = /\.(png|jpe?g|webp|gif|heic|heif|pdf)$/i;
export const ACCEPTED_ATTACHMENT_MIME_PREFIXES = ["image/", "application/pdf"];

export const state = {
  user: null,
  suite: null,
  suitePrefs: null,
  publicConfig: null,
  capabilities: { tmdb_configured: false, gemini_configured: false },
  sync: null,
  medium: localStorage.getItem(LS.medium) === "movie" ? "movie" : "book",
  tab: "explore",
  taste: null,
  trails: [],
  activeTrail: null,
  activeStepId: "",
  deepLookCache: new Map(),
  openProgramNotes: new Set(),
  refiners: {
    length: "",
    era: "",
    familiarity: "",
    mood: "",
    include_shelf: false,
  },
  shelfStatus: "want",
  shelfRating: "",
  shelfGenre: "",
  shelfSearch: "",
  shelfSort: "recent",
  shelfItems: [],
  shelfGenres: null,
  stackItems: [],
  stackCap: 3,
  unpinnedWantPool: [],
  drawLength: "any",
  drawGenre: "All",
  drawItemIds: [],
  finishingItemId: "",
  finishingRating: "",
  finishingNote: "",
  advisorThreads: [],
  advisorThreadId: "",
  advisorMessages: [],
  advisorStreaming: false,
};

export function saveMedium(medium) {
  localStorage.setItem(LS.medium, medium);
}

/**
 * Late-bound cross-module callbacks wired once in app.js so feature modules stay strictly acyclic.
 */
export const appHooks = {};
