import { formatModelLabel } from "toolbox-ui";

export const BOOT = JSON.parse(document.getElementById("travel-boot")?.textContent || "{}");

export function initSentry() {
  if (BOOT.sentryDsn && window.Sentry) {
    window.Sentry.init({
      dsn: BOOT.sentryDsn,
      environment: BOOT.sentryEnvironment || "production",
      release: BOOT.sentryRelease || "travel-planner@0.1.0",
      tracesSampleRate: 0.1,
    });
  }
}

export const ARTIFACT_LINK_SENTINEL = "https://travel-artifact.invalid/";
export const VALID_STAGES = new Set(["destinations", "flights", "accommodations", "schedule"]);
export const STAGE_ORDER = ["destinations", "flights", "accommodations", "schedule"];
export const VALID_TABS = new Set(["destinations", "flights", "accommodations", "schedule", "details"]);
export const TAB_ORDER = ["destinations", "flights", "accommodations", "schedule", "details"];

export const STAGE_BADGE_LABELS = {
  destinations: "Destination",
  flights: "Flight / Transit",
  accommodations: "Stay",
  schedule: "Schedule",
};

export const EXTRACTABLE_MIMES = new Set([
  "image/png",
  "image/jpeg",
  "image/webp",
  "image/gif",
  "image/heic",
  "image/heif",
  "application/pdf",
]);
export const EXTRACTABLE_EXT_RE = /\.(png|jpe?g|webp|gif|heic|heif|pdf)$/i;

export const state = {
  me: null,
  suite: null,
  suitePrefs: null,
  trips: [],
  hubFilter: "all",
  hubSearch: "",
  activeTripId: "",
  tripDetail: null,
  activeStage: "destinations",
  activeTab: "destinations",
  activeArtifactId: "",
  viewMode: "list",
  boardSort: "default",
  boardSortDir: "descending",
  boardHideNo: false,
  boardExpandedOptId: "",
  scheduleSubTab: "timeline",
  scheduleTimelineLayout: "timeline",
  spreadSelectedItemId: "",
  spreadActiveSnapDay: "",
  scheduleFilter: "all",
  scheduleMobileFiltersOpen: false,
  scheduleMapDay: "all",
  scheduleMapShowStays: true,
  scheduleMapShowIdeas: true,
  checklistHideChecked: false,
  pendingAttachments: [],
  eventSource: null,
  liveTurnId: "",
  scrollController: null,
  streamingTurns: new Map(),
  completedTurnIds: new Set(),
};

// ── URL Hash Persistence ────────────────────────────────────────────────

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

export function syncUrlHash({ replace = true } = {}) {
  if (!state.activeTripId) {
    writeHashState({}, { replace });
    return;
  }
  if (state.activeTab === "details") {
    writeHashState({ trip: state.activeTripId, stage: "details" }, { replace });
    return;
  }
  const art = (state.tripDetail?.artifacts || []).find((a) => a.id === state.activeArtifactId);
  const next = {
    trip: state.activeTripId,
    stage: state.activeStage,
  };
  if (state.activeStage === "schedule") {
    if (state.scheduleSubTab && state.scheduleSubTab !== "timeline") {
      next.sub = state.scheduleSubTab;
    } else if (state.scheduleTimelineLayout === "spread") {
      next.layout = "spread";
    }
  } else if (art?.slug) {
    next.board = art.slug;
  }
  writeHashState(next, { replace });
}

// ── Shared Value & File Helpers ─────────────────────────────────────────

export function getDefaultHomeOrigin() {
  return String(state.suitePrefs?.home_city || "").trim();
}

export function getDefaultCurrency() {
  const raw = String(state.suitePrefs?.default_currency || "USD").trim().toUpperCase();
  return /^[A-Z]{3}$/.test(raw) ? raw : "USD";
}

export function setCurrencySelectValue(sel, currencyCode) {
  if (!sel) return;
  const fallback = getDefaultCurrency();
  const code = String(currencyCode || fallback).trim().toUpperCase().slice(0, 8) || fallback;
  if (!Array.from(sel.options).some((o) => o.value === code)) {
    sel.append(new Option(code, code));
  }
  sel.value = code;
}

export function modelLabelFor(modelId) {
  if (!modelId) return "";
  const hit = (state.me?.available_models || []).find((m) => m.id === modelId);
  return hit ? hit.label : formatModelLabel(modelId);
}

export function formatCompactTokens(n) {
  const v = Number(n || 0);
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(1)}M`;
  if (v >= 1_000) return `${Math.round(v / 1_000)}k`;
  return String(v);
}

export function fileTypeBadgeText(filename, mimeType = "") {
  const mime = String(mimeType || "").toLowerCase();
  if (mime === "application/pdf") return "PDF";
  if (mime.startsWith("image/")) return "IMG";
  const ext = String(filename || "").split(".").pop()?.toUpperCase().replace(/[^A-Z0-9]/g, "") || "";
  if (ext && ext.length <= 4) return ext;
  return "FILE";
}

export function isExtractableFile(file) {
  if (!file) return false;
  if (file.type && (file.type.startsWith("image/") || file.type === "application/pdf")) return true;
  return EXTRACTABLE_EXT_RE.test(file.name || "");
}

export function isExtractableUploadFilename(filename) {
  if (!filename) return false;
  const hit = (state.tripDetail?.uploads || []).find((u) => u.filename === filename);
  if (hit?.mime_type && EXTRACTABLE_MIMES.has(hit.mime_type)) return true;
  return EXTRACTABLE_EXT_RE.test(filename);
}

export function normalizeScreenshotFile(file, titleHint = "") {
  const rawName = (file.name || "").trim();
  const isGeneric = !rawName || /^image\.(png|jpe?g|webp|gif)$/i.test(rawName);
  if (!isGeneric) return file;
  const extFromType = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
    "image/heic": "heic",
    "image/heif": "heif",
    "application/pdf": "pdf",
  }[file.type] || (rawName.split(".").pop() || "png").toLowerCase();
  const slug = (titleHint || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 40);
  const stamp = new Date().toISOString().replace(/[-:T]/g, "").slice(0, 14);
  const name = slug ? `${slug}-conf.${extFromType}` : `booking-${stamp}.${extFromType}`;
  try {
    return new File([file], name, { type: file.type || "image/png" });
  } catch {
    return file;
  }
}

export function escapeRegExp(str) {
  return String(str || "").replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

export function isTypingInField(target) {
  if (!target || !(target instanceof Element)) return false;
  if (target instanceof HTMLElement && target.isContentEditable) return true;
  return Boolean(target.closest("input, textarea, select, [contenteditable]"));
}
