/* Picks — AI Curator Split-Pane Advisor, SSE Streaming (via toolbox-ui readSSEStream) & 10s Proposal Undo */

import {
  confirmDialog,
  disableAutofill,
  initAdvisorDrawer,
  initChatAutoScroll,
  initChatComposer,
  initPaneResizer,
  readSSEStream,
  renderLiveActivity,
  renderMarkdown,
  renderProposalBatchBar,
  renderProposalCard,
  renderTurnFooter,
  sanitizeStreamingProposals,
  showToast,
  syncPendingProposalPlaceholder,
} from "toolbox-ui";
import { apiJson, refreshAllData } from "./api.js";
import { $ } from "./dom.js";
import { LS, PROPOSAL_FENCE, appHooks, state } from "./state.js";

let _advisorThreadsInFlight = null;
let _advisorDrawer = null;
let _chatAutoScroll = null;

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
      $("toggle-advisor-btn").setAttribute("aria-label", "Close AI Curator");
      ensureAdvisorLoaded();
    },
    onClose: () => {
      $("toggle-advisor-btn").setAttribute("aria-label", "Open AI Curator");
    },
  });
  $("toggle-advisor-btn").setAttribute(
    "aria-label",
    _advisorDrawer.isOpen() ? "Close AI Curator" : "Open AI Curator",
  );

  _chatAutoScroll = initChatAutoScroll($("advisor-messages"));

  initChatComposer({
    textarea: $("advisor-input"),
    form: $("advisor-form"),
    onSubmit: (val) => sendAdvisorMessage(val),
  });
  disableAutofill($("advisor-input"));
}

export async function ensureAdvisorLoaded() {
  if (_advisorThreadsInFlight) return _advisorThreadsInFlight;
  _advisorThreadsInFlight = (async () => {
    try {
      const data = await apiJson("/api/advisor/threads");
      state.advisorThreads = data.threads || [];
      if (!state.advisorThreads.length) {
        const created = await apiJson("/api/advisor/threads", {
          method: "POST",
          body: JSON.stringify({ medium: state.medium, title: "Curator Chat" }),
        });
        state.advisorThreads = [created.thread];
      }
      if (!state.advisorThreadId || !state.advisorThreads.some((t) => t.id === state.advisorThreadId)) {
        state.advisorThreadId = state.advisorThreads[0].id;
      }
      renderAdvisorThreads();
      await loadAdvisorThread(state.advisorThreadId);
    } catch {
      // ignore initial load error
    } finally {
      _advisorThreadsInFlight = null;
    }
  })();
  return _advisorThreadsInFlight;
}

export function renderAdvisorThreads() {
  const bar = $("advisor-thread-bar");
  const sel = $("chat-thread-select");
  const delBtn = $("chat-delete-thread-btn");
  sel.replaceChildren();
  for (const t of state.advisorThreads) {
    const opt = document.createElement("option");
    opt.value = t.id;
    opt.textContent = t.title;
    if (t.id === state.advisorThreadId) opt.selected = true;
    sel.append(opt);
  }
  bar.hidden = state.advisorThreads.length <= 1;
  delBtn.hidden = state.advisorThreads.length <= 1;
}

export async function loadAdvisorThread(threadId) {
  const data = await apiJson(`/api/advisor/threads/${encodeURIComponent(threadId)}`);
  state.advisorThreadId = threadId;
  state.advisorMessages = data.thread.messages || [];
  renderAdvisorMessages();
  renderAdvisorPrompts();
}

export function renderAdvisorPrompts() {
  const wrap = $("advisor-prompts");
  wrap.replaceChildren();
  const isBook = state.medium === "book";
  const prompts = isBook
    ? [
        "Find blind spots in my book taste",
        "Recommend 3 short novels under 220 pages",
        "Compare my favorite crime authors",
      ]
    : [
        "Plan a 3-film weekend marathon",
        "Recommend great non-English thrillers",
        "What patterns unite my Great movies?",
      ];
  for (const text of prompts) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip";
    const span = document.createElement("span");
    span.textContent = text;
    btn.append(span);
    btn.addEventListener("click", () => {
      $("advisor-input").value = text;
      sendAdvisorMessage(text);
    });
    wrap.append(btn);
  }
}

