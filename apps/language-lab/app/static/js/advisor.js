/* Language Lab — AI Tutor Split-Pane backed by toolbox-ui createAdvisorController */

import {
  confirmDialog,
  createAdvisorController,
  fetchBootstrap,
  getTimezoneHeaders,
  initAdvisorDrawer,
  initPaneResizer,
} from "toolbox-ui";
import { $ } from "./dom.js";
import { PROPOSAL_FENCE, actions, refs, state } from "./state.js";

/** @type {ReturnType<typeof createAdvisorController> | null} */
let _tutorCtrl = null;
let _initialized = false;

const TUTOR_STARTER_PROMPTS = [
  {
    label: "Drill trouble spots",
    prompt:
      "Look at my Accent Trouble Log and recent speaking attempts. Propose a targeted 4-phrase minimal-pair or scenario speaking drill plus 5 flashcards to fix my #1 recurring sound issue.",
  },
  {
    label: "Café & dining deck",
    prompt:
      "Create 6 practical café, dining, and shopping flashcards tailored to my active language profile, level, and spoken/listening dialect.",
  },
  {
    label: "Live roleplay",
    prompt:
      "Run a short café or restaurant roleplay in my target language using natural local speech. Start with one brief line and wait for my reply.",
  },
  {
    label: "Everyday vocab quiz",
    prompt:
      "Quiz me on 5 high-frequency everyday expressions, polite requests, and local signs/menu words for my active language profile, one question at a time.",
  },
];

/** @param {boolean} open */
function syncAdvisorToggleBtn(open) {
  const btn = $("toggle-advisor-btn");
  if (!btn) return;
  btn.setAttribute("aria-label", open ? "Close AI Tutor" : "Open AI Tutor");
  btn.title = open ? "Close AI Tutor (Ctrl/Cmd+. or A)" : "AI Tutor (Ctrl/Cmd+. or A)";
}

/** @param {string} action */
async function refreshAfterProposalMutation(action) {
  const jobs = [
    actions.loadSpeakData?.(),
    actions.loadVideos?.(),
    actions.loadProfiles?.(),
  ].filter(Boolean);
  if (action === "update_profile") {
    jobs.push(
      fetchBootstrap()
        .then((boot) => {
          if (boot.authenticated && boot.raw?.profile) {
            state.profile = boot.raw.profile;
            state.profiles = boot.raw.profiles || state.profiles;
            actions.syncProfileChrome?.();
          }
        })
        .catch(() => undefined),
    );
  }
  await Promise.all(jobs);
}

/**
 * @param {Record<string, any>} prop
 * @param {Record<string, any>} data
 * @returns {boolean}
 */
function didTouchProfile(prop, data) {
  const act = String(prop?.action || prop?.kind || "");
  if (act === "update_profile") return true;
  if (Array.isArray(data?.applied)) {
    return data.applied.some((p) => String(p?.action || p?.kind || "") === "update_profile");
  }
  return false;
}

