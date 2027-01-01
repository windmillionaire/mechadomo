/* Learn — Group A AI Guide Split-Pane backed by toolbox-ui createAdvisorController */

import { createAdvisorController, initAdvisorDrawer, initPaneResizer } from "toolbox-ui";
import { els, renderMarkdown } from "./dom.js";
import { getContextLesson, scheduleScrollJumpSync, switchTab, updateDueBadges, updateHash } from "./nav.js";
import { appHooks, PROPOSAL_FENCE_TAG, STORAGE_KEYS, state } from "./state.js";

/** @type {ReturnType<typeof initAdvisorDrawer> | null} */
let _advisorDrawerCtrl = null;
/** @type {ReturnType<typeof createAdvisorController> | null} */
let _advisorCtrl = null;
let _initialized = false;
/** @type {any} */
let _overrideLesson = null;
let _lastLoadedLessonId = "";
/** @type {{ lesson: any, buildArtifact: boolean } | null} */
let _activeSendCtx = null;

/** @param {Record<string, any> | null | undefined} res */
function applyLearnProposalSideEffects(res) {
  if (!res) return;
  const action = res.action || res.proposal?.action || "";
  if (action === "add_card") {
    state.dueCount += 1;
    state.totalCards += 1;
    const card = res.card;
    const matchesFilter =
      !state.reviewDomainFilter || (card && card.domain_key === state.reviewDomainFilter);
    if (matchesFilter) {
      state.filteredDueCount += 1;
      state.filteredTotalCards += 1;
    }
    if (card && state.cardsLoaded && !state.allCards.some((c) => c.id === card.id)) {
      state.allCards = [card, ...state.allCards];
    }
    if (card && state.activeLesson && card.lesson_id === state.activeLesson.id) {
      state.activeLesson.cards = state.activeLesson.cards || [];
      if (!state.activeLesson.cards.some((c) => c.id === card.id)) {
        state.activeLesson.cards.push(card);
      }
      appHooks.refreshActiveLessonCues();
    }
    updateDueBadges();
  } else if (action === "branch_lesson" && res.lesson) {
    state.activeLesson = res.lesson;
    state.lessonReturnTab = "";
    if (res.lesson.status === "reading") {
      state.continueLesson = res.lesson;
    }
    if (state.activeTab !== "explore") {
      switchTab("explore", { skipHash: true, pushHistory: false });
    }
    appHooks.renderActiveLesson();
    updateHash({ push: true });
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

/**
 * @param {Record<string, any> | null | undefined} prop
 * @param {Record<string, any> | null | undefined} res
 */
function applyLearnProposalUndoEffects(prop, res) {
  const action = prop?.action || res?.proposal?.action || "";
  const data = res?.data || {};
  if (action === "add_card" && data.deleted) {
    state.dueCount = Math.max(0, state.dueCount - 1);
    state.totalCards = Math.max(0, state.totalCards - 1);
    const removedCard = state.allCards.find((c) => c.id === data.card_id);
    if (
      !state.reviewDomainFilter ||
      !removedCard ||
      removedCard.domain_key === state.reviewDomainFilter
    ) {
      state.filteredDueCount = Math.max(0, state.filteredDueCount - 1);
      state.filteredTotalCards = Math.max(0, state.filteredTotalCards - 1);
    }
    if (data.card_id && state.cardsLoaded) {
      state.allCards = state.allCards.filter((c) => c.id !== data.card_id);
    }
    if (data.card_id && state.activeLesson && Array.isArray(state.activeLesson.cards)) {
      state.activeLesson.cards = state.activeLesson.cards.filter((c) => c.id !== data.card_id);
      appHooks.refreshActiveLessonCues();
    }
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

/** @param {Record<string, any>} prop @returns {string} */
function buildProposalActionLabel(prop) {
  /** @type {Record<string, string>} */
  const map = {
    add_card: "Flashcard",
    save_shelf_item: "Shelf",
    branch_lesson: "Branch Topic",
    generate_illustration: prop?.payload?.replace_media_id ? "Replace Visual" : "Illustration",
    remove_illustration: "Remove Visual",
  };
  return map[prop?.action] || prop?.action || "Action";
}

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
  if (!_advisorCtrl) return;
  const ctxLesson = overrideLesson || getContextLesson();
  const nextLessonId = String(ctxLesson?.id || "");
  const lessonChanged = nextLessonId !== _lastLoadedLessonId;
  _overrideLesson = ctxLesson || null;
  try {
    if (lessonChanged) {
      _lastLoadedLessonId = nextLessonId;
      await _advisorCtrl.loadThreads();
    } else {
      await _advisorCtrl.ensureLoaded();
    }
  } finally {
    _overrideLesson = null;
  }
}

export async function loadActiveAdvisorThread() {
  if (!_advisorCtrl || !state.activeThreadId) return;
  await _advisorCtrl.selectThread(state.activeThreadId);
}

export function renderAdvisorQuickPrompts() {
  _advisorCtrl?.refreshPrompts();
}

export function syncAdvisorContext() {
  const ctxLesson = getContextLesson();
  if (els.advisorContextSubtitle) {
    els.advisorContextSubtitle.textContent = ctxLesson
      ? `Context: ${ctxLesson.title}`
      : "Ask follow-ups or explore a topic";
  }
  renderAdvisorQuickPrompts();
  if (state.advisorOpen && !state.advisorStreaming) {
    ensureAdvisorThreadsLoaded();
  }
}

export async function sendAdvisorMessage(rawText, { buildArtifact = false, lesson = null } = {}) {
  const message = String(rawText || "").trim();
  if (!message || !_advisorCtrl || _advisorCtrl.isStreaming()) return;
  const ctxLesson = lesson || getContextLesson();
  if (!state.advisorOpen) setAdvisorOpen(true);
  await ensureAdvisorThreadsLoaded(ctxLesson);
  if (!_advisorCtrl.getThreadId()) return;

  state.advisorStreaming = true;
  _activeSendCtx = { lesson: ctxLesson, buildArtifact: Boolean(buildArtifact) };
  try {
    await _advisorCtrl.send(message, { buildArtifact: Boolean(buildArtifact), lesson: ctxLesson });
  } finally {
    state.advisorStreaming = false;
    _activeSendCtx = null;
  }
}

export function initAdvisorControllers() {
  if (_initialized) return;
  _initialized = true;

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

  _advisorCtrl = createAdvisorController({
    messagesEl: els.advisorMessages,
    formEl: els.advisorForm,
    inputEl: els.advisorInput,
    sendBtn: els.advisorSendBtn,
    stopBtn: els.advisorCancelBtn,
    threadSelectEl: els.chatThreadSelect,
    threadBarEl: els.advisorThreadBar,
    newThreadBtn: els.chatResetBtn,
    deleteThreadBtn: els.chatDeleteThreadBtn,
    starterPromptsEl: els.advisorPrompts,
    contextSubtitleEl: els.advisorContextSubtitle,
    drawerCtrl: _advisorDrawerCtrl,
    fenceTag: PROPOSAL_FENCE_TAG,
    useThreads: true,
    defaultThreadTitle: "Guide",
    hideThreadBarWhenSingle: true,
    renderMarkdownFn: renderMarkdown,
    streamUrl: "/api/advisor/stream",
    cancelUrl: "/api/advisor/cancel",
    applyProposalUrl: "/api/advisor/proposals/apply",
    batchApplyUrl: "/api/advisor/proposals/batch-apply",
    dismissUrl: "/api/advisor/proposals/dismiss",
    undoProposalUrl: "/api/advisor/proposals/undo",
    threadsUrl: "/api/advisor/threads",
    getThreadsUrl: () => {
      const ctxLesson = _overrideLesson || getContextLesson();
      return ctxLesson
        ? `/api/advisor/threads?lesson_id=${encodeURIComponent(ctxLesson.id)}`
        : "/api/advisor/threads";
    },
    getThreadMessagesUrl: (id) => `/api/advisor/threads/${encodeURIComponent(id)}`,
    getCreateThreadBody: () => {
      const ctxLesson = _overrideLesson || getContextLesson();
      return {
        lesson_id: ctxLesson?.id || null,
        title: ctxLesson ? ctxLesson.title : "Guide",
      };
    },
    getRequestBody: ({ message, threadId, extraCtx }) => {
      const ctxLesson = extraCtx?.lesson || getContextLesson();
      const buildArtifact = Boolean(extraCtx?.buildArtifact);
      _activeSendCtx = { lesson: ctxLesson, buildArtifact };
      return {
        message,
        thread_id: threadId,
        lesson_id: ctxLesson?.id || null,
        artifact_context: state.artifactContext || "",
        build_artifact: buildArtifact,
        model: "auto",
        active_tab: state.activeTab || "explore",
      };
    },
    onThreadsChanged: (nextThreads, activeId) => {
      state.advisorThreads = nextThreads;
      state.activeThreadId = activeId || null;
    },
    starterPrompts: () => {
      const ctxLesson = getContextLesson();
      return ctxLesson
        ? [
            `Compare ${ctxLesson.title} to its closest rival idea`,
            `Build an interactive visual for ${ctxLesson.title}`,
            "Suggest 2 sharp flashcards I shouldn't miss",
          ]
        : [
            "Connect two of my recent Atlas topics",
            "Suggest an interesting topic to explore next",
          ];
    },
    renderEmptyState: () => {
      const ctxLesson = _overrideLesson || getContextLesson();
      const welcome = document.createElement("div");
      welcome.className = "muted tiny";
      welcome.textContent = ctxLesson
        ? `Ask about “${ctxLesson.title}”, compare concepts, or build a visual.`
        : "Ask a question, connect topics, or request flashcards and reading picks.";
      return welcome;
    },
    formatToolSummary: (steps, live) =>
      live ? "Tool activity" : `${steps.length} tool step${steps.length === 1 ? "" : "s"}`,
    formatToolStep: (s) => String(s?.label || s?.summary || s?.tool || "Tool step"),
    formatProposal: (prop) => ({
      ...prop,
      actionLabel: buildProposalActionLabel(prop),
    }),
    getApplyBody: (prop) => ({
      proposal_id: prop.id || "",
      action: prop.action,
      title: prop.title || "",
      summary: prop.summary || "",
      payload: prop.payload || {},
      lesson_id: getContextLesson()?.id || null,
    }),
    getBatchApplyBody: (props) => ({
      proposal_ids: props.map((p) => p.id).filter(Boolean),
      proposals: props,
      lesson_id: getContextLesson()?.id || null,
    }),
    onProposalApplied: (prop, res) => {
      if (prop?.action === "batch_apply") {
        for (const item of res?.results || []) {
          if (item?.ok && item.proposal) {
            applyLearnProposalSideEffects({ action: item.proposal.action, ...item, ...item.data });
          }
        }
      } else {
        applyLearnProposalSideEffects(res);
      }
    },
    onProposalUndone: (prop, res) => {
      applyLearnProposalUndoEffects(prop, res);
    },
    onEvent: (evType, ev) => {
      if (evType !== "done") return;
      const ctxLesson = _activeSendCtx?.lesson || getContextLesson();
      const buildArtifact = Boolean(_activeSendCtx?.buildArtifact);
      if (ctxLesson && Array.isArray(ev.artifacts)) {
        if (state.activeLesson?.id === ctxLesson.id) {
          state.activeLesson.artifacts = ev.artifacts;
          if (ev.artifact_token) state.activeLesson.artifact_token = ev.artifact_token;
          if (ev.artifact_origin) state.activeLesson.artifact_origin = ev.artifact_origin;
          appHooks.renderLessonArtifacts(state.activeLesson);
        }
        const atlasMatch = (state.atlas?.lessons || []).find((item) => item.id === ctxLesson.id);
        if (atlasMatch) {
          atlasMatch.artifacts = ev.artifacts;
          atlasMatch.artifact_count = ev.artifacts.length;
          if (ev.artifact_token) atlasMatch.artifact_token = ev.artifact_token;
          if (ev.artifact_origin) atlasMatch.artifact_origin = ev.artifact_origin;
          if (state.activeTab === "atlas") {
            appHooks.renderAtlasTopicsList();
          }
        }
        if (buildArtifact && ev.artifacts.length > 0) {
          const target =
            (state.activeLesson?.id === ctxLesson.id && state.activeLesson) ||
            ctxLesson;
          appHooks.openArtifactDialog(target, ev.artifacts[0]);
        }
      }
    },
  });
}

export function wireAdvisorEvents() {
  initAdvisorControllers();
}