function buildToolTraceDetails(steps) {
  if (!Array.isArray(steps) || steps.length === 0) return null;
  const details = document.createElement("details");
  details.className = "tb-tool-trace";
  const summary = document.createElement("summary");
  const toolNames = Array.from(new Set(steps.map((s) => s.tool || s.label || "tool"))).slice(0, 3);
  const sumSpan = document.createElement("span");
  sumSpan.textContent = `Ran ${steps.length} tool${steps.length === 1 ? "" : "s"} · ${toolNames.join(", ")}`;
  summary.append(sumSpan);

  const body = document.createElement("div");
  body.className = "tb-tool-body";
  for (const s of steps) {
    const line = document.createElement("code");
    const dur = s.duration ? ` (${Number(s.duration).toFixed(1)}s)` : "";
    line.textContent = `${s.label || s.tool || "tool"}${dur}`;
    body.append(line);
  }
  details.append(summary, body);
  return details;
}

function renderProposalGroup(container, proposals, malformedBlocks = []) {
  if (!container) return;
  const validProps = Array.isArray(proposals) ? proposals : [];
  const cardEntries = [];
  let batchBar = null;

  const updateBatchVisibility = () => {
    if (!batchBar) return;
    const pendingLeft = cardEntries.filter((e) => (e.prop.status || "pending") === "pending").length;
    batchBar.hidden = pendingLeft < 2;
  };

  const applyOneProposal = async (prop) => {
    const res = await apiJson("/api/advisor/apply-proposal", {
      method: "POST",
      body: JSON.stringify({
        proposal_id: prop.id || "",
        id: prop.id || "",
        title: prop.title || "",
        action: prop.action,
        summary: prop.summary || "",
        payload: prop.payload || {},
      }),
    });
    if (res.proposal) Object.assign(prop, res.proposal);
    else prop.status = "applied";
    updateBatchVisibility();
    if (res.action === "start_trail") {
      appHooks.setActiveTab?.("explore");
      appHooks.startExploration?.({
        query: res.payload?.query || "",
        genre: res.payload?.genre || "",
      });
    } else {
      await refreshAllData();
      showToast(res.summary || `Applied "${prop.title || prop.action}".`, { tone: "ok" });
    }
  };

  const dismissOneProposal = async (prop) => {
    if (prop.id) {
      await apiJson("/api/advisor/proposals/dismiss", {
        method: "POST",
        body: JSON.stringify({ proposal_id: prop.id }),
      }).catch(() => undefined);
    }
    prop.status = "dismissed";
    updateBatchVisibility();
  };

  const undoOneProposal = async (prop) => {
    if (!prop.id) throw new Error("Missing proposal id for undo.");
    const res = await apiJson(`/api/advisor/proposals/${encodeURIComponent(prop.id)}/undo`, {
      method: "POST",
      body: JSON.stringify({}),
    });
    if (res.proposal) Object.assign(prop, res.proposal);
    else prop.status = "undone";
    await refreshAllData();
    showToast(res.summary || `Undid "${prop.title || prop.action}".`, { tone: "accent" });
  };

  const pendingItems = validProps.filter((p) => (p.status || "pending") === "pending");
  if (pendingItems.length >= 2) {
    batchBar = renderProposalBatchBar(pendingItems.length, {
      onApplyAll: async () => {
        const toApply = cardEntries.filter((e) => (e.prop.status || "pending") === "pending");
        if (!toApply.length) return;
        try {
          const res = await apiJson("/api/advisor/proposals/batch-apply", {
            method: "POST",
            body: JSON.stringify({
              proposal_ids: toApply.map((e) => e.prop.id).filter(Boolean),
              proposals: toApply.map((e) => e.prop),
            }),
          });
          const byId = new Map((res.applied || []).map((p) => [p.id, p]));
          const failedIds = new Set((res.failed || []).map((p) => p?.id).filter(Boolean));
          let launchTrail = null;
          for (const entry of toApply) {
            const updated = byId.get(entry.prop.id);
            if (updated) {
              Object.assign(entry.prop, updated);
              entry.card.setProposalState("applied");
              if (updated.action === "start_trail") launchTrail = updated.payload || {};
            } else if (failedIds.has(entry.prop.id)) {
              entry.prop.status = "failed";
              entry.card.setProposalState("failed");
            }
          }
          updateBatchVisibility();
          await refreshAllData();
          if (launchTrail) {
            appHooks.setActiveTab?.("explore");
            appHooks.startExploration?.({ query: launchTrail.query || "", genre: launchTrail.genre || "" });
          }
          const appliedCount = res.count || byId.size;
          if (failedIds.size > 0) {
            showToast(`Applied ${appliedCount}, ${failedIds.size} failed.`, { tone: "warm" });
          } else {
            showToast(`Applied ${appliedCount} proposals.`, { tone: "ok" });
          }
        } catch (err) {
          showToast(err.message || "Could not apply all proposals.", { tone: "danger" });
        }
      },
      onDismissAll: async () => {
        const toDismiss = cardEntries.filter((e) => (e.prop.status || "pending") === "pending");
        if (!toDismiss.length) return;
        const ids = toDismiss.map((e) => e.prop.id).filter(Boolean);
        if (ids.length) {
          await apiJson("/api/advisor/proposals/dismiss", {
            method: "POST",
            body: JSON.stringify({ proposal_ids: ids }),
          }).catch(() => undefined);
        }
        for (const entry of toDismiss) {
          entry.prop.status = "dismissed";
          entry.card.setProposalState("dismissed");
        }
        updateBatchVisibility();
      },
    });
    container.append(batchBar);
  }

  for (const prop of validProps) {
    const canUndo = prop.action === "save_want" || prop.action === "log_consumed";
    let undoWindowMs = canUndo ? 10000 : 0;
    if (canUndo && (prop.status || "pending") === "applied") {
      const expiresAt = prop.meta?.undo_expires_at ? Date.parse(prop.meta.undo_expires_at) : 0;
      undoWindowMs = expiresAt ? Math.max(0, expiresAt - Date.now()) : 0;
    }
    const card = renderProposalCard(prop, {
      onApply: () => applyOneProposal(prop),
      onDismiss: () => dismissOneProposal(prop),
      onUndo: canUndo ? () => undoOneProposal(prop) : null,
      undoWindowMs,
    });
    cardEntries.push({ prop, card });
    container.append(card);
  }

  for (const rawBad of malformedBlocks || []) {
    container.append(
      renderProposalCard({
        state: "malformed",
        title: "Malformed AI proposal (click to inspect)",
        malformedRaw: rawBad,
      }),
    );
  }
}