export function initAdvisorControllers() {
  if (_initialized) return;
  _initialized = true;

  initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    storageKey: "language.advisorWidthPx",
    minPx: 340,
    defaultWidth: 480,
  });

  refs.advisorDrawer = initAdvisorDrawer({
    layout: $("workspace-layout"),
    pane: $("advisor-pane"),
    scrim: $("advisor-scrim"),
    toggleBtn: $("toggle-advisor-btn"),
    closeBtn: $("chat-close-btn"),
    appShell: $("app-shell"),
    storageKeyOpen: "language.advisorOpen",
    defaultOpen: false,
    onOpen: () => {
      syncAdvisorToggleBtn(true);
      loadTutorThreads();
    },
    onClose: () => {
      syncAdvisorToggleBtn(false);
    },
  });
  syncAdvisorToggleBtn(refs.advisorDrawer.isOpen());

  _tutorCtrl = createAdvisorController({
    messagesEl: $("advisor-messages"),
    formEl: $("advisor-form"),
    inputEl: $("advisor-input"),
    sendBtn: $("chat-send-btn"),
    stopBtn: $("chat-cancel-btn"),
    statusEl: $("advisor-status"),
    threadSelectEl: $("chat-thread-select"),
    threadBarEl: $("advisor-thread-bar"),
    newThreadBtn: $("chat-reset-btn"),
    deleteThreadBtn: $("chat-delete-thread-btn"),
    starterPromptsEl: $("advisor-prompts"),
    starterPrompts: TUTOR_STARTER_PROMPTS,
    drawerCtrl: refs.advisorDrawer,
    fenceTag: PROPOSAL_FENCE,
    useThreads: true,
    defaultThreadTitle: "Language Tutor",
    hideThreadBarWhenSingle: false,
    streamUrl: "/api/tutor/stream",
    cancelUrl: "/api/tutor/cancel",
    applyProposalUrl: "/api/tutor/proposals/apply",
    batchApplyUrl: "/api/tutor/proposals/batch-apply",
    dismissUrl: "/api/tutor/proposals/dismiss",
    undoProposalUrl: "/api/tutor/proposals/undo",
    threadsUrl: "/api/tutor/threads",
    getThreadsUrl: () =>
      state.profile?.id
        ? `/api/tutor/threads?profile_id=${encodeURIComponent(state.profile.id)}`
        : "/api/tutor/threads",
    getCreateThreadBody: () => ({
      title: `${state.profile?.name || "Language"} Tutor`,
      ...(state.profile?.id ? { profile_id: state.profile.id } : {}),
    }),
    getRequestBody: ({ message, threadId }) => ({
      message,
      thread_id: threadId,
      active_tab: state.activeTab,
      ...(state.profile?.id ? { profile_id: state.profile.id } : {}),
    }),
    getHeaders: () => getTimezoneHeaders(state.suitePrefs ?? undefined),
    confirmDeleteThread: () =>
      confirmDialog({
        title: "Delete Tutor Thread?",
        message: "This permanently removes this conversation and its proposals.",
        confirmLabel: "Delete",
        danger: true,
      }),
    onThreadsChanged: (nextThreads, activeId) => {
      state.threads = nextThreads;
      state.activeThreadId = activeId;
    },
    renderEmptyState: () => {
      const intro = document.createElement("div");
      intro.className = "chat-msg chat-msg-assistant";
      intro.textContent =
        "Ask for flashcards, a drill from your Accent Trouble Log, or a conversation roleplay.";
      return intro;
    },
    formatToolSummary: (steps, live) => {
      if (live) return `Working (${steps.length} step${steps.length === 1 ? "" : "s"})`;
      const toolNames = Array.from(new Set(steps.map((s) => s.tool || s.label || "tool"))).slice(0, 3);
      return `Ran ${steps.length} tool${steps.length === 1 ? "" : "s"} · ${toolNames.join(", ")}`;
    },
    formatToolStep: (s) => {
      const dur = s.duration ? ` (${Number(s.duration).toFixed(1)}s)` : "";
      return `${s.label || s.tool || "tool"}${dur}`;
    },
    formatProposal: (prop) => ({
      ...prop,
      action: prop.action || /** @type {any} */ (prop).kind || "proposal",
      summary: /** @type {any} */ (prop).applied_summary || prop.summary || "",
    }),
    getApplyBody: (prop, messageId) => ({
      message_id: messageId || "",
      proposal_id: prop.id || "",
      proposal: prop,
    }),
    getBatchApplyBody: (props, messageId) => ({
      message_id: messageId || "",
      proposal_ids: props.map((p) => p.id).filter(Boolean),
    }),
    getDismissBody: (propOrIds, messageId) =>
      Array.isArray(propOrIds)
        ? { message_id: messageId || "", proposal_ids: propOrIds }
        : { message_id: messageId || "", proposal_id: propOrIds?.id || "" },
    onProposalApplied: async (prop, data) => {
      await refreshAfterProposalMutation(didTouchProfile(prop, data) ? "update_profile" : "");
    },
    onProposalUndone: async (prop, data) => {
      await refreshAfterProposalMutation(didTouchProfile(prop, data) ? "update_profile" : "");
    },
    onUnauthorized: () => {
      actions.showAuthGate?.();
    },
  });
}

export async function loadTutorThreads() {
  if (!_tutorCtrl) return;
  await _tutorCtrl.loadThreads();
}

export async function loadTutorMessages(threadId) {
  if (!_tutorCtrl || !threadId) return;
  await _tutorCtrl.selectThread(threadId);
}

export async function sendTutorMessage(rawText) {
  if (!_tutorCtrl) return;
  if (!_tutorCtrl.getThreadId()) {
    await _tutorCtrl.ensureLoaded();
  }
  await _tutorCtrl.send(rawText);
}

export function openAdvisorWithPrompt(prompt) {
  if (!_tutorCtrl) return;
  _tutorCtrl.openWithPrompt(prompt, { autoSend: false, focus: true });
}

export function wireAdvisorEvents() {
  initAdvisorControllers();
}
