import {
  confirmDialog,
  fetchBootstrap,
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
  sanitizeStreamingProposals,
  showToast,
  syncPendingProposalPlaceholder,
} from "toolbox-ui";
import { apiFetch, apiJson } from "./api.js";
import { $ } from "./dom.js";
import { PROPOSAL_FENCE, actions, refs, state } from "./state.js";

// ── AI Tutor Drawer (D9 Shared Primitives + 10s Proposal Undo) ───────────────

export function initAdvisorControllers() {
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
    onOpen: () => loadTutorThreads(),
  });

  refs.chatAutoScroll = initChatAutoScroll($("advisor-messages"));

  refs.chatComposer = initChatComposer({
    textarea: $("advisor-input"),
    form: $("advisor-form"),
    onSubmit: (value) => {
      if (String(value || "").trim()) sendTutorMessage(value);
    },
  });
}

export async function loadTutorThreads() {
  if (state.tutorThreadsInFlight) return state.tutorThreadsInFlight;
  state.tutorThreadsInFlight = (async () => {
    try {
      const data = await apiJson("/api/tutor/threads");
      state.threads = data.threads || [];
      if (!state.activeThreadId || !state.threads.some((t) => t.id === state.activeThreadId)) {
        state.activeThreadId = state.threads[0]?.id || "";
      }
      renderThreadSelect();
      if (state.activeThreadId) await loadTutorMessages(state.activeThreadId);
    } catch (err) {
      showToast(err.message || "Could not load tutor threads.", { tone: "danger" });
    } finally {
      state.tutorThreadsInFlight = null;
    }
  })();
  return state.tutorThreadsInFlight;
}

function renderThreadSelect() {
  const bar = $("advisor-thread-bar");
  const sel = $("chat-thread-select");
  sel.replaceChildren();
  for (const t of state.threads) {
    const opt = document.createElement("option");
    opt.value = t.id;
    opt.textContent = t.title;
    opt.selected = t.id === state.activeThreadId;
    sel.append(opt);
  }
  bar.hidden = state.threads.length === 0;
  $("chat-delete-thread-btn").hidden = state.threads.length <= 1;
}

