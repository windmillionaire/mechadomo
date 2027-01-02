/* Giving Planner — URL Routing (/orgs/<id> + Hash Filters), Tabs & Org Filtering */

import { scrollIntoViewSafe, swapPanel } from "toolbox-ui";
import { $, isModifiedLinkClick } from "./dom.js";
import { appHooks, mobileMedia, state } from "./state.js";

export function buildFilterHashParams({ includeTab = true } = {}) {
  const params = new URLSearchParams();
  if (includeTab && state.activeTab !== "overview") params.set("tab", state.activeTab);
  if (includeTab && state.activeTab === "ledger" && state.ledgerSubview !== "grants") {
    params.set("sub", state.ledgerSubview);
  }
  if (state.timeframe !== "12m") params.set("tf", state.timeframe);
  if (state.timeframe === "full_year" && state.year) params.set("yr", state.year);
  if (includeTab && state.activeTab === "ledger" && state.ledgerSubview === "grants" && state.channel !== "all") {
    params.set("ch", state.channel);
  }
  return params.toString();
}

export function orgDossierUrl(orgId) {
  const hash = buildFilterHashParams({ includeTab: false });
  return `/orgs/${encodeURIComponent(orgId)}${hash ? `#${hash}` : ""}`;
}

export function createOrgLink(orgId, label, { className = "org-link", ariaLabel = "" } = {}) {
  const a = document.createElement("a");
  a.className = className;
  a.href = orgDossierUrl(orgId);
  a.textContent = label;
  if (ariaLabel) a.setAttribute("aria-label", ariaLabel);
  a.addEventListener("click", (e) => {
    if (isModifiedLinkClick(e)) return;
    e.preventDefault();
    appHooks.openOrgDossier(orgId, { pushHistory: true });
  });
  return a;
}

export function syncHashState({ push = false } = {}) {
  const basePath = state.selectedOrgId ? `/orgs/${encodeURIComponent(state.selectedOrgId)}` : "/";
  const hashStr = buildFilterHashParams({ includeTab: !state.selectedOrgId });
  const nextUrl = `${basePath}${hashStr ? `#${hashStr}` : ""}`;
  const currentUrl = `${window.location.pathname}${window.location.hash}`;
  if (currentUrl !== nextUrl) {
    if (push) window.history.pushState(null, "", nextUrl);
    else window.history.replaceState(null, "", nextUrl);
  }
}

export function updateTimeframeInputsVisibility() {
  $("year-select").hidden = state.timeframe !== "full_year";
  const isCustom = state.timeframe === "custom";
  $("custom-from-input").hidden = !isCustom;
  $("custom-to-input").hidden = !isCustom;
}

export function updateChannelButtons() {
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#ledger-channel-segmented button")).forEach((b) => {
    b.setAttribute("aria-pressed", b.dataset.channel === state.channel ? "true" : "false");
  });
}

function _syncScopeBarVisibility() {
  const scopeBar = $("scope-filter-bar");
  if (!scopeBar) return;
  const showDossier = Boolean(state.selectedOrgId);
  const showCompare = !showDossier && state.compareViewOpen && state.activeTab === "orgs";
  const ledgerNeedsScope = state.ledgerSubview === "grants" || state.ledgerSubview === "contributions";
  scopeBar.hidden =
    showDossier ||
    showCompare ||
    !(state.activeTab === "overview" || (state.activeTab === "ledger" && ledgerNeedsScope));
}

