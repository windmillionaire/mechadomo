/* Decisions — AI Adviser Split-Pane, Proposals & Zero-Leak SSE Streaming */

import {
  confirmDialog,
  createAdvisorController,
  disableAutofill,
  focusIfFinePointer,
  initAdvisorDrawer,
  initPaneResizer,
  showToast,
} from "toolbox-ui";
import { refreshDecisions, setCurrentBundle } from "./api.js";
import { $, getClientTz } from "./dom.js";
import { appHooks, PROPOSAL_FENCE, runtime, state, STORAGE_PREFIX } from "./state.js";

/** @type {ReturnType<typeof createAdvisorController> | null} */
let _advisorCtrl = null;
let _initialized = false;

/** @param {boolean} open */
function syncAdvisorToggleBtn(open) {
  const advBtn = $("toggle-advisor-btn");
  if (!advBtn) return;
  advBtn.setAttribute("aria-label", open ? "Close AI Adviser" : "Open AI Adviser");
  advBtn.title = open ? "Close AI Adviser (Ctrl/Cmd+. or A)" : "AI Adviser (Ctrl/Cmd+. or A)";
}

/** @param {Record<string, any> | null | undefined} resp */
function extractDecisionBundle(resp) {
  if (!resp || typeof resp !== "object") return null;
  for (const candidate of [resp.result, resp.data, resp]) {
    if (candidate?.decision && candidate?.analysis) {
      return { decision: candidate.decision, analysis: candidate.analysis };
    }
  }
  if (Array.isArray(resp.results)) {
    for (let i = resp.results.length - 1; i >= 0; i -= 1) {
      const item = resp.results[i];
      if (!item?.ok) continue;
      for (const candidate of [item.result, item.data, item]) {
        if (candidate?.decision && candidate?.analysis) {
          return { decision: candidate.decision, analysis: candidate.analysis };
        }
      }
    }
  }
  return null;
}

/** @param {Record<string, any>} prop @returns {string[]} */
export function buildProposalPreviewItems(prop) {
  const action = prop.action || prop.action_type || "";
  const payload = prop.payload || {};
  /** @type {string[]} */
  const previewItems = [];

  if (action === "manage_options" && Array.isArray(payload.add)) {
    for (const item of payload.add) {
      const lbl = typeof item === "string" ? item : item?.title;
      if (lbl) previewItems.push(`+ Option: ${lbl}`);
    }
  } else if (action === "manage_criteria") {
    const crits = state.currentDecision?.criteria || [];
    const critName = (ref) => {
      const id = typeof ref === "string" ? ref : ref?.criterion_id || ref?.id;
      const hit = crits.find((c) => c.id === id);
      return hit?.name || (typeof ref === "string" ? ref : ref?.criterion_name || ref?.current_name || "factor");
    };
    for (const item of Array.isArray(payload.add) ? payload.add : []) {
      const lbl = typeof item === "string" ? item : item?.name;
      if (lbl) previewItems.push(`+ Factor: ${lbl}`);
    }
    for (const item of Array.isArray(payload.update) ? payload.update : []) {
      if (!item || typeof item !== "object") continue;
      const cur = critName(item);
      const bits = [];
      if (item.name && item.name !== cur) bits.push(`rename to ${item.name}`);
      if (item.description) bits.push(`meaning: ${item.description}`);
      if (item.weight != null) bits.push(`weight ${item.weight}/5`);
      if (item.is_dealbreaker != null) bits.push(item.is_dealbreaker ? "dealbreaker" : "not a dealbreaker");
      if (bits.length) previewItems.push(`Update ${cur}: ${bits.join("; ")}`);
    }
    for (const ref of Array.isArray(payload.remove) ? payload.remove : []) {
      previewItems.push(`Remove factor: ${critName(ref)}`);
    }
  } else if (action === "add_parked_thoughts") {
    for (const item of Array.isArray(payload.items) ? payload.items : []) {
      const txt = typeof item === "string" ? item : item?.text;
      if (txt) previewItems.push(`+ Parked: ${txt}`);
    }
  } else if (action === "manage_parked") {
    const parked = state.currentDecision?.parked || [];
    const parkedText = (ref) => {
      const id = typeof ref === "string" ? ref : ref?.parked_id || ref?.id;
      const hit = parked.find((p) => p.id === id);
      return hit?.text || (typeof ref === "string" ? ref : ref?.match_text || ref?.current_text || "parked item");
    };
    for (const item of Array.isArray(payload.add) ? payload.add : []) {
      const txt = typeof item === "string" ? item : item?.text;
      if (txt) previewItems.push(`+ Parked: ${txt}`);
    }
    for (const item of Array.isArray(payload.update) ? payload.update : []) {
      if (item && typeof item === "object" && (item.text || item.kind)) {
        previewItems.push(
          `Update ${parkedText(item)} to ${item.text || parkedText(item)}${item.kind ? ` (${item.kind})` : ""}`,
        );
      }
    }
    for (const ref of Array.isArray(payload.resolve) ? payload.resolve : []) {
      previewItems.push(`Resolve: ${parkedText(ref)}`);
    }
    for (const ref of Array.isArray(payload.reopen) ? payload.reopen : []) {
      previewItems.push(`Reopen: ${parkedText(ref)}`);
    }
    for (const ref of Array.isArray(payload.remove) ? payload.remove : []) {
      previewItems.push(`Remove: ${parkedText(ref)}`);
    }
  } else if (action === "create_decision") {
    for (const o of payload.options || []) {
      const lbl = typeof o === "string" ? o : o?.title;
      if (lbl) previewItems.push(`+ Option: ${lbl}`);
    }
    for (const c of payload.criteria || []) {
      const lbl = typeof c === "string" ? c : c?.name;
      if (lbl) previewItems.push(`+ Factor: ${lbl}`);
    }
  }
  return previewItems;
}

