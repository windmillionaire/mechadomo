/* AI Memory Coach drawer controller backed by toolbox-ui createAdvisorController. */

import {
  createAdvisorController,
  initAdvisorDrawer,
  initPaneResizer,
  tbIcon,
} from "toolbox-ui";
import { renderMemoryMarkdown } from "./math.js";
import { $, actions, state } from "./state.js";

/** @type {ReturnType<typeof initAdvisorDrawer> | null} */
let _drawerCtrl = null;
/** @type {ReturnType<typeof createAdvisorController> | null} */
let _controller = null;

function activeDeckLabel() {
  const match = (state.decks || []).find((d) => d.id === state.reviewDeckFilter);
  return match?.name || "All Decks";
}

function syncAdvisorStatus() {
  const statusEl = $("advisor-status");
  if (!statusEl || _controller?.isStreaming?.()) return;
  statusEl.textContent = `Ready · ${activeDeckLabel()} context`;
}

function renderMemoryEmptyState() {
  const wrap = document.createElement("div");
  wrap.className = "coach-empty-state";

  const dueCount = Number(state.dueTotal || 0);
  const deckList = Array.isArray(state.decks) ? state.decks : [];
  const deckCount = deckList.length;
  const needsCare =
    deckCount > 0
      ? deckList.reduce((acc, d) => acc + Number(d.leech_count || 0), 0)
      : Number(state.insights?.counts?.needs_care || 0);
  const activeCount = Number(state.totalCards || state.insights?.counts?.active || 0);

  const welcome = document.createElement("div");
  welcome.className = "coach-welcome-card";

  const head = document.createElement("div");
  head.className = "coach-welcome-head";
  const headLabel = document.createElement("span");
  headLabel.textContent = "Ready to review your decks";
  head.append(tbIcon("robot", "md"), headLabel);

  const copy = document.createElement("p");
  copy.textContent =
    "Ask me to rewrite stubborn leeches, tighten verbose prompts, or draft cloze cards from pasted notes.";

  const ctxRow = document.createElement("div");
  ctxRow.className = "coach-ctx-row";

  const duePill = document.createElement("span");
  duePill.className = dueCount > 0 ? "pill pill-accent num" : "badge num";
  duePill.textContent = dueCount > 0 ? `${dueCount} due today` : "All caught up";
  ctxRow.append(duePill);

  if (needsCare > 0) {
    const warnPill = document.createElement("span");
    warnPill.className = "pill pill-warn num";
    warnPill.textContent = `${needsCare} needs care`;
    ctxRow.append(warnPill);
  }

  const deckBadge = document.createElement("span");
  deckBadge.className = "badge num";
  deckBadge.textContent = `${deckCount} ${deckCount === 1 ? "deck" : "decks"}`;
  ctxRow.append(deckBadge);

  welcome.append(head, copy, ctxRow);

  const starters = document.createElement("div");
  starters.className = "coach-starters";

  const leechDeck =
    deckList.find((d) => Number(d.leech_count || 0) > 0)?.name ||
    (state.allCards || []).find((c) => c.is_leech)?.deck ||
    "";
  const leechSub =
    needsCare > 0
      ? leechDeck
        ? `Rewrite ${leechDeck} (${needsCare} ${needsCare === 1 ? "card" : "cards"} lapsing) so it sticks`
        : `Rewrite ${needsCare} ${needsCare === 1 ? "card" : "cards"} with repeated lapses`
      : "Find and simplify cards that keep slipping";

  const auditSub =
    activeCount > 0
      ? `Check ${activeCount} active ${activeCount === 1 ? "card" : "cards"} for vague or overloaded prompts`
      : "Check your cards for vague or overloaded prompts";

  const items = [
    {
      title: "Fix leech cards",
      subtitle: leechSub,
      prompt:
        "Look at my leech cards in memory_state.json and propose clearer rewrites so they stick.",
    },
    {
      title: "Audit card quality",
      subtitle: auditSub,
      prompt:
        "Audit my recent cards for vague prompts or overloaded facts and propose tighter edits.",
    },
    {
      title: "Build a deck",
      subtitle: "Turn pasted notes into 8 concise basic & cloze cards",
      prompt:
        "Help me turn notes into a concise 8-card cloze and basic deck. Ask what topic I want to study.",
    },
  ];

  for (const item of items) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "coach-starter-btn";
    const copyCol = document.createElement("span");
    copyCol.className = "coach-starter-copy";
    const strong = document.createElement("strong");
    strong.textContent = item.title;
    const sub = document.createElement("span");
    sub.textContent = item.subtitle;
    copyCol.append(strong, sub);
    btn.append(copyCol, tbIcon("chevron-right", "sm"));
    btn.addEventListener("click", () => {
      void _controller?.send?.(item.prompt);
    });
    starters.append(btn);
  }

  wrap.append(welcome, starters);
  return wrap;
}

export function initMemoryAdvisor() {
  if (_controller) return _controller;

  initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    cssVar: "--advisor-width",
    storageKey: "memory_advisor_width_v1",
    minPx: 340,
    maxRatio: 0.65,
    minMainPx: 360,
    defaultWidth: 400,
  });

  _drawerCtrl = initAdvisorDrawer({
    layout: $("workspace-layout"),
    pane: $("advisor-pane"),
    scrim: $("advisor-scrim"),
    toggleBtn: $("advisor-toggle-btn"),
    closeBtn: $("chat-close-btn"),
    appShell: $("app-view"),
    storageKeyOpen: "memory_advisor_open_v1",
    defaultOpen: false,
    onOpen: () => {
      void _controller?.loadThreads?.();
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
    threadBarEl: $("advisor-thread-bar"),
    newThreadBtn: $("chat-reset-btn"),
    deleteThreadBtn: $("chat-delete-thread-btn"),
    starterPromptsEl: $("advisor-prompts"),
    starterPrompts: [],
    renderEmptyState: renderMemoryEmptyState,
    onContextRefresh: syncAdvisorStatus,
    drawerCtrl: _drawerCtrl,
    fenceTag: "memory-proposal",
    useThreads: true,
    defaultThreadTitle: "Memory Coach",
    hideThreadBarWhenSingle: false,
    renderMarkdownFn: renderMemoryMarkdown,
    streamUrl: "/api/advisor/stream",
    cancelUrl: "/api/advisor/cancel",
    applyProposalUrl: "/api/advisor/proposals/apply",
    batchApplyUrl: "/api/advisor/proposals/batch-apply",
    dismissUrl: "/api/advisor/proposals/dismiss",
    undoProposalUrl: "/api/advisor/proposals/undo",
    threadsUrl: "/api/advisor/threads",
    getRequestBody: ({ message, threadId }) => ({
      message,
      thread_id: threadId || "",
      active_tab: state.activeTab,
      active_deck_name:
        state.decks.find((d) => d.id === state.reviewDeckFilter)?.name || "",
    }),
    onProposalApplied: () => {
      void actions.refreshAll?.();
    },
    onProposalUndone: () => {
      void actions.refreshAll?.();
    },
  });
  syncAdvisorStatus();
  return _controller;
}

export function loadAdvisorThreads() {
  return _controller?.loadThreads?.();
}

export function refreshAdvisorContext() {
  _controller?.refreshPrompts?.();
  syncAdvisorStatus();
}
