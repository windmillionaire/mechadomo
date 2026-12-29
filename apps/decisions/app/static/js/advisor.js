/* Decisions — AI Adviser Split-Pane, Proposals & Zero-Leak SSE Streaming */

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
import { api, refreshDecisions, setCurrentBundle } from "./api.js";
import { $, getClientTz } from "./dom.js";
import { appHooks, PROPOSAL_FENCE, runtime, state } from "./state.js";

let _advisorThreadsInFlight = null;

export function setAdvisorOpen(open, { persist = true } = {}) {
  state.advisorOpen = Boolean(open);
  if (runtime.advisorDrawer) {
    runtime.advisorDrawer.setOpen(state.advisorOpen, { persist });
  }
  const advBtn = $("toggle-advisor-btn");
  if (advBtn) {
    advBtn.setAttribute("aria-label", state.advisorOpen ? "Close AI Adviser" : "Open AI Adviser");
    advBtn.title = state.advisorOpen ? "Close AI Adviser (Ctrl/Cmd+. or A)" : "AI Adviser (Ctrl/Cmd+. or A)";
  }
  if (state.advisorOpen) {
    ensureAdvisorThreadsLoaded();
  }
}

export async function ensureAdvisorThreadsLoaded({ force = false } = {}) {
  if (!force && state.activeThreadId && state.advisorThreads.length > 0) return;
  if (_advisorThreadsInFlight) return _advisorThreadsInFlight;
  _advisorThreadsInFlight = (async () => {
    try {
      const data = await api("/api/advisor/threads");
      state.advisorThreads = data.threads || [];
      if (state.advisorThreads.length === 0) {
        const created = await api("/api/advisor/threads", {
          method: "POST",
          body: { title: "New chat", decision_id: state.currentDecision?.id || "" },
        });
        state.advisorThreads = [created.thread];
      }
      if (!state.activeThreadId || !state.advisorThreads.some((t) => t.id === state.activeThreadId)) {
        state.activeThreadId = state.advisorThreads[0].id;
      }
      renderAdvisorThreadSelect();
      await loadAdvisorThread(state.activeThreadId);
    } finally {
      _advisorThreadsInFlight = null;
    }
  })();
  return _advisorThreadsInFlight;
}

export function renderAdvisorThreadSelect() {
  const bar = $("advisor-thread-bar");
  const sel = $("chat-thread-select");
  sel.replaceChildren();
  for (const t of state.advisorThreads) {
    const opt = document.createElement("option");
    opt.value = t.id;
    opt.textContent = t.title || "New chat";
    if (t.id === state.activeThreadId) opt.selected = true;
    sel.append(opt);
  }
  const hasMultiple = state.advisorThreads.length > 1;
  bar.hidden = !hasMultiple;
  $("chat-delete-thread-btn").hidden = !hasMultiple;
}

export async function loadAdvisorThread(threadId) {
  if (!threadId) return;
  const data = await api(`/api/advisor/threads/${encodeURIComponent(threadId)}`);
  state.activeThreadId = threadId;
  state.advisorMessages = data.messages || [];
  state.advisorProposals = data.proposals || [];
  renderAdvisorMessages();
}

export function renderAdvisorQuickChips() {
  const wrap = $("advisor-prompts");
  wrap.replaceChildren();
  const dec = state.currentDecision;
  $("advisor-context-subtitle").textContent = dec
    ? `Helping with: ${dec.title}`
    : "Drafts starter lists you can keep, edit, or delete";

  const chips = dec
    ? dec.mode === "guided"
      ? [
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
        ]
      : [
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
        ]
    : [
        [
          "Which decision first?",
          "Look at my active decisions and pick the single easiest or highest-leverage one to move forward today, with a concrete starter list. Do not ask open-ended questions.",
        ],
        [
          "Review my patterns",
          "Check my past decisions and calibration notes — list 2–3 concrete patterns to keep in mind. Do not ask open-ended questions.",
        ],
      ];

  for (const [label, prompt] of chips) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "tb-chip";
    b.textContent = label;
    b.addEventListener("click", () => sendAdvisorMessage(prompt));
    wrap.append(b);
  }
}