function getLastUserMessageText() {
  for (let i = state.advisorMessages.length - 1; i >= 0; i -= 1) {
    if (state.advisorMessages[i].role === "user") {
      return state.advisorMessages[i].content || "";
    }
  }
  return "";
}

function buildMessageBubble(msg, { allowRetry = false } = {}) {
  const el = document.createElement("div");
  el.className = `chat-msg ${msg.role === "assistant" ? "chat-msg-assistant" : "chat-msg-user"}`;

  if (msg.role === "assistant" && msg.steps?.length) {
    const trace = buildToolTraceDetails(msg.steps);
    if (trace) el.append(trace);
  }

  const body = document.createElement("div");
  body.className = msg.role === "assistant" ? "chat-md" : "chat-body";
  if (msg.role === "assistant") {
    renderMarkdown(body, msg.content || "");
  } else {
    body.textContent = msg.content || "";
  }
  el.append(body);

  if (msg.proposals?.length || msg.malformed_proposals?.length) {
    const stack = document.createElement("div");
    stack.className = "chat-proposals-stack";
    renderProposalGroup(stack, msg.proposals || [], msg.malformed_proposals || []);
    el.append(stack);
  }

  if (msg.role === "assistant") {
    const retryPrompt = allowRetry ? getLastUserMessageText() : "";
    el.append(
      renderTurnFooter({
        text: msg.content || "",
        model: msg.model_used || "",
        onRetry: retryPrompt ? () => sendAdvisorMessage(retryPrompt) : null,
      }),
    );
  }
  return el;
}

