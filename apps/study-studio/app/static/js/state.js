import { formatModelLabel as formatCoreModelLabel } from "toolbox-ui";

export const boot = JSON.parse(document.getElementById("studio-boot")?.textContent || "{}");

export function initSentry() {
  if (boot.sentryDsn && window.Sentry) {
    const isProd = boot.sentryEnvironment === "production";
    window.Sentry.init({
      dsn: boot.sentryDsn,
      environment: boot.sentryEnvironment || "development",
      release: boot.sentryRelease || undefined,
      integrations: [
        window.Sentry.browserTracingIntegration(),
        window.Sentry.replayIntegration({ block: ["iframe"] }),
      ],
      tracesSampleRate: isProd ? 0.2 : 1.0,
      tracePropagationTargets: [/^\//, boot.studyOrigin].filter(Boolean),
      replaysSessionSampleRate: isProd ? 0.1 : 0.0,
      replaysOnErrorSampleRate: 1.0,
    });
  }
}

export const VISIBLE_TOPICS_LIMIT = 24;
export const ERROR_LOG_PATH = "__error-log__";
export const STUDY_SHEET_PATH = "__study-sheet__";

export const STUDY_LEVEL_ORDER = Object.freeze([
  "elementary",
  "middle",
  "high_school",
  "college",
  "graduate",
]);

export const STUDY_LEVEL_LABELS = Object.freeze({
  elementary: "Elementary",
  middle: "Jr High / Middle",
  high_school: "High School",
  college: "College",
  graduate: "Grad / Research",
});

export const SHORT_STUDY_LEVEL_LABELS = Object.freeze({
  elementary: "Elem",
  middle: "Middle",
  high_school: "High School",
  college: "College",
  graduate: "Grad",
});

export function normalizeStudyLevelKey(level) {
  const key = String(level || "").trim().toLowerCase().replace(/[-\s]+/g, "_");
  return STUDY_LEVEL_LABELS[key] ? key : "";
}

export function formatStudyLevelLabel(level) {
  const key = normalizeStudyLevelKey(level);
  return STUDY_LEVEL_LABELS[key] || "";
}

export function formatShortStudyLevelLabel(level) {
  const key = normalizeStudyLevelKey(level);
  return SHORT_STUDY_LEVEL_LABELS[key] || "";
}

export const state = {
  user: null,
  suitePrefs: null,
  topics: [],
  activeTopicId: null,
  activeTopic: null,
  turns: [],
  uploads: [],
  artifacts: [],
  mistakes: [],
  mistakesSummary: null,
  mistakesNeedsRefresh: false,
  availableModels: [],
  usage: null,
  limits: null,
  monthlyLimit: 0,
  artifactToken: "",
  artifactOrigin: boot.artifactOrigin || "",
  wakeOrigin: String(boot.wakeOrigin || "").trim().replace(/\/+$/, ""),
  memoryEnabled: false,
  memoryOrigin: "",
  memoryMistakeRefs: new Set(),
  activePreviewPath: "",
  pendingJumpQid: "",
  artifactContext: "",
  activeTestDraft: null,
  pendingAttachments: [],
  stagedFiles: [],
  topicSearchQuery: "",
  topicLevelFilter: "",
  topicCourseFilter: "",
  activeTopicHasUserNotes: false,
  searchResults: null,
  selectionSnippet: "",
  streaming: false,
  bgRunning: false,
  creatingTopic: false,
  dialogMode: "create",
  editingTopicId: "",
  activeWorkspaceTab: "overview",
  showAllTopics: false,
  defaultModel: "",
  defaultLevel: "college",
  defaultTutorMode: "explain",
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

export function syncUrlHash({ replace = true } = {}) {
  if (!state.activeTopicId) {
    writeHashState({}, { replace });
    return;
  }
  writeHashState(
    {
      topic: state.activeTopicId,
      preview: state.activePreviewPath || "",
    },
    { replace },
  );
}

export function isTypingTarget(el) {
  if (!el || !(el instanceof HTMLElement)) return false;
  return Boolean(el.closest("input, textarea, select, [contenteditable='true'], [contenteditable='']"));
}

export function truncateAtWord(text, maxLen = 34) {
  const clean = String(text || "").trim();
  if (clean.length <= maxLen) return { text: clean, truncated: false };
  const slice = clean.slice(0, maxLen);
  const lastSpace = slice.lastIndexOf(" ");
  const cut = (lastSpace >= Math.floor(maxLen * 0.55) ? slice.slice(0, lastSpace) : slice)
    .replace(/[\s,;:\-–—]+$/, "");
  return { text: `${cut || slice}…`, truncated: true };
}

export function formatRelativeTime(iso) {
  if (!iso) return "";
  const ts = Date.parse(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`);
  if (Number.isNaN(ts)) return "";
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diffSec < 60) return "now";
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins}m`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h`;
  const days = Math.floor(hrs / 24);
  if (days < 14) return `${days}d`;
  return `${Math.floor(days / 7)}w`;
}

export function formatElapsed(ms) {
  const secs = Math.max(0, Math.floor(ms / 1000));
  if (secs < 60) return `${secs}s`;
  const mins = Math.floor(secs / 60);
  const rem = String(secs % 60).padStart(2, "0");
  return `${mins}m ${rem}s`;
}

export function shortFilename(rawPath) {
  const clean = String(rawPath || "").replace(/\\/g, "/").split("/").pop() || "";
  if (clean.length <= 34) return clean;
  const dot = clean.lastIndexOf(".");
  const ext = dot > 0 && clean.length - dot <= 8 ? clean.slice(dot) : "";
  const stemLen = Math.max(12, 33 - ext.length);
  return `${clean.slice(0, stemLen)}…${ext}`;
}

export function cleanPreviewText(raw) {
  return String(raw || "")
    .replace(/\*\*|__|~~/g, "")
    .replace(/\\[,;! ]/g, " ")
    .replace(/\\quad\b/g, " ")
    .replace(/\$+/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

export function isImageFilename(name) {
  return /\.(?:png|jpe?g|webp|gif)$/i.test(String(name || ""));
}

export function inferTopicTitle(promptText = "", filenames = []) {
  const cleanedChars = String(promptText || "").replace(/[`*_#>[\]()]+/g, " ");
  const segments = cleanedChars
    .split(/[\r\n?!.]+/)
    .map((s) => s.replace(/\s+/g, " ").trim())
    .filter(Boolean);
  if (segments.length > 0) {
    const firstSentence = segments[0];
    const stripped = firstSentence
      .replace(
        /^(?:(?:hi|hey|hello|please|can you|could you|would you|help me|i need help with|i want to|walk me through|explain|review|summarize|build|create|make|generate|write)\b[\s,:-]*)+/i,
        "",
      )
      .replace(/^[\s:\-–—"']+|[\s:\-–—"']+$/g, "");
    let candidate = stripped.length >= 4 ? stripped : firstSentence;
    if (candidate.length > 56) {
      const cut = candidate.slice(0, 56).replace(/\s+\S*$/, "").replace(/[\s,;:-]+$/, "");
      candidate = `${cut || candidate.slice(0, 56)}…`;
    }
    if (candidate) {
      return candidate[0].toUpperCase() + candidate.slice(1);
    }
  }
  const genericRe = /^(?:image|photo|img|screenshot|pasted[-_ ]?(?:image|note)?)[-_ ]*\d*$/i;
  for (const fname of filenames || []) {
    const base = String(fname || "").split(/[\\/]/).pop() || "";
    const dot = base.lastIndexOf(".");
    const stem = (dot > 0 ? base.slice(0, dot) : base).trim();
    if (!stem || genericRe.test(stem)) continue;
    const pretty = stem.replace(/[-_]+/g, " ").replace(/\s+/g, " ").trim();
    if (pretty) {
      const titled = pretty === pretty.toLowerCase()
        ? pretty.replace(/\b\w/g, (c) => c.toUpperCase())
        : pretty;
      return titled.slice(0, 56);
    }
  }
  return "Study Session";
}

export function formatModelLabel(modelId) {
  const clean = String(modelId || "").trim();
  if (!clean) return "";
  const match = (state.availableModels || []).find((m) => m.id === clean);
  if (match && match.label) return match.label;
  return formatCoreModelLabel(clean);
}

export function compactPracticeTestLabel(art, { forTab = false } = {}) {
  const raw = String(art?.title || "").trim();
  const m = raw.match(/^Practice\s+Test\s+(\d+)\s*[:—-]\s*(.+)$/i);
  if (m) {
    return forTab ? `Test #${m[1]}` : `#${m[1]} · ${m[2].trim()}`;
  }
  const numOnly = raw.match(/^Practice\s+Test\s+(\d+)$/i);
  if (numOnly) {
    return `Test #${numOnly[1]}`;
  }
  return raw;
}

export function getActivePracticeTestSlug() {
  const match = /^artifacts\/(practice-test-\d+)(?:\/index\.html)?$/.exec(
    String(state.activePreviewPath || ""),
  );
  return match ? match[1] : "";
}

export function testDraftKey(topicId, slug) {
  return `study.testDraft.${topicId || "topic"}.${slug || "test"}`;
}

export function normalizeSavedTestDraft(raw) {
  if (!raw || typeof raw !== "object") return null;
  if (raw.answers && typeof raw.answers === "object") {
    const rawSec = raw.timerRemainingSec;
    const timerRemainingSec = typeof rawSec === "number" && Number.isFinite(rawSec) && rawSec >= 0
      ? Math.floor(rawSec)
      : null;
    const flagged = {};
    if (raw.flagged && typeof raw.flagged === "object") {
      for (const [k, v] of Object.entries(raw.flagged)) {
        if (v) flagged[k] = true;
      }
    }
    return {
      answers: raw.answers,
      flagged,
      timerRemainingSec,
    };
  }
  const answers = {};
  const flagged = {};
  let timerRemainingSec = null;
  for (const [k, v] of Object.entries(raw)) {
    if (k === "__flagged") {
      if (v && typeof v === "object") {
        for (const [fk, fv] of Object.entries(v)) {
          if (fv) flagged[fk] = true;
        }
      }
    } else if (k === "__timerRemainingSec") {
      if (typeof v === "number" && Number.isFinite(v) && v >= 0) {
        timerRemainingSec = Math.floor(v);
      }
    } else if (v && typeof v === "object") {
      answers[k] = v;
    }
  }
  return {
    answers,
    flagged,
    timerRemainingSec,
  };
}

export function loadSavedTestDraft(topicId, slug) {
  if (!topicId || !slug) return null;
  try {
    const raw = localStorage.getItem(testDraftKey(topicId, slug));
    if (!raw) return null;
    return normalizeSavedTestDraft(JSON.parse(raw));
  } catch {
    return null;
  }
}

export function saveTestDraft(topicId, slug, draftPayload) {
  if (!topicId || !slug) return;
  try {
    const key = testDraftKey(topicId, slug);
    const isStructured = Boolean(
      draftPayload
      && typeof draftPayload === "object"
      && ("answers" in draftPayload || "flagged" in draftPayload || "timerRemainingSec" in draftPayload),
    );
    let prevFlagged = {};
    let prevTimer = null;
    if (!isStructured && typeof localStorage.getItem === "function") {
      try {
        const rawPrev = localStorage.getItem(key);
        if (rawPrev) {
          const parsed = JSON.parse(rawPrev);
          if (parsed && typeof parsed === "object") {
            const rawF = parsed.__flagged || parsed.flagged;
            if (rawF && typeof rawF === "object") prevFlagged = rawF;
            const rawT = parsed.__timerRemainingSec ?? parsed.timerRemainingSec;
            if (typeof rawT === "number" && Number.isFinite(rawT) && rawT >= 0) prevTimer = Math.floor(rawT);
          }
        }
      } catch { /* ignore */ }
    }
    const rawAnswers = isStructured ? (draftPayload.answers || {}) : (draftPayload || {});
    const answers = {};
    for (const [k, v] of Object.entries(rawAnswers)) {
      if (k === "__flagged" || k === "__timerRemainingSec") continue;
      answers[k] = v;
    }
    const rawFlagged = isStructured ? (draftPayload.flagged || {}) : prevFlagged;
    const flagged = {};
    for (const [k, v] of Object.entries(rawFlagged)) {
      if (v) flagged[k] = true;
    }
    const rawSec = isStructured ? draftPayload.timerRemainingSec : prevTimer;
    const timerRemainingSec = typeof rawSec === "number" && Number.isFinite(rawSec) && rawSec >= 0
      ? Math.floor(rawSec)
      : null;

    const hasAnswers = Object.values(answers).some((a) => (a?.choice || "").trim() || (a?.text || "").trim());
    const hasFlagged = Object.keys(flagged).length > 0;
    const hasTimer = timerRemainingSec !== null;
    if (hasAnswers || hasFlagged || hasTimer) {
      /** @type {Record<string, any>} */
      const stored = { ...answers };
      if (hasFlagged) stored.__flagged = flagged;
      if (hasTimer) stored.__timerRemainingSec = timerRemainingSec;
      localStorage.setItem(key, JSON.stringify(stored));
    } else {
      localStorage.removeItem(key);
    }
  } catch { /* ignore */ }
}

export function clearSavedTestDraft(topicId, slug) {
  if (!topicId || !slug) return;
  try {
    localStorage.removeItem(testDraftKey(topicId, slug));
  } catch { /* ignore */ }
}
