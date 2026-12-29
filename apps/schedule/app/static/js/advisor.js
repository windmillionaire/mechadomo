/* Schedule — AI Advisor Split-Pane, readSSEStream Streaming & 5-State Canonical Proposals */

import {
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
import { apiFetch } from "./api.js";
import { $, browserTimezone, formatMins, formatShortDay } from "./dom.js";
import { PROPOSAL_FENCE, loadBoard, runtime, state } from "./state.js";

export async function ensureAdvisorThreadsLoaded() {
  if (runtime.advisorThreadsInFlight) return runtime.advisorThreadsInFlight;
  runtime.advisorThreadsInFlight = (async () => {
    try {
      const res = await apiFetch("/api/advisor/threads");
      state.advisorThreads = res.threads || [];
      if (!state.advisorThreads.length) {
        const created = await apiFetch("/api/advisor/threads", {
          method: "POST",
          body: { title: "New planning chat" },
        });
        state.advisorThreads = [created.thread];
        state.activeThreadId = created.thread.id;
        renderAdvisorThread(created.thread);
      } else {
        if (!state.activeThreadId || !state.advisorThreads.some((t) => t.id === state.activeThreadId)) {
          state.activeThreadId = state.advisorThreads[0].id;
        }
        await loadAdvisorThread(state.activeThreadId);
      }
      renderAdvisorThreadSelector();
    } catch (err) {
      showToast(err.message || "Could not load Advisor.", { tone: "danger" });
    } finally {
      runtime.advisorThreadsInFlight = null;
    }
  })();
  return runtime.advisorThreadsInFlight;
}

export async function loadAdvisorThread(threadId) {
  const res = await apiFetch(`/api/advisor/threads/${encodeURIComponent(threadId)}`);
  state.activeThreadId = threadId;
  renderAdvisorThread(res.thread);
  renderAdvisorThreadSelector();
}

export function renderAdvisorThreadSelector() {
  const bar = $("advisor-thread-bar");
  const sel = $("chat-thread-select");
  const delBtn = $("chat-delete-thread-btn");
  if (!bar || !sel || !delBtn) return;

  sel.replaceChildren();
  for (const th of state.advisorThreads) {
    const opt = document.createElement("option");
    opt.value = th.id;
    opt.textContent = th.title || "Planning chat";
    sel.append(opt);
  }
  sel.value = state.activeThreadId;
  bar.hidden = state.advisorThreads.length <= 1;
  delBtn.hidden = state.advisorThreads.length <= 1;
}

export function renderAdvisorPromptChips() {
  const wrap = $("advisor-prompts");
  if (!wrap) return;
  wrap.replaceChildren();
  const prompts = [
    "Help me figure out a realistic plan for today and tomorrow",
    "Today feels too packed — rebalance the next 3 days",
    "Help me fit in something fun without falling behind",
    "Break my biggest task into 20–30 min pieces",
  ];
  for (const text of prompts) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip";
    const span = document.createElement("span");
    span.textContent = text;
    btn.append(span);
    btn.addEventListener("click", () => sendAdvisorMessage(text));
    wrap.append(btn);
  }
}

export function buildToolTraceDetails(steps, { open = false } = {}) {
  const cleanSteps = Array.isArray(steps) ? steps.filter(Boolean) : [];
  if (!cleanSteps.length) return null;
  const details = document.createElement("details");
  details.className = "tb-tool-trace";
  if (open) details.open = true;

  const summary = document.createElement("summary");
  summary.textContent = `${cleanSteps.length} tool step${cleanSteps.length === 1 ? "" : "s"}`;
  const ul = document.createElement("ul");
  ul.className = "tb-tool-trace-list";
  for (const st of cleanSteps) {
    const li = document.createElement("li");
    const label = typeof st === "string" ? st : st.label || st.tool || st.summary || "Tool call";
    const dur = typeof st === "object" && Number.isFinite(Number(st.duration_ms)) ? ` (${Math.round(st.duration_ms)}ms)` : "";
    li.textContent = `${label}${dur}`;
    ul.append(li);
  }
  details.append(summary, ul);
  return details;
}

export function summarizeProposalPreview(prop) {
  const action = prop.action || prop.action_type || "";
  const payload = prop.payload || {};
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
      items.push(`${formatShortDay(d.date, state.today)}: ${[minsTxt, d.energy, d.note].filter(Boolean).join(" · ")}`);
    }
  } else if (action === "park_to_backlog") {
    for (const t of (payload.tasks || payload.task_ids || []).slice(0, 6)) {
      items.push(typeof t === "string" ? t : t.task_title || t.title || t.task_id);
    }
  }
  return items;
}