export async function loadTutorMessages(threadId) {
  const data = await apiJson(`/api/tutor/threads/${encodeURIComponent(threadId)}/messages`);
  state.messages = data.messages || [];
  renderTutorMessages();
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

async function refreshAfterProposalMutation(action) {
  const jobs = [
    actions.loadReviewQueue?.(),
    actions.loadSpeakData?.(),
    actions.loadVideos?.(),
    actions.loadAllCards?.(),
  ].filter(Boolean);
  if (action === "update_profile") {
    jobs.push(
      fetchBootstrap({ urls: ["/api/bootstrap", "/api/me", "/api/auth/me"] })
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

function renderProposalGroup(container, messageId, proposals, malformedBlocks = []) {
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
    const res = await apiJson("/api/tutor/proposals/apply", {
      method: "POST",
      body: JSON.stringify({
        message_id: messageId || "",
        proposal_id: prop.id || "",
      }),
    });
    if (res.proposal) Object.assign(prop, res.proposal);
    else prop.status = "applied";
    updateBatchVisibility();
    await refreshAfterProposalMutation(prop.action || prop.kind);
    showToast(res.summary || `Applied “${prop.title || prop.action}”.`, { tone: "ok" });
  };

  const dismissOneProposal = async (prop) => {
    await apiJson("/api/tutor/proposals/dismiss", {
      method: "POST",
      body: JSON.stringify({
        message_id: messageId || "",
        proposal_id: prop.id || "",
      }),
    }).catch(() => undefined);
    prop.status = "dismissed";
    updateBatchVisibility();
  };

  const undoOneProposal = async (prop) => {
    if (!prop.id) throw new Error("Missing proposal id for undo.");
    const res = await apiJson(`/api/tutor/proposals/${encodeURIComponent(prop.id)}/undo`, {
      method: "POST",
      body: JSON.stringify({}),
    });
    if (res.proposal) Object.assign(prop, res.proposal);
    else prop.status = "undone";
    await refreshAfterProposalMutation(prop.action || prop.kind);
    showToast(res.summary || `Undid “${prop.title || prop.action}”.`, { tone: "accent" });
  };

  const pendingItems = validProps.filter((p) => (p.status || "pending") === "pending");
  if (pendingItems.length >= 2) {
    batchBar = renderProposalBatchBar(pendingItems.length, {
      onApplyAll: async () => {
        const toApply = cardEntries.filter((e) => (e.prop.status || "pending") === "pending");
        if (!toApply.length) return;
        try {
          const res = await apiJson("/api/tutor/proposals/batch-apply", {
            method: "POST",
            body: JSON.stringify({
              message_id: messageId || "",
              proposal_ids: toApply.map((e) => e.prop.id).filter(Boolean),
            }),
          });
          const byId = new Map((res.applied || []).map((p) => [p.id, p]));
          const failedIds = new Set((res.failed || []).map((p) => p?.id).filter(Boolean));
          let touchedProfile = false;
          for (const entry of toApply) {
            const updated = byId.get(entry.prop.id);
            if (updated) {
              Object.assign(entry.prop, updated);
              entry.card.setProposalState("applied");
              if ((updated.action || updated.kind) === "update_profile") touchedProfile = true;
            } else if (failedIds.has(entry.prop.id)) {
              entry.prop.status = "failed";
              entry.card.setProposalState("failed");
            }
          }
          updateBatchVisibility();
          await refreshAfterProposalMutation(touchedProfile ? "update_profile" : "");
          const appliedCount = res.count || byId.size;
          if (failedIds.size > 0) {
            showToast(`Applied ${appliedCount}, ${failedIds.size} failed.`, { tone: "warm" });
          } else {
            showToast(`Applied ${appliedCount} tutor proposals.`, { tone: "ok" });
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
          await apiJson("/api/tutor/proposals/dismiss", {
            method: "POST",
            body: JSON.stringify({ message_id: messageId || "", proposal_ids: ids }),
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
    const normalized = {
      ...prop,
      action: prop.action || prop.kind || "proposal",
      summary: prop.applied_summary || prop.summary || "",
    };
    let undoWindowMs = 10000;
    if ((normalized.status || "pending") === "applied") {
      const expiresAt = normalized.meta?.undo_expires_at ? Date.parse(normalized.meta.undo_expires_at) : 0;
      undoWindowMs = expiresAt ? Math.max(0, expiresAt - Date.now()) : 0;
    }
    const card = renderProposalCard(normalized, {
      onApply: () => applyOneProposal(prop),
      onDismiss: () => dismissOneProposal(prop),
      onUndo: () => undoOneProposal(prop),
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
  for (let i = state.messages.length - 1; i >= 0; i -= 1) {
    if (state.messages[i].role === "user") {
      return state.messages[i].content || "";
    }
  }
  return "";
}

function buildMessageBubble(m, { allowRetry = false } = {}) {
  const el = document.createElement("div");
  el.className = `chat-msg ${m.role === "assistant" ? "chat-msg-assistant" : "chat-msg-user"}`;

  if (m.role === "assistant" && m.steps?.length) {
    const trace = buildToolTraceDetails(m.steps);
    if (trace) el.append(trace);
  }

  const prose = document.createElement("div");
  prose.className = m.role === "assistant" ? "chat-md" : "chat-body";
  if (m.role === "assistant") {
    renderMarkdown(prose, m.content || "");
  } else {
    prose.textContent = m.content || "";
  }
  el.append(prose);

  if (m.proposals?.length || m.malformed_proposals?.length) {
    const stack = document.createElement("div");
    stack.className = "chat-proposals-stack";
    renderProposalGroup(stack, m.id, m.proposals || [], m.malformed_proposals || []);
    el.append(stack);
  }

  if (m.role === "assistant") {
    const retryPrompt = allowRetry ? getLastUserMessageText() : "";
    const modelLabel = m.model
      ? `${m.model}${m.duration_seconds ? ` · ${Number(m.duration_seconds).toFixed(1)}s` : ""}`
      : "";
    el.append(
      renderTurnFooter({
        text: m.content || "",
        model: modelLabel,
        onRetry: retryPrompt ? () => sendTutorMessage(retryPrompt) : null,
      }),
    );
  }

  return el;
}

export function renderTutorMessages() {
  const box = $("advisor-messages");
  box.replaceChildren();
  if (!state.messages.length) {
    const intro = document.createElement("div");
    intro.className = "chat-msg chat-msg-assistant";
    intro.textContent =
      "¡Hola! Ask me to generate custom flashcards, build a speaking drill from your Accent Trouble Log, or run a live conversation roleplay.";
    box.append(intro);
    return;
  }
  const lastAssistantIdx = state.messages.reduce(
    (acc, m, idx) => (m.role === "assistant" ? idx : acc),
    -1,
  );
  state.messages.forEach((m, idx) => {
    box.append(buildMessageBubble(m, { allowRetry: idx === lastAssistantIdx }));
  });
  refs.chatAutoScroll?.reset();
}

export async function sendTutorMessage(rawText) {
  const clean = String(rawText || "").trim();
  if (!clean || state.tutorStreaming) return;
  if (!state.activeThreadId) await loadTutorThreads();
  if (!state.activeThreadId) return;

  $("advisor-input").value = "";
  refs.chatComposer?.resize();
  state.tutorStreaming = true;
  $("chat-send-btn").disabled = true;
  $("chat-cancel-btn").hidden = false;

  const statusEl = $("advisor-status");
  const startedPerf = performance.now();
  const statusTimer = window.setInterval(() => {
    const sec = ((performance.now() - startedPerf) / 1000).toFixed(1);
    statusEl.textContent = `Tutor working... ${sec}s`;
  }, 250);

  const box = $("advisor-messages");
  if (!state.messages.length) box.replaceChildren();
  state.messages.push({ role: "user", content: clean });
  box.append(buildMessageBubble({ role: "user", content: clean }));

  const aEl = document.createElement("div");
  aEl.className = "chat-msg chat-msg-assistant";
  const activityEl = document.createElement("div");
  const traceSlot = document.createElement("div");
  const proseEl = document.createElement("div");
  proseEl.className = "chat-md";
  const proposalSlot = document.createElement("div");
  proposalSlot.className = "chat-proposals-stack";
  const footerSlot = document.createElement("div");
  aEl.append(activityEl, traceSlot, proseEl, proposalSlot, footerSlot);
  box.append(aEl);
  refs.chatAutoScroll?.reset();

  let activityCtrl = renderLiveActivity(activityEl, {
    text: "Reading your language profile...",
    startedAt: startedPerf,
    active: true,
  });
  const liveSteps = [];
  let latestText = "";
  let lastRenderAt = 0;

  const paintLive = (force = false) => {
    const now = performance.now();
    if (!force && now - lastRenderAt < 65) return;
    lastRenderAt = now;
    const sanitized = sanitizeStreamingProposals(latestText, PROPOSAL_FENCE, { isFinal: force });
    renderMarkdown(proseEl, sanitized.text);
    syncPendingProposalPlaceholder(proposalSlot, sanitized);
    refs.chatAutoScroll?.scrollToBottom();
  };

  const refreshLiveTrace = () => {
    traceSlot.replaceChildren();
    const trace = buildToolTraceDetails(liveSteps);
    if (trace) traceSlot.append(trace);
  };

  try {
    const resp = await apiFetch(`/api/tutor/threads/${encodeURIComponent(state.activeThreadId)}/stream`, {
      method: "POST",
      body: JSON.stringify({ message: clean, active_tab: state.activeTab }),
    });
    if (!resp.ok || !resp.body) {
      const err = await resp.json().catch(() => ({}));
      throw new Error(err.detail || `Tutor error (${resp.status})`);
    }

    let finishedPayload = null;
    await readSSEStream(resp, (evType, ev) => {
      const kind = ev?.type || evType;
      if (kind === "delta") {
        latestText = ev.content || "";
        if (latestText) {
          activityCtrl.stop();
          activityEl.hidden = true;
        }
        paintLive(false);
      } else if (kind === "proposal_building") {
        syncPendingProposalPlaceholder(proposalSlot, {
          buildingProposal: Boolean(ev.building),
          pendingCount: ev.titles?.length || 1,
          titles: ev.titles || [],
        });
        refs.chatAutoScroll?.scrollToBottom();
      } else if (kind === "step") {
        const step = ev.step || ev;
        liveSteps.push(step);
        refreshLiveTrace();
        activityCtrl = renderLiveActivity(activityEl, {
          text: `Running ${step.tool || step.label || "tool"}...`,
          startedAt: startedPerf,
          active: true,
        });
      } else if (kind === "status") {
        activityCtrl = renderLiveActivity(activityEl, {
          text: ev.label || ev.message || "Working...",
          startedAt: startedPerf,
          active: true,
        });
      } else if (kind === "error") {
        throw new Error(ev.error || ev.message || "Tutor turn failed.");
      } else if (kind === "done") {
        finishedPayload = ev;
      }
    });

    activityCtrl.stop();
    activityEl.hidden = true;
    const finalSanitized = sanitizeStreamingProposals(
      finishedPayload?.content ?? latestText,
      PROPOSAL_FENCE,
      { isFinal: true },
    );
    syncPendingProposalPlaceholder(proposalSlot, { buildingProposal: false });

    if (finishedPayload) {
      await loadTutorMessages(state.activeThreadId);
      const extraBad = [
        ...(finishedPayload.malformed_proposals || []),
        ...finalSanitized.malformedBlocks,
      ];
      if (extraBad.length && state.messages.length) {
        const last = state.messages[state.messages.length - 1];
        if (last.role === "assistant") {
          last.malformed_proposals = Array.from(new Set(extraBad));
          renderTutorMessages();
        }
      }
    } else {
      paintLive(true);
    }
  } catch (err) {
    activityCtrl.stop();
    activityEl.hidden = true;
    syncPendingProposalPlaceholder(proposalSlot, { buildingProposal: false });
    proseEl.textContent = `Error: ${err.message}`;
    showToast(err.message || "Tutor turn failed.", { tone: "danger" });
  } finally {
    window.clearInterval(statusTimer);
    state.tutorStreaming = false;
    $("chat-send-btn").disabled = false;
    $("chat-cancel-btn").hidden = true;
    statusEl.textContent = "Ready";
  }
}

export function openAdvisorWithPrompt(prompt) {
  refs.advisorDrawer?.setOpen(true);
  $("advisor-input").value = prompt;
  refs.chatComposer?.resize();
  focusIfFinePointer($("advisor-input"));
}

export function wireAdvisorEvents() {
  $("chat-reset-btn").addEventListener("click", async () => {
    const res = await apiJson("/api/tutor/threads", {
      method: "POST",
      body: JSON.stringify({ title: `${state.profile?.name || "Language"} Tutor` }),
    });
    state.activeThreadId = res.thread.id;
    await loadTutorThreads();
  });
  $("chat-thread-select").addEventListener("change", (e) => {
    state.activeThreadId = e.target.value;
    loadTutorMessages(state.activeThreadId);
  });
  $("chat-delete-thread-btn").addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    const ok = await confirmDialog({
      title: "Delete Tutor Thread?",
      message: "This permanently removes this conversation and its proposals.",
      confirmLabel: "Delete",
      danger: true,
    });
    if (!ok) return;
    await apiJson(`/api/tutor/threads/${encodeURIComponent(state.activeThreadId)}`, { method: "DELETE" });
    state.activeThreadId = "";
    await loadTutorThreads();
  });
  $("chat-cancel-btn").addEventListener("click", () => {
    apiJson("/api/tutor/cancel", { method: "POST" }).catch(() => undefined);
  });
  /** @type {NodeListOf<HTMLElement>} */ (document.querySelectorAll("[data-quick-prompt]")).forEach((btn) => {
    btn.addEventListener("click", () => sendTutorMessage(btn.dataset.quickPrompt));
  });
}
