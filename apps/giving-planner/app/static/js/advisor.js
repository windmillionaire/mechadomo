/* Giving Planner — AI Giving Advisor Split-Pane, SSE Streaming (readSSEStream) & Proposals */

import {
  closeDialog,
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
  syncPendingProposalPlaceholder,
} from "toolbox-ui";
import { apiFetch } from "./api.js";
import { $, confirmAction, lsGet, showToast } from "./dom.js";
import { appHooks, LS_PREFIX, mobileMedia, PROPS_FENCE, QUICK_PROMPTS, state } from "./state.js";

let _advisorThreadsInFlight = null;
let _advisorDrawer = null;
let _chatAutoScroll = null;
let _lastUserPrompt = "";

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
    onOpen: () => {
      state.advisorOpen = true;
      ensureAdvisorThreadsLoaded();
    },
    onClose: () => {
      state.advisorOpen = false;
    },
  });

  initChatComposer({
    textarea: $("advisor-input"),
    form: $("advisor-form"),
    onSubmit: (val) => sendAdvisorMessage(val),
  });

  _chatAutoScroll = initChatAutoScroll($("advisor-messages"));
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
  const savedOpen = lsGet("advisorOpen", "0") === "1";
  setAdvisorOpen(!mobileMedia.matches && savedOpen, { persist: false });
}

export async function ensureAdvisorThreadsLoaded() {
  if (_advisorThreadsInFlight) return _advisorThreadsInFlight;
  _advisorThreadsInFlight = (async () => {
    const threads = await apiFetch("/api/advisor/threads");
    state.advisorThreads = threads;
    if (!threads.length) {
      const created = await apiFetch("/api/advisor/threads", { method: "POST", body: { title: "New Giving Audit" } });
      state.advisorThreads = [created];
    }
    if (!state.activeThreadId || !state.advisorThreads.some((t) => t.id === state.activeThreadId)) {
      state.activeThreadId = state.advisorThreads[0].id;
    }
    renderThreadSelect();
    await loadActiveThread();
  })().finally(() => {
    _advisorThreadsInFlight = null;
  });
  return _advisorThreadsInFlight;
}

export function renderThreadSelect() {
  const sel = $("chat-thread-select");
  sel.replaceChildren();
  for (const t of state.advisorThreads) {
    sel.append(new Option(t.title || "Untitled Audit", t.id));
  }
  sel.value = state.activeThreadId;
  $("chat-delete-thread-btn").hidden = state.advisorThreads.length <= 1;
}

export async function loadActiveThread() {
  if (!state.activeThreadId) return;
  state.activeThread = await apiFetch(`/api/advisor/threads/${state.activeThreadId}`);
  renderAdvisorMessages();
}

function buildToolTraceDetails(steps, { open = false } = {}) {
  if (!Array.isArray(steps) || steps.length === 0) return null;
  const details = document.createElement("details");
  details.className = "tb-tool-trace";
  if (open) details.open = true;

  const summary = document.createElement("summary");
  const toolNames = Array.from(new Set(steps.map((s) => s.tool || s.label || "tool"))).slice(0, 3);
  const sumSpan = document.createElement("span");
  sumSpan.textContent = `Ran ${steps.length} research step${steps.length === 1 ? "" : "s"} · ${toolNames.join(", ")}`;
  summary.append(sumSpan);

  const body = document.createElement("div");
  body.className = "tb-tool-body";
  for (const s of steps) {
    const line = document.createElement("code");
    const label = s.label || `${s.tool || "tool"}${s.detail ? `: ${s.detail}` : ""}`;
    const dur = s.duration ? ` (${Number(s.duration).toFixed(1)}s)` : "";
    line.textContent = `${label}${dur}`;
    body.append(line);
  }
  details.append(summary, body);
  return details;
}

function normalizeUiProposal(raw) {
  if (!raw || typeof raw !== "object") return raw;
  return {
    ...raw,
    action: raw.action || raw.proposal_type || "action",
  };
}