export function decorateProposalPreview(card, prop) {
  const previews = summarizeProposalPreview(prop);
  if (!previews.length) return;
  const inject = () => {
    if (card.dataset.state === "building" || card.querySelector(".proposal-preview-list")) return;
    const ul = document.createElement("ul");
    ul.className = "proposal-preview-list";
    for (const line of previews) {
      const li = document.createElement("li");
      li.textContent = line;
      ul.append(li);
    }
    const anchor = card.querySelector(".tb-proposal-actions, .tb-proposal-undo-bar");
    if (anchor) card.insertBefore(ul, anchor);
    else card.append(ul);
  };
  inject();
  const obs = new MutationObserver(() => inject());
  obs.observe(card, { childList: true });
}

export function createScheduleProposalCard(prop, onBatchStateChange = null) {
  const normalized = {
    ...prop,
    action: prop.action || prop.action_type || "update",
  };
  const card = renderProposalCard(normalized, {
    undoWindowMs: 10000,
    onApply: async (p) => {
      const res = await apiFetch(`/api/advisor/proposals/${encodeURIComponent(p.id)}/apply`, {
        method: "POST",
      });
      if (res?.proposal) {
        Object.assign(p, res.proposal);
        Object.assign(prop, res.proposal);
      }
      await loadBoard({ silent: true });
      showToast(res?.summary || "Schedule updated.", { tone: "ok" });
      if (typeof onBatchStateChange === "function") onBatchStateChange();
    },
    onDismiss: async (p) => {
      const res = await apiFetch(`/api/advisor/proposals/${encodeURIComponent(p.id)}/dismiss`, {
        method: "POST",
      });
      if (res?.proposal) {
        Object.assign(p, res.proposal);
        Object.assign(prop, res.proposal);
      }
      if (typeof onBatchStateChange === "function") onBatchStateChange();
    },
    onUndo: async (p) => {
      const res = await apiFetch(`/api/advisor/proposals/${encodeURIComponent(p.id)}/undo`, {
        method: "POST",
      });
      if (res?.proposal) {
        Object.assign(p, res.proposal);
        Object.assign(prop, res.proposal);
      }
      await loadBoard({ silent: true });
      showToast(res?.summary || "Change undone.", { tone: "ok" });
    },
  });
  decorateProposalPreview(card, normalized);
  return card;
}

export function renderAdvisorThread(thread) {
  const wrap = $("advisor-messages");
  wrap.replaceChildren();
  const msgs = thread.messages || [];
  state.activeThreadMessages = msgs;

  const propsByMsg = new Map();
  for (const p of thread.proposals || []) {
    if (!propsByMsg.has(p.message_id)) propsByMsg.set(p.message_id, []);
    propsByMsg.get(p.message_id).push(p);
  }

  if (!msgs.length) {
    const empty = document.createElement("div");
    empty.className = "muted tiny";
    empty.textContent =
      "Tell me what you need or want to get done, how much energy you have, or what ran late — I'll draft 1-click updates you can apply or undo.";
    wrap.append(empty);
  }

  let lastUserPrompt = "";
  for (const msg of msgs) {
    if (msg.role === "user") lastUserPrompt = msg.content || "";
    const el = buildMessageElement(msg, propsByMsg.get(msg.id) || [], {
      retryPrompt: msg.role === "assistant" ? lastUserPrompt : "",
    });
    wrap.append(el);
  }
  renderAdvisorPromptChips();
  runtime.chatAutoScroll?.reset();
}