export function switchTab(tabKey, { updateHash = true, clearOrg = true, clearCompare = true, pushHistory = false } = {}) {
  if (!tabKey || !["overview", "orgs", "ledger", "thesis"].includes(tabKey)) return;
  const wasViewingOrg = Boolean(state.selectedOrgId);
  if (clearOrg && state.selectedOrgId) {
    state.selectedOrgId = "";
    state.selectedOrgDetail = null;
    document.title = "Giving Planner";
  }
  if (clearCompare && state.compareViewOpen) {
    state.compareViewOpen = false;
  }
  state.activeTab = tabKey;
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#tabs-bar .tab-btn[data-tab]")).forEach((btn) => {
    const active = btn.dataset.tab === tabKey;
    btn.setAttribute("aria-selected", active ? "true" : "false");
    if (active && mobileMedia.matches) {
      scrollIntoViewSafe(btn, { inline: "center", block: "nearest", behavior: "smooth" });
    }
  });
  const showDossier = Boolean(state.selectedOrgId);
  const showCompare = !showDossier && state.compareViewOpen && tabKey === "orgs";
  swapPanel(document.querySelector(".workspace-main, .main-pane"), () => {
    ["overview", "orgs", "ledger", "thesis"].forEach((k) => {
      $(`panel-${k}`).hidden = showDossier || showCompare || k !== tabKey;
    });
    $("panel-org-detail").hidden = !showDossier;
    $("panel-org-compare").hidden = !showCompare;
  });
  _syncScopeBarVisibility();
  if (updateHash) syncHashState({ push: pushHistory || wasViewingOrg });
}

export function switchLedgerSubview(subKey, { updateHash = true } = {}) {
  const valid = ["grants", "contributions", "slates", "checkpoints", "tax"];
  const nextSub = valid.includes(subKey) ? subKey : "grants";
  state.ledgerSubview = nextSub;
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("#ledger-subview-segmented button")).forEach((b) => {
    const active = b.dataset.subview === nextSub;
    b.setAttribute("aria-pressed", active ? "true" : "false");
    if (active) {
      scrollIntoViewSafe(b, { inline: "nearest", block: "nearest", behavior: "smooth" });
    }
  });
  valid.forEach((k) => {
    $(`subview-${k}`).hidden = k !== nextSub;
  });
  const addGrantBtn = $("add-grant-btn");
  if (addGrantBtn) addGrantBtn.hidden = nextSub !== "grants";
  const addContribBtn = $("add-contrib-btn");
  if (addContribBtn) addContribBtn.hidden = nextSub !== "contributions";
  const addCheckpointBtn = $("add-checkpoint-btn");
  if (addCheckpointBtn) addCheckpointBtn.hidden = nextSub !== "checkpoints";
  const channelSeg = $("ledger-channel-segmented");
  if (channelSeg) channelSeg.hidden = nextSub !== "grants";
  const importBtn = $("open-csv-import-btn");
  if (importBtn) {
    importBtn.hidden = !(nextSub === "grants" || nextSub === "contributions" || nextSub === "checkpoints");
  }
  const scanBtn = $("scan-receipt-btn");
  if (scanBtn) scanBtn.hidden = !(nextSub === "grants" || nextSub === "contributions");
  $("new-slate-btn").hidden = nextSub !== "slates";
  const searchIn = $("ledger-search-input");
  if (searchIn) {
    searchIn.hidden = nextSub === "tax" || nextSub === "slates" || nextSub === "checkpoints";
    if (nextSub === "contributions") {
      searchIn.placeholder = "Filter transfers…";
      searchIn.setAttribute("aria-label", "Filter contributions");
    } else {
      searchIn.placeholder = "Filter grants…";
      searchIn.setAttribute("aria-label", "Filter grants");
    }
  }
  const scopeNote = $("ledger-scope-note");
  if (scopeNote) {
    scopeNote.hidden = !(nextSub === "grants" || nextSub === "contributions");
  }
  appHooks.renderLedgerScopeNote?.();
  _syncScopeBarVisibility();
  if (updateHash && state.activeTab === "ledger") {
    syncHashState({ push: false });
  }
  if (nextSub === "tax") {
    appHooks.refreshTaxSheet();
  }
}

