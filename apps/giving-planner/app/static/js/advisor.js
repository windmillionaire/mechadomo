/* Giving Planner — AI Giving Advisor Split-Pane Adapter (backed by toolbox-ui createAdvisorController) */

import {
  closeDialog,
  createAdvisorController,
  initAdvisorDrawer,
  initPaneResizer,
  tbIcon,
} from "toolbox-ui";
import { tzHeaders } from "./api.js";
import { $, confirmAction, lsGet } from "./dom.js";
import {
  DIRECT_SLATE_QUICK_PROMPT,
  LS_PREFIX,
  PROPS_FENCE,
  QUICK_PROMPTS,
  appHooks,
  mobileMedia,
  state,
} from "./state.js";

/** @type {import("toolbox-ui").AdvisorDrawerController | null} */
let _advisorDrawer = null;
/** @type {import("toolbox-ui").AdvisorController | null} */
let _controller = null;

function renderGivingEmptyState() {
  const empty = document.createElement("div");
  empty.className = "advisor-empty";

  const intro = document.createElement("p");
  intro.className = "muted";
  intro.style.fontSize = "0.86rem";
  intro.textContent =
    "Audit charities using Form 990s, uploaded reports, and external evaluations, or draft grant slates.";

  const hasDaf = state.overview
    ? Boolean(state.overview.has_daf_activity ?? state.overview.kpis?.has_daf_activity ?? true)
    : true;
  const prompts = hasDaf ? QUICK_PROMPTS : [...QUICK_PROMPTS.slice(0, 3), DIRECT_SLATE_QUICK_PROMPT];

  const qp = document.createElement("div");
  qp.className = "quick-prompts";
  for (const p of prompts) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-starter-card";
    const sp = document.createElement("span");
    sp.className = "tb-starter-card-label";
    sp.textContent = p;
    btn.append(sp, tbIcon("chevron-right", "sm"));
    btn.addEventListener("click", () => sendAdvisorMessage(p));
    qp.append(btn);
  }
  empty.append(intro, qp);
  return empty;
}

export function initAdvisorShell() {
  initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    cssVar: "--advisor-width",
    storageKey: `${LS_PREFIX}advisorWidthPx`,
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
    storageKeyOpen: `${LS_PREFIX}advisorOpen`,
    defaultOpen: false,
    onOpen: () => {
      state.advisorOpen = true;
      ensureAdvisorThreadsLoaded();
    },
    onClose: () => {
      state.advisorOpen = false;
    },
  });

  _controller = createAdvisorController({
    messagesEl: $("advisor-messages"),
    formEl: $("advisor-form"),
    inputEl: $("advisor-input"),
    sendBtn: $("chat-send-btn"),
    stopBtn: $("chat-cancel-btn"),
    statusEl: $("advisor-status"),
    threadSelectEl: $("chat-thread-select"),
    threadBarEl: null,
    newThreadBtn: $("chat-new-btn"),
    deleteThreadBtn: $("chat-delete-thread-btn"),
    drawerCtrl: _advisorDrawer,
    fenceTag: PROPS_FENCE,
    useThreads: true,
    defaultThreadTitle: "New Giving Audit",
    hideThreadBarWhenSingle: false,
    streamUrl: "/api/advisor/stream",
    cancelUrl: "/api/advisor/cancel",
    applyProposalUrl: "/api/advisor/proposals/apply",
    batchApplyUrl: "/api/advisor/proposals/batch-apply",
    dismissUrl: "/api/advisor/proposals/dismiss",
    undoProposalUrl: "/api/advisor/proposals/undo",
    threadsUrl: "/api/advisor/threads",
    getThreadMessagesUrl: (id) => `/api/advisor/threads/${encodeURIComponent(id)}`,
    getCreateThreadBody: () => ({ title: "New Giving Audit" }),
    formatThreadOption: (t) => t.title || "Untitled Audit",
    confirmDeleteThread: () =>
      confirmAction({
        title: "Delete Thread",
        message: "Delete this AI Advisor conversation thread?",
        confirmLabel: "Delete",
      }),
    getRequestBody: ({ message, threadId, extraCtx }) => ({
      message,
      thread_id: threadId,
      timeframe: state.timeframe,
      year: state.year ? Number(state.year) : null,
      custom_from: state.customFrom,
      custom_to: state.customTo,
      client_context: {
        active_tab: state.activeTab,
        ...(state.activeTab === "ledger" ? { active_subview: state.ledgerSubview } : {}),
        ...(state.selectedOrgId ? { selected_org_id: state.selectedOrgId } : {}),
        ...extraCtx,
      },
    }),
    getHeaders: () => tzHeaders(),
    formatProposal: (raw) => ({
      ...raw,
      action: raw.action || raw.proposal_type || "action",
    }),
    formatToolSummary: (steps) => {
      const toolNames = Array.from(new Set(steps.map((s) => s.tool || s.label || "tool"))).slice(0, 3);
      return `Ran ${steps.length} research step${steps.length === 1 ? "" : "s"} · ${toolNames.join(", ")}`;
    },
    renderEmptyState: renderGivingEmptyState,
    onDataChanged: async () => {
      await appHooks.refreshAll();
    },
    onUnauthorized: () => {
      appHooks.showAuthGate();
    },
    onThreadsChanged: (threads, activeId) => {
      state.advisorThreads = threads;
      state.activeThreadId = activeId;
    },
    onEvent: (evType) => {
      if (evType === "done" || evType === "error") {
        const statusEl = $("advisor-status");
        if (statusEl) statusEl.textContent = "";
      }
    },
  });
}