export function buildMessageElement(msg, proposals = [], { retryPrompt = "" } = {}) {
  const wrap = document.createElement("div");
  wrap.className = `chat-msg chat-msg-${msg.role}`;

  if (msg.role === "user") {
    const bubble = document.createElement("div");
    bubble.className = "chat-bubble";
    bubble.textContent = msg.content;
    wrap.append(bubble);
    return wrap;
  }

  const bubble = document.createElement("div");
  bubble.className = "chat-bubble";

  const trace = buildToolTraceDetails(msg.steps, { open: false });
  if (trace) bubble.append(trace);

  const md = document.createElement("div");
  md.className = "chat-markdown";
  const sanitized = sanitizeStreamingProposals(msg.content || "", PROPOSAL_FENCE, { isFinal: true });
  const cleanText = sanitized.text || (proposals.length ? "Here is a proposed schedule update:" : "");
  renderMarkdown(md, cleanText);
  bubble.append(md);

  for (const rawMalformed of sanitized.malformedBlocks || []) {
    bubble.append(renderProposalCard({ state: "malformed", malformedRaw: rawMalformed }));
  }

  const footer = renderTurnFooter({
    text: cleanText,
    model: msg.model || "",
    onRetry: retryPrompt && !state.advisorRunning ? () => sendAdvisorMessage(retryPrompt) : null,
  });
  bubble.append(footer);
  wrap.append(bubble);

  if (proposals.length > 0) {
    const propHost = document.createElement("div");
    propHost.className = "tb-proposal-list";
    const cardMap = new Map();
    let batchBar = null;

    const refreshBatchBar = () => {
      const stillPending = proposals.filter((p) => (p.status || "pending") === "pending");
      if (stillPending.length <= 1 && batchBar) {
        batchBar.remove();
        batchBar = null;
      }
    };

    const pendingProps = proposals.filter((p) => (p.status || "pending") === "pending");
    if (pendingProps.length > 1) {
      batchBar = renderProposalBatchBar(pendingProps.length, {
        onApplyAll: async () => {
          const ids = proposals.filter((p) => (p.status || "pending") === "pending").map((p) => p.id);
          if (!ids.length) return;
          try {
            const res = await apiFetch("/api/advisor/proposals/batch-apply", {
              method: "POST",
              body: { proposal_ids: ids },
            });
            for (const updated of res?.applied || []) {
              const target = proposals.find((p) => p.id === updated.id);
              if (target) Object.assign(target, updated);
              const card = cardMap.get(updated.id);
              card?.setProposalState?.("applied");
            }
            for (const failed of res?.failed || []) {
              const card = cardMap.get(failed.id);
              card?.setProposalState?.("failed");
            }
            refreshBatchBar();
            await loadBoard({ silent: true });
            const n = (res?.applied || []).length;
            showToast(`Applied ${n} schedule update${n === 1 ? "" : "s"}.`, { tone: "ok" });
          } catch (err) {
            showToast(err.message || "Could not apply all proposals.", { tone: "danger" });
          }
        },
        onDismissAll: async () => {
          const ids = proposals.filter((p) => (p.status || "pending") === "pending").map((p) => p.id);
          if (!ids.length) return;
          try {
            await apiFetch("/api/advisor/proposals/dismiss", {
              method: "POST",
              body: { proposal_ids: ids },
            });
            for (const pid of ids) {
              const target = proposals.find((p) => p.id === pid);
              if (target) target.status = "dismissed";
              cardMap.get(pid)?.setProposalState?.("dismissed");
            }
            refreshBatchBar();
          } catch (err) {
            showToast(err.message || "Could not dismiss proposals.", { tone: "danger" });
          }
        },
      });
      propHost.append(batchBar);
    }

    for (const p of proposals) {
      const card = createScheduleProposalCard(p, refreshBatchBar);
      cardMap.set(p.id, card);
      propHost.append(card);
    }
    wrap.append(propHost);
  }
  return wrap;
}

export async function openAdvisorWithPrompt(promptText) {
  runtime.advisorDrawer?.setOpen(true);
  await ensureAdvisorThreadsLoaded();
  await sendAdvisorMessage(promptText);
}