export function applyHashState({ resetDefaults = true } = {}) {
  const raw = window.location.hash.replace(/^#/, "");
  const params = new URLSearchParams(raw);
  const pathMatch = window.location.pathname.match(/^\/orgs\/([^/]+)\/?$/);
  const pathOrgId = pathMatch ? decodeURIComponent(pathMatch[1]) : "";
  const hashOrgId = params.get("org") || "";
  const routeOrgId = pathOrgId || hashOrgId;

  if (resetDefaults) {
    state.activeTab = "overview";
    state.timeframe = "12m";
    state.year = "";
    state.channel = "all";
    state.selectedOrgId = "";
    state.selectedOrgDetail = null;
    state.compareViewOpen = false;
  }

  const t = params.get("tab");
  if (t && ["overview", "orgs", "ledger", "thesis"].includes(t)) state.activeTab = t;
  const sub = params.get("sub");
  if (sub && ["grants", "contributions", "slates", "checkpoints", "tax"].includes(sub)) {
    state.ledgerSubview = sub;
  } else if (resetDefaults) {
    state.ledgerSubview = "grants";
  }
  const tf = params.get("tf");
  if (tf && ["12m", "ytd", "full_year", "3y", "all", "custom"].includes(tf)) state.timeframe = tf;
  if (params.get("yr")) state.year = params.get("yr");
  const ch = params.get("ch");
  if (
    state.activeTab === "ledger" &&
    state.ledgerSubview === "grants" &&
    ch &&
    ["all", "daf", "direct", "employer_match"].includes(ch)
  ) {
    state.channel = ch;
  } else if (resetDefaults) {
    state.channel = "all";
  }

  if (routeOrgId) {
    state.selectedOrgId = routeOrgId;
    state.activeOrgId = routeOrgId;
    state.activeTab = "orgs";
  } else {
    state.selectedOrgId = "";
    state.selectedOrgDetail = null;
  }

  $("timeframe-select").value = state.timeframe;
  updateTimeframeInputsVisibility();
  updateChannelButtons();
  switchTab(state.activeTab, { updateHash: false, clearOrg: !state.selectedOrgId });
  switchLedgerSubview(state.ledgerSubview, { updateHash: false });
  if (hashOrgId && !pathOrgId) {
    syncHashState({ push: false });
  }
}

export function getFilteredOrgs() {
  const orgs = state.overview?.organizations || [];
  const q = state.orgSearch.trim().toLowerCase();
  return orgs.filter((o) => {
    if (state.orgFilter === "audited" && !o.latest_audit && (!o.verdict || o.verdict === "unreviewed")) return false;
    if (state.orgFilter === "needs_audit" && !["overdue", "unreviewed", "due_soon"].includes(o.freshness)) return false;
    if (state.orgFilter === "active" && o.status !== "active") return false;
    if (state.orgFilter === "candidate" && o.status !== "candidate") return false;
    if (state.orgFilter === "watch_sunset" && !["watch", "trim", "sunset"].includes(o.verdict)) return false;
    if (state.orgCauseFilter === "unassigned" && o.cause_bucket_id) return false;
    if (state.orgCauseFilter && state.orgCauseFilter !== "unassigned" && o.cause_bucket_id !== state.orgCauseFilter) {
      return false;
    }
    if (q) {
      const hay = `${o.name} ${o.ein || ""} ${o.ein_formatted || ""} ${o.cause_name || ""} ${o.city || ""}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

export function getDossierStepperContext(orgId) {
  const filtered = getFilteredOrgs();
  const all = state.overview?.organizations || [];
  const useFiltered = filtered.some((o) => o.id === orgId);
  const list = useFiltered ? filtered : all;
  const idx = list.findIndex((o) => o.id === orgId);
  const filterLabels = {
    all: "All",
    audited: "Audited",
    needs_audit: "Needs Audit",
    active: "Active",
    candidate: "Candidates",
    watch_sunset: "Watch / Trim / Sunset",
  };
  const scopeLabel = useFiltered && state.orgFilter !== "all" ? filterLabels[state.orgFilter] || "Filtered" : "";
  return { list, idx, scopeLabel };
}
