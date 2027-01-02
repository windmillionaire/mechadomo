/* Schedule — AI Advisor Split-Pane Adapter (backed by toolbox-ui createAdvisorController) */

import {
  confirmDialog,
  createAdvisorController,
  getTimezoneHeaders,
  initAdvisorDrawer,
  initPaneResizer,
} from "toolbox-ui";
import { $, formatMins, formatShortDay } from "./dom.js";
import { PROPOSAL_FENCE, STORAGE_PREFIX, appHooks, loadBoard, runtime, state } from "./state.js";

/** @type {import("toolbox-ui").AdvisorController | null} */
let _controller = null;

const SCHEDULE_STARTER_PROMPTS = [
  { label: "Plan today and tomorrow", prompt: "Plan today and tomorrow" },
  { label: "Rebalance the next 3 days", prompt: "Rebalance the next 3 days" },
  { label: "Fit in downtime without falling behind", prompt: "Fit in downtime without falling behind" },
  {
    label: "Break my biggest task into 20–30 min pieces",
    prompt: "Break my biggest task into 20–30 min pieces",
  },
];

/**
 * Summarize Schedule proposal payloads into concise day-bucket preview bullets.
 * @param {import("toolbox-ui").ProposalEnvelope} prop
 * @returns {string[]}
 */
export function summarizeProposalPreview(prop) {
  const action = prop.action || prop.action_type || "";
  const payload = prop.payload || {};
  /** @type {string[]} */
  const items = [];
  if (action === "add_tasks") {
    for (const t of (payload.tasks || []).slice(0, 6)) {
      items.push(
        `${t.title} (${formatMins(t.est_minutes || 30)}${t.scheduled_date ? ` · ${formatShortDay(t.scheduled_date, state.today)}` : " · Backlog"})`,
      );
    }
  } else if (action === "break_down_task") {
    for (const ch of (payload.chunks || []).slice(0, 6)) {
      items.push(
        `${ch.title} (${formatMins(ch.est_minutes || 30)}${ch.scheduled_date ? ` · ${formatShortDay(ch.scheduled_date, state.today)}` : ""})`,
      );
    }
  } else if (action === "rebalance_days") {
    for (const mv of (payload.moves || []).slice(0, 6)) {
      const target = mv.scheduled_date ? formatShortDay(mv.scheduled_date, state.today) : "Backlog";
      items.push(`${mv.task_title || mv.task_id} to ${target}`);
    }
  } else if (action === "update_day_capacity") {
    for (const d of (payload.days || []).slice(0, 5)) {
      const minsTxt = d.available_mins !== undefined ? formatMins(d.available_mins) : "";
      items.push(
        `${formatShortDay(d.date, state.today)}: ${[minsTxt, d.energy, d.note].filter(Boolean).join(" · ")}`,
      );
    }
  } else if (action === "park_to_backlog") {
    for (const t of (payload.tasks || payload.task_ids || []).slice(0, 6)) {
      items.push(typeof t === "string" ? t : t.task_title || t.title || t.task_id);
    }
  }
  return items;
}

/**
 * Native proposal preview slot rendered directly by renderProposalCard.
 * @param {import("toolbox-ui").ProposalEnvelope} prop
 * @returns {HTMLUListElement | null}
 */
function renderScheduleProposalPreview(prop) {
  const previews = summarizeProposalPreview(prop);
  if (!previews.length) return null;
  const ul = document.createElement("ul");
  ul.className = "proposal-preview-list";
  for (const line of previews) {
    const li = document.createElement("li");
    li.textContent = line;
    ul.append(li);
  }
  return ul;
}

export function initAdvisor() {
  runtime.advisorDrawer = initAdvisorDrawer({
    layout: $("workspace-layout"),
    pane: $("advisor-pane"),
    scrim: $("advisor-scrim"),
    toggleBtn: $("toggle-advisor-btn"),
    closeBtn: $("chat-close-btn"),
    appShell: $("app-shell"),
    storageKeyOpen: `${STORAGE_PREFIX}advisorOpen`,
    onOpen: () => ensureAdvisorThreadsLoaded(),
  });

  initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    storageKey: `${STORAGE_PREFIX}advisorWidthPx`,
  });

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
    drawerCtrl: runtime.advisorDrawer,
    fenceTag: PROPOSAL_FENCE,
    useThreads: true,
    defaultThreadTitle: "New planning chat",
    hideThreadBarWhenSingle: false,
    streamUrl: "/api/advisor/stream",
    cancelUrl: "/api/advisor/cancel",
    applyProposalUrl: "/api/advisor/proposals/apply",
    batchApplyUrl: "/api/advisor/proposals/batch-apply",
    dismissUrl: "/api/advisor/proposals/dismiss",
    undoProposalUrl: "/api/advisor/proposals/undo",
    threadsUrl: "/api/advisor/threads",
    getThreadMessagesUrl: (id) => `/api/advisor/threads/${encodeURIComponent(id)}`,
    getCreateThreadBody: () => ({ title: "New planning chat" }),
    getHeaders: () => getTimezoneHeaders(state.suitePrefs),
    getRequestBody: ({ message, threadId }) => ({
      message,
      thread_id: threadId,
      active_tab: state.activeTab,
    }),
    formatProposal: (prop) => ({
      ...prop,
      action: prop.action || prop.action_type || "update",
    }),
    renderProposalPreview: renderScheduleProposalPreview,
    starterPrompts: SCHEDULE_STARTER_PROMPTS,
    renderEmptyState: () => {
      const empty = document.createElement("div");
      empty.className = "muted tiny";
      empty.textContent =
        "List tasks, constraints, or delays to draft schedule updates you can review and apply.";
      return empty;
    },
    confirmDeleteThread: () =>
      confirmDialog({
        title: "Delete chat thread?",
        message: "This removes the conversation history (your schedule tasks are untouched).",
        confirmLabel: "Delete",
        danger: true,
      }),
    onDataChanged: async () => {
      await loadBoard({ silent: true });
    },
    onUnauthorized: () => {
      appHooks.showAuthGate?.();
    },
    onThreadsChanged: (threads, activeId) => {
      state.advisorThreads = threads;
      state.activeThreadId = activeId;
    },
    onEvent: (evType) => {
      if (evType === "done" || evType === "error") {
        state.activeThreadMessages = _controller?.getMessages() || [];
      }
    },
  });
}

export async function ensureAdvisorThreadsLoaded() {
  if (!_controller) return;
  await _controller.ensureLoaded();
  state.activeThreadMessages = _controller.getMessages();
}

export async function loadAdvisorThread(threadId) {
  if (!_controller || !threadId) return;
  await _controller.selectThread(threadId);
  state.activeThreadMessages = _controller.getMessages();
}

export function renderAdvisorPromptChips() {
  _controller?.refreshPrompts();
}

export async function openAdvisorWithPrompt(promptText) {
  if (!_controller) return;
  await _controller.openWithPrompt(promptText, { autoSend: true });
}

export async function sendAdvisorMessage(rawMessage) {
  if (!_controller) return;
  const text = String(rawMessage ?? $("advisor-input")?.value ?? "").trim();
  if (!text || _controller.isStreaming()) return;
  if (!_controller.getThreadId()) {
    await _controller.ensureLoaded();
  }
  state.advisorRunning = true;
  try {
    await _controller.send(text);
  } finally {
    state.advisorRunning = _controller.isStreaming();
    state.activeThreadMessages = _controller.getMessages();
  }
}