/** @returns {Array<[string, string]>} */
function buildQuickChipTuples() {
  const dec = state.currentDecision;
  if (!dec) {
    return [
      [
        "Which decision first?",
        "Look at my active decisions and pick the single easiest or highest-leverage one to move forward today, with a concrete starter list. Do not ask open-ended questions.",
      ],
      [
        "Review my patterns",
        "Check my past decisions and calibration notes — list 2–3 concrete patterns to keep in mind. Do not ask open-ended questions.",
      ],
    ];
  }
  if (dec.mode === "guided") {
    return [
      [
        "What am I missing?",
        "Look at my current board and point out 1–2 angles, hybrid options, or hidden constraints that aren't on the list yet. If concrete items make sense, include a 1-click proposal.",
      ],
      [
        "Challenge my lean",
        "Steelman the case against my current leading option — what assumption could turn out wrong, and what cheap 15-minute check would test it?",
      ],
      [
        "Draft a low-risk test",
        "Suggest 1–2 small, reversible experiments or staged options I could try before committing fully, in a 1-click proposal.",
      ],
      [
        "Break the tie",
        "Compare my top options directly, name the 1–2 factors that actually separate them, and draft a 1-click commitment or low-risk next step I can react to. Do not ask open-ended questions.",
      ],
    ];
  }
  return [
    [
      "Draft options",
      "Draft 3–4 concrete options (including a lower-risk middle ground) in a 1-click proposal so I can keep, edit, or delete them. Do not ask open-ended questions.",
    ],
    [
      "Draft priorities",
      "Draft 3–5 tailored priorities that separate my options in a 1-click proposal so I can keep, edit, or delete them. Do not ask open-ended questions.",
    ],
    [
      "Draft scores",
      "Draft tentative 1–5 scores for my options and priorities in a 1-click proposal so I can just adjust anything that feels off. Do not ask open-ended questions.",
    ],
    [
      "Break the tie",
      "Compare my top options directly, name the 1–2 factors that actually separate them, and draft a 1-click commitment or low-risk next step I can react to. Do not ask open-ended questions.",
    ],
  ];
}

