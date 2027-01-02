/* Radar — AI Scout Split-Pane Adapter (backed by toolbox-ui createAdvisorController) */

import {
  createAdvisorController,
  focusIfFinePointer,
  initAdvisorDrawer,
  initPaneResizer,
  renderMarkdown,
  renderProposalCard,
  safeHttpUrl,
  tbIcon,
} from "toolbox-ui";
import { localTodayIso } from "./dates.js";
import { $ } from "./dom.js";
import { LS, PROPOSAL_FENCE, appHooks, state } from "./state.js";

/** @type {import("toolbox-ui").AdvisorDrawerController | null} */
let _advisorDrawer = null;
/** @type {import("toolbox-ui").AdvisorController | null} */
let _controller = null;

/**
 * Render Google Places / OSM verification pill and sanitized Google Maps link inside a proposal card.
 * @param {import("toolbox-ui").ProposalEnvelope & { verification?: Record<string, any> }} prop
 * @returns {HTMLDivElement | null}
 */
function renderVerificationPreview(prop) {
  if (!prop?.verification) return null;
  const vRow = document.createElement("div");
  vRow.className = "proposal-verify-row";

  const vPill = document.createElement("span");
  if (prop.verification.business_status === "permanently_closed") {
    vPill.className = "badge pill-danger";
    vPill.textContent = "Permanently Closed";
  } else if (prop.verification.verified) {
    vPill.className = "badge pill-ok";
    vPill.textContent =
      prop.verification.source === "google_places" ? "Google Places Verified" : "OSM Verified";
  } else {
    vPill.className = "badge pill-warn";
    vPill.textContent = "Unverified";
  }
  vRow.append(vPill);

  const mapsUrl = safeHttpUrl(prop.verification.google_maps_url);
  if (mapsUrl) {
    const a = document.createElement("a");
    a.className = "inline-icon-link";
    a.href = mapsUrl;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    const sp = document.createElement("span");
    sp.textContent = "Google Maps";
    a.append(sp, tbIcon("external", "sm"));
    vRow.append(a);
  }
  return vRow;
}

function renderRadarEmptyState() {
  const empty = document.createElement("p");
  empty.className = "muted tiny";
  empty.textContent =
    "Ask what's near a neighborhood, what's coming up, or for recommendations.";
  return empty;
}

export function isAdvisorOpen() {
  return Boolean(_advisorDrawer?.isOpen());
}

export function initAdvisor() {
  initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    cssVar: "--advisor-width",
    storageKey: LS.advisorWidth,
    onResize: () => {
      appHooks.invalidateLeafletMap();
    },
  });

  _advisorDrawer = initAdvisorDrawer({
    layout: $("workspace-layout"),
    pane: $("advisor-pane"),
    scrim: $("advisor-scrim"),
    toggleBtn: $("toggle-advisor-btn"),
    closeBtn: $("chat-close-btn"),
    appShell: $("app-shell"),
    storageKeyOpen: LS.advisorOpen,
    onOpen: () => {
      ensureAdvisorLoaded();
      requestAnimationFrame(() => appHooks.invalidateLeafletMap());
    },
    onClose: () => {
      requestAnimationFrame(() => appHooks.invalidateLeafletMap());
    },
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
    drawerCtrl: _advisorDrawer,
    fenceTag: PROPOSAL_FENCE,
    useThreads: true,
    defaultThreadTitle: "AI Scout",
    hideThreadBarWhenSingle: false,
    streamUrl: "/api/advisor/stream",
    cancelUrl: "/api/advisor/cancel",
    applyProposalUrl: "/api/advisor/proposals/apply",
    batchApplyUrl: "/api/advisor/proposals/batch-apply",
    dismissUrl: "/api/advisor/proposals/dismiss",
    undoProposalUrl: "/api/advisor/proposals/undo",
    threadsUrl: "/api/advisor/threads",
    getCreateThreadBody: () => ({ title: "AI Scout" }),
    getRequestBody: ({ message, threadId }) => ({
      message,
      thread_id: threadId,
      active_tab: `${state.tab}:${state.mode}`,
      today: localTodayIso(),
    }),
    starterPrompts: () => {
      const home = state.preferences?.home_area || state.preferences?.home_city || "";
      return home
        ? [
            `What's on my list near ${home}?`,
            "What's going on next month?",
            `Scout dinner spots in ${home}`,
          ]
        : [
            "What's on my list nearby?",
            "What's going on next month?",
            "Scout dinner spots around town",
          ];
    },
    renderEmptyState: renderRadarEmptyState,
    canUndoProposal: (prop) => prop.action !== "run_discover",
    renderProposalPreview: renderVerificationPreview,
    onProposalApplied: async (_prop, data) => {
      if (data?.action === "run_discover") {
        const pl = data.payload || {};
        appHooks.setMode(pl.kind === "event" ? "event" : "place");
        const input = $("discover-query-input");
        if (input) input.value = pl.query || "";
        const loc = pl.location || [pl.neighborhood, pl.area, pl.city].filter(Boolean).join(", ");
        if (loc) appHooks.selectDiscoverLocation(loc);
        appHooks.setActiveTab("discover");
        appHooks.runDiscover();
        return true;
      }
      return false;
    },
    onDataChanged: async () => {
      await appHooks.refreshAllData();
    },
    onUnauthorized: () => {
      appHooks.showAuthGate();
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

export function renderAdvisorStarterPrompts() {
  _controller?.refreshPrompts();
}

export async function ensureAdvisorLoaded() {
  if (!_controller) return;
  await _controller.ensureLoaded();
  state.advisorMessages = _controller.getMessages();
}

export async function loadThreadMessages(threadId) {
  if (!_controller || !threadId) return;
  await _controller.selectThread(threadId);
  state.advisorMessages = _controller.getMessages();
}

export function renderAdvisorMessages() {
  const box = $("advisor-messages");
  if (!box) return;
  box.replaceChildren();
  if (!state.advisorMessages.length) {
    box.append(renderRadarEmptyState());
    return;
  }
  for (const msg of state.advisorMessages) {
    const bubble = document.createElement("div");
    bubble.className = `chat-msg ${msg.role === "assistant" ? "chat-msg-assistant" : "chat-msg-user"}`;
    const body = document.createElement("div");
    body.className = "chat-body";
    if (msg.role === "assistant") {
      renderMarkdown(body, msg.content || "");
    } else {
      body.textContent = msg.content || "";
    }
    bubble.append(body);
    if (msg.proposals?.length) {
      const stack = document.createElement("div");
      stack.className = "chat-proposals";
      for (const prop of msg.proposals) {
        stack.append(
          renderProposalCard(prop, {
            renderPreview: renderVerificationPreview,
            canUndo: (p) => p.action !== "run_discover",
          }),
        );
      }
      bubble.append(stack);
    }
    box.append(bubble);
  }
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
  $("chat-reset-btn")?.addEventListener("click", () => {
    focusIfFinePointer($("advisor-input"));
  });
}
