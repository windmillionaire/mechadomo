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
  sampleWorkspace: null,
  suitePrefs: null,
  googleClientId: "",
  devBypassEnabled: false,
  artifactOrigin: "",
  memoryEnabled: false,
  memoryOrigin: "",
  preferences: {
    pinned_domains: [],
    hidden_domains: [],
    custom_domains: [],
  },
  activeTab: "explore",
  atlasView: "trails",
  domainsFeatured: [],
  domainsAll: [],
  activeDeal: null,
  activeLesson: null,
  lessonReturnTab: "",
  continueLesson: null,
  sharedInbox: [],
  shareRecipients: null,
  shareContext: null,
  shareSelectedEmails: new Set(),
  shareSentList: [],
  shareSentLoading: false,
  dueCount: 0,
  totalCards: 0,
  atlas: null,
  atlasLayout: "trails",
  atlasDomainFilter: "",
  atlasStatusFilter: "",
  atlasFiltersOpen: false,
  atlasPageLimit: 40,
  atlasOpenTrailRecs: new Set(),
  atlasTrailRecBatches: new Map(),
  atlasDomainRecBatches: new Map(),
  atlasDomainRecOpen: false,
  atlasDomainRecLoading: false,
  shelfKindFilter: "",
  shelfStatusFilter: "",
  shelfAddOpen: false,
  shelfAddKind: "book",
  shelfEditingNoteId: "",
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
  refreshActiveLessonCues: () => {},
  loadAtlasData: async () => {},
  renderAtlasTopicsList: () => {},
  openShareDialog: async () => {},
  openArtifactDialog: () => {},
  setAdvisorOpen: () => {},
  sendAdvisorMessage: async () => {},
  syncAdvisorContext: () => {},
};