export function initAdvisorControllers() {
  if (_initialized) return;
  _initialized = true;

  initPaneResizer({
    resizer: $("advisor-resizer"),
    container: $("workspace-layout"),
    cssVar: "--advisor-width",
    storageKey: `${STORAGE_PREFIX}advisorWidthPx`,
    minPx: 340,
    maxRatio: 0.72,
    minMainPx: 360,
  });

  runtime.advisorDrawer = initAdvisorDrawer({
    layout: $("workspace-layout"),
    pane: $("advisor-pane"),
    scrim: $("advisor-scrim"),
    toggleBtn: $("toggle-advisor-btn"),
    closeBtn: $("chat-close-btn"),
    appShell: $("app-shell"),
    storageKeyOpen: `${STORAGE_PREFIX}advisorOpen`,
    breakpointPx: 960,
    onOpen: () => {
      state.advisorOpen = true;
      syncAdvisorToggleBtn(true);
      ensureAdvisorThreadsLoaded();
    },
    onClose: () => {
      state.advisorOpen = false;
      syncAdvisorToggleBtn(false);
    },
  });

  const inputEl = $("advisor-input");
  if (inputEl) disableAutofill(inputEl);

  _advisorCtrl = createAdvisorController({
    messagesEl: $("advisor-messages"),
    formEl: $("advisor-form"),
    inputEl,
    sendBtn: $("advisor-send-btn"),
    stopBtn: $("advisor-cancel-btn"),
    threadSelectEl: $("chat-thread-select"),
    threadBarEl: $("advisor-thread-bar"),
    newThreadBtn: null,
    deleteThreadBtn: $("chat-delete-thread-btn"),
    starterPromptsEl: $("advisor-prompts"),
    contextSubtitleEl: $("advisor-context-subtitle"),
    drawerCtrl: runtime.advisorDrawer,
    fenceTag: PROPOSAL_FENCE,
    useThreads: true,
    defaultThreadTitle: "New chat",
    hideThreadBarWhenSingle: true,
    streamUrl: "/api/advisor/stream",
    cancelUrl: "/api/advisor/cancel",
    applyProposalUrl: "/api/advisor/proposals/apply",
    batchApplyUrl: "/api/advisor/proposals/batch-apply",
    dismissUrl: "/api/advisor/proposals/dismiss",
    undoProposalUrl: "/api/advisor/proposals/undo",
    threadsUrl: "/api/advisor/threads",
    getThreadMessagesUrl: (id) => `/api/advisor/threads/${encodeURIComponent(id)}`,
    getCreateThreadBody: () => ({
      title: "New chat",
      decision_id: state.currentDecision?.id || "",
    }),
    getRequestBody: ({ message, threadId }) => ({
      message,
      thread_id: threadId,
      decision_id: state.currentDecision?.id || "",
      today: state.today,
      active_tab: state.activeTab,
    }),
    getHeaders: () => ({ "X-Timezone": getClientTz() }),
    confirmDeleteThread: () =>
      confirmDialog({
        title: "Delete Thread",
        message: "Delete this AI Adviser conversation?",
        confirmLabel: "Delete",
        danger: true,
      }),
    onThreadsChanged: (nextThreads, activeId) => {
      state.advisorThreads = nextThreads;
      state.activeThreadId = activeId;
    },
    onContextRefresh: () => {
      const dec = state.currentDecision;
      const sub = $("advisor-context-subtitle");
      if (sub) {
        sub.textContent = dec
          ? `Helping with: ${dec.title}`
          : "Drafts starter lists you can keep, edit, or delete";
      }
    },
    starterPrompts: buildQuickChipTuples,
    renderEmptyState: () => {
      const empty = document.createElement("div");
      empty.className = "chat-empty";
      const strong = document.createElement("strong");
      strong.textContent = "Ready when you are.";
      const p = document.createElement("p");
      p.textContent =
        "Tell me what you're deciding and I'll draft concrete starter lists (options, priorities, or scores) in 1-click cards you can keep, edit, or delete — no open-ended questions.";
      empty.append(strong, p);
      return empty;
    },
    formatToolSummary: (steps, live) =>
      live ? "Working..." : `Checked ${steps.length} context step${steps.length === 1 ? "" : "s"}`,
    formatToolStep: (st) => String(st?.label || st?.detail || st?.tool || "Step"),
    formatProposal: (prop) => ({
      ...prop,
      action: prop.action || prop.action_type || "action",
    }),
    renderProposalPreview: (prop, cardState) => {
      if (cardState !== "ready" && cardState !== "pending" && cardState !== "applying" && cardState !== "failed") {
        return null;
      }
      const previewItems = buildProposalPreviewItems(prop);
      if (previewItems.length === 0) return null;
      const ul = document.createElement("ul");
      ul.className = "mini-list";
      for (const txt of previewItems.slice(0, 6)) {
        const li = document.createElement("li");
        li.textContent = txt;
        ul.append(li);
      }
      return ul;
    },
    onProposalApplied: async (_prop, resp) => {
      const bundle = extractDecisionBundle(resp);
      if (bundle) {
        setCurrentBundle(bundle.decision, bundle.analysis);
        appHooks.setActiveTab("work");
        appHooks.renderWorkbench();
        renderAdvisorQuickChips();
        appHooks.syncUrlHash();
      }
    },
    onProposalUndone: async (_prop, resp) => {
      const resData = resp?.result || resp?.data || resp || {};
      if (resData.deleted_decision_id) {
        if (state.currentDecision?.id === resData.deleted_decision_id) {
          state.currentDecision = null;
          state.currentAnalysis = null;
          appHooks.renderWorkbench();
          renderAdvisorQuickChips();
          appHooks.syncUrlHash();
        }
      } else {
        const bundle = extractDecisionBundle(resp);
        if (bundle) {
          setCurrentBundle(bundle.decision, bundle.analysis);
          appHooks.renderWorkbench();
          renderAdvisorQuickChips();
        }
      }
    },
    onDataChanged: async () => {
      await refreshDecisions();
    },
  });

  $("chat-reset-btn")?.addEventListener("click", async () => {
    if (!_advisorCtrl) return;
    if (_advisorCtrl.getMessages().length === 0) {
      focusIfFinePointer($("advisor-input"));
      showToast("Already in a fresh chat.");
      return;
    }
    await _advisorCtrl.createThread();
    focusIfFinePointer($("advisor-input"));
  });
}

export function setAdvisorOpen(open, { persist = true } = {}) {
  state.advisorOpen = Boolean(open);
  if (runtime.advisorDrawer) {
    runtime.advisorDrawer.setOpen(state.advisorOpen, { persist });
  }
  syncAdvisorToggleBtn(state.advisorOpen);
  if (state.advisorOpen) {
    ensureAdvisorThreadsLoaded();
  }
}

export async function ensureAdvisorThreadsLoaded({ force = false } = {}) {
  if (!_advisorCtrl) return;
  await _advisorCtrl.ensureLoaded({ force });
}

export async function loadAdvisorThread(threadId) {
  if (!_advisorCtrl || !threadId) return;
  await _advisorCtrl.selectThread(threadId);
}

export function renderAdvisorQuickChips() {
  _advisorCtrl?.refreshPrompts();
}

export async function openAdvisorWithPrompt(promptText) {
  if (!_advisorCtrl) return;
  await _advisorCtrl.openWithPrompt(promptText, { autoSend: true });
}

export async function sendAdvisorMessage(rawMessage) {
  if (!_advisorCtrl) return;
  if (!_advisorCtrl.getThreadId()) {
    await _advisorCtrl.ensureLoaded();
  }
  await _advisorCtrl.send(rawMessage);
}
