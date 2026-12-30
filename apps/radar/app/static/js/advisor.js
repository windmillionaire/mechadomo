/* Radar — AI Scout Drawer, SSE Streaming (via toolbox-ui readSSEStream) & Verified Proposals */

import {
  focusIfFinePointer,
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
  safeHttpUrl,
  sanitizeStreamingProposals,
  showToast,
  syncPendingProposalPlaceholder,
  tbIcon,
} from "toolbox-ui";
import { apiJson } from "./api.js";
import { localTodayIso } from "./dates.js";
import { $ } from "./dom.js";
import { LS, PROPOSAL_FENCE, appHooks, state } from "./state.js";

let _advisorDrawer = null;
let _chatAutoScroll = null;
let _advisorThreadsInFlight = null;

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

  _chatAutoScroll = initChatAutoScroll($("advisor-messages"));
  initChatComposer({
    form: $("advisor-form"),
    textarea: $("advisor-input"),
  });
}

export function renderAdvisorStarterPrompts() {
  const wrap = $("advisor-prompts");
  wrap.replaceChildren();
  const home = state.preferences?.home_area || state.preferences?.home_city || "Brooklyn";
  const prompts = [
    `I'm in ${home} right now — what on my list should I check out?`,
    "What's going on next month?",
    `What are some good Jamaican restaurants in ${home}?`,
  ];
  for (const p of prompts) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip";
    const sp = document.createElement("span");
    sp.textContent = p;
    btn.append(sp);
    btn.addEventListener("click", () => sendAdvisorMessage(p));
    wrap.append(btn);
  }
}

export async function ensureAdvisorLoaded() {
  if (state.advisorThreadId && state.advisorThreads.length) return;
  if (_advisorThreadsInFlight) return _advisorThreadsInFlight;
  _advisorThreadsInFlight = (async () => {
    try {
      const res = await apiJson("/api/advisor/threads");
      state.advisorThreads = res.threads || [];
      if (!state.advisorThreads.length) {
        const created = await apiJson("/api/advisor/threads", {
          method: "POST",
          body: JSON.stringify({ title: "AI Scout" }),
        });
        state.advisorThreads = [created.thread];
      }
      state.advisorThreadId = state.advisorThreads[0].id;
      renderThreadSelect();
      await loadThreadMessages(state.advisorThreadId);
      renderAdvisorStarterPrompts();
    } finally {
      _advisorThreadsInFlight = null;
    }
  })();
  return _advisorThreadsInFlight;
}

export function renderThreadSelect() {
  const bar = $("advisor-thread-bar");
  const sel = $("chat-thread-select");
  const delBtn = $("chat-delete-thread-btn");
  sel.replaceChildren();
  for (const t of state.advisorThreads) {
    const o = document.createElement("option");
    o.value = t.id;
    o.textContent = t.title || "AI Scout";
    sel.append(o);
  }
  sel.value = state.advisorThreadId;
  bar.hidden = state.advisorThreads.length <= 1;
  delBtn.hidden = state.advisorThreads.length <= 1;
}

export async function loadThreadMessages(threadId) {
  const res = await apiJson(`/api/advisor/threads/${encodeURIComponent(threadId)}/messages`);
  state.advisorMessages = res.messages || [];
  renderAdvisorMessages();
}

function buildToolTraceDetails(steps) {
  if (!Array.isArray(steps) || !steps.length) return null;
  const det = document.createElement("details");
  det.className = "tb-tool-trace";
  const sum = document.createElement("summary");
  sum.textContent = `${steps.length} tool step${steps.length === 1 ? "" : "s"}`;
  det.append(sum);
  const body = document.createElement("div");
  body.className = "tb-tool-body";
  for (const s of steps) {
    const row = document.createElement("div");
    row.textContent = typeof s === "string" ? s : s.label || s.name || s.tool || "Step";
    body.append(row);
  }
  det.append(body);
  return det;
}

