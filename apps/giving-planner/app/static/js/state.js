/* Giving Planner — Shared Constants, Mutable App State & Acyclic Hook Registry */

export const LS_PREFIX = "giving.";
export const PROPS_FENCE = "giving-proposal";
export const mobileMedia = window.matchMedia("(max-width: 960px)");

export const QUICK_PROMPTS = [
  "Tailor my cause buckets from giving history and assign unassigned orgs.",
  "Audit overdue and unreviewed orgs using 990 reserves and independent reviews.",
  "Compare my largest recipient against 3 higher-leverage alternatives.",
  "Draft a DAF grant slate to close my underweight cause gaps and deploy idle DAF cash.",
];

export const DIRECT_SLATE_QUICK_PROMPT =
  "Draft a direct giving slate to close my underweight cause gaps within my annual budget.";

export const SCORE_AXES = [
  { key: "score_evidence", label: "Evidence & Outcomes" },
  { key: "score_cost_effectiveness", label: "Cost-Effectiveness" },
  { key: "score_room_for_funding", label: "Room for Funding" },
  { key: "score_transparency", label: "Transparency & 990" },
  { key: "score_alignment", label: "Values Alignment" },
];

export const EXTERNAL_RATING_LABELS = {
  givewell: "GiveWell",
  gwwc: "GWWC",
  giving_what_we_can: "Giving What We Can",
  charity_navigator: "Charity Navigator",
  candid: "Candid / GuideStar",
  guidestar: "GuideStar",
  founders_pledge: "Founders Pledge",
  animal_charity_evaluators: "Animal Charity Evaluators",
};

export const state = {
  boot: {},
  user: null,
  suite: null,
  suitePrefs: null,
  overview: null,
  grants: [],
  contributions: [],
  activeTab: "overview",
  ledgerSubview: "grants",
  timeframe: "12m",
  year: "",
  channel: "all",
  customFrom: "",
  customTo: "",
  orgFilter: "all",
  orgCauseFilter: "",
  orgSearch: "",
  orgSort: { key: "", direction: "none" },
  compareOrgIds: [],
  compareCauseFilter: "",
  compareViewOpen: false,
  includeDraftSlateProForma: false,
  slateChannelById: {},
  slateDateById: {},
  ledgerSearch: "",
  taxYear: "",
  taxSheetGrants: [],
  taxSheetContribs: [],
  editingTaxBasisIds: new Set(),
  advisorOpen: false,
  advisorThreads: [],
  activeThreadId: "",
  activeThread: null,
  streaming: false,
  selectedOrgId: "",
  selectedOrgDetail: null,
  activeOrgId: "",
  orgModalTab: "profile",
  editingGrantId: "",
  editingContribId: "",
  editingSlateId: "",
  pendingOrgNotes: "",
  pendingImportFiles: [],
  pendingImportPreviews: [],
  pendingImportColumnMap: null,
};

/** @type {Record<string, (...args: any[]) => any>} */
export const appHooks = {
  showAuthGate: () => {},
  refreshAll: async () => {},
  refreshGrantsOnly: async () => {},
  refreshTaxSheet: async () => {},
  renderLedgerScopeNote: () => {},
  clearPendingImport: () => {},
  openCsvImportModal: () => {},
  restoreAdvisorState: () => {},
  openAdvisorWithPrompt: async () => {},
  promptOrgAiAudit: () => {},
  openOrgDossier: async () => {},
  loadAndRenderOrgDossier: async () => {},
  renderOrgDossier: () => {},
  renderOrgsTable: () => {},
  openOrgModal: async () => {},
  openAddOrgModal: () => {},
  populateOrgModal: () => {},
  renderProPublicaPicker: () => {},
  openGrantModal: () => {},
  openContribModal: () => {},
  openSlateModal: () => {},
  openCompareView: () => {},
  addOrgToDraftSlate: () => {},
};
