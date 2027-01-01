/* Shared frontend state, constants, hash sync, and late-bound cross-view action hooks. */

export const HOLDINGS_VIEW_STORAGE_KEY = "portfolio.holdingsView";
export const VALID_TABS = ["overview", "holdings", "targets", "rebalance", "whatif"];
export const PRICING_MODE_STORAGE_KEY = "portfolio.pricingMode";

export const state = {
  config: null,
  user: null,
  suite: null,
  suitePrefs: null,
  sampleWorkspace: null,
  pricingMode: "statement",
  activeTab: "overview",
  advisorOpen: false,
  taxView: "summary",
  xrayLens: "fees",
  xrayHorizonYears: 10,
  reviewDecision: "Stayed the Course",
  rebalanceWorksheet: {
    mode: "deploy_cash",
    newCashUsd: 5000,
    withdrawUsd: 10000,
    dafGiftUsd: 0,
    draft: null,
    loading: false,
    error: "",
  },
  overview: null,
  treasuryCurve: null,
  treasuryCurveLoading: false,
  treasuryCurveError: "",
  stagedImports: [],
  rebalancePlans: [],
  selectedPlanId: "",
  whatifResult: null,
  whatifScenarios: [],
  chatMessages: [],
  chatThreads: [],
  activeThreadId: "",
  defaultModel: "",
  chatAttachments: [],
  chatStreaming: false,
  bucketsDraft: [],
  outsideAssetsDraft: [],
  tempBucketSeq: 1,
  dirty: {
    targets: false,
    policy: false,
    context: false,
  },
  holdingsFilter: {
    q: "",
    bucketId: "",
    taxBucket: "",
    flag: "",
    sort: "value_desc",
    consolidatedSort: null,
    view: "by_account",
  },
  quickPasteRows: [],
  lastLookupTicker: "",
};

/**
 * Late-bound cross-module action registry populated once at boot in app.js
 * so feature modules stay strictly acyclic with zero circular ES imports.
 */
/** @type {Record<string, (...args: any[]) => any>} */
export const actions = {
  showAuthView: () => {},
  enterApp: async () => {},
  refreshOverview: async () => {},
  renderAllFromOverview: () => {},
  setActiveTab: () => {},
  openAdvisorWithPrompt: () => {},
  setAdvisorOpen: () => {},
  syncAdvisorQuickPrompts: () => {},
  jumpToHoldingsFiltered: () => {},
  refreshImports: async () => {},
  refreshRebalancePlans: async () => {},
  refreshWhatIfScenarios: async () => {},
  runWhatIfAnalysis: async () => {},
  loadChatThread: async () => {},
  updateRebalanceTodoBadge: () => {},
  renderTaxBucketSection: () => {},
  openClassifyDialog: () => {},
  openReviewCheckupDialog: () => {},
  printIpsDossier: () => {},
  renderReviewLedger: () => {},
  refreshRebalanceWorksheet: async () => {},
};

export function readHashState() {
  const raw = window.location.hash.replace(/^#/, "");
  const out = {};
  if (!raw) return out;
  for (const [k, v] of new URLSearchParams(raw).entries()) {
    if (v !== "") out[k] = v;
  }
  return out;
}

export function writeHashState(nextState, { replace = true } = {}) {
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(nextState || {})) {
    if (v !== undefined && v !== null && String(v).trim() !== "") {
      params.set(k, String(v).trim());
    }
  }
  const encoded = params.toString();
  const target = encoded ? `#${encoded}` : window.location.pathname + window.location.search;
  if (window.location.hash === (encoded ? `#${encoded}` : "")) return;
  if (replace) {
    history.replaceState(null, "", target);
  } else {
    history.pushState(null, "", target);
  }
}
