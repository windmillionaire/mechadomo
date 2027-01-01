export const PROPOSAL_FENCE = "language-proposal";

export const INTELLIGIBILITY_META = {
  clear_natural: { label: "Clear & Natural", cls: "pill-ok" },
  understood_with_accent: { label: "Understood (Accent)", cls: "pill-accent" },
  needs_effort: { label: "Needs Effort", cls: "pill-warn" },
  likely_misheard: { label: "Likely Misheard", cls: "pill-danger" },
};

export const state = {
  config: { google_oauth_client_id: "", dev_bypass_enabled: false },
  user: null,
  suitePrefs: null,
  profile: null,
  profiles: [],
  presets: [],
  suite: null,
  capabilities: {},
  activeTab: "review",
  viewedProfileId: "",
  deckView: "study",
  // Review state
  reviewDeckFilter: "",
  reviewQueue: null,
  reviewIndex: 0,
  cardRevealed: false,
  listenTranscriptPeeked: false,
  cardShownAt: Date.now(),
  cardSpeakResult: null,
  cardEvalSeq: 0,
  lastReviewUndo: null,
  lastReviewUndoToast: null,
  // Watch state
  videos: [],
  suggestedQueries: [],
  videoStatusFilter: "all",
  activeVideo: null,
  ytApiPromise: null,
  ytPlayer: null,
  loopTimer: null,
  loopSessionId: 0,
  loopPhrase: null,
  loopPlaybackRate: 1,
  loopGapMode: "off",
  loopGapEndsAt: 0,
  loopGapTotalMs: 0,
  loopSeekHoldUntil: 0,
  activeLoopPhraseId: "",
  pendingAutoLoop: null,
  shadowEvalSeq: 0,
  theaterMobileTab: "phrases",
  // Speak state
  drills: [],
  attempts: [],
  troubleSpots: [],
  activeDrill: null,
  freeSpeakMode: false,
  speakSoundFilter: "",
  speakEvalSeq: 0,
  // Decks & Print state
  allCards: [],
  allCardsProfileId: "",
  allCardDecks: [],
  cardsLeitnerFilter: "",
  cardsSort: { key: "", direction: "ascending" },
  printFormat: "fold",
  printTestFolded: false,
  printIncludeNotes: true,
  printIncludeTicks: true,
  printCheckedTicks: new Set(),
  // Tutor state
  threads: [],
  activeThreadId: "",
  messages: [],
  tutorStreaming: false,
  tutorThreadsInFlight: null,
  // Audio playback & recording
  activeAudio: null,
  activeAudioCleanup: null,
  recorder: null,
  recorderKey: "",
  recorderCancel: null,
};

export function getDeckProfile() {
  if (state.viewedProfileId) {
    const found = state.profiles.find((p) => p.id === state.viewedProfileId);
    if (found) return found;
  }
  return state.profile || state.profiles[0] || null;
}

export const refs = {
  gsiCtrl: null,
  advisorDrawer: null,
  chatAutoScroll: null,
  chatComposer: null,
  cardAutofillCtrl: null,
  drillAutofillCtrl: null,
  shortcutsCtrl: null,
  extractedBatchCards: [],
};

// Late-bound cross-module actions registered by app.js to keep module dependencies acyclic.
export const actions = {};