export function setAdvisorOpen(open, { persist = true } = {}) {
  state.advisorOpen = Boolean(open);
  if (_advisorDrawer) {
    _advisorDrawer.setOpen(state.advisorOpen, { persist });
  }
  const toggleBtn = $("toggle-advisor-btn");
  if (toggleBtn) {
    toggleBtn.setAttribute("aria-label", state.advisorOpen ? "Close AI Giving Advisor" : "Open AI Giving Advisor");
    toggleBtn.title = `${state.advisorOpen ? "Close" : "Open"} AI Giving Advisor (Ctrl/⌘+. or A)`;
  }
  if (state.advisorOpen) {
    ensureAdvisorThreadsLoaded();
  }
}

export function restoreAdvisorState() {
  const savedOpen = lsGet("advisorOpen", "0");
  const shouldOpen = !mobileMedia.matches && (savedOpen === "1" || savedOpen === "true");
  setAdvisorOpen(shouldOpen, { persist: false });
}

export async function ensureAdvisorThreadsLoaded() {
  if (!_controller) return;
  await _controller.ensureLoaded();
}

export async function loadActiveThread() {
  if (!_controller || !state.activeThreadId) return;
  await _controller.selectThread(state.activeThreadId);
}

export async function openAdvisorWithPrompt(promptText, extraCtx = {}) {
  const orgModal = $("org-modal");
  if (orgModal?.open) closeDialog(orgModal);
  setAdvisorOpen(true);
  if (!_controller) return;
  await _controller.openWithPrompt(promptText, { autoSend: true, extraCtx });
}

export function promptOrgAiAudit(org) {
  const prompt = `Please conduct a thorough effectiveness audit of **${org.name}** (org_id: \`${org.id}\`${org.ein_formatted ? `, EIN ${org.ein_formatted}` : ""}). Check its Form 990 financials & reserve runway, research independent evaluations (GiveWell, Giving What We Can, Charity Navigator, recent news/annual reports), compare it against 2–3 high-leverage alternatives in the same cause area, and emit a \`giving-proposal\` to save the 5-axis scorecard and verdict (plus any candidate alternatives if warranted).`;
  openAdvisorWithPrompt(prompt, { selected_org_id: org.id });
}

export async function sendAdvisorMessage(messageText, extraCtx = {}) {
  if (!_controller) return;
  const text = String(messageText ?? $("advisor-input")?.value ?? "").trim();
  if (!text || _controller.isStreaming()) return;
  if (!_controller.getThreadId()) {
    await _controller.ensureLoaded();
  }
  state.streaming = true;
  try {
    await _controller.send(text, extraCtx);
  } finally {
    state.streaming = _controller.isStreaming();
  }
}

export function wireAdvisorEvents() {
  // Thread switcher, cancel, and composer submit are wired by createAdvisorController.
}