export async function sendAdvisorMessage(rawMessage) {
  const message = String(rawMessage || "").trim();
  if (!message || state.advisorRunning) return;
  await ensureAdvisorThreadsLoaded();
  if (!state.activeThreadId) return;

  state.advisorRunning = true;
  $("advisor-send-btn").disabled = true;
  $("advisor-cancel-btn").hidden = false;

  const wrap = $("advisor-messages");
  wrap.append(buildMessageElement({ role: "user", content: message }));

  const liveMsg = document.createElement("div");
  liveMsg.className = "chat-msg chat-msg-assistant";
  const bubble = document.createElement("div");
  bubble.className = "chat-bubble";

  const activity = document.createElement("div");
  const liveStartedAt = performance.now();
  let activityHandle = renderLiveActivity(activity, {
    text: "Thinking through your schedule...",
    startedAt: liveStartedAt,
    active: true,
  });

  const liveToolsDetails = document.createElement("details");
  liveToolsDetails.className = "tb-tool-trace";
  liveToolsDetails.open = true;
  liveToolsDetails.hidden = true;
  const liveToolsSummary = document.createElement("summary");
  const liveToolsList = document.createElement("ul");
  liveToolsList.className = "tb-tool-trace-list";
  liveToolsDetails.append(liveToolsSummary, liveToolsList);

  const md = document.createElement("div");
  md.className = "chat-markdown";

  bubble.append(activity, liveToolsDetails, md);
  liveMsg.append(bubble);
  wrap.append(liveMsg);
  runtime.chatAutoScroll?.scrollToBottom(true);

  const liveSteps = [];
  let latestRaw = "";
  let renderPending = false;
  let lastRenderAt = 0;
  let shouldReloadThread = false;

  const updateActivityText = (txt) => {
    activityHandle.stop();
    activityHandle = renderLiveActivity(activity, {
      text: txt,
      startedAt: liveStartedAt,
      active: true,
    });
  };

  const addLiveToolStep = (label) => {
    liveSteps.push(label);
    liveToolsDetails.hidden = false;
    liveToolsSummary.textContent = `${liveSteps.length} tool step${liveSteps.length === 1 ? "" : "s"}`;
    const li = document.createElement("li");
    li.textContent = label;
    liveToolsList.append(li);
  };

  const flushLiveRender = () => {
    renderPending = false;
    lastRenderAt = Date.now();
    const sanitized = sanitizeStreamingProposals(latestRaw, PROPOSAL_FENCE, { isFinal: false });
    if (sanitized.text) {
      activityHandle.stop();
      activity.hidden = true;
      renderMarkdown(md, sanitized.text);
    }
    syncPendingProposalPlaceholder(liveMsg, sanitized);
    runtime.chatAutoScroll?.scrollToBottom(false);
  };

  const scheduleLiveRender = () => {
    if (renderPending) return;
    const wait = Math.max(0, 65 - (Date.now() - lastRenderAt));
    renderPending = true;
    window.setTimeout(flushLiveRender, wait);
  };

  const controller = new AbortController();
  state.advisorAbortController = controller;

  try {
    const headers = { "Content-Type": "application/json" };
    const tz = browserTimezone();
    if (tz) headers["X-Timezone"] = tz;

    const resp = await fetch(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}/messages`, {
      method: "POST",
      credentials: "same-origin",
      headers,
      body: JSON.stringify({ message, active_tab: state.activeTab }),
      signal: controller.signal,
    });
    if (!resp.ok || !resp.body) {
      const errBody = await resp.json().catch(() => ({}));
      throw new Error(errBody.detail || `Advisor error (${resp.status})`);
    }

    await readSSEStream(
      resp,
      (evType, payload) => {
        if (!payload || typeof payload !== "object") return;
        const ev = payload;
        const kind = ev.type || evType;
        if (kind === "text_delta") {
          if (typeof ev.content === "string" && ev.content.length >= latestRaw.length) {
            latestRaw = ev.content;
          } else if (typeof ev.delta === "string") {
            latestRaw += ev.delta;
          }
          scheduleLiveRender();
        } else if (kind === "delta") {
          latestRaw = ev.content || "";
          scheduleLiveRender();
        } else if (kind === "tool_start") {
          const toolName = ev.tool || ev.label || "Running tool";
          updateActivityText(`Using ${toolName}...`);
          addLiveToolStep(toolName);
          runtime.chatAutoScroll?.scrollToBottom(false);
        } else if (kind === "step" && ev.step?.label) {
          updateActivityText(ev.step.label);
          addLiveToolStep(ev.step.label);
          runtime.chatAutoScroll?.scrollToBottom(false);
        } else if (kind === "proposal_building") {
          syncPendingProposalPlaceholder(liveMsg, {
            buildingProposal: Boolean(ev.building),
            pendingCount: ev.count || 1,
            titles: ev.title ? [ev.title] : [],
          });
        } else if (kind === "done") {
          activityHandle.stop();
          shouldReloadThread = true;
        } else if (kind === "cancelled") {
          activityHandle.stop();
          activity.hidden = true;
          liveToolsDetails.open = false;
          syncPendingProposalPlaceholder(liveMsg, { buildingProposal: false });
          if (ev.content) renderMarkdown(md, ev.content);
        } else if (kind === "error") {
          activityHandle.stop();
          activity.hidden = true;
          liveToolsDetails.open = false;
          syncPendingProposalPlaceholder(liveMsg, { buildingProposal: false });
          renderMarkdown(md, `**Advisor error:** ${ev.error || ev.message || "Unknown error"}`);
        }
      },
      { signal: controller.signal },
    );

    if (shouldReloadThread && state.activeThreadId) {
      await loadAdvisorThread(state.activeThreadId);
    }
  } catch (err) {
    if (err.name !== "AbortError") {
      activityHandle.stop();
      activity.hidden = true;
      liveToolsDetails.open = false;
      syncPendingProposalPlaceholder(liveMsg, { buildingProposal: false });
      renderMarkdown(md, `**Could not reach Advisor:** ${err.message || "Network error"}`);
    }
  } finally {
    activityHandle.stop();
    state.advisorRunning = false;
    state.advisorAbortController = null;
    $("advisor-send-btn").disabled = false;
    $("advisor-cancel-btn").hidden = true;
  }
}