export function buildProposalPreviewItems(prop) {
  const action = prop.action || prop.action_type || "";
  const payload = prop.payload || {};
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
        previewItems.push(`Update ${parkedText(item)} to ${item.text || parkedText(item)}${item.kind ? ` (${item.kind})` : ""}`);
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

export function refreshBatchBarForMessage(messageId) {
  const stack = document.querySelector(`.proposals-stack[data-message-id="${CSS.escape(String(messageId || ""))}"]`);
  if (!stack) return;
  const bar = stack.querySelector(".tb-proposal-batch");
  if (!bar) return;
  const remaining = state.advisorProposals.filter((p) => p.message_id === messageId && p.status === "pending");
  if (remaining.length < 2) {
    bar.remove();
  } else {
    const lbl = bar.querySelector("span");
    if (lbl) lbl.textContent = `${remaining.length} proposed changes ready`;
  }
}

export function buildProposalCard(prop) {
  const normalized = {
    ...prop,
    action: prop.action || prop.action_type || "action",
  };
  const card = renderProposalCard(normalized, {
    undoWindowMs: 10000,
    onApply: async () => {
      const resp = await api(`/api/advisor/proposals/${encodeURIComponent(prop.id)}/apply`, { method: "POST" });
      Object.assign(prop, resp.proposal);
      Object.assign(normalized, resp.proposal, { action: resp.proposal.action || resp.proposal.action_type || normalized.action });
      if (resp.result?.decision && resp.result?.analysis) {
        setCurrentBundle(resp.result.decision, resp.result.analysis);
        appHooks.setActiveTab("work");
        appHooks.renderWorkbench();
        renderAdvisorQuickChips();
        appHooks.syncUrlHash();
      }
      refreshBatchBarForMessage(prop.message_id);
      await refreshDecisions();
      showToast(`Applied: ${resp.proposal.title}`);
    },
    onDismiss: async () => {
      const resp = await api(`/api/advisor/proposals/${encodeURIComponent(prop.id)}/dismiss`, { method: "POST" });
      Object.assign(prop, resp.proposal);
      Object.assign(normalized, resp.proposal);
      refreshBatchBarForMessage(prop.message_id);
    },
    onUndo: async () => {
      try {
        const resp = await api(`/api/advisor/proposals/${encodeURIComponent(prop.id)}/undo`, { method: "POST" });
        Object.assign(prop, resp.proposal);
        Object.assign(normalized, resp.proposal);
        if (resp.result?.deleted_decision_id) {
          if (state.currentDecision?.id === resp.result.deleted_decision_id) {
            state.currentDecision = null;
            state.currentAnalysis = null;
            appHooks.renderWorkbench();
            renderAdvisorQuickChips();
            appHooks.syncUrlHash();
          }
        } else if (resp.result?.decision && resp.result?.analysis) {
          setCurrentBundle(resp.result.decision, resp.result.analysis);
          appHooks.renderWorkbench();
          renderAdvisorQuickChips();
        }
        await refreshDecisions();
        showToast(`Undid: ${resp.proposal.title}`);
      } catch (err) {
        showToast(err.message || "Could not undo proposal.");
        throw err;
      }
    },
  });

  if (prop.status === "pending") {
    const previewItems = buildProposalPreviewItems(prop);
    if (previewItems.length > 0) {
      const ul = document.createElement("ul");
      ul.className = "mini-list";
      for (const txt of previewItems.slice(0, 6)) {
        const li = document.createElement("li");
        li.textContent = txt;
        ul.append(li);
      }
      const actionsRow = card.querySelector(".tb-proposal-actions");
      if (actionsRow) card.insertBefore(ul, actionsRow);
      else card.append(ul);
    }
  }
  return card;
}

export async function batchApplyProposals(messageId) {
  const pendingIds = state.advisorProposals
    .filter((p) => p.message_id === messageId && p.status === "pending")
    .map((p) => p.id);
  if (pendingIds.length === 0) return;
  try {
    const resp = await api("/api/advisor/proposals/batch-apply", {
      method: "POST",
      body: { proposal_ids: pendingIds },
    });
    for (const updated of resp.applied || []) {
      const idx = state.advisorProposals.findIndex((p) => p.id === updated.id);
      if (idx !== -1) state.advisorProposals[idx] = updated;
    }
    if (resp.result?.decision && resp.result?.analysis) {
      setCurrentBundle(resp.result.decision, resp.result.analysis);
      appHooks.setActiveTab("work");
      appHooks.renderWorkbench();
      renderAdvisorQuickChips();
      appHooks.syncUrlHash();
    }
    await refreshDecisions();
    renderAdvisorMessages();
    showToast(`Applied ${resp.count || pendingIds.length} proposals.`);
  } catch (err) {
    showToast(err.message || "Could not apply all proposals.");
  }
}

export async function batchDismissProposals(messageId) {
  const pendingIds = state.advisorProposals
    .filter((p) => p.message_id === messageId && p.status === "pending")
    .map((p) => p.id);
  if (pendingIds.length === 0) return;
  try {
    const resp = await api("/api/advisor/proposals/dismiss", {
      method: "POST",
      body: { proposal_ids: pendingIds },
    });
    for (const updated of resp.dismissed || []) {
      const idx = state.advisorProposals.findIndex((p) => p.id === updated.id);
      if (idx !== -1) state.advisorProposals[idx] = updated;
    }
    renderAdvisorMessages();
  } catch (err) {
    showToast(err.message || "Could not dismiss proposals.");
  }
}

export function renderAdvisorMessages() {
  const wrap = $("advisor-messages");
  wrap.replaceChildren();

  if (state.advisorMessages.length === 0) {
    const empty = document.createElement("div");
    empty.className = "chat-empty";
    const strong = document.createElement("strong");
    strong.textContent = "Ready when you are.";
    const p = document.createElement("p");
    p.textContent =
      "Tell me what you're deciding and I'll draft concrete starter lists (options, priorities, or scores) in 1-click cards you can keep, edit, or delete — no open-ended questions.";
    empty.append(strong, p);
    wrap.append(empty);
    return;
  }

  const propsByMsg = new Map();
  for (const p of state.advisorProposals) {
    if (!propsByMsg.has(p.message_id)) propsByMsg.set(p.message_id, []);
    propsByMsg.get(p.message_id).push(p);
  }

  for (let i = 0; i < state.advisorMessages.length; i += 1) {
    const msg = state.advisorMessages[i];
    const bubble = document.createElement("div");
    bubble.className = `chat-bubble ${msg.role === "user" ? "chat-bubble-user" : "chat-bubble-assistant"}`;

    if (msg.role === "user") {
      bubble.textContent = msg.content;
    } else {
      if (msg.steps?.length) {
        const det = document.createElement("details");
        det.className = "tb-tool-trace";
        const sum = document.createElement("summary");
        sum.textContent = `Checked ${msg.steps.length} context step${msg.steps.length === 1 ? "" : "s"}`;
        const ul = document.createElement("ul");
        ul.className = "tb-tool-list";
        for (const st of msg.steps) {
          const li = document.createElement("li");
          li.textContent = st.label || st.detail || st.tool || "Step";
          ul.append(li);
        }
        det.append(sum, ul);
        bubble.append(det);
      }

      const { text: safeText, malformedBlocks } = sanitizeStreamingProposals(msg.content, PROPOSAL_FENCE, {
        isFinal: true,
      });
      const md = document.createElement("div");
      md.className = "chat-md";
      renderMarkdown(md, safeText || "(Updated board proposals below)");
      bubble.append(md);

      for (const bad of malformedBlocks) {
        bubble.append(
          renderProposalCard({
            state: "malformed",
            title: "Unparsed proposal draft (click to inspect)",
            malformedRaw: bad,
          }),
        );
      }

      const msgProps = propsByMsg.get(msg.id) || [];
      if (msgProps.length > 0) {
        const stack = document.createElement("div");
        stack.className = "proposals-stack";
        stack.dataset.messageId = String(msg.id || "");
        const pending = msgProps.filter((p) => p.status === "pending");
        if (pending.length >= 2) {
          stack.append(
            renderProposalBatchBar(pending.length, {
              onApplyAll: () => batchApplyProposals(msg.id),
              onDismissAll: () => batchDismissProposals(msg.id),
            }),
          );
        }
        for (const p of msgProps) stack.append(buildProposalCard(p));
        bubble.append(stack);
      }

      const prevUser =
        i === state.advisorMessages.length - 1
          ? state.advisorMessages.slice(0, i).findLast((m) => m.role === "user")
          : null;
      bubble.append(
        renderTurnFooter({
          text: safeText,
          model: msg.model || "",
          onRetry: prevUser ? () => sendAdvisorMessage(prevUser.content) : null,
        }),
      );
    }

    wrap.append(bubble);
  }
  runtime.chatAutoScroll?.scrollToBottom(true);
}

export async function openAdvisorWithPrompt(promptText) {
  setAdvisorOpen(true);
  await ensureAdvisorThreadsLoaded();
  await sendAdvisorMessage(promptText);
}

export async function sendAdvisorMessage(rawMessage) {
  const message = String(rawMessage || "").trim();
  if (!message || state.advisorStreaming) return;
  await ensureAdvisorThreadsLoaded();
  if (!state.activeThreadId) return;

  state.advisorStreaming = true;
  $("advisor-send-btn").disabled = true;
  $("advisor-cancel-btn").hidden = false;

  const wrap = $("advisor-messages");
  if (state.advisorMessages.length === 0) wrap.replaceChildren();

  const userBubble = document.createElement("div");
  userBubble.className = "chat-bubble chat-bubble-user";
  userBubble.textContent = message;
  wrap.append(userBubble);

  const liveBubble = document.createElement("div");
  liveBubble.className = "chat-bubble chat-bubble-assistant";

  const activityRow = document.createElement("div");
  const startedAt = performance.now();
  let activityCtrl = renderLiveActivity(activityRow, {
    text: "Thinking through this...",
    startedAt,
    active: true,
  });

  const stepsDet = document.createElement("details");
  stepsDet.className = "tb-tool-trace";
  stepsDet.hidden = true;
  const stepsSum = document.createElement("summary");
  stepsSum.textContent = "Working...";
  const stepsUl = document.createElement("ul");
  stepsUl.className = "tb-tool-list";
  stepsDet.append(stepsSum, stepsUl);

  const mdDiv = document.createElement("div");
  mdDiv.className = "chat-md";

  const proposalSlot = document.createElement("div");
  proposalSlot.className = "proposals-stack";

  liveBubble.append(activityRow, stepsDet, mdDiv, proposalSlot);
  wrap.append(liveBubble);
  runtime.chatAutoScroll?.reset();

  let latestRaw = "";
  let pendingBuilding = false;
  let pendingCountHint = 1;
  let pendingTitlesHint = [];
  let throttleTimer = null;
  let streamDone = false;
  const liveSteps = [];

  const refreshLiveTrace = () => {
    const items = liveSteps.filter(Boolean);
    if (items.length === 0) return;
    stepsDet.hidden = false;
    stepsSum.textContent = `Checked ${items.length} context step${items.length === 1 ? "" : "s"}`;
    stepsUl.replaceChildren();
    for (const st of items) {
      const li = document.createElement("li");
      li.textContent = st.label || st.detail || st.tool || "Step";
      stepsUl.append(li);
    }
  };

  const flushRender = () => {
    throttleTimer = null;
    const sanitized = sanitizeStreamingProposals(latestRaw, PROPOSAL_FENCE, { isFinal: false });
    if (sanitized.text) {
      if (stepsDet.open) stepsDet.open = false;
      renderMarkdown(mdDiv, sanitized.text);
    }
    const titles = sanitized.titles?.length ? sanitized.titles : pendingTitlesHint;
    syncPendingProposalPlaceholder(proposalSlot, {
      buildingProposal: Boolean(pendingBuilding || sanitized.buildingProposal),
      pendingCount: Math.max(sanitized.pendingCount || 0, pendingCountHint || 1),
      titles,
    });
    runtime.chatAutoScroll?.scrollToBottom();
  };

  const scheduleRender = () => {
    if (!throttleTimer) {
      throttleTimer = window.setTimeout(flushRender, 65);
    }
  };

  const ac = new AbortController();
  state.advisorAbortController = ac;

  try {
    const resp = await fetch(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}/chat`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Timezone": getClientTz(),
      },
      credentials: "same-origin",
      signal: ac.signal,
      body: JSON.stringify({
        message,
        decision_id: state.currentDecision?.id || "",
        today: state.today,
        active_tab: state.activeTab,
      }),
    });

    if (!resp.ok || !resp.body) {
      const errText = await resp.text();
      throw new Error(errText || `Advisor failed (${resp.status})`);
    }

    await readSSEStream(
      resp,
      (evType, payload) => {
        if (!payload || typeof payload !== "object") return;
        const ev = payload;
        const kind = ev.type || evType;
        if (kind === "text_delta") {
          latestRaw += ev.text || "";
          activityCtrl = renderLiveActivity(activityRow, {
            text: "Writing response...",
            startedAt,
            active: true,
          });
          scheduleRender();
        } else if (kind === "delta") {
          if (typeof ev.content === "string") latestRaw = ev.content;
          else latestRaw += ev.text || "";
          activityCtrl = renderLiveActivity(activityRow, {
            text: "Writing response...",
            startedAt,
            active: true,
          });
          scheduleRender();
        } else if (kind === "proposal_building") {
          pendingBuilding = Boolean(ev.building ?? true);
          if (ev.count) pendingCountHint = ev.count;
          if (Array.isArray(ev.titles)) pendingTitlesHint = ev.titles;
          activityCtrl = renderLiveActivity(activityRow, {
            text: "Drafting board update...",
            startedAt,
            active: true,
          });
          scheduleRender();
        } else if (kind === "tool_start" || kind === "tool_end" || kind === "step") {
          const step = ev.step || { tool: ev.tool, label: ev.detail || ev.label || ev.tool };
          const idx = typeof step.index === "number" ? step.index : liveSteps.length;
          liveSteps[idx] = step;
          if (!latestRaw) stepsDet.open = true;
          refreshLiveTrace();
          activityCtrl = renderLiveActivity(activityRow, {
            text: step.label || step.detail || "Reviewing decision context...",
            startedAt,
            active: true,
          });
        } else if (kind === "status") {
          if (ev.cancelled || ev.status === "cancelled") {
            activityCtrl.stop();
            renderLiveActivity(activityRow, { active: false });
            syncPendingProposalPlaceholder(proposalSlot, { buildingProposal: false });
            if (ev.content) renderMarkdown(mdDiv, ev.content);
          } else if (ev.label || ev.message) {
            activityCtrl = renderLiveActivity(activityRow, {
              text: ev.label || ev.message,
              startedAt,
              active: true,
            });
          }
        } else if (kind === "done") {
          if (throttleTimer) {
            clearTimeout(throttleTimer);
            throttleTimer = null;
          }
          activityCtrl.stop();
          renderLiveActivity(activityRow, { active: false });
          streamDone = true;
        } else if (kind === "cancelled") {
          activityCtrl.stop();
          renderLiveActivity(activityRow, { active: false });
          syncPendingProposalPlaceholder(proposalSlot, { buildingProposal: false });
        } else if (kind === "error") {
          activityCtrl.stop();
          renderLiveActivity(activityRow, { active: false });
          syncPendingProposalPlaceholder(proposalSlot, { buildingProposal: false });
          mdDiv.textContent = ev.error || ev.message || "AI Adviser encountered an error.";
        }
      },
      { signal: ac.signal },
    );

    if (ac.signal.aborted) {
      activityCtrl.stop();
      renderLiveActivity(activityRow, { active: false });
      syncPendingProposalPlaceholder(proposalSlot, { buildingProposal: false });
    } else if (streamDone) {
      await loadAdvisorThread(state.activeThreadId);
      const threadsData = await api("/api/advisor/threads");
      state.advisorThreads = threadsData.threads || state.advisorThreads;
      renderAdvisorThreadSelect();
    }
  } catch (err) {
    activityCtrl.stop();
    renderLiveActivity(activityRow, { active: false });
    syncPendingProposalPlaceholder(proposalSlot, { buildingProposal: false });
    if (err.name !== "AbortError") {
      mdDiv.textContent = err.message || "Could not reach AI Adviser.";
    }
  } finally {
    activityCtrl.stop();
    if (throttleTimer) clearTimeout(throttleTimer);
    state.advisorStreaming = false;
    state.advisorAbortController = null;
    $("advisor-send-btn").disabled = false;
    $("advisor-cancel-btn").hidden = true;
  }
}
