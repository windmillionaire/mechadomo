/* Learn — Group A AI Guide Split-Pane, Zero-Leak Proposal Streaming & Canonical Proposals v1 */

import {
  initAdvisorDrawer,
  initChatAutoScroll,
  initChatComposer,
  initPaneResizer,
  readSSEStream,
  renderLiveActivity,
  renderProposalBatchBar,
  renderProposalCard,
  renderTurnFooter,
  sanitizeStreamingProposals,
  showToast,
  syncPendingProposalPlaceholder,
} from "toolbox-ui";
import { apiJson } from "./api.js";
import { els, renderMarkdown } from "./dom.js";
import { getContextLesson, scheduleScrollJumpSync, updateDueBadges, updateHash } from "./nav.js";
import { appHooks, PROPOSAL_FENCE_TAG, STORAGE_KEYS, state } from "./state.js";

let _advisorThreadsInFlight = null;
let _advisorDrawerCtrl = null;
let _advisorScrollCtrl = null;
let _advisorComposerCtrl = null;

export function setAdvisorOpen(open) {
  state.advisorOpen = Boolean(open);
  _advisorDrawerCtrl?.setOpen(state.advisorOpen);
  els.toggleAdvisorBtn.setAttribute("aria-label", state.advisorOpen ? "Close AI Guide" : "Open AI Guide");
  els.toggleAdvisorBtn.title = state.advisorOpen
    ? "Close AI Guide (Ctrl/⌘+. or A)"
    : "AI Guide (Ctrl/⌘+. or A)";
  if (state.advisorOpen) {
    ensureAdvisorThreadsLoaded();
    renderAdvisorQuickPrompts();
  }
}

export async function ensureAdvisorThreadsLoaded(overrideLesson = null) {
  if (_advisorThreadsInFlight) return _advisorThreadsInFlight;
  const ctxLesson = overrideLesson || getContextLesson();
  _advisorThreadsInFlight = (async () => {
    try {
      const lsnParam = ctxLesson ? `?lesson_id=${encodeURIComponent(ctxLesson.id)}` : "";
      const res = await apiJson(`/api/advisor/threads${lsnParam}`);
      state.advisorThreads = res.threads || [];
      if (!state.advisorThreads.length) {
        const created = await apiJson("/api/advisor/threads", {
          method: "POST",
          body: {
            lesson_id: ctxLesson?.id || null,
            title: ctxLesson ? ctxLesson.title : "Guide",
          },
        });
        state.advisorThreads = [created.thread];
      }
      if (!state.activeThreadId || !state.advisorThreads.some((t) => t.id === state.activeThreadId)) {
        state.activeThreadId = state.advisorThreads[0].id;
      }
      renderAdvisorThreadSelect();
      await loadActiveAdvisorThread(ctxLesson);
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    } finally {
      _advisorThreadsInFlight = null;
    }
  })();
  return _advisorThreadsInFlight;
}

export function renderAdvisorThreadSelect() {
  els.chatThreadSelect.replaceChildren();
  for (const t of state.advisorThreads) {
    const opt = document.createElement("option");
    opt.value = t.id;
    opt.textContent = t.title || "Guide";
    opt.selected = t.id === state.activeThreadId;
    els.chatThreadSelect.append(opt);
  }
  els.advisorThreadBar.hidden = state.advisorThreads.length <= 1;
  els.chatDeleteThreadBtn.hidden = state.advisorThreads.length <= 1;
}