function renderProposalGroup(container, proposals, malformedBlocks = []) {
  const validProps = Array.isArray(proposals) ? proposals : [];
  const cardEntries = [];
  let batchBar = null;

  const updateBatchVisibility = () => {
    if (!batchBar) return;
    const rem = cardEntries.filter((e) => (e.prop.status || "pending") === "pending").length;
    batchBar.hidden = rem < 2;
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
    if (res.action === "run_discover") {
      const pl = res.payload || {};
      appHooks.setMode(pl.kind === "event" ? "event" : "place");
      $("discover-query-input").value = pl.query || "";
      const loc = pl.location || [pl.neighborhood, pl.area, pl.city].filter(Boolean).join(", ");
      if (loc) appHooks.selectDiscoverLocation(loc);
      appHooks.setActiveTab("discover");
      appHooks.runDiscover();
    } else {
      await appHooks.refreshAllData();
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
    await appHooks.refreshAllData();
    showToast(res.summary || `Undid "${prop.title || prop.action}".`, { tone: "accent" });
  };

  const pendingItems = validProps.filter((p) => (p.status || "pending") === "pending");
  if (pendingItems.length >= 2) {
    batchBar = renderProposalBatchBar(pendingItems.length, {
      onApplyAll: async () => {
        const toApply = cardEntries.filter((e) => (e.prop.status || "pending") === "pending");
        if (!toApply.length) return;
        const res = await apiJson("/api/advisor/proposals/batch-apply", {
          method: "POST",
          body: JSON.stringify({
            proposal_ids: toApply.map((e) => e.prop.id).filter(Boolean),
            proposals: toApply.map((e) => e.prop),
          }),
        });
        const byId = new Map((res.applied || []).map((p) => [p.id, p]));
        for (const entry of toApply) {
          const upd = byId.get(entry.prop.id);
          if (upd) {
            Object.assign(entry.prop, upd);
            entry.card.setProposalState("applied");
          }
        }
        updateBatchVisibility();
        await appHooks.refreshAllData();
        showToast(`Applied ${byId.size} proposal(s).`, { tone: "ok" });
      },
      onDismissAll: async () => {
        const toDismiss = cardEntries.filter((e) => (e.prop.status || "pending") === "pending");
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
    const canUndo = prop.action !== "run_discover";
    let undoWindowMs = canUndo ? 10000 : 0;
    if (canUndo && (prop.status || "pending") === "applied") {
      const exp = prop.meta?.undo_expires_at ? Date.parse(prop.meta.undo_expires_at) : 0;
      undoWindowMs = exp ? Math.max(0, exp - Date.now()) : 0;
    }
    const card = renderProposalCard(prop, {
      onApply: () => applyOneProposal(prop),
      onDismiss: () => dismissOneProposal(prop),
      onUndo: canUndo ? () => undoOneProposal(prop) : null,
      undoWindowMs,
    });
    if (prop.verification) {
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
      card.append(vRow);
    }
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
    if (state.advisorMessages[i].role === "user") return state.advisorMessages[i].content || "";
  }
  return "";
}

function buildMessageBubble(msg, { allowRetry = false } = {}) {
  const el = document.createElement("div");
  el.className = `chat-msg ${msg.role === "assistant" ? "chat-msg-assistant" : "chat-msg-user"}`;

  if (msg.role === "assistant" && msg.tool_trace?.length) {
    const trace = buildToolTraceDetails(msg.tool_trace);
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

  if (msg.proposals?.length) {
    const stack = document.createElement("div");
    stack.className = "chat-proposals-stack";
    renderProposalGroup(stack, msg.proposals, []);
    el.append(stack);
  }

  if (msg.role === "assistant") {
    const retryPrompt = allowRetry ? getLastUserMessageText() : "";
    el.append(
      renderTurnFooter({
        text: msg.content || "",
        model: msg.model || "",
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
    empty.textContent =
      "Ask AI Scout what's near a neighborhood, what's coming up next month, or for taste-matched recommendations.";
    box.append(empty);
    return;
  }
  const lastIdx = state.advisorMessages.reduce((acc, m, idx) => (m.role === "assistant" ? idx : acc), -1);
  state.advisorMessages.forEach((msg, idx) => {
    box.append(buildMessageBubble(msg, { allowRetry: idx === lastIdx }));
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

  const startedAt = typeof performance !== "undefined" ? performance.now() : Date.now();
  let activityCtrl = null;
  let rawAccum = "";
  let donePayload = null;

  try {
    _chatAutoScroll?.scrollToBottom(true);
    activityCtrl = renderLiveActivity(activityEl, {
      text: "Scouting your radar...",
      startedAt,
      active: true,
    });

    const res = await fetch("/api/advisor/stream", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: text,
        thread_id: state.advisorThreadId,
        active_tab: `${state.tab}:${state.mode}`,
        today: localTodayIso(),
      }),
    });
    if (!res.ok || !res.body) {
      throw new Error(`AI Scout failed (${res.status})`);
    }

    let streamError = null;
    await readSSEStream(res, (evType, ev) => {
      if (!ev || typeof ev !== "object") return;
      const type = ev.type || evType;
      if (type === "status") {
        activityCtrl?.stop?.();
        activityCtrl = renderLiveActivity(activityEl, {
          text: ev.message || "Working...",
          startedAt,
          active: true,
        });
      } else if (type === "text_delta" || type === "text" || type === "delta") {
        rawAccum += ev.text || "";
        const san = sanitizeStreamingProposals(rawAccum, PROPOSAL_FENCE, { isFinal: false });
        renderMarkdown(liveBody, san.text);
        syncPendingProposalPlaceholder(proposalSlot, san);
        _chatAutoScroll?.scrollToBottom();
      } else if (type === "done") {
        syncPendingProposalPlaceholder(proposalSlot, { buildingProposal: false });
        donePayload = ev;
      } else if (type === "error") {
        syncPendingProposalPlaceholder(proposalSlot, { buildingProposal: false });
        streamError = new Error(ev.error || ev.message || "AI Scout error.");
      }
    });
    if (streamError) throw streamError;

    activityCtrl?.stop?.();
    activityCtrl = null;
    renderLiveActivity(activityEl, { active: false });
    if (donePayload) {
      const saved = donePayload.message || {
        role: "assistant",
        content: donePayload.clean_text || "",
        proposals: donePayload.proposals || [],
        tool_trace: donePayload.steps || [],
        model: donePayload.model || "",
      };
      state.advisorMessages.push(saved);
      if (donePayload.thread) {
        const existing = state.advisorThreads.find((t) => t.id === donePayload.thread.id);
        if (existing) existing.title = donePayload.thread.title;
        renderThreadSelect();
      }
      const finalSan = sanitizeStreamingProposals(saved.content || "", PROPOSAL_FENCE, { isFinal: true });
      renderMarkdown(liveBody, finalSan.text);
      syncPendingProposalPlaceholder(proposalSlot, { buildingProposal: false });
      proposalSlot.replaceChildren();
      if (saved.proposals?.length || donePayload.malformed_proposals?.length) {
        renderProposalGroup(proposalSlot, saved.proposals, donePayload.malformed_proposals || []);
      }
      if (saved.tool_trace?.length) {
        const trace = buildToolTraceDetails(saved.tool_trace);
        if (trace) traceSlot.replaceChildren(trace);
      }
      footerSlot.replaceChildren(
        renderTurnFooter({
          text: finalSan.text,
          model: saved.model || "",
          onRetry: () => sendAdvisorMessage(text),
        }),
      );
    }
  } catch (err) {
    syncPendingProposalPlaceholder(proposalSlot, { buildingProposal: false });
    liveBody.textContent = err.message || "Could not reach AI Scout.";
    showToast(err.message || "AI Scout stream failed.", { tone: "danger" });
  } finally {
    activityCtrl?.stop?.();
    activityCtrl = null;
    renderLiveActivity(activityEl, { active: false });
    state.advisorStreaming = false;
    $("advisor-send-btn").disabled = false;
    $("advisor-cancel-btn").hidden = true;
    _chatAutoScroll?.scrollToBottom();
  }
}

export function wireAdvisorEvents() {
  $("chat-reset-btn").addEventListener("click", async () => {
    const res = await apiJson("/api/advisor/threads", {
      method: "POST",
      body: JSON.stringify({ title: "AI Scout" }),
    });
    state.advisorThreads.unshift(res.thread);
    state.advisorThreadId = res.thread.id;
    state.advisorMessages = [];
    renderThreadSelect();
    renderAdvisorMessages();
    focusIfFinePointer($("advisor-input"));
  });
  $("chat-thread-select").addEventListener("change", async (e) => {
    state.advisorThreadId = e.target.value;
    await loadThreadMessages(state.advisorThreadId);
  });
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (state.advisorThreads.length <= 1) return;
    await apiJson(`/api/advisor/threads/${encodeURIComponent(state.advisorThreadId)}`, { method: "DELETE" });
    state.advisorThreads = state.advisorThreads.filter((t) => t.id !== state.advisorThreadId);
    state.advisorThreadId = state.advisorThreads[0].id;
    renderThreadSelect();
    await loadThreadMessages(state.advisorThreadId);
  });
  $("advisor-cancel-btn").addEventListener("click", async () => {
    await apiJson("/api/advisor/cancel", {
      method: "POST",
      body: JSON.stringify({ thread_id: state.advisorThreadId }),
    }).catch(() => undefined);
  });
  $("advisor-form").addEventListener("submit", (e) => {
    e.preventDefault();
    sendAdvisorMessage($("advisor-input").value);
  });
}