export function renderAdvisorMessages() {
  const box = $("advisor-messages");
  box.replaceChildren();
  if (!state.advisorMessages.length) {
    const empty = document.createElement("p");
    empty.className = "muted tiny";
    empty.textContent = "Ask the AI Curator to compare picks, analyze your ratings, or craft a themed reading/watch run.";
    box.append(empty);
    return;
  }
  const lastAssistantIdx = state.advisorMessages.reduce(
    (acc, m, idx) => (m.role === "assistant" ? idx : acc),
    -1,
  );
  state.advisorMessages.forEach((msg, idx) => {
    box.append(buildMessageBubble(msg, { allowRetry: idx === lastAssistantIdx }));
  });
  _chatAutoScroll?.reset();
}

export async function sendAdvisorMessage(rawText) {
  const text = String(rawText || "").trim();
  if (!text || state.advisorStreaming) return;
  await ensureAdvisorLoaded();
  if (!state.advisorThreadId) return;

  $("advisor-input").value = "";
  state.advisorStreaming = true;
  $("advisor-send-btn").disabled = true;
  $("advisor-cancel-btn").hidden = false;

  const box = $("advisor-messages");
  if (!state.advisorMessages.length) box.replaceChildren();
  state.advisorMessages.push({ role: "user", content: text });
  box.append(buildMessageBubble({ role: "user", content: text }));

  const liveBubble = document.createElement("div");
  liveBubble.className = "chat-msg chat-msg-assistant";
  const activityEl = document.createElement("div");
  const traceSlot = document.createElement("div");
  const liveBody = document.createElement("div");
  liveBody.className = "chat-md";
  const proposalSlot = document.createElement("div");
  proposalSlot.className = "chat-proposals-stack";
  const footerSlot = document.createElement("div");
  liveBubble.append(activityEl, traceSlot, liveBody, proposalSlot, footerSlot);
  box.append(liveBubble);
  _chatAutoScroll?.reset();

  const startedAt = performance.now();
  let activityCtrl = renderLiveActivity(activityEl, { text: "Thinking...", startedAt, active: true });
  const liveSteps = [];
  let rawAccum = "";
  let lastPaint = 0;
  let paintTimerId = null;

  const cancelPendingPaint = () => {
    if (paintTimerId !== null) {
      window.clearTimeout(paintTimerId);
      paintTimerId = null;
    }
  };

  const paintLive = () => {
    const sanitized = sanitizeStreamingProposals(rawAccum, PROPOSAL_FENCE, { isFinal: false });
    renderMarkdown(liveBody, sanitized.text);
    syncPendingProposalPlaceholder(proposalSlot, sanitized);
    _chatAutoScroll?.scrollToBottom();
  };

  const refreshLiveTrace = () => {
    traceSlot.replaceChildren();
    const trace = buildToolTraceDetails(liveSteps);
    if (trace) traceSlot.append(trace);
  };

  try {
    const res = await fetch(`/api/advisor/threads/${encodeURIComponent(state.advisorThreadId)}/chat`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: text,
        medium: state.medium,
        trail_id: state.activeTrail?.id || "",
        active_tab: state.tab,
      }),
    });
    if (res.status === 401) {
      appHooks.showAuthGate?.();
      return;
    }
    if (!res.ok || !res.body) throw new Error(`Curator failed (${res.status})`);

    await readSSEStream(res, (evName, rawPayload) => {
      const payload = rawPayload && typeof rawPayload === "object" ? rawPayload : {};
      const kind = payload.type || evName;
      if (kind === "text_delta" || kind === "delta") {
        rawAccum += payload.text || "";
        const now = Date.now();
        if (now - lastPaint >= 65) {
          cancelPendingPaint();
          lastPaint = now;
          paintLive();
        } else if (paintTimerId === null) {
          paintTimerId = window.setTimeout(() => {
            paintTimerId = null;
            lastPaint = Date.now();
            paintLive();
          }, 65);
        }
      } else if (kind === "proposal_building") {
        syncPendingProposalPlaceholder(proposalSlot, {
          buildingProposal: Boolean(payload.building),
          pendingCount: payload.count || 1,
          titles: payload.titles || [],
        });
      } else if (kind === "tool_start" || kind === "tool_end" || kind === "step") {
        const step = payload.step || { tool: payload.tool, label: payload.detail || payload.tool };
        const idx = typeof step.index === "number" ? step.index : liveSteps.length;
        liveSteps[idx] = step;
        refreshLiveTrace();
        activityCtrl = renderLiveActivity(activityEl, {
          text: step.label || step.tool || "Working...",
          startedAt,
          active: true,
        });
      } else if (kind === "status" && payload.status === "cancelled") {
        cancelPendingPaint();
        activityCtrl.stop();
        renderLiveActivity(activityEl, { active: false });
        showToast("Cancelled AI Curator turn.", { tone: "warm" });
      } else if (kind === "error") {
        cancelPendingPaint();
        activityCtrl.stop();
        renderLiveActivity(activityEl, { active: false });
        const errP = document.createElement("p");
        errP.className = "error-banner";
        errP.textContent = payload.message || payload.error || "Curator error";
        liveBody.append(errP);
      } else if (kind === "done") {
        cancelPendingPaint();
        activityCtrl.stop();
        renderLiveActivity(activityEl, { active: false });
        const fallbackSanitized = sanitizeStreamingProposals(rawAccum, PROPOSAL_FENCE, { isFinal: true });
        const saved = payload.message || {
          role: "assistant",
          content: payload.clean_text || fallbackSanitized.text,
          proposals: payload.proposals || [],
          steps: payload.steps || liveSteps,
          model_used: payload.model || "",
        };
        const finalText = saved.content || fallbackSanitized.text;
        renderMarkdown(liveBody, finalText);
        proposalSlot.replaceChildren();
        const malformed = Array.isArray(payload.malformed_proposals)
          ? payload.malformed_proposals
          : fallbackSanitized.malformedBlocks;
        renderProposalGroup(proposalSlot, saved.proposals || [], malformed);
        if (saved.steps?.length) {
          traceSlot.replaceChildren();
          const trace = buildToolTraceDetails(saved.steps);
          if (trace) traceSlot.append(trace);
        }
        footerSlot.replaceChildren(
          renderTurnFooter({
            text: finalText,
            model: saved.model_used || payload.model || "",
            onRetry: () => sendAdvisorMessage(text),
          }),
        );
        state.advisorMessages.push(saved);
        const activeThread = state.advisorThreads.find((t) => t.id === state.advisorThreadId);
        if (activeThread && activeThread.title === "Curator Chat") {
          activeThread.title = text.slice(0, 60);
          renderAdvisorThreads();
        }
        _chatAutoScroll?.scrollToBottom();
      }
    });
  } catch (err) {
    cancelPendingPaint();
    activityCtrl.stop();
    renderLiveActivity(activityEl, { active: false });
    const errP = document.createElement("p");
    errP.className = "error-banner";
    errP.textContent = err.message || "Stream interrupted.";
    liveBody.append(errP);
  } finally {
    cancelPendingPaint();
    activityCtrl.stop();
    state.advisorStreaming = false;
    $("advisor-send-btn").disabled = false;
    $("advisor-cancel-btn").hidden = true;
  }
}

export function wireAdvisorEvents() {
  $("chat-reset-btn").addEventListener("click", async () => {
    const created = await apiJson("/api/advisor/threads", {
      method: "POST",
      body: JSON.stringify({ medium: state.medium, title: "Curator Chat" }),
    });
    state.advisorThreads.unshift(created.thread);
    state.advisorThreadId = created.thread.id;
    renderAdvisorThreads();
    await loadAdvisorThread(state.advisorThreadId);
  });
  $("chat-thread-select").addEventListener("change", (e) => loadAdvisorThread(e.target.value));
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.advisorThreadId) return;
    const ok = await confirmDialog({
      title: "Delete thread",
      message: "Delete this Curator conversation?",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    await apiJson(`/api/advisor/threads/${encodeURIComponent(state.advisorThreadId)}`, {
      method: "DELETE",
    });
    state.advisorThreadId = "";
    await ensureAdvisorLoaded();
  });
  $("advisor-cancel-btn").addEventListener("click", () => {
    if (state.advisorThreadId) {
      apiJson(`/api/advisor/threads/${encodeURIComponent(state.advisorThreadId)}/cancel`, {
        method: "POST",
      }).catch(() => undefined);
    }
  });
}