export async function loadActiveAdvisorThread(overrideLesson = null) {
  if (!state.activeThreadId) return;
  const ctxLesson = overrideLesson || getContextLesson();
  const res = await apiJson(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}`);
  const msgs = res.thread?.messages || [];
  els.advisorMessages.replaceChildren();
  if (!msgs.length) {
    const welcome = document.createElement("div");
    welcome.className = "muted tiny";
    welcome.textContent = ctxLesson
      ? `Ask anything about “${ctxLesson.title}”, compare it with another concept, or build an interactive visual.`
      : "Ask a follow-up question, explore connections across topics, or ask for flashcards & book ideas.";
    els.advisorMessages.append(welcome);
    return;
  }
  let lastUserPrompt = "";
  for (const m of msgs) {
    if (m.role === "user") {
      lastUserPrompt = String(m.content || "");
      els.advisorMessages.append(renderAdvisorBubble(m));
    } else {
      els.advisorMessages.append(renderAdvisorBubble(m, { retryPrompt: lastUserPrompt }));
    }
  }
  _advisorScrollCtrl?.scrollToBottom(true);
}

export function renderAdvisorQuickPrompts() {
  els.advisorPrompts.replaceChildren();
  const ctxLesson = getContextLesson();
  const prompts = ctxLesson
    ? [
        `Compare ${ctxLesson.title} to its closest rival idea`,
        `Build an interactive visual for ${ctxLesson.title}`,
        "Suggest 2 sharp flashcards I shouldn't miss",
      ]
    : [
        "Connect two of my recent Atlas topics",
        "Suggest an interesting topic to explore next",
      ];
  for (const text of prompts) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tb-chip";
    const span = document.createElement("span");
    span.textContent = text;
    btn.append(span);
    btn.addEventListener("click", () => sendAdvisorMessage(text));
    els.advisorPrompts.append(btn);
  }
}

function applyLearnProposalSideEffects(res) {
  if (!res) return;
  const action = res.action || res.proposal?.action || "";
  if (action === "add_card") {
    state.dueCount += 1;
    state.totalCards += 1;
    updateDueBadges();
  } else if (action === "branch_lesson" && res.lesson) {
    state.activeLesson = res.lesson;
    appHooks.renderActiveLesson();
    updateHash();
  } else if (
    (action === "generate_illustration" || action === "remove_illustration") &&
    state.activeLesson
  ) {
    if (Array.isArray(res.all_media)) {
      state.activeLesson.media = res.all_media;
    } else if (action === "generate_illustration" && res.media) {
      state.activeLesson.media = [...(state.activeLesson.media || []), res.media];
    } else if (action === "remove_illustration" && res.removed_media_id) {
      state.activeLesson.media = (state.activeLesson.media || []).filter(
        (m) => m.id !== res.removed_media_id,
      );
    }
    appHooks.renderLessonMediaStrip(state.activeLesson);
    scheduleScrollJumpSync();
  } else if (action === "save_shelf_item" && state.activeTab === "atlas") {
    appHooks.loadAtlasData();
  }
}

function applyLearnProposalUndoEffects(prop, res) {
  const action = prop?.action || res?.proposal?.action || "";
  const data = res?.data || {};
  if (action === "add_card" && data.deleted) {
    state.dueCount = Math.max(0, state.dueCount - 1);
    state.totalCards = Math.max(0, state.totalCards - 1);
    updateDueBadges();
    if (state.activeTab === "review") appHooks.loadReviewData();
  } else if (action === "generate_illustration" && state.activeLesson) {
    if (Array.isArray(data.all_media)) {
      state.activeLesson.media = data.all_media;
      appHooks.renderLessonMediaStrip(state.activeLesson);
      scheduleScrollJumpSync();
    }
  } else if (action === "branch_lesson" && data.deleted) {
    if (state.activeLesson?.id === data.lesson_id) {
      appHooks.showExploreHome();
    }
    if (state.activeTab === "atlas") appHooks.loadAtlasData();
  } else if (action === "save_shelf_item" && state.activeTab === "atlas") {
    appHooks.loadAtlasData();
  }
}

function buildProposalActionLabel(prop) {
  const map = {
    add_card: "Flashcard",
    save_shelf_item: "Shelf",
    branch_lesson: "Branch Topic",
    generate_illustration: prop?.payload?.replace_media_id ? "Replace Visual" : "Illustration",
    remove_illustration: "Remove Visual",
  };
  return map[prop?.action] || prop?.action || "Action";
}

function appendProposalsCluster(container, proposals, malformedBlocks = []) {
  const list = Array.isArray(proposals) ? proposals : [];
  const cardById = new Map();
  let batchBarEl = null;

  const updateBatchBar = () => {
    const pending = list.filter((p) => {
      const st = String(p.status || p.state || "pending").toLowerCase();
      return st === "pending" || st === "ready";
    });
    if (pending.length < 2) {
      if (batchBarEl) {
        batchBarEl.remove();
        batchBarEl = null;
      }
      return;
    }
    const nextBar = renderProposalBatchBar(pending.length, {
      onApplyAll: async () => {
        try {
          const res = await apiJson("/api/advisor/proposals/batch-apply", {
            method: "POST",
            body: {
              proposal_ids: pending.map((p) => p.id).filter(Boolean),
              proposals: pending,
              lesson_id: getContextLesson()?.id || null,
            },
          });
          for (const item of res.results || []) {
            if (item?.ok && item.proposal) {
              const local = list.find((p) => p.id === item.proposal.id);
              if (local) Object.assign(local, item.proposal);
              applyLearnProposalSideEffects({ ...item, ...(item.data || {}) });
              const cardEl = cardById.get(item.proposal.id);
              cardEl?.setProposalState?.("applied");
            } else if (item?.proposal) {
              const cardEl = cardById.get(item.proposal.id);
              cardEl?.setProposalState?.("failed");
            }
          }
          updateBatchBar();
          showToast(
            `Applied ${res.count || 0} proposal${res.count === 1 ? "" : "s"}.`,
            { tone: "ok", durationMs: 2600 },
          );
        } catch (err) {
          showToast(err.message, { tone: "danger" });
        }
      },
      onDismissAll: async () => {
        const ids = pending.map((p) => p.id).filter(Boolean);
        if (ids.length) {
          await apiJson("/api/advisor/proposals/dismiss", {
            method: "POST",
            body: { proposal_ids: ids },
          }).catch(() => {});
        }
        for (const p of pending) {
          p.status = "dismissed";
          const cardEl = cardById.get(p.id);
          cardEl?.setProposalState?.("dismissed");
        }
        updateBatchBar();
      },
    });
    if (batchBarEl) {
      batchBarEl.replaceWith(nextBar);
    } else {
      container.append(nextBar);
    }
    batchBarEl = nextBar;
  };

  if (list.length >= 2) {
    updateBatchBar();
  }

  for (const prop of list) {
    const viewProp = Object.assign(prop, {
      actionLabel: buildProposalActionLabel(prop),
    });
    const card = renderProposalCard(viewProp, {
      undoWindowMs: 10000,
      onApply: async (target) => {
        const res = await apiJson("/api/proposals/apply", {
          method: "POST",
          body: {
            proposal_id: target.id || "",
            action: target.action,
            title: target.title || "",
            summary: target.summary || "",
            payload: target.payload || {},
            lesson_id: getContextLesson()?.id || null,
          },
        });
        if (res.proposal) {
          Object.assign(target, res.proposal);
        }
        applyLearnProposalSideEffects(res);
        updateBatchBar();
        showToast(res.summary || "Applied proposal.", { tone: "ok", durationMs: 2600 });
      },
      onDismiss: async (target) => {
        if (target.id) {
          await apiJson("/api/advisor/proposals/dismiss", {
            method: "POST",
            body: { proposal_id: target.id },
          }).catch(() => {});
        }
        target.status = "dismissed";
        updateBatchBar();
      },
      onUndo: async (target) => {
        if (!target.id) throw new Error("Proposal cannot be undone.");
        const res = await apiJson(`/api/advisor/proposals/${encodeURIComponent(target.id)}/undo`, {
          method: "POST",
        });
        if (res.proposal) {
          Object.assign(target, res.proposal);
        }
        applyLearnProposalUndoEffects(target, res);
        showToast(res.summary || "Proposal undone.", { tone: "accent", durationMs: 2400 });
      },
    });
    if (prop.id) cardById.set(prop.id, card);
    container.append(card);
  }

  for (const bad of malformedBlocks || []) {
    container.append(renderProposalCard({ state: "malformed", malformedRaw: bad }));
  }
}

function buildToolTraceDetails(steps) {
  const det = document.createElement("details");
  det.className = "tb-tool-trace";
  const sum = document.createElement("summary");
  sum.textContent = `${steps.length} tool step${steps.length === 1 ? "" : "s"}`;
  const body = document.createElement("div");
  body.className = "tb-tool-body";
  for (const s of steps) {
    const line = document.createElement("div");
    line.textContent = s.label || s.summary || s.tool || "Tool step";
    body.append(line);
  }
  det.append(sum, body);
  return det;
}

function renderAdvisorBubble(msg, { retryPrompt = "" } = {}) {
  const wrap = document.createElement("article");
  wrap.className = `chat-msg ${msg.role === "user" ? "chat-msg-user" : "chat-msg-assistant"}`;
  if (msg.role === "user") {
    wrap.textContent = msg.content;
    return wrap;
  }

  const storedProposals = Array.isArray(msg.proposals) ? msg.proposals : [];
  const parsed = sanitizeStreamingProposals(msg.content || "", PROPOSAL_FENCE_TAG, { isFinal: true });
  const cleanText = parsed.text;

  if (Array.isArray(msg.steps) && msg.steps.length) {
    wrap.append(buildToolTraceDetails(msg.steps));
  }

  const prose = document.createElement("div");
  prose.className = "chat-md prose";
  if (cleanText) {
    renderMarkdown(prose, cleanText);
  }
  wrap.append(prose);

  const proposalsHost = document.createElement("div");
  proposalsHost.className = "form-stack";
  appendProposalsCluster(proposalsHost, storedProposals, parsed.malformedBlocks);
  if (proposalsHost.childElementCount > 0) {
    wrap.append(proposalsHost);
  }

  wrap.append(
    renderTurnFooter({
      text: cleanText,
      model: msg.model || "",
      onRetry: retryPrompt ? () => sendAdvisorMessage(retryPrompt) : null,
    }),
  );
  return wrap;
}

export async function sendAdvisorMessage(rawText, { buildArtifact = false, lesson = null } = {}) {
  const message = (rawText || "").trim();
  if (!message || state.advisorStreaming) return;
  const ctxLesson = lesson || getContextLesson();
  if (!state.advisorOpen) setAdvisorOpen(true);
  await ensureAdvisorThreadsLoaded(ctxLesson);
  if (!state.activeThreadId) return;

  state.advisorStreaming = true;
  els.advisorSendBtn.disabled = true;
  els.advisorCancelBtn.hidden = false;

  const userBubble = document.createElement("article");
  userBubble.className = "chat-msg chat-msg-user";
  userBubble.textContent = message;
  els.advisorMessages.append(userBubble);

  const liveBubble = document.createElement("article");
  liveBubble.className = "chat-msg chat-msg-assistant";

  const activityEl = document.createElement("div");
  const startedAt = performance.now();
  let liveActivity = renderLiveActivity(activityEl, {
    text: buildArtifact ? "Building interactive visual..." : "Thinking...",
    startedAt,
    active: true,
  });

  const stepsDet = document.createElement("details");
  stepsDet.className = "tb-tool-trace";
  stepsDet.open = true;
  stepsDet.hidden = true;
  const stepsSummary = document.createElement("summary");
  stepsSummary.textContent = "Tool activity";
  const stepsBody = document.createElement("div");
  stepsBody.className = "tb-tool-body";
  stepsDet.append(stepsSummary, stepsBody);

  const proseHost = document.createElement("div");
  proseHost.className = "chat-md prose";

  const proposalsHost = document.createElement("div");
  proposalsHost.className = "form-stack";

  liveBubble.append(activityEl, stepsDet, proseHost, proposalsHost);
  els.advisorMessages.append(liveBubble);
  _advisorScrollCtrl?.reset();

  let rawAccum = "";
  let stepCount = 0;
  let finalProposals = [];
  let finalMalformed = [];
  let finalModel = "";
  let finalCleanText = "";
  let lastRender = 0;
  let pendingRenderTimer = null;

  const addToolStep = (label) => {
    stepCount += 1;
    stepsDet.hidden = false;
    stepsSummary.textContent = `${stepCount} tool step${stepCount === 1 ? "" : "s"}`;
    const stepDiv = document.createElement("div");
    stepDiv.textContent = label || "Working...";
    stepsBody.append(stepDiv);
    liveActivity.stop();
    liveActivity = renderLiveActivity(activityEl, {
      text: label || "Working...",
      startedAt,
      active: true,
    });
  };

  const flushRender = (isFinal = false) => {
    const parsed = sanitizeStreamingProposals(rawAccum, PROPOSAL_FENCE_TAG, { isFinal });
    if (parsed.text) {
      renderMarkdown(proseHost, parsed.text);
    } else if (isFinal) {
      proseHost.replaceChildren();
    }
    syncPendingProposalPlaceholder(liveBubble, parsed);
    _advisorScrollCtrl?.scrollToBottom();
    return parsed;
  };

  try {
    const resp = await fetch(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify({
        message,
        lesson_id: ctxLesson?.id || null,
        artifact_context: state.artifactContext || "",
        build_artifact: buildArtifact,
        model: "auto",
        active_tab: state.activeTab || "explore",
      }),
    });
    if (!resp.ok || !resp.body) {
      const errData = await resp.json().catch(() => ({}));
      throw new Error(errData.detail || `Guide request failed (${resp.status})`);
    }

    await readSSEStream(resp, (evType, ev) => {
      if (!ev || typeof ev !== "object") return;
      if (evType === "status") {
        const msgTxt = ev.message || (ev.status === "cancelled" ? "Stopped." : "");
        if (msgTxt) {
          liveActivity.stop();
          liveActivity = renderLiveActivity(activityEl, {
            text: msgTxt,
            startedAt,
            active: ev.status !== "cancelled",
          });
        }
      } else if (evType === "tool_start" || evType === "tool_end" || evType === "step") {
        const label = ev.summary || ev.label || ev.step?.label || ev.tool || "Working...";
        if (evType !== "tool_start") {
          addToolStep(label);
        } else {
          liveActivity.stop();
          liveActivity = renderLiveActivity(activityEl, {
            text: label,
            startedAt,
            active: true,
          });
        }
      } else if (evType === "proposal_building") {
        syncPendingProposalPlaceholder(liveBubble, {
          buildingProposal: Boolean(ev.building),
          pendingCount: ev.count || 1,
          titles: Array.isArray(ev.titles) ? ev.titles : [],
        });
      } else if (evType === "proposals") {
        if (Array.isArray(ev.items)) finalProposals = ev.items;
        if (Array.isArray(ev.malformed)) finalMalformed = ev.malformed;
      } else if (evType === "text_delta" || evType === "delta") {
        if (!rawAccum && !stepsDet.hidden) {
          stepsDet.open = false;
        }
        rawAccum += ev.text || "";
        const now = Date.now();
        if (now - lastRender >= 65) {
          lastRender = now;
          flushRender(false);
        } else if (!pendingRenderTimer) {
          pendingRenderTimer = setTimeout(() => {
            pendingRenderTimer = null;
            lastRender = Date.now();
            flushRender(false);
          }, 65);
        }
      } else if (evType === "error") {
        showToast(ev.message || ev.error || "Guide error", { tone: "danger" });
      } else if (evType === "done") {
        if (typeof ev.clean_text === "string") finalCleanText = ev.clean_text;
        else if (typeof ev.content === "string") finalCleanText = ev.content;
        if (ev.raw_text) rawAccum = ev.raw_text;
        if (Array.isArray(ev.proposals)) finalProposals = ev.proposals;
        if (Array.isArray(ev.malformed_proposals)) finalMalformed = ev.malformed_proposals;
        if (ev.model) finalModel = String(ev.model);

        if (ctxLesson && Array.isArray(ev.artifacts)) {
          if (state.activeLesson?.id === ctxLesson.id) {
            state.activeLesson.artifacts = ev.artifacts;
            if (ev.artifact_token) state.activeLesson.artifact_token = ev.artifact_token;
            if (ev.artifact_origin) state.activeLesson.artifact_origin = ev.artifact_origin;
            appHooks.renderLessonArtifacts(state.activeLesson);
          }
          if (state.atlasDetailLesson?.id === ctxLesson.id) {
            state.atlasDetailLesson.artifacts = ev.artifacts;
            if (ev.artifact_token) state.atlasDetailLesson.artifact_token = ev.artifact_token;
            if (ev.artifact_origin) state.atlasDetailLesson.artifact_origin = ev.artifact_origin;
            appHooks.renderAtlasTopicDetail();
          }
          if (buildArtifact && ev.artifacts.length > 0) {
            const target =
              (state.activeLesson?.id === ctxLesson.id && state.activeLesson) ||
              (state.atlasDetailLesson?.id === ctxLesson.id && state.atlasDetailLesson) ||
              ctxLesson;
            appHooks.openArtifactDialog(target, ev.artifacts[0]);
          }
        }
      }
    });
  } catch (err) {
    showToast(err.message, { tone: "danger" });
    if (!rawAccum && !finalCleanText) {
      proseHost.textContent = err.message;
    }
  } finally {
    liveActivity.stop();
    if (pendingRenderTimer) clearTimeout(pendingRenderTimer);
    activityEl.remove();
    const parsed = flushRender(true);
    const displayText = finalCleanText || parsed.text;
    if (displayText) {
      renderMarkdown(proseHost, displayText);
    }
    syncPendingProposalPlaceholder(liveBubble, { buildingProposal: false });
    const badBlocks = finalMalformed.length ? finalMalformed : parsed.malformedBlocks;
    appendProposalsCluster(proposalsHost, finalProposals, badBlocks);
    if (!proposalsHost.childElementCount) {
      proposalsHost.remove();
    }
    if (!stepsDet.hidden) {
      stepsDet.open = false;
    }
    liveBubble.append(
      renderTurnFooter({
        text: displayText,
        model: finalModel,
        onRetry: () => sendAdvisorMessage(message, { buildArtifact, lesson: ctxLesson }),
      }),
    );
    _advisorScrollCtrl?.scrollToBottom();
    state.advisorStreaming = false;
    els.advisorSendBtn.disabled = false;
    els.advisorCancelBtn.hidden = true;
  }
}

export function initAdvisorControllers() {
  initPaneResizer({
    resizer: els.advisorResizer,
    container: els.workspaceLayout,
    cssVar: "--advisor-width",
    storageKey: STORAGE_KEYS.advisorWidth,
    minPx: 340,
    maxRatio: 0.72,
    minMainPx: 360,
  });

  _advisorDrawerCtrl = initAdvisorDrawer({
    layout: els.workspaceLayout,
    pane: els.advisorPane,
    scrim: els.advisorScrim,
    toggleBtn: els.toggleAdvisorBtn,
    closeBtn: els.chatCloseBtn,
    appShell: els.appShell,
    storageKeyOpen: STORAGE_KEYS.advisorOpen,
    onOpen: () => {
      state.advisorOpen = true;
      els.toggleAdvisorBtn.setAttribute("aria-label", "Close AI Guide");
      ensureAdvisorThreadsLoaded();
      renderAdvisorQuickPrompts();
    },
    onClose: () => {
      state.advisorOpen = false;
      els.toggleAdvisorBtn.setAttribute("aria-label", "Open AI Guide");
    },
  });

  _advisorScrollCtrl = initChatAutoScroll(els.advisorMessages);
  _advisorComposerCtrl = initChatComposer({
    textarea: els.advisorInput,
    form: els.advisorForm,
    onSubmit: (txt) => {
      const clean = String(txt || "").trim();
      if (!clean) return;
      els.advisorInput.value = "";
      _advisorComposerCtrl?.resize();
      sendAdvisorMessage(clean);
    },
  });
}

export function wireAdvisorEvents() {
  els.advisorCancelBtn.addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    await apiJson(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}/cancel`, {
      method: "POST",
    }).catch(() => {});
  });
  els.chatResetBtn.addEventListener("click", async () => {
    try {
      const ctxLesson = getContextLesson();
      const created = await apiJson("/api/advisor/threads", {
        method: "POST",
        body: {
          lesson_id: ctxLesson?.id || null,
          title: ctxLesson ? ctxLesson.title : "Guide",
        },
      });
      state.advisorThreads.unshift(created.thread);
      state.activeThreadId = created.thread.id;
      renderAdvisorThreadSelect();
      await loadActiveAdvisorThread(ctxLesson);
    } catch (err) {
      showToast(err.message, { tone: "danger" });
    }
  });
  els.chatThreadSelect.addEventListener("change", () => {
    state.activeThreadId = els.chatThreadSelect.value;
    loadActiveAdvisorThread();
  });
  els.chatDeleteThreadBtn.addEventListener("click", async () => {
    if (!state.activeThreadId) return;
    await apiJson(`/api/advisor/threads/${encodeURIComponent(state.activeThreadId)}`, {
      method: "DELETE",
    }).catch(() => {});
    state.advisorThreads = state.advisorThreads.filter((t) => t.id !== state.activeThreadId);
    state.activeThreadId = state.advisorThreads[0]?.id || null;
    await ensureAdvisorThreadsLoaded();
  });
}
