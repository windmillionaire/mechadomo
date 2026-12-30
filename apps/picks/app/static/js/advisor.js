/* Picks — AI Curator Split-Pane Adapter (backed by toolbox-ui createAdvisorController) */

import {
  confirmDialog,
  createAdvisorController,
  disableAutofill,
  initAdvisorDrawer,
  initPaneResizer,
} from "toolbox-ui";
import { refreshAllData } from "./api.js";
import { $ } from "./dom.js";
import { LS, PROPOSAL_FENCE, appHooks, state } from "./state.js";

/** @type {import("toolbox-ui").AdvisorDrawerController | null} */
let _advisorDrawer = null;
/** @type {import("toolbox-ui").AdvisorController | null} */
let _controller = null;

export function isAdvisorOpen() {
  return Boolean(_advisorDrawer?.isOpen());
}

export function initAdvisor() {
  initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    cssVar: "--advisor-width",
    storageKey: LS.advisorWidth,
    minPx: 340,
    maxRatio: 0.72,
    minMainPx: 360,
  });

  _advisorDrawer = initAdvisorDrawer({
    layout: $("workspace-layout"),
    pane: $("advisor-pane"),
    scrim: $("advisor-scrim"),
    toggleBtn: $("toggle-advisor-btn"),
    closeBtn: $("chat-close-btn"),
    appShell: $("app-shell"),
    storageKeyOpen: LS.advisorOpen,
    breakpointPx: 960,
    onOpen: () => {
      $("toggle-advisor-btn")?.setAttribute("aria-label", "Close AI Curator");
      ensureAdvisorLoaded();
    },
    onClose: () => {
      $("toggle-advisor-btn")?.setAttribute("aria-label", "Open AI Curator");
    },
  });
  $("toggle-advisor-btn")?.setAttribute(
    "aria-label",
    _advisorDrawer.isOpen() ? "Close AI Curator" : "Open AI Curator",
  );

  disableAutofill($("advisor-input"));

  _controller = createAdvisorController({
    messagesEl: $("advisor-messages"),
    formEl: $("advisor-form"),
    inputEl: $("advisor-input"),
    sendBtn: $("advisor-send-btn"),
    stopBtn: $("advisor-cancel-btn"),
    threadSelectEl: $("chat-thread-select"),
    threadBarEl: $("advisor-thread-bar"),
    newThreadBtn: $("chat-reset-btn"),
    deleteThreadBtn: $("chat-delete-thread-btn"),
    starterPromptsEl: $("advisor-prompts"),
    drawerCtrl: _advisorDrawer,
    fenceTag: PROPOSAL_FENCE,
    useThreads: true,
    defaultThreadTitle: "Curator Chat",
    hideThreadBarWhenSingle: true,
    streamUrl: "/api/advisor/stream",
    cancelUrl: "/api/advisor/cancel",
    applyProposalUrl: "/api/advisor/proposals/apply",
    batchApplyUrl: "/api/advisor/proposals/batch-apply",
    dismissUrl: "/api/advisor/proposals/dismiss",
    undoProposalUrl: "/api/advisor/proposals/undo",
    threadsUrl: "/api/advisor/threads",
    getCreateThreadBody: () => ({ medium: state.medium, title: "Curator Chat" }),
    getRequestBody: ({ message, threadId }) => ({
      message,
      thread_id: threadId,
      medium: state.medium,
      trail_id: state.activeTrail?.id || "",
      active_tab: state.tab,
    }),
    starterPrompts: () =>
      state.medium === "book"
        ? [
            "Find blind spots in my book taste",
            "Recommend 3 short novels under 220 pages",
            "Compare my favorite crime authors",
          ]
        : [
            "Plan a 3-film weekend marathon",
            "Recommend great non-English thrillers",
            "What patterns unite my Great movies?",
          ],
    renderEmptyState: () => {
      const empty = document.createElement("p");
      empty.className = "muted tiny";
      empty.textContent =
        "Ask the AI Curator to compare picks, analyze your ratings, or craft a themed reading/watch run.";
      return empty;
    },
    formatToolSummary: (steps) => {
      const toolNames = Array.from(new Set(steps.map((s) => s.tool || s.label || "tool"))).slice(0, 3);
      return `Ran ${steps.length} tool${steps.length === 1 ? "" : "s"} · ${toolNames.join(", ")}`;
    },
    confirmDeleteThread: () =>
      confirmDialog({
        title: "Delete thread",
        message: "Delete this Curator conversation?",
        confirmLabel: "Delete",
        danger: true,
      }),
    canUndoProposal: (prop) => prop.action === "save_want" || prop.action === "log_consumed",
    onProposalApplied: async (_prop, data) => {
      if (data?.action === "start_trail") {
        appHooks.setActiveTab?.("explore");
        appHooks.startExploration?.({
          query: data.payload?.query || "",
          genre: data.payload?.genre || "",
        });
        return true;
      }
      return false;
    },
    onDataChanged: async (_hints, data) => {
      await refreshAllData();
      const batchTrail = Array.isArray(data?.applied)
        ? data.applied.find((item) => item?.action === "start_trail")
        : null;
      if (batchTrail) {
        appHooks.setActiveTab?.("explore");
        appHooks.startExploration?.({
          query: batchTrail.payload?.query || "",
          genre: batchTrail.payload?.genre || "",
        });
      }
    },
    onUnauthorized: () => {
      appHooks.showAuthGate?.();
    },
    onThreadsChanged: (threads, activeId) => {
      state.advisorThreads = threads;
      state.advisorThreadId = activeId;
    },
    onEvent: (evType) => {
      if (evType === "done" || evType === "error") {
        state.advisorMessages = _controller?.getMessages() || [];
      }
    },
  });
}

export async function ensureAdvisorLoaded() {
  if (!_controller) return;
  try {
    await _controller.ensureLoaded();
    state.advisorMessages = _controller.getMessages();
  } catch {
    // ignore initial load error
  }
}

export async function loadAdvisorThread(threadId) {
  if (!_controller || !threadId) return;
  await _controller.selectThread(threadId);
  state.advisorMessages = _controller.getMessages();
}

export function renderAdvisorPrompts() {
  _controller?.refreshPrompts();
}

export async function sendAdvisorMessage(rawText) {
  if (!_controller) return;
  const text = String(rawText ?? $("advisor-input")?.value ?? "").trim();
  if (!text || _controller.isStreaming()) return;
  if (!_controller.getThreadId()) {
    await _controller.ensureLoaded();
  }
  state.advisorStreaming = true;
  try {
    await _controller.send(text);
  } finally {
    state.advisorStreaming = _controller.isStreaming();
    state.advisorMessages = _controller.getMessages();
  }
}

export function wireAdvisorEvents() {
  // Thread switcher, cancel, and composer submit are wired by createAdvisorController.
}
