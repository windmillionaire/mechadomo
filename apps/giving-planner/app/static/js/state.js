/* Giving Planner — Shared Constants, Mutable App State & Acyclic Hook Registry */

export const LS_PREFIX = "giving.";
export const PROPS_FENCE = "giving-proposal";
export const mobileMedia = window.matchMedia("(max-width: 960px)");

export const QUICK_PROMPTS = [
  "Look at the organizations I've donated to, tailor my cause buckets & target weights (pruning unused defaults if appropriate), and assign every unassigned organization to the right cause bucket.",
  "Audit my overdue or unreviewed organizations using Form 990 reserves and independent charity evaluations (GiveWell, GWWC, Charity Navigator). Flag any orgs I should reconsider.",
  "Compare my largest legacy recipient against 3 higher-leverage alternatives in the same cause area and propose candidates.",
  "Draft a DAF grant slate to close my underweight cause gaps and deploy idle DAF cash.",
];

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
  ledgerSearch: "",
  advisorOpen: false,
  advisorThreads: [],
  activeThreadId: "",
  activeThread: null,
  streaming: false,
  selectedOrgId: "",
  selectedOrgDetail: null,
  activeOrgId: "",
  orgModalTab: "analysis",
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
  clearPendingImport: () => {},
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
};
