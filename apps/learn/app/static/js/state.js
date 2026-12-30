/* Learn — Shared Reactive State, Constants & Acyclic Hook Registry */

export const PROPOSAL_FENCE_TAG = "learn-proposal";

export const STORAGE_KEYS = {
  advisorWidth: "learn.advisorWidthPx",
  advisorOpen: "learn.advisorOpen",
};

export const ILLUSTRATION_STYLE_NOUNS = {
  diagram: "visual diagram",
  drawing: "drawing",
  painting: "painting",
  photorealistic: "photorealistic scene",
};

export const state = {
  user: null,
  suite: null,
  suitePrefs: null,
  googleClientId: "",
  devBypassEnabled: false,
  artifactOrigin: "",
  youtubeEnabled: false,
  preferences: {
    fast_mode: false,
    pinned_domains: [],
    hidden_domains: [],
    custom_domains: [],
  },
  activeTab: "explore",
  reviewView: "session",
  atlasView: "trails",
  domainsFeatured: [],
  domainsAll: [],
  activeDeal: null,
  activeLesson: null,
  continueLesson: null,
  sharedInbox: [],
  shareRecipients: null,
  shareContext: null,
  shareSelectedEmails: new Set(),
  dueCount: 0,
  totalCards: 0,
  reviewDomainFilter: "",
  reviewQueue: [],
  reviewIndex: 0,
  reviewFlipped: false,
  grading: false,
  reviewShownAt: 0,
  reviewReviewedToday: 0,
  allCards: [],
  atlas: null,
  atlasDomainFilter: "",
  atlasPageLimit: 40,
  atlasDetailLesson: null,
  shelfKindFilter: "",
  shelfStatusFilter: "",
  // AI Guide drawer
  advisorOpen: false,
  advisorThreads: [],
  activeThreadId: null,
  advisorStreaming: false,
  artifactContext: "",
  activeArtifact: null,
  activeArtifactLesson: null,
  activeLightboxMedia: null,
  activeLightboxLesson: null,
  illustrationContext: null,
  editingCardId: null,
  offlineMode: false,
  pendingSyncCount: 0,
  quizLoading: false,
  recsLoading: false,
};

/**
 * Callback registry wired once in app.js so lower-layer modules can trigger
 * cross-view actions without introducing circular ES module imports.
 */
/** @type {Record<string, (...args: any[]) => any>} */
export const appHooks = {
  showAuthGate: () => {},
  renderHomeQuickBanners: () => {},
  loadSharedInbox: async () => {},
  loadDomains: async () => {},
  openSharedTopic: async () => {},
  openLesson: async () => {},
  showExploreHome: () => {},
  renderActiveLesson: () => {},
  renderLessonMediaStrip: () => {},
  renderLessonArtifacts: () => {},
  loadReviewData: async () => {},
  syncPendingOfflineReviews: async () => {},
  loadAtlasData: async () => {},
  openAtlasTopicDetail: async () => {},
  closeAtlasTopicDetail: () => {},
  renderAtlasTopicDetail: () => {},
  openShareDialog: async () => {},
  openArtifactDialog: () => {},
  setAdvisorOpen: () => {},
  sendAdvisorMessage: async () => {},
};