function renderProposalGroup(container, proposals, malformedBlocks = []) {
  if (!container) return;
  const validProps = (Array.isArray(proposals) ? proposals : []).map(normalizeUiProposal);
  const cardEntries = [];
  let batchBar = null;

  const updateBatchVisibility = () => {
    if (!batchBar) return;
    const pendingLeft = cardEntries.filter((e) => (e.prop.status || "pending") === "pending").length;
    batchBar.hidden = pendingLeft < 2;
  };

  const applyOneProposal = async (prop) => {
    const res = prop.id
      ? await apiFetch(`/api/advisor/proposals/${encodeURIComponent(prop.id)}/apply`, { method: "POST" })
      : await apiFetch("/api/advisor/apply-proposal", { method: "POST", body: prop });
    if (res.proposal) Object.assign(prop, normalizeUiProposal(res.proposal));
    else prop.status = "applied";
    updateBatchVisibility();
    showToast(res.note || res.summary || `Applied "${prop.title || prop.action}".`, { tone: "ok" });
    await appHooks.refreshAll();
  };

  const dismissOneProposal = async (prop) => {
    if (prop.id) {
      await apiFetch(`/api/advisor/proposals/${encodeURIComponent(prop.id)}/dismiss`, {
        method: "POST",
      }).catch(() => undefined);
    }
    prop.status = "dismissed";
    updateBatchVisibility();
  };

  const undoOneProposal = async (prop) => {
    if (!prop.id) throw new Error("Missing proposal id for undo.");
    const res = await apiFetch(`/api/advisor/proposals/${encodeURIComponent(prop.id)}/undo`, {
      method: "POST",
    });
    if (res.proposal) Object.assign(prop, normalizeUiProposal(res.proposal));
    else prop.status = "undone";
    showToast(res.summary || `Undid "${prop.title || prop.action}".`, { tone: "accent" });
    await appHooks.refreshAll();
  };

  const pendingItems = validProps.filter((p) => (p.status || "pending") === "pending");
  if (pendingItems.length >= 2) {
    batchBar = renderProposalBatchBar(pendingItems.length, {
      onApplyAll: async () => {
        const toApply = cardEntries.filter((e) => (e.prop.status || "pending") === "pending");
        if (!toApply.length) return;
        try {
          const res = await apiFetch("/api/advisor/proposals/batch-apply", {
            method: "POST",
            body: {
              proposal_ids: toApply.map((e) => e.prop.id).filter(Boolean),
              proposals: toApply.map((e) => e.prop),
            },
          });
          const byId = new Map((res.applied || []).map((p) => [p.id, normalizeUiProposal(p)]));
          const failedIds = new Set((res.failed || []).map((p) => p?.id).filter(Boolean));
          for (const entry of toApply) {
            const updated = byId.get(entry.prop.id);
            if (updated) {
              Object.assign(entry.prop, updated);
              entry.card.setProposalState("applied");
            } else if (failedIds.has(entry.prop.id)) {
              entry.prop.status = "failed";
              entry.card.setProposalState("failed");
            }
          }
          updateBatchVisibility();
          await appHooks.refreshAll();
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
          await apiFetch("/api/advisor/proposals/dismiss", {
            method: "POST",
            body: { proposal_ids: ids },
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
    const card = renderProposalCard(prop, {
      onApply: () => applyOneProposal(prop),
      onDismiss: () => dismissOneProposal(prop),
      onUndo: prop.id ? () => undoOneProposal(prop) : null,
      undoWindowMs: 10000,
    });
    cardEntries.push({ prop, card });
    container.append(card);
  }

  for (const rawBad of malformedBlocks || []) {
    container.append(
      renderProposalCard({
        state: "malformed",
        title: "Unparsed proposal block (click to inspect)",
        malformedRaw: rawBad,
      }),
    );
  }
}

function getLastUserPrompt() {
  const msgs = state.activeThread?.messages || [];
  for (let i = msgs.length - 1; i >= 0; i -= 1) {
    if (msgs[i].role === "user" && msgs[i].content) return msgs[i].content;
  }
  return _lastUserPrompt;
}

export function renderAdvisorMessages() {
  const host = $("advisor-messages");
  host.replaceChildren();
  const msgs = state.activeThread?.messages || [];

  if (!msgs.length) {
    const empty = document.createElement("div");
    empty.className = "advisor-empty";
    const intro = document.createElement("p");
    intro.className = "muted";
    intro.style.fontSize = "0.86rem";
    intro.textContent =
      "Your sandboxed Giving Advisor can search GiveWell, Charity Navigator, and news, inspect your cached Form 990s & uploaded annual reports, and propose 1-click audits or grant slates.";
    const qp = document.createElement("div");
    qp.className = "quick-prompts";
    for (const p of QUICK_PROMPTS) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "quick-prompt-btn";
      btn.textContent = p;
      btn.addEventListener("click", () => sendAdvisorMessage(p));
      qp.append(btn);
    }
    empty.append(intro, qp);
    host.append(empty);
    return;
  }

  const lastAssistantIdx = msgs.reduce((acc, m, idx) => (m.role === "assistant" ? idx : acc), -1);
  msgs.forEach((m, idx) => {
    host.append(buildMessageNode(m, { allowRetry: idx === lastAssistantIdx }));
  });
  _chatAutoScroll?.reset();
}

function buildMessageNode(m, { allowRetry = false } = {}) {
  const wrap = document.createElement("div");
  wrap.className = `chat-msg ${m.role === "user" ? "chat-msg-user" : "chat-msg-assistant"}`;

  if (m.role === "user") {
    const body = document.createElement("div");
    body.className = "chat-body";
    body.textContent = m.content;
    wrap.append(body);
    return wrap;
  }

  const steps = m.tool_steps || m.steps || [];
  if (steps.length) {
    const trace = buildToolTraceDetails(steps, { open: false });
    if (trace) wrap.append(trace);
  }

  const sanitized = sanitizeStreamingProposals(m.content, PROPS_FENCE, { isFinal: true });
  const body = document.createElement("div");
  body.className = "chat-md";
  renderMarkdown(body, sanitized.text);
  wrap.append(body);

  if ((m.proposals || []).length || sanitized.malformedBlocks.length) {
    const stack = document.createElement("div");
    stack.className = "chat-proposals-stack";
    renderProposalGroup(stack, m.proposals || [], sanitized.malformedBlocks);
    wrap.append(stack);
  }

  const retryPrompt = allowRetry ? getLastUserPrompt() : "";
  wrap.append(
    renderTurnFooter({
      text: sanitized.text,
      model: m.model || "",
      onRetry: retryPrompt ? () => sendAdvisorMessage(retryPrompt) : null,
    }),
  );

  return wrap;
}

export async function openAdvisorWithPrompt(promptText, extraCtx = {}) {
  setAdvisorOpen(true);
  await ensureAdvisorThreadsLoaded();
  if ($("org-modal").open) closeDialog($("org-modal"));
  await sendAdvisorMessage(promptText, extraCtx);
}

export function promptOrgAiAudit(org) {
  const prompt = `Please conduct a thorough effectiveness audit of **${org.name}** (org_id: \`${org.id}\`${org.ein_formatted ? `, EIN ${org.ein_formatted}` : ""}). Check its Form 990 financials & reserve runway, research independent evaluations (GiveWell, Giving What We Can, Charity Navigator, recent news/annual reports), compare it against 2–3 high-leverage alternatives in the same cause area, and emit a \`giving-proposal\` to save the 5-axis scorecard and verdict (plus any candidate alternatives if warranted).`;
  openAdvisorWithPrompt(prompt, { selected_org_id: org.id });
}

export async function sendAdvisorMessage(messageText, extraCtx = {}) {
  const msg = String(messageText || "").trim();
  if (!msg || state.streaming) return;
  await ensureAdvisorThreadsLoaded();
  if (!state.activeThreadId) return;

  state.streaming = true;
  _lastUserPrompt = msg;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").hidden = false;
  $("advisor-input").value = "";

  const host = $("advisor-messages");
  const emptyEl = host.querySelector(".advisor-empty");
  if (emptyEl) emptyEl.remove();

  host.append(buildMessageNode({ role: "user", content: msg }));

  const liveWrap = document.createElement("div");
  liveWrap.className = "chat-msg chat-msg-assistant";
  const activityEl = document.createElement("div");
  const traceSlot = document.createElement("div");
  const bodyEl = document.createElement("div");
  bodyEl.className = "chat-md";
  const proposalSlot = document.createElement("div");
  proposalSlot.className = "chat-proposals-stack";
  const footerSlot = document.createElement("div");
  liveWrap.append(activityEl, traceSlot, bodyEl, proposalSlot, footerSlot);
  host.append(liveWrap);
  _chatAutoScroll?.reset();

  const startedAt = performance.now();
  let activityCtrl = renderLiveActivity(activityEl, { text: "Starting sandboxed advisor…", startedAt, active: true });
  const liveSteps = [];
  let traceCollapsed = false;
  let latestRaw = "";
  let lastPaint = 0;
  let renderTimer = null;
  let sawDone = false;

  const cancelPendingPaint = () => {
    if (renderTimer !== null) {
      window.clearTimeout(renderTimer);
      renderTimer = null;
    }
  };

  const refreshLiveTrace = ({ open = !traceCollapsed } = {}) => {
    traceSlot.replaceChildren();
    const trace = buildToolTraceDetails(liveSteps, { open });
    if (trace) traceSlot.append(trace);
  };

  const flushLiveRender = () => {
    renderTimer = null;
    const sanitized = sanitizeStreamingProposals(latestRaw, PROPS_FENCE, { isFinal: false });
    if (sanitized.text) {
      if (!traceCollapsed && liveSteps.length) {
        traceCollapsed = true;
        const det = /** @type {HTMLDetailsElement | null} */ (traceSlot.querySelector("details.tb-tool-trace"));
        if (det) det.open = false;
      }
      renderMarkdown(bodyEl, sanitized.text);
    }
    syncPendingProposalPlaceholder(proposalSlot, sanitized);
    _chatAutoScroll?.scrollToBottom();
  };

  try {
    const resp = await fetch(`/api/advisor/threads/${state.activeThreadId}/messages`, {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message: msg,
        timeframe: state.timeframe,
        year: state.year ? Number(state.year) : null,
        channel: state.channel,
        custom_from: state.customFrom,
        custom_to: state.customTo,
        client_context: { active_tab: state.activeTab, ...extraCtx },
      }),
    });
    if (resp.status === 401) {
      appHooks.showAuthGate();
      return;
    }
    if (!resp.ok || !resp.body) {
      const errData = await resp.json().catch(() => ({}));
      throw new Error(errData.detail || `Advisor error (${resp.status})`);
    }

    await readSSEStream(resp, (evType, payload) => {
      if (!payload || typeof payload !== "object") return;
      const kind = payload.type || evType;
      if (kind === "text_delta" || kind === "delta") {
        if (kind === "text_delta") {
          latestRaw += payload.text || "";
        } else {
          latestRaw = payload.content !== undefined ? payload.content : latestRaw + (payload.text || "");
        }
        const now = Date.now();
        if (now - lastPaint >= 65) {
          cancelPendingPaint();
          lastPaint = now;
          flushLiveRender();
        } else if (renderTimer === null) {
          renderTimer = window.setTimeout(() => {
            lastPaint = Date.now();
            flushLiveRender();
          }, 65);
        }
      } else if (kind === "proposal_building") {
        syncPendingProposalPlaceholder(proposalSlot, {
          buildingProposal: payload.building !== false,
          pendingCount: payload.count || 1,
          titles: (payload.titles || []).filter(Boolean),
        });
      } else if (kind === "tool_start" || kind === "tool_end" || kind === "step") {
        const step = payload.step || {
          tool: payload.tool || "tool",
          detail: payload.detail || "",
          label: payload.label || (payload.detail ? `${payload.tool}: ${payload.detail}` : payload.tool),
          duration: payload.duration,
        };
        const idx = typeof step.index === "number" ? step.index : liveSteps.length;
        liveSteps[idx] = step;
        refreshLiveTrace({ open: !traceCollapsed });
        activityCtrl = renderLiveActivity(activityEl, {
          text: step.label || step.tool || "Researching…",
          startedAt,
          active: true,
        });
      } else if (kind === "status" && payload.status === "cancelled") {
        cancelPendingPaint();
        activityCtrl.stop();
        renderLiveActivity(activityEl, { active: false });
        showToast("Cancelled AI Giving Advisor turn.", { tone: "warm" });
      } else if (kind === "error") {
        throw new Error(payload.error || payload.message || "Advisor turn failed.");
      } else if (kind === "done") {
        sawDone = true;
        cancelPendingPaint();
        activityCtrl.stop();
        renderLiveActivity(activityEl, { active: false });
        const fallbackSanitized = sanitizeStreamingProposals(latestRaw, PROPS_FENCE, { isFinal: true });
        const saved = payload.message || {
          role: "assistant",
          content: payload.clean_text || fallbackSanitized.text,
          proposals: payload.proposals || [],
          tool_steps: payload.steps || liveSteps,
          model: payload.model || "",
        };
        const finalText = saved.content || fallbackSanitized.text;
        renderMarkdown(bodyEl, finalText);
        proposalSlot.replaceChildren();
        const malformed = Array.isArray(payload.malformed_proposals)
          ? payload.malformed_proposals
          : fallbackSanitized.malformedBlocks;
        renderProposalGroup(proposalSlot, saved.proposals || [], malformed);
        const finalSteps = saved.tool_steps || payload.steps || liveSteps;
        if (finalSteps.length) {
          traceSlot.replaceChildren();
          const trace = buildToolTraceDetails(finalSteps, { open: false });
          if (trace) traceSlot.append(trace);
        }
        footerSlot.replaceChildren(
          renderTurnFooter({
            text: finalText,
            model: saved.model || payload.model || "",
            onRetry: () => sendAdvisorMessage(msg, extraCtx),
          }),
        );
        if (state.activeThread) {
          state.activeThread.messages = [
            ...(state.activeThread.messages || []),
            { role: "user", content: msg },
            saved,
          ];
        }
        _chatAutoScroll?.scrollToBottom();
      }
    });

    if (sawDone) {
      const threads = await apiFetch("/api/advisor/threads").catch(() => null);
      if (Array.isArray(threads)) {
        state.advisorThreads = threads;
        renderThreadSelect();
      }
    }
  } catch (err) {
    cancelPendingPaint();
    activityCtrl.stop();
    renderLiveActivity(activityEl, { active: false });
    const errDiv = document.createElement("div");
    errDiv.className = "text-danger";
    errDiv.textContent = err.message || "Advisor stream interrupted.";
    const rBtn = document.createElement("button");
    rBtn.type = "button";
    rBtn.className = "btn btn-sm";
    rBtn.textContent = "Retry";
    rBtn.addEventListener("click", () => sendAdvisorMessage(_lastUserPrompt, extraCtx));
    bodyEl.replaceChildren(errDiv, rBtn);
  } finally {
    cancelPendingPaint();
    activityCtrl.stop();
    state.streaming = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
    $("advisor-status").textContent = "";
  }
}

export function wireAdvisorEvents() {
  $("chat-new-btn").addEventListener("click", async () => {
    const created = await apiFetch("/api/advisor/threads", { method: "POST", body: { title: "New Giving Audit" } });
    state.advisorThreads.unshift(created);
    state.activeThreadId = created.id;
    renderThreadSelect();
    await loadActiveThread();
  });
  $("chat-thread-select").addEventListener("change", async (e) => {
    state.activeThreadId = e.target.value;
    await loadActiveThread();
  });
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    const ok = await confirmAction({
      title: "Delete Thread",
      message: "Delete this AI Advisor conversation thread?",
      confirmLabel: "Delete",
    });
    if (!ok) return;
    await apiFetch(`/api/advisor/threads/${state.activeThreadId}`, { method: "DELETE" });
    state.activeThreadId = "";
    await ensureAdvisorThreadsLoaded();
  });
  $("chat-cancel-btn").addEventListener("click", () => {
    apiFetch("/api/advisor/cancel", { method: "POST" }).catch(() => {});
  });
}
